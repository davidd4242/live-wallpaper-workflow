"""圖層包工具：psd2pack、check-pack、parts、checker。

處理 PSD 轉圖層包（layer-pack/1）、完整度與還原誤差檢查、部件清單匯出、
以及檢查台所需的 project.js 與 drawings/<id>.js。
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
    """解析 '寬x高' 格式（例如 2000x1125）。"""
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", text)
    if not m:
        raise ValueError(f"尺寸格式錯誤：「{text}」，請使用「寬x高」格式，例如 2000x1125。")
    w, h = int(m.group(1)), int(m.group(2))
    if w <= 0 or h <= 0:
        raise ValueError(f"尺寸必須大於 0：「{text}」。")
    return w, h


def sanitize_ascii_id(raw: str, fallback: str) -> str:
    """把字串整理成純 ASCII 識別碼，保留英數字與底線／連字號。"""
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
    """使用預乘 Alpha 縮放 RGBA uint8 影像，避免透明邊緣出現白邊或黑邊。"""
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
    """對齊目標畫布整數像素格縮放單一圖層，確保疊合時零半像素偏移與零白黑邊。

    回傳 (tx0, ty0, resized_rgba)，座標為目標像素空間。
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

    # 檢查是否為精確整數倍縮小（例如 8000x4500 -> 4000x2250，倍率 2x）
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
            # 精確區塊平均（預乘空間）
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

    # 一般任意比例縮放：用預乘 Alpha 透過 warpAffine 精確對齊目標格點
    src = rgba.astype(np.float32) / 255.0
    a = src[..., 3:4]
    premul = np.empty_like(src)
    premul[..., :3] = src[..., :3] * a
    premul[..., 3:4] = a

    # 若為縮小，先以像素對應矩陣轉換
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
    """裁掉純透明外框（保留至少 1x1 像素）。"""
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
        raise FileNotFoundError(f"找不到 meta 檔案：{meta_path}")
    with meta_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"meta 檔案根節點必須是 JSON 物件：{meta_path}")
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
    """將 PSD 轉換為標準 layer-pack/1 圖層包。"""
    from psd_tools import PSDImage

    if not psd_path.is_file():
        raise FileNotFoundError(f"找不到輸入 PSD 檔案：{psd_path}")
    if ppu <= 0:
        raise ValueError(f"--ppu 必須大於 0，目前為 {ppu}。")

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
        # 記錄同一資料夾層級最近一個非剪貼底層 id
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

            group_name = folder_stack[-1] if folder_stack else "未分組"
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
                    f"圖層「{child.name}」({layer_id}) 使用不支援的混合模式 {unsupported_blend}，已改為 normal。"
                )

            clip_target: Optional[str] = None
            if bool(child.clipping):
                if last_base_id is not None:
                    clip_target = last_base_id
                else:
                    warnings.append(
                        f"圖層「{child.name}」({layer_id}) 標記為剪貼，但下方無對應底層，已忽略剪貼設定。"
                    )
            else:
                last_base_id = layer_id

            # 轉成 RGBA 像素並套用圖層透明度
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

            # 合併 meta.json 欄位
            ov = meta_layers.get(layer_id)
            if ov:
                for key in ("name", "group", "made", "drawings", "motion", "blend", "hidden", "clip", "visible"):
                    if key in ov:
                        entry[key] = ov[key]

            extracted_layers.append(entry)

    walk(psd, [], True)

    # 處理 original.webp（優先使用 --original，否則提取 PSD 內置合成圖）
    orig_rel: Optional[str] = None
    if original_path is not None:
        if not original_path.is_file():
            raise FileNotFoundError(f"找不到 --original 圖片：{original_path}")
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

    # 整理 groups：只保留實際有圖層用到的資料夾；若 meta 提供 groups，次序跟從 meta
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
                        f"meta.drawings 補畫檔「{item.get('title', item.get('id', ''))}」找不到檔案：{src_file}。"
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
    """讀取 pack/layers.json。"""
    json_path = pack_dir / "layers.json"
    if not json_path.is_file():
        raise FileNotFoundError(
            f"找不到圖層包描述檔：{json_path}（請確認目錄路徑是否正確，或先執行 psd2pack 建立）。"
        )
    with json_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{json_path} 內容格式錯誤：根節點必須是 JSON 物件。")
    return data


