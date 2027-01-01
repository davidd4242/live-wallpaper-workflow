"""本机服务：打开检查台页面，并让“生图设置”可以登录和保存。

只监听 127.0.0.1，只用标准库。密钥不会出现在回应和终端输出里。
"""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import mimetypes
import socket
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from gen_settings import GenError, Settings

HOST = "127.0.0.1"
DEFAULT_PORT = 47700
PORT_TRIES = 20
MAX_BODY = 64 * 1024
TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8", ".txt": "text/plain; charset=utf-8", ".wasm": "application/wasm",
    ".svg": "image/svg+xml", ".webp": "image/webp", ".png": "image/png",
}

RESULT_PAGE = """<!doctype html><html lang="zh-Hans"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title}</title><style>:root{{color-scheme:light dark}}body{{font:16px/1.6 system-ui,sans-serif;max-width:32rem;margin:20vh auto;padding:0 1.5rem}}h1{{font-size:1.4rem}}</style>
<h1>{title}</h1><p>{text}</p></html>"""


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, page: Path, settings: Settings) -> None:
        self.page = page.resolve()
        self.settings = settings
        super().__init__((HOST, port), Handler)
        self.netloc = f"{HOST}:{self.server_address[1]}"
        self.origin = f"http://{self.netloc}"

    def handle_error(self, request: Any, client_address: Any) -> None:
        # 浏览器中途断开很常见；其他错误也不打印内容，避免带出登录资料。
        kind = sys.exc_info()[0]
        if kind and not issubclass(kind, (ConnectionError, TimeoutError, socket.timeout)):
            print(f"[studio] 处理请求时出错：{kind.__name__}", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    server: StudioServer
    server_version = "LiveWallpaperStudio"
    sys_version = ""
    timeout = 60

    def log_message(self, *args: Any) -> None:
        """不记录请求：登录回调的网址含有一次性授权码。"""

    # ---- 回应 ----
    def _reply(self, status: int, kind: str, body: bytes, extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        for name, value in {
            "Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", **(extra or {}),
        }.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data: Any, status: int = 200) -> None:
        self._reply(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _fail(self, error: GenError) -> None:
        self._json({"error": {"code": error.code, "message": str(error)}}, error.status)

    def send_error(self, code: int, message: Optional[str] = None, explain: Optional[str] = None) -> None:
        self._json({"error": {"code": "BAD_REQUEST", "message": "请求无效。"}}, int(code))

    # ---- 请求 ----
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        self._guard(self._get)

    def do_POST(self) -> None:
        self._guard(self._post)

    def _guard(self, run: Any) -> None:
        try:
            # 只认自己的地址，防止别的网站把域名指到本机后读取设置。
            if self.headers.get_all("Host") != [self.server.netloc]:
                raise GenError("FORBIDDEN", "请使用终端中显示的地址打开。", 403)
            run()
        except GenError as error:
            self._fail(error)
        except (ConnectionError, socket.timeout):
            raise
        except Exception as error:
            print(f"[studio] 处理请求时出错：{type(error).__name__}", file=sys.stderr)
            self._fail(GenError("INTERNAL", "本机服务出错，请重新启动 studio 后再试。", 500))

    def _get(self) -> None:
        parts = urlsplit(self.path)
        if parts.path == "/oauth/tapnow/callback":
            return self._callback(dict(parse_qsl(parts.query)))
        if not parts.path.startswith("/api/"):
            return self._file(parts.path)
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            raise GenError("FORBIDDEN", "不接受其他网站的请求。", 403)
        settings = self.server.settings
        if parts.path == "/api/gen/state":
            return self._json(settings.state())
        if parts.path == "/api/gen/models":
            return self._json({"models": settings.models(dict(parse_qsl(parts.query)).get("provider", ""))})
        if parts.path == "/api/gen/updream/projects":
            return self._json({"projects": settings.updream.projects()})
        raise GenError("NOT_FOUND", "没有这个接口。", 404)

    def _post(self) -> None:
        if self.headers.get("Origin") != self.server.origin:
            raise GenError("FORBIDDEN", "不接受其他网站的请求。", 403)
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise GenError("INVALID_ARGUMENT", "请求格式无效。", 415)
        length = self.headers.get("Content-Length") or ""
        if not length.isdigit() or self.headers.get("Transfer-Encoding"):
            raise GenError("INVALID_ARGUMENT", "请求格式无效。", 411)
        if int(length) > MAX_BODY:
            self.close_connection = True
            raise GenError("TOO_LARGE", "请求内容过大。", 413)
        try:
            body = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            raise GenError("INVALID_ARGUMENT", "请求格式无效。")
        self._json(self._action(urlsplit(self.path).path, body))

    def _action(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        settings = self.server.settings
        if path == "/api/gen/config":
            settings.store.update(body)
        elif path == "/api/gen/updream/check":
            return settings.updream.check()
        elif path == "/api/gen/updream/login":
            return settings.updream.login(body.get("apiKey"))
        elif path == "/api/gen/tapnow/login":
            return {"authorizeUrl": settings.tapnow.start_login(self.server.origin + "/oauth/tapnow/callback")}
        elif path == "/api/gen/tapnow/logout":
            settings.tapnow.logout()
        elif path == "/api/gen/api/key":
            settings.store.set_api_key(body.get("apiKey"))
        elif path == "/api/gen/api/test":
            return settings.api.test()
        else:
            raise GenError("NOT_FOUND", "没有这个接口。", 404)
        return settings.state()

    def _callback(self, query: Dict[str, str]) -> None:
        try:
            self.server.settings.tapnow.finish_login(query)
            status, title, text = 200, "TapNow 登录完成", "可以关闭这个页面，回到生图设置。"
        except GenError as error:
            status, title, text = 400, "TapNow 登录没有完成", str(error)
        page = RESULT_PAGE.format(title=html.escape(title), text=html.escape(text))
        self._reply(status, TYPES[".html"], page.encode("utf-8"),
                    {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"})

    def _file(self, raw: str) -> None:
        missing = GenError("NOT_FOUND", "找不到这个文件。", 404)
        try:
            names = [name for name in unquote(raw, errors="strict").split("/") if name]
        except UnicodeDecodeError:
            raise missing from None
        if any(name.startswith(".") or "\\" in name or "\0" in name or ":" in name for name in names):
            raise missing
        try:
            target = self.server.page.joinpath(*names).resolve()
            if target.is_dir():
                target = (target / "index.html").resolve()
            target.relative_to(self.server.page)  # 符号链接也不能指到文件夹外
            body = target.read_bytes()
        except (OSError, ValueError):
            raise missing from None
        kind = TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._reply(200, kind, body)


def open_server(port: int, page: Path, settings: Optional[Settings] = None) -> StudioServer:
    """从指定端口开始，找到第一个可用的。port 为 0 时由系统分配。"""
    settings = settings or Settings()
    if port == 0:
        return StudioServer(0, page, settings)
    for candidate in range(port, min(port + PORT_TRIES, 65536)):
        with socket.socket() as probe:
            probe.settimeout(0.5)
            if probe.connect_ex((HOST, candidate)) == 0:
                continue  # 已有程序在用
        with contextlib.suppress(OSError):
            return StudioServer(candidate, page, settings)
    raise OSError(f"从 {port} 开始的 {PORT_TRIES} 个端口都被占用，请用 --port 指定另一个。")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="wallpaper.py studio", description="在本机打开检查台，可以使用生图设置")
    parser.add_argument("page", nargs="?", default=None, help="检查台文件夹（默认使用 tools/ 旁的 检查台/）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口（默认 {DEFAULT_PORT}，被占用时往后找）")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    page = Path(args.page) if args.page else Path(__file__).resolve().parent.parent / "检查台"
    if not (page / "index.html").is_file():
        print(f"[错误] 这个文件夹里没有 index.html：{page}", file=sys.stderr)
        return 1
    if not 1 <= args.port <= 65535:
        print("[错误] --port 要在 1 到 65535 之间。", file=sys.stderr)
        return 1
    try:
        server = open_server(args.port, page)
    except OSError as error:
        print(f"[错误] {error}", file=sys.stderr)
        return 1
    print(f"[studio] 检查台已打开：{server.origin}/", flush=True)
    print("  生图设置在页面右上角。用完按 Ctrl-C 结束。", flush=True)
    if not args.no_open:
        webbrowser.open(server.origin + "/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[studio] 已结束。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
