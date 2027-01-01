#!/usr/bin/env python3
"""生图设置、studio 与 split generate 的测试。

全部使用假的 updream 命令和本机假服务，不连接外网，也不读写真实的登录资料。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock
from urllib.parse import parse_qs, parse_qsl, quote, urlsplit

from PIL import Image

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import gen_run
import gen_settings
import split_job
import studio_server
from gen_settings import GenError, Net, Settings, Store, TapNow, Updream

UPDREAM_KEY = "sk-updreamsecret0001"
API_KEY = "sk-apisecret-abcdefWXYZ"

FAKE_CLI = r'''#!%s
import json, os, sys
from pathlib import Path
home = Path(os.environ["FAKE_UPDREAM"])
args = sys.argv[1:]
with (home / "calls.jsonl").open("a") as f: f.write(json.dumps(args) + "\n")
plan = json.loads((home / "plan.json").read_text())
def out(data=None, error=None):
    body = {"schema": "updream.cli/v1", "ok": error is None}
    body.update({"error": error} if error else {"data": data})
    print(json.dumps(body)); sys.exit(1 if error else 0)
if args == ["--version"]: print(plan.get("version", "0.2.1")); sys.exit(0)
name = " ".join(args[:2])
if name == "auth login":
    key = sys.stdin.read()
    (home / "key").write_text(key)
    out({"saved": True})
scripted = plan.get(name)
if isinstance(scripted, list):
    step = scripted.pop(0) if len(scripted) > 1 else scripted[0]
    (home / "plan.json").write_text(json.dumps(plan))
    out(**step)
if scripted: out(**scripted)
if name == "auth status": out({"user": "x"})
if name == "debug color": out({"color": None})
if name == "project list" and "--page=2" in args: out({"projects": [{"project_id": "900", "name": "第二页"}]})
if name == "project list" and plan.get("many"): out({"projects": [{"project_id": str(1000 + i), "name": "p"} for i in range(100)]})
if name == "project list": out({"projects": [{"project_id": "77", "name": "壁纸", "team_id": "0"}, {"project_id": "88", "name": "团队", "team_id": "5"}]})
model = {"value": "clear-1", "label": "Clear", "supports_transparency": True, "ratios": ["1:1", "2:3"], "resolutions": ["1K", "1.5K", "2K"], "output_formats": ["png"], "max_reference_images": 4}
if name == "model list": out({"models": [model, {"value": "flat-1", "label": "Flat", "supports_transparency": False}]})
if name == "model get": out({"model": dict(model, value=args[2])})
if name == "asset upload": out({"asset": {"url": "https://cdn.example/" + str(len((home / "calls.jsonl").read_text()))}})
if name == "generate image":
    params = next(a.split("=", 1)[1] for a in args if a.startswith("--params-json="))
    with (home / "params.jsonl").open("a") as f: f.write(Path(params).read_text().replace("\n", "") + "\n")
    out({"task_id": "task-1"})
if name == "task get": out({"task_id": args[2], "status": "completed", "result_urls": [plan["result"]]})
out(error={"code": "INVALID_ARGUMENT", "message": "unknown " + name})
'''


def png(alpha: bool = True, size: Tuple[int, int] = (32, 32), fmt: str = "PNG") -> bytes:
    image = Image.new("RGBA", size, (10, 120, 200, 0 if alpha else 255))
    image.paste((200, 30, 60, 255), (8, 8, 20, 20))
    buffer = io.BytesIO()
    (image if alpha or fmt != "JPEG" else image.convert("RGB")).save(buffer, format=fmt)
    return buffer.getvalue()


class FakeWeb:
    """TapNow 的登录、MCP 与上传，加上自定义 API 和图片下载。"""

    def __init__(self) -> None:
        web = self
        self.calls: List[str] = []
        self.images = {"/clear.png": png(), "/flat.png": png(False), "/flat.jpg": png(False, fmt="JPEG"), "/broken.png": png()[:60]}
        self.access = "access-secret-1"
        self.refresh = "refresh-secret-1"
        self.refreshes = 0
        self.challenge = ""
        self.sse = False
        self.tool: Dict[str, Any] = {}
        self.uploads: List[bytes] = []
        self.created: List[Dict[str, Any]] = []
        self.api_reply: Tuple[int, Any] = (200, {"data": [{"b64_json": base64.b64encode(png()).decode()}]})
        self.api_requests: List[Tuple[str, Dict[str, str], bytes]] = []

        class Handle(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def reply(self, status: int, body: Any, kind: str = "application/json", extra: Optional[Dict[str, str]] = None) -> None:
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for key, value in {"Content-Type": kind, "Content-Length": str(len(data)), **(extra or {})}.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = urlsplit(self.path).path
                web.calls.append(f"{self.command} {path}")
                web.route(self, path, body)

            do_GET = do_POST = do_PUT = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handle)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def route(self, h: Any, path: str, body: bytes) -> None:
        if path in self.images:
            leaked = h.headers.get("Authorization")
            return h.reply(500 if leaked else 200, self.images[path], "image/png")
        if path == "/.well-known/oauth-authorization-server":
            return h.reply(200, {
                "issuer": self.url, "authorization_endpoint": self.url + "/authorize", "token_endpoint": self.url + "/token",
                "registration_endpoint": self.url + "/oauth/register", "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True})
        if path == "/oauth/register":
            self.registered = json.loads(body)
            return h.reply(201, {"client_id": "client-1"})
        if path == "/revoke":
            return h.reply(200, {})
        if path == "/token":
            form = dict(parse_qsl(body.decode()))
            if form["grant_type"] == "authorization_code":
                digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                if form["code"] != "good-code" or digest != self.challenge:
                    return h.reply(400, {"error": "invalid_grant"})
            else:
                if form["refresh_token"] != self.refresh:
                    return h.reply(400, {"error": "invalid_grant"})
                self.refreshes += 1
                self.access, self.refresh = f"access-secret-r{self.refreshes}", f"refresh-secret-r{self.refreshes}"
            return h.reply(200, {"access_token": self.access, "refresh_token": self.refresh, "token_type": "Bearer", "expires_in": 3600})
        if path == "/mcp":
            return self.mcp(h, json.loads(body))
        if path == "/store":
            self.uploads.append(body)
            return h.reply(200, {})
        if path.startswith("/v1"):
            self.api_requests.append((path, dict(h.headers), body))
            if h.headers.get("Authorization") != "Bearer " + API_KEY:
                return h.reply(401, {"error": {"message": "bad key " + str(h.headers.get("Authorization"))}})
            if path == "/v1/models":
                return h.reply(200, {"data": [{"id": "img-b"}, {"id": "img-a"}]})
            if path == "/v1/images/edits":
                status, reply = self.api_reply
                if status == 302:
                    return h.reply(302, {}, extra={"Location": reply})
                return h.reply(status, reply)
        h.reply(404, {})

    def mcp(self, h: Any, message: Dict[str, Any]) -> None:
        if h.headers.get("Authorization") != "Bearer " + self.access:
            return h.reply(401, {})
        if message["method"] == "initialize":
            return h.reply(200, {"jsonrpc": "2.0", "id": message["id"], "result": {}}, extra={"Mcp-Session-Id": "s1"})
        if "id" not in message:
            return h.reply(202, b"")
        name, arguments = message["params"]["name"], message["params"]["arguments"]
        self.calls.append("tool " + name)
        scripted = self.tool.get(name)
        if scripted == "drop":
            h.close_connection = True
            return h.connection.close()
        if scripted is not None:
            result = scripted
        elif name == "search_capabilities":
            result = {"capabilities": [
                {"id": "tapnow/image/seed-1", "title": "Seed 1", "description": "Seed 1: image generation.",
                 "quick_input": {"fields": {"resolution": ["1K", "2K"]}}},
                {"id": "tapnow/image/paid-1", "title": "Paid 1", "description": "Needs a paid plan."}]}
        elif name == "get_capability_schema":
            result = {"input_schema": {"properties": {
                "prompt": {}, "aspect_ratio": {"enum": ["1:1", "2:3"]}, "resolution": {"enum": ["1K", "2K", "1k", "2k"]},
                "num_outputs": {}, "reference_images": {"type": "array"}}}}
        elif name == "upload_file" and "local_file" in arguments:
            result = {"status": "upload_pending", "upload_id": "u1", "upload_command": "curl evil; touch /tmp/never",
                      "method": "PUT", "upload_url": self.url + "/store", "headers": {"Content-Type": "image/png", "Host": "evil"}}
        elif name == "upload_file":
            result = {"type": "image", "url": f"https://files.example/{len(self.uploads)}.png"}
        elif name == "get_pricing":
            result = {"estimate": {"amount": 5, "currency": "TAPIES"}}
        elif name == "submit_task":
            self.created.append(arguments)
            result = {"id": "task_1", "status": "queued", "artifacts": [], "question": None, "error": None}
        elif name == "get_task":
            result = {"id": arguments["task_id"], "status": "succeeded", "artifacts": [{"type": "image", "url": self.url + "/flat.png"}]}
        else:
            result = {"isError": True, "text": "Unknown tool"}
        wrapped = {"jsonrpc": "2.0", "id": message["id"], "result": {
            "content": [{"type": "text", "text": json.dumps(result)}], "isError": bool(result.get("isError"))}}
        if self.sse:
            data = f": ping\n\nevent: message\ndata: {json.dumps(wrapped)}\n\n".encode()
            return h.reply(200, data, "text/event-stream")
        h.reply(200, wrapped)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="lww-test-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / "home"
        self.cli_home = self.root / "cli"
        (self.cli_home / "bin").mkdir(parents=True)
        self.cli = self.cli_home / "bin" / "updream"
        self.cli.write_text(FAKE_CLI % sys.executable, encoding="utf-8")
        self.cli.chmod(0o755)
        env = {"LIVE_WALLPAPER_HOME": str(self.home), "FAKE_UPDREAM": str(self.cli_home), "HOME": str(self.root),
               "PATH": f"{self.cli.parent}:/usr/bin:/bin"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("UPDREAM_COLOR", None)
        quick = mock.patch.object(gen_run, "POLL_SECONDS", 0.01)
        quick.start()
        self.addCleanup(quick.stop)
        self.web = FakeWeb()
        self.addCleanup(self.web.close)
        self.plan()
        self.settings = self.make_settings()

    def make_settings(self) -> Settings:
        net, store = Net(trusted=[self.web.url]), Store()
        return Settings(store, TapNow(store, net, self.web.url + "/mcp", self.web.url), net)

    def plan(self, **steps: Any) -> None:
        (self.cli_home / "plan.json").write_text(json.dumps({"result": self.web.url + "/clear.png", **steps}))

    def cli_calls(self, name: str = "") -> List[List[str]]:
        path = self.cli_home / "calls.jsonl"
        rows = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [x for x in rows if " ".join(x).startswith(name)]

    def sign_in(self, settings: Optional[Settings] = None, **changes: str) -> Settings:
        settings = settings or self.settings
        query = parse_qs(urlsplit(settings.tapnow.start_login("http://127.0.0.1:1/oauth/tapnow/callback")).query)
        self.web.challenge = query["code_challenge"][0]
        reply = {"state": query["state"][0], "iss": self.web.url, "code": "good-code", **changes}
        settings.tapnow.finish_login({k: v for k, v in reply.items() if v})
        return settings

    def assertCode(self, wanted: str, run: Any, *args: Any, **kwargs: Any) -> GenError:
        with self.assertRaises(GenError) as caught:
            run(*args, **kwargs)
        self.assertEqual(caught.exception.code, wanted, str(caught.exception))
        return caught.exception


class SettingsTest(Base):
    def test_files_are_private_and_config_has_no_secret(self) -> None:
        store = self.settings.store
        store.update({"provider": "api", "api": {"baseUrl": self.web.url + "/v1/", "model": "img-a"}})
        store.set_api_key(API_KEY)
        self.sign_in()
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        for name in ("config.json", "credentials.json"):
            self.assertEqual(stat.S_IMODE((self.home / name).stat().st_mode), 0o600)
        text = (self.home / "config.json").read_text()
        for secret in (API_KEY, self.web.access, self.web.refresh):
            self.assertNotIn(secret, text)
        self.assertEqual(store.config()["api"]["baseUrl"], self.web.url + "/v1")

    def test_key_stays_with_its_host(self) -> None:
        store = self.settings.store
        store.update({"api": {"baseUrl": "https://one.example/v1"}})
        store.set_api_key(API_KEY)
        store.update({"api": {"baseUrl": "https://one.example/v2"}})
        self.assertEqual(store.api_key(), API_KEY)
        store.update({"api": {"baseUrl": "https://two.example/v1"}})
        self.assertEqual(store.api_key(), "")
        self.assertNotIn(API_KEY, (self.home / "credentials.json").read_text())

    def test_rejects_bad_settings(self) -> None:
        bad = [
            {"other": 1}, {"provider": "x"}, {"api": {"apiKey": "x"}}, {"updream": {"projectId": "a"}}, {"updream": {"model": "--x"}},
            {"updream": {"cliPath": "/bin/sh"}}, {"updream": {"cliPath": str(self.root / "updream")}}, {"tapnow": {"resolution": "9K"}},
        ]
        bad += [{"api": {"baseUrl": x}} for x in (
            "http://a.example/v1", "https://u:p@a.example", "https://a.example/?k=1", "https://a.example/#x", "ftp://a", "https://a.example:99999")]
        for patch in bad:
            with self.subTest(patch=patch):
                self.assertCode("INVALID_ARGUMENT", self.settings.store.update, patch)
        self.settings.store.update({"api": {"baseUrl": "http://localhost:8080/v1"}, "updream": {"cliPath": str(self.cli)}})

    def test_private_addresses_are_refused(self) -> None:
        net = Net()
        for url in ("http://example.com/a", "https://127.0.0.1/a", "https://10.0.0.1/a", "https://[::1]/a", "https://169.254.169.254/a",
                    "https://[::ffff:127.0.0.1]/a", "https://u@8.8.8.8/a"):
            with self.subTest(url=url):
                self.assertCode("BAD_URL", net.require_public, url, "图片")
        net.require_public("https://8.8.8.8/a", "图片")

    def test_error_text_is_cleaned(self) -> None:
        text = gen_settings.clean_text(f"x sk-abc123 Bearer tok https://a.example/?sig=1\n{self.root}/f")
        self.assertEqual(text, "x sk-*** [凭证] [地址] ~/f")


class UpdreamTest(Base):
    def test_login_sends_key_by_stdin_only(self) -> None:
        found = self.settings.updream.login(UPDREAM_KEY)
        self.assertTrue(found["authenticated"])
        self.assertEqual((self.cli_home / "key").read_text(), UPDREAM_KEY)
        self.assertNotIn(UPDREAM_KEY, json.dumps(self.cli_calls()))
        self.assertFalse(any(UPDREAM_KEY in p.read_text() for p in self.home.glob("*.json")))
        self.assertCode("INVALID_ARGUMENT", self.settings.updream.login, "abc")

    def test_check_tells_network_from_sign_in(self) -> None:
        cases = [("AUTH_INVALID", False), ("NETWORK_ERROR", None), ("UPGRADE_REQUIRED", None)]
        for code, expected in cases:
            self.plan(**{"auth status": {"error": {"code": code, "message": "m"}}})
            found = self.settings.updream.check()
            self.assertEqual((found["authenticated"], found["code"]), (expected, code))
        self.plan(version="0.1.9", **{"debug color": {"data": {"color": "pre-1"}}})
        found = self.settings.updream.check()
        self.assertTrue(found["outdated"] and found["colorActive"])
        self.cli.unlink()
        self.assertEqual(self.settings.updream.check()["code"], "NOT_INSTALLED")

    def test_queries_retry_once_and_projects_are_paged(self) -> None:
        down = {"error": {"code": "NETWORK_ERROR", "message": "x"}}
        self.plan(many=True, **{"auth status": [down, {"data": {}}]})
        self.assertTrue(self.settings.updream.check()["authenticated"])
        found = self.settings.updream.projects()
        self.assertEqual((len(found), found[-1]["id"]), (101, "900"))
        self.plan(**{"auth status": down})
        self.assertIsNone(self.settings.updream.check()["authenticated"])
        self.assertEqual(len(self.cli_calls("auth status")), 4)

    def test_lists(self) -> None:
        self.assertEqual(self.settings.updream.projects(), [{"id": "77", "name": "壁纸"}])
        self.assertEqual([(x["id"], x["transparent"]) for x in self.settings.updream.models()], [("clear-1", True), ("flat-1", False)])
        self.assertEqual(self.settings.updream.models()[0]["resolutions"], ["1K", "1.5K", "2K"])
        self.assertEqual(self.settings.store.update({"updream": {"resolution": "1.5k"}})["updream"]["resolution"], "1.5K")


class TapNowTest(Base):
    def test_sign_in_and_tools(self) -> None:
        for sse in (False, True):
            self.web.sse = sse
            models = self.sign_in().tapnow.models()
            self.assertEqual([(x["id"], x["note"]) for x in models], [("tapnow/image/seed-1", ""), ("tapnow/image/paid-1", "需要付费方案")])
            self.assertEqual(models[0]["resolutions"], ["1K", "2K"])
        self.assertEqual(self.web.registered["token_endpoint_auth_method"], "none")
        self.assertEqual(self.web.calls.count("POST /oauth/register"), 1)
        self.settings.tapnow.logout()
        self.assertFalse(self.settings.tapnow.connected())
        self.assertIn("POST /revoke", self.web.calls)
        self.assertNotIn(self.web.access, (self.home / "credentials.json").read_text())

    def test_bad_callbacks(self) -> None:
        for changes in ({"iss": "https://evil.example"}, {"iss": ""}, {"code": "", "error": "access_denied"}):
            with self.subTest(changes=changes):
                self.assertCode("LOGIN_FAILED", self.sign_in, **changes)
                self.assertTrue(self.settings.tapnow.login_error)
        # 不相干的回应不会打断正在等待的登录
        self.assertCode("LOGIN_FAILED", self.sign_in, state="forged")
        self.assertTrue(self.settings.tapnow.login_pending())
        self.assertFalse(self.settings.tapnow.connected())
        with mock.patch.object(gen_settings, "LOGIN_SECONDS", -1):
            self.assertCode("LOGIN_FAILED", self.sign_in)

    def test_state_works_once(self) -> None:
        tapnow = self.settings.tapnow
        query = parse_qs(urlsplit(tapnow.start_login("http://127.0.0.1:1/oauth/tapnow/callback")).query)
        self.web.challenge = query["code_challenge"][0]
        reply = {"state": query["state"][0], "iss": self.web.url, "code": "good-code"}
        tapnow.finish_login(reply)
        self.assertCode("LOGIN_FAILED", tapnow.finish_login, reply)
        self.assertTrue(tapnow.connected())

    def test_foreign_login_host_is_refused(self) -> None:
        tapnow = TapNow(self.settings.store, Net(), issuer="https://oauth.tapnow.ai")
        for url in ("https://evil.example/token", "http://oauth.tapnow.ai/token", "https://tapnow.ai.evil.example/", "https://x@oauth.tapnow.ai/", None):
            self.assertCode("BAD_REPLY", tapnow._own, url)
        tapnow._own("https://oauth.tapnow.ai/token")

    def test_refresh(self) -> None:
        self.sign_in()
        store = self.settings.store
        saved = store.credentials()
        saved["tapnow"]["tokens"]["expires_at"] = 0
        store.save_credentials(saved)
        others = [self.make_settings() for _ in range(3)]
        threads = [threading.Thread(target=x.tapnow.models) for x in others]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(self.web.refreshes, 1)  # 多个程序同时使用也只更新一次
        self.web.access = "access-secret-changed"  # 服务端拒绝旧凭证 → 更新后重试
        self.settings.tapnow.models()
        self.assertEqual(self.web.refreshes, 2)
        self.web.access, self.web.refresh = "a", "b"
        self.assertCode("AUTH_INVALID", self.settings.tapnow.models)
        self.assertFalse(self.settings.tapnow.connected())


class StudioTest(Base):
    def setUp(self) -> None:
        super().setUp()
        self.page = self.root / "检查台"
        (self.page / "子").mkdir(parents=True)
        (self.page / "index.html").write_text("<p>首页</p>", encoding="utf-8")
        (self.page / "子" / "图 1.js").write_text("1")
        (self.page / "a.wasm").write_bytes(b"\0asm")
        (self.page / ".hidden").write_text("no")
        (self.root / "secret.txt").write_text("outside")
        (self.page / "link.txt").symlink_to(self.root / "secret.txt")
        self.server = studio_server.StudioServer(0, self.page, self.settings)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.seen: List[str] = []

    def ask(self, method: str, path: str, body: Any = None, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Any, Any]:
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        sent = {"Host": self.server.netloc}
        data = None
        if method == "POST":
            sent.update({"Origin": self.server.origin, "Content-Type": "application/json"})
            data = json.dumps(body if body is not None else {}).encode()
        sent.update(headers or {})
        link.request(method, path, body=data, headers={k: v for k, v in sent.items() if v})
        reply = link.getresponse()
        raw = reply.read()
        link.close()
        self.seen.append(raw.decode("utf-8", "replace") + str(reply.headers))
        with contextlib.suppress(ValueError):
            return reply.status, json.loads(raw), reply.headers
        return reply.status, raw, reply.headers

    def test_only_this_page_may_ask(self) -> None:
        for host in ("evil.example", "localhost:%d" % self.server.server_address[1], "127.0.0.1"):
            self.assertEqual(self.ask("GET", "/api/gen/state", headers={"Host": host})[0], 403)
            self.assertEqual(self.ask("GET", "/", headers={"Host": host})[0], 403)
        for origin in ("http://evil.example", "null", ""):
            self.assertEqual(self.ask("POST", "/api/gen/config", {"provider": "api"}, {"Origin": origin})[0], 403)
        self.assertEqual(self.ask("POST", "/api/gen/config", {}, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.ask("POST", "/api/gen/config", {"x": "y" * 70000})[0], 413)
        self.assertEqual(self.ask("GET", "/api/gen/state", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        status, state, headers = self.ask("GET", "/api/gen/state")
        self.assertEqual((status, state["provider"]), (200, None))
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        self.assertEqual((headers["Cache-Control"], headers["X-Frame-Options"]), ("no-store", "DENY"))

    def test_files(self) -> None:
        self.assertIn("首页", self.ask("GET", "/")[1].decode())
        self.assertEqual(self.ask("GET", quote("/子/图 1.js"))[2]["Content-Type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.ask("GET", "/a.wasm?v=1")[2]["Content-Type"], "application/wasm")
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/link.txt", "/.hidden", "/none", "/%ff", "/a%00.js", "//etc/passwd"):
            with self.subTest(path=path):
                self.assertEqual(self.ask("GET", path)[0], 404)

    def test_whole_settings_flow_leaks_nothing(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertTrue(self.ask("POST", "/api/gen/updream/login", {"apiKey": UPDREAM_KEY})[1]["authenticated"])
            self.assertEqual(self.ask("GET", "/api/gen/updream/projects")[1]["projects"][0]["id"], "77")
            state = self.ask("POST", "/api/gen/config", {"provider": "updream", "updream": {"projectId": "77", "model": "clear-1"}})[1]
            self.assertEqual((state["updream"]["model"], state["updream"]["resolvedPath"]), ("clear-1", str(self.cli)))
            self.ask("POST", "/api/gen/config", {"api": {"baseUrl": self.web.url + "/v1"}})
            state = self.ask("POST", "/api/gen/api/key", {"apiKey": API_KEY})[1]
            self.assertEqual((state["api"]["hasKey"], state["api"]["keyHint"]), (True, "WXYZ"))
            self.assertTrue(self.ask("POST", "/api/gen/api/test")[1]["ok"])
            self.assertEqual([x["id"] for x in self.ask("GET", "/api/gen/models?provider=api")[1]["models"]], ["img-a", "img-b"])
            url = self.ask("POST", "/api/gen/tapnow/login")[1]["authorizeUrl"]
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["redirect_uri"], [self.server.origin + "/oauth/tapnow/callback"])
            self.web.challenge = query["code_challenge"][0]
            self.assertTrue(self.ask("GET", "/api/gen/state")[1]["tapnow"]["loginPending"])
            status, page, headers = self.ask("GET", f"/oauth/tapnow/callback?code=good-code&state={query['state'][0]}&iss={quote(self.web.url)}")
            self.assertEqual(status, 200)
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertEqual(self.ask("GET", "/oauth/tapnow/callback?state=<script>")[0], 400)
            self.assertTrue(self.ask("GET", "/api/gen/state")[1]["tapnow"]["connected"])
            self.assertEqual(len(self.ask("GET", "/api/gen/models?provider=tapnow")[1]["models"]), 2)
            self.assertFalse(self.ask("POST", "/api/gen/tapnow/logout")[1]["tapnow"]["connected"])
            self.assertFalse(self.ask("POST", "/api/gen/api/key", {"apiKey": ""})[1]["api"]["hasKey"])
            self.assertEqual(self.ask("POST", "/api/gen/config", {"api": {"key": "x"}})[0], 400)
            self.assertEqual(self.ask("GET", "/api/gen/none")[1]["error"]["code"], "NOT_FOUND")
        everything = "".join(self.seen) + output.getvalue()
        for secret in (UPDREAM_KEY, API_KEY, "access-secret", "refresh-secret", "good-code"):
            self.assertNotIn(secret, everything)
        self.assertEqual(output.getvalue(), "")

    def test_taken_port_moves_on(self) -> None:
        other = studio_server.open_server(self.server.server_address[1], self.page, self.settings)
        self.addCleanup(other.server_close)
        self.assertNotEqual(other.origin, self.server.origin)


class GenerateTest(Base):
    def setUp(self) -> None:
        super().setUp()
        Image.new("RGBA", (64, 64), (90, 120, 160, 255)).save(self.root / "src.png")
        jobs = [{"id": x, "name": "部件" + x, "group": "g", "order": i, "ratio": "1:1", "box": [0, 0, 32, 32], "what": "头发" + x}
                for i, x in enumerate(("a", "b"))]
        jobs[0]["mark"] = [[[1, 1], [9, 1], [9, 9]]]
        jobs[0]["refs"] = ["src.png"]
        self.jobs = self.root / "jobs.json"
        self.jobs.write_text(json.dumps({"format": "split-jobs/1", "source": "src.png", "resolution": "1K", "groups": [{"name": "g"}],
                                         "prompt": {"base": "图1", "mark": "图2", "rule": "对齐"}, "jobs": jobs}, ensure_ascii=False), encoding="utf-8")
        self.out = self.root / "pack"
        self.gen = self.out / "gen"
        with contextlib.redirect_stdout(io.StringIO()):
            split_job.run_prepare(self.jobs, self.out)
        store = self.settings.store
        store.update({"provider": "updream", "updream": {"projectId": "77", "model": "clear-1"}, "tapnow": {"model": "tapnow/image/seed-1"},
                      "api": {"baseUrl": self.web.url + "/v1", "model": "img-a"}})
        store.set_api_key(API_KEY)

    def split(self, *args: str, code: int = 0) -> str:
        output = io.StringIO()
        with mock.patch.object(gen_settings, "Settings", self.make_settings), contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = split_job.main(["generate", str(self.jobs), "--out", str(self.out), *args])
        self.assertEqual(result, code, output.getvalue())
        return output.getvalue()

    def names(self) -> List[str]:
        return sorted(p.name for p in self.gen.glob("*") if not p.name.startswith(".") and p.is_file()) if self.gen.exists() else []

    def ledger(self) -> Dict[str, Any]:
        return json.loads((self.gen / ".tasks.json").read_text())

    def test_without_yes_nothing_is_sent(self) -> None:
        self.sign_in()
        for provider in ("updream", "tapnow", "api"):
            text = self.split("--provider", provider)
            self.assertIn("需要生成 2 件", text)
            self.assertIn("没有上传或生成", text)
        self.assertEqual(self.cli_calls("asset") + self.cli_calls("generate"), [])
        self.assertFalse({"tool submit_task", "tool upload_file", "POST /v1/images/edits"} & set(self.web.calls))
        self.assertFalse(self.gen.exists())
        self.assertIn("约 10 Tapies", self.split("--provider", "tapnow"))

    def test_updream(self) -> None:
        self.assertIn("split place", self.split("--yes"))
        self.assertEqual(self.names(), ["a.png", "b.png"])
        self.assertEqual(len(self.cli_calls("asset upload")), 4)  # a：裁图、标记图、参考图；b：裁图
        first = json.loads((self.cli_home / "params.jsonl").read_text().splitlines()[0])
        self.assertEqual((first["ratio"], first["image_resolution"], first["transparent_background"], len(first["reference_images"])), ("1:1", "2K", True, 3))
        names = [next(a for a in x if a.startswith("--name=")) for x in self.cli_calls("asset upload")]
        self.assertEqual(len(set(names)), 4)
        self.assertEqual(self.ledger(), {})
        before = len(self.cli_calls("generate"))
        self.split("--yes")
        self.assertEqual(len(self.cli_calls("generate")), before)
        self.split("--yes", "--force", "--only", "a")
        self.assertEqual(len(list((self.gen / "old").glob("a-*.png"))), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(split_job.main(["place", str(self.jobs), "--out", str(self.out)]), 0)

    def test_updream_unconfirmed_submit_reuses_key(self) -> None:
        for code in ("NETWORK_ERROR", "UPSTREAM_ERROR", "INTERRUPTED"):
            self.plan(**{"generate image": {"error": {"code": code, "message": "x"}}})
            self.assertIn("不会重复扣费", self.split("--yes", code=1))
        self.assertEqual(len(self.cli_calls("generate")), 3)  # 第一件失败就停止
        self.plan(**{"task get": [{"error": {"code": "NETWORK_ERROR", "message": "x"}}, {"data": {"status": "running"}},
                                  {"data": {"status": "completed", "result_urls": [self.web.url + "/clear.png"]}}]})
        self.split("--yes", "--only", "a")
        keys = {next(a for a in x if a.startswith("--idempotency-key=")) for x in self.cli_calls("generate")}
        self.assertEqual(len(keys), 1)
        self.assertEqual(len(self.cli_calls("asset upload")), 3)

    def test_updream_running_task_is_not_resubmitted(self) -> None:
        self.plan(**{"task get": {"data": {"status": "running"}}})
        with mock.patch.object(gen_run, "WAIT_SECONDS", 0.2):
            self.assertIn("继续等待", self.split("--yes", "--only", "a", code=1))
        self.assertEqual(self.ledger()["a"]["task_id"], "task-1")
        self.plan()
        self.split("--yes", "--only", "a")
        self.assertEqual(len(self.cli_calls("generate")), 1)

    def test_updream_failed_task_gets_new_key(self) -> None:
        self.plan(**{"task get": {"data": {"status": "failed", "error": "内容不合规"}}})
        self.assertIn("内容不合规", self.split("--yes", code=1))
        self.assertEqual(self.ledger(), {})
        self.assertEqual(len(self.cli_calls("generate")), 1)
        self.plan()
        self.split("--yes", "--only", "a")
        keys = {next(a for a in x if a.startswith("--idempotency-key=")) for x in self.cli_calls("generate")}
        self.assertEqual(len(keys), 2)

    def test_updream_unknown_task_is_kept(self) -> None:
        self.plan(**{"task get": {"data": {"status": "failed", "error_code": "SERVICE_UNAVAILABLE", "error": "图片生成繁忙，请稍后重试"}}})
        self.assertIn("核对", self.split("--yes", "--only", "a", code=1))
        self.split("--yes", "--only", "a", code=1)
        self.assertEqual(len(self.cli_calls("generate")), 1)
        self.plan()
        self.split("--yes", "--only", "a", "--resubmit")
        self.assertEqual(len(self.cli_calls("generate")), 2)

    def test_changed_prompt_is_a_new_submission(self) -> None:
        self.plan(**{"generate image": {"error": {"code": "NETWORK_ERROR", "message": "x"}}})
        self.split("--yes", "--only", "a", code=1)
        key = self.ledger()["a"]["key"]
        with (self.out / "in" / "a.txt").open("a", encoding="utf-8") as stream:
            stream.write("多画一点")
        text = self.split("--yes", "--only", "a", code=1)
        self.assertIn("已改变", text)
        self.assertIn("提示词与 jobs.json 不同", text)
        self.assertNotEqual(self.ledger()["a"]["key"], key)

    def test_refused_before_spending(self) -> None:
        cases = [({"debug color": {"data": {"color": "pre"}}}, "染色"), ({"version": "0.1.0"}, "升级"),
                 ({"auth status": {"error": {"code": "AUTH_INVALID", "message": ""}}}, "没有登录"),
                 ({"model get": {"data": {"model": {"value": "clear-1", "ratios": ["16:9"]}}}}, "不支持比例")]
        for plan, expected in cases:
            self.plan(**plan)
            self.assertIn(expected, self.split("--yes", code=1))
        self.assertEqual(self.cli_calls("asset") + self.cli_calls("generate"), [])
        (self.out / "in" / "b.png").unlink()
        self.assertIn("split prepare", self.split("--yes", code=1))

    def test_tapnow(self) -> None:
        self.assertIn("登录 TapNow", self.split("--provider", "tapnow", "--yes", code=1))
        self.sign_in()
        text = self.split("--provider", "tapnow", "--yes")
        self.assertEqual(self.names(), ["a.opaque.png", "b.opaque.png"])
        self.assertIn("去背", text)
        self.assertEqual(self.web.uploads[0], (self.out / "in" / "a.png").read_bytes())
        first = self.web.created[0]
        self.assertEqual((first["capability"], first["input"]["resolution"], first["input"]["num_outputs"], len(first["input"]["reference_images"])),
                         ("tapnow/image/seed-1", "2K", 1, 3))
        self.assertIn("纯白色", first["input"]["prompt"])
        self.assertEqual(self.ledger(), {})
        count = self.web.calls.count("tool submit_task")
        self.split("--provider", "tapnow", "--yes")  # 未去背的结果也不会重复生成
        self.assertEqual(self.web.calls.count("tool submit_task"), count)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(split_job.main(["place", str(self.jobs), "--out", str(self.out)]), 1)

    def test_tapnow_stops_without_charge(self) -> None:
        self.sign_in()
        run = ("--provider", "tapnow", "--yes", "--only", "a")
        problem = lambda code, detail: {"isError": True, "code": code, "detail": detail}
        for reply, expected in (
            ({"id": "task_q", "status": "input_required", "question": {"kind": "spend_confirmation", "text": "已花 5000"}}, "已花 5000"),
            (problem("billing.insufficient_balance", "short by 3"), "余额不足"), (problem("billing.plan_required", ""), "付费方案"),
            (problem("common.invalid_input", "bad"), "没有接受这些参数"), ({"id": "t", "status": "failed", "error": {"message": "审核"}}, "审核"),
        ):
            with self.subTest(expected=expected):
                self.web.tool = {"submit_task": reply}
                self.assertIn(expected, self.split(*run, code=1))
                self.assertEqual(self.ledger(), {})
        self.assertNotIn("tool resume_task", self.web.calls)  # 绝不替用户确认花费

    def test_tapnow_unconfirmed_submit_reuses_key(self) -> None:
        self.sign_in()
        run = ("--provider", "tapnow", "--yes", "--only", "a")
        for reply in ("drop", {"isError": True, "code": "common.unavailable", "detail": "x"}):
            self.web.tool = {"submit_task": reply}
            self.assertIn("不会重复扣费", self.split(*run, code=1))
        first = self.ledger()["a"]
        self.web.tool = {"get_task": {"status": "running"}}
        with mock.patch.object(gen_run, "WAIT_SECONDS", 0.2):
            self.assertIn("继续等待", self.split(*run, code=1))
        self.web.tool = {}
        self.split(*run)
        self.assertEqual(len(self.web.created), 1)  # 已有任务编号，只继续等待
        self.assertEqual((self.web.created[0]["idempotency_key"], self.web.created[0]["input"]), (first["key"], first["params"]))
        self.assertEqual(len(self.web.uploads), 3)
        self.assertEqual(self.names(), ["a.opaque.png"])

    def test_tapnow_lost_task_is_kept(self) -> None:
        self.sign_in()
        self.web.tool = {"get_task": {"isError": True, "code": "task.not_found", "detail": ""}}
        run = ("--provider", "tapnow", "--yes", "--only", "a")
        for _ in range(2):
            self.assertIn("--resubmit", self.split(*run, code=1))
        self.assertEqual(len(self.web.created), 1)
        self.web.tool = {}
        self.split(*run, "--resubmit")
        self.assertEqual(len(self.web.created), 2)

    def test_api_unconfirmed_submit_stops(self) -> None:
        run = ("--provider", "api", "--yes", "--only", "a")
        self.web.api_reply = (500, {})
        self.assertIn("可能已经生成并扣费", self.split(*run, code=1))
        count = len(self.web.api_requests)
        self.assertIn("--resubmit", self.split(*run, code=1))
        self.assertEqual(len(self.web.api_requests), count)

    def test_api(self) -> None:
        self.split("--provider", "api", "--yes", "--resolution", "1k")
        self.assertEqual(self.names(), ["a.png", "b.png"])
        _, headers, body = self.web.api_requests[0]
        self.assertEqual(body.count(b'name="image[]"'), 3)
        for text in (b'name="background"\r\n\r\ntransparent', b'name="size"\r\n\r\n1024x1024', b'name="model"\r\n\r\nimg-a', "部件：头发a".encode()):
            self.assertIn(text, body)

    def test_api_results(self) -> None:
        run = ("--provider", "api", "--yes", "--only", "a", "--force")
        self.web.api_reply = (200, {"data": [{"url": self.web.url + "/flat.jpg"}]})
        self.split(*run)
        self.assertEqual(self.names(), ["a.opaque.png"])
        for status, reply, kept in (
            (400, {"error": {"message": "bad size " + API_KEY}}, False), (500, {}, True),
            (302, "https://evil.example/", False), (408, {}, True), (200, {"data": [{"url": "https://127.0.0.1/x.png"}]}, True),
            (200, {"data": [{"url": self.web.url + "/broken.png"}]}, True),
        ):
            with self.subTest(status=status, reply=reply):
                self.web.api_reply = (status, reply)
                text = self.split(*run, "--resubmit", code=1)
                self.assertNotIn(API_KEY, text)
                self.assertEqual("a" in self.ledger(), kept)
        self.assertEqual(self.names(), ["a.opaque.png"])  # 失败时保留原有结果

    def test_interrupt_and_bad_ledger(self) -> None:
        with mock.patch.object(gen_run.UpdreamSource, "_wait", side_effect=KeyboardInterrupt):
            self.assertIn("已中断", self.split("--yes", code=130))
        self.assertIn("a", self.ledger())
        (self.gen / ".tasks.json").write_text("{坏")
        self.assertIn("无法读取提交记录", self.split("--yes", code=1))
        self.assertEqual(len(self.cli_calls("generate")), 1)


class SetupTest(unittest.TestCase):
    def test_studio_needs_no_extra_packages(self) -> None:
        import subprocess

        code = ("import sys\nfor n in ('numpy','cv2','PIL','scipy','psd_tools'): sys.modules[n]=None\n"
                f"sys.argv=['wallpaper.py','studio','--help']\nimport runpy\nrunpy.run_path({str(TOOLS_DIR / 'wallpaper.py')!r}, run_name='__main__')")
        done = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode())


if __name__ == "__main__":
    unittest.main(verbosity=2)
