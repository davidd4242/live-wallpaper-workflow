"""图层包工具：psd2pack、check-pack、parts、checker。

处理 PSD 转图层包（layer-pack/1）、完整度与还原误差检查、部件清单导出，
以及检查台所需的 project.js 与 drawings/<id>.js。
"""

from __future__ import annotations

import base64
import csv
import io
import json
import math
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image


VALID_BLENDS = ("normal", "screen", "multiply", "additive")

PSD_BLEND_MAP = {
    "normal": "normal",
    "pass_through": "normal",
    "screen": "screen",
    "multiply": "multiply",
    "linear_dodge": "additive",
    "color_dodge": "additive",
    "add": "additive",
}


def parse_size(text: str) -> Tuple[int, int]:
    """解析 '宽x高' 格式（例如 2000x1125）。"""
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", text)
    if not m:
        raise ValueError(f"尺寸格式错误：“{text}”，请使用“宽x高”格式，例如 2000x1125。")
    w, h = int(m.group(1)), int(m.group(2))
    if w <= 0 or h <= 0:
        raise ValueError(f"尺寸必须大于 0：“{text}”。")
    return w, h


def sanitize_ascii_id(raw: str, fallback: str) -> str:
    """将字符串整理为纯 ASCII 标识符，保留英文字母、数字与下划线／连字符。"""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", raw.strip()).strip("_")
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"l_{cleaned}"
    return cleaned


def _dedupe_id(base_id: str, used: set) -> str:
    if base_id not in used:
        used.add(base_id)
        return base_id
    idx = 2
    while f"{base_id}_{idx}" in used:
        idx += 1
    candidate = f"{base_id}_{idx}"
    used.add(candidate)
    return candidate


def resize_premultiplied_rgba(
    rgba: np.ndarray,
    target_w: int,
    target_h: int,
    interpolation: int = cv2.INTER_AREA,
) -> np.ndarray:
    """使用预乘 Alpha 缩放 RGBA uint8 图像，避免透明边缘出现白边或黑边。"""
    if rgba.shape[1] == target_w and rgba.shape[0] == target_h:
        return rgba.copy()
    arr = rgba.astype(np.float32) / 255.0
    alpha = arr[..., 3:4]
    premul = np.empty_like(arr)
    premul[..., :3] = arr[..., :3] * alpha
    premul[..., 3:4] = alpha

    resized = cv2.resize(premul, (target_w, target_h), interpolation=interpolation)
    out_a = np.clip(resized[..., 3:4], 0.0, 1.0)
    out_rgb = np.zeros_like(resized[..., :3])
    mask = out_a[..., 0] > 1e-6
    out_rgb[mask] = np.clip(resized[..., :3][mask] / out_a[mask], 0.0, 1.0)

    out = np.empty((target_h, target_w, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.round(out_rgb * 255.0), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.round(out_a[..., 0] * 255.0), 0, 255).astype(np.uint8)
    out[out[..., 3] == 0] = (0, 0, 0, 0)
    return out


def _scale_layer_aligned(
    rgba: np.ndarray,
    bbox: Tuple[int, int, int, int],
    sx: float,
    sy: float,
) -> Tuple[int, int, np.ndarray]:
    """对齐目标画布整数像素网格缩放单个图层，确保叠合时零半像素偏移与零白黑边。

    返回 (tx0, ty0, resized_rgba)，坐标为目标像素空间。
    """
    l, t, r, b = bbox
    h, w = rgba.shape[:2]
    if w == 0 or h == 0:
        return int(round(l * sx)), int(round(t * sy)), np.zeros((1, 1, 4), dtype=np.uint8)

    if abs(sx - 1.0) < 1e-9 and abs(sy - 1.0) < 1e-9:
        return int(l), int(t), rgba.copy()

    tx0 = math.floor(l * sx)
    ty0 = math.floor(t * sy)
    tx1 = math.ceil(r * sx)
    ty1 = math.ceil(b * sy)
    tw = max(1, tx1 - tx0)
    th = max(1, ty1 - ty0)

    # 检查是否为精确整数倍缩小（例如 8000x4500 -> 4000x2250，倍率 2x）
    inv_x = round(1.0 / sx)
    inv_y = round(1.0 / sy)
    if (
        inv_x >= 2
        and inv_y >= 2
        and abs(sx * inv_x - 1.0) < 1e-7
        and abs(sy * inv_y - 1.0) < 1e-7
    ):
        pad_l = l - tx0 * inv_x
        pad_t = t - ty0 * inv_y
        pad_r = tx1 * inv_x - r
        pad_b = ty1 * inv_y - b
        if pad_l >= 0 and pad_t >= 0 and pad_r >= 0 and pad_b >= 0:
            pw = w + pad_l + pad_r
            ph = h + pad_t + pad_b
            padded = np.zeros((ph, pw, 4), dtype=np.float32)
            src = rgba.astype(np.float32) / 255.0
            a = src[..., 3:4]
            padded[pad_t : pad_t + h, pad_l : pad_l + w, :3] = src[..., :3] * a
            padded[pad_t : pad_t + h, pad_l : pad_l + w, 3:4] = a
            # 精确区块平均（预乘空间）
            blk = padded.reshape(th, inv_y, tw, inv_x, 4).mean(axis=(1, 3))
            out_a = np.clip(blk[..., 3:4], 0.0, 1.0)
            out_rgb = np.zeros((th, tw, 3), dtype=np.float32)
            mask = out_a[..., 0] > 1e-6
            out_rgb[mask] = np.clip(blk[..., :3][mask] / out_a[mask], 0.0, 1.0)
            out = np.empty((th, tw, 4), dtype=np.uint8)
            out[..., :3] = np.clip(np.round(out_rgb * 255.0), 0, 255).astype(np.uint8)
            out[..., 3] = np.clip(np.round(out_a[..., 0] * 255.0), 0, 255).astype(np.uint8)
            out[out[..., 3] == 0] = (0, 0, 0, 0)
            return tx0, ty0, out

    # 一般任意比例缩放：用预乘 Alpha 通过 warpAffine 精确对齐目标格点
    src = rgba.astype(np.float32) / 255.0
    a = src[..., 3:4]
    premul = np.empty_like(src)
    premul[..., :3] = src[..., :3] * a
    premul[..., 3:4] = a

    # 若为缩小，先以像素对应矩阵转换
    mat = np.array(
        [
            [sx, 0.0, l * sx - tx0],
            [0.0, sy, t * sy - ty0],
        ],
        dtype=np.float64,
    )
    interp = cv2.INTER_AREA if (sx < 1.0 or sy < 1.0) else cv2.INTER_CUBIC
    warped = cv2.warpAffine(
        premul,
        mat,
        (tw, th),
        flags=interp,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0.0, 0.0, 0.0, 0.0),
    )
    out_a = np.clip(warped[..., 3:4], 0.0, 1.0)
    out_rgb = np.zeros((th, tw, 3), dtype=np.float32)
    mask = out_a[..., 0] > 1e-6
    out_rgb[mask] = np.clip(warped[..., :3][mask] / out_a[mask], 0.0, 1.0)
    out = np.empty((th, tw, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.round(out_rgb * 255.0), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.round(out_a[..., 0] * 255.0), 0, 255).astype(np.uint8)
    out[out[..., 3] == 0] = (0, 0, 0, 0)
    return tx0, ty0, out


def _trim_transparent(tx0: int, ty0: int, rgba: np.ndarray) -> Tuple[int, int, np.ndarray]:
    """裁掉纯透明外框（保留至少 1x1 像素）。"""
    alpha_mask = rgba[..., 3] > 0
    if not alpha_mask.any():
        return tx0, ty0, rgba
    ys = np.flatnonzero(alpha_mask.any(axis=1))
    xs = np.flatnonzero(alpha_mask.any(axis=0))
    y0, y1 = int(ys[0]), int(ys[-1]) + 1
    x0, x1 = int(xs[0]), int(xs[-1]) + 1
    return tx0 + x0, ty0 + y0, rgba[y0:y1, x0:x1].copy()


def _map_blend_mode(blend_mode: Any) -> Tuple[str, Optional[str]]:
    raw = getattr(blend_mode, "name", str(blend_mode)).lower()
    if "." in raw:
        raw = raw.split(".")[-1]
    mapped = PSD_BLEND_MAP.get(raw)
    if mapped is None:
        return "normal", raw
    return mapped, None


def _load_meta(meta_path: Optional[Path]) -> Dict[str, Any]:
    if not meta_path:
        return {}
    if not meta_path.is_file():
        raise FileNotFoundError(f"找不到 meta 文件：{meta_path}")
    with meta_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"meta 文件根节点必须是 JSON 对象：{meta_path}")
    return data


