"""Spine 4.3 通用專案資料夾檢查器（check-spine）。

檢查項目：
1. 檔名與圖片路徑全為 ASCII。
2. JSON 數字沒有科學記號（如 1e-05）。
3. 父骨必定排在子骨之前，且骨名不重複。
4. 所有引用（插槽、皮膚附件、剪貼 end、約束、動畫軌道）皆存在。
5. 圖片存在且像素尺寸與 width/height 吻合。
6. 權重網格每頂點權重總和 = 1，且同一網格各頂點的骨頭次序一致。
7. 每條循環動作（非 slider 參數動作）的頭尾關鍵格完全相同。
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
    """從資料夾或 JSON 路徑定位 Spine JSON 與其所屬資料夾。"""
    if folder_or_json.is_file() and folder_or_json.suffix.lower() == ".json":
        return folder_or_json.parent, folder_or_json
    if not folder_or_json.is_dir():
        raise FileNotFoundError(f"找不到 Spine 專案資料夾或 JSON 檔：{folder_or_json}")

    jsons = sorted(
        p for p in folder_or_json.glob("*.json") if not p.name.startswith(".")
    )
    if not jsons:
        raise FileNotFoundError(f"在資料夾 {folder_or_json} 內找不到任何 .json 骨架檔。")
    if len(jsons) > 1:
        # 優先排除測試檔（如 test_small.json）
        non_test = [p for p in jsons if not p.name.startswith("test_")]
        if len(non_test) == 1:
            return folder_or_json, non_test[0]
        names = ", ".join(p.name for p in jsons)
        raise ValueError(
            f"在資料夾 {folder_or_json} 找到多個 .json 檔（{names}），請直接指定 JSON 檔路徑。"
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
    """對 Spine 通用資料夾執行完整驗證。"""
    errors: List[str] = []
    warnings: List[str] = []

    try:
        folder, json_path = resolve_spine_json(folder_or_json)
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "stats": {}}

    # 1. JSON 檔名必須為 ASCII
    if not json_path.name.isascii():
        errors.append(f"骨架檔名含有非 ASCII 字元：{json_path.name}，請改用純英數字檔名。")

    try:
        raw_text = json_path.read_text(encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "errors": [f"無法讀取 {json_path}：{exc}"], "warnings": [], "stats": {}}

    # 2. 檢查原始 JSON 數字中是否含有科學記號（例如 e-05）
    stripped_strings = _STRING_LITERAL_RE.sub('""', raw_text)
    sci_matches = _SCI_LITERAL_RE.findall(stripped_strings)
    if sci_matches:
        sample = ", ".join(sci_matches[:5])
        errors.append(
            f"{json_path.name}：發現 {len(sci_matches)} 個科學記號數字（例如 {sample}），Spine 編輯器可能拒收，請改寫為一般小數。"
        )

    try:
        data = json.loads(raw_text)
    except Exception as exc:
        return {"ok": False, "errors": [f"{json_path.name} JSON 語法錯誤：{exc}"], "warnings": [], "stats": {}}

    skel = data.get("skeleton") or {}
    images_rel = skel.get("images") or "./images/"
    if not str(images_rel).isascii():
        errors.append(f"{json_path.name}：skeleton.images 路徑 '{images_rel}' 含有非 ASCII 字元。")
    images_dir = (folder / str(images_rel)).resolve()
    if not images_dir.is_dir():
        errors.append(f"找不到圖片資料夾：{images_dir}（由 skeleton.images='{images_rel}' 解析）。")
    else:
        for p in images_dir.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                rel = p.relative_to(images_dir).as_posix()
                if not rel.isascii():
                    errors.append(f"圖片資料夾含非 ASCII 檔名：{rel}，請改用純 ASCII 路徑。")

    # 3. 骨頭檢查：父骨必須先於子骨、名稱不重複
    bones = data.get("bones") or []
    seen_bones: Dict[str, int] = {}
    for idx, bone in enumerate(bones):
        bname = bone.get("name")
        if not bname:
            errors.append(f"第 {idx + 1} 支骨頭缺少 name 欄位。")
            continue
        if bname in seen_bones:
            errors.append(f"骨頭名稱重複：「{bname}」（索引 {seen_bones[bname]} 與 {idx}）。")
        parent = bone.get("parent")
        if parent is not None and parent not in seen_bones:
            errors.append(
                f"骨頭「{bname}」（索引 {idx}）的父骨「{parent}」尚未定義或排在其後方，請把父骨移到前面。"
            )
        seen_bones[bname] = idx

    # 4. 插槽與引用檢查
    slots = data.get("slots") or []
    slot_index: Dict[str, int] = {}
    for idx, slot in enumerate(slots):
        sname = slot.get("name")
        if not sname:
            errors.append(f"第 {idx + 1} 個插槽缺少 name 欄位。")
            continue
        if sname in slot_index:
            errors.append(f"插槽名稱重複：「{sname}」。")
        slot_index[sname] = idx
        bname = slot.get("bone")
        if bname not in seen_bones:
            errors.append(f"插槽「{sname}」引用的骨頭「{bname}」不存在。")

    # 5. 皮膚、附件、圖片尺寸、網格權重與骨序檢查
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
                errors.append(f"皮膚「{sk_name}」的附件引用了不存在的插槽「{sname}」。")
            all_slot_attachments.setdefault(sname, set()).update(atts.keys())

            for att_name, att in atts.items():
                att_type = att.get("type", "region")
                att_label = f"皮膚「{sk_name}」插槽「{sname}」附件「{att_name}」"

                if att_type == "clipping":
                    clipping_count += 1
                    end_slot = att.get("end")
                    if end_slot is not None:
                        if end_slot not in slot_index:
                            errors.append(f"{att_label}：clipping end 插槽「{end_slot}」不存在。")
                        elif sname in slot_index and slot_index[end_slot] < slot_index[sname]:
                            errors.append(
                                f"{att_label}：clipping end 插槽「{end_slot}」位於剪裁插槽之前。"
                            )
                    color = str(att.get("color", ""))
                    if len(color) == 8 and not color.lower().endswith("00"):
                        warnings.append(
                            f"{att_label}：clipping color='{color}' 的 alpha 不是 00，Spine 編輯器中可能會偏色。"
                        )
                    continue

                if att_type in ("region", "mesh"):
                    img_rel_no_ext = str(att.get("path") or att_name)
                    if not img_rel_no_ext.isascii():
                        errors.append(f"{att_label}：圖片路徑 '{img_rel_no_ext}' 含有非 ASCII 字元。")
                    if images_dir.is_dir():
                        img_file = images_dir / f"{img_rel_no_ext}.png"
                        if not img_file.is_file():
                            errors.append(f"{att_label}：找不到圖片檔案 {img_file}。")
                        else:
                            if img_file not in image_size_cache:
                                with Image.open(img_file) as im:
                                    image_size_cache[img_file] = im.size
                            iw, ih = image_size_cache[img_file]
                            aw, ah = att.get("width"), att.get("height")
                            if aw is not None and int(round(float(aw))) != iw:
                                errors.append(
                                    f"{att_label}：JSON width={aw} 與實際圖片寬度 {iw} 不符（{img_file.name}）。"
                                )
                            if ah is not None and int(round(float(ah))) != ih:
                                errors.append(
                                    f"{att_label}：JSON height={ah} 與實際圖片高度 {ih} 不符（{img_file.name}）。"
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
                                errors.append(f"{att_label}：第 {v_idx} 個頂點權重資料長度損毀。")
                                break
                            b_indices: List[int] = []
                            w_sum = 0.0
                            for k in range(cnt):
                                b_idx = int(verts[i + 1 + 4 * k])
                                weight = float(verts[i + 4 + 4 * k])
                                if b_idx < 0 or b_idx >= len(bones):
                                    errors.append(
                                        f"{att_label}：頂點 {v_idx} 引用無效骨頭索引 {b_idx}（總骨數 {len(bones)}）。"
                                    )
                                b_indices.append(b_idx)
                                w_sum += weight

                            if abs(w_sum - 1.0) > 1e-3 and not mesh_bad_sum:
                                errors.append(
                                    f"{att_label}：頂點 {v_idx} 權重總和為 {w_sum:.5f}（應為 1.0）。"
                                )
                                mesh_bad_sum = True

                            if len(set(b_indices)) != len(b_indices):
                                errors.append(f"{att_label}：頂點 {v_idx} 出現重複骨頭索引 {b_indices}。")

                            if b_indices != sorted(b_indices) and not mesh_bad_order:
                                errors.append(
                                    f"{att_label}：頂點 {v_idx} 骨頭次序 {b_indices} 未依骨架順序排列（Spine 編輯器會拒收）。"
                                )
                                mesh_bad_order = True

                            i += 1 + 4 * cnt
                            v_idx += 1

                        if v_idx != n_pts:
                            errors.append(
                                f"{att_label}：加權頂點數 {v_idx} 與 UV 頂點數 {n_pts} 不吻合。"
                            )

    # 檢查插槽預設 attachment 是否存在
    for slot in slots:
        sname = slot.get("name")
        default_att = slot.get("attachment")
        if default_att is not None and default_att not in all_slot_attachments.get(sname, set()):
            errors.append(f"插槽「{sname}」預設附件「{default_att}」在所有皮膚中皆不存在。")

    # 6. 約束引用檢查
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
                errors.append(f"slider 約束「{cname}」引用的動畫「{c['animation']}」不存在。")
        if c.get("bone") and c["bone"] not in seen_bones:
            errors.append(f"{ctype} 約束「{cname}」引用的骨頭「{c['bone']}」不存在。")
        for b in c.get("bones") or []:
            if b not in seen_bones:
                errors.append(f"{ctype} 約束「{cname}」引用的骨頭「{b}」不存在。")
        if c.get("target") and ctype in ("ik", "transform") and c["target"] not in seen_bones:
            errors.append(f"{ctype} 約束「{cname}」引用的目標骨頭「{c['target']}」不存在。")
        if c.get("target") and ctype == "path" and c["target"] not in slot_index:
            errors.append(f"path 約束「{cname}」引用的目標插槽「{c['target']}」不存在。")

    # 7. 動畫引用檢查 + 循環動作頭尾關鍵格一致性檢查
    checked_loops = 0
    for aname, anim in animations.items():
        is_slider_anim = aname in slider_anims or aname.startswith("參數/") or aname.startswith("param/")
        if not is_slider_anim:
            checked_loops += 1

        # 骨頭軌道
        for bname, bdata in (anim.get("bones") or {}).items():
            if bname not in seen_bones:
                errors.append(f"動畫「{aname}」引用了不存在的骨頭「{bname}」。")
            if is_slider_anim:
                continue
            for prop, keys in bdata.items():
                if not isinstance(keys, list) or len(keys) < 2:
                    continue
                v0 = _bone_key_value(prop, keys[0])
                v1 = _bone_key_value(prop, keys[-1])
                if v0 != v1:
                    errors.append(
                        f"循環動畫「{aname}」骨頭「{bname}」的 {prop} 軌道頭尾關鍵格不同：{v0} vs {v1}。"
                    )

        # 插槽軌道
        for sname, sdata in (anim.get("slots") or {}).items():
            if sname not in slot_index:
                errors.append(f"動畫「{aname}」引用了不存在的插槽「{sname}」。")
            if is_slider_anim:
                continue
            for prop, keys in sdata.items():
                if not isinstance(keys, list) or len(keys) < 2:
                    continue
                k0 = {k: v for k, v in keys[0].items() if k not in ("time", "curve")}
                k1 = {k: v for k, v in keys[-1].items() if k not in ("time", "curve")}
                if k0 != k1:
                    errors.append(
                        f"循環動畫「{aname}」插槽「{sname}」的 {prop} 軌道頭尾關鍵格不同：{k0} vs {k1}。"
                    )

        # 附件／deform 軌道
        for sk_name, sk_slots in (anim.get("attachments") or {}).items():
            if sk_name not in skin_map:
                errors.append(f"動畫「{aname}」引用了不存在的皮膚「{sk_name}」。")
                continue
            for sname, s_atts in sk_slots.items():
                if sname not in slot_index:
                    errors.append(f"動畫「{aname}」deform 引用了不存在的插槽「{sname}」。")
                for att_name, adata in s_atts.items():
                    if att_name not in skin_map[sk_name].get(sname, {}):
                        errors.append(
                            f"動畫「{aname}」引用了不存在的附件「{sk_name}/{sname}/{att_name}」。"
                        )
                    if is_slider_anim:
                        continue
                    deform_keys = adata.get("deform") or []
                    if len(deform_keys) >= 2:
                        d0 = (deform_keys[0].get("offset", 0), deform_keys[0].get("vertices", []))
                        d1 = (deform_keys[-1].get("offset", 0), deform_keys[-1].get("vertices", []))
                        if d0 != d1:
                            errors.append(
                                f"循環動畫「{aname}」附件「{sname}/{att_name}」的 deform 頭尾關鍵格不同。"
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
