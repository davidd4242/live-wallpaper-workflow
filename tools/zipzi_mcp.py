"""Zipzi stdio MCP 服务器（纯标准库实现 JSON-RPC 2.0）。

通过标准输入输出向 MCP 客户端暴露骨架与物理编辑工具，stdout 严格只输出协议消息。
"""

from __future__ import annotations

import base64
from collections.abc import Callable
import io
import json
from pathlib import Path
import sys
from typing import Any, TextIO

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from zipzi_core import (  # noqa: E402
    CONSTRAINT_KINDS,
    EditorConnection,
    RigError,
    translate_error,
)

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_VERSION = SUPPORTED_VERSIONS[0]
MAX_LIST_ITEMS = 100

_NUM_MAP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": {"type": "number"},
}

_EDIT_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "names": {
            "type": "array",
            "items": {"type": "string"},
            "description": "按精确名称选择目标列表，与 match 二选一。",
        },
        "match": {
            "type": "string",
            "description": "按名称子串批量选择目标，与 names 二选一。",
        },
        "set": {
            **_NUM_MAP_SCHEMA,
            "description": "将指定参数直接设为目标数值。",
        },
        "scale": {
            **_NUM_MAP_SCHEMA,
            "description": "将指定参数乘以给定倍率。",
        },
        "add": {
            **_NUM_MAP_SCHEMA,
            "description": "将指定参数加上给定增量。",
        },
    },
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "zipzi_status",
        "description": "查看 Zipzi 编辑器当前打开的文档会话列表、路径、版本号与未保存状态。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_motions",
        "description": "列出当前 Zipzi 文档中的动作名称、ID、时长和帧率。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID（仅打开一个文档时可省略）。"},
            },
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_constraints",
        "description": "查询骨骼约束（物理、IK、变换等）及其参数，支持按类型与名称子串过滤。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "kind": {
                    "type": "string",
                    "enum": list(CONSTRAINT_KINDS),
                    "description": "可选，约束类型过滤（如 physics、ik、transform）。",
                },
                "match": {"type": "string", "description": "可选，按名称子串过滤。"},
            },
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_bones",
        "description": "查询骨骼列表及初始变换参数（x、y、rotation、scale、shear、length），支持按名称子串过滤。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "match": {"type": "string", "description": "可选，按名称子串过滤。"},
            },
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_edit",
        "description": "在单个撤销步内原子批量修改约束或骨骼参数。必须传入最新 version，任一项无效则全部不改。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["version", "label"],
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "version": {"type": "string", "description": "当前文档版本号（不透明字符串），过期将被拒绝。"},
                "label": {"type": "string", "description": "本次修改在撤销历史中的说明。"},
                "constraints": {
                    "type": "array",
                    "items": _EDIT_ITEM_SCHEMA,
                    "description": "约束修改项列表。",
                },
                "bones": {
                    "type": "array",
                    "items": _EDIT_ITEM_SCHEMA,
                    "description": "骨骼修改项列表（可用键：x、y、rotation、scale_x、scale_y、shear_x、shear_y、length）。",
                },
            },
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_undo",
        "description": "撤销 Zipzi 文档的最近一步修改，需提供最新 version。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["version"],
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "version": {"type": "string", "description": "当前文档版本号。"},
            },
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_redo",
        "description": "重做 Zipzi 文档的一步撤销操作，需提供最新 version。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["version"],
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "version": {"type": "string", "description": "当前文档版本号。"},
            },
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_save_as",
        "description": "将当前文档另存为新的 .zipzi 文件（绝不覆盖已有文件）。另存后编辑器会切换到打开新文件。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["version", "path"],
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "version": {"type": "string", "description": "当前文档版本号。"},
                "path": {"type": "string", "description": "目标绝对路径，必须以 .zipzi 结尾且尚不存在。"},
            },
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_measure",
        "description": "采样指定动作期间目标骨骼尾端的左右与上下移动范围及均值，用于定量评估物理摆动。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["motion"],
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "motion": {"type": "string", "description": "动作名称或动作 ID。"},
                "start": {"type": "number", "description": "起始秒数（>=0，默认 0）。"},
                "seconds": {"type": "number", "description": "采样时长秒数（0.1-30，默认 4）。"},
                "fps": {"type": "number", "description": "采样帧率（1-60，默认 20，总帧数上限 240）。"},
                "match": {"type": "string", "description": "骨骼名称子串，与 names 二选一。"},
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "精确骨骼名称列表，与 match 二选一。",
                },
            },
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "zipzi_render",
        "description": "调用 Zipzi 原生渲染输出动作在指定时刻的单帧 PNG 预览图。",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["motion", "time"],
            "properties": {
                "session": {"type": "string", "description": "可选，目标会话 ID。"},
                "motion": {"type": "string", "description": "动作名称或动作 ID。"},
                "time": {"type": "number", "description": "渲染时刻（秒，>=0）。"},
                "width": {"type": "integer", "description": "输出宽度像素（160-2000，默认 800，高度按画布比例）。"},
            },
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
]