def _index_meta_layers(meta: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw_layers = meta.get("layers")
    if isinstance(raw_layers, dict):
        return {str(k): v for k, v in raw_layers.items() if isinstance(v, dict)}
    if isinstance(raw_layers, list):
        out: Dict[str, Dict[str, Any]] = {}
        for item in raw_layers:
            if isinstance(item, dict) and item.get("id"):
                out[str(item["id"])] = item
        return out
    return {}


def psd2pack(
    psd_path: Path,
    pack_dir: Path,
    canvas: Tuple[int, int] = (2000, 1125),
    ppu: float = 2.0,
    meta_path: Optional[Path] = None,
    original_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """将 PSD 转换为标准 layer-pack/1 图层包。"""
    from psd_tools import PSDImage

    if not psd_path.is_file():
        raise FileNotFoundError(f"找不到输入 PSD 文件：{psd_path}")
    if ppu <= 0:
        raise ValueError(f"--ppu 必须大于 0，当前为 {ppu}。")

    canvas_w, canvas_h = canvas
    target_w = int(round(canvas_w * ppu))
    target_h = int(round(canvas_h * ppu))

    meta = _load_meta(meta_path)
    meta_layers = _index_meta_layers(meta)

    psd = PSDImage.open(str(psd_path))
    sx = target_w / float(psd.width)
    sy = target_h / float(psd.height)

    layers_dir = pack_dir / "layers"
    layers_dir.mkdir(parents=True, exist_ok=True)

    used_ids: set = set()
    extracted_layers: List[Dict[str, Any]] = []
    group_order: List[str] = []
    group_character: Dict[str, bool] = {}
    warnings: List[str] = []

    def walk(container: Any, folder_stack: List[str], ancestor_visible: bool) -> None:
        # 记录同一文件夹层级最近一个非剪贴底层 id
        last_base_id: Optional[str] = None
        for child in container:
            is_vis = ancestor_visible and bool(child.visible)
            if child.is_group():
                walk(child, folder_stack + [child.name], is_vis)
                last_base_id = None
                continue

            record = getattr(child, "_record", None)
            pascal_name = getattr(record, "name", "") if record is not None else ""
            raw_id = pascal_name if (pascal_name and pascal_name.isascii()) else child.name
            layer_id = _dedupe_id(
                sanitize_ascii_id(raw_id, f"layer_{len(extracted_layers) + 1}"),
                used_ids,
            )

            group_name = folder_stack[-1] if folder_stack else "未分组"
            if group_name not in group_character:
                group_order.append(group_name)
                is_char = any(
                    ("人物" in f or "角色" in f or "character" in f.lower())
                    for f in folder_stack
                )
                group_character[group_name] = is_char

            blend, unsupported_blend = _map_blend_mode(child.blend_mode)
            if unsupported_blend:
                warnings.append(
                    f"图层“{child.name}”({layer_id}) 使用不支持的混合模式 {unsupported_blend}，已改为 normal。"
                )

            clip_target: Optional[str] = None
            if bool(child.clipping):
                if last_base_id is not None:
                    clip_target = last_base_id
                else:
                    warnings.append(
                        f"图层“{child.name}”({layer_id}) 标记为剪贴，但下方无对应底层，已忽略剪贴设置。"
                    )
            else:
                last_base_id = layer_id

            # 转为 RGBA 像素并应用图层不透明度
            pil_img = child.topil()
            if pil_img is None:
                rgba = np.zeros((1, 1, 4), dtype=np.uint8)
                bbox = (0, 0, 1, 1)
            else:
                rgba = np.array(pil_img.convert("RGBA"), dtype=np.uint8)
                opacity = int(getattr(child, "opacity", 255))
                if opacity < 255:
                    a_scaled = np.round(rgba[..., 3].astype(np.float32) * (opacity / 255.0))
                    rgba[..., 3] = np.clip(a_scaled, 0, 255).astype(np.uint8)
                bbox = tuple(int(v) for v in child.bbox)

            tx0, ty0, scaled = _scale_layer_aligned(rgba, bbox, sx, sy)
            tx0, ty0, scaled = _trim_transparent(tx0, ty0, scaled)
            ph, pw = scaled.shape[:2]

            rel_file = f"layers/{layer_id}.png"
            Image.fromarray(scaled, mode="RGBA").save(pack_dir / rel_file, format="PNG")

            entry: Dict[str, Any] = {
                "id": layer_id,
                "name": str(child.name),
                "group": group_name,
                "file": rel_file,
                "x": round(tx0 / ppu, 6),
                "y": round(ty0 / ppu, 6),
                "w": round(pw / ppu, 6),
                "h": round(ph / ppu, 6),
                "blend": blend,
                "hidden": not is_vis,
                "clip": clip_target,
                "made": ["original"],
                "drawings": [],
            }

            # 合并 meta.json 字段
            ov = meta_layers.get(layer_id)
            if ov:
                for key in ("name", "group", "made", "drawings", "motion", "blend", "hidden", "clip", "visible"):
                    if key in ov:
                        entry[key] = ov[key]

            extracted_layers.append(entry)

    walk(psd, [], True)

    # 处理 original.webp（优先使用 --original，否则提取 PSD 内置合成图）
    orig_rel: Optional[str] = None
    if original_path is not None:
        if not original_path.is_file():
            raise FileNotFoundError(f"找不到 --original 图片：{original_path}")
        orig_img = Image.open(original_path).convert("RGB")
        if orig_img.size != (target_w, target_h):
            orig_arr = np.array(orig_img)
            interp = cv2.INTER_AREA if orig_img.width >= target_w else cv2.INTER_CUBIC
            orig_arr = cv2.resize(orig_arr, (target_w, target_h), interpolation=interp)
            orig_img = Image.fromarray(orig_arr, mode="RGB")
        orig_rel = "original.webp"
        orig_img.save(pack_dir / orig_rel, format="WEBP", lossless=True)
    elif psd.has_preview():
        preview = psd.topil()
        if preview is not None:
            prev_rgb = preview.convert("RGB")
            if prev_rgb.size != (target_w, target_h):
                prev_arr = np.array(prev_rgb)
                interp = cv2.INTER_AREA if prev_rgb.width >= target_w else cv2.INTER_CUBIC
                prev_arr = cv2.resize(prev_arr, (target_w, target_h), interpolation=interp)
                prev_rgb = Image.fromarray(prev_arr, mode="RGB")
            orig_rel = "original.webp"
            prev_rgb.save(pack_dir / orig_rel, format="WEBP", lossless=True)

    # 整理 groups：只保留实际有图层用到的文件夹；若 meta 提供 groups，顺序跟从 meta
    used_group_names = {lyr["group"] for lyr in extracted_layers}
    groups: List[Dict[str, Any]] = []
    if isinstance(meta.get("groups"), list):
        known = set()
        for g in meta["groups"]:
            if isinstance(g, dict) and g.get("name") and g["name"] in used_group_names and g["name"] not in known:
                groups.append(dict(g))
                known.add(g["name"])
        for lyr in extracted_layers:
            gname = lyr["group"]
            if gname not in known:
                groups.append({"name": gname, "character": group_character.get(gname, False)})
                known.add(gname)
    else:
        known = set()
        for gname in group_order:
            if gname in used_group_names and gname not in known:
                groups.append({"name": gname, "character": group_character.get(gname, False)})
                known.add(gname)
        for lyr in extracted_layers:
            gname = lyr["group"]
            if gname not in known:
                groups.append({"name": gname, "character": False})
                known.add(gname)

    # 整理 drawings（若 meta 提供）
    drawings: List[Dict[str, Any]] = []
    if isinstance(meta.get("drawings"), list):
        meta_base = meta_path.parent if meta_path else Path.cwd()
        for d in meta["drawings"]:
            if not isinstance(d, dict):
                continue
            item = dict(d)
            src_rel = item.get("file")
            if src_rel:
                src_file = Path(src_rel)
                if not src_file.is_absolute():
                    src_file = meta_base / src_file
                if not src_file.is_file():
                    raise FileNotFoundError(
                        f"meta.drawings 补画文件“{item.get('title', item.get('id', ''))}”找不到文件：{src_file}。"
                    )
                dst_rel = f"drawings/{src_file.name}"
                dst_file = pack_dir / dst_rel
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                if src_file.resolve() != dst_file.resolve():
                    shutil.copy2(src_file, dst_file)
                item["file"] = dst_rel
            drawings.append(item)

    pack_data: Dict[str, Any] = {
        "format": "layer-pack/1",
        "title": str(meta.get("title") or psd_path.stem),
        "canvas": {"w": canvas_w, "h": canvas_h},
        "pixels_per_unit": int(ppu) if float(ppu).is_integer() else ppu,
        "original": orig_rel,
        "groups": groups,
        "layers": extracted_layers,
        "drawings": drawings,
    }

    layers_json_path = pack_dir / "layers.json"
    with layers_json_path.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(pack_data, f, ensure_ascii=False, indent=2)
        f.write("\n")

    return {
        "pack_dir": str(pack_dir),
        "layers_count": len(extracted_layers),
        "groups_count": len(groups),
        "hidden_count": sum(1 for x in extracted_layers if x.get("hidden")),
        "clipped_count": sum(1 for x in extracted_layers if x.get("clip")),
        "blend_counts": {
            b: sum(1 for x in extracted_layers if x.get("blend") == b)
            for b in VALID_BLENDS
            if any(x.get("blend") == b for x in extracted_layers)
        },
        "original": orig_rel,
        "warnings": warnings,
    }


def load_pack(pack_dir: Path) -> Dict[str, Any]:
    """读取 pack/layers.json。"""
    json_path = pack_dir / "layers.json"
    if not json_path.is_file():
        raise FileNotFoundError(
            f"找不到图层包描述文件：{json_path}（请确认目录路径是否正确，或先运行 psd2pack 创建）。"
        )
    with json_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{json_path} 内容格式错误：根节点必须是 JSON 对象。")
    return data


def infer_ppu(pack_dir: Path, data: Dict[str, Any]) -> float:
    """获取图层包的 pixels_per_unit；若未写明则从图片尺寸与画布尺寸推算。"""
    ppu = data.get("pixels_per_unit")
    if isinstance(ppu, (int, float)) and ppu > 0:
        return float(ppu)

    for layer in data.get("layers", []):
        w = layer.get("w", 0)
        rel = layer.get("file")
        if w and w > 0 and rel:
            img_path = pack_dir / rel
            if img_path.is_file():
                with Image.open(img_path) as im:
                    return im.width / float(w)
    return 1.0


def _blend_rgb(dst: np.ndarray, src: np.ndarray, mode: str) -> np.ndarray:
    if mode == "screen":
        return 1.0 - (1.0 - dst) * (1.0 - src)
    if mode == "multiply":
        return dst * src
    if mode == "additive":
        return np.minimum(1.0, dst + src)
    return src


def composite_pack(
    pack_dir: Path,
    data: Dict[str, Any],
    ppu: float,
    loaded_images: Optional[Dict[str, np.ndarray]] = None,
) -> np.ndarray:
    """按 Photoshop 规则由底到顶叠合图层（含剪贴遮罩与混合模式），返回 uint8 RGB。"""
    canvas_w = int(round(float(data["canvas"]["w"]) * ppu))
    canvas_h = int(round(float(data["canvas"]["h"]) * ppu))
    canvas = np.zeros((canvas_h, canvas_w, 3), dtype=np.float32)

    layers = data.get("layers", [])
    clipped_by_base: Dict[str, List[Dict[str, Any]]] = {}
    for layer in layers:
        clip_id = layer.get("clip")
        if clip_id:
            clipped_by_base.setdefault(clip_id, []).append(layer)

    def get_rgba(layer: Dict[str, Any]) -> np.ndarray:
        lid = layer["id"]
        if loaded_images is not None and lid in loaded_images:
            return loaded_images[lid]
        with Image.open(pack_dir / layer["file"]) as im:
            return np.array(im.convert("RGBA"), dtype=np.uint8)

    for layer in layers:
        if layer.get("hidden") or layer.get("clip"):
            continue
        rgba = get_rgba(layer).astype(np.float32) / 255.0
        lh, lw = rgba.shape[:2]
        x = int(round(float(layer["x"]) * ppu))
        y = int(round(float(layer["y"]) * ppu))
        base_rgb = rgba[..., :3].copy()
        base_a = rgba[..., 3:4]

        # 应用剪贴到此底层的所有可见子层
        for child in clipped_by_base.get(layer["id"], []):
            if child.get("hidden"):
                continue
            c_rgba = get_rgba(child).astype(np.float32) / 255.0
            ch, cw = c_rgba.shape[:2]
            cx = int(round(float(child["x"]) * ppu))
            cy = int(round(float(child["y"]) * ppu))
            x0, y0 = max(x, cx), max(y, cy)
            x1, y1 = min(x + lw, cx + cw), min(y + lh, cy + ch)
            if x1 <= x0 or y1 <= y0:
                continue
            src_patch = c_rgba[y0 - cy : y1 - cy, x0 - cx : x1 - cx]
            dst_patch = base_rgb[y0 - y : y1 - y, x0 - x : x1 - x]
            blended = _blend_rgb(dst_patch, src_patch[..., :3], child.get("blend", "normal"))
            dst_patch += (blended - dst_patch) * src_patch[..., 3:4]

        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + lw, canvas_w), min(y + lh, canvas_h)
        if x1 <= x0 or y1 <= y0:
            continue
        s_rgb = base_rgb[y0 - y : y1 - y, x0 - x : x1 - x]
        s_a = base_a[y0 - y : y1 - y, x0 - x : x1 - x]
        dst = canvas[y0:y1, x0:x1]
        blended = _blend_rgb(dst, s_rgb, layer.get("blend", "normal"))
        dst += (blended - dst) * s_a

    return np.clip(np.round(canvas * 255.0), 0, 255).astype(np.uint8)


def _find_stray_specks(alpha: np.ndarray) -> List[Dict[str, Any]]:
    """检测远离主体的零星噪点（仅报告，不修改任何像素）。"""
    mask = (alpha > 8).astype(np.uint8)
    total_px = int(mask.sum())
    if total_px < 50:
        return []

    num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num_labels <= 2:
        return []

    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max())
    # 主体：最大连通区域或面积 >= 总面积 5% 的区域
    main_thresh = max(50, int(total_px * 0.05), int(max_area * 0.1))
    main_indices = [i + 1 for i, a in enumerate(areas) if a >= main_thresh]
    if not main_indices:
        main_indices = [int(np.argmax(areas)) + 1]

    # 计算主体并集包围盒
    mx0 = min(int(stats[i, cv2.CC_STAT_LEFT]) for i in main_indices)
    my0 = min(int(stats[i, cv2.CC_STAT_TOP]) for i in main_indices)
    mx1 = max(int(stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH]) for i in main_indices)
    my1 = max(int(stats[i, cv2.CC_STAT_TOP] + stats[i, cv2.CC_STAT_HEIGHT]) for i in main_indices)

    h, w = alpha.shape
    diag = math.hypot(w, h)
    dist_thresh = max(80.0, diag * 0.12)

    specks: List[Dict[str, Any]] = []
    for idx in range(1, num_labels):
        if idx in main_indices:
            continue
        area = int(stats[idx, cv2.CC_STAT_AREA])
        if area > 25 or area > total_px * 0.005:
            continue
        cx, cy = float(centroids[idx][0]), float(centroids[idx][1])
        dx = max(mx0 - cx, 0.0, cx - mx1)
        dy = max(my0 - cy, 0.0, cy - my1)
        dist = math.hypot(dx, dy)
        if dist >= dist_thresh:
            specks.append(
                {
                    "area": area,
                    "x": round(cx, 1),
                    "y": round(cy, 1),
                    "dist": round(dist, 1),
                }
            )
    return specks


