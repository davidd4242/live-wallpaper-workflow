#!/usr/bin/env python3
"""wallpaper.py 單元與整合測試（使用小型合成圖層包，不依賴外部大檔）。"""

from __future__ import annotations

import base64
import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np
from PIL import Image, ImageDraw

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import wallpaper
import split_job
from pack_tools import check_pack, composite_pack, export_checker, export_parts, psd2pack
from spine_check import check_spine
from spine_tools import build_spine_from_pack, export_spine_from_rig
from zipzi_bridge import check_loop, import_to_zipzi


def _save_rgba(path: Path, arr: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, mode="RGBA").save(path, format="PNG")


def _make_synthetic_pack(pack_dir: Path, include_warnings: bool = False) -> Path:
    """建立含 8 層、涵蓋五種 motion、剪貼、混合、隱藏與補畫檔的小型合成圖層包（320x180, ppu=1）。"""
    w, h = 320, 180
    layers_dir = pack_dir / "layers"
    layers_dir.mkdir(parents=True, exist_ok=True)

    # 1. 背景（still）
    bg = np.zeros((h, w, 4), dtype=np.uint8)
    bg[..., 0] = 40
    bg[..., 1] = 60
    bg[..., 2] = 110
    bg[..., 3] = 255
    _save_rgba(layers_dir / "bg.png", bg)

    # 2. 身體（breathe）
    body = np.zeros((90, 70, 4), dtype=np.uint8)
    body[5:85, 5:65] = (230, 190, 175, 255)
    _save_rgba(layers_dir / "body.png", body)

    # 3. 眼白底層（still，作為剪貼底層）
    eye_im = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
    ImageDraw.Draw(eye_im).ellipse((4, 4, 56, 36), fill=(250, 250, 255, 255))
    eye_im.save(layers_dir / "eye_base.png", format="PNG")

    # 4. 瞳孔（clipped 到 eye_base，float）
    iris_im = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    ImageDraw.Draw(iris_im).ellipse((6, 6, 34, 34), fill=(50, 90, 190, 255))
    iris_im.save(layers_dir / "iris.png", format="PNG")

    # 5. 長髮（chain）
    hair = np.zeros((100, 44, 4), dtype=np.uint8)
    hair[4:96, 6:38] = (210, 130, 90, 255)
    _save_rgba(layers_dir / "hair.png", hair)

    # 6. 耳朵（rotate）
    ear = np.zeros((46, 36, 4), dtype=np.uint8)
    ear[4:42, 4:32] = (240, 200, 160, 255)
    _save_rgba(layers_dir / "ear.png", ear)

    # 7. 飄落花瓣（fall）
    petal = np.zeros((20, 20, 4), dtype=np.uint8)
    petal[3:17, 3:17] = (255, 160, 190, 255)
    _save_rgba(layers_dir / "petal.png", petal)

    # 8. 光暈（screen，預設隱藏）
    glow = np.zeros((60, 60, 4), dtype=np.uint8)
    glow[10:50, 10:50] = (255, 240, 180, 180)
    _save_rgba(layers_dir / "glow.png", glow)

    layers = [
        {
            "id": "bg",
            "name": "背景",
            "group": "場景",
            "file": "layers/bg.png",
            "x": 0,
            "y": 0,
            "w": 320,
            "h": 180,
            "blend": "normal",
            "hidden": False,
            "clip": None,
            "made": ["original"],
            "drawings": [],
        },
        {
            "id": "body",
            "name": "上身",
            "group": "人物",
            "file": "layers/body.png",
            "x": 125,
            "y": 70,
            "w": 70,
            "h": 90,
            "blend": "normal",
            "hidden": False,
            "clip": None,
            "made": ["original", "nibelle"],
            "drawings": ["body_patch"],
            "motion": {"type": "breathe", "pivot": [160, 150], "sx": 0.03, "sy": 0.04, "turns": 2, "phase": 0},
        },
        {
            "id": "eye_base",
            "name": "眼白",
            "group": "臉同眼",
            "file": "layers/eye_base.png",
            "x": 130,
            "y": 40,
            "w": 60,
            "h": 40,
            "blend": "normal",
            "hidden": False,
            "clip": None,
            "made": ["original"],
            "drawings": [],
        },
        {
            "id": "iris",
            "name": "瞳孔",
            "group": "臉同眼",
            "file": "layers/iris.png",
            "x": 140,
            "y": 40,
            "w": 40,
            "h": 40,
            "blend": "normal",
            "hidden": False,
            "clip": "eye_base",
            "made": ["original"],
            "drawings": [],
            "motion": {"type": "float", "dx": 4, "dy": 2, "turns": 1, "phase": 0.25},
        },
        {
            "id": "hair",
            "name": "長髮",
            "group": "人物",
            "file": "layers/hair.png",
            "x": 85,
            "y": 40,
            "w": 44,
            "h": 100,
            "blend": "normal",
            "hidden": False,
            "clip": None,
            "made": ["original"],
            "drawings": [],
            "motion": {
                "type": "chain",
                "root": [107, 45],
                "tip": [107, 135],
                "segments": 4,
                "swing": 12,
                "turns": 2,
                "phase": 0.1,
            },
        },
        {
            "id": "ear",
            "name": "狐耳",
            "group": "人物",
            "file": "layers/ear.png",
            "x": 115,
            "y": 10,
            "w": 36,
            "h": 46,
            "blend": "normal",
            "hidden": False,
            "clip": None,
            "made": ["original"],
            "drawings": [],
            "motion": {"type": "rotate", "pivot": [133, 52], "swing": 8, "turns": 2, "phase": 0},
        },
        {
            "id": "petal",
            "name": "花瓣",
            "group": "前景",
            "file": "layers/petal.png",
            "x": 200,
            "y": 30,
            "w": 20,
            "h": 20,
            "blend": "normal",
            "hidden": False,
            "clip": None,
            "made": ["code"],
            "drawings": [],
            "motion": {"type": "fall", "dx": -60, "dy": 180, "spin": 360, "turns": 1, "phase": 0.4},
        },
        {
            "id": "glow",
            "name": "光暈",
            "group": "前景",
            "file": "layers/glow.png",
            "x": 240,
            "y": 10,
            "w": 60,
            "h": 60,
            "blend": "screen",
            "hidden": True,
            "clip": None,
            "made": ["code"],
            "drawings": [],
        },
    ]

    if include_warnings:
        # 透明層 + 遠離主體雜點
        empty = np.zeros((20, 20, 4), dtype=np.uint8)
        _save_rgba(layers_dir / "empty.png", empty)
        layers.append(
            {
                "id": "empty",
                "name": "空白層",
                "group": "前景",
                "file": "layers/empty.png",
                "x": 0,
                "y": 0,
                "w": 20,
                "h": 20,
                "blend": "normal",
                "hidden": True,
                "clip": None,
                "made": [],
                "drawings": [],
            }
        )
        speck = np.zeros((160, 160, 4), dtype=np.uint8)
        speck[10:50, 10:50] = (200, 120, 80, 255)
        speck[155:157, 155:157] = (200, 120, 80, 255)  # 遠離主體的 2x2 雜點
        _save_rgba(layers_dir / "speck.png", speck)
        layers.append(
            {
                "id": "speck",
                "name": "含雜點層",
                "group": "前景",
                "file": "layers/speck.png",
                "x": 10,
                "y": 10,
                "w": 160,
                "h": 160,
                "blend": "normal",
                "hidden": True,
                "clip": None,
                "made": [],
                "drawings": [],
            }
        )

    # 建立測試用 .nibl 補畫檔
    drawings_dir = pack_dir / "drawings"
    drawings_dir.mkdir(parents=True, exist_ok=True)
    nibl_payload = b"NIBL-TEST-DATA-1234567890"
    (drawings_dir / "body_patch.nibl").write_bytes(nibl_payload)

    data = {
        "format": "layer-pack/1",
        "title": "合成測試包",
        "canvas": {"w": w, "h": h},
        "pixels_per_unit": 1,
        "original": "original.webp",
        "groups": [
            {"name": "場景", "character": False},
            {"name": "人物", "character": True},
            {"name": "臉同眼", "character": True},
            {"name": "前景", "character": False},
        ],
        "layers": layers,
        "drawings": [
            {
                "id": "body_patch",
                "title": "身體補畫",
                "file": "drawings/body_patch.nibl",
                "layers": ["body"],
                "box": [125, 70, 195, 160],
            }
        ],
    }

    # 用合成結果當無損 original.webp，誤差必為 0
    comp = composite_pack(pack_dir, data, 1.0)
    Image.fromarray(comp, mode="RGB").save(pack_dir / "original.webp", format="WEBP", lossless=True)

    (pack_dir / "layers.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return pack_dir


class TestWallpaperTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_wallpaper_")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_check_pack_good_and_warnings(self) -> None:
        pack = _make_synthetic_pack(self.root / "pack_good", include_warnings=True)
        res = check_pack(pack)
        self.assertTrue(res["ok"], res["errors"])
        self.assertIsNotNone(res["diff"])
        self.assertLessEqual(res["diff"]["mean"], 0.01)
        self.assertTrue(Path(res["diff"]["diff_image"]).is_file())
        # 應偵測到空白層與遠距雜點兩個警告，且仍維持 ok=True
        warn_text = "\n".join(res["warnings"])
        self.assertIn("完全透明", warn_text)
        self.assertIn("零星雜點", warn_text)

    def test_check_pack_errors(self) -> None:
        # 1. 缺圖
        p_miss = _make_synthetic_pack(self.root / "pack_miss")
        (p_miss / "layers" / "ear.png").unlink()
        res_miss = check_pack(p_miss)
        self.assertFalse(res_miss["ok"])
        self.assertTrue(any("找不到圖檔" in e for e in res_miss["errors"]))

        # 2. 重複 id
        p_dup = _make_synthetic_pack(self.root / "pack_dup")
        data = json.loads((p_dup / "layers.json").read_text(encoding="utf-8"))
        data["layers"][1]["id"] = data["layers"][0]["id"]
        (p_dup / "layers.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        res_dup = check_pack(p_dup)
        self.assertFalse(res_dup["ok"])
        self.assertTrue(any("重複" in e for e in res_dup["errors"]))

        # 3. clip 目標不存在
        p_clip = _make_synthetic_pack(self.root / "pack_clip")
        data = json.loads((p_clip / "layers.json").read_text(encoding="utf-8"))
        data["layers"][3]["clip"] = "ghost_base"
        (p_clip / "layers.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        res_clip = check_pack(p_clip)
        self.assertFalse(res_clip["ok"])
        self.assertTrue(any("ghost_base" in e for e in res_clip["errors"]))

    def test_parts_and_checker(self) -> None:
        pack = _make_synthetic_pack(self.root / "pack_pc")
        md_path = self.root / "out" / "parts.md"
        res_parts = export_parts(pack, md_path)
        self.assertTrue(md_path.is_file())
        csv_path = Path(res_parts["csv"])
        self.assertTrue(csv_path.is_file())
        # 驗證 UTF-8 BOM 與中文顯示文字（製作方式／混合模式）
        self.assertTrue(csv_path.read_bytes().startswith(b"\xef\xbb\xbf"))
        md_text = md_path.read_text(encoding="utf-8")
        csv_text = csv_path.read_text(encoding="utf-8-sig")
        self.assertIn("狐耳", md_text)
        self.assertIn("原圖、Nibelle 補畫", md_text)
        self.assertIn("濾色", md_text)
        self.assertIn("原圖、Nibelle 補畫", csv_text)
        self.assertIn("濾色", csv_text)
        self.assertIn("正常", csv_text)

        chk_dir = self.root / "out" / "checker"
        res_chk = export_checker(pack, chk_dir)
        js_text = Path(res_chk["project_js"]).read_text(encoding="utf-8")
        self.assertTrue(js_text.startswith("window.SPLIT_PROJECT="))
        proj = json.loads(js_text[len("window.SPLIT_PROJECT=") :].rstrip(";\n"))
        self.assertEqual(proj["format"], 1)
        self.assertTrue(proj["orig"].startswith("data:image/webp;base64,"))
        self.assertEqual(len(proj["layers"]), 8)
        for lyr in proj["layers"]:
            self.assertTrue(lyr["src"].startswith("data:image/webp;base64,"))
            self.assertTrue(lyr["thumb"].startswith("data:image/webp;base64,"))
            # 驗證縮圖最長邊 <= 92
            raw_thumb = base64.b64decode(lyr["thumb"].split(",", 1)[1])
            from io import BytesIO

            with Image.open(BytesIO(raw_thumb)) as tim:
                self.assertLessEqual(max(tim.size), 92)

        # 驗證 drawings/<id>.js
        d_js = (chk_dir / "drawings" / "body_patch.js").read_text(encoding="utf-8")
        self.assertTrue(d_js.startswith('document.currentScript.nibl="'))
        b64_nibl = d_js.split('"', 2)[1]
        self.assertEqual(base64.b64decode(b64_nibl), b"NIBL-TEST-DATA-1234567890")

    def test_spine_pack_and_check_spine(self) -> None:
        pack = _make_synthetic_pack(self.root / "pack_sp")
        spine_dir = self.root / "spine_out"
        res = build_spine_from_pack(pack, spine_dir, name="demo", seconds=6.0)
        self.assertTrue((spine_dir / "demo.json").is_file())
        self.assertTrue((spine_dir / "匯入步驟.txt").is_file())

        chk = check_spine(spine_dir)
        self.assertTrue(chk["ok"], chk["errors"])
        self.assertEqual(chk["stats"]["clippings"], 1)
        self.assertEqual(chk["stats"]["weighted_meshes"], 1)

        # 檢查 clipping 細節（<=40 點、alpha 00、end 指向最後被剪插槽）
        J = json.loads((spine_dir / "demo.json").read_text(encoding="utf-8"))
        clip_att = next(
            att
            for atts in J["skins"][0]["attachments"].values()
            for att in atts.values()
            if att.get("type") == "clipping"
        )
        self.assertLessEqual(clip_att["vertexCount"], 40)
        self.assertTrue(clip_att["color"].endswith("00"))
        self.assertEqual(clip_att["end"], "瞳孔")

        # 檢查隱藏層插槽無 attachment
        glow_slot = next(s for s in J["slots"] if s["name"] == "光暈")
        self.assertNotIn("attachment", glow_slot)
        self.assertEqual(glow_slot.get("blend"), "screen")

        # 測試 rig 模式整理：數值完全一致
        rig_dir = self.root / "spine_rig_out"
        export_spine_from_rig(spine_dir / "demo.json", spine_dir / "images", rig_dir, name="demo_rig")
        J_rig = json.loads((rig_dir / "demo_rig.json").read_text(encoding="utf-8"))
        self.assertEqual(J["bones"], J_rig["bones"])
        self.assertEqual(J["slots"], J_rig["slots"])
        self.assertEqual(J["skins"], J_rig["skins"])
        self.assertEqual(J["animations"], J_rig["animations"])
        self.assertTrue(check_spine(rig_dir)["ok"])

        # 故意破壞 spine 檢查項目：科學記號、父骨在後、頭尾不合
        bad_dir = self.root / "spine_bad"
        shutil.copytree(spine_dir, bad_dir)
        bad_json = bad_dir / "demo.json"
        bad_data = copy.deepcopy(J)
        # 父骨排在子骨後
        bad_data["bones"].append({"name": "orphan", "parent": "later_parent"})
        bad_data["bones"].append({"name": "later_parent", "parent": "root"})
        # 循環動畫頭尾不同
        bad_data["animations"]["loop"]["bones"]["狐耳"]["rotate"][-1]["value"] = 99.0
        import re

        bad_text = re.sub(
            r'"x":\s*0(?=[,\}])',
            '"x": 1e-05',
            json.dumps(bad_data, ensure_ascii=False),
            count=1,
        )
        bad_json.write_text(bad_text, encoding="utf-8")
        bad_chk = check_spine(bad_dir)
        self.assertFalse(bad_chk["ok"])
        joined = "\n".join(bad_chk["errors"])
        self.assertIn("科學記號", joined)
        self.assertIn("父骨", joined)
        self.assertIn("頭尾關鍵格不同", joined)

    def test_check_loop_pass_and_fail(self) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("系統未安裝 ffmpeg")

        def make_mp4(path: Path, seamless: bool) -> None:
            # 用原始 RGB24 管線寫出 30 格 160x90 短片
            w, h, n = 160, 90, 30
            frames = bytearray()
            for i in range(n):
                img = np.full((h, w, 3), 240, dtype=np.uint8)
                if seamless:
                    # 週期正弦移動：第 0 格與第 n 格完全銜接
                    cx = int(80 + 45 * np.sin(2.0 * np.pi * i / n))
                else:
                    # 單向移動到底直接跳回起點，尾→頭劇烈跳變
                    cx = int(15 + (130 * i) / (n - 1))
                img[30:60, max(0, cx - 12) : min(w, cx + 12)] = (30, 80, 210)
                frames.extend(img.tobytes())
            cmd = [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{w}x{h}",
                "-r",
                "30",
                "-i",
                "-",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ]
            subprocess.run(cmd, input=bytes(frames), check=True)

        good_mp4 = self.root / "loop_good.mp4"
        bad_mp4 = self.root / "loop_bad.mp4"
        make_mp4(good_mp4, seamless=True)
        make_mp4(bad_mp4, seamless=False)

        r_good = check_loop(good_mp4)
        self.assertTrue(r_good["ok"], r_good)

        r_bad = check_loop(bad_mp4)
        self.assertFalse(r_bad["ok"], r_bad)

    def test_zipzi_missing_env_and_refuse_overwrite(self) -> None:
        pack = _make_synthetic_pack(self.root / "pack_zp")
        spine_dir = self.root / "spine_zp"
        build_spine_from_pack(pack, spine_dir, name="demo", seconds=4.0)

        out_z = self.root / "exists.zipzi"
        out_z.write_bytes(b"placeholder")
        # 已存在且無 --force 必須拒絕
        with self.assertRaises(FileExistsError):
            import_to_zipzi(spine_dir, out_z, force=False)

        # 未設定 ZIPZI_PYTHON 時給出清楚安裝教學
        old_env = os.environ.pop("ZIPZI_PYTHON", None)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                import_to_zipzi(spine_dir, self.root / "new.zipzi", force=False, zipzi_python=None)
            self.assertIn("uv pip install", str(ctx.exception))
        finally:
            if old_env is not None:
                os.environ["ZIPZI_PYTHON"] = old_env

    def test_cli_smoke(self) -> None:
        pack = _make_synthetic_pack(self.root / "pack_cli")
        rc = wallpaper.main(["check-pack", str(pack)])
        self.assertEqual(rc, 0)
        rc = wallpaper.main(["parts", str(pack), str(self.root / "parts.md")])
        self.assertEqual(rc, 0)
        rc = wallpaper.main(["checker", str(pack), str(self.root / "chk")])
        self.assertEqual(rc, 0)
        rc = wallpaper.main(["spine", str(pack), str(self.root / "sp"), "--seconds", "4"])
        self.assertEqual(rc, 0)
        rc = wallpaper.main(["check-spine", str(self.root / "sp")])
        self.assertEqual(rc, 0)

    def _make_split_scene(self, work_dir: Path) -> Tuple[Path, Path, Dict[str, Any]]:
        """建立 800x600 合成拆分測試場（天空、圓形、遮住圓一半的長方形），並產生平移 3px 的假生成圖。"""
        import cv2

        work_dir.mkdir(parents=True, exist_ok=True)
        W, H = 800, 600

        # 1. 漸層＋雲朵紋理天空（讓 ECC 對位有足夠紋理）
        yy, xx = np.mgrid[:H, :W].astype(np.float32)
        sky_rgb = np.zeros((H, W, 3), dtype=np.float32)
        sky_rgb[..., 0] = 70 + 80 * (yy / H) + 18 * np.sin(xx / 45.0) * np.cos(yy / 35.0)
        sky_rgb[..., 1] = 135 + 65 * (yy / H) + 14 * np.cos(xx / 60.0 + yy / 50.0)
        sky_rgb[..., 2] = 225 - 35 * (yy / H) + 10 * np.sin((xx + yy) / 55.0)
        sky_rgba = np.dstack([np.clip(np.round(sky_rgb), 0, 255).astype(np.uint8), np.full((H, W), 255, np.uint8)])

        # 2. 完整的圓（中心 (360, 300)，半徑 120）
        circle_im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        cd = ImageDraw.Draw(circle_im)
        cx, cy, rad = 360, 300, 120
        cd.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(235, 115, 75, 255), outline=(140, 45, 30, 255), width=4)
        cd.ellipse((cx - 55, cy - 45, cx - 15, cy - 5), fill=(255, 200, 160, 255))
        circle_rgba = np.array(circle_im, dtype=np.uint8)

        # 3. 遮住圓右半邊的長方形（x: 360..580, y: 150..460）
        rect_im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rd = ImageDraw.Draw(rect_im)
        rd.rectangle((360, 150, 580, 460), fill=(55, 145, 110, 255), outline=(25, 75, 55, 255), width=4)
        rd.rectangle((395, 195, 545, 415), fill=(85, 175, 135, 255))
        rect_rgba = np.array(rect_im, dtype=np.uint8)

        # 合成原圖（底到頂：sky -> circle -> rect）
        comp = Image.fromarray(sky_rgba, mode="RGBA")
        comp = Image.alpha_composite(comp, circle_im)
        comp = Image.alpha_composite(comp, rect_im)
        orig_path = work_dir / "source.png"
        comp.convert("RGB").save(orig_path, format="PNG")

        # 輔助：將圖層裁出並故意平移 (dx, dy) 像素放入 gen/
        def shift_rgba(arr: np.ndarray, dx: float, dy: float, border: int) -> np.ndarray:
            M = np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]], dtype=np.float32)
            return cv2.warpAffine(arr, M, (arr.shape[1], arr.shape[0]), flags=cv2.INTER_LINEAR, borderMode=border, borderValue=(0, 0, 0, 0))

        gen_dir = work_dir / "out" / "gen"
        gen_dir.mkdir(parents=True, exist_ok=True)

        # sky: 整張 800x600 故意平移 (+3, +2) px
        sky_shifted = shift_rgba(sky_rgba, 3.0, 2.0, cv2.BORDER_REPLICATE)
        Image.fromarray(sky_shifted, mode="RGBA").save(gen_dir / "sky.png", format="PNG")

        # circle: box [160, 100, 560, 500] (400x400, 1:1) 故意平移 (+3, -2) px
        c_box = (160, 100, 560, 500)
        c_crop = circle_rgba[c_box[1] : c_box[3], c_box[0] : c_box[2]]
        c_shifted = shift_rgba(c_crop, 3.0, -2.0, cv2.BORDER_CONSTANT)
        Image.fromarray(c_shifted, mode="RGBA").save(gen_dir / "circle.png", format="PNG")

        # rect: box [320, 100, 620, 500] (300x400, 3:4) 不平移或微移 (+2, +1) px
        r_box = (320, 100, 620, 500)
        r_crop = rect_rgba[r_box[1] : r_box[3], r_box[0] : r_box[2]]
        r_shifted = shift_rgba(r_crop, 2.0, 1.0, cv2.BORDER_CONSTANT)
        Image.fromarray(r_shifted, mode="RGBA").save(gen_dir / "rect.png", format="PNG")

        cfg = {
            "format": "split-jobs/1",
            "title": "幾何遮擋對位測試",
            "source": "source.png",
            "canvas_scale": 1,
            "resolution": "2K",
            "groups": [
                {"name": "背景", "character": False},
                {"name": "前景", "character": True},
            ],
            "prompt": {
                "base": "測試底圖。",
                "mark": "紅色為標記。",
                "rule": "逐像素對齊。",
            },
            "jobs": [
                {
                    "id": "sky",
                    "name": "天空",
                    "group": "背景",
                    "box": [0, 0, 800, 600],
                    "ratio": "4:3",
                    "what": "完整天空",
                    "mark": None,
                    "refs": [],
                    "order": 10,
                    "blend": "normal",
                    "hidden": False,
                    "clip": None,
                    "motion": None,
                    "transparent": False,
                },
                {
                    "id": "circle",
                    "name": "圓形",
                    "group": "前景",
                    "box": list(c_box),
                    "ratio": "1:1",
                    "what": "完整圓形",
                    "mark": [[[250, 200], [450, 200], [450, 400], [250, 400]]],
                    "refs": [],
                    "order": 50,
                    "blend": "normal",
                    "hidden": False,
                    "clip": None,
                    "motion": None,
                },
                {
                    "id": "rect",
                    "name": "長方形",
                    "group": "前景",
                    "box": list(r_box),
                    "ratio": "3:4",
                    "what": "遮住圓一半的長方形",
                    "mark": None,
                    "refs": [],
                    "order": 90,
                    "blend": "normal",
                    "hidden": False,
                    "clip": None,
                    "motion": None,
                },
            ],
        }
        jobs_json = work_dir / "split_jobs.json"
        with jobs_json.open("w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return jobs_json, work_dir / "out", {"cx": cx, "cy": cy}

    def test_split_plan_prepare_and_place(self) -> None:
        jobs_json, out_dir, truth = self._make_split_scene(self.root / "split_scene")

        # 1. plan 通過（透過 wallpaper.py split 轉交，列出要生成幾多張且不需 model）
        plan_out = io.StringIO()
        with contextlib.redirect_stdout(plan_out):
            rc = wallpaper.main(["split", "plan", str(jobs_json)])
        self.assertEqual(rc, 0)
        self.assertIn("3 張", plan_out.getvalue())

        # 驗證 plan 錯誤檢查（重複 id、壞比例、mark 超界、唔存在群組）
        bad_cfg = json.loads(jobs_json.read_text(encoding="utf-8"))
        bad_cfg["jobs"][1]["id"] = "sky"
        bad_cfg["jobs"][1]["group"] = "無呢個群組"
        bad_cfg["jobs"][2]["ratio"] = "16:9"
        bad_cfg["jobs"][1]["mark"] = [[[0, 0], [10, 0], [10, 10]]]
        bad_json = self.root / "split_scene" / "bad_jobs.json"
        bad_json.write_text(json.dumps(bad_cfg, ensure_ascii=False), encoding="utf-8")
        ok_bad, errs = split_job.validate_jobs_config(bad_json)
        self.assertTrue(len(errs) >= 4, errs)

        # 2. prepare 產出輸入圖、紅色標記圖與完整提示詞，並印清楚輸入、提示詞同目標檔名
        prep_out = io.StringIO()
        with contextlib.redirect_stdout(prep_out):
            rc_prep = wallpaper.main(["split", "prepare", str(jobs_json), "--out", str(out_dir)])
        self.assertEqual(rc_prep, 0)
        prep_txt = prep_out.getvalue()
        self.assertIn("circle.png", prep_txt)
        self.assertIn("circle.txt", prep_txt)
        self.assertIn("gen/circle.png", prep_txt)
        self.assertTrue((out_dir / "in" / "circle.png").is_file())
        self.assertTrue((out_dir / "in" / "circle_mark.png").is_file())
        self.assertTrue((out_dir / "in" / "circle.txt").is_file())
        self.assertIn("紅色為標記", (out_dir / "in" / "circle.txt").read_text(encoding="utf-8"))

        # 3. place 對位 3px 平移、疊返誤差 < 1.5/255、圓位移誤差 < 0.5px、check-pack 通過
        res_place = split_job.run_place(jobs_json, out_dir)
        self.assertLess(res_place["mean_diff"], 1.5)
        self.assertTrue((out_dir / "compare.png").is_file())

        # 量度對位後圓形的質心誤差，並驗證 made 使用 generated（不是舊名稱）
        pack_data = json.loads((out_dir / "layers.json").read_text(encoding="utf-8"))
        circle_lyr = next(x for x in pack_data["layers"] if x["id"] == "circle")
        self.assertIn("generated", circle_lyr["made"])
        c_rgba = np.array(Image.open(out_dir / circle_lyr["file"]).convert("RGBA"))
        ys, xs = np.nonzero(c_rgba[..., 3] > 128)
        est_cx = float(circle_lyr["x"]) + float(xs.mean())
        est_cy = float(circle_lyr["y"]) + float(ys.mean())
        err_px = float(np.hypot(est_cx - truth["cx"], est_cy - truth["cy"]))
        self.assertLess(err_px, 0.5, f"圓形質心誤差過大：{err_px:.3f}px")

        # 驗證 parts 輸出「AI 補畫」中文標籤
        parts_md = self.root / "split_scene" / "parts.md"
        export_parts(out_dir, parts_md)
        self.assertIn("AI 補畫", parts_md.read_text(encoding="utf-8"))

        # 產出的 layer-pack/1 必須直接通過 check-pack
        cp = check_pack(out_dir)
        self.assertTrue(cp["ok"], cp["errors"])

    def test_split_place_missing_all_listed_and_exit_1(self) -> None:
        """place 欠缺多張生成圖時，必須一次過列出全部欠缺嘅 gen/<id> 並以退出碼 1 停止。"""
        jobs_json, out_dir, _ = self._make_split_scene(self.root / "split_missing")
        # 刪走 circle.png 同 rect.png，只留 sky.png
        (out_dir / "gen" / "circle.png").unlink()
        (out_dir / "gen" / "rect.png").unlink()

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc = wallpaper.main(["split", "place", str(jobs_json), "--out", str(out_dir)])
        self.assertEqual(rc, 1)
        err_txt = err_buf.getvalue()
        self.assertIn("gen/circle.png", err_txt)
        self.assertIn("gen/rect.png", err_txt)
        self.assertNotIn("gen/sky.png", err_txt)

        # 成個 gen/ 唔存在時，全部 3 張都要一次過列晒並返回 1
        shutil.rmtree(out_dir / "gen")
        err_buf2 = io.StringIO()
        with contextlib.redirect_stderr(err_buf2):
            rc2 = split_job.main(["place", str(jobs_json), "--out", str(out_dir)])
        self.assertEqual(rc2, 1)
        err_txt2 = err_buf2.getvalue()
        for jid in ("sky", "circle", "rect"):
            self.assertIn(f"gen/{jid}.png", err_txt2)

    def test_split_place_webp_and_different_sizes(self) -> None:
        """place 支援 .webp 同尺寸與裁圖唔同但比例相符嘅結果圖，且唔依賴任何 gen/<id>.json。"""
        jobs_json, out_dir, truth = self._make_split_scene(self.root / "split_webp_size")
        gen_dir = out_dir / "gen"

        # 1. sky (800x600, 4:3) -> 存做 .webp 且縮成 1000x750（同比例不同尺寸）
        with Image.open(gen_dir / "sky.png") as im:
            im.resize((1000, 750), Image.LANCZOS).save(gen_dir / "sky.webp", format="WEBP", lossless=True)
        (gen_dir / "sky.png").unlink()

        # 2. circle (400x400, 1:1) -> 存做 .webp 且縮成 640x640（同比例不同尺寸）
        with Image.open(gen_dir / "circle.png") as im:
            im.resize((640, 640), Image.LANCZOS).save(gen_dir / "circle.webp", format="WEBP", lossless=True)
        (gen_dir / "circle.png").unlink()

        # 3. rect (300x400, 3:4) -> 保持 .png 但縮成 450x600（同比例不同尺寸）
        with Image.open(gen_dir / "rect.png") as im:
            im.resize((450, 600), Image.LANCZOS).save(gen_dir / "rect.png", format="PNG")

        # 確認 gen/ 入面完全冇 .json 紀錄
        self.assertEqual(list(gen_dir.glob("*.json")), [])

        res = split_job.run_place(jobs_json, out_dir)
        self.assertLess(res["mean_diff"], 1.5)
        self.assertEqual(res["layers_count"], 3)

        pack_data = json.loads((out_dir / "layers.json").read_text(encoding="utf-8"))
        circle_lyr = next(x for x in pack_data["layers"] if x["id"] == "circle")
        c_rgba = np.array(Image.open(out_dir / circle_lyr["file"]).convert("RGBA"))
        ys, xs = np.nonzero(c_rgba[..., 3] > 128)
        est_cx = float(circle_lyr["x"]) + float(xs.mean())
        est_cy = float(circle_lyr["y"]) + float(ys.mean())
        err_px = float(np.hypot(est_cx - truth["cx"], est_cy - truth["cy"]))
        self.assertLess(err_px, 0.5, f"不同尺寸 .webp 圓形質心誤差過大：{err_px:.3f}px")

        cp = check_pack(out_dir)
        self.assertTrue(cp["ok"], cp["errors"])

    def test_split_place_opaque_image_warning(self) -> None:
        """需要透明背景嘅部件若圖片完全冇透明像素，place 必須發出警告；transparent=False 唔應該誤報。"""
        jobs_json, out_dir, _ = self._make_split_scene(self.root / "split_opaque")
        gen_dir = out_dir / "gen"

        # 正常透明部件下，sky (transparent=False) 雖然不透明亦唔應觸發「完全冇透明像素」警告
        res_ok = split_job.run_place(jobs_json, out_dir)
        self.assertFalse(any("完全冇透明像素" in w for w in res_ok["warnings"]), res_ok["warnings"])

        # 將 circle.png 疊到純白底存成不透明 RGB PNG（完全冇透明像素）
        with Image.open(gen_dir / "circle.png") as im:
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            bg.alpha_composite(im.convert("RGBA"))
            bg.convert("RGB").save(gen_dir / "circle.png", format="PNG")

        res_warn = split_job.run_place(jobs_json, out_dir)
        opaque_warns = [w for w in res_warn["warnings"] if "完全冇透明像素" in w]
        self.assertTrue(any("circle" in w for w in opaque_warns), res_warn["warnings"])
        self.assertFalse(any("sky" in w for w in opaque_warns), res_warn["warnings"])

    def test_review_items_1_to_3_checker_and_psd2pack_meta(self) -> None:
        """覆核第 1–3 點：checker 帶出 visible/motion（冇就唔寫）、psd2pack 合併 visible 且只留有用 groups。"""
        import struct
        from psd_tools.compression import encode_rle

        # 1. 驗證 checker：有 visible/motion 原樣帶出，冇就唔寫
        pack = _make_synthetic_pack(self.root / "pack_r1")
        data = json.loads((pack / "layers.json").read_text(encoding="utf-8"))
        data["layers"][1]["visible"] = 0.72
        (pack / "layers.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        chk_dir = self.root / "chk_r1"
        res_chk = export_checker(pack, chk_dir)
        js_txt = Path(res_chk["project_js"]).read_text(encoding="utf-8")
        proj = json.loads(js_txt[len("window.SPLIT_PROJECT=") :].rstrip(";\n"))
        l_bg = next(x for x in proj["layers"] if x["id"] == "bg")
        l_body = next(x for x in proj["layers"] if x["id"] == "body")
        self.assertNotIn("visible", l_bg)
        self.assertNotIn("motion", l_bg)
        self.assertEqual(l_body["visible"], 0.72)
        self.assertEqual(l_body["motion"]["type"], "breathe")

        # 2. 建立極簡 2 層 32x32 PSD 測 psd2pack --meta 合併 visible 與去走空資料夾
        def _tag(k: bytes, d: bytes) -> bytes:
            d += b"\0" * (-len(d) % 4)
            return b"8BIM" + k + struct.pack(">I", len(d)) + d

        def _rle(p: np.ndarray) -> bytes:
            return b"\0\1" + encode_rle(np.ascontiguousarray(p).tobytes(), p.shape[1], p.shape[0], 8, 1)

        def _rec(name: str, legacy: str, rgba: np.ndarray, lyid: int) -> Tuple[bytes, list]:
            chans = [_rle(rgba[..., c]) for c in (3, 0, 1, 2)]
            u = name.encode("utf-16-be")
            p = legacy.encode("ascii")[:31]
            p = bytes([len(p)]) + p
            p += b"\0" * (-len(p) % 4)
            ex = (
                struct.pack(">II", 0, 0)
                + p
                + _tag(b"luni", struct.pack(">I", len(u) // 2) + u)
                + _tag(b"lyid", struct.pack(">I", lyid))
            )
            hdr = (
                struct.pack(">4iH", 0, 0, rgba.shape[0], rgba.shape[1], 4)
                + b"".join(struct.pack(">hI", c, len(d)) for c, d in zip((-1, 0, 1, 2), chans))
                + b"8BIMnorm"
                + struct.pack(">BBBBI", 255, 0, 8, 0, len(ex))
                + ex
            )
            return hdr, chans

        img_a = np.full((32, 32, 4), (100, 120, 200, 255), dtype=np.uint8)
        img_b = np.full((32, 32, 4), (220, 80, 90, 255), dtype=np.uint8)
        r1, c1 = _rec("底層", "layer_a", img_a, 1)
        r2, c2 = _rec("上層", "layer_b", img_b, 2)
        body = r1 + r2
        all_c = c1 + c2
        n_bytes = 2 + len(body) + sum(len(x) for x in all_c)
        pad = -n_bytes % 4
        psd_path = self.root / "mini.psd"
        with psd_path.open("wb") as fo:
            fo.write(b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, 32, 32, 8, 3))
            fo.write(struct.pack(">II", 0, 0))
            fo.write(struct.pack(">IIh", 4 + n_bytes + pad + 4, n_bytes + pad, 2) + body)
            for d in all_c:
                fo.write(d)
            fo.write(b"\0" * pad + struct.pack(">I", 0) + b"\0\0")
            fo.write(bytes(32 * 32 * 3))

        meta_path = self.root / "meta.json"
        meta_obj = {
            "groups": [
                {"name": "空資料夾1", "character": False},
                {"name": "角色", "character": True},
                {"name": "空資料夾2", "character": False},
                {"name": "背景", "character": False},
            ],
            "layers": {
                "layer_a": {"group": "背景", "visible": 0.45},
                "layer_b": {"group": "角色", "visible": 1.0, "motion": {"type": "rotate", "swing": 5, "turns": 1}},
            },
        }
        meta_path.write_text(json.dumps(meta_obj, ensure_ascii=False), encoding="utf-8")

        out_pack = self.root / "mini_pack"
        psd2pack(psd_path, out_pack, canvas=(32, 32), ppu=1, meta_path=meta_path)
        packed = json.loads((out_pack / "layers.json").read_text(encoding="utf-8"))
        # 只保留有圖層用到的資料夾，且次序跟 meta（「角色」在「背景」前）
        self.assertEqual([g["name"] for g in packed["groups"]], ["角色", "背景"])
        by_id = {x["id"]: x for x in packed["layers"]}
        self.assertEqual(by_id["layer_a"]["visible"], 0.45)
        self.assertEqual(by_id["layer_b"]["visible"], 1.0)

    def test_review_item_7_place_noisy_vis_mask_and_exact_alpha(self) -> None:
        """覆核第 7 點：加 ±20 雜訊與細色塊後，vis_mask 冇小於 40*scale² 孤島，且 alpha 逐粒一致。"""
        jobs_json, out_dir, _ = self._make_split_scene(self.root / "split_noise")
        rng = np.random.default_rng(42)

        # 在 circle 生成圖加入 ±20 隨機雜訊與一塊 12x12 色塊（製造邊緣外或內部差值區）
        c_path = out_dir / "gen" / "circle.png"
        c_arr = np.array(Image.open(c_path).convert("RGBA"), dtype=np.int16)
        noise = rng.integers(-20, 21, size=(c_arr.shape[0], c_arr.shape[1], 3))
        fg = c_arr[..., 3] > 140
        c_arr[..., :3] = np.where(fg[..., None], np.clip(c_arr[..., :3] + noise, 0, 255), c_arr[..., :3])
        # 在圓左半可見區加入一個明顯不同色塊（40x40=1600px > 40px，形成清晰可見/生成交界）與一個 4x4 細雜點
        c_arr[160:200, 120:160, :3] = (40, 210, 230)
        c_arr[220:224, 130:134, :3] = (10, 10, 10)
        Image.fromarray(c_arr.astype(np.uint8), mode="RGBA").save(c_path, format="PNG")

        res = split_job.run_place(jobs_json, out_dir)
        for jid, info in res["per_layer"].items():
            self.assertTrue(info["alpha_exact_match"], f"{jid} alpha 被改動！")
            if info["min_vis_island_area"] is not None:
                self.assertGreaterEqual(info["min_vis_island_area"], 40, f"{jid} 存在細於 40px 的孤島！")

        # 額外直接驗證 _refine_vis_mask 規則：細孤島移除、非 claimed 小窿補返、claimed 窿絕不補
        raw_vis = np.zeros((100, 100), dtype=bool)
        raw_vis[10:60, 10:60] = True  # 2500 px 主區塊
        raw_vis[20:24, 20:24] = False  # 16 px 小窿（unclaimed → 應補返）
        raw_vis[40:44, 40:44] = False  # 16 px 小窿（claimed → 絕不可補）
        raw_vis[80:84, 80:84] = True  # 16 px 孤島（< 40 → 應移除）
        unclaimed = np.ones((100, 100), dtype=bool)
        unclaimed[40:44, 40:44] = False
        refined, min_area = split_job._refine_vis_mask(
            raw_vis=raw_vis,
            unclaimed_crop=unclaimed,
            in_bounds=np.ones((100, 100), dtype=bool),
            opaque_mask=np.ones((100, 100), dtype=bool),
            scale=1.0,
        )
        self.assertFalse(refined[80:84, 80:84].any(), "細於 40px 的孤島應被移除")
        self.assertTrue(refined[20:24, 20:24].all(), "非 claimed 小窿應補返為可見")
        self.assertFalse(refined[40:44, 40:44].any(), "屬於前層 claimed 的小窿絕不可補")
        self.assertGreaterEqual(min_area, 40)

        cp = check_pack(out_dir)
        self.assertTrue(cp["ok"], cp["errors"])

    def test_review_item_9_pieces_split(self) -> None:
        """覆核第 9 點：pieces 按相連區域拆層（gap 合併、多餘細件併入最近、少件報錯、細於 min_area 警告丟走、疊返逐粒一致、motion map）。"""
        work_dir = self.root / "split_pieces"
        work_dir.mkdir(parents=True)
        W, H = 400, 300

        # 畫背景＋左眼白＋右眼白（右眼白旁邊故意放一塊 3x3 細碎點測併入）＋3 塊花瓣＋1 塊細於 min_area 的 2x2 碎點
        bg = np.full((H, W, 4), (40, 60, 90, 255), dtype=np.uint8)
        eyes = np.zeros((H, W, 4), dtype=np.uint8)
        # 左眼白（含兩段相距 4px，用 gap=6 合併）
        eyes[90:130, 80:130] = (245, 245, 255, 255)
        eyes[95:125, 134:146] = (240, 240, 255, 255)
        # 右眼白＋一塊細碎點（20px 遠，超出 gap，但因為固定 2 件所以必須併入最近嗰件）
        eyes[90:130, 250:310] = (245, 245, 255, 255)
        eyes[142:146, 275:279] = (230, 230, 245, 255)

        petals = np.zeros((H, W, 4), dtype=np.uint8)
        petals[30:55, 40:65] = (255, 150, 180, 255)      # 花瓣 1 (625 px)
        petals[180:210, 180:210] = (255, 170, 195, 255)  # 花瓣 2 (900 px)
        petals[60:80, 330:350] = (255, 140, 175, 255)    # 花瓣 3 (400 px)
        petals[260:262, 20:22] = (255, 160, 185, 255)    # 4 px 碎點 (< min_area=40 → 警告並丟走)

        comp = Image.fromarray(bg, "RGBA")
        comp = Image.alpha_composite(comp, Image.fromarray(eyes, "RGBA"))
        comp = Image.alpha_composite(comp, Image.fromarray(petals, "RGBA"))
        comp.convert("RGB").save(work_dir / "source.png")

        out_dir = work_dir / "out"
        (out_dir / "gen").mkdir(parents=True)
        Image.fromarray(bg, "RGBA").save(out_dir / "gen/bg.png")
        Image.fromarray(eyes, "RGBA").save(out_dir / "gen/eye_white.png")
        Image.fromarray(petals, "RGBA").save(out_dir / "gen/petals.png")

        cfg = {
            "format": "split-jobs/1",
            "title": "pieces 測試",
            "source": "source.png",
            "canvas_scale": 1,
            "resolution": "2K",
            "groups": [{"name": "場景", "character": False}, {"name": "臉", "character": True}],
            "prompt": {"base": "b", "mark": "m", "rule": "r"},
            "jobs": [
                {"id": "bg", "name": "背景", "group": "場景", "box": [0, 0, 400, 300], "ratio": "4:3", "what": "bg", "order": 10, "transparent": False},
                {
                    "id": "eye_white",
                    "name": "眼白",
                    "group": "臉",
                    "box": [0, 0, 400, 300],
                    "ratio": "4:3",
                    "what": "eyes",
                    "order": 50,
                    "pieces": {"names": ["左眼白", "右眼白"], "ids": ["eye_white_l", "eye_white_r"], "min_area": 40, "gap": 6, "sort": "x"},
                    "motion": {
                        "eye_white_l": {"type": "float", "dx": 2, "dy": 0, "turns": 1},
                        "eye_white_r": {"type": "float", "dx": -2, "dy": 0, "turns": 1},
                    },
                },
                {
                    "id": "petals",
                    "name": "花瓣",
                    "group": "場景",
                    "box": [0, 0, 400, 300],
                    "ratio": "4:3",
                    "what": "petals",
                    "order": 90,
                    "pieces": {"min_area": 40, "gap": 0, "sort": "x"},
                    "motion": {"type": "fall", "dx": -40, "dy": 300, "spin": 180, "turns": 1},
                },
            ],
        }
        jobs_json = work_dir / "split_jobs.json"
        jobs_json.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        ok_plan, errs = split_job.validate_jobs_config(jobs_json)
        self.assertEqual(errs, [])

        res = split_job.run_place(jobs_json, out_dir)
        # 1 bg + 2 eyes + 3 petals = 6 層
        self.assertEqual(res["layers_count"], 6)
        # 4px 花瓣碎點必須有警告
        self.assertTrue(any("min_area" in w for w in res["warnings"]), res["warnings"])

        pdata = json.loads((out_dir / "layers.json").read_text(encoding="utf-8"))
        ids = [x["id"] for x in pdata["layers"]]
        self.assertEqual(ids, ["bg", "eye_white_l", "eye_white_r", "petals_1", "petals_2", "petals_3"])
        by_id = {x["id"]: x for x in pdata["layers"]}
        self.assertEqual(by_id["eye_white_l"]["name"], "左眼白")
        self.assertEqual(by_id["eye_white_l"]["motion"]["dx"], 2)
        self.assertEqual(by_id["eye_white_r"]["motion"]["dx"], -2)
        self.assertEqual(by_id["petals_1"]["name"], "花瓣 1")
        self.assertEqual(by_id["petals_2"]["motion"]["type"], "fall")

        # 驗證 eye_white_l + eye_white_r 疊返埋與未拆前 eyes 逐粒完全一樣！
        rebuilt_eyes = np.zeros((H, W, 4), dtype=np.uint8)
        for pid in ("eye_white_l", "eye_white_r"):
            lyr = by_id[pid]
            im = np.array(Image.open(out_dir / lyr["file"]).convert("RGBA"))
            x0, y0 = int(lyr["x"]), int(lyr["y"])
            rebuilt_eyes[y0 : y0 + im.shape[0], x0 : x0 + im.shape[1]] += im
        self.assertTrue(np.array_equal(rebuilt_eyes, eyes), "拆件疊返後與未拆前逐粒不同！")
        self.assertTrue(check_pack(out_dir)["ok"])

        # 測試少件報錯：把 eye_white 指定要拆成 3 件但實際只有 2 件（因為 gap=6）
        bad_cfg = copy.deepcopy(cfg)
        bad_cfg["jobs"][1]["pieces"] = {"names": ["A", "B", "C", "D"], "ids": ["a", "b", "c", "d"], "min_area": 40, "gap": 6}
        bad_json = work_dir / "bad_pieces.json"
        bad_json.write_text(json.dumps(bad_cfg, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            split_job.run_place(bad_json, out_dir)
        self.assertIn("只搵到", str(ctx.exception))

    def test_review_items_10_11_12_fall_phase_page_and_guide(self) -> None:
        """覆核第 10–12 點：fall 黃金比例錯開 phase、checker --page 即開即用頁面、匯入步驟.txt 範本。"""
        pack = _make_synthetic_pack(self.root / "pack_add")
        data = json.loads((pack / "layers.json").read_text(encoding="utf-8"))
        # 加入 3 塊冇寫 phase 嘅落花 + 1 塊明確寫 phase=0.25 嘅落花
        for idx, (pid, phase_v) in enumerate([("p_auto0", None), ("p_auto1", None), ("p_auto2", None), ("p_fixed", 0.25)]):
            shutil.copy2(pack / "layers/petal.png", pack / f"layers/{pid}.png")
            m = {"type": "fall", "dx": -40, "dy": 180, "spin": 180, "turns": 1}
            if phase_v is not None:
                m["phase"] = phase_v
            data["layers"].append(
                {
                    "id": pid,
                    "name": f"落花{idx}",
                    "group": "前景",
                    "file": f"layers/{pid}.png",
                    "x": 100 + idx * 10,
                    "y": 40,
                    "w": 20,
                    "h": 20,
                    "blend": "normal",
                    "hidden": False,
                    "clip": None,
                    "made": ["code"],
                    "drawings": [],
                    "motion": m,
                }
            )
        (pack / "layers.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        # 第 10 點：驗證 3 塊冇寫 phase 嘅落花初始位置皆互不相同（黃金比例錯開）
        sp_dir = self.root / "sp_add"
        build_spine_from_pack(pack, sp_dir, name="stagger", seconds=6.0)
        J = json.loads((sp_dir / "stagger.json").read_text(encoding="utf-8"))
        b_anim = J["animations"]["loop"]["bones"]
        starts = [
            (b_anim[f"落花{i}"]["translate"][0]["x"], b_anim[f"落花{i}"]["translate"][0]["y"])
            for i in range(3)
        ]
        self.assertEqual(len(set(starts)), 3, f"落花 phase 未錯開：{starts}")

        # 第 12 點：驗證匯入步驟.txt 套用範本、填入 {json} 與 {animations} 且排除 參數/ 動作
        guide_txt = (sp_dir / "匯入步驟.txt").read_text(encoding="utf-8")
        self.assertIn("stagger.json", guide_txt)
        self.assertIn("動作：loop", guide_txt)
        self.assertNotIn("{json}", guide_txt)
        self.assertNotIn("{animations}", guide_txt)

        # 用 --rig 測多動作＋排除「參數/」前綴
        J["animations"]["待機"] = {}
        J["animations"]["參數/左眼閉合"] = {}
        rig_json = self.root / "rig_multi.json"
        rig_json.write_text(json.dumps(J, ensure_ascii=False), encoding="utf-8")
        rig_out = self.root / "sp_rig_guide"
        export_spine_from_rig(rig_json, sp_dir / "images", rig_out, name="fox_demo")
        rig_guide = (rig_out / "匯入步驟.txt").read_text(encoding="utf-8")
        self.assertIn("fox_demo.json", rig_guide)
        self.assertIn("動作：loop、待機", rig_guide)
        self.assertNotIn("參數/左眼閉合", rig_guide)

        # 第 11 點：驗證 checker --page 複製頁面（不抄原 data/）且更新目標 data/project.js 與 data/drawings/ 而不刪其他檔
        fake_page = self.root / "fake_page"
        (fake_page / "data").mkdir(parents=True)
        (fake_page / "index.html").write_text("<html>checker</html>", encoding="utf-8")
        (fake_page / "app.js").write_text("// app", encoding="utf-8")
        (fake_page / "data" / "old_should_not_copy.js").write_text("OLD", encoding="utf-8")

        dst_page = self.root / "out_page"
        (dst_page / "data").mkdir(parents=True)
        (dst_page / "data" / "keep_me.txt").write_text("USER_FILE", encoding="utf-8")
        rc = wallpaper.main(["checker", str(pack), str(dst_page), "--page", str(fake_page)])
        self.assertEqual(rc, 0)
        self.assertTrue((dst_page / "index.html").is_file())
        self.assertTrue((dst_page / "app.js").is_file())
        self.assertFalse((dst_page / "data" / "old_should_not_copy.js").exists())
        self.assertTrue((dst_page / "data" / "keep_me.txt").is_file())
        self.assertTrue((dst_page / "data" / "project.js").is_file())
        self.assertTrue((dst_page / "data" / "drawings" / "body_patch.js").is_file())

    def test_review_item_14_psd2pack_drawings(self) -> None:
        """覆核第 14 點：psd2pack 補畫檔缺檔報錯與同檔不報 SameFileError。"""
        import struct
        from psd_tools.compression import encode_rle

        # 測試 14：psd2pack 補畫檔不存在時報錯；來源與目的地同檔時不報 SameFileError
        def _tag(k: bytes, d: bytes) -> bytes:
            d += b"\0" * (-len(d) % 4)
            return b"8BIM" + k + struct.pack(">I", len(d)) + d

        def _rle(p: np.ndarray) -> bytes:
            return b"\0\1" + encode_rle(np.ascontiguousarray(p).tobytes(), p.shape[1], p.shape[0], 8, 1)

        img_a = np.full((16, 16, 4), (100, 120, 200, 255), dtype=np.uint8)
        chans = [_rle(img_a[..., c]) for c in (3, 0, 1, 2)]
        u = "層".encode("utf-16-be")
        p = b"\x01a\x00\x00"
        ex = struct.pack(">II", 0, 0) + p + _tag(b"luni", struct.pack(">I", len(u) // 2) + u) + _tag(b"lyid", struct.pack(">I", 1))
        body = (
            struct.pack(">4iH", 0, 0, 16, 16, 4)
            + b"".join(struct.pack(">hI", c, len(d)) for c, d in zip((-1, 0, 1, 2), chans))
            + b"8BIMnorm"
            + struct.pack(">BBBBI", 255, 0, 8, 0, len(ex))
            + ex
        )
        n_bytes = 2 + len(body) + sum(len(x) for x in chans)
        pad = -n_bytes % 4
        psd_p = self.root / "mini14.psd"
        with psd_p.open("wb") as fo:
            fo.write(b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, 16, 16, 8, 3))
            fo.write(struct.pack(">II", 0, 0))
            fo.write(struct.pack(">IIh", 4 + n_bytes + pad + 4, n_bytes + pad, 1) + body)
            for d in chans:
                fo.write(d)
            fo.write(b"\0" * pad + struct.pack(">I", 0) + b"\0\0" + bytes(16 * 16 * 3))

        # 14a：缺補畫檔必報 FileNotFoundError
        bad_meta = self.root / "meta_missing_d.json"
        bad_meta.write_text(
            json.dumps({"drawings": [{"id": "d1", "title": "補畫1", "file": "no_such.nibl", "layers": ["a"], "box": [0, 0, 16, 16]}]}),
            encoding="utf-8",
        )
        with self.assertRaises(FileNotFoundError):
            psd2pack(psd_p, self.root / "pack14_bad", canvas=(16, 16), ppu=1, meta_path=bad_meta)

        # 14b：來源與目的地為同一檔案時不應報 SameFileError
        same_pack = self.root / "pack14_same"
        (same_pack / "drawings").mkdir(parents=True)
        nibl_file = same_pack / "drawings" / "face.nibl"
        nibl_file.write_bytes(b"NIBL-SAME-FILE")
        same_meta = same_pack / "meta.json"
        same_meta.write_text(
            json.dumps({"drawings": [{"id": "face", "title": "素面", "file": "drawings/face.nibl", "layers": ["a"], "box": [0, 0, 16, 16]}]}),
            encoding="utf-8",
        )
        psd2pack(psd_p, same_pack, canvas=(16, 16), ppu=1, meta_path=same_meta)
        self.assertEqual(nibl_file.read_bytes(), b"NIBL-SAME-FILE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