def infer_ppu(pack_dir: Path, data: Dict[str, Any]) -> float:
    """取得圖層包的 pixels_per_unit；若未寫明則從圖片尺寸與畫布尺寸推算。"""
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
    """依 Photoshop 規則由底到頂疊合圖層（含剪貼遮罩與混合模式），回傳 uint8 RGB。"""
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

        # 套用剪貼到此底層的所有可見子層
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
    """偵測離主體很遠的零星雜點（僅報告，不修改任何像素）。"""
    mask = (alpha > 8).astype(np.uint8)
    total_px = int(mask.sum())
    if total_px < 50:
        return []

    num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num_labels <= 2:
        return []

    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max())
    # 主體：最大連通塊或面積 >= 總面積 5% 的區塊
    main_thresh = max(50, int(total_px * 0.05), int(max_area * 0.1))
    main_indices = [i + 1 for i, a in enumerate(areas) if a >= main_thresh]
    if not main_indices:
        main_indices = [int(np.argmax(areas)) + 1]

    # 計算主體聯集包圍盒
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
    """檢查圖層包完整性、異常像素與疊合誤差。有錯誤回傳 ok=False。"""
    errors: List[str] = []
    warnings: List[str] = []
    diff_stats: Optional[Dict[str, Any]] = None

    try:
        data = load_pack(pack_dir)
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "diff": None}

    if data.get("format") != "layer-pack/1":
        errors.append(
            f"{pack_dir / 'layers.json'}：format 應為 'layer-pack/1'，目前為 {data.get('format')!r}。"
        )

    canvas = data.get("canvas") or {}
    cw, ch = canvas.get("w"), canvas.get("h")
    if not isinstance(cw, (int, float)) or not isinstance(ch, (int, float)) or cw <= 0 or ch <= 0:
        errors.append(
            f"{pack_dir / 'layers.json'}：canvas.w 與 canvas.h 必須為正數，目前為 {canvas!r}。"
        )

    layers = data.get("layers")
    if not isinstance(layers, list):
        errors.append(f"{pack_dir / 'layers.json'}：layers 必須為清單。")
        return {"ok": False, "errors": errors, "warnings": warnings, "diff": None}

    ppu = infer_ppu(pack_dir, data)

    # 1. 檢查 id 重複與順序索引
    seen_ids: Dict[str, int] = {}
    for idx, layer in enumerate(layers):
        lid = layer.get("id")
        lname = layer.get("name", "")
        if not lid or not isinstance(lid, str):
            errors.append(f"第 {idx + 1} 層（{lname}）：缺少有效的字串 id，請補上唯一 id。")
            continue
        if lid in seen_ids:
            errors.append(
                f"圖層 id 重複：「{lid}」同時出現在第 {seen_ids[lid] + 1} 層與第 {idx + 1} 層（{lname}），請修改為不重複 id。"
            )
        else:
            seen_ids[lid] = idx

    # 2. 逐層檢查檔案、尺寸、混合模式、剪貼目標、透明層、雜點
    loaded_images: Dict[str, np.ndarray] = {}
    for idx, layer in enumerate(layers):
        lid = str(layer.get("id", f"#{idx + 1}"))
        lname = str(layer.get("name", ""))
        label = f"圖層「{lname}」({lid})"

        blend = layer.get("blend", "normal")
        if blend not in VALID_BLENDS:
            errors.append(
                f"{label}：混合模式 '{blend}' 無效，請改為 {', '.join(VALID_BLENDS)} 之一。"
            )

        clip_id = layer.get("clip")
        if clip_id is not None:
            if clip_id not in seen_ids:
                errors.append(
                    f"{label}：clip 目標 '{clip_id}' 不存在於 layers 清單中，請修正 clip 或補回該底層。"
                )
            elif clip_id == lid:
                errors.append(f"{label}：clip 不可指向自己，請修改為底層圖層 id。")
            elif seen_ids[clip_id] > idx:
                errors.append(
                    f"{label}：clip 目標 '{clip_id}' 位於此層上方（第 {seen_ids[clip_id] + 1} 層），剪貼目標必須在下方。"
                )

        rel_file = layer.get("file")
        if not rel_file:
            errors.append(f"{label}：缺少 file 欄位，請指定圖檔相對路徑。")
            continue

        img_path = pack_dir / rel_file
        if not img_path.is_file():
            errors.append(
                f"{label}：找不到圖檔 {img_path}，請確認檔案是否存在或修正 layers.json 的 file 欄位。"
            )
            continue

        try:
            with Image.open(img_path) as im:
                rgba = np.array(im.convert("RGBA"), dtype=np.uint8)
        except Exception as exc:
            errors.append(f"{label}：無法讀取圖檔 {img_path}（{exc}）。")
            continue

        if lid not in loaded_images:
            loaded_images[lid] = rgba

        ih, iw = rgba.shape[:2]
        w_u = layer.get("w")
        h_u = layer.get("h")
        if not isinstance(w_u, (int, float)) or not isinstance(h_u, (int, float)) or w_u <= 0 or h_u <= 0:
            errors.append(f"{label}：w/h 必須為正數，目前為 w={w_u}, h={h_u}。")
        else:
            exp_w = w_u * ppu
            exp_h = h_u * ppu
            if abs(iw - exp_w) > 1.0 or abs(ih - exp_h) > 1.0:
                errors.append(
                    f"{label}：圖片像素尺寸 {iw}x{ih} 與畫布尺寸 {w_u}x{h_u}（ppu={ppu:g}，預期 {exp_w:.1f}x{exp_h:.1f}）不吻合，請更新 w/h 或重匯圖檔。"
                )

        alpha = rgba[..., 3]
        if int(alpha.max()) == 0:
            warnings.append(f"{label}：整張圖完全透明（所有像素 alpha=0）。")
        else:
            specks = _find_stray_specks(alpha)
            if specks:
                sample = ", ".join(
                    f"({s['x']},{s['y']} 面積{s['area']}px 距主體{s['dist']}px)"
                    for s in specks[:3]
                )
                more = f" 等共 {len(specks)} 處" if len(specks) > 3 else ""
                warnings.append(
                    f"{label}：偵測到遠離主體的零星雜點：{sample}{more}（僅報告，未自動刪除）。"
                )

    # 3. 檢查 drawings 檔案
    for d in data.get("drawings", []):
        d_file = d.get("file")
        if d_file and not (pack_dir / d_file).is_file():
            errors.append(
                f"補畫檔「{d.get('title', d.get('id', ''))}」找不到檔案：{pack_dir / d_file}。"
            )

    # 4. 檢查 original / --reference 並做疊合差異比較
    ref_file: Optional[Path] = None
    if reference_path is not None:
        if not reference_path.is_file():
            errors.append(f"找不到 --reference 參考圖：{reference_path}。")
        else:
            ref_file = reference_path
    elif data.get("original"):
        cand = pack_dir / str(data["original"])
        if not cand.is_file():
            errors.append(f"layers.json 指定的 original 圖檔不存在：{cand}。")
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
        # 差異放大 10 倍方便肉眼檢視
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
                f"疊合還原與參考圖差異偏大：平均差 {mean_diff:.3f}/255，p99 {p99_diff:.2f}/255（差異圖：{diff_path}）。"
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
    "original": "原圖",
    "generated": "AI 補畫",
    "nibelle": "Nibelle 補畫",
    "script": "程式",
    "code": "程式",
}

