"""Zipzi 实时编辑后端测试套件（unittest）。

1. 协议与 HTTP 安全测试：不依赖 zipzi，使用假 Rig 验证 MCP 与本机 HTTP 服务。
2. 真实 SDK 集成测试：存在 zipzi 与示例文件时，复制 fox_girl.zipzi 到临时目录并用
   zipzi.local() 打开测试（绝不使用 zipzi.connect() 触碰正在运行的编辑器）。
"""

from __future__ import annotations

from array import array
import base64
import gzip
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Any

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import zipzi_core  # noqa: E402
from zipzi_core import Rig, RigError  # noqa: E402
import zipzi_live  # noqa: E402
import zipzi_mcp  # noqa: E402

try:
    import zipzi
    from zipzi.docs import recipes as R
except ImportError:
    zipzi = None  # type: ignore[assignment]
    R = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent
FOX_ZIPZI = REPO_ROOT / "example_fox" / "fox_girl.zipzi"

# 1x1 有效 PNG 字节，供假 Rig 测试 zipzi_render
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class FakeRig:
    """不依赖 zipzi 的替身对象，用于验证 MCP 协议与 HTTP 网关。"""

    def __init__(self, *, running: bool = True, fail_once_disconnect: bool = False) -> None:
        self.running = running
        self.fail_once_disconnect = fail_once_disconnect
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.version = "v1"

    def close(self) -> None:
        pass

    def _check(self, name: str, kwargs: dict[str, Any]) -> None:
        self.calls.append((name, kwargs))
        if not self.running:
            raise RigError("NOT_RUNNING", "Zipzi 编辑器未运行。", 503)
        if self.fail_once_disconnect:
            self.fail_once_disconnect = False
            raise ConnectionResetError("模拟连接断开")

    def status(self) -> dict[str, Any]:
        self._check("status", {})
        return {
            "running": True,
            "sessions": [{"session": "s1", "version": self.version, "path": "/tmp/demo.zipzi", "dirty": False}],
        }

    def motions(self, session: str | None = None) -> dict[str, Any]:
        self._check("motions", {"session": session})
        return {"session": "s1", "version": self.version, "motions": [{"id": "m1", "name": "待机", "duration": 4.0, "fps": 30.0, "looping": True}]}

    def constraints(self, kind: str | None = None, match: str | None = None, session: str | None = None) -> dict[str, Any]:
        self._check("constraints", {"kind": kind, "match": match, "session": session})
        items = [
            {"id": f"c{i}", "name": f"物理/项{i}", "kind": "physics", "target": "b0", "bones": ["b0"], "setup": {"damping": 0.5}}
            for i in range(125)
        ]
        if match:
            items = [x for x in items if match in x["name"]]
        return {"session": "s1", "version": self.version, "constraints": items}

    def bones(self, match: str | None = None, session: str | None = None) -> dict[str, Any]:
        self._check("bones", {"match": match, "session": session})
        items = [
            {"id": f"b{i}", "parent": None, "name": f"骨{i}", "setup": {"x": 0.0, "y": 0.0, "rotation": 0.0, "scale_x": 1.0, "scale_y": 1.0, "shear_x": 0.0, "shear_y": 0.0, "length": 10.0}}
            for i in range(130)
        ]
        if match:
            items = [x for x in items if match in x["name"]]
        return {"session": "s1", "version": self.version, "bones": items}

    def edit(self, version: str, label: str, constraints: Any = None, bones: Any = None, session: str | None = None) -> dict[str, Any]:
        self._check("edit", {"version": version, "label": label, "constraints": constraints, "bones": bones, "session": session})
        if version != self.version:
            raise RigError("STALE", zipzi_core.STALE_MESSAGE, 409)
        self.version = "v2"
        return {"session": "s1", "version": self.version, "changed": [{"kind": "constraint", "name": "物理/项0", "before": {"damping": 0.5}, "after": {"damping": 0.8}}], "undo": 1, "redo": 0}

    def undo(self, version: str, session: str | None = None) -> dict[str, Any]:
        self._check("undo", {"version": version, "session": session})
        if version != self.version:
            raise RigError("STALE", zipzi_core.STALE_MESSAGE, 409)
        self.version = "v3"
        return {"session": "s1", "version": self.version, "undo": 0, "redo": 1}

    def redo(self, version: str, session: str | None = None) -> dict[str, Any]:
        self._check("redo", {"version": version, "session": session})
        if version != self.version:
            raise RigError("STALE", zipzi_core.STALE_MESSAGE, 409)
        self.version = "v4"
        return {"session": "s1", "version": self.version, "undo": 1, "redo": 0}

    def save_as(self, version: str, path: str, session: str | None = None) -> dict[str, Any]:
        self._check("save_as", {"version": version, "path": path, "session": session})
        return {"session": "s1", "version": self.version, "path": path, "message": "已另存为新文件。"}

    def measure(self, motion: str, start: float = 0.0, seconds: float = 4.0, match: str | None = None, names: Any = None, fps: float = 20.0, session: str | None = None) -> dict[str, Any]:
        self._check("measure", {"motion": motion, "start": start, "seconds": seconds, "match": match, "names": names, "fps": fps, "session": session})
        return {"session": "s1", "version": self.version, "motion": motion, "start": start, "seconds": seconds, "fps": fps, "frames": 80, "bones": []}

    def render_png(self, motion: str, time: float, width: int = 800, session: str | None = None) -> dict[str, Any]:
        self._check("render_png", {"motion": motion, "time": time, "width": width, "session": session})
        return {"session": "s1", "version": self.version, "motion": motion, "time": time, "width": 800, "height": 450, "png": _TINY_PNG}

    def model(self, session: str | None = None) -> dict[str, Any]:
        self._check("model", {"session": session})
        return {
            "session": "s1",
            "version": self.version,
            "path": "/tmp/demo.zipzi",
            "dirty": False,
            "undo": 0,
            "redo": 0,
            "view": [-100.0, 0.0, 100.0, 100.0],
            "motions": [],
            "constraints": [],
            "bones": [],
            "meshes": [{"id": "mesh1", "name": "M1", "tex": "tex1", "blend": "normal", "uv": "AAAA", "idx": "AAAA", "pad": "x" * 2048}],
            "warnings": [],
        }

    def texture(self, asset_id: str, session: str | None = None) -> bytes:
        self._check("texture", {"asset_id": asset_id, "session": session})
        return b"RIFF\x10\x00\x00\x00WEBPfake"

    def pose(self, motion: str, start: float = 0.0, seconds: float = 8.0, fps: float = 20.0, version: str | None = None, session: str | None = None) -> dict[str, Any]:
        self._check("pose", {"motion": motion, "start": start, "seconds": seconds, "fps": fps, "version": version, "session": session})
        return {
            "session": "s1",
            "version": self.version,
            "fps": fps,
            "frames": 10,
            "scale": 8.0,
            "sets": [[0, 1]],
            "pos": "A" * 2048,
            "alpha": "AAAA",
            "clips": [],
            "bones": "AAAA",
            "order": [[0, [0]]],
        }


