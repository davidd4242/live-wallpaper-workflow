"""Zipzi 骨架与物理编辑核心模块。

封装与 Zipzi SDK（连接编辑器或本地无窗口运行）的交互，提供线程安全的读取、
批量原子修改、撤销/重做、安全另存、动作采样测量、预览数据打包和单帧 PNG 渲染。
"""

from __future__ import annotations

import base64
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
import io
import json
import math
from pathlib import Path
import sys
import threading
from typing import Any

try:
    import zipzi
    from zipzi import values as v
    from zipzi.docs import recipes as R
except ImportError:  # 允许无 zipzi 环境导入本模块做协议与安全测试
    zipzi = None  # type: ignore[assignment]
    v = None  # type: ignore[assignment]
    R = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore[assignment]


STALE_MESSAGE = "Zipzi 里已有新的修改，请重新读取后再试"
BONE_KEYS = ("x", "y", "rotation", "scale_x", "scale_y", "shear_x", "shear_y", "length")
CONSTRAINT_KINDS = ("physics", "ik", "transform", "path", "slider", "function")
EDIT_ITEM_KEYS = frozenset({"names", "match", "set", "scale", "add"})
MAX_SAMPLE_BATCH = 16
MAX_FRAMES = 240
TEXTURE_CACHE_MAX_BYTES = 256 * 1024 * 1024
PAGE_LIMIT = 256
NOOP_TOL = 1e-6


class RigError(Exception):
    """核心层统一异常，包含稳定错误码、简体中文说明和 HTTP 状态码。"""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _r4(val: float) -> float:
    out = round(float(val), 4)
    return 0.0 if out == 0.0 else out