_BLEND_LABELS = {
    "normal": "正常",
    "screen": "濾色",
    "multiply": "色彩增值",
    "additive": "線性加亮",
}


def export_parts(pack_dir: Path, out_md: Path) -> Dict[str, Any]:
    """輸出部件清單 Markdown 與同名 UTF-8 BOM CSV。"""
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
        g = lyr.get("group") or "未分組"
        if g not in group_order:
            group_order.append(g)

    by_group: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {g: [] for g in group_order}
    for idx, lyr in enumerate(layers, start=1):
        g = lyr.get("group") or "未分組"
        by_group.setdefault(g, []).append((idx, lyr))

    title = data.get("title") or pack_dir.name
    canvas = data.get("canvas", {})
    hidden_cnt = sum(1 for x in layers if x.get("hidden"))
    clip_cnt = sum(1 for x in layers if x.get("clip"))

    lines: List[str] = [
        f"# 部件清單：{title}",
        "",
        f"- 畫布尺寸：{canvas.get('w', '?')} x {canvas.get('h', '?')}",
        f"- 圖層總數：{len(layers)}（資料夾：{len(group_order)}、預設隱藏：{hidden_cnt}、剪貼層：{clip_cnt}）",
        "",
    ]

    for gname in group_order:
        items = by_group.get(gname, [])
        if not items:
            continue
        lines.append(f"## {gname}（{len(items)} 層）")
        lines.append("")
        lines.append("| 順序 | 中文名 | ID | 製作方式 | 混合模式 | 剪貼目標 | 預設隱藏 |")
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
                "資料夾",
                "順序",
                "中文名",
                "id",
                "製作方式",
                "混合模式",
                "剪貼目標",
                "預設隱藏",
                "x",
                "y",
                "w",
                "h",
                "檔案",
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
    """產生檢查台資料檔 project.js 與 drawings/<id>.js；指定 page_dir 時一併輸出即開即用頁面。"""
    data = load_pack(pack_dir)

    if page_dir is not None:
        if not page_dir.is_dir():
            raise FileNotFoundError(
                f"找不到檢查台頁面資料夾：{page_dir}（請確認 --page 路徑或 tools/ 旁的 檢查台/ 是否存在）。"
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
            raise FileNotFoundError(f"找不到 original 圖片：{orig_path}")
        with Image.open(orig_path) as im:
            orig_uri = _encode_webp_data_uri(im.convert("RGB"), quality=webp_quality)

    js_layers: List[Dict[str, Any]] = []
    for lyr in data.get("layers", []):
        img_path = pack_dir / lyr["file"]
        if not img_path.is_file():
            raise FileNotFoundError(f"圖層「{lyr.get('name', '')}」({lyr.get('id', '')}) 找不到圖檔：{img_path}")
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
    # 只換走 drawings/（不刪 data/ 內其他檔案）
    if drawings_dir.exists():
        shutil.rmtree(drawings_dir)
    if drawings_list:
        drawings_dir.mkdir(parents=True, exist_ok=True)
        for d in drawings_list:
            did = str(d["id"])
            src_file = pack_dir / str(d["file"])
            if not src_file.is_file():
                raise FileNotFoundError(f"補畫「{d.get('title', did)}」找不到檔案：{src_file}")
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