def check_pack(
    pack_dir: Path,
    reference_path: Optional[Path] = None,
    diff_out: Optional[Path] = None,
) -> Dict[str, Any]:
    """检查图层包完整性、异常像素与叠合误差。有错误返回 ok=False。"""
    errors: List[str] = []
    warnings: List[str] = []
    diff_stats: Optional[Dict[str, Any]] = None

    try:
        data = load_pack(pack_dir)
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "diff": None}

    if data.get("format") != "layer-pack/1":
        errors.append(
            f"{pack_dir / 'layers.json'}：format 应为 'layer-pack/1'，当前为 {data.get('format')!r}。"
        )

    canvas = data.get("canvas") or {}
    cw, ch = canvas.get("w"), canvas.get("h")
    if not isinstance(cw, (int, float)) or not isinstance(ch, (int, float)) or cw <= 0 or ch <= 0:
        errors.append(
            f"{pack_dir / 'layers.json'}：canvas.w 与 canvas.h 必须为正数，当前为 {canvas!r}。"
        )

    layers = data.get("layers")
    if not isinstance(layers, list):
        errors.append(f"{pack_dir / 'layers.json'}：layers 必须为列表。")
        return {"ok": False, "errors": errors, "warnings": warnings, "diff": None}

    ppu = infer_ppu(pack_dir, data)

    # 1. 检查 id 重复与顺序索引
    seen_ids: Dict[str, int] = {}
    for idx, layer in enumerate(layers):
        lid = layer.get("id")
        lname = layer.get("name", "")
        if not lid or not isinstance(lid, str):
            errors.append(f"第 {idx + 1} 层（{lname}）：缺少有效的字符串 id，请补上唯一 id。")
            continue
        if lid in seen_ids:
            errors.append(
                f"图层 id 重复：“{lid}”同时出现在第 {seen_ids[lid] + 1} 层与第 {idx + 1} 层（{lname}），请修改为不重复的 id。"
            )
        else:
            seen_ids[lid] = idx

    # 2. 逐层检查文件、尺寸、混合模式、剪贴目标、透明层、噪点
    loaded_images: Dict[str, np.ndarray] = {}
    for idx, layer in enumerate(layers):
        lid = str(layer.get("id", f"#{idx + 1}"))
        lname = str(layer.get("name", ""))
        label = f"图层“{lname}”({lid})"

        blend = layer.get("blend", "normal")
        if blend not in VALID_BLENDS:
            errors.append(
                f"{label}：混合模式 '{blend}' 无效，请改为 {', '.join(VALID_BLENDS)} 之一。"
            )

        clip_id = layer.get("clip")
        if clip_id is not None:
            if clip_id not in seen_ids:
                errors.append(
                    f"{label}：clip 目标 '{clip_id}' 不存在于 layers 列表中，请修正 clip 或补回该底层。"
                )
            elif clip_id == lid:
                errors.append(f"{label}：clip 不可指向自己，请修改为底层图层 id。")
            elif seen_ids[clip_id] > idx:
                errors.append(
                    f"{label}：clip 目标 '{clip_id}' 位于此层上方（第 {seen_ids[clip_id] + 1} 层），剪贴目标必须在下方。"
                )

        rel_file = layer.get("file")
        if not rel_file:
            errors.append(f"{label}：缺少 file 字段，请指定图片文件相对路径。")
            continue

        img_path = pack_dir / rel_file
        if not img_path.is_file():
            errors.append(
                f"{label}：找不到图片文件 {img_path}，请确认文件是否存在或修正 layers.json 的 file 字段。"
            )
            continue

        try:
            with Image.open(img_path) as im:
                rgba = np.array(im.convert("RGBA"), dtype=np.uint8)
        except Exception as exc:
            errors.append(f"{label}：无法读取图片文件 {img_path}（{exc}）。")
            continue

        if lid not in loaded_images:
            loaded_images[lid] = rgba

        ih, iw = rgba.shape[:2]
        w_u = layer.get("w")
        h_u = layer.get("h")
        if not isinstance(w_u, (int, float)) or not isinstance(h_u, (int, float)) or w_u <= 0 or h_u <= 0:
            errors.append(f"{label}：w/h 必须为正数，当前为 w={w_u}, h={h_u}。")
        else:
            exp_w = w_u * ppu
            exp_h = h_u * ppu
            if abs(iw - exp_w) > 1.0 or abs(ih - exp_h) > 1.0:
                errors.append(
                    f"{label}：图片像素尺寸 {iw}x{ih} 与画布尺寸 {w_u}x{h_u}（ppu={ppu:g}，预期 {exp_w:.1f}x{exp_h:.1f}）不一致，请更新 w/h 或重新导出图片文件。"
                )

        alpha = rgba[..., 3]
        if int(alpha.max()) == 0:
            warnings.append(f"{label}：整张图完全透明（所有像素 alpha=0）。")
        else:
            specks = _find_stray_specks(alpha)
            if specks:
                sample = ", ".join(
                    f"({s['x']},{s['y']} 面积{s['area']}px 距主体{s['dist']}px)"
                    for s in specks[:3]
                )
                more = f" 等共 {len(specks)} 处" if len(specks) > 3 else ""
                warnings.append(
                    f"{label}：检测到远离主体的零星噪点：{sample}{more}（仅报告，未自动删除）。"
                )

    # 3. 检查 drawings 文件
    for d in data.get("drawings", []):
        d_file = d.get("file")
        if d_file and not (pack_dir / d_file).is_file():
            errors.append(
                f"补画文件“{d.get('title', d.get('id', ''))}”找不到文件：{pack_dir / d_file}。"
            )

    # 4. 检查 original / --reference 并进行叠合差异比较
    ref_file: Optional[Path] = None
    if reference_path is not None:
        if not reference_path.is_file():
            errors.append(f"找不到 --reference 参考图：{reference_path}。")
        else:
            ref_file = reference_path
    elif data.get("original"):
        cand = pack_dir / str(data["original"])
        if not cand.is_file():
            errors.append(f"layers.json 指定的 original 图片文件不存在：{cand}。")
        else:
            ref_file = cand

    if ref_file is not None and not errors:
        comp = composite_pack(pack_dir, data, ppu, loaded_images=loaded_images)
        ch_px, cw_px = comp.shape[:2]
        with Image.open(ref_file) as rim:
            ref_rgb = np.array(rim.convert("RGB"), dtype=np.uint8)
        if ref_rgb.shape[:2] != (ch_px, cw_px):
            interp = cv2.INTER_AREA if ref_rgb.shape[1] >= cw_px else cv2.INTER_CUBIC
            ref_rgb = cv2.resize(ref_rgb, (cw_px, ch_px), interpolation=interp)

        diff = np.abs(comp.astype(np.float32) - ref_rgb.astype(np.float32))
        mean_diff = float(diff.mean())
        p99_diff = float(np.percentile(diff, 99))
        max_diff = float(diff.max())

        diff_path = diff_out if diff_out is not None else (pack_dir / "check_diff.png")
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        # 差异放大 10 倍便于肉眼查看
        vis = np.clip(np.round(diff * 10.0), 0, 255).astype(np.uint8)
        Image.fromarray(vis, mode="RGB").save(diff_path, format="PNG")

        diff_stats = {
            "reference": str(ref_file),
            "mean": mean_diff,
            "p99": p99_diff,
            "max": max_diff,
            "diff_image": str(diff_path),
        }
        if mean_diff > 1.0 or p99_diff > 6.0:
            warnings.append(
                f"叠合还原与参考图差异偏大：平均差 {mean_diff:.3f}/255，p99 {p99_diff:.2f}/255（差异图：{diff_path}）。"
            )

    return {
        "ok": len(errors) == 0,
        "layers_count": len(layers),
        "ppu": ppu,
        "errors": errors,
        "warnings": warnings,
        "diff": diff_stats,
    }