_TOOL_BY_NAME: dict[str, dict[str, Any]] = {tool["name"]: tool for tool in TOOLS}


def _compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _truncate_list(result: dict[str, Any], key: str, suggest_match: bool) -> dict[str, Any]:
    items = result.get(key)
    if not isinstance(items, list) or len(items) <= MAX_LIST_ITEMS:
        return result
    total = len(items)
    out = dict(result)
    out[key] = items[:MAX_LIST_ITEMS]
    out["total"] = total
    out["truncated"] = True
    if suggest_match:
        out["hint"] = f"共 {total} 项，仅返回前 {MAX_LIST_ITEMS} 项，请使用 match 参数缩小范围。"
    else:
        out["hint"] = f"共 {total} 项，仅返回前 {MAX_LIST_ITEMS} 项。"
    return out


def _rpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_error(err: RigError) -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": _compact_json({"error": {"code": err.code, "message": err.message}}),
            }
        ],
        "isError": True,
    }


def _tool_json(data: Any) -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": _compact_json(data),
            }
        ]
    }


class McpServer:
    """无状态 JSON-RPC 2.0 MCP 协议处理器，连接惰性创建并可注入替身以便测试。"""

    def __init__(self, connector: Callable[[], Any] | None = None) -> None:
        self._conn = EditorConnection(connector=connector)

    def close(self) -> None:
        self._conn.close()

    def handle_line(self, raw_line: str) -> str | None:
        line = raw_line.strip()
        if not line:
            return None
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            return _compact_json(_rpc_error(None, -32700, "JSON 解析失败，请检查请求格式。"))
        reply = self.handle_message(msg)
        if reply is None:
            return None
        return _compact_json(reply)

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            req_id = msg.get("id") if isinstance(msg, dict) else None
            return _rpc_error(req_id, -32600, "无效的 JSON-RPC 2.0 请求。")

        method = msg.get("method")
        has_id = "id" in msg
        req_id = msg.get("id")

        if not isinstance(method, str) or not method:
            return _rpc_error(req_id if has_id else None, -32600, "请求缺少有效的 method 字段。")

        # 通知类消息不回复
        if method.startswith("notifications/") or not has_id:
            return None

        params = msg.get("params")
        if method == "initialize":
            return self._handle_initialize(req_id, params)
        if method == "ping":
            if params is not None and not isinstance(params, dict):
                return _rpc_error(req_id, -32602, "ping 的 params 必须是对象。")
            return _rpc_result(req_id, {})
        if method == "tools/list":
            if params is not None and not isinstance(params, dict):
                return _rpc_error(req_id, -32602, "tools/list 的 params 必须是对象。")
            return _rpc_result(req_id, {"tools": TOOLS})
        if method == "tools/call":
            return self._handle_tool_call(req_id, params)
        return _rpc_error(req_id, -32601, f"未知方法：{method}。")

    def _handle_initialize(self, req_id: Any, params: Any) -> dict[str, Any]:
        if params is not None and not isinstance(params, dict):
            return _rpc_error(req_id, -32602, "initialize 的 params 必须是对象。")
        requested = (params or {}).get("protocolVersion")
        if requested is not None and not isinstance(requested, str):
            return _rpc_error(req_id, -32602, "protocolVersion 必须是字符串。")
        negotiated = requested if requested in SUPPORTED_VERSIONS else LATEST_VERSION
        return _rpc_result(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "zipzi-live", "version": "1.0.0"},
            },
        )

    def _handle_tool_call(self, req_id: Any, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            return _rpc_error(req_id, -32602, "tools/call 的 params 必须是对象。")
        name = params.get("name")
        if not isinstance(name, str) or name not in _TOOL_BY_NAME:
            return _rpc_error(req_id, -32602, f"未知或无效的工具名称：{name!r}。")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _rpc_error(req_id, -32602, "tools/call 的 arguments 必须是对象。")

        schema = _TOOL_BY_NAME[name]["inputSchema"]
        allowed_props = set((schema.get("properties") or {}).keys())
        extra = set(arguments.keys()) - allowed_props
        if extra:
            return _rpc_error(req_id, -32602, f"工具“{name}”不接受多余参数：{sorted(extra)}。")
        for req_key in schema.get("required") or ():
            if req_key not in arguments:
                return _rpc_error(req_id, -32602, f"工具“{name}”缺少必填参数：{req_key}。")

        try:
            payload = self._dispatch_tool(name, arguments)
        except RigError as err:
            return _rpc_result(req_id, _tool_error(err))
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return _rpc_result(req_id, _tool_error(translate_error(exc)))
        return _rpc_result(req_id, payload)

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "zipzi_status":
            res = self._conn.call("status")
            return _tool_json(_truncate_list(res, "sessions", suggest_match=False))

        if name == "zipzi_motions":
            res = self._conn.call("motions", session=args.get("session"))
            return _tool_json(_truncate_list(res, "motions", suggest_match=False))

        if name == "zipzi_constraints":
            res = self._conn.call(
                "constraints",
                kind=args.get("kind"),
                match=args.get("match"),
                session=args.get("session"),
            )
            return _tool_json(_truncate_list(res, "constraints", suggest_match=True))

        if name == "zipzi_bones":
            res = self._conn.call("bones", match=args.get("match"), session=args.get("session"))
            return _tool_json(_truncate_list(res, "bones", suggest_match=True))

        if name == "zipzi_edit":
            res = self._conn.call(
                "edit",
                version=args["version"],
                label=args["label"],
                constraints=args.get("constraints"),
                bones=args.get("bones"),
                session=args.get("session"),
            )
            return _tool_json(_truncate_list(res, "changed", suggest_match=False))

        if name == "zipzi_undo":
            res = self._conn.call("undo", version=args["version"], session=args.get("session"))
            return _tool_json(res)

        if name == "zipzi_redo":
            res = self._conn.call("redo", version=args["version"], session=args.get("session"))
            return _tool_json(res)

        if name == "zipzi_save_as":
            res = self._conn.call(
                "save_as",
                version=args["version"],
                path=args["path"],
                session=args.get("session"),
            )
            return _tool_json(res)

        if name == "zipzi_measure":
            res = self._conn.call(
                "measure",
                motion=args["motion"],
                start=0.0 if args.get("start") is None else args["start"],
                seconds=4.0 if args.get("seconds") is None else args["seconds"],
                match=args.get("match"),
                names=args.get("names"),
                fps=20.0 if args.get("fps") is None else args["fps"],
                session=args.get("session"),
            )
            return _tool_json(_truncate_list(res, "bones", suggest_match=True))

        if name == "zipzi_render":
            res = self._conn.call(
                "render_png",
                motion=args["motion"],
                time=args["time"],
                width=800 if args.get("width") is None else args["width"],
                session=args.get("session"),
            )
            png_bytes = res["png"]
            meta = {
                "session": res["session"],
                "version": res["version"],
                "motion": res["motion"],
                "time": res["time"],
                "width": res["width"],
                "height": res["height"],
            }
            return {
                "content": [
                    {
                        "type": "image",
                        "data": base64.b64encode(png_bytes).decode("ascii"),
                        "mimeType": "image/png",
                    },
                    {
                        "type": "text",
                        "text": _compact_json(meta),
                    },
                ]
            }

        raise RigError("INVALID_ARGUMENT", f"未知工具：{name}。", 400)


def serve_stdio(
    stdin: TextIO,
    stdout: TextIO,
    *,
    connector: Callable[[], Any] | None = None,
) -> int:
    """逐行读取 stdin 并只向 stdout 写出 JSON-RPC 2.0 响应。"""
    server = McpServer(connector=connector)
    try:
        for line in stdin:
            reply = server.handle_line(line)
            if reply is not None:
                stdout.write(reply + "\n")
                stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return 0


def _configure_stdio_utf8() -> tuple[TextIO, TextIO]:
    """将 stdin/stdout 明确设为 UTF-8（stdout 固定 \\n），并避免 stderr 编码报错。"""
    stdin = sys.stdin
    stdout = sys.stdout
    stderr = sys.stderr

    if hasattr(stdin, "reconfigure"):
        stdin.reconfigure(encoding="utf-8", errors="replace")
    elif hasattr(stdin, "buffer"):
        stdin = io.TextIOWrapper(stdin.buffer, encoding="utf-8", errors="replace")
        sys.stdin = stdin

    if hasattr(stdout, "reconfigure"):
        stdout.reconfigure(encoding="utf-8", newline="\n", errors="strict")
    elif hasattr(stdout, "buffer"):
        stdout = io.TextIOWrapper(stdout.buffer, encoding="utf-8", newline="\n", errors="strict")
        sys.stdout = stdout

    if hasattr(stderr, "reconfigure"):
        stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    elif hasattr(stderr, "buffer"):
        stderr = io.TextIOWrapper(stderr.buffer, encoding="utf-8", errors="backslashreplace")
        sys.stderr = stderr

    return stdin, stdout


def main() -> int:
    stdin, protocol_out = _configure_stdio_utf8()
    # 锁定真正的协议输出流，把意外的 print 重定向到 stderr，确保 stdout 干净。
    sys.stdout = sys.stderr
    try:
        return serve_stdio(stdin, protocol_out)
    finally:
        sys.stdout = protocol_out


if __name__ == "__main__":
    raise SystemExit(main())