class TestMcpProtocol(unittest.TestCase):
    """不依赖 zipzi 的 MCP 协议、工具规范与重连行为测试。"""

    def test_initialize_negotiation_and_notifications(self) -> None:
        connect_count = 0

        def connector() -> FakeRig:
            nonlocal connect_count
            connect_count += 1
            return FakeRig()

        srv = zipzi_mcp.McpServer(connector=connector)
        try:
            for ver in ("2025-06-18", "2025-03-26", "2024-11-05"):
                resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": ver}})
                self.assertIsNotNone(resp)
                self.assertEqual(resp["result"]["protocolVersion"], ver)

            # 不认识的版本协商回最新
            resp_unknown = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}})
            self.assertEqual(resp_unknown["result"]["protocolVersion"], "2025-06-18")

            # notifications/* 不回复
            self.assertIsNone(srv.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))
            self.assertIsNone(srv.handle_message({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}))

            # ping 与 tools/list 都不应触发编辑器连接
            self.assertEqual(srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"], {})
            listed = srv.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})["result"]["tools"]
            self.assertEqual(connect_count, 0)

            expected_names = {
                "zipzi_status", "zipzi_motions", "zipzi_constraints", "zipzi_bones",
                "zipzi_edit", "zipzi_undo", "zipzi_redo", "zipzi_save_as",
                "zipzi_measure", "zipzi_render",
            }
            self.assertEqual({t["name"] for t in listed}, expected_names)
            for tool in listed:
                self.assertIs(tool["inputSchema"].get("additionalProperties"), False)
                ann = tool.get("annotations") or {}
                self.assertIn("readOnlyHint", ann)
                self.assertIn("destructiveHint", ann)
        finally:
            srv.close()

    def test_protocol_errors_and_tool_errors(self) -> None:
        fake = FakeRig()
        srv = zipzi_mcp.McpServer(connector=lambda: fake)
        try:
            # 坏 JSON -> -32700
            bad_json = json.loads(srv.handle_line("{not json") or "{}")
            self.assertEqual(bad_json["error"]["code"], -32700)

            # 未知方法 -> -32601
            unk = srv.handle_message({"jsonrpc": "2.0", "id": 10, "method": "unknown/method"})
            self.assertEqual(unk["error"]["code"], -32601)

            # 坏参数 -> -32602
            bad_call = srv.handle_message({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "no_such_tool"}})
            self.assertEqual(bad_call["error"]["code"], -32602)
            bad_extra = srv.handle_message({"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "zipzi_status", "arguments": {"oops": 1}}})
            self.assertEqual(bad_extra["error"]["code"], -32602)
            bad_missing = srv.handle_message({"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "zipzi_undo", "arguments": {}}})
            self.assertEqual(bad_missing["error"]["code"], -32602)

            # 工具执行失败应返回 isError: True，而非协议错误
            stale = srv.handle_message({
                "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                "params": {"name": "zipzi_undo", "arguments": {"version": "old_ver"}},
            })
            self.assertIn("result", stale)
            self.assertNotIn("error", stale)
            self.assertTrue(stale["result"]["isError"])
            err_payload = json.loads(stale["result"]["content"][0]["text"])
            self.assertEqual(err_payload["error"]["code"], "STALE")
        finally:
            srv.close()

    def test_truncation_render_and_reconnect_without_write_retry(self) -> None:
        instances: list[FakeRig] = []

        def connector() -> FakeRig:
            inst = FakeRig(fail_once_disconnect=(len(instances) == 0))
            instances.append(inst)
            return inst

        srv = zipzi_mcp.McpServer(connector=connector)
        try:
            # 第一次写操作遇到断线：必须报错且不能自动重送
            res1 = srv.handle_message({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "zipzi_edit", "arguments": {"version": "v1", "label": "测试", "constraints": []}},
            })
            self.assertTrue(res1["result"]["isError"])
            self.assertEqual(len(instances), 1)
            self.assertEqual(len(instances[0].calls), 1)

            # 下一次调用自动重连到新实例
            res2 = srv.handle_message({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "zipzi_bones", "arguments": {}},
            })
            self.assertEqual(len(instances), 2)
            self.assertFalse(res2["result"].get("isError", False))
            body = json.loads(res2["result"]["content"][0]["text"])
            self.assertEqual(len(body["bones"]), 100)
            self.assertEqual(body["total"], 130)
            self.assertIn("match", body["hint"])

            # zipzi_render 返回 image content
            res3 = srv.handle_message({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "zipzi_render", "arguments": {"motion": "待机", "time": 0.5}},
            })
            content = res3["result"]["content"]
            self.assertEqual(content[0]["type"], "image")
            self.assertEqual(content[0]["mimeType"], "image/png")
            self.assertEqual(base64.b64decode(content[0]["data"]), _TINY_PNG)
        finally:
            srv.close()

    def test_stdio_stream_only_protocol_messages(self) -> None:
        stdin = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
            + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "zipzi_status", "arguments": {}}}) + "\n"
        )
        stdout = io.StringIO()
        code = zipzi_mcp.serve_stdio(stdin, stdout, connector=lambda: FakeRig())
        self.assertEqual(code, 0)
        lines = [ln for ln in stdout.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["id"], 1)
        self.assertEqual(json.loads(lines[1])["id"], 2)

    def test_deeply_nested_json_returns_parse_error_and_continues(self) -> None:
        deep_line = "[" * 200000
        ping_line = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"})
        stdin = io.StringIO(deep_line + "\n" + ping_line + "\n")
        stdout = io.StringIO()
        code = zipzi_mcp.serve_stdio(stdin, stdout, connector=lambda: FakeRig())
        self.assertEqual(code, 0)
        lines = [ln for ln in stdout.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        first = json.loads(lines[0])
        second = json.loads(lines[1])
        self.assertEqual(first["error"]["code"], -32700)
        self.assertEqual(second["id"], 99)
        self.assertEqual(second["result"], {})

    def test_subprocess_utf8_under_non_utf8_locale(self) -> None:
        mcp_script = Path(__file__).resolve().parent / "zipzi_mcp.py"
        env = dict(os.environ)
        env["LC_ALL"] = "en_US.ISO8859-1"
        env["LANG"] = "en_US.ISO8859-1"
        env["PYTHONUTF8"] = "0"
        payload = (
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, ensure_ascii=False)
            + "\n"
            + json.dumps(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "右长发6", "arguments": {}}},
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
        proc = subprocess.run(
            [sys.executable, "-I", str(mcp_script)],
            input=payload,
            capture_output=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        self.assertNotIn(b"\r\n", proc.stdout)
        lines = [ln for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        listed = json.loads(lines[0])
        self.assertIn("骨骼", listed["result"]["tools"][2]["description"])
        err = json.loads(lines[1])
        self.assertEqual(err["error"]["code"], -32602)
        self.assertIn("右长发6", err["error"]["message"])


class TestHttpSecurityAndApi(unittest.TestCase):
    """不依赖 zipzi 的 HTTP 安全防护、静态文件边界、gzip 与接口分发测试。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.page_dir = Path(self._tmp.name) / "page"
        self.page_dir.mkdir()
        (self.page_dir / "index.html").write_text("<h1>ok</h1>", encoding="utf-8")
        (self.page_dir / ".secret").write_text("hidden", encoding="utf-8")
        outside = Path(self._tmp.name) / "outside.txt"
        outside.write_text("nope", encoding="utf-8")
        (self.page_dir / "escape.txt").symlink_to(outside)

        self.fake = FakeRig()
        self.server = zipzi_live.open_server(0, self.page_dir, connector=lambda: self.fake)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        include_default_host: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        hdrs: dict[str, str] = {}
        if include_default_host:
            hdrs["Host"] = self.server.netloc
        if headers:
            hdrs.update(headers)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for k, v_hdr in hdrs.items():
                conn.putheader(k, v_hdr)
            conn.endheaders(body)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): val for k, val in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def test_security_guards(self) -> None:
        # 1. 错误 Host -> 403
        st, _, data = self._req("GET", "/api/status", headers={"Host": "evil.example:47720"}, include_default_host=False)
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(data)["error"]["code"], "FORBIDDEN")

        # 2. 跨站 Sec-Fetch-Site -> 403
        st, _, _ = self._req("GET", "/api/status", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(st, 403)

        # 3. POST 缺少/错误 Origin -> 403
        raw = b'{"version":"v1"}'
        st, _, _ = self._req("POST", "/api/undo", body=raw, headers={"Content-Type": "application/json", "Content-Length": str(len(raw))})
        self.assertEqual(st, 403)
        st, _, _ = self._req("POST", "/api/undo", body=raw, headers={"Origin": "http://evil.example", "Content-Type": "application/json", "Content-Length": str(len(raw))})
        self.assertEqual(st, 403)

        # 4. POST 错误 Content-Type -> 415
        st, _, _ = self._req("POST", "/api/undo", body=raw, headers={"Origin": self.server.origin, "Content-Type": "text/plain", "Content-Length": str(len(raw))})
        self.assertEqual(st, 415)

        # 5. POST 缺 Content-Length 或带 Transfer-Encoding -> 411
        st, _, _ = self._req("POST", "/api/undo", body=b"", headers={"Origin": self.server.origin, "Content-Type": "application/json"})
        self.assertEqual(st, 411)
        st, _, _ = self._req("POST", "/api/undo", body=raw, headers={"Origin": self.server.origin, "Content-Type": "application/json", "Content-Length": str(len(raw)), "Transfer-Encoding": "chunked"})
        self.assertEqual(st, 411)

        # 6. POST 超过 256 KB -> 413
        too_big = str(zipzi_live.MAX_BODY + 1)
        st, _, data = self._req("POST", "/api/undo", body=b"", headers={"Origin": self.server.origin, "Content-Type": "application/json", "Content-Length": too_big})
        self.assertEqual(st, 413)
        self.assertEqual(json.loads(data)["error"]["code"], "TOO_LARGE")

        # 7. 静态文件路径穿越、隐藏文件、符号链接越界 -> 404
        for bad_path in ("/../outside.txt", "/.secret", "/escape.txt", "/%2e%2e/outside.txt"):
            st, _, _ = self._req("GET", bad_path)
            self.assertEqual(st, 404, bad_path)

        # 正常静态文件 -> 200
        st, hdrs, data = self._req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"<h1>ok</h1>", data)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

    def test_status_when_not_running_and_missing_page_dir(self) -> None:
        self.fake.running = False
        st, _, data = self._req("GET", "/api/status")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data), {"running": False, "sessions": []})

        # 页面目录不存在时服务仍可启动且 /api/* 正常
        missing_dir = Path(self._tmp.name) / "not_created_yet"
        srv2 = zipzi_live.open_server(0, missing_dir, connector=lambda: FakeRig())
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            conn = http.client.HTTPConnection(srv2.server_address[0], srv2.server_address[1], timeout=5)
            conn.request("GET", "/api/status", headers={"Host": srv2.netloc})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertTrue(json.loads(resp.read())["running"])
            conn.close()
        finally:
            srv2.shutdown()
            srv2.server_close()
            t2.join(timeout=2)

    def test_api_endpoints_and_gzip(self) -> None:
        # GET /api/model + gzip
        st, hdrs, data = self._req("GET", "/api/model", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        model = json.loads(gzip.decompress(data))
        self.assertEqual(model["session"], "s1")

        # GET /api/texture
        st, hdrs, data = self._req("GET", "/api/texture?id=tex1")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("content-type"), "image/webp")
        self.assertTrue(data.startswith(b"RIFF"))

        # POST /api/pose + gzip
        pose_body = json.dumps({"motion": "待机", "start": 0, "seconds": 1, "fps": 10}).encode("utf-8")
        st, hdrs, data = self._req(
            "POST", "/api/pose", body=pose_body,
            headers={
                "Origin": self.server.origin,
                "Content-Type": "application/json",
                "Content-Length": str(len(pose_body)),
                "Accept-Encoding": "gzip",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        pose = json.loads(gzip.decompress(data))
        self.assertEqual(pose["frames"], 10)

        # POST /api/edit -> /api/undo -> /api/redo -> /api/save-as
        for path, payload in (
            ("/api/edit", {"version": "v1", "label": "调参", "constraints": []}),
            ("/api/undo", {"version": "v2"}),
            ("/api/redo", {"version": "v3"}),
            ("/api/save-as", {"version": "v4", "path": "/tmp/out.zipzi"}),
        ):
            raw = json.dumps(payload).encode("utf-8")
            st, _, data = self._req(
                "POST", path, body=raw,
                headers={
                    "Origin": self.server.origin,
                    "Content-Type": "application/json",
                    "Content-Length": str(len(raw)),
                },
            )
            self.assertEqual(st, 200, f"{path} -> {data!r}")


@unittest.skipUnless(zipzi is not None and FOX_ZIPZI.is_file(), "缺少 zipzi SDK 或 example_fox/fox_girl.zipzi")
class TestZipziRealLocal(unittest.TestCase):
    """使用 zipzi.local() 对 fox_girl.zipzi 临时副本进行真实端到端测试。"""

    _tmp: tempfile.TemporaryDirectory[str]
    _rt: Any
    _rig: Rig
    _copy_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls._copy_path = Path(cls._tmp.name) / "fox_copy.zipzi"
        shutil.copy2(FOX_ZIPZI, cls._copy_path)
        cls._rt = zipzi.local()
        cls._rt.__enter__()
        R.open_or_attach(cls._rt, cls._copy_path)
        cls._rig = Rig(cls._rt)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls._rig.close()
        finally:
            try:
                cls._rt.close()
            finally:
                cls._tmp.cleanup()

    def test_01_read_pagination_and_model(self) -> None:
        st = self._rig.status()
        self.assertTrue(st["running"])
        self.assertEqual(len(st["sessions"]), 1)

        mots = self._rig.motions()
        self.assertTrue(any(m["name"] == "壁纸待机30秒" for m in mots["motions"]))

        # 确认分页有效：狐耳模型有 307 根骨（超过单页 256）
        bones = self._rig.bones()
        self.assertGreater(len(bones["bones"]), 256)

        model = self._rig.model()
        self.assertEqual(len(model["bones"]), len(bones["bones"]))
        self.assertEqual(len(model["meshes"]), 178)
        screen_meshes = [m for m in model["meshes"] if m["blend"] == "screen"]
        self.assertEqual(len(screen_meshes), 7)

        # 贴图 WebP 与缓存
        tex_id = next(m["tex"] for m in model["meshes"] if m["tex"])
        webp1 = self._rig.texture(tex_id)
        webp2 = self._rig.texture(tex_id)
        self.assertEqual(webp1[:4], b"RIFF")
        self.assertEqual(webp1[8:12], b"WEBP")
        self.assertEqual(webp1, webp2)

    def test_02_edit_physics_undo_redo_and_stale_rejected(self) -> None:
        before_all = self._rig.constraints(kind="physics")
        v0 = before_all["version"]
        target_name = before_all["constraints"][0]["name"]
        other_name = before_all["constraints"][1]["name"]
        old_damping = before_all["constraints"][0]["setup"]["damping"]
        old_strength = before_all["constraints"][0]["setup"]["strength"]
        other_setup = dict(before_all["constraints"][1]["setup"])
        new_damping = round(0.25 if abs(old_damping - 0.25) > 0.05 else 0.75, 4)

        # 修改单个物理约束：只变指定项，且只有一个撤销步
        res = self._rig.edit(
            version=v0,
            label="测试修改物理",
            constraints=[{"names": [target_name], "set": {"damping": new_damping}, "scale": {"strength": 0.5}}],
        )
        v1 = res["version"]
        self.assertNotEqual(v1, v0)
        self.assertEqual(res["undo"], 1)
        self.assertEqual(len(res["changed"]), 1)
        self.assertEqual(res["changed"][0]["name"], target_name)
        self.assertEqual(set(res["changed"][0]["after"].keys()), {"damping", "strength"})

        after_all = self._rig.constraints(kind="physics")
        by_name = {c["name"]: c["setup"] for c in after_all["constraints"]}
        self.assertAlmostEqual(by_name[target_name]["damping"], new_damping, places=3)
        self.assertAlmostEqual(by_name[target_name]["strength"], round(old_strength * 0.5, 4), places=2)
        self.assertEqual(by_name[other_name], other_setup)

        # 无变化不写入、不增撤销步
        noop = self._rig.edit(
            version=v1,
            label="空改动",
            constraints=[{"names": [target_name], "scale": {"strength": 1.0}}],
        )
        self.assertEqual(noop["changed"], [])
        self.assertEqual(noop["version"], v1)
        self.assertEqual(noop["undo"], 1)

        # 过期 version 被拒，且不修改内容
        with self.assertRaises(RigError) as ctx:
            self._rig.edit(
                version=v0,
                label="过期修改",
                constraints=[{"names": [target_name], "set": {"damping": 0.1}}],
            )
        self.assertEqual(ctx.exception.code, "STALE")
        self.assertEqual(ctx.exception.message, zipzi_core.STALE_MESSAGE)
        check_stale = {c["name"]: c["setup"] for c in self._rig.constraints(kind="physics")["constraints"]}
        self.assertAlmostEqual(check_stale[target_name]["damping"], new_damping, places=3)

        # 撤销后完全还原
        u = self._rig.undo(version=v1)
        self.assertEqual(u["undo"], 0)
        self.assertEqual(u["redo"], 1)
        restored = {c["name"]: c["setup"] for c in self._rig.constraints(kind="physics")["constraints"]}
        self.assertEqual(restored[target_name], before_all["constraints"][0]["setup"])

        # 重做后再撤销还原干净状态
        r_res = self._rig.redo(version=u["version"])
        self.assertEqual(r_res["undo"], 1)
        u2 = self._rig.undo(version=r_res["version"])
        self.assertEqual(u2["undo"], 0)

    def test_03_atomic_batch_reject_leaves_nothing_changed(self) -> None:
        before = self._rig.constraints(kind="physics")
        v0 = before["version"]
        valid_name = before["constraints"][0]["name"]

        # 批次中第一项合法，第二项越界 -> 全部不改
        bad_cases = [
            [{"names": [valid_name], "set": {"damping": 0.4}}, {"names": [valid_name], "set": {"damping": 1.5}}],
            [{"names": [valid_name], "set": {"damping": 0.4}}, {"names": ["根本不存在的约束"], "set": {"damping": 0.5}}],
            [{"names": [valid_name], "set": {"damping": True}}],
            [{"names": [valid_name], "set": {"damping": 0.4}, "add": {"damping": 0.1}}],
            [{"names": [valid_name], "set": {"nonexistent_key": 1.0}}],
        ]
        for items in bad_cases:
            with self.assertRaises(RigError):
                self._rig.edit(version=v0, label="应整批失败", constraints=items)
            after = self._rig.constraints(kind="physics")
            self.assertEqual(after["version"], v0)
            self.assertEqual(after["constraints"][0]["setup"], before["constraints"][0]["setup"])

    def test_04_edit_bone_changes_sampled_position_and_undo_restores(self) -> None:
        bones_before = self._rig.bones()
        v0 = bones_before["version"]
        # 挑一根非 root 且有长度的骨骼
        target = next(b for b in bones_before["bones"] if b["parent"] is not None and b["setup"]["length"] > 1.0)
        bname = target["name"]

        m_before = self._rig.measure(motion="壁纸待机30秒", start=0.0, seconds=0.5, fps=10, names=[bname])
        edit_res = self._rig.edit(
            version=v0,
            label="移动骨骼测试",
            bones=[{"names": [bname], "add": {"x": 80.0, "y": 50.0}}],
        )
        m_after = self._rig.measure(motion="壁纸待机30秒", start=0.0, seconds=0.5, fps=10, names=[bname])
        dx = abs(m_after["bones"][0]["x_mean"] - m_before["bones"][0]["x_mean"])
        dy = abs(m_after["bones"][0]["y_mean"] - m_before["bones"][0]["y_mean"])
        self.assertGreater(dx + dy, 1.0)

        # 撤销后位置与 setup 完全恢复
        self._rig.undo(version=edit_res["version"])
        m_restored = self._rig.measure(motion="壁纸待机30秒", start=0.0, seconds=0.5, fps=10, names=[bname])
        self.assertEqual(m_restored["bones"][0], m_before["bones"][0])

    def test_05_pose_array_lengths_and_speed(self) -> None:
        model = self._rig.model()
        t0 = time.perf_counter()
        pose = self._rig.pose(motion="壁纸待机30秒", start=4.0, seconds=8.0, fps=20, version=model["version"])
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 3.0, f"160 帧 pose 耗时 {elapsed:.2f}s，超过 3 秒目标")

        n_frames = pose["frames"]
        n_meshes = len(model["meshes"])
        n_bones = len(model["bones"])
        self.assertEqual(n_frames, 160)
        self.assertEqual(len(pose["sets"]), n_meshes)

        # 校验 pos int16 总长度
        pos_raw = base64.b64decode(pose["pos"])
        self.assertEqual(len(pos_raw) % 2, 0)
        total_int16 = len(pos_raw) // 2
        expected_int16 = 0
        for mesh, (offset, count) in zip(model["meshes"], pose["sets"]):
            self.assertEqual(offset, expected_int16)
            self.assertIn(count, (1, n_frames))
            uv_bytes = base64.b64decode(mesh["uv"])
            v_count = len(uv_bytes) // 8  # 每个顶点 2 个 float32
            expected_int16 += count * v_count * 2
        self.assertEqual(total_int16, expected_int16)

        # 校验 alpha uint8 长度 = frames * meshes
        alpha_raw = base64.b64decode(pose["alpha"])
        self.assertEqual(len(alpha_raw), n_frames * n_meshes)

        # 校验 clips float32 长度 = frames * n * 2
        for clip in pose["clips"]:
            p_raw = base64.b64decode(clip["p"])
            self.assertEqual(len(p_raw), n_frames * clip["n"] * 2 * 4)

        # 校验 bones float32 长度 = frames * bones * 4
        bones_raw = base64.b64decode(pose["bones"])
        self.assertEqual(len(bones_raw), n_frames * n_bones * 4 * 4)

        # 校验 order
        self.assertTrue(pose["order"])
        self.assertEqual(pose["order"][0][0], 0)
        for _, mesh_order in pose["order"]:
            self.assertTrue(all(0 <= idx < n_meshes for idx in mesh_order))

    def test_06_save_as_refuses_overwrite_and_creates_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src_copy = Path(td) / "src.zipzi"
            existing = Path(td) / "existing.zipzi"
            new_out = Path(td) / "saved_new.zipzi"
            shutil.copy2(FOX_ZIPZI, src_copy)
            existing.write_bytes(b"keep-me")

            with zipzi.local() as rt:
                R.open_or_attach(rt, src_copy)
                rig = Rig(rt)
                ver = rig.status()["sessions"][0]["version"]

                # 已存在文件一律拒绝
                with self.assertRaises(RigError) as ctx:
                    rig.save_as(version=ver, path=str(existing))
                self.assertEqual(ctx.exception.code, "ALREADY_EXISTS")
                self.assertEqual(existing.read_bytes(), b"keep-me")

                # 非绝对路径 / 非 .zipzi 拒绝
                with self.assertRaises(RigError):
                    rig.save_as(version=ver, path="relative.zipzi")
                with self.assertRaises(RigError):
                    rig.save_as(version=ver, path=str(Path(td) / "bad.txt"))

                # 另存为新文件成功，且说明编辑器切换到新文件
                saved = rig.save_as(version=ver, path=str(new_out))
                self.assertTrue(new_out.is_file())
                self.assertGreater(new_out.stat().st_size, 1000)
                self.assertIn("新文件", saved["message"])
                # 保存后 job.wait() 已完成，后续操作不应 PROJECT_BUSY
                st_after = rig.status()
                self.assertEqual(Path(st_after["sessions"][0]["path"]).resolve(), new_out.resolve())
                rig.close()

    def test_07_render_png_valid(self) -> None:
        res = self._rig.render_png(motion="壁纸待机30秒", time=4.0, width=320)
        png = res["png"]
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(res["width"] % 2, 0)
        self.assertEqual(res["height"] % 2, 0)
        if Image is not None:
            im = Image.open(io.BytesIO(png))
            im.load()
            self.assertEqual(im.size, (res["width"], res["height"]))

    def test_08_texture_cache_invalidates_on_image_replace(self) -> None:
        with zipzi.local() as rt:
            sess = rt.sessions.create()
            _, _, asset_id = R.create_scene(sess)
            rig = Rig(rt)
            try:
                gen_before = sess.version.generation
                webp_red = rig.texture(asset_id)
                # 同版本再次读取直接命中缓存
                self.assertEqual(rig.texture(asset_id), webp_red)
                self.assertIn(sess.id, rig._asset_resources)

                # 在同一文档内替换贴图内容（generation 不变，但 content.resource 变化）
                with rt.blob(4) as upload:
                    upload.append(0, bytes((0, 255, 0, 255)))
                    upload.seal()
                    with sess.draft("替换贴图为绿色") as draft:
                        draft.replace_image_blob(asset_id, upload, width=1, height=1)
                self.assertEqual(sess.version.generation, gen_before)

                webp_green = rig.texture(asset_id)
                self.assertNotEqual(webp_green, webp_red)
                if Image is not None:
                    r0, g0, b0, _ = Image.open(io.BytesIO(webp_red)).convert("RGBA").getpixel((0, 0))
                    r1, g1, b1, _ = Image.open(io.BytesIO(webp_green)).convert("RGBA").getpixel((0, 0))
                    self.assertGreater(r0, 200)
                    self.assertLess(g0, 50)
                    self.assertLess(r1, 50)
                    self.assertGreater(g1, 200)

                # 撤销换图后恢复旧图
                sess.undo(expected=sess.version)
                self.assertEqual(rig.texture(asset_id), webp_red)
            finally:
                rig.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