_MADE_LABELS = {
    "original": "原图",
    "generated": "AI 补画",
    "nibelle": "Nibelle 补画",
    "script": "程序",
    "code": "程序",
}

_BLEND_LABELS = {
    "normal": "正常",
    "screen": "滤色",
    "multiply": "正片叠底",
    "additive": "线性加亮",
}


def export_parts(pack_dir: Path, out_md: Path) -> Dict[str, Any]:
    """输出部件清单 Markdown 与同名 UTF-8 BOM CSV。"""
    data = load_pack(pack_dir)
    layers = data.get("layers", [])
    groups = data.get("groups", [])

    def fmt_made(vals: Any) -> str:
        items = [_MADE_LABELS.get(str(v), str(v)) for v in (vals or [])]
        return "、".join(items)

    def fmt_blend(val: Any) -> str:
        key = str(val or "normal")
        return _BLEND_LABELS.get(key, key)

    group_order = [g["name"] for g in groups if isinstance(g, dict) and g.get("name")]
    for lyr in layers:
        g = lyr.get("group") or "未分组"
        if g not in group_order:
            group_order.append(g)

    by_group: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {g: [] for g in group_order}
    for idx, lyr in enumerate(layers, start=1):
        g = lyr.get("group") or "未分组"
        by_group.setdefault(g, []).append((idx, lyr))

    title = data.get("title") or pack_dir.name
    canvas = data.get("canvas", {})
    hidden_cnt = sum(1 for x in layers if x.get("hidden"))
    clip_cnt = sum(1 for x in layers if x.get("clip"))

    lines: List[str] = [
        f"# 部件清单：{title}",
        "",
        f"- 画布尺寸：{canvas.get('w', '?')} x {canvas.get('h', '?')}",
        f"- 图层总数：{len(layers)}（文件夹：{len(group_order)}、默认隐藏：{hidden_cnt}、剪贴层：{clip_cnt}）",
        "",
    ]

    for gname in group_order:
        items = by_group.get(gname, [])
        if not items:
            continue
        lines.append(f"## {gname}（{len(items)} 层）")
        lines.append("")
        lines.append("| 顺序 | 中文名 | ID | 制作方式 | 混合模式 | 剪贴目标 | 默认隐藏 |")
        lines.append("|---:|---|---|---|---|---|---|")
        for idx, lyr in items:
            made = fmt_made(lyr.get("made")) or "-"
            blend = fmt_blend(lyr.get("blend"))
            clip = lyr.get("clip") or "-"
            hidden = "是" if lyr.get("hidden") else "否"
            lines.append(
                f"| {idx} | {lyr.get('name', '')} | `{lyr.get('id', '')}` | {made} | {blend} | {clip} | {hidden} |"
            )
        lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    with out_md.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))

    out_csv = out_md.with_suffix(".csv")
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "文件夹",
                "顺序",
                "中文名",
                "id",
                "制作方式",
                "混合模式",
                "剪贴目标",
                "默认隐藏",
                "x",
                "y",
                "w",
                "h",
                "文件",
            ]
        )
        for gname in group_order:
            for idx, lyr in by_group.get(gname, []):
                writer.writerow(
                    [
                        gname,
                        idx,
                        lyr.get("name", ""),
                        lyr.get("id", ""),
                        fmt_made(lyr.get("made")),
                        fmt_blend(lyr.get("blend")),
                        lyr.get("clip") or "",
                        "是" if lyr.get("hidden") else "否",
                        lyr.get("x", 0),
                        lyr.get("y", 0),
                        lyr.get("w", 0),
                        lyr.get("h", 0),
                        lyr.get("file", ""),
                    ]
                )

    return {"md": str(out_md), "csv": str(out_csv), "layers_count": len(layers)}