def _finite_number(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise RigError("INVALID_ARGUMENT", f"参数“{name}”必须是有限数值（不能是布尔值）。", 400)
    return float(val)


def _int_value(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise RigError("INVALID_ARGUMENT", f"参数“{name}”必须是整数。", 400)
    return val


def _to_le_b64(arr: Any) -> str:
    if sys.byteorder != "little":
        arr.byteswap()
    return base64.b64encode(arr.tobytes()).decode("ascii")


def encode_version(ver: Any) -> str:
    """将 Zipzi Version 或其 wire 映射编码为不透明字符串。"""
    wire = ver.to_wire() if hasattr(ver, "to_wire") else dict(ver)
    payload = {
        "session": str(wire["session"]),
        "generation": int(wire["generation"]),
        "revision": int(wire["revision"]),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_version(token: Any) -> Any:
    """将不透明版本号字符串还原为 zipzi.values.Version。"""
    if not isinstance(token, str) or not token.strip():
        raise RigError("INVALID_ARGUMENT", "必须提供有效的 version 参数，请先读取当前状态。", 400)
    try:
        pad = "=" * (-len(token) % 4)
        data = json.loads(base64.urlsafe_b64decode((token + pad).encode("ascii")))
    except Exception:
        raise RigError("INVALID_ARGUMENT", "版本号格式无效，请重新读取后再试。", 400) from None
    if not isinstance(data, dict):
        raise RigError("INVALID_ARGUMENT", "版本号格式无效，请重新读取后再试。", 400)
    sid = data.get("session")
    gen = data.get("generation")
    rev = data.get("revision")
    if (
        not isinstance(sid, str)
        or not sid
        or isinstance(gen, bool)
        or not isinstance(gen, int)
        or isinstance(rev, bool)
        or not isinstance(rev, int)
    ):
        raise RigError("INVALID_ARGUMENT", "版本号内容不完整，请重新读取后再试。", 400)
    if v is None:
        return {"session": sid, "generation": gen, "revision": rev}
    return v.Version.from_wire({"session": sid, "generation": gen, "revision": rev})


def is_disconnect_error(exc: BaseException) -> bool:
    """判断异常是否表示编辑器未运行或连接已断开。"""
    if isinstance(exc, RigError):
        return exc.code in ("NOT_RUNNING", "DISCONNECTED")
    if isinstance(
        exc,
        (
            FileNotFoundError,
            ConnectionRefusedError,
            ConnectionResetError,
            BrokenPipeError,
            EOFError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True
    if zipzi is not None:
        if isinstance(exc, zipzi.OutcomeUnknown):
            return True
        if isinstance(exc, zipzi.SdkFailure) and exc.code in (
            "HOST_CLOSED",
            "HOST_UNAVAILABLE",
            "HOST_NOT_FOUND",
            "OUTCOME_UNKNOWN",
        ):
            return True
    return False


def translate_error(exc: BaseException) -> RigError:
    """将 Zipzi SDK 或连接异常转换为带下一步提示的 RigError。"""
    if isinstance(exc, RigError):
        return exc
    if zipzi is not None and isinstance(exc, zipzi.OutcomeUnknown):
        return RigError(
            "DISCONNECTED",
            "与 Zipzi 编辑器的连接中断，本次操作结果未知，请重新读取当前状态确认后再决定下一步。",
            503,
        )
    if zipzi is not None and isinstance(exc, zipzi.JobTimeout):
        return RigError("TIMEOUT", "Zipzi 操作超时，请减小采样范围或稍后重试。", 504)
    if zipzi is not None and isinstance(exc, zipzi.SdkFailure):
        code = exc.code or "SDK_ERROR"
        if code == "STALE_SOURCE":
            return RigError("STALE", STALE_MESSAGE, 409)
        if code == "NO_UNDO":
            return RigError("NO_UNDO", "当前没有可撤销的操作，请先修改后再试。", 409)
        if code == "NO_REDO":
            return RigError("NO_REDO", "当前没有可重做的操作，请先撤销后再试。", 409)
        if code in ("PROJECT_BUSY", "DRAFT_BUSY", "JOB_BUSY", "SESSION_BUSY", "RECOVERY_REQUIRED"):
            return RigError("BUSY", "Zipzi 正在执行其他任务，请等待片刻后再试。", 409)
        if code in ("SESSION_NOT_FOUND", "MISSING_OBJECT"):
            return RigError("NOT_FOUND", "找不到指定的会话或对象，请重新获取状态后再试。", 404)
        if code == "RESOURCE_LIMIT":
            return RigError("RESOURCE_LIMIT", "单次请求数据量超过 Zipzi 限制，请减少帧数或缩小范围后重试。", 413)
        if code in ("HOST_CLOSED", "HOST_UNAVAILABLE", "HOST_NOT_FOUND"):
            return RigError("NOT_RUNNING", "Zipzi 编辑器未运行或连接已断开，请先打开编辑器后再试。", 503)
        if code in ("PROTOCOL_MISMATCH", "BUILD_MISMATCH"):
            return RigError("INCOMPATIBLE", "Zipzi 编辑器与当前 SDK 版本不兼容，请更新后再试。", 503)
        if code == "GPU_ADAPTER":
            return RigError("GPU_UNAVAILABLE", "当前环境没有可用的 GPU 渲染设备，请在具备图形设备的环境下重试。", 503)
        detail = exc.args[0] if exc.args else str(exc)
        return RigError(code, f"Zipzi 返回错误（{code}）：{detail}。请检查输入或重新读取状态后再试。", 400)
    if isinstance(
        exc,
        (
            FileNotFoundError,
            ConnectionRefusedError,
            ConnectionResetError,
            BrokenPipeError,
            EOFError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return RigError("NOT_RUNNING", "Zipzi 编辑器未运行或连接已断开，请先打开编辑器后再试。", 503)
    if isinstance(exc, PermissionError):
        return RigError("NOT_RUNNING", "无法访问 Zipzi 编辑器本机通道，请确认编辑器已正常运行且权限正确。", 503)
    return RigError("INTERNAL", f"内部处理出错（{type(exc).__name__}）：{exc}。", 500)


def _constraint_kind_name(kind_obj: Any) -> str:
    variant = getattr(kind_obj, "_variant", None)
    if isinstance(variant, str):
        return variant.lower()
    name = type(kind_obj).__name__
    prefix = "ConstraintKind"
    if name.startswith(prefix):
        return name[len(prefix):].lower()
    return name.lower()


def _bone_to_dict(rec: Any) -> dict[str, Any]:
    b = rec.bone
    st = b.setup
    return {
        "id": b.id,
        "parent": b.parent_id,
        "name": b.name,
        "setup": {
            "x": _r4(st.x),
            "y": _r4(st.y),
            "rotation": _r4(st.rotation),
            "scale_x": _r4(st.scale_x),
            "scale_y": _r4(st.scale_y),
            "shear_x": _r4(st.shear_x),
            "shear_y": _r4(st.shear_y),
            "length": _r4(b.length),
        },
    }


def _constraint_to_dict(c: Any) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "kind": _constraint_kind_name(c.kind),
        "target": c.target,
        "bones": list(c.bones),
        "setup": {k: _r4(val) for k, val in c.setup.items()},
    }


def _motion_to_dict(m: Any) -> dict[str, Any]:
    return {
        "id": m.id,
        "name": m.name,
        "duration": _r4(m.duration),
        "fps": _r4(m.fps),
        "looping": bool(m.looping),
    }


class Rig:
    """围绕已打开 Zipzi Runtime 的线程安全骨架/物理操作接口。"""

    def __init__(self, runtime: Any) -> None:
        if runtime is None:
            raise RigError("INVALID_ARGUMENT", "必须提供已打开的 Zipzi Runtime。", 400)
        self._runtime = runtime
        self._lock = threading.RLock()
        self._sessions: dict[str, Any] = {}
        self._owned_attachments: set[str] = set()
        self._tex_cache: OrderedDict[tuple[str, int, str, str], bytes] = OrderedDict()
        self._tex_cache_bytes = 0
        self._asset_resources: dict[str, tuple[tuple[int, int], dict[str, str | None]]] = {}

    def close(self) -> None:
        """分离本实例主动附加的会话，不关闭编辑器中的文档。"""
        with self._lock:
            for sid in list(self._owned_attachments):
                sess = self._sessions.get(sid)
                if sess is not None:
                    try:
                        sess.detach()
                    except Exception:
                        pass
            self._owned_attachments.clear()
            self._sessions.clear()
            self._tex_cache.clear()
            self._tex_cache_bytes = 0
            self._asset_resources.clear()

    def _run(self, fn: Callable[[], Any]) -> Any:
        with self._lock:
            try:
                return fn()
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                raise translate_error(exc) from exc

    # ---- 会话与分页查询 ----

    def _resolve_session(self, session_id: str | None) -> Any:
        rows = self._runtime.sessions.list()
        if session_id is not None and session_id != "":
            if not isinstance(session_id, str):
                raise RigError("INVALID_ARGUMENT", "session 参数必须是字符串。", 400)
            match = next((row for row in rows if row["session"] == session_id), None)
            if match is None:
                self._sessions.pop(session_id, None)
                self._owned_attachments.discard(session_id)
                raise RigError("NOT_FOUND", f"找不到会话“{session_id}”，请重新查询状态后再试。", 404)
            sid = match["session"]
        else:
            if not rows:
                raise RigError("NO_SESSION", "Zipzi 编辑器中没有打开的文档，请先打开 .zipzi 文件后再试。", 404)
            if len(rows) > 1:
                listing = "；".join(
                    f"{row['session']} ({row['path'] or '未保存文档'})" for row in rows
                )
                raise RigError(
                    "AMBIGUOUS_SESSION",
                    f"Zipzi 打开了多个文档，请通过 session 参数指定目标：{listing}。",
                    409,
                )
            sid = rows[0]["session"]

        cached = self._sessions.get(sid)
        if cached is not None:
            try:
                cached.info()
                return cached
            except Exception as exc:
                self._sessions.pop(sid, None)
                self._owned_attachments.discard(sid)
                if zipzi is None or not isinstance(exc, zipzi.SdkFailure) or exc.code not in ("NOT_OWNER", "SESSION_NOT_FOUND"):
                    raise

        # 先尝试借用当前 Runtime 已拥有的会话（例如 local() 打开的会话），不是拥有者再 attach。
        candidate = zipzi.Session(self._runtime, sid)
        try:
            candidate.info()
            self._sessions[sid] = candidate
            return candidate
        except zipzi.SdkFailure as exc:
            if exc.code != "NOT_OWNER":
                raise
        attached = self._runtime.sessions.attach(sid)
        self._sessions[sid] = attached
        self._owned_attachments.add(sid)
        return attached

    def _query_all(self, sess: Any, source: Any, kind: Any, record_cls: Any) -> list[Any]:
        items: list[Any] = []
        offset = 0
        while True:
            page = sess.query(v.QueryCollection(kind=kind, offset=offset, limit=PAGE_LIMIT), source=source)
            items.extend(page.records(record_cls))
            next_offset = page.value["next_offset"]
            if next_offset is None:
                return items
            offset = next_offset

    def _query_mesh_names(self, sess: Any, source: Any) -> dict[str, str]:
        names: dict[str, str] = {}
        offset = 0
        while True:
            page = sess.query(
                v.QueryCollection(kind=v.ObjectKind.MESH, offset=offset, limit=PAGE_LIMIT),
                source=source,
            )
            for rec in page.value["records"]:
                val = rec["value"]
                mid = val.get("id")
                if mid is not None:
                    names[str(mid)] = str(val.get("name") or "")
            next_offset = page.value["next_offset"]
            if next_offset is None:
                return names
            offset = next_offset

    def _query_asset_resources(self, sess: Any, ver: Any, source: Any) -> dict[str, str | None]:
        """按文档 (generation, revision) 缓存一份 asset_id -> content.resource 对照表。"""
        ver_key = (int(ver.generation), int(ver.revision))
        cached = self._asset_resources.get(sess.id)
        if cached is not None and cached[0] == ver_key:
            return cached[1]
        res_map: dict[str, str | None] = {}
        offset = 0
        while True:
            page = sess.query(
                v.QueryCollection(kind=v.ObjectKind.ASSET, offset=offset, limit=PAGE_LIMIT),
                source=source,
            )
            for rec in page.value["records"]:
                val = rec["value"]
                aid = val.get("id")
                if aid is None:
                    continue
                content = val.get("content")
                resource = content.get("resource") if isinstance(content, Mapping) else None
                res_map[str(aid)] = str(resource) if resource is not None else None
            next_offset = page.value["next_offset"]
            if next_offset is None:
                break
            offset = next_offset
        self._asset_resources[sess.id] = (ver_key, res_map)
        return res_map

    def _query_motions(self, sess: Any, source: Any) -> list[Any]:
        items: list[Any] = []
        offset = 0
        while True:
            page = sess.query(v.QueryMotionSummaries(offset=offset, limit=PAGE_LIMIT), source=source)
            items.extend(page.records(v.MotionSummary))
            next_offset = page.value["next_offset"]
            if next_offset is None:
                return items
            offset = next_offset

    def _resolve_motion(self, sess: Any, source: Any, motion_ref: Any) -> Any:
        if not isinstance(motion_ref, str) or not motion_ref.strip():
            raise RigError("INVALID_ARGUMENT", "请提供动作名称或动作 ID。", 400)
        motions = self._query_motions(sess, source)
        for m in motions:
            if m.id == motion_ref:
                return m
        by_name = [m for m in motions if m.name == motion_ref]
        if len(by_name) == 1:
            return by_name[0]
        if len(by_name) > 1:
            raise RigError("AMBIGUOUS_NAME", f"存在多个名为“{motion_ref}”的动作，请改用动作 ID。", 409)
        raise RigError("NOT_FOUND", f"找不到动作“{motion_ref}”，请先查询动作列表。", 404)

    def _sample_request(self, sess: Any, source: Any, req: Any) -> Mapping[str, Any]:
        with sess.samples(req, source=source) as job:
            job.wait(timeout=30)
            with job.blob() as blob:
                payload = R.read_all(blob)
        result = json.loads(payload)
        if result.get("source") != source.to_wire():
            raise RigError("STALE", STALE_MESSAGE, 409)
        return result

    def _sample_animation(
        self,
        sess: Any,
        source: Any,
        clip_id: str,
        times: list[float],
        bone_ids: list[str] | None = None,
    ) -> list[Mapping[str, Any]]:
        bone_sel = v.BoneSelection(ids=tuple(bone_ids)) if bone_ids is not None else v.BoneSelection()
        frames: list[Mapping[str, Any]] = []
        for idx in range(0, len(times), MAX_SAMPLE_BATCH):
            batch = tuple(times[idx : idx + MAX_SAMPLE_BATCH])
            req = v.SampleRequest(
                input=v.SampleInputAnimation(
                    times=batch,
                    motions=((clip_id, 0.0),),
                    physics=True,
                    stabilized_start=True,
                ),
                bones=bone_sel,
            )
            data = self._sample_request(sess, source, req)
            frames.extend(data["frames"])
        return frames

    def _resolve_view(self, sess: Any, source: Any, rest_frame: Mapping[str, Any] | None = None) -> list[float]:
        summary = sess.query(v.QuerySummary(), source=source).value
        setup = summary.get("setup") or {}
        export_cfg = setup.get("export") or {}
        bounds = export_cfg.get("bounds")
        if bounds is not None and len(bounds) == 4:
            x0, y0, x1, y1 = (float(c) for c in bounds)
            if x1 > x0 and y1 > y0:
                return [_r4(x0), _r4(y0), _r4(x1), _r4(y1)]

        sc = setup.get("source_canvas")
        if sc is not None:
            w = float(sc["width"])
            h = float(sc["height"])
            origin = sc.get("origin") or {"x": 0.0, "y": 0.0}
            ox = float(origin["x"])
            oy = float(origin["y"])
            if w > 0 and h > 0:
                return [_r4(ox), _r4(oy), _r4(ox + w), _r4(oy + h)]

        if rest_frame is None:
            req = v.SampleRequest(input=v.SampleInputParameters(values=({},)), bones=v.BoneSelection(ids=()))
            rest_frame = self._sample_request(sess, source, req)["frames"][0]
        xs: list[float] = []
        ys: list[float] = []
        for d in rest_frame["geometry"]["drawables"]:
            for pt in d["positions"]:
                xs.append(float(pt["x"]))
                ys.append(float(pt["y"]))
        if xs and ys:
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
            if x1 <= x0:
                x0 -= 1.0
                x1 += 1.0
            if y1 <= y0:
                y0 -= 1.0
                y1 += 1.0
            return [_r4(x0), _r4(y0), _r4(x1), _r4(y1)]
        return [-100.0, -100.0, 100.0, 100.0]

    def _validate_time_grid(self, start: Any, seconds: Any, fps: Any) -> tuple[float, float, float, list[float]]:
        start_f = _finite_number(start, "start")
        seconds_f = _finite_number(seconds, "seconds")
        fps_f = _finite_number(fps, "fps")
        if start_f < 0.0:
            raise RigError("INVALID_ARGUMENT", "start 不能小于 0。", 400)
        if not 0.1 <= seconds_f <= 30.0:
            raise RigError("INVALID_ARGUMENT", "seconds 必须在 0.1 到 30 之间。", 400)
        if not 1.0 <= fps_f <= 60.0:
            raise RigError("INVALID_ARGUMENT", "fps 必须在 1 到 60 之间。", 400)
        count = max(1, round(seconds_f * fps_f))
        if count > MAX_FRAMES:
            raise RigError("INVALID_ARGUMENT", f"总帧数 {count} 超过上限 {MAX_FRAMES}，请缩短时长或降低 fps。", 400)
        times = [start_f + k / fps_f for k in range(count)]
        return start_f, seconds_f, fps_f, times

    def _check_expected_version(self, sess: Any, version_token: Any) -> tuple[Any, Mapping[str, Any]]:
        expected = decode_version(version_token)
        info = sess.info()
        current = v.Version.from_wire(info["version"])
        if expected.session != sess.id:
            raise RigError("INVALID_ARGUMENT", "版本号不属于当前文档，请重新读取后再试。", 400)
        if expected != current:
            raise RigError("STALE", STALE_MESSAGE, 409)
        return expected, info

    # ---- 公开读取方法 ----

    def status(self) -> dict[str, Any]:
        """列出编辑器当前打开的所有会话。"""

        def _impl() -> dict[str, Any]:
            rows = self._runtime.sessions.list()
            return {
                "running": True,
                "sessions": [
                    {
                        "session": row["session"],
                        "version": encode_version(row["version"]),
                        "path": row["path"],
                        "dirty": bool(row["dirty"]),
                    }
                    for row in rows
                ],
            }

        return self._run(_impl)

    def motions(self, session: str | None = None) -> dict[str, Any]:
        """列出文档中的动作摘要。"""

        def _impl() -> dict[str, Any]:
            sess = self._resolve_session(session)
            ver = sess.version
            source = v.QuerySourcePublished(value=ver)
            items = self._query_motions(sess, source)
            return {
                "session": sess.id,
                "version": encode_version(ver),
                "motions": [_motion_to_dict(m) for m in items],
            }

        return self._run(_impl)

    def constraints(
        self,
        kind: str | None = None,
        match: str | None = None,
        session: str | None = None,
    ) -> dict[str, Any]:
        """列出骨骼约束，支持按类型和名称子串过滤。"""

        def _impl() -> dict[str, Any]:
            kind_filter: str | None = None
            if kind is not None and kind != "":
                if not isinstance(kind, str):
                    raise RigError("INVALID_ARGUMENT", "kind 参数必须是字符串。", 400)
                kind_filter = kind.strip().lower()
                if kind_filter not in CONSTRAINT_KINDS:
                    raise RigError(
                        "INVALID_ARGUMENT",
                        f"不支持的约束类型“{kind}”，可选：{', '.join(CONSTRAINT_KINDS)}。",
                        400,
                    )
            if match is not None and not isinstance(match, str):
                raise RigError("INVALID_ARGUMENT", "match 参数必须是字符串。", 400)

            sess = self._resolve_session(session)
            ver = sess.version
            source = v.QuerySourcePublished(value=ver)
            records = self._query_all(sess, source, v.ObjectKind.SKELETAL_CONSTRAINT, v.RigConstraint)
            out: list[dict[str, Any]] = []
            for c in records:
                item = _constraint_to_dict(c)
                if kind_filter is not None and item["kind"] != kind_filter:
                    continue
                if match and match not in item["name"]:
                    continue
                out.append(item)
            return {
                "session": sess.id,
                "version": encode_version(ver),
                "constraints": out,
            }

        return self._run(_impl)

    def bones(self, match: str | None = None, session: str | None = None) -> dict[str, Any]:
        """列出骨骼及其初始变换，支持名称子串过滤。"""

        def _impl() -> dict[str, Any]:
            if match is not None and not isinstance(match, str):
                raise RigError("INVALID_ARGUMENT", "match 参数必须是字符串。", 400)
            sess = self._resolve_session(session)
            ver = sess.version
            source = v.QuerySourcePublished(value=ver)
            records = self._query_all(sess, source, v.ObjectKind.BONE, v.BoneRecord)
            out: list[dict[str, Any]] = []
            for rec in records:
                if match and match not in rec.bone.name:
                    continue
                out.append(_bone_to_dict(rec))
            return {
                "session": sess.id,
                "version": encode_version(ver),
                "bones": out,
            }

        return self._run(_impl)

    # ---- 公开写入方法 ----

    def edit(
        self,
        version: str,
        label: str,
        constraints: list[dict[str, Any]] | None = None,
        bones: list[dict[str, Any]] | None = None,
        session: str | None = None,
    ) -> dict[str, Any]:
        """在一个原子撤销步内批量修改约束与骨骼参数。"""

        def _impl() -> dict[str, Any]:
            if not isinstance(label, str) or not label.strip():
                raise RigError("INVALID_ARGUMENT", "label 必须是非空字符串。", 400)
            if constraints is not None and not isinstance(constraints, list):
                raise RigError("INVALID_ARGUMENT", "constraints 必须是列表。", 400)
            if bones is not None and not isinstance(bones, list):
                raise RigError("INVALID_ARGUMENT", "bones 必须是列表。", 400)
            c_items = constraints or []
            b_items = bones or []

            sess = self._resolve_session(session)
            expected, info = self._check_expected_version(sess, version)
            source = v.QuerySourcePublished(value=expected)

            cmds: list[Any] = []
            changed: list[dict[str, Any]] = []

            if c_items:
                c_records = self._query_all(sess, source, v.ObjectKind.SKELETAL_CONSTRAINT, v.RigConstraint)
                c_cmds, c_changed = self._plan_constraint_edits(c_records, c_items)
                cmds.extend(c_cmds)
                changed.extend(c_changed)

            if b_items:
                b_records = self._query_all(sess, source, v.ObjectKind.BONE, v.BoneRecord)
                b_cmds, b_changed = self._plan_bone_edits(b_records, b_items)
                cmds.extend(b_cmds)
                changed.extend(b_changed)

            if not cmds:
                hist = info.get("history") or {}
                return {
                    "session": sess.id,
                    "version": encode_version(expected),
                    "changed": [],
                    "undo": int(hist.get("undo_steps", 0)),
                    "redo": int(hist.get("redo_steps", 0)),
                }

            with sess.draft(label.strip(), expected=expected) as draft:
                draft.apply(*cmds)
                receipt = draft.publish()
            new_ver = v.Version.from_wire(receipt["version"])
            hist = receipt.get("history") or {}
            return {
                "session": sess.id,
                "version": encode_version(new_ver),
                "changed": changed,
                "undo": int(hist.get("undo_steps", 0)),
                "redo": int(hist.get("redo_steps", 0)),
            }

        return self._run(_impl)

    def _parse_edit_item(
        self,
        item: Any,
        objects: list[Any],
        get_name: Callable[[Any], str],
        kind_zh: str,
    ) -> tuple[list[Any], dict[str, tuple[str, float]]]:
        if not isinstance(item, dict):
            raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项必须是对象。", 400)
        extra = set(item.keys()) - EDIT_ITEM_KEYS
        if extra:
            raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项包含不支持的字段：{sorted(extra)}。", 400)

        has_names = "names" in item and item["names"] is not None
        has_match = "match" in item and item["match"] is not None
        if has_names == has_match:
            raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项必须且只能指定 names 或 match 之一。", 400)

        targets: list[Any] = []
        if has_names:
            names = item["names"]
            if not isinstance(names, list) or not names or any(not isinstance(n, str) or not n for n in names):
                raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项的 names 必须是非空字符串列表。", 400)
            by_name: dict[str, list[Any]] = {}
            for obj in objects:
                by_name.setdefault(get_name(obj), []).append(obj)
            seen_names: set[str] = set()
            for name in names:
                if name in seen_names:
                    raise RigError("INVALID_ARGUMENT", f"names 中重复指定了{kind_zh}“{name}”。", 400)
                seen_names.add(name)
                found = by_name.get(name, [])
                if not found:
                    raise RigError("NOT_FOUND", f"找不到名为“{name}”的{kind_zh}。", 404)
                if len(found) > 1:
                    raise RigError("AMBIGUOUS_NAME", f"存在多个名为“{name}”的{kind_zh}，无法安全修改。", 409)
                targets.append(found[0])
        else:
            match = item["match"]
            if not isinstance(match, str) or not match:
                raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项的 match 必须是非空字符串。", 400)
            targets = [obj for obj in objects if match in get_name(obj)]
            if not targets:
                raise RigError("NOT_FOUND", f"没有名称包含“{match}”的{kind_zh}。", 404)
            seen_matched: set[str] = set()
            for obj in targets:
                nm = get_name(obj)
                if nm in seen_matched:
                    raise RigError("AMBIGUOUS_NAME", f"匹配结果中存在多个名为“{nm}”的{kind_zh}，无法安全修改。", 409)
                seen_matched.add(nm)

        ops: dict[str, tuple[str, float]] = {}
        for op_name in ("set", "scale", "add"):
            spec = item.get(op_name)
            if spec is None:
                continue
            if not isinstance(spec, dict):
                raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项的 {op_name} 必须是键值对象。", 400)
            for k, val in spec.items():
                if not isinstance(k, str) or not k:
                    raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项包含无效的参数名。", 400)
                if k in ops:
                    raise RigError("INVALID_ARGUMENT", f"同一修改项中重复指定了参数“{k}”。", 400)
                ops[k] = (op_name, _finite_number(val, k))

        if not ops:
            raise RigError("INVALID_ARGUMENT", f"{kind_zh}修改项至少需要提供 set、scale 或 add 中的一项。", 400)
        return targets, ops

    @staticmethod
    def _apply_op(old_val: float, op: str, operand: float, key: str, label: str) -> float:
        if op == "set":
            new_val = operand
        elif op == "scale":
            new_val = old_val * operand
        else:
            new_val = old_val + operand
        if not math.isfinite(new_val):
            raise RigError("INVALID_ARGUMENT", f"{label}的参数“{key}”计算结果不是有限数值。", 400)
        return new_val

    def _plan_constraint_edits(
        self,
        records: list[Any],
        items: list[dict[str, Any]],
    ) -> tuple[list[Any], list[dict[str, Any]]]:
        by_id = {c.id: c for c in records}
        order_ids: list[str] = []
        updated_setups: dict[str, dict[str, float]] = {}
        touched_keys: dict[str, set[str]] = {}

        for item in items:
            targets, ops = self._parse_edit_item(item, records, lambda c: c.name, "约束")
            for c in targets:
                cid = c.id
                if cid not in updated_setups:
                    updated_setups[cid] = {k: float(val) for k, val in c.setup.items()}
                    touched_keys[cid] = set()
                    order_ids.append(cid)
                setup_map = updated_setups[cid]
                seen_k = touched_keys[cid]
                for key, (op, operand) in ops.items():
                    if key not in c.setup:
                        raise RigError(
                            "INVALID_ARGUMENT",
                            f"约束“{c.name}”不存在参数“{key}”，可用参数：{sorted(c.setup.keys())}。",
                            400,
                        )
                    if key in seen_k:
                        raise RigError("INVALID_ARGUMENT", f"约束“{c.name}”的参数“{key}”被重复指定。", 400)
                    seen_k.add(key)
                    old_val = float(c.setup[key])
                    new_val = self._apply_op(old_val, op, operand, key, f"约束“{c.name}”")
                    if key == "damping" or key == "inertia" or key.startswith("mix"):
                        if not 0.0 <= new_val <= 1.0:
                            raise RigError(
                                "INVALID_ARGUMENT",
                                f"约束“{c.name}”的参数“{key}”结果 {_r4(new_val)} 超出允许范围 [0, 1]。",
                                400,
                            )
                    elif key in ("strength", "mass"):
                        if new_val < 0.0:
                            raise RigError(
                                "INVALID_ARGUMENT",
                                f"约束“{c.name}”的参数“{key}”结果 {_r4(new_val)} 不能小于 0。",
                                400,
                            )
                    setup_map[key] = new_val

        cmds: list[Any] = []
        changed: list[dict[str, Any]] = []
        for cid in order_ids:
            orig = by_id[cid]
            new_setup = updated_setups[cid]
            before_diff: dict[str, float] = {}
            after_diff: dict[str, float] = {}
            for key in sorted(touched_keys[cid]):
                old_val = float(orig.setup[key])
                new_val = new_setup[key]
                if abs(new_val - old_val) > NOOP_TOL:
                    before_diff[key] = _r4(old_val)
                    after_diff[key] = _r4(new_val)
                else:
                    new_setup[key] = old_val
            if before_diff:
                cmds.append(
                    v.CommandRig(edit=v.RigEditPutConstraint(constraint=replace(orig, setup=new_setup)))
                )
                changed.append({"kind": "constraint", "name": orig.name, "before": before_diff, "after": after_diff})
        return cmds, changed

    def _plan_bone_edits(
        self,
        records: list[Any],
        items: list[dict[str, Any]],
    ) -> tuple[list[Any], list[dict[str, Any]]]:
        by_id = {rec.bone.id: rec for rec in records}
        order_ids: list[str] = []
        updated_vals: dict[str, dict[str, float]] = {}
        touched_keys: dict[str, set[str]] = {}

        def _read_bone_map(rec: Any) -> dict[str, float]:
            st = rec.bone.setup
            return {
                "x": float(st.x),
                "y": float(st.y),
                "rotation": float(st.rotation),
                "scale_x": float(st.scale_x),
                "scale_y": float(st.scale_y),
                "shear_x": float(st.shear_x),
                "shear_y": float(st.shear_y),
                "length": float(rec.bone.length),
            }

        for item in items:
            targets, ops = self._parse_edit_item(item, records, lambda rec: rec.bone.name, "骨骼")
            for rec in targets:
                bid = rec.bone.id
                if bid not in updated_vals:
                    updated_vals[bid] = _read_bone_map(rec)
                    touched_keys[bid] = set()
                    order_ids.append(bid)
                cur_map = updated_vals[bid]
                seen_k = touched_keys[bid]
                for key, (op, operand) in ops.items():
                    if key not in BONE_KEYS:
                        raise RigError(
                            "INVALID_ARGUMENT",
                            f"骨骼“{rec.bone.name}”不支持参数“{key}”，可用参数：{list(BONE_KEYS)}。",
                            400,
                        )
                    if key in seen_k:
                        raise RigError("INVALID_ARGUMENT", f"骨骼“{rec.bone.name}”的参数“{key}”被重复指定。", 400)
                    seen_k.add(key)
                    old_val = cur_map[key]
                    new_val = self._apply_op(old_val, op, operand, key, f"骨骼“{rec.bone.name}”")
                    if key == "length" and new_val < 0.0:
                        raise RigError(
                            "INVALID_ARGUMENT",
                            f"骨骼“{rec.bone.name}”的参数“length”结果 {_r4(new_val)} 不能小于 0。",
                            400,
                        )
                    cur_map[key] = new_val

        cmds: list[Any] = []
        changed: list[dict[str, Any]] = []
        for bid in order_ids:
            orig_rec = by_id[bid]
            orig_map = _read_bone_map(orig_rec)
            new_map = updated_vals[bid]
            before_diff: dict[str, float] = {}
            after_diff: dict[str, float] = {}
            for key in sorted(touched_keys[bid]):
                old_val = orig_map[key]
                new_val = new_map[key]
                if abs(new_val - old_val) > NOOP_TOL:
                    before_diff[key] = _r4(old_val)
                    after_diff[key] = _r4(new_val)
                else:
                    new_map[key] = old_val
            if before_diff:
                new_setup = v.BoneLocal(
                    x=new_map["x"],
                    y=new_map["y"],
                    rotation=new_map["rotation"],
                    scale_x=new_map["scale_x"],
                    scale_y=new_map["scale_y"],
                    shear_x=new_map["shear_x"],
                    shear_y=new_map["shear_y"],
                )
                new_bone = replace(orig_rec.bone, length=new_map["length"], setup=new_setup)
                cmds.append(v.CommandPutBone(bone=new_bone))
                changed.append({"kind": "bone", "name": orig_rec.bone.name, "before": before_diff, "after": after_diff})
        return cmds, changed

    def undo(self, version: str, session: str | None = None) -> dict[str, Any]:
        """撤销一步，要求版本号与当前文档一致。"""

        def _impl() -> dict[str, Any]:
            sess = self._resolve_session(session)
            expected, _ = self._check_expected_version(sess, version)
            receipt = sess.undo(expected=expected)
            new_ver = v.Version.from_wire(receipt["version"])
            hist = receipt.get("history") or {}
            return {
                "session": sess.id,
                "version": encode_version(new_ver),
                "undo": int(hist.get("undo_steps", 0)),
                "redo": int(hist.get("redo_steps", 0)),
            }

        return self._run(_impl)

    def redo(self, version: str, session: str | None = None) -> dict[str, Any]:
        """重做一步，要求版本号与当前文档一致。"""

        def _impl() -> dict[str, Any]:
            sess = self._resolve_session(session)
            expected, _ = self._check_expected_version(sess, version)
            receipt = sess.redo(expected=expected)
            new_ver = v.Version.from_wire(receipt["version"])
            hist = receipt.get("history") or {}
            return {
                "session": sess.id,
                "version": encode_version(new_ver),
                "undo": int(hist.get("undo_steps", 0)),
                "redo": int(hist.get("redo_steps", 0)),
            }

        return self._run(_impl)

    def save_as(self, version: str, path: str, session: str | None = None) -> dict[str, Any]:
        """另存为新的 .zipzi 文件，绝不覆盖已有文件。"""

        def _impl() -> dict[str, Any]:
            if not isinstance(path, str) or not path.strip() or "\0" in path:
                raise RigError("INVALID_ARGUMENT", "path 必须是有效的文件路径字符串。", 400)
            target = Path(path)
            if not target.is_absolute():
                raise RigError("INVALID_ARGUMENT", "另存路径必须是绝对路径。", 400)
            if target.suffix.lower() != ".zipzi" or target.name.lower() == ".zipzi":
                raise RigError("INVALID_ARGUMENT", "另存路径必须以 .zipzi 结尾。", 400)
            if not target.parent.is_dir():
                raise RigError("INVALID_ARGUMENT", f"上层文件夹不存在：{target.parent}。", 400)
            if target.exists() or target.is_symlink():
                raise RigError("ALREADY_EXISTS", f"目标文件已存在，拒绝覆盖：{target}。请更换新文件名。", 409)

            sess = self._resolve_session(session)
            self._check_expected_version(sess, version)
            with sess.save(target) as job:
                receipt = job.wait()
            info_after = sess.info()
            saved_path = str(receipt.get("path") or target)
            return {
                "session": sess.id,
                "version": encode_version(info_after["version"]),
                "path": saved_path,
                "message": f"已另存为 {saved_path}。注意：Zipzi 编辑器当前已切换到打开这个新文件。",
            }

        return self._run(_impl)

    # ---- 测量、渲染与预览数据 ----

    def measure(
        self,
        motion: str,
        start: float = 0.0,
        seconds: float = 4.0,
        match: str | None = None,
        names: list[str] | None = None,
        fps: float = 20.0,
        session: str | None = None,
    ) -> dict[str, Any]:
        """测量指定骨骼尾端在动作播放期间的左右与上下移动范围及均值。"""

        def _impl() -> dict[str, Any]:
            start_f, seconds_f, fps_f, times = self._validate_time_grid(start, seconds, fps)
            has_match = match is not None and match != ""
            has_names = names is not None
            if has_match == has_names:
                raise RigError("INVALID_ARGUMENT", "请提供 match 或 names 之一来指定要测量的骨骼。", 400)

            sess = self._resolve_session(session)
            ver = sess.version
            source = v.QuerySourcePublished(value=ver)
            mot = self._resolve_motion(sess, source, motion)
            all_bones = self._query_all(sess, source, v.ObjectKind.BONE, v.BoneRecord)

            selected: list[Any] = []
            if has_names:
                if not isinstance(names, list) or not names or any(not isinstance(n, str) or not n for n in names):
                    raise RigError("INVALID_ARGUMENT", "names 必须是非空字符串列表。", 400)
                by_name: dict[str, list[Any]] = {}
                for rec in all_bones:
                    by_name.setdefault(rec.bone.name, []).append(rec)
                for nm in names:
                    found = by_name.get(nm, [])
                    if not found:
                        raise RigError("NOT_FOUND", f"找不到名为“{nm}”的骨骼。", 404)
                    if len(found) > 1:
                        raise RigError("AMBIGUOUS_NAME", f"存在多个名为“{nm}”的骨骼，无法唯一定位。", 409)
                    selected.append(found[0])
            else:
                if not isinstance(match, str):
                    raise RigError("INVALID_ARGUMENT", "match 必须是字符串。", 400)
                selected = [rec for rec in all_bones if match in rec.bone.name]
                if not selected:
                    raise RigError("NOT_FOUND", f"没有名称包含“{match}”的骨骼。", 404)

            bone_ids = [rec.bone.id for rec in selected]
            frames = self._sample_animation(sess, source, mot.id, times, bone_ids=bone_ids)
            xs_map: dict[str, list[float]] = {bid: [] for bid in bone_ids}
            ys_map: dict[str, list[float]] = {bid: [] for bid in bone_ids}
            for frame in frames:
                for b in frame["bones"]:
                    bid = b["bone_id"]
                    if bid in xs_map:
                        tip = b["tip"]
                        xs_map[bid].append(float(tip[0]))
                        ys_map[bid].append(float(tip[1]))

            results: list[dict[str, Any]] = []
            for rec in selected:
                bid = rec.bone.id
                xs = xs_map[bid]
                ys = ys_map[bid]
                if not xs:
                    raise RigError("INTERNAL", f"采样结果中缺少骨骼“{rec.bone.name}”。", 500)
                x_min, x_max = min(xs), max(xs)
                y_min, y_max = min(ys), max(ys)
                results.append(
                    {
                        "id": bid,
                        "name": rec.bone.name,
                        "x_min": _r4(x_min),
                        "x_max": _r4(x_max),
                        "x_range": _r4(x_max - x_min),
                        "x_mean": _r4(sum(xs) / len(xs)),
                        "y_min": _r4(y_min),
                        "y_max": _r4(y_max),
                        "y_range": _r4(y_max - y_min),
                        "y_mean": _r4(sum(ys) / len(ys)),
                    }
                )
            return {
                "session": sess.id,
                "version": encode_version(ver),
                "motion": mot.name,
                "start": _r4(start_f),
                "seconds": _r4(seconds_f),
                "fps": _r4(fps_f),
                "frames": len(frames),
                "bones": results,
            }

        return self._run(_impl)

    def render_png(
        self,
        motion: str,
        time: float,
        width: int = 800,
        session: str | None = None,
    ) -> dict[str, Any]:
        """使用 Zipzi 原生渲染输出指定时刻的单帧 PNG。"""

        def _impl() -> dict[str, Any]:
            t_val = _finite_number(time, "time")
            if t_val < 0.0:
                raise RigError("INVALID_ARGUMENT", "time 不能小于 0。", 400)
            w_in = _int_value(width, "width")
            if not 160 <= w_in <= 2000:
                raise RigError("INVALID_ARGUMENT", "width 必须在 160 到 2000 之间。", 400)

            sess = self._resolve_session(session)
            ver = sess.version
            source = v.QuerySourcePublished(value=ver)
            mot = self._resolve_motion(sess, source, motion)
            x0, y0, x1, y1 = self._resolve_view(sess, source)

            w = w_in if w_in % 2 == 0 else w_in - 1
            aspect = max(1e-6, (y1 - y0) / max(1e-6, x1 - x0))
            h = max(2, round(w * aspect))
            if h % 2 != 0:
                h += 1

            settings = v.RenderSettings(
                fps=v.RenderRate(num=20, den=1),
                range=v.RenderRangeSeconds(start=t_val, end=t_val + 0.05),
                size=v.RenderSizePixels(width=w, height=h),
                framing=v.RenderFramingCropRoi(rect=(float(x0), float(y0), float(x1), float(y1))),
            )
            scene = v.RenderScenePlayback(
                motions=((mot.id, 0.0),),
                physics=True,
                stabilized_start=True,
            )
            with sess.preview_render(
                scene,
                settings,
                v.RenderOutputFrames(),
                0,
                v.RenderPreviewViewFit(width=w, height=h),
                source=source,
            ) as job:
                job.wait(timeout=30)
                with job.blob() as blob:
                    png_bytes = R.read_all(blob)

            return {
                "session": sess.id,
                "version": encode_version(ver),
                "motion": mot.name,
                "time": _r4(t_val),
                "width": w,
                "height": h,
                "png": png_bytes,
            }

        return self._run(_impl)

    def model(self, session: str | None = None) -> dict[str, Any]:
        """读取轻量预览所需的模型静态信息、网格拓扑和告警列表。"""
        from array import array

        def _impl() -> dict[str, Any]:
            sess = self._resolve_session(session)
            info = sess.info()
            ver = v.Version.from_wire(info["version"])
            source = v.QuerySourcePublished(value=ver)

            motions_list = [_motion_to_dict(m) for m in self._query_motions(sess, source)]
            constraints_list = [
                _constraint_to_dict(c)
                for c in self._query_all(sess, source, v.ObjectKind.SKELETAL_CONSTRAINT, v.RigConstraint)
            ]
            bone_records = self._query_all(sess, source, v.ObjectKind.BONE, v.BoneRecord)
            bones_list = [_bone_to_dict(rec) for rec in bone_records]
            mesh_names = self._query_mesh_names(sess, source)

            rest_req = v.SampleRequest(
                input=v.SampleInputParameters(values=({},)),
                bones=v.BoneSelection(ids=()),
            )
            rest_frame = self._sample_request(sess, source, rest_req)["frames"][0]
            view = self._resolve_view(sess, source, rest_frame=rest_frame)

            geom = rest_frame["geometry"]
            warnings: list[str] = []
            seen_warnings: set[str] = set()

            def _warn(msg: str) -> None:
                if msg not in seen_warnings:
                    seen_warnings.add(msg)
                    warnings.append(msg)

            if geom.get("offscreens"):
                _warn("模型包含离屏渲染层（offscreens），轻量预览暂未还原此类效果。")
            if any("DrawMesh" not in step for step in geom.get("render_plan") or ()):
                _warn("模型绘制计划包含非网格绘制步骤，轻量预览将跳过这些步骤。")

            meshes: list[dict[str, Any]] = []
            for d in geom["drawables"]:
                mid = d["id"]
                mname = mesh_names.get(mid, "")
                raw_mode = d.get("raw_blend_mode")
                if raw_mode is None:
                    blend = "normal"
                elif raw_mode == 10:
                    blend = "screen"
                else:
                    blend = "normal"
                    _warn(f"存在未支持的混合模式原码（{raw_mode}），预览中将按普通模式显示。")

                if d.get("masks"):
                    _warn("模型包含网格遮罩（masks），轻量预览暂未还原此类遮罩。")

                mc = d.get("multiply_color") or (1.0, 1.0, 1.0)
                sc = d.get("screen_color") or (0.0, 0.0, 0.0)
                if any(abs(float(c) - 1.0) > 1e-4 for c in mc[:3]) or any(abs(float(c)) > 1e-4 for c in sc[:3]):
                    _warn("模型包含非默认颜色叠乘或滤色（multiply/screen color），轻量预览暂未还原此类着色。")

                uvs = d["uvs"]
                indices = d["indices"]
                if len(uvs) > 65535 or len(d["positions"]) > 65535 or any(ix < 0 or ix > 65535 for ix in indices):
                    raise RigError("UNSUPPORTED_MESH", f"网格“{mname or mid}”顶点数超过 65535，无法生成 uint16 索引。", 422)

                uv_arr = array("f", (coord for pt in uvs for coord in (pt["x"], pt["y"])))
                idx_arr = array("H", indices)
                meshes.append(
                    {
                        "id": mid,
                        "name": mname,
                        "tex": d.get("texture_asset_id"),
                        "blend": blend,
                        "uv": _to_le_b64(uv_arr),
                        "idx": _to_le_b64(idx_arr),
                    }
                )

            hist = info.get("history") or {}
            return {
                "session": sess.id,
                "version": encode_version(ver),
                "path": info.get("path"),
                "dirty": bool(info.get("dirty", False)),
                "undo": int(hist.get("undo_steps", 0)),
                "redo": int(hist.get("redo_steps", 0)),
                "view": view,
                "motions": motions_list,
                "constraints": constraints_list,
                "bones": bones_list,
                "meshes": meshes,
                "warnings": warnings,
            }

        return self._run(_impl)

    def texture(self, asset_id: str, session: str | None = None) -> bytes:
        """读取贴图并缩半编码为品质 90 的 WebP，按会话与资源 ID 在内存缓存（上限 256 MB）。"""

        def _impl() -> bytes:
            if not isinstance(asset_id, str) or not asset_id.strip():
                raise RigError("INVALID_ARGUMENT", "请提供贴图资源 ID。", 400)
            if Image is None:
                raise RigError("INTERNAL", "当前 Python 环境缺少 Pillow，无法编码 WebP 贴图。", 500)

            sess = self._resolve_session(session)
            ver = sess.version
            source = v.QuerySourcePublished(value=ver)
            res_map = self._query_asset_resources(sess, ver, source)
            resource = res_map.get(asset_id)
            cache_key: tuple[str, int, str, str] | None = (
                (sess.id, int(ver.generation), asset_id, resource) if resource else None
            )
            if cache_key is not None:
                cached = self._tex_cache.get(cache_key)
                if cached is not None:
                    self._tex_cache.move_to_end(cache_key)
                    return cached

            with sess.image_blob(asset_id, source=source) as blob:
                info = blob.info
                raw = R.read_all(blob)
            w = int(info["width"])
            h = int(info["height"])
            img = Image.frombytes("RGBA", (w, h), raw)
            half_w = max(1, w // 2)
            half_h = max(1, h // 2)
            if (half_w, half_h) != (w, h):
                img = img.resize((half_w, half_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "WEBP", quality=90)
            data = buf.getvalue()

            size = len(data)
            if cache_key is not None and size <= TEXTURE_CACHE_MAX_BYTES:
                while self._tex_cache and self._tex_cache_bytes + size > TEXTURE_CACHE_MAX_BYTES:
                    _, evicted = self._tex_cache.popitem(last=False)
                    self._tex_cache_bytes -= len(evicted)
                self._tex_cache[cache_key] = data
                self._tex_cache_bytes += size
            return data

        return self._run(_impl)

    def pose(
        self,
        motion: str,
        start: float = 0.0,
        seconds: float = 8.0,
        fps: float = 20.0,
        version: str | None = None,
        session: str | None = None,
    ) -> dict[str, Any]:
        """按同一文档版本分批采样动画网格、遮罩多边形、骨骼和绘制顺序。"""
        from array import array

        def _impl() -> dict[str, Any]:
            _, _, fps_f, times = self._validate_time_grid(start, seconds, fps)
            sess = self._resolve_session(session)
            if version is not None and version != "":
                ver, _ = self._check_expected_version(sess, version)
            else:
                ver = sess.version
            source = v.QuerySourcePublished(value=ver)

            mot = self._resolve_motion(sess, source, motion)
            bone_records = self._query_all(sess, source, v.ObjectKind.BONE, v.BoneRecord)
            model_bone_ids = [rec.bone.id for rec in bone_records]
            frames = self._sample_animation(sess, source, mot.id, times, bone_ids=None)
            n_frames = len(frames)

            drawables_0 = frames[0]["geometry"]["drawables"]
            n_meshes = len(drawables_0)
            ids_0 = [d["id"] for d in drawables_0]
            id_to_idx = {mid: i for i, mid in enumerate(ids_0)}

            # 对齐每帧 drawables 次序，保证与第 0 帧及 model 一致
            aligned_drawables: list[list[Mapping[str, Any]]] = [drawables_0]
            for frame in frames[1:]:
                cur_d = frame["geometry"]["drawables"]
                if len(cur_d) == n_meshes and [d["id"] for d in cur_d] == ids_0:
                    aligned_drawables.append(cur_d)
                else:
                    by_mid = {d["id"]: d for d in cur_d}
                    if len(by_mid) != n_meshes or any(mid not in by_mid for mid in ids_0):
                        raise RigError("UNSUPPORTED_ANIMATION", "动作播放期间网格列表发生变化，当前预览暂不支持。", 422)
                    aligned_drawables.append([by_mid[mid] for mid in ids_0])

            # 统计最大绝对坐标并预筛全程静止的网格
            max_abs = 0.0
            mesh_frames: list[tuple[bool, Any]] = []
            for i in range(n_meshes):
                p0 = aligned_drawables[0][i]["positions"]
                v_count = len(p0)
                raw_still = True
                for fi in range(1, n_frames):
                    pf = aligned_drawables[fi][i]["positions"]
                    if len(pf) != v_count:
                        raise RigError("UNSUPPORTED_ANIMATION", "动作播放期间网格顶点数发生变化，当前预览暂不支持。", 422)
                    if raw_still and pf != p0:
                        raw_still = False
                if raw_still:
                    vals = [coord for pt in p0 for coord in (pt["x"], pt["y"])]
                    if vals:
                        lo, hi = min(vals), max(vals)
                        peak = -lo if -lo > hi else hi
                        if peak > max_abs:
                            max_abs = peak
                    mesh_frames.append((True, vals))
                else:
                    per_frame: list[list[float]] = []
                    for fi in range(n_frames):
                        vals = [coord for pt in aligned_drawables[fi][i]["positions"] for coord in (pt["x"], pt["y"])]
                        if vals:
                            lo, hi = min(vals), max(vals)
                            peak = -lo if -lo > hi else hi
                            if peak > max_abs:
                                max_abs = peak
                        per_frame.append(vals)
                    mesh_frames.append((False, per_frame))

            scale = 8.0 if max_abs == 0.0 else min(8.0, 32000.0 / max_abs)
            sets: list[list[int]] = []
            pos_arr = array("h")
            for is_still, data in mesh_frames:
                if is_still:
                    q0 = [round(c * scale) for c in data]
                    sets.append([len(pos_arr), 1])
                    pos_arr.extend(q0)
                else:
                    q0 = [round(c * scale) for c in data[0]]
                    qs = [q0]
                    all_eq = True
                    for vals in data[1:]:
                        qf = [round(c * scale) for c in vals]
                        if all_eq and qf != q0:
                            all_eq = False
                        qs.append(qf)
                    if all_eq:
                        sets.append([len(pos_arr), 1])
                        pos_arr.extend(q0)
                    else:
                        sets.append([len(pos_arr), n_frames])
                        for qf in qs:
                            pos_arr.extend(qf)

            alpha_bytes = bytes(
                max(0, min(255, round(255.0 * float(d["opacity"]))))
                if d.get("visible") and d.get("enabled") and d.get("renderable")
                else 0
                for frame_d in aligned_drawables
                for d in frame_d
            )

            clips_0 = frames[0]["geometry"].get("polygon_clips") or []
            clips_out: list[dict[str, Any]] = []
            for ci, clip_0 in enumerate(clips_0):
                n_verts = len(clip_0["vertices"])
                clip_vals: list[float] = []
                for frame in frames:
                    f_clips = frame["geometry"].get("polygon_clips") or []
                    if ci >= len(f_clips) or len(f_clips[ci]["vertices"]) != n_verts:
                        raise RigError("UNSUPPORTED_ANIMATION", "动作播放期间裁剪多边形顶点数发生变化，暂不支持。", 422)
                    for pt in f_clips[ci]["vertices"]:
                        clip_vals.append(float(pt["x"]))
                        clip_vals.append(float(pt["y"]))
                clips_out.append(
                    {
                        "d": [int(x) for x in clip_0["drawables"]],
                        "inv": bool(clip_0["inverse"]),
                        "n": n_verts,
                        "p": _to_le_b64(array("f", clip_vals)),
                    }
                )

            # 骨骼世界坐标，次序与 model.bones 严格一致
            first_bone_ids = [b["bone_id"] for b in frames[0]["bones"]]
            same_bone_order = first_bone_ids == model_bone_ids
            bone_floats: list[float] = []
            for frame in frames:
                f_bones = frame["bones"]
                if same_bone_order and [b["bone_id"] for b in f_bones] == model_bone_ids:
                    ordered_bones = f_bones
                else:
                    by_bid = {b["bone_id"]: b for b in f_bones}
                    ordered_bones = [by_bid[bid] for bid in model_bone_ids if bid in by_bid]
                    if len(ordered_bones) != len(model_bone_ids):
                        raise RigError("INTERNAL", "采样帧中的骨骼列表与模型不一致。", 500)
                for b in ordered_bones:
                    ox, oy = b["world"]["origin"]
                    tx, ty = b["tip"]
                    bone_floats.extend((float(ox), float(oy), float(tx), float(ty)))

            order: list[list[Any]] = []
            prev_order: list[int] | None = None
            for fi, frame in enumerate(frames):
                cur_order = [
                    id_to_idx[step["DrawMesh"]["mesh_id"]]
                    for step in (frame["geometry"].get("render_plan") or ())
                    if "DrawMesh" in step and step["DrawMesh"]["mesh_id"] in id_to_idx
                ]
                if prev_order is None or cur_order != prev_order:
                    order.append([fi, cur_order])
                    prev_order = cur_order

            return {
                "session": sess.id,
                "version": encode_version(ver),
                "fps": _r4(fps_f),
                "frames": n_frames,
                "scale": scale,
                "sets": sets,
                "pos": _to_le_b64(pos_arr),
                "alpha": base64.b64encode(alpha_bytes).decode("ascii"),
                "clips": clips_out,
                "bones": _to_le_b64(array("f", bone_floats)),
                "order": order,
            }

        return self._run(_impl)


class EditorConnection:
    """管理到运行中 Zipzi 编辑器的惰性连接与断线重连（绝不自动重发写入）。"""

    def __init__(self, connector: Callable[[], Any] | None = None) -> None:
        self._connector = connector
        self._lock = threading.RLock()
        self._runtime: Any = None
        self._rig: Rig | None = None

    def _connect(self) -> Any:
        if self._connector is not None:
            return self._connector()
        if zipzi is None:
            raise RigError("NOT_RUNNING", "当前环境未安装 zipzi SDK，无法连接编辑器。", 503)
        return zipzi.connect()

    def _drop_locked(self) -> None:
        rig = self._rig
        rt = self._runtime
        self._rig = None
        self._runtime = None
        if rig is not None:
            try:
                rig.close()
            except Exception:
                pass
        if rt is not None:
            try:
                rt.close()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._drop_locked()

    def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        """延迟连接并在发生断线错误时清理旧连接，使下一次调用重新连接。"""
        with self._lock:
            if self._rig is None:
                try:
                    rt = self._connect()
                except BaseException as exc:
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    raise translate_error(exc) from exc
                if isinstance(rt, Rig):
                    self._rig = rt
                    self._runtime = None
                elif hasattr(rt, "status") and hasattr(rt, "model") and not hasattr(rt, "sessions"):
                    # 方便测试注入假 Rig 对象
                    self._rig = rt  # type: ignore[assignment]
                    self._runtime = None
                else:
                    self._runtime = rt
                    self._rig = Rig(rt)
            rig = self._rig
            try:
                return getattr(rig, method)(*args, **kwargs)
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                err = translate_error(exc)
                if is_disconnect_error(exc) or is_disconnect_error(err):
                    self._drop_locked()
                raise err from exc


__all__ = [
    "BONE_KEYS",
    "CONSTRAINT_KINDS",
    "EditorConnection",
    "MAX_FRAMES",
    "MAX_SAMPLE_BATCH",
    "Rig",
    "RigError",
    "STALE_MESSAGE",
    "decode_version",
    "encode_version",
    "is_disconnect_error",
    "translate_error",
]
