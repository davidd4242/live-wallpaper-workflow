"""Spine 4.3 通用项目生成与整理工具。

支持两种模式：
1. 由图层包（layer-pack/1）自动建立骨架、插槽、剪贴轮廓与五种循环动作（rotate/chain/float/breathe/fall）。
2. 由手工骨架 --rig JSON 与 --images 整理为通用导入文件夹，保持所有数值不变。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image

from pack_tools import infer_ppu, load_pack, sanitize_ascii_id


SPINE_VERSION = "4.3.26"
_SCI_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?[eE][+-]?\d+")


# ---------------------------------------------------------------------------
# 网格绕向与权重骨骼顺序整理（按 ref/spine_wind.py 与 ref/spine_import.py）
# ---------------------------------------------------------------------------


def _poly_area(pts: Sequence[Tuple[float, float]]) -> float:
    n = len(pts)
    return sum(
        pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1]
        for i in range(n)
    )


def _split_mesh_vertices(att: Dict[str, Any]) -> Tuple[List[List[Any]], List[int]]:
    verts = att["vertices"]
    n_pts = len(att["uvs"]) // 2
    if len(verts) == 2 * n_pts:
        return [verts[2 * i : 2 * i + 2] for i in range(n_pts)], [2] * n_pts
    out: List[List[Any]] = []
    deform_lens: List[int] = []
    i = 0
    while i < len(verts):
        cnt = int(verts[i])
        out.append(verts[i : i + 1 + 4 * cnt])
        deform_lens.append(2 * cnt)
        i += 1 + 4 * cnt
    if len(out) != n_pts:
        raise ValueError(f"网格顶点数不一致：uvs={n_pts}，解析得 {len(out)}。")
    return out, deform_lens


def order_mesh_bones(data: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """确保每个权重网格的所有顶点都按骨架顺序排列骨骼索引。"""
    out = copy.deepcopy(data)
    fixed = 0
    for skin in out.get("skins", []):
        for slot_name, atts in skin.get("attachments", {}).items():
            for att_name, att in atts.items():
                if att.get("type") != "mesh" or len(att["vertices"]) == len(att["uvs"]):
                    continue
                verts = att["vertices"]
                rows: List[List[List[Any]]] = []
                i = 0
                while i < len(verts):
                    cnt = int(verts[i])
                    rows.append([verts[i + 1 + 4 * k : i + 5 + 4 * k] for k in range(cnt)])
                    i += 1 + 4 * cnt
                sorted_rows = [sorted(r, key=lambda w: w[0]) for r in rows]
                if sorted_rows != rows:
                    fixed += 1
                    att["vertices"] = [
                        val
                        for r in sorted_rows
                        for val in [len(r)] + [c for w in r for c in w]
                    ]
    return out, fixed


def wind_meshes(data: Dict[str, Any], fix_hull: bool = True) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """使网格外框与三角形绕向与 Spine 编辑器导出一致，不改变任何几何位置与权重。"""
    out = copy.deepcopy(data)
    flipped = 0
    turned = 0
    deform_reordered = 0

    for skin in out.get("skins", []):
        skin_name = skin.get("name", "default")
        for slot_name, atts in skin.get("attachments", {}).items():
            for att_name, att in atts.items():
                if att.get("type") != "mesh":
                    continue
                uvs = list(zip(att["uvs"][::2], att["uvs"][1::2]))
                n_pts = len(uvs)
                hull = int(att.get("hull", 0))

                if fix_hull and hull >= 3 and _poly_area(uvs[:hull]) < 0:
                    old_order = [(hull - i) % hull for i in range(hull)] + list(range(hull, n_pts))
                    new_idx = {old_i: new_i for new_i, old_i in enumerate(old_order)}
                    v_chunks, d_lens = _split_mesh_vertices(att)
                    starts = [sum(d_lens[:i]) for i in range(n_pts)]
                    total_d = sum(d_lens)
                    turned += 1

                    att["uvs"] = [c for o in old_order for c in uvs[o]]
                    att["vertices"] = [c for o in old_order for c in v_chunks[o]]
                    att["triangles"] = [new_idx[k] for k in att["triangles"]]

                    if "edges" in att:
                        raw_e = [new_idx[k // 2] for k in att["edges"]]
                        edge_set = sorted({tuple(sorted(p)) for p in zip(raw_e[::2], raw_e[1::2])})
                        ring = [(i, (i + 1) % hull) for i in range(hull)]
                        ring_set = {tuple(sorted(p)) for p in ring}
                        ordered_edges = ring + [p for p in edge_set if p not in ring_set]
                        att["edges"] = [2 * k for p in ordered_edges for k in p]

                    uvs = [uvs[o] for o in old_order]

                    for anim in out.get("animations", {}).values():
                        deform_keys = (
                            anim.get("attachments", {})
                            .get(skin_name, {})
                            .get(slot_name, {})
                            .get(att_name, {})
                            .get("deform", [])
                        )
                        for key in deform_keys:
                            if "vertices" not in key:
                                continue
                            full = [0] * total_d
                            off = int(key.get("offset", 0))
                            kv = key["vertices"]
                            full[off : off + len(kv)] = kv
                            reordered = [
                                c for o in old_order for c in full[starts[o] : starts[o] + d_lens[o]]
                            ]
                            nz = [i for i, c in enumerate(reordered) if c]
                            deform_reordered += 1
                            a, b = (nz[0], nz[-1] + 1) if nz else (0, 1)
                            key.pop("offset", None)
                            key["vertices"] = reordered[a:b]
                            if a:
                                key["offset"] = a

                tris = att["triangles"]
                for i in range(0, len(tris), 3):
                    if _poly_area([uvs[k] for k in tris[i : i + 3]]) < 0:
                        tris[i + 1], tris[i + 2] = tris[i + 2], tris[i + 1]
                        flipped += 1

    return out, {"triangles_turned": flipped, "outlines_turned": turned, "deform_reordered": deform_reordered}


def _format_decimal(val: float, max_decimals: int = 8) -> str:
    if val == 0.0:
        return "0"
    s = format(val, f".{max_decimals}f").rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _strip_sci_in_json_line(line: str) -> str:
    """只将 JSON 字符串以外的科学记数法数字（例如 1e-05）转为常规小数。"""
    if "e" not in line and "E" not in line:
        return line
    parts: List[str] = []
    pos = 0
    in_str = False
    esc = False
    seg_start = 0
    for idx, ch in enumerate(line):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                parts.append(line[seg_start : idx + 1])
                seg_start = idx + 1
        else:
            if ch == '"':
                chunk = line[seg_start:idx]
                parts.append(_SCI_NUM_RE.sub(lambda m: _format_decimal(float(m.group(0)), 10), chunk))
                in_str = True
                seg_start = idx
    tail = line[seg_start:]
    if not in_str:
        tail = _SCI_NUM_RE.sub(lambda m: _format_decimal(float(m.group(0)), 10), tail)
    parts.append(tail)
    return "".join(parts)


def _dump_one(val: Any) -> str:
    raw = json.dumps(val, ensure_ascii=False, separators=(", ", ": "))
    return _strip_sci_in_json_line(raw)


def _format_node(val: Any, indent_level: int = 0, expand_depth: int = 1) -> str:
    t = "\t" * indent_level
    u = "\t" * (indent_level + 1)
    if isinstance(val, dict) and val and expand_depth > 0:
        body = ",\n".join(
            f"{u}{_dump_one(k)}: {_format_node(v, indent_level + 1, expand_depth - 1)}"
            for k, v in val.items()
        )
        return "{\n" + body + f"\n{t}}}"
    if isinstance(val, list) and val and expand_depth > 0:
        body = ",\n".join(u + _format_node(x, indent_level + 1, 0) for x in val)
        return "[\n" + body + f"\n{t}]"
    return _dump_one(val)


def format_spine_json(data: Dict[str, Any]) -> str:
    """输出与 Spine 4.3 编辑器一致排版、且绝不含科学记数法（e-05）的 JSON 文本。"""
    depth_map = {
        "skeleton": 1,
        "bones": 1,
        "slots": 1,
        "constraints": 1,
        "skins": 1,
        "events": 1,
        "animations": 4,
    }
    sections: List[str] = []
    for k, v in data.items():
        if k == "skins" and isinstance(v, list):
            rendered = "[\n" + ",\n".join("\t" + _format_node(x, 1, 3) for x in v) + "\n]"
        else:
            rendered = _format_node(v, 0, depth_map.get(k, 1))
        sections.append(f'"{k}": {rendered}')
    return "{\n" + ",\n".join(sections) + "\n}\n"


def compute_skeleton_hash(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(hashlib.sha1(raw).digest()[:8]).decode("ascii").rstrip("=")


def _round_num(v: float, digits: int = 4) -> float:
    r = round(float(v), digits)
    if r == 0.0:
        return 0
    if float(r).is_integer():
        return int(r)
    return r


def _write_import_guide(
    out_dir: Path,
    json_name: str,
    animation_names: Sequence[str],
) -> None:
    template_path = Path(__file__).resolve().parent / "spine_import_guide.txt"
    if not template_path.is_file():
        raise FileNotFoundError(f"找不到导入步骤模板文件：{template_path}")
    template = template_path.read_text(encoding="utf-8")
    visible_anims = [a for a in animation_names if not str(a).startswith(("参数/", "參數/"))]
    anims_text = "、".join(visible_anims) if visible_anims else "无"
    guide = template.replace("{json}", json_name).replace("{animations}", anims_text)
    with (out_dir / "导入步骤.txt").open("w", encoding="utf-8", newline="\n") as gf:
        gf.write(guide)


# ---------------------------------------------------------------------------
# 模式 A：从 --rig 整理成通用导入文件夹（不改动任何数值）
# ---------------------------------------------------------------------------


def export_spine_from_rig(
    rig_json: Path,
    images_dir: Path,
    out_dir: Path,
    name: str = "wallpaper",
) -> Dict[str, Any]:
    """整理手工骨架 Spine JSON 与图片为通用文件夹，所有数值与原文件完全相同。"""
    if not rig_json.is_file():
        raise FileNotFoundError(f"找不到 --rig 骨架文件：{rig_json}")
    if not images_dir.is_dir():
        raise FileNotFoundError(f"找不到 --images 图片文件夹：{images_dir}")

    safe_name = sanitize_ascii_id(name, "wallpaper")
    if not safe_name.isascii():
        raise ValueError(f"--name 必须可转为纯 ASCII 文件名：{name!r}")

    raw_text = rig_json.read_text(encoding="utf-8")
    data = json.loads(raw_text)

    # 仅在必要时整理权重骨骼顺序与绕向（不改变任何几何位置与数值）
    data, reordered_meshes = order_mesh_bones(data)
    data, wind_stats = wind_meshes(data, fix_hull=True)

    # 更新 skeleton 路径与 hash，保持所有数值（x, y, width, height 等）原封不动
    skel = data.setdefault("skeleton", {})
    if not skel.get("hash"):
        skel["hash"] = base64.b64encode(hashlib.sha1(raw_text.encode("utf-8")).digest()[:8]).decode("ascii").rstrip("=")
    skel["images"] = "./images/"

    out_dir.mkdir(parents=True, exist_ok=True)
    out_images = out_dir / "images"
    shutil.copytree(
        images_dir,
        out_images,
        ignore=shutil.ignore_patterns(".*"),
        dirs_exist_ok=True,
    )

    # 检查图片文件名是否全为 ASCII
    non_ascii = []
    for p in out_images.rglob("*"):
        if p.is_file():
            rel = p.relative_to(out_images).as_posix()
            if not rel.isascii():
                non_ascii.append(rel)
    if non_ascii:
        raise ValueError(f"--images 文件夹内含有非 ASCII 文件名，请重命名后重试：{non_ascii[:5]}")

    json_filename = f"{safe_name}.json"
    out_json = out_dir / json_filename
    with out_json.open("w", encoding="utf-8", newline="\n") as jf:
        jf.write(format_spine_json(data))
    _write_import_guide(out_dir, json_filename, list((data.get("animations") or {}).keys()))

    return {
        "mode": "rig",
        "json": str(out_json),
        "images": str(out_images),
        "bones": len(data.get("bones", [])),
        "slots": len(data.get("slots", [])),
        "animations": len(data.get("animations", {})),
        "reordered_meshes": reordered_meshes,
        "wind_stats": wind_stats,
    }


# ---------------------------------------------------------------------------
# 模式 B：由图层包自动建立骨架与五种动作
# ---------------------------------------------------------------------------


def _extract_clipping_polygon(
    rgba: np.ndarray,
    cx_s: float,
    cy_s: float,
    bone_wx: float,
    bone_wy: float,
    max_points: int = 40,
) -> List[float]:
    """从底层 Alpha 提取轮廓，简化至 <= 40 点，并转为底层骨骼的局部坐标。"""
    ph, pw = rgba.shape[:2]
    alpha = rgba[..., 3]
    mask = (alpha > 127).astype(np.uint8) * 255
    if int(mask.max()) == 0:
        mask = (alpha > 0).astype(np.uint8) * 255

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        # 回退为整张图矩形四个顶点
        pts_px = np.array([[0, 0], [pw, 0], [pw, ph], [0, ph]], dtype=np.float32)
    else:
        cnt = max(contours, key=cv2.contourArea)
        peri = cv2.arcLength(cnt, True)
        # 逐步提高 epsilon 直到点数 <= max_points
        approx = cnt
        eps = max(0.5, peri * 0.002)
        for _ in range(40):
            cand = cv2.approxPolyDP(cnt, eps, True)
            if len(cand) <= max_points:
                approx = cand
                break
            eps *= 1.35
        if len(approx) > max_points:
            # 均匀采样保底
            idx = np.linspace(0, len(approx) - 1, max_points, endpoint=False).astype(int)
            approx = approx[idx]
        pts_px = approx.reshape(-1, 2).astype(np.float32)

    if len(pts_px) < 3:
        pts_px = np.array([[0, 0], [pw, 0], [pw, ph], [0, ph]], dtype=np.float32)

    # 像素 (px, py) -> Spine 世界坐标 -> 骨骼局部坐标（骨骼无旋转）
    left_s = cx_s - pw / 2.0
    top_s = cy_s + ph / 2.0
    local_pts: List[Tuple[float, float]] = []
    for px, py in pts_px:
        wx = left_s + float(px)
        wy = top_s - float(py)
        local_pts.append((wx - bone_wx, wy - bone_wy))

    # Spine 剪贴多边形建议为逆时针（正面积）
    if _poly_area(local_pts) < 0:
        local_pts.reverse()

    flat: List[float] = []
    for lx, ly in local_pts:
        flat.append(_round_num(lx, 3))
        flat.append(_round_num(ly, 3))
    return flat


def _validate_turns(motion: Dict[str, Any], layer_label: str) -> int:
    raw = motion.get("turns", 1)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{layer_label}：motion.turns 必须为正整数，当前为 {raw!r}。")
    if float(raw) < 1 or abs(float(raw) - round(float(raw))) > 1e-6:
        raise ValueError(
            f"{layer_label}：motion.turns 必须为整数（>=1）才能无缝循环，当前为 {raw!r}。"
        )
    return int(round(float(raw)))


def _make_periodic_scalar_keys(
    duration: float,
    turns: int,
    value_fn: Callable[[float], float],
    deriv_fn: Callable[[float], float],
    samples_per_turn: int = 12,
) -> List[Dict[str, Any]]:
    """使用 Hermite-to-Bezier 创建平滑周期标量关键帧，保证首尾值完全相同。"""
    steps = max(8, turns * samples_per_turn)
    times = [duration * i / steps for i in range(steps + 1)]
    vals = [value_fn(t) for t in times]
    derivs = [deriv_fn(t) for t in times]
    vals[-1] = vals[0]
    derivs[-1] = derivs[0]

    keys: List[Dict[str, Any]] = []
    for i in range(steps):
        t0, t1 = times[i], times[i + 1]
        h = t1 - t0
        v0, v1 = vals[i], vals[i + 1]
        d0, d1 = derivs[i], derivs[i + 1]
        cx1 = t0 + h / 3.0
        cy1 = v0 + (h / 3.0) * d0
        cx2 = t1 - h / 3.0
        cy2 = v1 - (h / 3.0) * d1
        key: Dict[str, Any] = {
            "value": _round_num(v0, 4),
            "curve": [
                _round_num(cx1, 4),
                _round_num(cy1, 4),
                _round_num(cx2, 4),
                _round_num(cy2, 4),
            ],
        }
        if i > 0:
            key["time"] = _round_num(t0, 4)
        keys.append(key)

    keys.append({"time": _round_num(duration, 4), "value": _round_num(vals[0], 4)})
    return keys


def _make_periodic_vec2_keys(
    duration: float,
    turns: int,
    x_fn: Callable[[float], float],
    dx_fn: Callable[[float], float],
    y_fn: Callable[[float], float],
    dy_fn: Callable[[float], float],
    samples_per_turn: int = 12,
) -> List[Dict[str, Any]]:
    """使用 Hermite-to-Bezier 创建平滑周期二维（translate/scale）关键帧，首尾完全相同。"""
    steps = max(8, turns * samples_per_turn)
    times = [duration * i / steps for i in range(steps + 1)]
    xs = [x_fn(t) for t in times]
    dxs = [dx_fn(t) for t in times]
    ys = [y_fn(t) for t in times]
    dys = [dy_fn(t) for t in times]
    xs[-1], dxs[-1] = xs[0], dxs[0]
    ys[-1], dys[-1] = ys[0], dys[0]

    keys: List[Dict[str, Any]] = []
    for i in range(steps):
        t0, t1 = times[i], times[i + 1]
        h = t1 - t0
        x0, x1 = xs[i], xs[i + 1]
        y0, y1 = ys[i], ys[i + 1]
        key: Dict[str, Any] = {
            "x": _round_num(x0, 4),
            "y": _round_num(y0, 4),
            "curve": [
                _round_num(t0 + h / 3.0, 4),
                _round_num(x0 + (h / 3.0) * dxs[i], 4),
                _round_num(t1 - h / 3.0, 4),
                _round_num(x1 - (h / 3.0) * dxs[i + 1], 4),
                _round_num(t0 + h / 3.0, 4),
                _round_num(y0 + (h / 3.0) * dys[i], 4),
                _round_num(t1 - h / 3.0, 4),
                _round_num(y1 - (h / 3.0) * dys[i + 1], 4),
            ],
        }
        if i > 0:
            key["time"] = _round_num(t0, 4)
        keys.append(key)

    keys.append(
        {
            "time": _round_num(duration, 4),
            "x": _round_num(xs[0], 4),
            "y": _round_num(ys[0], 4),
        }
    )
    return keys


def _build_chain_mesh(
    img_path_ascii: str,
    pw: int,
    ph: int,
    cx_s: float,
    cy_s: float,
    root_s: Tuple[float, float],
    tip_s: Tuple[float, float],
    chain_bone_indices: List[int],
) -> Dict[str, Any]:
    """创建沿 root->tip 骨骼链的加权网格（细分 <= 6x16，权重在相邻两骨骼间线性过渡）。"""
    rx, ry = root_s
    tx, ty = tip_s
    dx, dy = tx - rx, ty - ry
    length = math.hypot(dx, dy)
    if length < 1e-4:
        dx, dy, length = 0.0, -float(max(ph, 10)), float(max(ph, 10))
    ux, uy = dx / length, dy / length
    vx, vy = -uy, ux

    n_bones = len(chain_bone_indices)
    seg_len = length / float(n_bones)

    # 网格细分限制 <= 6x16，按链方向与尺寸细分
    nx = min(6, max(2, int(round(pw / 80.0))))
    ny = min(16, max(4, min(16, n_bones * 3)))

    # 网格点顺序：先放外框（hull），再放内部点
    grid_order: List[Tuple[int, int]] = []
    # 顶边 (j=0, i=0..nx)
    for i in range(nx + 1):
        grid_order.append((i, 0))
    # 右边 (i=nx, j=1..ny)
    for j in range(1, ny + 1):
        grid_order.append((nx, j))
    # 底边 (j=ny, i=nx-1..0)
    for i in range(nx - 1, -1, -1):
        grid_order.append((i, ny))
    # 左边 (i=0, j=ny-1..1)
    for j in range(ny - 1, 0, -1):
        grid_order.append((0, j))

    hull_count = len(grid_order)

    # 内部点
    for j in range(1, ny):
        for i in range(1, nx):
            grid_order.append((i, j))

    idx_of: Dict[Tuple[int, int], int] = {pt: k for k, pt in enumerate(grid_order)}

    uvs: List[float] = []
    vertices: List[Any] = []
    left_s = cx_s - pw / 2.0
    top_s = cy_s + ph / 2.0

    for i, j in grid_order:
        u_tex = i / float(nx)
        v_tex = j / float(ny)
        uvs.append(_round_num(u_tex, 5))
        uvs.append(_round_num(v_tex, 5))

        qx = left_s + u_tex * pw
        qy = top_s - v_tex * ph

        # 投影至骨骼链轴并限制在 [0, 1]
        proj = ((qx - rx) * ux + (qy - ry) * uy) / length
        t = min(1.0, max(0.0, proj))

        if n_bones == 1:
            lx = (qx - rx) * ux + (qy - ry) * uy
            ly = (qx - rx) * vx + (qy - ry) * vy
            vertices.extend([1, chain_bone_indices[0], _round_num(lx, 3), _round_num(ly, 3), 1])
            continue

        s = t * (n_bones - 1)
        k0 = min(n_bones - 2, max(0, int(math.floor(s))))
        k1 = k0 + 1
        frac = s - k0
        w0 = round(1.0 - frac, 5)
        w1 = round(1.0 - w0, 5)

        def local_in_bone(k: int) -> Tuple[float, float]:
            bx = rx + k * seg_len * ux
            by = ry + k * seg_len * uy
            return (qx - bx) * ux + (qy - by) * uy, (qx - bx) * vx + (qy - by) * vy

        if w0 <= 0.0:
            lx1, ly1 = local_in_bone(k1)
            vertices.extend([1, chain_bone_indices[k1], _round_num(lx1, 3), _round_num(ly1, 3), 1])
        elif w1 <= 0.0:
            lx0, ly0 = local_in_bone(k0)
            vertices.extend([1, chain_bone_indices[k0], _round_num(lx0, 3), _round_num(ly0, 3), 1])
        else:
            lx0, ly0 = local_in_bone(k0)
            lx1, ly1 = local_in_bone(k1)
            # chain_bone_indices 严格递增，天然满足同一网格骨骼顺序一致
            vertices.extend(
                [
                    2,
                    chain_bone_indices[k0],
                    _round_num(lx0, 3),
                    _round_num(ly0, 3),
                    w0,
                    chain_bone_indices[k1],
                    _round_num(lx1, 3),
                    _round_num(ly1, 3),
                    w1,
                ]
            )

    triangles: List[int] = []
    for j in range(ny):
        for i in range(nx):
            tl = idx_of[(i, j)]
            tr = idx_of[(i + 1, j)]
            br = idx_of[(i + 1, j + 1)]
            bl = idx_of[(i, j + 1)]
            triangles.extend([tl, tr, br, tl, br, bl])

    edges: List[int] = []
    for k in range(hull_count):
        edges.extend([2 * k, 2 * ((k + 1) % hull_count)])

    return {
        "type": "mesh",
        "path": img_path_ascii,
        "uvs": uvs,
        "triangles": triangles,
        "vertices": vertices,
        "hull": hull_count,
        "edges": edges,
        "width": pw,
        "height": ph,
    }


def _build_fall_tracks(
    duration: float,
    turns: int,
    sdx: float,
    sdy: float,
    spin: float,
    phase: float,
    cx_s: float,
    cy_s: float,
    pw: int,
    ph: int,
    canvas_w_px: float,
    canvas_h_px: float,
) -> Tuple[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]]:
    """生成 fall 轨迹：保证飞出画面（加完整半径与安全边距）后才以 stepped 跳回画面外起点。"""
    if abs(sdx) < 1e-4 and abs(sdy) < 1e-4:
        sdx, sdy = 0.0, -canvas_h_px

    step_len = math.hypot(sdx, sdy)
    ux, uy = sdx / step_len, sdy / step_len

    # 物体旋转时最大半径 + 安全留白
    obj_radius = 0.5 * math.hypot(pw, ph)
    margin = obj_radius + max(40.0, 0.04 * max(canvas_w_px, canvas_h_px))

    # 画面外扩盒：只要中心在此外扩盒外，任何旋转角度都 100% 不可见
    xmin = -canvas_w_px / 2.0 - margin
    xmax = canvas_w_px / 2.0 + margin
    ymin = -margin
    ymax = canvas_h_px + margin

    # 计算射线 P(s) = (cx_s, cy_s) + s * (ux, uy) 与外扩盒的交点区间 [s_enter, s_exit]
    intervals: List[Tuple[float, float]] = []
    if abs(ux) > 1e-9:
        tx1 = (xmin - cx_s) / ux
        tx2 = (xmax - cx_s) / ux
        intervals.append((min(tx1, tx2), max(tx1, tx2)))
    if abs(uy) > 1e-9:
        ty1 = (ymin - cy_s) / uy
        ty2 = (ymax - cy_s) / uy
        intervals.append((min(ty1, ty2), max(ty1, ty2)))

    if intervals:
        s_enter = max(iv[0] for iv in intervals)
        s_exit = min(iv[1] for iv in intervals)
        if s_enter > s_exit:
            # 轨迹完全不经过画面，取邻近边界
            s_enter = min(iv[0] for iv in intervals)
            s_exit = max(iv[1] for iv in intervals)
    else:
        s_enter, s_exit = -canvas_h_px, canvas_h_px

    # 加上额外缓冲，确保 s_start 与 s_end 皆严格处于画面外
    extra_pad = max(20.0, 0.02 * max(canvas_w_px, canvas_h_px))
    s_start_min = s_enter - extra_pad
    s_end_max = s_exit + extra_pad
    min_span = s_end_max - s_start_min
    span = max(step_len, min_span + 2.0 * extra_pad)

    # 使起点和终点均对称位于外扩盒外，并避开 u_wrap 贴近 0 或 1
    center_s = 0.5 * (s_start_min + s_end_max)
    s_start = center_s - 0.5 * span
    s_end = center_s + 0.5 * span

    # u = 0 时的初始位置（根据 phase 决定，避开跳跃点落在边界）
    u0 = phase % 1.0
    if u0 < 0.08 or u0 > 0.92:
        u0 = 0.5
    s0 = s_start + u0 * span
    # 每个周期从 s0 走到 s_end（耗时 u_wrap = (s_end - s0)/span），画面外跳到 s_start，再走回 s0
    u_wrap = (s_end - s0) / span  # 位于 [0.08, 0.92]

    cycle_dur = duration / float(turns)
    jump_dt = min(0.005, cycle_dur * 0.002)

    trans_keys: List[Dict[str, Any]] = []
    rot_keys: Optional[List[Dict[str, Any]]] = [] if abs(spin) > 1e-6 else None

    def pos_xy(s_val: float) -> Tuple[float, float]:
        return _round_num(s_val * ux, 3), _round_num(s_val * uy, 3)

    x0, y0 = pos_xy(s0)
    x_end, y_end = pos_xy(s_end)
    x_start, y_start = pos_xy(s_start)

    rot0 = 0.0
    rot_end = spin * u_wrap
    rot_start = rot_end - spin  # 跳回后剩余 (1 - u_wrap) 刚好旋回 rot0

    trans_keys.append({"x": x0, "y": y0})
    if rot_keys is not None:
        rot_keys.append({"value": _round_num(rot0, 3)})

    for c in range(turns):
        t_base = c * cycle_dur
        t_wrap = t_base + u_wrap * cycle_dur
        t_after = t_wrap + jump_dt
        t_cycle_end = (c + 1) * cycle_dur

        # 抵达画面外终点并设 stepped，下一瞬间仍在画面外跳回起点
        trans_keys.append(
            {
                "time": _round_num(t_wrap, 4),
                "x": x_end,
                "y": y_end,
                "curve": "stepped",
            }
        )
        trans_keys.append(
            {
                "time": _round_num(t_after, 4),
                "x": x_start,
                "y": y_start,
            }
        )
        trans_keys.append(
            {
                "time": _round_num(t_cycle_end, 4),
                "x": x0,
                "y": y0,
            }
        )

        if rot_keys is not None:
            rot_keys.append(
                {
                    "time": _round_num(t_wrap, 4),
                    "value": _round_num(rot_end, 3),
                    "curve": "stepped",
                }
            )
            rot_keys.append(
                {
                    "time": _round_num(t_after, 4),
                    "value": _round_num(rot_start, 3),
                }
            )
            rot_keys.append(
                {
                    "time": _round_num(t_cycle_end, 4),
                    "value": _round_num(rot0, 3),
                }
            )

    return trans_keys, rot_keys


def build_spine_from_pack(
    pack_dir: Path,
    out_dir: Path,
    name: str = "wallpaper",
    seconds: float = 30.0,
) -> Dict[str, Any]:
    """由图层包（layer-pack/1）创建 Spine 4.3 通用导入文件夹。"""
    if seconds <= 0:
        raise ValueError(f"--seconds 必须大于 0，当前为 {seconds}。")

    safe_name = sanitize_ascii_id(name, "wallpaper")
    data = load_pack(pack_dir)
    ppu = infer_ppu(pack_dir, data)

    canvas_w = float(data["canvas"]["w"])
    canvas_h = float(data["canvas"]["h"])
    w_px = canvas_w * ppu
    h_px = canvas_h * ppu

    def to_spine_xy(cx: float, cy: float) -> Tuple[float, float]:
        return cx * ppu - w_px / 2.0, h_px - cy * ppu

    layers = data.get("layers", [])
    if not layers:
        raise ValueError(f"图层包内没有任何图层：{pack_dir / 'layers.json'}")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_images = out_dir / "images"
    out_images.mkdir(parents=True, exist_ok=True)

    # 预先整理所有名称防重复
    used_bone_names: set = {"root"}
    used_slot_names: set = set()
    used_img_names: set = set()

    def unique_name(raw: str, used: set, fallback: str) -> str:
        base = raw.strip() if raw and raw.strip() else fallback
        if base not in used:
            used.add(base)
            return base
        idx = 2
        while f"{base}_{idx}" in used:
            idx += 1
        cand = f"{base}_{idx}"
        used.add(cand)
        return cand

    # 1. 创建骨骼：root -> 文件夹父骨骼
    bones: List[Dict[str, Any]] = [{"name": "root"}]
    group_bone_map: Dict[str, str] = {}

    group_names: List[str] = [
        g["name"] for g in data.get("groups", []) if isinstance(g, dict) and g.get("name")
    ]
    for lyr in layers:
        g = lyr.get("group") or "未分组"
        if g not in group_names:
            group_names.append(g)

    for gname in group_names:
        bname = unique_name(gname, used_bone_names, "group")
        group_bone_map[gname] = bname
        bones.append({"name": bname, "parent": "root"})

    # 2. 预扫描剪贴关系，找出每个底层最后一个被剪贴的图层 id
    clipped_by_base: Dict[str, List[str]] = {}
    for lyr in layers:
        c_id = lyr.get("clip")
        if c_id:
            clipped_by_base.setdefault(c_id, []).append(lyr["id"])

    # 3. 逐层处理：复制图片、创建骨骼、创建附件、创建动画
    slots: List[Dict[str, Any]] = []
    skin_attachments: Dict[str, Dict[str, Any]] = {}
    anim_bones: Dict[str, Dict[str, Any]] = {}

    # 先分配每个图层的唯一插槽名称（使 clipping 的 end 可提前查询）
    layer_slot_names: Dict[str, str] = {}
    for idx, lyr in enumerate(layers):
        sname = unique_name(lyr.get("name") or lyr["id"], used_slot_names, f"slot_{idx + 1}")
        layer_slot_names[lyr["id"]] = sname

    motion_counts: Dict[str, int] = {}
    fall_index = 0

    for idx, lyr in enumerate(layers):
        lid = lyr["id"]
        lname = lyr.get("name") or lid
        label = f"图层“{lname}”({lid})"
        gname = lyr.get("group") or "未分组"
        parent_bone = group_bone_map[gname]

        src_img_path = pack_dir / lyr["file"]
        if not src_img_path.is_file():
            raise FileNotFoundError(f"{label}：找不到图片文件 {src_img_path}。")

        ascii_img = unique_name(sanitize_ascii_id(lid, f"layer_{idx + 1}"), used_img_names, f"layer_{idx + 1}")
        dst_img_path = out_images / f"{ascii_img}.png"
        shutil.copy2(src_img_path, dst_img_path)

        with Image.open(src_img_path) as im:
            rgba = np.array(im.convert("RGBA"), dtype=np.uint8)
        ph, pw = rgba.shape[:2]

        lx = float(lyr["x"])
        ly = float(lyr["y"])
        lw = float(lyr["w"])
        lh = float(lyr["h"])
        cx_u = lx + lw / 2.0
        cy_u = ly + lh / 2.0
        cx_s, cy_s = to_spine_xy(cx_u, cy_u)

        motion = lyr.get("motion") or {}
        mtype = str(motion.get("type", "still")).strip().lower() if isinstance(motion, dict) else "still"
        motion_counts[mtype] = motion_counts.get(mtype, 0) + 1

        slot_name = layer_slot_names[lid]
        slot_bone_name: str
        bone_wx, bone_wy = cx_s, cy_s

        if mtype == "chain":
            turns = _validate_turns(motion, label)
            segments = int(motion.get("segments", 4))
            if segments < 1:
                raise ValueError(f"{label}：chain.segments 必须 >= 1，当前为 {segments}。")
            swing = float(motion.get("swing", 6.0))
            phase = float(motion.get("phase", 0.0))

            root_pt = motion.get("root")
            tip_pt = motion.get("tip")
            if not (isinstance(root_pt, (list, tuple)) and len(root_pt) == 2):
                root_pt = [cx_u, ly]
            if not (isinstance(tip_pt, (list, tuple)) and len(tip_pt) == 2):
                tip_pt = [cx_u, ly + lh]

            root_s = to_spine_xy(float(root_pt[0]), float(root_pt[1]))
            tip_s = to_spine_xy(float(tip_pt[0]), float(tip_pt[1]))
            dx_s = tip_s[0] - root_s[0]
            dy_s = tip_s[1] - root_s[1]
            chain_len = math.hypot(dx_s, dy_s)
            if chain_len < 1e-4:
                dx_s, dy_s, chain_len = 0.0, -float(max(ph, 10)), float(max(ph, 10))
                tip_s = (root_s[0] + dx_s, root_s[1] + dy_s)
            angle_deg = math.degrees(math.atan2(dy_s, dx_s))
            seg_len = chain_len / float(segments)

            chain_bone_indices: List[int] = []
            chain_bone_names: List[str] = []
            prev_parent = parent_bone
            for seg_i in range(segments):
                bname = unique_name(f"{lname}_{seg_i + 1}", used_bone_names, f"{lid}_b{seg_i + 1}")
                bone_idx = len(bones)
                if seg_i == 0:
                    bones.append(
                        {
                            "name": bname,
                            "parent": prev_parent,
                            "length": _round_num(seg_len, 3),
                            "rotation": _round_num(angle_deg, 4),
                            "x": _round_num(root_s[0], 3),
                            "y": _round_num(root_s[1], 3),
                        }
                    )
                else:
                    bones.append(
                        {
                            "name": bname,
                            "parent": prev_parent,
                            "length": _round_num(seg_len, 3),
                            "x": _round_num(seg_len, 3),
                        }
                    )
                chain_bone_indices.append(bone_idx)
                chain_bone_names.append(bname)
                prev_parent = bname

            slot_bone_name = chain_bone_names[0]
            bone_wx, bone_wy = root_s

            mesh_att = _build_chain_mesh(
                ascii_img,
                pw,
                ph,
                cx_s,
                cy_s,
                root_s,
                tip_s,
                chain_bone_indices,
            )
            skin_attachments[slot_name] = {ascii_img: mesh_att}

            # 越近尾部摆幅越大、相位越滞后
            omega = 2.0 * math.pi * turns / seconds
            phase_lag = 0.65  # 弧度，逐节滞后
            for k, bname in enumerate(chain_bone_names):
                frac = k / float(max(1, segments - 1)) if segments > 1 else 1.0
                amp = (swing / float(segments)) * (0.5 + 1.0 * frac)
                phi = 2.0 * math.pi * phase - k * phase_lag
                keys = _make_periodic_scalar_keys(
                    seconds,
                    turns,
                    lambda t, a=amp, p=phi: a * math.sin(omega * t + p),
                    lambda t, a=amp, p=phi: a * omega * math.cos(omega * t + p),
                )
                anim_bones[bname] = {"rotate": keys}

        else:
            # 决定单骨骼轴心点
            pivot = motion.get("pivot") if isinstance(motion, dict) else None
            if mtype in ("rotate", "breathe") and isinstance(pivot, (list, tuple)) and len(pivot) == 2:
                bone_wx, bone_wy = to_spine_xy(float(pivot[0]), float(pivot[1]))
            else:
                bone_wx, bone_wy = cx_s, cy_s

            slot_bone_name = unique_name(lname, used_bone_names, lid)
            bone_entry: Dict[str, Any] = {"name": slot_bone_name, "parent": parent_bone}
            if abs(bone_wx) > 1e-4:
                bone_entry["x"] = _round_num(bone_wx, 3)
            if abs(bone_wy) > 1e-4:
                bone_entry["y"] = _round_num(bone_wy, 3)
            bones.append(bone_entry)

            att: Dict[str, Any] = {"path": ascii_img, "width": pw, "height": ph}
            off_x = cx_s - bone_wx
            off_y = cy_s - bone_wy
            if abs(off_x) > 1e-4:
                att["x"] = _round_num(off_x, 3)
            if abs(off_y) > 1e-4:
                att["y"] = _round_num(off_y, 3)
            skin_attachments[slot_name] = {ascii_img: att}

            if mtype == "rotate":
                turns = _validate_turns(motion, label)
                swing = float(motion.get("swing", 5.0))
                phase = float(motion.get("phase", 0.0))
                omega = 2.0 * math.pi * turns / seconds
                phi = 2.0 * math.pi * phase
                rot_keys = _make_periodic_scalar_keys(
                    seconds,
                    turns,
                    lambda t, a=swing, p=phi: a * math.sin(omega * t + p),
                    lambda t, a=swing, p=phi: a * omega * math.cos(omega * t + p),
                )
                anim_bones[slot_bone_name] = {"rotate": rot_keys}

            elif mtype == "float":
                turns = _validate_turns(motion, label)
                dx_u = float(motion.get("dx", 0.0))
                dy_u = float(motion.get("dy", 0.0))
                phase = float(motion.get("phase", 0.0))
                sdx = dx_u * ppu
                sdy = -dy_u * ppu
                omega = 2.0 * math.pi * turns / seconds
                phi = 2.0 * math.pi * phase
                # 若 dx、dy 皆不为 0，用 sin/cos 形成平滑椭圆飘浮；否则单轴平滑往返
                y_shift = 0.5 * math.pi if (abs(sdx) > 1e-6 and abs(sdy) > 1e-6) else 0.0
                trans_keys = _make_periodic_vec2_keys(
                    seconds,
                    turns,
                    lambda t, ax=sdx, p=phi: ax * math.sin(omega * t + p),
                    lambda t, ax=sdx, p=phi: ax * omega * math.cos(omega * t + p),
                    lambda t, ay=sdy, p=phi + y_shift: ay * math.sin(omega * t + p),
                    lambda t, ay=sdy, p=phi + y_shift: ay * omega * math.cos(omega * t + p),
                )
                anim_bones[slot_bone_name] = {"translate": trans_keys}

            elif mtype == "breathe":
                turns = _validate_turns(motion, label)
                raw_sx = float(motion.get("sx", 0.02))
                raw_sy = float(motion.get("sy", 0.02))
                phase = float(motion.get("phase", 0.0))
                # 支持输入增幅（例如 0.02）或目标倍率（例如 1.02）
                dsx = (raw_sx - 1.0) if raw_sx >= 0.5 else raw_sx
                dsy = (raw_sy - 1.0) if raw_sy >= 0.5 else raw_sy
                omega = 2.0 * math.pi * turns / seconds
                phi = 2.0 * math.pi * phase
                scale_keys = _make_periodic_vec2_keys(
                    seconds,
                    turns,
                    lambda t, ax=dsx, p=phi: 1.0 + ax * math.sin(omega * t + p),
                    lambda t, ax=dsx, p=phi: ax * omega * math.cos(omega * t + p),
                    lambda t, ay=dsy, p=phi: 1.0 + ay * math.sin(omega * t + p),
                    lambda t, ay=dsy, p=phi: ay * omega * math.cos(omega * t + p),
                )
                anim_bones[slot_bone_name] = {"scale": scale_keys}

            elif mtype == "fall":
                turns = _validate_turns(motion, label)
                dx_u = float(motion.get("dx", 0.0))
                dy_u = float(motion.get("dy", canvas_h))
                spin = float(motion.get("spin", 0.0))
                if "phase" in motion and motion["phase"] is not None:
                    phase = float(motion["phase"])
                else:
                    # 按落花顺序以黄金比例错开，避免全部同时落下、同时消失
                    phase = 0.1 + 0.8 * ((fall_index * 0.618034) % 1.0)
                fall_index += 1
                trans_keys, rot_keys = _build_fall_tracks(
                    duration=seconds,
                    turns=turns,
                    sdx=dx_u * ppu,
                    sdy=-dy_u * ppu,
                    spin=spin,
                    phase=phase,
                    cx_s=cx_s,
                    cy_s=cy_s,
                    pw=pw,
                    ph=ph,
                    canvas_w_px=w_px,
                    canvas_h_px=h_px,
                )
                b_tracks: Dict[str, Any] = {"translate": trans_keys}
                if rot_keys is not None:
                    b_tracks["rotate"] = rot_keys
                anim_bones[slot_bone_name] = b_tracks

            elif mtype != "still":
                raise ValueError(
                    f"{label}：不支持的 motion 类型 '{mtype}'（支持：still, rotate, chain, float, breathe, fall）。"
                )

        # 创建插槽（隐藏层保留插槽但不挂载 attachment）
        slot_entry: Dict[str, Any] = {"name": slot_name, "bone": slot_bone_name}
        if not lyr.get("hidden", False):
            slot_entry["attachment"] = ascii_img
        blend = lyr.get("blend", "normal")
        if blend and blend != "normal":
            slot_entry["blend"] = blend
        slots.append(slot_entry)

        # 若此层有被剪贴子层，紧接其后插入 clipping 插槽
        if lid in clipped_by_base:
            clip_slot_name = unique_name(f"{lname}剪贴", used_slot_names, f"{lid}_clip")
            last_clipped_id = clipped_by_base[lid][-1]
            end_slot_name = layer_slot_names[last_clipped_id]

            # 若底层本身为 chain，剪贴多边形转至 group 父骨骼以简化对位
            if mtype == "chain":
                clip_bone = parent_bone
                poly = _extract_clipping_polygon(rgba, cx_s, cy_s, 0.0, 0.0, max_points=40)
            else:
                clip_bone = slot_bone_name
                poly = _extract_clipping_polygon(rgba, cx_s, cy_s, bone_wx, bone_wy, max_points=40)

            clip_att_name = f"{ascii_img}_clip"
            slots.append({"name": clip_slot_name, "bone": clip_bone, "attachment": clip_att_name})
            skin_attachments[clip_slot_name] = {
                clip_att_name: {
                    "type": "clipping",
                    "end": end_slot_name,
                    "vertexCount": len(poly) // 2,
                    "vertices": poly,
                    "color": "ce3a3a00",
                }
            }

    # 确保 loop 动画即使全是 still 也有正确时长
    if not anim_bones:
        anim_bones["root"] = {
            "rotate": [{"value": 0}, {"time": _round_num(seconds, 4), "value": 0}]
        }

    skeleton_body: Dict[str, Any] = {
        "skeleton": {
            "hash": "",
            "spine": SPINE_VERSION,
            "x": _round_num(-w_px / 2.0, 3),
            "y": 0,
            "width": _round_num(w_px, 3),
            "height": _round_num(h_px, 3),
            "images": "./images/",
            "audio": None,
        },
        "bones": bones,
        "slots": slots,
        "skins": [{"name": "default", "attachments": skin_attachments}],
        "animations": {"loop": {"bones": anim_bones}},
    }

    skeleton_body, _ = order_mesh_bones(skeleton_body)
    skeleton_body, _ = wind_meshes(skeleton_body, fix_hull=True)
    skeleton_body["skeleton"]["hash"] = compute_skeleton_hash(skeleton_body)

    json_filename = f"{safe_name}.json"
    out_json = out_dir / json_filename
    with out_json.open("w", encoding="utf-8", newline="\n") as jf:
        jf.write(format_spine_json(skeleton_body))
    _write_import_guide(out_dir, json_filename, list((skeleton_body.get("animations") or {}).keys()))

    return {
        "mode": "pack",
        "json": str(out_json),
        "images": str(out_images),
        "bones": len(bones),
        "slots": len(slots),
        "clips": len(clipped_by_base),
        "motions": motion_counts,
        "seconds": seconds,
    }