def _encode_webp_data_uri(img: Image.Image, quality: int = 90, lossless: bool = False) -> str:
    buf = io.BytesIO()
    if lossless:
        img.save(buf, format="WEBP", lossless=True)
    else:
        img.save(buf, format="WEBP", quality=quality, method=4)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/webp;base64,{b64}"


def _make_thumbnail(rgba: np.ndarray, max_side: int = 92) -> Image.Image:
    h, w = rgba.shape[:2]
    longest = max(w, h)
    if longest <= max_side:
        return Image.fromarray(rgba, mode="RGBA")
    scale = max_side / float(longest)
    tw = max(1, int(round(w * scale)))
    th = max(1, int(round(h * scale)))
    small = resize_premultiplied_rgba(rgba, tw, th, interpolation=cv2.INTER_AREA)
    return Image.fromarray(small, mode="RGBA")


def export_checker(
    pack_dir: Path,
    out_dir: Path,
    webp_quality: int = 90,
    page_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """生成检查台数据文件 project.js 与 drawings/<id>.js；指定 page_dir 时一并输出即开即用页面。"""
    data = load_pack(pack_dir)

    if page_dir is not None:
        if not page_dir.is_dir():
            raise FileNotFoundError(
                f"找不到检查台页面文件夹：{page_dir}（请确认 --page 路径或 tools/ 旁的 检查台/ 是否存在）。"
            )
        page_root_resolved = page_dir.resolve()

        def _ignore_top_data(src: str, names: List[str]) -> List[str]:
            ignored = [n for n in names if n == ".DS_Store"]
            if Path(src).resolve() == page_root_resolved and "data" in names:
                ignored.append("data")
            return ignored

        shutil.copytree(page_dir, out_dir, ignore=_ignore_top_data, dirs_exist_ok=True)
        data_dir = out_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
    else:
        out_dir.mkdir(parents=True, exist_ok=True)
        data_dir = out_dir

    orig_uri: Optional[str] = None
    if data.get("original"):
        orig_path = pack_dir / str(data["original"])
        if not orig_path.is_file():
            raise FileNotFoundError(f"找不到 original 图片：{orig_path}")
        with Image.open(orig_path) as im:
            orig_uri = _encode_webp_data_uri(im.convert("RGB"), quality=webp_quality)

    js_layers: List[Dict[str, Any]] = []
    for lyr in data.get("layers", []):
        img_path = pack_dir / lyr["file"]
        if not img_path.is_file():
            raise FileNotFoundError(f"图层“{lyr.get('name', '')}”({lyr.get('id', '')}) 找不到图片文件：{img_path}")
        with Image.open(img_path) as im:
            rgba = np.array(im.convert("RGBA"), dtype=np.uint8)
        src_uri = _encode_webp_data_uri(Image.fromarray(rgba, mode="RGBA"), quality=webp_quality)
        thumb_img = _make_thumbnail(rgba, max_side=92)
        thumb_uri = _encode_webp_data_uri(thumb_img, quality=webp_quality)

        layer_obj: Dict[str, Any] = {
            "id": lyr["id"],
            "name": lyr.get("name", lyr["id"]),
            "group": lyr.get("group", ""),
            "x": lyr.get("x", 0),
            "y": lyr.get("y", 0),
            "w": lyr.get("w", 0),
            "h": lyr.get("h", 0),
            "src": src_uri,
            "thumb": thumb_uri,
            "hidden": bool(lyr.get("hidden", False)),
            "blend": lyr.get("blend", "normal"),
            "clip": lyr.get("clip"),
            "made": list(lyr.get("made") or []),
            "drawings": list(lyr.get("drawings") or []),
        }
        if "visible" in lyr and lyr["visible"] is not None:
            layer_obj["visible"] = lyr["visible"]
        if "motion" in lyr and lyr["motion"] is not None:
            layer_obj["motion"] = lyr["motion"]
        js_layers.append(layer_obj)

    js_drawings: List[Dict[str, Any]] = []
    drawings_list = data.get("drawings") or []
    drawings_dir = data_dir / "drawings"
    # 只替换 drawings/（不删除 data/ 内其他文件）
    if drawings_dir.exists():
        shutil.rmtree(drawings_dir)
    if drawings_list:
        drawings_dir.mkdir(parents=True, exist_ok=True)
        for d in drawings_list:
            did = str(d["id"])
            src_file = pack_dir / str(d["file"])
            if not src_file.is_file():
                raise FileNotFoundError(f"补画“{d.get('title', did)}”找不到文件：{src_file}")
            raw_bytes = src_file.read_bytes()
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            with (drawings_dir / f"{did}.js").open("w", encoding="utf-8", newline="\n") as df:
                df.write(f'document.currentScript.nibl="{b64}";\n')
            js_drawings.append(
                {
                    "id": did,
                    "title": d.get("title", did),
                    "layers": list(d.get("layers") or []),
                    "box": list(d.get("box") or []),
                    "bytes": len(raw_bytes),
                }
            )

    project_obj = {
        "format": 1,
        "title": data.get("title", ""),
        "w": data["canvas"]["w"],
        "h": data["canvas"]["h"],
        "orig": orig_uri,
        "groups": data.get("groups", []),
        "layers": js_layers,
        "drawings": js_drawings,
    }

    project_js = data_dir / "project.js"
    payload = json.dumps(project_obj, ensure_ascii=False, separators=(",", ":"))
    with project_js.open("w", encoding="utf-8", newline="\n") as pf:
        pf.write(f"window.SPLIT_PROJECT={payload};\n")

    return {
        "project_js": str(project_js),
        "page_dir": str(out_dir) if page_dir is not None else None,
        "bytes": project_js.stat().st_size,
        "layers_count": len(js_layers),
        "drawings_count": len(js_drawings),
    }
