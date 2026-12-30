"""Spine 4.3 通用项目文件夹检查器（check-spine）。

检查项目：
1. 文件名与图片路径全为 ASCII。
2. JSON 数字不含科学记数法（如 1e-05）。
3. 父骨骼必定排在子骨骼之前，且骨骼名不重复。
4. 所有引用（插槽、皮肤附件、剪贴 end、约束、动画轨道）均存在。
5. 图片存在且像素尺寸与 width/height 一致。
6. 权重网格每个顶点权重总和 = 1，且同一网格各顶点的骨骼顺序一致。
7. 每条循环动作（非 slider 参数动作）的首尾关键帧完全相同。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from PIL import Image


_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_SCI_LITERAL_RE = re.compile(r"-?\d+(?:\.\d+)?[eE][+-]?\d+")


def resolve_spine_json(folder_or_json: Path) -> Tuple[Path, Path]:
    """从文件夹或 JSON 路径定位 Spine JSON 及其所属文件夹。"""
    if folder_or_json.is_file() and folder_or_json.suffix.lower() == ".json":
        return folder_or_json.parent, folder_or_json
    if not folder_or_json.is_dir():
        raise FileNotFoundError(f"找不到 Spine 项目文件夹或 JSON 文件：{folder_or_json}")

    jsons = sorted(
        p for p in folder_or_json.glob("*.json") if not p.name.startswith(".")
    )
    if not jsons:
        raise FileNotFoundError(f"在文件夹 {folder_or_json} 内找不到任何 .json 骨架文件。")
    if len(jsons) > 1:
        # 优先排除测试文件（如 test_small.json）
        non_test = [p for p in jsons if not p.name.startswith("test_")]
        if len(non_test) == 1:
            return folder_or_json, non_test[0]
        names = ", ".join(p.name for p in jsons)
        raise ValueError(
            f"在文件夹 {folder_or_json} 找到多个 .json 文件（{names}），请直接指定 JSON 文件路径。"
        )
    return folder_or_json, jsons[0]


def _bone_key_value(prop: str, key: Dict[str, Any]) -> Tuple[float, ...]:
    if prop == "rotate":
        return (round(float(key.get("value", 0.0)), 3),)
    if prop == "translate":
        return (round(float(key.get("x", 0.0)), 3), round(float(key.get("y", 0.0)), 3))
    if prop == "translatex":
        return (round(float(key.get("value", 0.0)), 3),)
    if prop == "translatey":
        return (round(float(key.get("value", 0.0)), 3),)
    if prop == "scale":
        return (round(float(key.get("x", 1.0)), 3), round(float(key.get("y", 1.0)), 3))
    if prop == "scalex":
        return (round(float(key.get("value", 1.0)), 3),)
    if prop == "scaley":
        return (round(float(key.get("value", 1.0)), 3),)
    if prop == "shear":
        return (round(float(key.get("x", 0.0)), 3), round(float(key.get("y", 0.0)), 3))
    return ()


def check_spine(folder_or_json: Path) -> Dict[str, Any]:
    """对 Spine 通用文件夹运行完整验证。"""
    errors: List[str] = []
    warnings: List[str] = []

    try:
        folder, json_path = resolve_spine_json(folder_or_json)
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "stats": {}}

    # 1. JSON 文件名必须为 ASCII
    if not json_path.name.isascii():
        errors.append(f"骨架文件名含有非 ASCII 字符：{json_path.name}，请改用纯英文数字文件名。")

    try:
        raw_text = json_path.read_text(encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "errors": [f"无法读取 {json_path}：{exc}"], "warnings": [], "stats": {}}

    # 2. 检查原始 JSON 数字中是否含有科学记数法（例如 e-05）
    stripped_strings = _STRING_LITERAL_RE.sub('""', raw_text)
    sci_matches = _SCI_LITERAL_RE.findall(stripped_strings)
    if sci_matches:
        sample = ", ".join(sci_matches[:5])
        errors.append(
            f"{json_path.name}：发现 {len(sci_matches)} 个科学记数法数字（例如 {sample}），Spine 编辑器可能拒收，请改写为常规小数。"
        )

    try:
        data = json.loads(raw_text)
    except Exception as exc:
        return {"ok": False, "errors": [f"{json_path.name} JSON 语法错误：{exc}"], "warnings": [], "stats": {}}

    skel = data.get("skeleton") or {}
    images_rel = skel.get("images") or "./images/"
    if not str(images_rel).isascii():
        errors.append(f"{json_path.name}：skeleton.images 路径 '{images_rel}' 含有非 ASCII 字符。")
    images_dir = (folder / str(images_rel)).resolve()
    if not images_dir.is_dir():
        errors.append(f"找不到图片文件夹：{images_dir}（由 skeleton.images='{images_rel}' 解析）。")
    else:
        for p in images_dir.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                rel = p.relative_to(images_dir).as_posix()
                if not rel.isascii():
                    errors.append(f"图片文件夹含非 ASCII 文件名：{rel}，请改用纯 ASCII 路径。")

    # 3. 骨骼检查：父骨骼必须先于子骨骼、名称不重复
    bones = data.get("bones") or []
    seen_bones: Dict[str, int] = {}
    for idx, bone in enumerate(bones):
        bname = bone.get("name")
        if not bname:
            errors.append(f"第 {idx + 1} 根骨骼缺少 name 字段。")
            continue
        if bname in seen_bones:
            errors.append(f"骨骼名称重复：“{bname}”（索引 {seen_bones[bname]} 与 {idx}）。")
        parent = bone.get("parent")
        if parent is not None and parent not in seen_bones:
            errors.append(
                f"骨骼“{bname}”（索引 {idx}）的父骨骼“{parent}”尚未定义或排在其后方，请将父骨骼移到前面。"
            )
        seen_bones[bname] = idx

    # 4. 插槽与引用检查
    slots = data.get("slots") or []
    slot_index: Dict[str, int] = {}
    for idx, slot in enumerate(slots):
        sname = slot.get("name")
        if not sname:
            errors.append(f"第 {idx + 1} 个插槽缺少 name 字段。")
            continue
        if sname in slot_index:
            errors.append(f"插槽名称重复：“{sname}”。")
        slot_index[sname] = idx
        bname = slot.get("bone")
        if bname not in seen_bones:
            errors.append(f"插槽“{sname}”引用的骨骼“{bname}”不存在。")

    # 5. 皮肤、附件、图片尺寸、网格权重与骨骼顺序检查
    skins = data.get("skins") or []
    skin_map: Dict[str, Dict[str, Dict[str, Any]]] = {}
    all_slot_attachments: Dict[str, set] = {}
    mesh_count = 0
    weighted_mesh_count = 0
    clipping_count = 0
    image_size_cache: Dict[Path, Tuple[int, int]] = {}

    for skin in skins:
        sk_name = skin.get("name", "default")
        att_map = skin.get("attachments") or {}
        skin_map[sk_name] = att_map
        for sname, atts in att_map.items():
            if sname not in slot_index:
                errors.append(f"皮肤“{sk_name}”的附件引用了不存在的插槽“{sname}”。")
            all_slot_attachments.setdefault(sname, set()).update(atts.keys())

            for att_name, att in atts.items():
                att_type = att.get("type", "region")
                att_label = f"皮肤“{sk_name}”插槽“{sname}”附件“{att_name}”"

                if att_type == "clipping":
                    clipping_count += 1
                    end_slot = att.get("end")
                    if end_slot is not None:
                        if end_slot not in slot_index:
                            errors.append(f"{att_label}：clipping end 插槽“{end_slot}”不存在。")
                        elif sname in slot_index and slot_index[end_slot] < slot_index[sname]:
                            errors.append(
                                f"{att_label}：clipping end 插槽“{end_slot}”位于剪贴插槽之前。"
                            )
                    color = str(att.get("color", ""))
                    if len(color) == 8 and not color.lower().endswith("00"):
                        warnings.append(
                            f"{att_label}：clipping color='{color}' 的 alpha 不是 00，Spine 编辑器中可能会偏色。"
                        )
                    continue

                if att_type in ("region", "mesh"):
                    img_rel_no_ext = str(att.get("path") or att_name)
                    if not img_rel_no_ext.isascii():
                        errors.append(f"{att_label}：图片路径 '{img_rel_no_ext}' 含有非 ASCII 字符。")
                    if images_dir.is_dir():
                        img_file = images_dir / f"{img_rel_no_ext}.png"
                        if not img_file.is_file():
                            errors.append(f"{att_label}：找不到图片文件 {img_file}。")
                        else:
                            if img_file not in image_size_cache:
                                with Image.open(img_file) as im:
                                    image_size_cache[img_file] = im.size
                            iw, ih = image_size_cache[img_file]
                            aw, ah = att.get("width"), att.get("height")
                            if aw is not None and int(round(float(aw))) != iw:
                                errors.append(
                                    f"{att_label}：JSON width={aw} 与实际图片宽度 {iw} 不符（{img_file.name}）。"
                                )
                            if ah is not None and int(round(float(ah))) != ih:
                                errors.append(
                                    f"{att_label}：JSON height={ah} 与实际图片高度 {ih} 不符（{img_file.name}）。"
                                )

                if att_type == "mesh":
                    mesh_count += 1
                    uvs = att.get("uvs") or []
                    verts = att.get("vertices") or []
                    n_pts = len(uvs) // 2
                    if len(verts) > len(uvs):
                        weighted_mesh_count += 1
                        i = 0
                        v_idx = 0
                        mesh_bad_order = False
                        mesh_bad_sum = False
                        while i < len(verts):
                            cnt = int(verts[i])
                            if cnt <= 0 or i + 1 + 4 * cnt > len(verts):
                                errors.append(f"{att_label}：第 {v_idx} 个顶点权重数据长度损坏。")
                                break
                            b_indices: List[int] = []
                            w_sum = 0.0
                            for k in range(cnt):
                                b_idx = int(verts[i + 1 + 4 * k])
                                weight = float(verts[i + 4 + 4 * k])
                                if b_idx < 0 or b_idx >= len(bones):
                                    errors.append(
                                        f"{att_label}：顶点 {v_idx} 引用无效骨骼索引 {b_idx}（总骨骼数 {len(bones)}）。"
                                    )
                                b_indices.append(b_idx)
                                w_sum += weight

                            if abs(w_sum - 1.0) > 1e-3 and not mesh_bad_sum:
                                errors.append(
                                    f"{att_label}：顶点 {v_idx} 权重总和为 {w_sum:.5f}（应为 1.0）。"
                                )
                                mesh_bad_sum = True

                            if len(set(b_indices)) != len(b_indices):
                                errors.append(f"{att_label}：顶点 {v_idx} 出现重复骨骼索引 {b_indices}。")

                            if b_indices != sorted(b_indices) and not mesh_bad_order:
                                errors.append(
                                    f"{att_label}：顶点 {v_idx} 骨骼顺序 {b_indices} 未按骨架顺序排列（Spine 编辑器会拒收）。"
                                )
                                mesh_bad_order = True

                            i += 1 + 4 * cnt
                            v_idx += 1

                        if v_idx != n_pts:
                            errors.append(
                                f"{att_label}：加权顶点数 {v_idx} 与 UV 顶点数 {n_pts} 不一致。"
                            )

    # 检查插槽默认 attachment 是否存在
    for slot in slots:
        sname = slot.get("name")
        default_att = slot.get("attachment")
        if default_att is not None and default_att not in all_slot_attachments.get(sname, set()):
            errors.append(f"插槽“{sname}”默认附件“{default_att}”在所有皮肤中均不存在。")

    # 6. 约束引用检查
    animations = data.get("animations") or {}
    constraints = data.get("constraints") or []
    slider_anims: set = set()
    constraint_names: Dict[str, set] = {}

    for c in constraints:
        ctype = c.get("type", "unknown")
        cname = c.get("name", "<unnamed>")
        constraint_names.setdefault(ctype, set()).add(cname)
        if ctype == "slider" and c.get("animation"):
            slider_anims.add(c["animation"])
            if c["animation"] not in animations:
                errors.append(f"slider 约束“{cname}”引用的动画“{c['animation']}”不存在。")
        if c.get("bone") and c["bone"] not in seen_bones:
            errors.append(f"{ctype} 约束“{cname}”引用的骨骼“{c['bone']}”不存在。")
        for b in c.get("bones") or []:
            if b not in seen_bones:
                errors.append(f"{ctype} 约束“{cname}”引用的骨骼“{b}”不存在。")
        if c.get("target") and ctype in ("ik", "transform") and c["target"] not in seen_bones:
            errors.append(f"{ctype} 约束“{cname}”引用的目标骨骼“{c['target']}”不存在。")
        if c.get("target") and ctype == "path" and c["target"] not in slot_index:
            errors.append(f"path 约束“{cname}”引用的目标插槽“{c['target']}”不存在。")

    # 7. 动画引用检查 + 循环动作首尾关键帧一致性检查
    checked_loops = 0
    for aname, anim in animations.items():
        is_slider_anim = aname in slider_anims or aname.startswith(("参数/", "參數/", "param/"))
        if not is_slider_anim:
            checked_loops += 1

        # 骨骼轨道
        for bname, bdata in (anim.get("bones") or {}).items():
            if bname not in seen_bones:
                errors.append(f"动画“{aname}”引用了不存在的骨骼“{bname}”。")
            if is_slider_anim:
                continue
            for prop, keys in bdata.items():
                if not isinstance(keys, list) or len(keys) < 2:
                    continue
                v0 = _bone_key_value(prop, keys[0])
                v1 = _bone_key_value(prop, keys[-1])
                if v0 != v1:
                    errors.append(
                        f"循环动画“{aname}”骨骼“{bname}”的 {prop} 轨道首尾关键帧不同：{v0} vs {v1}。"
                    )

        # 插槽轨道
        for sname, sdata in (anim.get("slots") or {}).items():
            if sname not in slot_index:
                errors.append(f"动画“{aname}”引用了不存在的插槽“{sname}”。")
            if is_slider_anim:
                continue
            for prop, keys in sdata.items():
                if not isinstance(keys, list) or len(keys) < 2:
                    continue
                k0 = {k: v for k, v in keys[0].items() if k not in ("time", "curve")}
                k1 = {k: v for k, v in keys[-1].items() if k not in ("time", "curve")}
                if k0 != k1:
                    errors.append(
                        f"循环动画“{aname}”插槽“{sname}”的 {prop} 轨道首尾关键帧不同：{k0} vs {k1}。"
                    )

        # 附件／deform 轨道
        for sk_name, sk_slots in (anim.get("attachments") or {}).items():
            if sk_name not in skin_map:
                errors.append(f"动画“{aname}”引用了不存在的皮肤“{sk_name}”。")
                continue
            for sname, s_atts in sk_slots.items():
                if sname not in slot_index:
                    errors.append(f"动画“{aname}”deform 引用了不存在的插槽“{sname}”。")
                for att_name, adata in s_atts.items():
                    if att_name not in skin_map[sk_name].get(sname, {}):
                        errors.append(
                            f"动画“{aname}”引用了不存在的附件“{sk_name}/{sname}/{att_name}”。"
                        )
                    if is_slider_anim:
                        continue
                    deform_keys = adata.get("deform") or []
                    if len(deform_keys) >= 2:
                        d0 = (deform_keys[0].get("offset", 0), deform_keys[0].get("vertices", []))
                        d1 = (deform_keys[-1].get("offset", 0), deform_keys[-1].get("vertices", []))
                        if d0 != d1:
                            errors.append(
                                f"循环动画“{aname}”附件“{sname}/{att_name}”的 deform 首尾关键帧不同。"
                            )

    return {
        "ok": len(errors) == 0,
        "json": str(json_path),
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "bones": len(bones),
            "slots": len(slots),
            "meshes": mesh_count,
            "weighted_meshes": weighted_mesh_count,
            "clippings": clipping_count,
            "constraints": len(constraints),
            "animations": len(animations),
            "checked_loop_animations": checked_loops,
        },
    }
