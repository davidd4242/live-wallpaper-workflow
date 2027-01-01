"""Zipzi 本机实时预览与编辑 HTTP 服务。

仅监听 127.0.0.1，只用标准库、zipzi 与 Pillow。与 zipzi_mcp.py 各自独立进程，
唯一真实状态保存在 Zipzi 编辑器中。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import contextlib
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import socket
import sys
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit
import webbrowser

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from studio_server import HOST, PORT_TRIES, TYPES  # noqa: E402
from zipzi_core import EditorConnection, RigError, translate_error  # noqa: E402

DEFAULT_PORT = 47720
MAX_BODY = 256 * 1024
GZIP_MIN_BYTES = 1024

_POSE_KEYS = frozenset({"session", "version", "motion", "start", "seconds", "fps"})
_EDIT_KEYS = frozenset({"session", "version", "label", "constraints", "bones"})
_UNDO_KEYS = frozenset({"session", "version"})
_SAVE_AS_KEYS = frozenset({"session", "version", "path"})


def _accepts_gzip(header: str | None) -> bool:
    if not header:
        return False
    for raw_part in header.split(","):
        part = raw_part.strip()
        if not part:
            continue
        pieces = [p.strip() for p in part.split(";")]
        encoding = pieces[0].lower()
        if encoding not in ("gzip", "*"):
            continue
        q_val = 1.0
        for param in pieces[1:]:
            if param.lower().startswith("q="):
                try:
                    q_val = float(param[2:].strip())
                except ValueError:
                    q_val = 0.0
        if q_val > 0.0:
            return True
    return False


def _check_body_keys(body: dict[str, Any], allowed: frozenset[str], required: tuple[str, ...] = ()) -> None:
    extra = set(body.keys()) - allowed
    if extra:
        raise RigError("INVALID_ARGUMENT", f"请求包含不支持的字段：{sorted(extra)}。", 400)
    for key in required:
        if key not in body:
            raise RigError("INVALID_ARGUMENT", f"请求缺少必填字段：{key}。", 400)


class LiveServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        port: int,
        page: Path,
        connector: Callable[[], Any] | None = None,
    ) -> None:
        self.page = page.resolve()
        self.conn = EditorConnection(connector=connector)
        super().__init__((HOST, port), Handler)
        self.netloc = f"{HOST}:{self.server_address[1]}"
        self.origin = f"http://{self.netloc}"

    def server_close(self) -> None:
        try:
            self.conn.close()
        finally:
            super().server_close()

    def handle_error(self, request: Any, client_address: Any) -> None:
        kind = sys.exc_info()[0]
        if kind and not issubclass(kind, (ConnectionError, TimeoutError, socket.timeout)):
            print(f"[zipzi_live] 处理请求时出错：{kind.__name__}", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    server: LiveServer
    server_version = "ZipziLiveServer"
    sys_version = ""
    timeout = 60

    def log_message(self, *args: Any) -> None:
        """保持静默输出，避免刷屏。"""

    # ---- 响应 ----

    def _reply(
        self,
        status: int,
        kind: str,
        body: bytes,
        extra: dict[str, str] | None = None,
        *,
        allow_gzip: bool = False,
    ) -> None:
        headers: dict[str, str] = {
            "Content-Type": kind,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
        }
        payload = body
        if allow_gzip and len(payload) >= GZIP_MIN_BYTES and _accepts_gzip(self.headers.get("Accept-Encoding")):
            payload = gzip.compress(payload, compresslevel=1)
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
        if extra:
            headers.update(extra)
        headers["Content-Length"] = str(len(payload))
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _json(self, data: Any, status: int = 200, *, allow_gzip: bool = True) -> None:
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._reply(status, "application/json; charset=utf-8", raw, allow_gzip=allow_gzip)

    def _fail(self, error: RigError) -> None:
        self._json({"error": {"code": error.code, "message": error.message}}, error.status, allow_gzip=False)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self._json({"error": {"code": "BAD_REQUEST", "message": "请求无效。"}}, int(code), allow_gzip=False)

    # ---- 请求分发 ----

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        self._guard(self._get)

    def do_POST(self) -> None:
        self._guard(self._post)

    def _guard(self, run: Callable[[], None]) -> None:
        try:
            # 只接受终端监听的本机 Host，防止 DNS 重绑定攻击。
            if self.headers.get_all("Host") != [self.server.netloc]:
                raise RigError("FORBIDDEN", "请使用终端中显示的本机地址访问。", 403)
            run()
        except RigError as error:
            self._fail(error)
        except (ConnectionError, socket.timeout):
            raise
        except Exception as exc:
            err = translate_error(exc)
            if err.code == "INTERNAL":
                print(f"[zipzi_live] 处理请求时出错：{type(exc).__name__}", file=sys.stderr)
            self._fail(err)

    def _get(self) -> None:
        parts = urlsplit(self.path)
        if not parts.path.startswith("/api/"):
            return self._file(parts.path)
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            raise RigError("FORBIDDEN", "不接受其他网站的请求。", 403)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))

        if parts.path == "/api/status":
            return self._json(self._get_status())
        if parts.path == "/api/model":
            session = query.get("session") or None
            return self._json(self.server.conn.call("model", session=session))
        if parts.path == "/api/texture":
            session = query.get("session") or None
            asset_id = query.get("id") or ""
            webp = self.server.conn.call("texture", asset_id=asset_id, session=session)
            return self._reply(200, "image/webp", webp, allow_gzip=False)
        raise RigError("NOT_FOUND", "没有这个接口。", 404)

    def _get_status(self) -> dict[str, Any]:
        for attempt in range(2):
            try:
                return self.server.conn.call("status")
            except RigError as err:
                if err.code == "DISCONNECTED" and attempt == 0:
                    continue
                if err.code in ("NOT_RUNNING", "DISCONNECTED"):
                    return {"running": False, "sessions": []}
                raise
        return {"running": False, "sessions": []}

    def _post(self) -> None:
        if self.headers.get("Origin") != self.server.origin:
            raise RigError("FORBIDDEN", "不接受其他网站的请求。", 403)
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            raise RigError("FORBIDDEN", "不接受其他网站的请求。", 403)
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise RigError("INVALID_ARGUMENT", "请求格式无效，需要 application/json。", 415)
        length = self.headers.get("Content-Length") or ""
        if not length.isdigit() or self.headers.get("Transfer-Encoding"):
            raise RigError("INVALID_ARGUMENT", "请求缺少有效的 Content-Length 或使用了分块传输。", 411)
        size = int(length)
        if size > MAX_BODY:
            self.close_connection = True
            raise RigError("TOO_LARGE", "请求内容超过 256 KB 上限。", 413)
        try:
            body = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            raise RigError("INVALID_ARGUMENT", "请求体必须是有效的 JSON 对象。", 400)

        path = urlsplit(self.path).path
        self._json(self._action(path, body))

    def _action(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        if path == "/api/pose":
            _check_body_keys(body, _POSE_KEYS, required=("motion",))
            return self.server.conn.call(
                "pose",
                motion=body["motion"],
                start=0.0 if body.get("start") is None else body["start"],
                seconds=8.0 if body.get("seconds") is None else body["seconds"],
                fps=20.0 if body.get("fps") is None else body["fps"],
                version=body.get("version"),
                session=body.get("session"),
            )
        if path == "/api/edit":
            _check_body_keys(body, _EDIT_KEYS, required=("version", "label"))
            return self.server.conn.call(
                "edit",
                version=body["version"],
                label=body["label"],
                constraints=body.get("constraints"),
                bones=body.get("bones"),
                session=body.get("session"),
            )
        if path == "/api/undo":
            _check_body_keys(body, _UNDO_KEYS, required=("version",))
            return self.server.conn.call(
                "undo",
                version=body["version"],
                session=body.get("session"),
            )
        if path == "/api/redo":
            _check_body_keys(body, _UNDO_KEYS, required=("version",))
            return self.server.conn.call(
                "redo",
                version=body["version"],
                session=body.get("session"),
            )
        if path == "/api/save-as":
            _check_body_keys(body, _SAVE_AS_KEYS, required=("version", "path"))
            return self.server.conn.call(
                "save_as",
                version=body["version"],
                path=body["path"],
                session=body.get("session"),
            )
        raise RigError("NOT_FOUND", "没有这个接口。", 404)

    def _file(self, raw: str) -> None:
        missing = RigError("NOT_FOUND", "找不到这个文件。", 404)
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
            target.relative_to(self.server.page)  # 防止符号链接越出页面目录
            if not target.is_file():
                raise missing
            body = target.read_bytes()
        except RigError:
            raise
        except (OSError, ValueError):
            raise missing from None
        kind = TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        compressible = kind.startswith(("text/", "application/json", "application/javascript", "image/svg+xml"))
        self._reply(200, kind, body, allow_gzip=compressible)


def open_server(
    port: int,
    page: Path,
    connector: Callable[[], Any] | None = None,
) -> LiveServer:
    """从指定端口起寻找第一个可用端口；port 为 0 时由系统分配。"""
    if port == 0:
        return LiveServer(0, page, connector=connector)
    for candidate in range(port, min(port + PORT_TRIES, 65536)):
        with socket.socket() as probe:
            probe.settimeout(0.5)
            if probe.connect_ex((HOST, candidate)) == 0:
                continue
        with contextlib.suppress(OSError):
            return LiveServer(candidate, page, connector=connector)
    raise OSError(f"从 {port} 开始的 {PORT_TRIES} 个端口都被占用，请用 --port 指定其他端口。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="zipzi_live.py",
        description="启动 Zipzi 骨架与物理本机实时预览服务（仅监听 127.0.0.1）",
    )
    parser.add_argument("page", nargs="?", default=None, help="前端页面文件夹（默认使用仓库下的 骨架预览/）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口（默认 {DEFAULT_PORT}，被占用时顺延）")
    parser.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)

    page = Path(args.page) if args.page else Path(__file__).resolve().parent.parent / "骨架预览"
    if not 1 <= args.port <= 65535:
        print("[错误] --port 必须在 1 到 65535 之间。", file=sys.stderr)
        return 1
    if not (page / "index.html").is_file():
        print(f"[提示] 页面目录中尚未找到 index.html（{page}），仍可正常访问 /api/* 接口。", file=sys.stderr)

    try:
        server = open_server(args.port, page)
    except OSError as error:
        print(f"[错误] {error}", file=sys.stderr)
        return 1

    print(f"[zipzi_live] 服务已启动：{server.origin}/", flush=True)
    print("  按 Ctrl-C 结束。", flush=True)
    if not args.no_open and (page / "index.html").is_file():
        webbrowser.open(server.origin + "/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[zipzi_live] 已结束。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
