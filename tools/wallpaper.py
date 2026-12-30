#!/usr/bin/env python3
"""動態壁紙後端工具：分層圖 → 圖層包 → 檢查台 → Spine 4.3 → Zipzi → 影片與接駁檢查。

用法：python3 -W ignore wallpaper.py <子命令> [選項]
子命令：split, psd2pack, check-pack, parts, checker, spine, check-spine, zipzi, movie, check-loop, all
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# 讓腳本無論從哪個工作目錄執行都能匯入同目錄模組
_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from pack_tools import check_pack, export_checker, export_parts, parse_size, psd2pack
from spine_check import check_spine
from spine_tools import build_spine_from_pack, export_spine_from_rig
from zipzi_bridge import check_loop, import_to_zipzi, render_movie


def _parse_roi(text: str) -> Tuple[float, float, float, float]:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4:
        raise ValueError(f"--roi 格式錯誤：「{text}」，請使用 x0,y0,x1,y1，例如 -2000,0,2000,2250。")
    x0, y0, x1, y1 = (float(p) for p in parts)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"--roi 範圍無效：x1 必須大於 x0 且 y1 必須大於 y0（目前為 {text}）。")
    return x0, y0, x1, y1


def _cmd_psd2pack(args: argparse.Namespace) -> int:
    canvas = parse_size(args.canvas)
    res = psd2pack(
        psd_path=Path(args.in_psd),
        pack_dir=Path(args.pack),
        canvas=canvas,
        ppu=args.ppu,
        meta_path=Path(args.meta) if args.meta else None,
        original_path=Path(args.original) if args.original else None,
    )
    print(f"[psd2pack] 完成：{res['pack_dir']}")
    print(
        f"  圖層：{res['layers_count']} 層｜資料夾：{res['groups_count']} 個｜"
        f"隱藏：{res['hidden_count']} 層｜剪貼：{res['clipped_count']} 層"
    )
    print(f"  混合模式統計：{res['blend_counts']}")
    print(f"  原圖／合成參考：{res['original'] or '無'}")
    for w in res["warnings"]:
        print(f"  [警告] {w}")
    return 0


def _cmd_check_pack(args: argparse.Namespace) -> int:
    res = check_pack(
        pack_dir=Path(args.pack),
        reference_path=Path(args.reference) if args.reference else None,
        diff_out=Path(args.diff_out) if args.diff_out else None,
    )
    print(f"[check-pack] 檢查圖層包：{args.pack}")
    if "layers_count" in res:
        print(f"  圖層數：{res['layers_count']}｜ppu：{res['ppu']:g}")
    if res["diff"]:
        d = res["diff"]
        print(
            f"  疊合還原誤差（對照 {d['reference']}）："
            f"平均差 {d['mean']:.4f}/255、p99 {d['p99']:.2f}/255、最大 {d['max']:.1f}/255"
        )
        print(f"  差異圖已儲存：{d['diff_image']}")
    for w in res["warnings"]:
        print(f"  [警告] {w}")
    for e in res["errors"]:
        print(f"  [錯誤] {e}", file=sys.stderr)
    if res["ok"]:
        print(f"  結論：通過（{len(res['warnings'])} 項警告）。")
        return 0
    print(f"  結論：失敗（{len(res['errors'])} 項錯誤、{len(res['warnings'])} 項警告）。", file=sys.stderr)
    return 1


def _cmd_parts(args: argparse.Namespace) -> int:
    res = export_parts(Path(args.pack), Path(args.out_md))
    print(f"[parts] 完成（共 {res['layers_count']} 層）：")
    print(f"  Markdown：{res['md']}")
    print(f"  CSV (UTF-8 BOM)：{res['csv']}")
    return 0


def _cmd_checker(args: argparse.Namespace) -> int:
    page_dir = Path(args.page) if args.page else None
    res = export_checker(Path(args.pack), Path(args.outdir), webp_quality=args.quality, page_dir=page_dir)
    mb = res["bytes"] / (1024.0 * 1024.0)
    print(f"[checker] 完成：{res['project_js']}（{mb:.2f} MB）")
    if res.get("page_dir"):
        print(f"  即開即用頁面：{Path(res['page_dir']) / 'index.html'}")
    print(f"  圖層：{res['layers_count']} 層｜補畫：{res['drawings_count']} 份")
    return 0


def _cmd_spine(args: argparse.Namespace) -> int:
    if args.rig:
        if not args.images:
            raise ValueError("使用 --rig 時必須同時指定 --images <圖片資料夾>。")
        res = export_spine_from_rig(
            rig_json=Path(args.rig),
            images_dir=Path(args.images),
            out_dir=Path(args.outdir),
            name=args.name,
        )
        print(f"[spine] 整理人手骨架完成：{res['json']}")
        print(
            f"  骨頭：{res['bones']}｜插槽：{res['slots']}｜動作：{res['animations']}｜"
            f"調整骨序網格：{res['reordered_meshes']}｜繞向修正：{res['wind_stats']}"
        )
    else:
        res = build_spine_from_pack(
            pack_dir=Path(args.pack),
            out_dir=Path(args.outdir),
            name=args.name,
            seconds=args.seconds,
        )
        print(f"[spine] 由圖層包建立 Spine 專案完成：{res['json']}")
        print(
            f"  骨頭：{res['bones']}｜插槽：{res['slots']}｜剪貼遮罩：{res['clips']}｜"
            f"循環秒數：{res['seconds']}s｜動作分布：{res['motions']}"
        )
    return 0


def _cmd_check_spine(args: argparse.Namespace) -> int:
    res = check_spine(Path(args.folder))
    print(f"[check-spine] 檢查 Spine 專案：{res.get('json', args.folder)}")
    st = res.get("stats") or {}
    if st:
        print(
            f"  骨頭：{st['bones']}｜插槽：{st['slots']}｜網格：{st['meshes']}（加權 {st['weighted_meshes']}）｜"
            f"剪貼：{st['clippings']}｜約束：{st['constraints']}｜動作：{st['animations']}（已查循環 {st['checked_loop_animations']}）"
        )
    for w in res["warnings"]:
        print(f"  [警告] {w}")
    for e in res["errors"]:
        print(f"  [錯誤] {e}", file=sys.stderr)
    if res["ok"]:
        print(f"  結論：通過（{len(res['warnings'])} 項警告）。")
        return 0
    print(f"  結論：失敗（{len(res['errors'])} 項錯誤、{len(res['warnings'])} 項警告）。", file=sys.stderr)
    return 1


def _cmd_zipzi(args: argparse.Namespace) -> int:
    res = import_to_zipzi(
        folder_or_json=Path(args.folder),
        out_zipzi=Path(args.out_zipzi),
        force=args.force,
        zipzi_python=args.zipzi_python,
    )
    print(f"[zipzi] 來源骨架：{res.get('source_json')}")
    removed = res.get("removed_sliders") or []
    if removed:
        print(f"  已於暫存副本去除 {len(removed)} 條 slider 約束（原檔未改動）：{', '.join(removed)}")
    else:
        print("  無 slider 約束需去除。")

    if not res.get("ok"):
        print(f"  [錯誤] {res.get('error', '匯入或重開核對失敗')}", file=sys.stderr)
        return 1

    counts = res.get("counts") or {}
    rcounts = res.get("reopened_counts") or {}
    mb = res.get("size_bytes", 0) / (1024.0 * 1024.0)
    print(f"  輸出：{res['out_zipzi']}（{mb:.2f} MB，耗時 {res.get('elapsed_sec')}s）")
    print(
        f"  匯入統計：網格 {counts.get('mesh', 0)}、資源 {counts.get('asset', 0)}、"
        f"動作 {counts.get('motion', 0)}（重開核對：{rcounts.get('motion', 0)} 條動作、{rcounts.get('mesh', 0)} 個網格）"
    )
    warnings = res.get("warnings") or []
    diagnostics = res.get("diagnostics") or []
    if warnings:
        print(f"  警告（{len(warnings)} 項）：")
        for w in warnings:
            print(f"    - {w}")
    else:
        print("  警告：無。")
    if diagnostics:
        print(f"  診斷訊息（{len(diagnostics)} 項）：")
        for d in diagnostics:
            print(f"    - {d}")
    return 0


def _cmd_movie(args: argparse.Namespace) -> int:
    size = parse_size(args.size)
    roi = _parse_roi(args.roi) if args.roi else None
    res = render_movie(
        in_zipzi=Path(args.in_zipzi),
        clip_name=args.clip,
        out_mp4=Path(args.out_mp4),
        size=size,
        fps=args.fps,
        seconds=args.seconds,
        roi=roi,
        force=args.force,
        zipzi_python=args.zipzi_python,
    )
    if not res.get("ok"):
        print(f"[movie] 錯誤：{res.get('error', '算圖失敗')}", file=sys.stderr)
        return 1

    mb = res["size_bytes"] / (1024.0 * 1024.0)
    print(f"[movie] 算圖完成：{res['out_mp4']}（{mb:.2f} MB，耗時 {res['elapsed_sec']}s）")
    print(
        f"  動作：{res['clip']}｜{res['width']}x{res['height']} @ {res['fps']}fps｜"
        f"長度：{res['seconds']}s（含一圈物理預熱）"
    )
    print(f"  ROI：{res['roi']}（來源：{res['roi_source']}）")
    for issue in res.get("plan_issues") or []:
        print(f"  [規劃提示] {issue}")
    return 0


def _cmd_check_loop(args: argparse.Namespace) -> int:
    res = check_loop(Path(args.mp4))
    print(f"[check-loop] 檢查循環影片：{res['file']}（共 {res['frames']} 格）")
    print(
        f"  全畫面鄰格差：中位數 {res['median']:.2f}、p99 {res['p99']:.2f}、"
        f"內部最大 {res['max_interior']:.2f} (@第{res['max_interior_at']}格)｜"
        f"尾→頭接駁差 {res['seam']:.2f}"
    )
    print(
        f"  局部 40x40 跳變：中位數 {res['patch_median']:.1f}、p99 {res['patch_p99']:.1f}｜"
        f"尾→頭接駁 {res['patch_seam']:.1f}｜前 6 高：{res['top_patches']}"
    )
    if res["ok"]:
        print("  結論：通過，頭尾接駁平順無明顯跳變。")
        return 0
    for reason in res["reasons"]:
        print(f"  [失敗原因] {reason}", file=sys.stderr)
    print("  結論：失敗，頭尾接駁不連續。", file=sys.stderr)
    return 1


def _cmd_all(args: argparse.Namespace) -> int:
    pack = Path(args.pack)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    print("=== 步驟 1/5：check-pack ===")
    cp = check_pack(pack, diff_out=outdir / "check_diff.png")
    if cp["diff"]:
        d = cp["diff"]
        print(f"  疊合誤差：平均 {d['mean']:.4f}/255、p99 {d['p99']:.2f}/255")
    for w in cp["warnings"]:
        print(f"  [警告] {w}")
    for e in cp["errors"]:
        print(f"  [錯誤] {e}", file=sys.stderr)
    if not cp["ok"]:
        print("[all] 在 check-pack 步驟失敗，已中止。", file=sys.stderr)
        return 1

    print("=== 步驟 2/5：checker ===")
    page_dir = Path(args.page) if args.page else (_TOOLS_DIR.parent / "檢查台")
    if not page_dir.is_dir():
        print(
            f"[all] 找不到檢查台頁面資料夾：{page_dir}（請確認 tools/ 隔籬嘅 檢查台/ 是否存在，或用 --page 指定）。",
            file=sys.stderr,
        )
        return 1
    chk_dir = outdir / "檢查台"
    chk = export_checker(pack, chk_dir, page_dir=page_dir)
    print(f"  已輸出即開即用頁面：{chk_dir / 'index.html'}（資料：{chk['project_js']}，{chk['layers_count']} 層）")

    print("=== 步驟 3/5：spine ===")
    spine_dir = outdir / "spine"
    if args.rig:
        if not args.images:
            raise ValueError("使用 --rig 時必須同時指定 --images。")
        sp = export_spine_from_rig(Path(args.rig), Path(args.images), spine_dir, name=args.name)
    else:
        sp = build_spine_from_pack(pack, spine_dir, name=args.name, seconds=args.seconds)
    print(f"  已輸出：{sp['json']}")

    print("=== 步驟 4/5：check-spine ===")
    cs = check_spine(spine_dir)
    for w in cs["warnings"]:
        print(f"  [警告] {w}")
    for e in cs["errors"]:
        print(f"  [錯誤] {e}", file=sys.stderr)
    if not cs["ok"]:
        print("[all] 在 check-spine 步驟失敗，已中止。", file=sys.stderr)
        return 1

    print("=== 步驟 5/5：zipzi ===")
    out_zipzi = outdir / f"{args.name}.zipzi"
    zp = import_to_zipzi(
        spine_dir,
        out_zipzi,
        force=args.force,
        zipzi_python=args.zipzi_python,
    )
    if not zp.get("ok"):
        print(f"  [錯誤] {zp.get('error', 'Zipzi 匯入失敗')}", file=sys.stderr)
        print("[all] 在 zipzi 步驟失敗，已中止。", file=sys.stderr)
        return 1
    counts = zp.get("counts") or {}
    print(
        f"  已輸出：{zp['out_zipzi']}（網格 {counts.get('mesh', 0)}、動作 {counts.get('motion', 0)}、"
        f"警告 {len(zp.get('warnings') or [])}）"
    )
    print("[all] 全部 5 個步驟通過！")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wallpaper.py",
        description="動態壁紙後端工具：分層圖 → 圖層包 → 檢查台 → Spine 4.3 → Zipzi → 影片檢查",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 0. split（轉交 split_job.py）
    p0 = sub.add_parser("split", help="轉交 split_job.py（plan / prepare / place）")
    p0.add_argument("split_args", nargs=argparse.REMAINDER, help="傳遞給 split_job.py 的參數")

    # 1. psd2pack
    p1 = sub.add_parser("psd2pack", help="將 PSD 轉成 layer-pack/1 圖層包")
    p1.add_argument("in_psd", help="輸入 PSD 檔案路徑")
    p1.add_argument("pack", help="輸出圖層包資料夾")
    p1.add_argument("--canvas", default="2000x1125", help="畫布單位尺寸（預設 2000x1125）")
    p1.add_argument("--ppu", type=float, default=2.0, help="每畫布單位對應像素數（預設 2）")
    p1.add_argument("--meta", default=None, help="補充資訊 meta.json 路徑")
    p1.add_argument("--original", default=None, help="指定原圖／參考圖路徑（預設取 PSD 內置合成圖）")
    p1.set_defaults(func=_cmd_psd2pack)

    # 2. check-pack
    p2 = sub.add_parser("check-pack", help="檢查圖層包完整度、雜點與疊合還原誤差")
    p2.add_argument("pack", help="圖層包資料夾")
    p2.add_argument("--reference", default=None, help="另行指定對照參考圖路徑")
    p2.add_argument("--diff-out", default=None, help="差異圖輸出路徑（預設存於 PACK/check_diff.png）")
    p2.set_defaults(func=_cmd_check_pack)

    # 3. parts
    p3 = sub.add_parser("parts", help="匯出部件清單 Markdown 與同名 UTF-8 BOM CSV")
    p3.add_argument("pack", help="圖層包資料夾")
    p3.add_argument("out_md", help="輸出 .md 路徑（同步產生同名 .csv）")
    p3.set_defaults(func=_cmd_parts)

    # 4. checker
    p4 = sub.add_parser("checker", help="產生檢查台用 project.js 與 drawings/<id>.js（加 --page 可輸出即開即用頁面）")
    p4.add_argument("pack", help="圖層包資料夾")
    p4.add_argument("outdir", help="輸出資料夾")
    p4.add_argument("--quality", type=int, default=90, help="WebP 壓縮品質（預設 90）")
    p4.add_argument("--page", default=None, help="檢查台頁面資料夾；指定時會複製頁面（不含原本 data/）並將資料寫入 data/")
    p4.set_defaults(func=_cmd_checker)

    # 5. spine
    p5 = sub.add_parser("spine", help="由圖層包自動起骨或整理 --rig 成為 Spine 4.3 通用資料夾")
    p5.add_argument("pack", nargs="?", default=None, help="圖層包資料夾（使用 --rig 時可省略或傳 -）")
    p5.add_argument("outdir", help="輸出 Spine 專案資料夾")
    p5.add_argument("--name", default="wallpaper", help="輸出 JSON 純 ASCII 檔名（不含副檔名，預設 wallpaper）")
    p5.add_argument("--seconds", type=float, default=30.0, help="循環動作秒數（預設 30）")
    p5.add_argument("--rig", default=None, help="使用現有人手骨架 JSON")
    p5.add_argument("--images", default=None, help="搭配 --rig 使用的圖片資料夾")
    p5.set_defaults(func=_cmd_spine)

    # 6. check-spine
    p6 = sub.add_parser("check-spine", help="檢查 Spine 4.3 專案資料夾")
    p6.add_argument("folder", help="Spine 專案資料夾或 JSON 檔案")
    p6.set_defaults(func=_cmd_check_spine)

    # 7. zipzi
    p7 = sub.add_parser("zipzi", help="將 Spine 專案匯入 Zipzi、存檔並重開核對")
    p7.add_argument("folder", help="Spine 專案資料夾或 JSON 檔案")
    p7.add_argument("out_zipzi", help="輸出 .zipzi 檔案路徑")
    p7.add_argument("--force", action="store_true", help="若輸出檔已存在允許覆蓋")
    p7.add_argument("--zipzi-python", default=None, help="Zipzi 獨立環境 Python 路徑（預設讀 ZIPZI_PYTHON）")
    p7.set_defaults(func=_cmd_zipzi)

    # 8. movie
    p8 = sub.add_parser("movie", help="從 .zipzi 算圖輸出循環 MP4（含一圈物理預熱）")
    p8.add_argument("in_zipzi", help="輸入 .zipzi 檔案路徑")
    p8.add_argument("clip", help="動作名稱")
    p8.add_argument("out_mp4", help="輸出 MP4 檔案路徑")
    p8.add_argument("--size", default="3840x2160", help="輸出解析度（預設 3840x2160）")
    p8.add_argument("--fps", type=int, default=30, help="影格率（預設 30）")
    p8.add_argument("--seconds", type=float, default=None, help="錄製秒數（預設採用該動作時長，否則 30）")
    p8.add_argument("--roi", default=None, help="裁切範圍 x0,y0,x1,y1（預設由專案畫布計）")
    p8.add_argument("--force", action="store_true", help="若輸出檔已存在允許覆蓋")
    p8.add_argument("--zipzi-python", default=None, help="Zipzi 獨立環境 Python 路徑（預設讀 ZIPZI_PYTHON）")
    p8.set_defaults(func=_cmd_movie)

    # 9. check-loop
    p9 = sub.add_parser("check-loop", help="檢查循環 MP4 的尾→頭接駁是否平順")
    p9.add_argument("mp4", help="輸入 MP4 檔案路徑")
    p9.set_defaults(func=_cmd_check_loop)

    # 10. all
    p10 = sub.add_parser("all", help="串接執行 check-pack → checker → spine → check-spine → zipzi")
    p10.add_argument("pack", help="圖層包資料夾")
    p10.add_argument("outdir", help="總輸出資料夾")
    p10.add_argument("--name", default="wallpaper", help="Spine 與 .zipzi 檔名（預設 wallpaper）")
    p10.add_argument("--seconds", type=float, default=30.0, help="循環動作秒數（預設 30）")
    p10.add_argument("--rig", default=None, help="使用現有人手骨架 JSON")
    p10.add_argument("--images", default=None, help="搭配 --rig 使用的圖片資料夾")
    p10.add_argument("--force", action="store_true", help="允許覆蓋既有 .zipzi")
    p10.add_argument("--page", default=None, help="檢查台頁面資料夾（預設使用 tools/ 旁的 檢查台/）")
    p10.add_argument("--zipzi-python", default=None, help="Zipzi 獨立環境 Python 路徑（預設讀 ZIPZI_PYTHON）")
    p10.set_defaults(func=_cmd_all)

    return parser


def _normalize_argv(argv: Optional[List[str]]) -> List[str]:
    """支援 --roi 後面直接接負數座標（如 --roi -2000,0,2000,2250），避免 argparse 誤判為旗標。"""
    raw = list(sys.argv[1:] if argv is None else argv)
    out: List[str] = []
    i = 0
    while i < len(raw):
        if raw[i] == "--roi" and i + 1 < len(raw):
            out.append(f"--roi={raw[i + 1]}")
            i += 2
        else:
            out.append(raw[i])
            i += 1
    return out


def main(argv: Optional[List[str]] = None) -> int:
    norm_argv = _normalize_argv(argv)
    if norm_argv and norm_argv[0] == "split":
        import split_job

        return int(split_job.main(norm_argv[1:]))

    parser = build_parser()
    # 針對 `spine --rig ... --images ... OUTDIR`（省略 PACK 位置參數）作友善處理
    args = parser.parse_args(norm_argv)
    if args.command == "spine" and not args.rig and not args.pack:
        parser.error("spine 在未指定 --rig 時必須提供 PACK 圖層包路徑。")
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"[錯誤] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
