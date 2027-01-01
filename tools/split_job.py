#!/usr/bin/env python3
"""动态壁纸“拆分”工具：plan、prepare、place。

将“裁图与提示词准备 → 交由任意生图工具生成透明部件 → ECC 对位与原图还原 → 输出 layer-pack/1 图层包”
整理为完全离线、适用于任何图片的命令流程。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from pack_tools import VALID_BLENDS, composite_pack


RATIO_MAP: Dict[str, float] = {
    "1:1": 1.0,
    "4:3": 4.0 / 3.0,
    "3:4": 3.0 / 4.0,
    "16:9": 16.0 / 9.0,
    "9:16": 9.0 / 16.0,
    "3:2": 3.0 / 2.0,
    "2:3": 2.0 / 3.0,
    "21:9": 21.0 / 9.0,
}

RESOLUTION_LONG_EDGE: Dict[str, int] = {
    "1K": 1024,
    "2K": 2048,
    "4K": 4096,
}

_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")
_LUM_WEIGHTS = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def _write_utf8(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _load_jobs_config(jobs_path: Path) -> Dict[str, Any]:
    if not jobs_path.is_file():
        raise FileNotFoundError(f"找不到工作文件：{jobs_path}")
    with jobs_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"工作文件根节点必须是 JSON 对象：{jobs_path}")
    return data


def _resolve_rel(base_dir: Path, raw_path: str) -> Path:
    p = Path(raw_path)
    return p if p.is_absolute() else (base_dir / p)


def build_job_prompt(cfg: Dict[str, Any], job: Dict[str, Any]) -> str:
    """组装单件 job 的完整提示词（支持逐件覆盖 prompt 或沿用顶层模板）。"""
    explicit = job.get("prompt")
    if isinstance(explicit, str) and explicit.strip():
        return explicit

    p_cfg = cfg.get("prompt") or {}
    base = str(job.get("prompt_base") if job.get("prompt_base") is not None else p_cfg.get("base", ""))
    mark_txt = str(p_cfg.get("mark", "")) if job.get("mark") else ""
    rule = str(job.get("prompt_rule") if job.get("prompt_rule") is not None else p_cfg.get("rule", ""))
    what = str(job.get("what", "")).strip()

    head = f"{base}{mark_txt}{rule}"
    if what:
        return f"{head}\n\n要保留的部件：{what}" if head else what
    return head


def validate_jobs_config(
    jobs_path: Path,
    allow_missing_source: bool = False,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """检查 split_jobs.json 格式，返回 (config, 错误列表)。"""
    errors: List[str] = []
    try:
        cfg = _load_jobs_config(jobs_path)
    except Exception as exc:
        return None, [str(exc)]

    base_dir = jobs_path.parent

    if cfg.get("format") != "split-jobs/1":
        errors.append(
            f"format 字段必须为 'split-jobs/1'，当前为 {cfg.get('format')!r}。"
        )

    source_raw = cfg.get("source")
    if not source_raw or not isinstance(source_raw, str):
        errors.append("缺少有效的 source 原图路径。")
    elif not allow_missing_source:
        src_path = _resolve_rel(base_dir, source_raw)
        if not src_path.is_file():
            errors.append(
                f"找不到原图文件：{src_path}（若原图尚未准备好，可使用 --no-source 跳过文件存在性检查）。"
            )

    scale = cfg.get("canvas_scale", 1)
    if not isinstance(scale, (int, float)) or float(scale) <= 0:
        errors.append(f"canvas_scale 必须为正数，当前为 {scale!r}。")

    res_name = str(cfg.get("resolution", "2K")).upper()
    if res_name not in RESOLUTION_LONG_EDGE:
        errors.append(
            f"resolution '{res_name}' 不支持，请使用 {', '.join(sorted(RESOLUTION_LONG_EDGE))}。"
        )

    groups_raw = cfg.get("groups")
    group_names: Set[str] = set()
    if not isinstance(groups_raw, list) or not groups_raw:
        errors.append("groups 必须为非空列表，至少需要一个分组。")
    else:
        for idx, g in enumerate(groups_raw):
            if not isinstance(g, dict) or not g.get("name"):
                errors.append(f"第 {idx + 1} 个分组缺少 name 字段。")
                continue
            gname = str(g["name"])
            if gname in group_names:
                errors.append(f"分组名称重复：“{gname}”。")
            group_names.add(gname)

    jobs_raw = cfg.get("jobs")
    if not isinstance(jobs_raw, list) or not jobs_raw:
        errors.append("jobs 必须为非空列表。")
        return cfg, errors

    seen_ids: Dict[str, int] = {}
    for idx, job in enumerate(jobs_raw):
        tag = f"第 {idx + 1} 项任务"
        if not isinstance(job, dict):
            errors.append(f"{tag}不是 JSON 对象。")
            continue

        jid = job.get("id")
        jname = job.get("name", "")
        if not isinstance(jid, str) or not jid:
            errors.append(f"{tag}（{jname}）缺少 id。")
            continue
        label = f"任务“{jname or jid}”({jid})"

        if not _JOB_ID_RE.fullmatch(jid):
            errors.append(f"{label}：id 只能包含英文字母、数字和下划线（A-Z, a-z, 0-9, _）。")
        if jid in seen_ids:
            errors.append(f"{label}：id 重复，与第 {seen_ids[jid] + 1} 项任务重名。")
        else:
            seen_ids[jid] = idx

        gname = job.get("group")
        if not gname or gname not in group_names:
            errors.append(
                f"{label}：分组 {gname!r} 不存在于 groups 列表中（已有：{', '.join(sorted(group_names))}）。"
            )

        box = job.get("box")
        box_ok = False
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(isinstance(v, (int, float)) for v in box)
        ):
            errors.append(f"{label}：box 必须是 4 个数字 [x0, y0, x1, y1]，当前为 {box!r}。")
        else:
            x0, y0, x1, y1 = (float(v) for v in box)
            if x1 <= x0 or y1 <= y0:
                errors.append(f"{label}：box 宽高必须大于 0，当前为 {box}。")
            else:
                box_ok = True

        ratio_str = job.get("ratio")
        if ratio_str not in RATIO_MAP:
            errors.append(
                f"{label}：ratio {ratio_str!r} 不支持（支持：{', '.join(RATIO_MAP.keys())}）。"
            )
        elif box_ok:
            bw = float(box[2]) - float(box[0])
            bh = float(box[3]) - float(box[1])
            target_r = RATIO_MAP[ratio_str]
            rel_diff = abs((bw / bh) / target_r - 1.0)
            if rel_diff >= 0.012:
                errors.append(
                    f"{label}：box 宽高比 {bw:.0f}/{bh:.0f} ({bw / bh:.4f}) 与 ratio '{ratio_str}' ({target_r:.4f}) 相差 {rel_diff * 100:.2f}%，超过 1.2% 上限。"
                )

        mark = job.get("mark")
        if mark is not None:
            if not isinstance(mark, list):
                errors.append(f"{label}：mark 必须是多边形列表（例如 [[[x,y],...]]）。")
            elif box_ok:
                x0, y0, x1, y1 = (float(v) for v in box)
                for p_idx, poly in enumerate(mark):
                    if not isinstance(poly, list) or len(poly) < 3:
                        errors.append(f"{label}：mark 第 {p_idx + 1} 个多边形至少需要 3 个点。")
                        continue
                    for pt_idx, pt in enumerate(poly):
                        if (
                            not isinstance(pt, list)
                            or len(pt) != 2
                            or not all(isinstance(v, (int, float)) for v in pt)
                        ):
                            errors.append(f"{label}：mark 第 {p_idx + 1} 个多边形第 {pt_idx + 1} 点格式错误。")
                            continue
                        px, py = float(pt[0]), float(pt[1])
                        if not (x0 <= px <= x1 and y0 <= py <= y1):
                            errors.append(
                                f"{label}：mark 第 {p_idx + 1} 个多边形第 {pt_idx + 1} 点 ({px:g}, {py:g}) 超出 box 范围 {box}。"
                            )

        blend = job.get("blend", "normal")
        if blend not in VALID_BLENDS:
            errors.append(f"{label}：混合模式 {blend!r} 不支持（支持：{', '.join(VALID_BLENDS)}）。")

        if not build_job_prompt(cfg, job).strip():
            errors.append(f"{label}：提示词为空，请填写 what 或 prompt。")

        refs = job.get("refs")
        if refs is not None:
            if not isinstance(refs, list):
                errors.append(f"{label}：refs 必须是路径或 URL 列表。")
            elif not allow_missing_source:
                for ref in refs:
                    ref_s = str(ref)
                    if ref_s.startswith(("http://", "https://")):
                        continue
                    ref_p = _resolve_rel(base_dir, ref_s)
                    if not ref_p.is_file():
                        errors.append(f"{label}：找不到参考图：{ref_p}。")

        pieces = job.get("pieces")
        if pieces is not None:
            if not isinstance(pieces, dict):
                errors.append(f"{label}：pieces 必须是 JSON 对象。")
            else:
                p_names = pieces.get("names")
                p_ids = pieces.get("ids")
                if p_names is not None:
                    if not isinstance(p_names, list) or not p_names or not all(isinstance(x, str) and x.strip() for x in p_names):
                        errors.append(f"{label}：pieces.names 必须是非空字符串列表。")
                if p_ids is not None:
                    if not isinstance(p_ids, list) or not p_ids or not all(isinstance(x, str) and _JOB_ID_RE.fullmatch(x) for x in p_ids):
                        errors.append(f"{label}：pieces.ids 必须是英文数字与下划线字符串列表。")
                    elif len(set(p_ids)) != len(p_ids):
                        errors.append(f"{label}：pieces.ids 中存在重复 id。")
                if isinstance(p_names, list) and isinstance(p_ids, list) and len(p_names) != len(p_ids):
                    errors.append(f"{label}：pieces.names（{len(p_names)} 项）与 pieces.ids（{len(p_ids)} 项）数量不一致。")
                min_area = pieces.get("min_area", 40)
                if not isinstance(min_area, (int, float)) or float(min_area) < 0:
                    errors.append(f"{label}：pieces.min_area 必须 >= 0。")
                gap = pieces.get("gap", 0)
                if not isinstance(gap, (int, float)) or float(gap) < 0:
                    errors.append(f"{label}：pieces.gap 必须 >= 0。")
                sort_mode = pieces.get("sort", "x")
                if sort_mode not in ("x", "y", "area"):
                    errors.append(f"{label}：pieces.sort 必须为 x、y 或 area，当前为 {sort_mode!r}。")

    # 收集全部可用图层 id（含 pieces.ids）供 clip 检查与重复检查
    all_target_ids: Set[str] = set(seen_ids.keys())
    piece_id_owner: Dict[str, str] = {}
    for job in jobs_raw:
        if not isinstance(job, dict):
            continue
        jid = str(job.get("id") or "")
        pieces = job.get("pieces")
        if isinstance(pieces, dict) and isinstance(pieces.get("ids"), list):
            for pid in pieces["ids"]:
                if isinstance(pid, str):
                    if pid in piece_id_owner:
                        errors.append(f"pieces.ids 重复：“{pid}”同时出现在任务 ({piece_id_owner[pid]}) 与 ({jid}) 中。")
                    else:
                        piece_id_owner[pid] = jid
                        all_target_ids.add(pid)

    for job in jobs_raw:
        if not isinstance(job, dict):
            continue
        jid = job.get("id", "")
        clip = job.get("clip")
        if isinstance(clip, dict):
            for c_src, c_tgt in clip.items():
                if c_tgt is not None and c_tgt not in all_target_ids:
                    errors.append(f"任务 ({jid}) 分件 ({c_src})：clip 目标 {c_tgt!r} 不存在于 jobs/pieces 列表中。")
        elif clip is not None:
            if clip == jid:
                errors.append(f"任务 ({jid})：clip 不可指向自己。")
            elif clip not in all_target_ids:
                errors.append(f"任务 ({jid})：clip 目标 {clip!r} 不存在于 jobs/pieces 列表中。")

    return cfg, errors


def _filter_jobs(jobs: Sequence[Dict[str, Any]], only_csv: Optional[str]) -> List[Dict[str, Any]]:
    if not only_csv:
        return list(jobs)
    wanted = [x.strip() for x in only_csv.split(",") if x.strip()]
    known = {j["id"] for j in jobs}
    unknown = [x for x in wanted if x not in known]
    if unknown:
        raise ValueError(f"--only 指定了不存在的 id：{', '.join(unknown)}")
    wanted_set = set(wanted)
    return [j for j in jobs if j["id"] in wanted_set]


# ---------------------------------------------------------------------------
# 子命令 1：plan
# ---------------------------------------------------------------------------


def run_plan(jobs_path: Path, no_source: bool = False) -> Tuple[bool, List[str]]:
    cfg, errors = validate_jobs_config(jobs_path, allow_missing_source=no_source)
    if errors or cfg is None:
        print(f"[plan] 检查失败（{jobs_path}），共 {len(errors)} 项错误：", file=sys.stderr)
        for i, err in enumerate(errors, start=1):
            print(f"  {i}. {err}", file=sys.stderr)
        return False, errors

    jobs_sorted = sorted(cfg["jobs"], key=lambda j: (j.get("order", 0), j["id"]))
    resolution = str(cfg.get("resolution", "2K")).upper()
    scale = cfg.get("canvas_scale", 1)

    print(f"[plan] 检查通过：{cfg.get('title') or jobs_path.name}")
    print(f"  原图：{cfg.get('source')}（{'已跳过文件检查' if no_source else '存在'}）｜缩放：{scale}x")
    print(f"  裁图分辨率：{resolution}｜分组：{len(cfg['groups'])} 个")
    print("")
    print(f"  {'顺序':>4}  {'ID':<16}  {'名称':<14}  {'分组':<12}  {'比例':<5}  {'Box':<24}  {'标记'}")
    print("  " + "-" * 90)
    for j in jobs_sorted:
        b = j["box"]
        box_s = f"[{b[0]:g},{b[1]:g},{b[2]:g},{b[3]:g}]"
        mark_s = f"{len(j['mark'])} 区" if j.get("mark") else "-"
        print(
            f"  {int(j.get('order', 0)):>4}  {j['id']:<16}  {j.get('name', ''):<14}  "
            f"{j['group']:<12}  {j['ratio']:<5}  {box_s:<24}  {mark_s}"
        )
    print("")
    print(f"  总共需要生成 {len(jobs_sorted)} 张图（裁图分辨率：{resolution}）。")
    return True, []


# ---------------------------------------------------------------------------
# 子命令 2：prepare
# ---------------------------------------------------------------------------


def _crop_source_for_job(src_rgba: Image.Image, box: Sequence[float]) -> Image.Image:
    """从原图裁切 box（允许超出原图，超出部分保持透明），再合成到纯白底 RGB。"""
    x0, y0, x1, y1 = (int(round(float(v))) for v in box)
    bw, bh = x1 - x0, y1 - y0
    canvas = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    canvas.paste(src_rgba, (-x0, -y0))
    white_bg = Image.new("RGBA", (bw, bh), (255, 255, 255, 255))
    white_bg.alpha_composite(canvas)
    return white_bg.convert("RGB")


def _render_job_inputs(
    cfg: Dict[str, Any],
    src_rgba: Image.Image,
    job: Dict[str, Any],
) -> Tuple[Image.Image, Optional[Image.Image], str]:
    """根据当前 jobs.json 生成单件任务的输入图、标记图（可选）与完整提示词。"""
    res_name = str(cfg.get("resolution", "2K")).upper()
    long_edge = RESOLUTION_LONG_EDGE[res_name]
    box = [float(v) for v in job["box"]]
    ratio = RATIO_MAP[job["ratio"]]
    sz = (
        (long_edge, int(round(long_edge / ratio)))
        if ratio >= 1.0
        else (int(round(long_edge * ratio)), long_edge)
    )

    cropped = _crop_source_for_job(src_rgba, box)
    resized = cropped.resize(sz, Image.LANCZOS)

    marked_rgb: Optional[Image.Image] = None
    if job.get("mark"):
        x0, y0, x1, y1 = box
        kx = sz[0] / (x1 - x0)
        ky = sz[1] / (y1 - y0)
        ov = Image.new("RGBA", sz, (0, 0, 0, 0))
        draw = ImageDraw.Draw(ov)
        for poly in job["mark"]:
            pts = [((float(px) - x0) * kx, (float(py) - y0) * ky) for px, py in poly]
            draw.polygon(pts, fill=(255, 0, 0, 120))
            draw.line(pts + [pts[0]], fill=(255, 0, 0, 255), width=8)
        marked = resized.convert("RGBA")
        marked.alpha_composite(ov)
        marked_rgb = marked.convert("RGB")

    prompt_txt = build_job_prompt(cfg, job)
    return resized, marked_rgb, prompt_txt


def run_prepare(
    jobs_path: Path,
    out_dir: Path,
    only: Optional[str] = None,
) -> Dict[str, Any]:
    cfg, errors = validate_jobs_config(jobs_path, allow_missing_source=False)
    if errors or cfg is None:
        raise ValueError("工作文件检查失败：\n  " + "\n  ".join(errors))

    selected = _filter_jobs(cfg["jobs"], only)
    src_path = _resolve_rel(jobs_path.parent, cfg["source"])
    src_rgba = Image.open(src_path).convert("RGBA")

    in_dir = out_dir / "in"
    in_dir.mkdir(parents=True, exist_ok=True)
    gen_dir = out_dir / "gen"

    prepared: List[Dict[str, Any]] = []
    for job in selected:
        jid = job["id"]
        resized, marked_rgb, prompt_txt = _render_job_inputs(cfg, src_rgba, job)

        img_out = in_dir / f"{jid}.png"
        resized.save(img_out, format="PNG")

        mark_out = in_dir / f"{jid}_mark.png"
        if marked_rgb is not None:
            marked_rgb.save(mark_out, format="PNG")
        elif mark_out.exists():
            mark_out.unlink()

        txt_out = in_dir / f"{jid}.txt"
        _write_utf8(txt_out, prompt_txt + "\n")

        prepared.append(
            {
                "id": jid,
                "name": job.get("name", jid),
                "image": str(img_out),
                "mark": str(mark_out) if marked_rgb is not None else None,
                "prompt": str(txt_out),
                "output_png": str(gen_dir / f"{jid}.png"),
                "size": list(resized.size),
            }
        )

    return {
        "out_dir": str(in_dir),
        "gen_dir": str(gen_dir),
        "count": len(prepared),
        "items": prepared,
    }


# ---------------------------------------------------------------------------
# 子命令 3：place（ECC 对位 + 成片可见区判断 + 2*scale RGB 过渡 + 完整保留 alpha）
# ---------------------------------------------------------------------------


def _resize_premul_float(rgba: np.ndarray, target_w: int, target_h: int) -> np.ndarray:
    """在预乘空间缩放 float32 RGBA [0..255]，返回预乘 RGBA float32。"""
    pm = rgba.astype(np.float32).copy()
    pm[..., :3] *= pm[..., 3:4] / 255.0
    if pm.shape[1] == target_w and pm.shape[0] == target_h:
        return pm
    interp = cv2.INTER_AREA if (target_w < pm.shape[1] or target_h < pm.shape[0]) else cv2.INTER_CUBIC
    resized = cv2.resize(pm, (target_w, target_h), interpolation=interp)
    return np.clip(resized, 0.0, 255.0)


def _unpremul_float(pm: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    a = np.clip(pm[..., 3], 0.0, 255.0)
    rgb = np.zeros_like(pm[..., :3], dtype=np.float32)
    mask = a > 0.5
    rgb[mask] = np.clip(pm[..., :3][mask] * (255.0 / a[mask, None]), 0.0, 255.0)
    return rgb, a


def _extract_region(full: np.ndarray, bx0: int, by0: int, bx1: int, by1: int) -> Tuple[np.ndarray, np.ndarray]:
    """从全画布截取 [bx0:bx1, by0:by1]，超出范围补 0 并返回 in_bounds 遮罩。"""
    H, W = full.shape[:2]
    bw, bh = bx1 - bx0, by1 - by0
    shape = (bh, bw) + full.shape[2:]
    crop = np.zeros(shape, dtype=full.dtype)
    in_bounds = np.zeros((bh, bw), dtype=bool)

    sx0, sy0 = max(bx0, 0), max(by0, 0)
    sx1, sy1 = min(bx1, W), min(by1, H)
    if sx1 > sx0 and sy1 > sy0:
        crop[sy0 - by0 : sy1 - by0, sx0 - bx0 : sx1 - bx0] = full[sy0:sy1, sx0:sx1]
        in_bounds[sy0 - by0 : sy1 - by0, sx0 - bx0 : sx1 - bx0] = True
    return crop, in_bounds


def _ecc_align_layer(
    gen_pm: np.ndarray,
    orig_crop: np.ndarray,
    unclaimed_crop: np.ndarray,
    in_bounds: np.ndarray,
    scale: float,
    transparent: bool,
) -> Tuple[np.ndarray, float, float, bool, Optional[str]]:
    """以原图可见像素进行 ECC 仿射对位（先平移粗对位，再 MOTION_AFFINE 精修）。"""
    bh, bw = orig_crop.shape[:2]
    gen_rgb, gen_a = _unpremul_float(gen_pm)

    fg_mask = (gen_a > 100.0) & in_bounds & unclaimed_crop
    if int(fg_mask.sum()) < 25:
        return gen_pm, 0.0, 0.0, False, "可见对位像素不足（<25 px），保持原位"

    dil_r = max(6, int(round(8 * scale)))
    k_dil = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * dil_r + 1, 2 * dil_r + 1))
    fg_dilated = cv2.dilate((gen_a > 100.0).astype(np.uint8), k_dil) > 0

    k_er = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    unclaimed_safe = cv2.erode(unclaimed_crop.astype(np.uint8), k_er) > 0
    if int((unclaimed_safe & fg_mask).sum()) < 25:
        unclaimed_safe = unclaimed_crop

    ecc_mask = (fg_dilated & in_bounds & unclaimed_safe).astype(np.uint8) * 255
    if int(cv2.countNonZero(ecc_mask)) < 40:
        return gen_pm, 0.0, 0.0, False, "有效 ECC 遮罩过小，保持原位"

    # 透明背景填补：取远离生成物体边缘的外围原图背景中位色，避免偏移造成原图重影边
    a01 = (gen_a / 255.0)[..., None]
    if transparent:
        outer_r = max(14, int(round(16 * scale)))
        k_out = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * outer_r + 1, 2 * outer_r + 1))
        fg_outer = cv2.dilate((gen_a > 100.0).astype(np.uint8), k_out) > 0
        bg_ring = fg_outer & (~fg_dilated) & in_bounds & unclaimed_safe
        if int(bg_ring.sum()) >= 20:
            bg_fill = np.median(orig_crop[bg_ring], axis=0).astype(np.float32)
            comp_gen = gen_rgb * a01 + bg_fill[None, None, :] * (1.0 - a01)
        else:
            comp_gen = gen_rgb * a01 + orig_crop * (1.0 - a01)
    else:
        comp_gen = gen_rgb * a01 + orig_crop * (1.0 - a01)

    t_gray = cv2.GaussianBlur((orig_crop @ _LUM_WEIGHTS).astype(np.float32), (0, 0), 1.0)
    g_gray = cv2.GaussianBlur((comp_gen @ _LUM_WEIGHTS).astype(np.float32), (0, 0), 1.0)
    if float(t_gray[ecc_mask > 0].std()) < 2.0:
        best_c = int(np.argmax([float(orig_crop[..., c][ecc_mask > 0].std()) for c in range(3)]))
        t_gray = cv2.GaussianBlur(orig_crop[..., best_c].astype(np.float32), (0, 0), 1.0)
        g_gray = cv2.GaussianBlur(comp_gen[..., best_c].astype(np.float32), (0, 0), 1.0)

    if float(t_gray[ecc_mask > 0].std()) < 0.5 or float(g_gray[ecc_mask > 0].std()) < 0.5:
        return gen_pm, 0.0, 0.0, False, "原图或生成图在对位区域缺乏纹理／边缘，保持原位"

    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 300, 1e-7)

    warp_t = np.eye(2, 3, dtype=np.float32)
    cc_t = -1.0
    try:
        cc_t, warp_t = cv2.findTransformECC(
            t_gray, g_gray, warp_t, cv2.MOTION_TRANSLATION, criteria, ecc_mask, 5
        )
    except cv2.error:
        warp_t = np.eye(2, 3, dtype=np.float32)
        cc_t = -1.0

    warp_a = warp_t.copy()
    cc_a = -1.0
    try:
        cc_a, warp_a = cv2.findTransformECC(
            t_gray, g_gray, warp_a, cv2.MOTION_AFFINE, criteria, ecc_mask, 5
        )
    except cv2.error:
        cc_a = -1.0

    ys, xs = np.nonzero(fg_mask)
    corners = np.array(
        [
            [float(xs.min()), float(ys.min()), 1.0],
            [float(xs.max()), float(ys.min()), 1.0],
            [float(xs.min()), float(ys.max()), 1.0],
            [float(xs.max()), float(ys.max()), 1.0],
        ],
        dtype=np.float64,
    )

    def _max_shift(mat: np.ndarray) -> float:
        mapped = corners @ mat.astype(np.float64).T
        return float(np.hypot(mapped[:, 0] - corners[:, 0], mapped[:, 1] - corners[:, 1]).max() / max(scale, 1e-6))

    lin_dev = max(
        abs(float(warp_a[0, 0]) - 1.0),
        abs(float(warp_a[1, 1]) - 1.0),
        abs(float(warp_a[0, 1])),
        abs(float(warp_a[1, 0])),
    )
    if cc_a >= 0.6 and lin_dev <= 0.03 and _max_shift(warp_a) <= 6.0 and (cc_a > cc_t + 0.003 or cc_t < 0.6):
        warp, cc = warp_a, float(cc_a)
    elif cc_t >= 0.6:
        warp, cc = warp_t, float(cc_t)
    elif cc_a >= 0.0:
        warp, cc = warp_a, float(cc_a)
    else:
        return gen_pm, -1.0, 0.0, False, "ECC 未收敛，保持原位"

    max_shift = _max_shift(warp)
    if cc < 0.6:
        return gen_pm, float(cc), max_shift, False, f"ECC 相关度 {cc:.3f} < 0.6，不采信对位结果，保持原位"
    if max_shift > 6.0:
        return gen_pm, float(cc), max_shift, False, f"ECC 位移 {max_shift:.2f} px > 6 px，不采信对位结果，保持原位"

    border_mode = cv2.BORDER_CONSTANT if transparent else cv2.BORDER_REPLICATE
    warped_pm = cv2.warpAffine(
        gen_pm,
        warp,
        (bw, bh),
        flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
        borderMode=border_mode,
        borderValue=(0.0, 0.0, 0.0, 0.0),
    )
    warped_pm = np.clip(warped_pm, 0.0, 255.0)
    return warped_pm, float(cc), max_shift, True, None


def _visible_match(
    gen_rgb: np.ndarray, orig_crop: np.ndarray, open_mask: np.ndarray, scale: float
) -> Optional[Tuple[float, float]]:
    """部件露出来的部分与原图有多像：（颜色接近的比例, 明暗图案的相关度）。露出太少时无法判断，返回 None。

    ECC 相关度连部件周围的画面也算在内，画对的部件可能偏低，画错的也可能偏高，所以另外只比部件自己。
    """
    if int(open_mask.sum()) < 100 * scale * scale:
        return None
    color = float((np.abs(gen_rgb - orig_crop).max(axis=2) < 48.0)[open_mask].mean())
    inner = cv2.erode(open_mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    if not inner.any():
        inner = open_mask
    a, b = (cv2.GaussianBlur((rgb @ _LUM_WEIGHTS).astype(np.float32), (0, 0), scale)[inner] for rgb in (gen_rgb, orig_crop))
    a, b = a - a.mean(), b - b.mean()
    norm = float(np.sqrt(float((a * a).sum()) * float((b * b).sum())))
    return color, float((a * b).sum()) / norm if norm > 1e-3 else 0.0


def _is_mismatch(match: Optional[Tuple[float, float]], open_area: float) -> bool:
    """门槛按 61 件现成图层量得：画对的、轻微偏移的，与故意转错角度、左右反转的比较。"""
    if match is None:
        return False
    color, pattern = match
    return (color < 0.75 and pattern < 0.75) or (open_area >= 1000 and color < 0.92 and pattern < 0.5)


def _refine_vis_mask(
    raw_vis: np.ndarray,
    unclaimed_crop: np.ndarray,
    in_bounds: np.ndarray,
    opaque_mask: np.ndarray,
    scale: float,
) -> Tuple[np.ndarray, Optional[int]]:
    """将逐像素可见判断整理为连续成片区域：

    1. 去除面积 < 40 * scale² 的可见孤岛；
    2. 填补面积 < 40 * scale² 的不可见小洞，但已被前面图层认领（~unclaimed_crop）的像素绝不填补；
    3. 再次确认无小于阈值的孤岛，返回 (vis_mask, 最小孤岛面积或 None)。
    """
    min_area = max(1, int(round(40.0 * scale * scale)))
    if not raw_vis.any():
        return np.zeros_like(raw_vis, dtype=bool), None

    # 1. 移除小于 min_area 的可见孤岛
    n_pos, labels_pos, stats_pos, _ = cv2.connectedComponentsWithStats(
        raw_vis.astype(np.uint8), connectivity=8
    )
    vis = np.zeros_like(raw_vis, dtype=bool)
    for idx in range(1, n_pos):
        if int(stats_pos[idx, cv2.CC_STAT_AREA]) >= min_area:
            vis[labels_pos == idx] = True

    if not vis.any():
        return vis, None

    # 2. 填补小于 min_area 的不可见孔洞，但绝不覆盖 claimed（前面图层）像素
    n_neg, labels_neg, stats_neg, _ = cv2.connectedComponentsWithStats(
        (~vis).astype(np.uint8), connectivity=8
    )
    allowed_fill = unclaimed_crop & in_bounds & opaque_mask
    for idx in range(1, n_neg):
        if int(stats_neg[idx, cv2.CC_STAT_AREA]) < min_area:
            vis[(labels_neg == idx) & allowed_fill] = True

    # 3. 最后确认并统计最小可见连通区域面积
    n_fin, labels_fin, stats_fin, _ = cv2.connectedComponentsWithStats(
        vis.astype(np.uint8), connectivity=8
    )
    clean_vis = np.zeros_like(vis, dtype=bool)
    min_kept: Optional[int] = None
    for idx in range(1, n_fin):
        area = int(stats_fin[idx, cv2.CC_STAT_AREA])
        if area >= min_area:
            clean_vis[labels_fin == idx] = True
            min_kept = area if min_kept is None else min(min_kept, area)
    return clean_vis, min_kept


def _edge_band(vis_mask: np.ndarray, gen_a: np.ndarray, scale: float) -> np.ndarray:
    """前面图层实色边缘的半透明像素，再往外约 1*scale 像素。

    原图在这里混有前面图层的颜色，后面的图层不能从原图还原，否则单独移动时会露出淡淡的边线。
    只取靠近实色边缘的部分，大片半透明的阴影或光晕不受影响。
    """
    rad = max(1, int(round(1.5 * scale)))
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
    soft = (cv2.dilate(vis_mask.astype(np.uint8), kern) > 0) & (gen_a > 0.0)
    ring = 2 * max(1, int(round(scale))) + 1
    return cv2.dilate((vis_mask | soft).astype(np.uint8), np.ones((ring, ring), np.uint8)) > 0


def _blend_interior_seam_rgb(
    orig_crop: np.ndarray,
    gen_rgb_corr: np.ndarray,
    vis_mask: np.ndarray,
    opaque_mask: np.ndarray,
    in_bounds: np.ndarray,
    unclaimed_crop: np.ndarray,
    scale: float,
) -> np.ndarray:
    """只在原图与生成图两边皆不透明的内部交界以约 2*scale 像素做 RGB 过渡，完全不修改 alpha。"""
    blend_w = vis_mask.astype(np.float32)
    gen_opaque = (~vis_mask) & opaque_mask
    if not vis_mask.any() or not gen_opaque.any():
        return np.where(vis_mask[..., None], orig_crop, gen_rgb_corr)

    sigma = max(0.8, 0.85 * scale)
    soft_w = cv2.GaussianBlur(blend_w, (0, 0), sigma)

    rad = max(1, int(round(1.5 * scale)))
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
    near_vis = cv2.dilate(vis_mask.astype(np.uint8), kern) > 0
    near_gen = cv2.dilate(gen_opaque.astype(np.uint8), kern) > 0

    # 仅限未认领且两边皆不透明的交界带做颜色过渡；claimed（前层遮挡区）严格保持 0 避免渗入前层颜色
    seam_zone = near_vis & near_gen & opaque_mask & in_bounds & unclaimed_crop
    final_w = np.where(seam_zone, soft_w, blend_w)
    return orig_crop * final_w[..., None] + gen_rgb_corr * (1.0 - final_w[..., None])


def _low_freq_color_match(
    gen_rgb: np.ndarray,
    gen_a: np.ndarray,
    orig_crop: np.ndarray,
    vis_mask: np.ndarray,
    scale: float,
) -> np.ndarray:
    """只校正大范围明暗与低频色偏，保留生成图原有的锐利线条与笔触。"""
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    reliable = cv2.erode((vis_mask & (gen_a > 240.0)).astype(np.uint8), k3) > 0
    if int(reliable.sum()) < 16:
        reliable = vis_mask & (gen_a > 140.0)
    if int(reliable.sum()) < 16:
        return gen_rgb

    diff = orig_crop - gen_rgb
    err = np.abs(cv2.GaussianBlur(diff, (0, 0), 1.5)).max(axis=2)
    wt = reliable.astype(np.float32) * np.exp(-((np.maximum(err - 25.0, 0.0) / 15.0) ** 2))
    wt_sum = float(wt.sum())
    if wt_sum < 1.0:
        return gen_rgb

    sigma = max(18.0, 22.0 * scale)
    global_mean = (diff * wt[..., None]).sum(axis=(0, 1)) / wt_sum
    w_blur = cv2.GaussianBlur(wt, (0, 0), sigma)
    d_blur = cv2.GaussianBlur(diff * wt[..., None], (0, 0), sigma)
    corr = (d_blur + global_mean * 2e-3) / (w_blur[..., None] + 2e-3)
    corr = np.clip(corr, -45.0, 45.0)
    return np.clip(gen_rgb + corr, 0.0, 255.0)


def _resolve_piece_motion(job_motion: Any, piece_id: str) -> Any:
    if not isinstance(job_motion, dict):
        return None
    if "type" in job_motion:
        return dict(job_motion)
    val = job_motion.get(piece_id)
    return dict(val) if isinstance(val, dict) else None


def _resolve_piece_clip(job_clip: Any, piece_id: str) -> Optional[str]:
    if isinstance(job_clip, dict):
        val = job_clip.get(piece_id)
        return str(val) if val else None
    return str(job_clip) if job_clip else None


def _split_layer_into_pieces(
    out_rgba: np.ndarray,
    alpha_u8: np.ndarray,
    vis_mask: np.ndarray,
    opaque_mask: np.ndarray,
    bx0: int,
    by0: int,
    scale: float,
    job: Dict[str, Any],
    pieces_cfg: Dict[str, Any],
    out_dir: Path,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """将单件还原图按 alpha > 8 的 8 邻域连通区域（支持 gap 合并、min_area、names/ids、sort）拆成多层。"""
    jid = job["id"]
    jname = job.get("name", jid)
    blend = str(job.get("blend", "normal"))
    hidden = bool(job.get("hidden", False))
    warnings: List[str] = []

    p_names = pieces_cfg.get("names")
    p_ids = pieces_cfg.get("ids")
    min_area_u = float(pieces_cfg.get("min_area", 40.0))
    min_area_px = min_area_u * scale * scale
    gap_u = float(pieces_cfg.get("gap", 0.0))
    sort_mode = str(pieces_cfg.get("sort", "x"))

    fg = alpha_u8 > 8
    if not fg.any():
        if p_names or p_ids:
            target_n = len(p_names or p_ids)
            raise ValueError(f"任务“{jname}”({jid})：pieces 指定拆成 {target_n} 件，但图中找不到任何 alpha>8 区域（0 件）。")
        warnings.append(f"任务“{jname}”({jid})：pieces 拆件时找不到任何 alpha>8 区域。")
        return [], warnings

    if gap_u > 0.0:
        rad = max(1, int(math.ceil(gap_u * scale / 2.0)))
        kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
        grouped = cv2.dilate(fg.astype(np.uint8), kern)
    else:
        grouped = fg.astype(np.uint8)

    n_lbl, labels = cv2.connectedComponents(grouped, connectivity=8)
    comps: List[Dict[str, Any]] = []
    for lbl in range(1, n_lbl):
        cmask = fg & (labels == lbl)
        area_px = int(cmask.sum())
        if area_px <= 0:
            continue
        ys, xs = np.nonzero(cmask)
        cx_u = (bx0 + float(xs.mean())) / scale
        cy_u = (by0 + float(ys.mean())) / scale
        comps.append(
            {
                "mask": cmask,
                "area_px": area_px,
                "cx_u": cx_u,
                "cy_u": cy_u,
            }
        )

    fixed_n: Optional[int] = len(p_names) if p_names else (len(p_ids) if p_ids else None)
    if fixed_n is not None:
        if len(comps) < fixed_n:
            details = "、".join(
                f"#{i + 1} 中心({c['cx_u']:.1f},{c['cy_u']:.1f}) 面积{c['area_px'] / (scale * scale):.1f}"
                for i, c in enumerate(sorted(comps, key=lambda z: (z["cx_u"], z["cy_u"])))
            )
            raise ValueError(
                f"任务“{jname}”({jid})：pieces 指定拆成 {fixed_n} 件，但只找到 {len(comps)} 件（{details or '无'}）。"
            )
        # 选取面积最大的 fixed_n 件为主体，其余多出的小块并入最近的主件
        comps_by_area = sorted(comps, key=lambda c: -c["area_px"])
        main_comps = comps_by_area[:fixed_n]
        extra_comps = comps_by_area[fixed_n:]
        if extra_comps:
            dist_maps = [
                cv2.distanceTransform((~m["mask"]).astype(np.uint8), cv2.DIST_L2, 5)
                for m in main_comps
            ]
            for ex in extra_comps:
                dists = [float(dm[ex["mask"]].min()) for dm in dist_maps]
                best_i = int(np.argmin(dists))
                main_comps[best_i]["mask"] |= ex["mask"]
                main_comps[best_i]["area_px"] = int(main_comps[best_i]["mask"].sum())
    else:
        main_comps = [c for c in comps if c["area_px"] >= min_area_px]
        dropped = [c for c in comps if c["area_px"] < min_area_px]
        if dropped:
            sample = "、".join(
                f"({d['cx_u']:.1f},{d['cy_u']:.1f} 面积{d['area_px'] / (scale * scale):.1f})"
                for d in dropped[:5]
            )
            more = f" 等共 {len(dropped)} 块" if len(dropped) > 5 else f"（共 {len(dropped)} 块）"
            warnings.append(
                f"任务“{jname}”({jid})：丢弃小于 min_area({min_area_u:g}) 的碎件：{sample}{more}。"
            )

    # 处理极少数 alpha==8 边缘像素（如有）：紧邻某件则并入该件，孤立像素作为警告丢弃
    edge_a8 = (alpha_u8 > 0) & (alpha_u8 <= 8)
    if edge_a8.any() and main_comps:
        dist_maps = [
            cv2.distanceTransform((~m["mask"]).astype(np.uint8), cv2.DIST_L2, 5)
            for m in main_comps
        ]
        ey, ex = np.nonzero(edge_a8)
        dropped_a8 = 0
        for y, x in zip(ey, ex):
            ds = [float(dm[y, x]) for dm in dist_maps]
            best_i = int(np.argmin(ds))
            if ds[best_i] <= 1.5:
                main_comps[best_i]["mask"][y, x] = True
            else:
                dropped_a8 += 1
        if dropped_a8 > 0:
            warnings.append(
                f"任务“{jname}”({jid})：丢弃 {dropped_a8} 个孤立 alpha=8 噪点。"
            )

    # 合并后重算每件质心与面积并排序
    for c in main_comps:
        ys, xs = np.nonzero(c["mask"])
        c["area_px"] = int(c["mask"].sum())
        c["cx_u"] = (bx0 + float(xs.mean())) / scale
        c["cy_u"] = (by0 + float(ys.mean())) / scale

    if sort_mode == "y":
        main_comps.sort(key=lambda c: (c["cy_u"], c["cx_u"]))
    elif sort_mode == "area":
        main_comps.sort(key=lambda c: (-c["area_px"], c["cx_u"]))
    else:
        main_comps.sort(key=lambda c: (c["cx_u"], c["cy_u"]))

    emitted: List[Dict[str, Any]] = []
    for idx, comp in enumerate(main_comps):
        pid = p_ids[idx] if p_ids else f"{jid}_{idx + 1}"
        pname = p_names[idx] if p_names else f"{jname} {idx + 1}"
        pmask = comp["mask"]

        piece_rgba = np.where(pmask[..., None], out_rgba, 0).astype(np.uint8)
        ys, xs = np.nonzero(pmask)
        ty0, ty1 = int(ys.min()), int(ys.max()) + 1
        tx0, tx1 = int(xs.min()), int(xs.max()) + 1
        trimmed = piece_rgba[ty0:ty1, tx0:tx1].copy()
        px0, py0 = bx0 + tx0, by0 + ty0
        th, tw = trimmed.shape[:2]

        rel_file = f"layers/{pid}.png"
        Image.fromarray(trimmed, mode="RGBA").save(out_dir / rel_file, format="PNG")

        p_solid = int((pmask & opaque_mask).sum())
        p_vis = int((pmask & vis_mask).sum())
        p_vis_ratio = round(p_vis / float(p_solid), 4) if p_solid > 0 else 0.0
        p_gen_only = int((pmask & opaque_mask & (~vis_mask)).sum())
        if p_vis > 0 and p_gen_only > 0:
            p_made = ["original", "generated"]
        elif p_vis > 0:
            p_made = ["original"]
        else:
            p_made = ["generated"]

        p_motion = _resolve_piece_motion(job.get("motion"), pid)
        p_clip = _resolve_piece_clip(job.get("clip"), pid)

        emitted.append(
            {
                "id": pid,
                "name": pname,
                "group": job["group"],
                "file": rel_file,
                "x": round(px0 / scale, 6),
                "y": round(py0 / scale, 6),
                "w": round(tw / scale, 6),
                "h": round(th / scale, 6),
                "blend": blend,
                "hidden": hidden,
                "clip": p_clip,
                "made": p_made,
                "visible": p_vis_ratio,
                "drawings": [],
                **({"motion": p_motion} if p_motion else {}),
            }
        )

    return emitted, warnings


def _find_generated_image(gen_dir: Path, job_id: str) -> Optional[Path]:
    """在 gen/ 中查找对应部件的结果图，支持 .png 与 .webp（优先 .png）。"""
    for ext in (".png", ".webp"):
        cand = gen_dir / f"{job_id}{ext}"
        if cand.is_file():
            return cand
    return None


def run_place(jobs_path: Path, out_dir: Path) -> Dict[str, Any]:
    """对位生成图、成片还原原图可见像素、输出 layer-pack/1 图层包与 compare.png。

    可见像素归属假设：
    - 按 order 由最前到最后扫描；hidden=True 的层不参与原图可见像素认领；
    - 先以原图内、未被前层认领、对位后 alpha > 140 且色差 < 48 取候选像素，
      再以连通区域过滤移除 < 40*scale² 的孤岛并填补 < 40*scale² 的非前层小洞，避免逐像素杂色；
    - 仅在两边皆不透明的内部交界作约 2*scale 像素 RGB 过渡；alpha 逐像素沿用对位去噪后的生成图，绝不改动。
    """
    cfg, errors = validate_jobs_config(jobs_path, allow_missing_source=False)
    if errors or cfg is None:
        raise ValueError("工作文件检查失败：\n  " + "\n  ".join(errors))

    src_path = _resolve_rel(jobs_path.parent, cfg["source"])
    src_im = Image.open(src_path).convert("RGB")
    src_w, src_h = src_im.size
    scale = float(cfg.get("canvas_scale", 1))
    W = int(round(src_w * scale))
    H = int(round(src_h * scale))

    orig_rgb_u8 = np.array(src_im, dtype=np.uint8)
    if (W, H) != (src_w, src_h):
        interp = cv2.INTER_CUBIC if W > src_w else cv2.INTER_AREA
        orig_rgb_u8 = cv2.resize(orig_rgb_u8, (W, H), interpolation=interp)
    orig_full = orig_rgb_u8.astype(np.float32)

    gen_dir = out_dir / "gen"
    jobs_bottom_to_top = sorted(cfg["jobs"], key=lambda j: (j.get("order", 0), j["id"]))

    gen_files: Dict[str, Path] = {}
    missing_jobs: List[Dict[str, Any]] = []
    for job in jobs_bottom_to_top:
        gp = _find_generated_image(gen_dir, job["id"])
        if gp is None:
            missing_jobs.append(job)
        else:
            gen_files[job["id"]] = gp

    if missing_jobs:
        lines = [f"缺少 {len(missing_jobs)} 张生成图，请将结果存入 {gen_dir}："]
        for job in missing_jobs:
            jid = job["id"]
            jname = job.get("name", jid)
            lines.append(f"  - gen/{jid}.png（或 .webp）｜{jname}")
        raise FileNotFoundError("\n".join(lines))

    layers_dir = out_dir / "layers"
    layers_dir.mkdir(parents=True, exist_ok=True)

    claimed = np.zeros((H, W), dtype=bool)
    edges = np.zeros((H, W), dtype=bool)  # 前面图层的柔边，见 _edge_band
    results_by_id: Dict[str, Dict[str, Any]] = {}
    warnings: List[str] = []

    for job in reversed(jobs_bottom_to_top):
        jid = job["id"]
        jname = job.get("name", jid)
        box = [float(v) for v in job["box"]]
        bx0 = int(round(box[0] * scale))
        by0 = int(round(box[1] * scale))
        bx1 = int(round(box[2] * scale))
        by1 = int(round(box[3] * scale))
        bw, bh = bx1 - bx0, by1 - by0

        with Image.open(gen_files[jid]) as gim:
            gen_raw_u8 = np.array(gim.convert("RGBA"), dtype=np.uint8)

        transparent = bool(job.get("transparent", True))
        if transparent and not np.any(gen_raw_u8[..., 3] < 255):
            warnings.append(
                f"图层“{jname}”({jid})：图片完全没有透明像素（可能生图工具未去背景），请确认是否需要透明背景。"
            )

        gen_h, gen_w = gen_raw_u8.shape[:2]
        if gen_h > 0 and bh > 0:
            rel_ratio_diff = abs((gen_w / float(gen_h)) / (bw / float(bh)) - 1.0)
            if rel_ratio_diff > 0.03:
                warnings.append(
                    f"图层“{jname}”({jid})：生成图比例 {gen_w}x{gen_h} 与裁图框 {bw}x{bh} 相差 {rel_ratio_diff * 100:.1f}%。"
                )

        gen_raw = gen_raw_u8.astype(np.float32)
        gen_pm = _resize_premul_float(gen_raw, bw, bh)
        orig_crop, in_bounds = _extract_region(orig_full, bx0, by0, bx1, by1)
        claimed_crop, _ = _extract_region(claimed | edges, bx0, by0, bx1, by1)
        unclaimed_crop = ~claimed_crop

        aligned_pm, cc, shift_px, applied, warn_msg = _ecc_align_layer(
            gen_pm=gen_pm,
            orig_crop=orig_crop,
            unclaimed_crop=unclaimed_crop,
            in_bounds=in_bounds,
            scale=scale,
            transparent=transparent,
        )
        if warn_msg:
            warnings.append(f"图层“{jname}”({jid})：{warn_msg}")

        gen_rgb, gen_a = _unpremul_float(aligned_pm)

        # 仅清除 alpha < 8 的噪点，之后绝不修改任何像素的 alpha
        gen_a = np.where(gen_a < 8.0, 0.0, gen_a)
        gen_rgb[gen_a == 0.0] = 0.0
        alpha_u8 = np.clip(np.round(gen_a), 0, 255).astype(np.uint8)
        opaque_mask = gen_a > 140.0

        color_diff = np.abs(gen_rgb - orig_crop).max(axis=2)
        hidden = bool(job.get("hidden", False))
        blend = str(job.get("blend", "normal"))
        open_mask = in_bounds & unclaimed_crop & opaque_mask
        match = None if hidden or blend != "normal" else _visible_match(gen_rgb, orig_crop, open_mask, scale)
        mismatch = _is_mismatch(match, float(open_mask.sum()) / (scale * scale))
        if match and mismatch:
            warnings.append(
                f"图层“{jname}”({jid})：露出的部分与原图不吻合（颜色接近 {match[0] * 100:.0f}%，图案相关度 {match[1]:.2f}），"
                "没有贴回原图像素。请对照 compare.png：可能是生成图的角度或位置不对，也可能是遮住它的图层没有放进来。"
            )
        if hidden or mismatch:
            vis_mask = np.zeros((bh, bw), dtype=bool)
            min_island_area: Optional[int] = None
        else:
            raw_vis = open_mask & (color_diff < 48.0)
            vis_mask, min_island_area = _refine_vis_mask(
                raw_vis=raw_vis,
                unclaimed_crop=unclaimed_crop,
                in_bounds=in_bounds,
                opaque_mask=opaque_mask,
                scale=scale,
            )

        if not hidden and blend == "normal":
            sx0, sy0 = max(bx0, 0), max(by0, 0)
            sx1, sy1 = min(bx1, W), min(by1, H)
            if sx1 > sx0 and sy1 > sy0:
                inner = (slice(sy0 - by0, sy1 - by0), slice(sx0 - bx0, sx1 - bx0))
                # 不吻合的部件仍然占住自己的位置，免得后面的图层把它在原图里的像素当成自己的
                taken = open_mask if mismatch else vis_mask
                claimed[sy0:sy1, sx0:sx1] |= taken[inner]
                edges[sy0:sy1, sx0:sx1] |= _edge_band(taken, gen_a, scale)[inner]

        gen_rgb_corr = _low_freq_color_match(gen_rgb, gen_a, orig_crop, vis_mask, scale)
        out_rgb = _blend_interior_seam_rgb(
            orig_crop=orig_crop,
            gen_rgb_corr=gen_rgb_corr,
            vis_mask=vis_mask,
            opaque_mask=opaque_mask,
            in_bounds=in_bounds,
            unclaimed_crop=unclaimed_crop,
            scale=scale,
        )

        out_rgba = np.empty((bh, bw, 4), dtype=np.uint8)
        out_rgba[..., :3] = np.clip(np.round(out_rgb), 0, 255).astype(np.uint8)
        out_rgba[..., 3] = alpha_u8
        out_rgba[alpha_u8 == 0] = (0, 0, 0, 0)

        solid_cnt = int(opaque_mask.sum())
        vis_cnt = int(vis_mask.sum())
        vis_ratio = round(vis_cnt / float(solid_cnt), 4) if solid_cnt > 0 else 0.0
        gen_only_cnt = int((opaque_mask & (~vis_mask)).sum())

        if vis_cnt > 0 and gen_only_cnt > 0:
            made = ["original", "generated"]
        elif vis_cnt > 0:
            made = ["original"]
        else:
            made = ["generated"]

        pieces_cfg = job.get("pieces")
        if isinstance(pieces_cfg, dict):
            emitted_layers, piece_warnings = _split_layer_into_pieces(
                out_rgba=out_rgba,
                alpha_u8=alpha_u8,
                vis_mask=vis_mask,
                opaque_mask=opaque_mask,
                bx0=bx0,
                by0=by0,
                scale=scale,
                job=job,
                pieces_cfg=pieces_cfg,
                out_dir=out_dir,
            )
            warnings.extend(piece_warnings)
            alpha_exact = True
        else:
            # 裁去纯透明外框
            nz = alpha_u8 > 0
            if nz.any():
                ys = np.flatnonzero(nz.any(axis=1))
                xs = np.flatnonzero(nz.any(axis=0))
                ty0, ty1 = int(ys[0]), int(ys[-1]) + 1
                tx0, tx1 = int(xs[0]), int(xs[-1]) + 1
                trimmed = out_rgba[ty0:ty1, tx0:tx1].copy()
                trimmed_ref_alpha = alpha_u8[ty0:ty1, tx0:tx1].copy()
                px0, py0 = bx0 + tx0, by0 + ty0
            else:
                trimmed = np.zeros((1, 1, 4), dtype=np.uint8)
                trimmed_ref_alpha = np.zeros((1, 1), dtype=np.uint8)
                px0, py0 = bx0, by0

            th, tw = trimmed.shape[:2]
            rel_file = f"layers/{jid}.png"
            Image.fromarray(trimmed, mode="RGBA").save(out_dir / rel_file, format="PNG")
            alpha_exact = bool(np.array_equal(trimmed[..., 3], trimmed_ref_alpha))
            emitted_layers = [
                {
                    "id": jid,
                    "name": jname,
                    "group": job["group"],
                    "file": rel_file,
                    "x": round(px0 / scale, 6),
                    "y": round(py0 / scale, 6),
                    "w": round(tw / scale, 6),
                    "h": round(th / scale, 6),
                    "blend": blend,
                    "hidden": hidden,
                    "clip": job.get("clip"),
                    "made": made,
                    "visible": vis_ratio,
                    "drawings": [],
                    **({"motion": job["motion"]} if job.get("motion") else {}),
                }
            ]

        results_by_id[jid] = {
            "layers": emitted_layers,
            "pieces_count": len(emitted_layers),
            "ecc": round(cc, 4),
            "shift_px": round(shift_px, 3),
            "aligned": applied,
            "mismatch": mismatch,
            "visible": vis_ratio,
            "min_vis_island_area": min_island_area,
            "alpha_exact_match": alpha_exact,
        }

    orig_rel = "original.webp"
    Image.fromarray(orig_rgb_u8, mode="RGB").save(out_dir / orig_rel, format="WEBP", lossless=True)

    pack_layers = [
        lyr
        for j in jobs_bottom_to_top
        for lyr in results_by_id[j["id"]]["layers"]
    ]
    pack_data: Dict[str, Any] = {
        "format": "layer-pack/1",
        "title": cfg.get("title") or jobs_path.stem,
        "canvas": {"w": src_w, "h": src_h},
        "pixels_per_unit": int(scale) if float(scale).is_integer() else scale,
        "original": orig_rel,
        "groups": cfg.get("groups", []),
        "layers": pack_layers,
        "drawings": [],
    }
    _write_utf8(out_dir / "layers.json", json.dumps(pack_data, ensure_ascii=False, indent=2) + "\n")

    comp_u8 = composite_pack(out_dir, pack_data, scale)
    diff = np.abs(comp_u8.astype(np.float32) - orig_rgb_u8.astype(np.float32))
    mean_diff = float(diff.mean())
    p99_diff = float(np.percentile(diff, 99))
    max_diff = float(diff.max())

    diff_vis = np.clip(np.round(diff * 4.0), 0, 255).astype(np.uint8)
    compare_img = np.concatenate([orig_rgb_u8, comp_u8, diff_vis], axis=1)
    compare_path = out_dir / "compare.png"
    Image.fromarray(compare_img, mode="RGB").save(compare_path, format="PNG")

    return {
        "pack_dir": str(out_dir),
        "layers_count": len(pack_layers),
        "compare": str(compare_path),
        "mean_diff": mean_diff,
        "p99_diff": p99_diff,
        "max_diff": max_diff,
        "per_layer": {jid: {k: v for k, v in info.items() if k != "layers"} for jid, info in results_by_id.items()},
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 子命令：generate
# ---------------------------------------------------------------------------


def run_generate(args: argparse.Namespace) -> int:
    """收集每件的裁图、标记图、参考图和提示词，交给 gen_run 生成。"""
    import gen_run
    from gen_settings import Settings

    jobs_path, out_dir = Path(args.jobs_json), Path(args.out)
    cfg, errors = validate_jobs_config(jobs_path, allow_missing_source=False)
    if errors or cfg is None:
        raise ValueError("工作文件检查失败：\n  " + "\n  ".join(errors))
    jobs = sorted(_filter_jobs(cfg["jobs"], args.only), key=lambda j: (j.get("order", 0), j["id"]))

    items, missing, stale = [], [], []
    for job in jobs:
        jid, in_dir = job["id"], out_dir / "in"
        paths = [in_dir / f"{jid}.png"] + ([in_dir / f"{jid}_mark.png"] if job.get("mark") else [])
        text = in_dir / f"{jid}.txt"
        if not all(path.is_file() for path in paths + [text]):
            missing.append(jid)
            continue
        prompt = text.read_text(encoding="utf-8").strip()
        if prompt != build_job_prompt(cfg, job).strip():
            stale.append(jid)
        refs = [str(ref) for ref in job.get("refs") or []]
        items.append(gen_run.Item(
            id=jid, name=str(job.get("name") or jid), ratio=job["ratio"], ratio_value=RATIO_MAP[job["ratio"]],
            transparent=bool(job.get("transparent", True)), prompt=prompt, images=paths,
            refs=[ref if ref.startswith(("http://", "https://")) else str(_resolve_rel(jobs_path.parent, ref)) for ref in refs],
        ))
    if missing:
        raise ValueError(f"缺少 {len(missing)} 件的裁图或提示词，请先运行 split prepare：{', '.join(missing)}")
    if stale:
        print(f"[提示] 这些提示词与 jobs.json 不同，会使用 in/ 里的版本；如果不是你改的，请重新运行 split prepare：{', '.join(stale)}")
    return gen_run.run(items, out_dir / "gen", Settings(), provider=args.provider, model=args.model,
                       resolution=args.resolution, yes=args.yes, force=args.force, resubmit=args.resubmit)


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="split_job.py",
        description="第一步“拆分”工具：plan（检查）／prepare（裁图与提示词）／generate（逐件生图）／place（对位与图层包）",
    )
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_plan = sub.add_parser("plan", help="检查 split_jobs.json 格式并列出部件表与要生成的张数")
    p_plan.add_argument("jobs_json", help="split_jobs.json 路径")
    p_plan.add_argument("--no-source", action="store_true", help="允许原图文件暂时不存在")

    p_prep = sub.add_parser("prepare", help="裁出白底输入图、红色标记图与完整提示词")
    p_prep.add_argument("jobs_json", help="split_jobs.json 路径")
    p_prep.add_argument("--out", required=True, help="输出工作目录（会写入 <dir>/in/）")
    p_prep.add_argument("--only", default=None, help="只处理指定 id（以逗号分隔）")

    p_gen = sub.add_parser("generate", help="按生图设置逐件生图，存入 <dir>/gen/；不加 --yes 只列出内容")
    p_gen.add_argument("jobs_json", help="split_jobs.json 路径")
    p_gen.add_argument("--out", required=True, help="工作目录（读取 in/，写入 gen/）")
    p_gen.add_argument("--only", default=None, help="只处理指定 id（以逗号分隔）")
    p_gen.add_argument("--provider", choices=["updream", "tapnow", "api"], default=None, help="这次使用的来源（默认用生图设置）")
    p_gen.add_argument("--model", default=None, help="这次使用的模型（默认用生图设置）")
    p_gen.add_argument("--resolution", default=None, help="这次使用的分辨率，例如 2K（默认用生图设置）")
    p_gen.add_argument("--yes", action="store_true", help="确认开始生成，会消耗积分或额度")
    p_gen.add_argument("--force", action="store_true", help="已有结果的也重新生成，旧图移到 gen/old/")
    p_gen.add_argument("--resubmit", action="store_true", help="上次没有收到确认的也重新提交，可能重复扣费")

    p_place = sub.add_parser("place", help="将生成图 ECC 对位并还原原图可见像素，输出 layer-pack/1 与 compare.png")
    p_place.add_argument("jobs_json", help="split_jobs.json 路径")
    p_place.add_argument("--out", required=True, help="工作目录（读取 gen/<id>.png 或 .webp，输出 layers.json、layers/、compare.png）")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.subcmd == "plan":
            ok, _ = run_plan(Path(args.jobs_json), no_source=args.no_source)
            return 0 if ok else 1

        if args.subcmd == "prepare":
            res = run_prepare(Path(args.jobs_json), Path(args.out), only=args.only)
            print(f"[prepare] 完成：共处理 {res['count']} 项任务")
            print(f"  输入图文件夹：{res['out_dir']}")
            print(f"  提示词文件：{res['out_dir']}/*.txt")
            print(f"  请使用任意生图工具生成透明背景图，将结果存入：{res['gen_dir']}/<id>.png（或 .webp）")
            for item in res["items"]:
                mark_note = f" ＋ 标记图 {Path(item['mark']).name}" if item["mark"] else ""
                print(
                    f"  - {item['id']:<16} 输入：{Path(item['image']).name}{mark_note}｜"
                    f"提示词：{Path(item['prompt']).name} → 保存为：gen/{item['id']}.png（或 .webp）"
                )
            return 0

        if args.subcmd == "generate":
            return run_generate(args)

        if args.subcmd == "place":
            res = run_place(Path(args.jobs_json), Path(args.out))
            print(f"[place] 完成：{res['pack_dir']}（共 {res['layers_count']} 层）")
            for jid, info in res["per_layer"].items():
                status = "与原图不吻合" if info["mismatch"] else "已对位" if info["aligned"] else "保持原位"
                print(
                    f"  - {jid:<16} ecc={info['ecc']:.4f}  位移={info['shift_px']:.2f}px  "
                    f"露出={info['visible'] * 100:5.1f}%  [{status}]"
                )
            for w in res["warnings"]:
                print(f"  [警告] {w}")
            print(
                f"  叠合还原误差：平均差 {res['mean_diff']:.4f}/255、p99 {res['p99_diff']:.2f}/255、"
                f"最大 {res['max_diff']:.1f}/255"
            )
            print(f"  对比图已保存：{res['compare']}")
            return 0

        return 1
    except Exception as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
