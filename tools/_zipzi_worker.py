"""在 Zipzi 独立 Python 环境中以 `python -I` 运行的内部工作脚本。

供 zipzi_bridge.py 通过 subprocess 调用，输出单行 JSON 结果至 stdout。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import zipzi
from zipzi import values as v


MARKER = "__ZIPZI_RESULT__="


def _emit(obj: Dict[str, Any]) -> None:
    sys.stdout.write(MARKER + json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _counts_to_dict(desc: Any) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for k, val in (getattr(desc, "counts", None) or {}).items():
        key_name = getattr(k, "value", str(k))
        out[str(key_name)] = int(val)
    return out


def _stringify_items(items: Any) -> List[str]:
    if not items:
        return []
    return [str(x) for x in items]


def _default_framing_from_session(
    session: Any,
) -> Tuple[Any, Optional[Tuple[float, float, float, float]], str]:
    """依次从 source_canvas、export.bounds 或 AutoFit 决定默认渲染裁切范围。"""
    summary = session.query(v.QuerySummary()).value
    setup = summary.get("setup") or {}

    sc = setup.get("source_canvas")
    if sc is not None:
        w = float(sc["width"])
        h = float(sc["height"])
        origin = sc.get("origin") or {"x": 0.0, "y": 0.0}
        ox = float(origin["x"])
        oy = float(origin["y"])
        roi = (ox, oy, ox + w, oy + h)
        return v.RenderFramingCropRoi(rect=roi), roi, "source_canvas"

    export_cfg = setup.get("export") or {}
    bounds = export_cfg.get("bounds")
    if bounds is not None and len(bounds) == 4:
        roi = tuple(float(x) for x in bounds)
        return v.RenderFramingCropRoi(rect=roi), roi, "export.bounds"

    return v.RenderFramingAutoFit(padding_model=0.0), None, "auto_fit"


def _set_canvas_export_bounds(session: Any, json_path: Path) -> None:
    """从 Spine JSON 的 skeleton.{x,y,width,height} 写入 export.bounds，便于 movie 使用默认画布 ROI。"""
    try:
        skel = json.loads(json_path.read_text(encoding="utf-8")).get("skeleton") or {}
        sx = skel.get("x")
        sy = skel.get("y")
        sw = skel.get("width")
        sh = skel.get("height")
        if not all(isinstance(z, (int, float)) for z in (sx, sy, sw, sh)):
            return
        if float(sw) <= 0 or float(sh) <= 0:
            return
        cur = session.query(v.QuerySummary()).value["setup"]["export"]
        if cur.get("bounds") is not None:
            return
        exp_old = v.ExportSettings(
            pixels_per_unit=cur["pixels_per_unit"],
            padding_pixels=cur["padding_pixels"],
            padding_fraction=cur["padding_fraction"],
            minimum_extent=cur["minimum_extent"],
            bounds=cur["bounds"],
        )
        exp_new = v.ExportSettings(
            pixels_per_unit=cur["pixels_per_unit"],
            padding_pixels=cur["padding_pixels"],
            padding_fraction=cur["padding_fraction"],
            minimum_extent=cur["minimum_extent"],
            bounds=(float(sx), float(sy), float(sx) + float(sw), float(sy) + float(sh)),
        )
        draft = session.draft("Set canvas export bounds")
        draft.apply(
            v.CommandDocument(
                edit=v.DocumentAuthoringEditPatch(
                    expected=v.DocumentValueExportSettings(value=exp_old),
                    value=v.DocumentValueExportSettings(value=exp_new),
                )
            )
        )
        draft.publish()
    except Exception:
        pass


def cmd_import_spine(args: List[str]) -> int:
    json_path = Path(args[0]).resolve()
    out_zipzi = Path(args[1]).resolve()
    force = len(args) > 2 and args[2] == "--force"
    out_zipzi.parent.mkdir(parents=True, exist_ok=True)

    with zipzi.local() as rt:
        s = rt.sessions.create()
        t0 = time.time()
        try:
            with s.import_project(json_path, v.ImportFormat.SPINE) as job:
                imp_res = job.wait()
            elapsed = round(time.time() - t0, 2)

            warnings = _stringify_items(imp_res.get("warnings") if hasattr(imp_res, "get") else None)
            diagnostics = _stringify_items(imp_res.get("diagnostics") if hasattr(imp_res, "get") else None)

            _set_canvas_export_bounds(s, json_path)

            desc1 = s.model.describe()
            counts1 = _counts_to_dict(desc1)
            motions1 = [m.name for m in desc1.motions]

            if force and out_zipzi.exists():
                out_zipzi.unlink()
            with s.save(out_zipzi) as job:
                job.wait()
            s.close()

            # 重新打开核对动作与网格数量
            s2 = rt.sessions.create()
            try:
                with s2.open(out_zipzi) as job:
                    job.wait()
                desc2 = s2.model.describe()
                counts2 = _counts_to_dict(desc2)
                motions2 = [m.name for m in desc2.motions]
            finally:
                s2.close()

            _emit(
                {
                    "ok": len(motions1) == len(motions2),
                    "elapsed_sec": elapsed,
                    "out_zipzi": str(out_zipzi),
                    "size_bytes": out_zipzi.stat().st_size,
                    "counts": counts1,
                    "reopened_counts": counts2,
                    "motions": motions1,
                    "reopened_motions": motions2,
                    "warnings": warnings,
                    "diagnostics": diagnostics,
                }
            )
            return 0 if len(motions1) == len(motions2) else 1
        except Exception as exc:
            try:
                s.close(discard_modified=True)
            except Exception:
                pass
            _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return 1


def cmd_render_movie(args: List[str]) -> int:
    payload = json.loads(args[0])
    in_zipzi = Path(payload["in_zipzi"]).resolve()
    clip_name = str(payload["clip"])
    out_mp4 = Path(payload["out_mp4"]).resolve()
    width = int(payload["width"])
    height = int(payload["height"])
    fps = int(payload["fps"])
    seconds_arg: Optional[float] = payload.get("seconds")
    roi_arg: Optional[List[float]] = payload.get("roi")

    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    with zipzi.local() as rt:
        s = rt.sessions.create()
        try:
            with s.open(in_zipzi) as job:
                job.wait()
            desc = s.model.describe()
            motion_map = {m.name: m for m in desc.motions}
            if clip_name not in motion_map:
                _emit(
                    {
                        "ok": False,
                        "error": f"找不到动作“{clip_name}”，此项目可用动作：{list(motion_map.keys())}",
                    }
                )
                return 1

            motion = motion_map[clip_name]
            clip_id = motion.id
            if seconds_arg is not None and seconds_arg > 0:
                secs = float(seconds_arg)
            else:
                dur = float(getattr(motion, "duration", 0.0) or 0.0)
                secs = dur if dur > 0.05 else 30.0

            if roi_arg is not None and len(roi_arg) == 4:
                roi_val: Optional[Tuple[float, float, float, float]] = tuple(float(x) for x in roi_arg)
                framing: Any = v.RenderFramingCropRoi(rect=roi_val)
                roi_source = "cli"
            else:
                framing, roi_val, roi_source = _default_framing_from_session(s)

            # 物理先预热一圈（0..secs），再录制第二圈（secs..2*secs）
            scene = v.RenderScenePlayback(
                motions=((clip_id, 0.0), (clip_id, secs)),
                physics=True,
                stabilized_start=True,
            )
            settings = v.RenderSettings(
                fps=v.RenderRate(num=fps, den=1),
                range=v.RenderRangeSeconds(start=secs, end=2.0 * secs),
                size=v.RenderSizePixels(width=width, height=height),
                framing=framing,
            )
            output = v.RenderOutputMovie(
                codec=v.RenderCodec.H264,
                quality=v.RenderQuality.HIGH,
                background=(255, 255, 255),
            )

            with s.plan_render(scene, settings, output) as job:
                plan = job.wait()
            plan_issues = _stringify_items(getattr(plan, "issues", None))
            if roi_val is None and getattr(plan, "view", None) is not None:
                roi_val = tuple(float(x) for x in plan.view.roi)

            t0 = time.time()
            with s.render_movie(out_mp4, scene, settings, output, overwrite=True) as job:
                job.wait()
            elapsed = round(time.time() - t0, 2)

            _emit(
                {
                    "ok": True,
                    "out_mp4": str(out_mp4),
                    "size_bytes": out_mp4.stat().st_size,
                    "clip": clip_name,
                    "seconds": secs,
                    "fps": fps,
                    "width": width,
                    "height": height,
                    "roi": list(roi_val) if roi_val is not None else [],
                    "roi_source": roi_source,
                    "plan_issues": plan_issues,
                    "elapsed_sec": elapsed,
                }
            )
            return 0
        except Exception as exc:
            _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return 1
        finally:
            try:
                s.close(discard_modified=True)
            except Exception:
                pass


def main() -> int:
    if len(sys.argv) < 2:
        _emit({"ok": False, "error": "缺少 worker 子命令。"})
        return 1
    action = sys.argv[1]
    if action == "import_spine":
        return cmd_import_spine(sys.argv[2:])
    if action == "render_movie":
        return cmd_render_movie(sys.argv[2:])
    _emit({"ok": False, "error": f"未知的 worker 子命令：{action}"})
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
