#!/usr/bin/env python3
"""动态壁纸后端工具：分层图 → 图层包 → 检查台 → Spine 4.3 → Zipzi → 视频与衔接检查。

用法：python3 -W ignore wallpaper.py <子命令> [选项]
子命令：studio, split, psd2pack, check-pack, parts, checker, spine, check-spine, zipzi, movie, check-loop, all
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# 使脚本无论从哪个工作目录运行都能导入同目录模块
_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

# studio 只用标准库，要在载入 numpy 等依赖之前分派，没有安装它们也能打开设置
if __name__ == "__main__" and sys.argv[1:2] == ["studio"]:
    from studio_server import main as _studio_main

    raise SystemExit(_studio_main(sys.argv[2:]))

from pack_tools import check_pack, export_checker, export_parts, parse_size, psd2pack
from spine_check import check_spine
from spine_tools import build_spine_from_pack, export_spine_from_rig
from zipzi_bridge import check_loop, import_to_zipzi, render_movie


def _parse_roi(text: str) -> Tuple[float, float, float, float]:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4:
        raise ValueError(f"--roi 格式错误：“{text}”，请使用 x0,y0,x1,y1，例如 -2000,0,2000,2250。")
    x0, y0, x1, y1 = (float(p) for p in parts)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"--roi 范围无效：x1 必须大于 x0 且 y1 必须大于 y0（当前为 {text}）。")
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
        f"  图层：{res['layers_count']} 层｜文件夹：{res['groups_count']} 个｜"
        f"隐藏：{res['hidden_count']} 层｜剪贴：{res['clipped_count']} 层"
    )
    print(f"  混合模式统计：{res['blend_counts']}")
    print(f"  原图／合成参考：{res['original'] or '无'}")
    for w in res["warnings"]:
        print(f"  [警告] {w}")
    return 0


def _cmd_check_pack(args: argparse.Namespace) -> int:
    res = check_pack(
        pack_dir=Path(args.pack),
        reference_path=Path(args.reference) if args.reference else None,
        diff_out=Path(args.diff_out) if args.diff_out else None,
    )
    print(f"[check-pack] 检查图层包：{args.pack}")
    if "layers_count" in res:
        print(f"  图层数：{res['layers_count']}｜ppu：{res['ppu']:g}")
    if res["diff"]:
        d = res["diff"]
        print(
            f"  叠合还原误差（对照 {d['reference']}）："
            f"平均差 {d['mean']:.4f}/255、p99 {d['p99']:.2f}/255、最大 {d['max']:.1f}/255"
        )
        print(f"  差异图已保存：{d['diff_image']}")
    for w in res["warnings"]:
        print(f"  [警告] {w}")
    for e in res["errors"]:
        print(f"  [错误] {e}", file=sys.stderr)
    if res["ok"]:
        print(f"  结论：通过（{len(res['warnings'])} 项警告）。")
        return 0
    print(f"  结论：失败（{len(res['errors'])} 项错误、{len(res['warnings'])} 项警告）。", file=sys.stderr)
    return 1


def _cmd_parts(args: argparse.Namespace) -> int:
    res = export_parts(Path(args.pack), Path(args.out_md))
    print(f"[parts] 完成（共 {res['layers_count']} 层）：")
    print(f"  Markdown：{res['md']}")
    print(f"  CSV (UTF-8 BOM)：{res['csv']}")
    return 0


def _cmd_checker(args: argparse.Namespace) -> int:
    page_dir = Path(args.page) if args.page else None
    res = export_checker(Path(args.pack), Path(args.outdir), webp_quality=args.quality, page_dir=page_dir)
    mb = res["bytes"] / (1024.0 * 1024.0)
    print(f"[checker] 完成：{res['project_js']}（{mb:.2f} MB）")
    if res.get("page_dir"):
        print(f"  即开即用页面：{Path(res['page_dir']) / 'index.html'}")
    print(f"  图层：{res['layers_count']} 层｜补画：{res['drawings_count']} 份")
    return 0


def _cmd_spine(args: argparse.Namespace) -> int:
    if args.rig:
        if not args.images:
            raise ValueError("使用 --rig 时必须同时指定 --images <图片文件夹>。")
        res = export_spine_from_rig(
            rig_json=Path(args.rig),
            images_dir=Path(args.images),
            out_dir=Path(args.outdir),
            name=args.name,
        )
        print(f"[spine] 整理手工骨架完成：{res['json']}")
        print(
            f"  骨骼：{res['bones']}｜插槽：{res['slots']}｜动作：{res['animations']}｜"
            f"调整骨骼顺序网格：{res['reordered_meshes']}｜绕向修正：{res['wind_stats']}"
        )
    else:
        res = build_spine_from_pack(
            pack_dir=Path(args.pack),
            out_dir=Path(args.outdir),
            name=args.name,
            seconds=args.seconds,
        )
        print(f"[spine] 由图层包创建 Spine 项目完成：{res['json']}")
        print(
            f"  骨骼：{res['bones']}｜插槽：{res['slots']}｜剪贴遮罩：{res['clips']}｜"
            f"循环秒数：{res['seconds']}s｜动作分布：{res['motions']}"
        )
    return 0


def _cmd_check_spine(args: argparse.Namespace) -> int:
    res = check_spine(Path(args.folder))
    print(f"[check-spine] 检查 Spine 项目：{res.get('json', args.folder)}")
    st = res.get("stats") or {}
    if st:
        print(
            f"  骨骼：{st['bones']}｜插槽：{st['slots']}｜网格：{st['meshes']}（加权 {st['weighted_meshes']}）｜"
            f"剪贴：{st['clippings']}｜约束：{st['constraints']}｜动作：{st['animations']}（已检查循环 {st['checked_loop_animations']}）"
        )
    for w in res["warnings"]:
        print(f"  [警告] {w}")
    for e in res["errors"]:
        print(f"  [错误] {e}", file=sys.stderr)
    if res["ok"]:
        print(f"  结论：通过（{len(res['warnings'])} 项警告）。")
        return 0
    print(f"  结论：失败（{len(res['errors'])} 项错误、{len(res['warnings'])} 项警告）。", file=sys.stderr)
    return 1


def _cmd_zipzi(args: argparse.Namespace) -> int:
    res = import_to_zipzi(
        folder_or_json=Path(args.folder),
        out_zipzi=Path(args.out_zipzi),
        force=args.force,
        zipzi_python=args.zipzi_python,
    )
    print(f"[zipzi] 来源骨架：{res.get('source_json')}")
    removed = res.get("removed_sliders") or []
    if removed:
        print(f"  已在临时副本中移除 {len(removed)} 条 slider 约束（原文件未改动）：{', '.join(removed)}")
    else:
        print("  无 slider 约束需移除。")

    if not res.get("ok"):
        print(f"  [错误] {res.get('error', '导入或重新打开核对失败')}", file=sys.stderr)
        return 1

    counts = res.get("counts") or {}
    rcounts = res.get("reopened_counts") or {}
    mb = res.get("size_bytes", 0) / (1024.0 * 1024.0)
    print(f"  输出：{res['out_zipzi']}（{mb:.2f} MB，耗时 {res.get('elapsed_sec')}s）")
    print(
        f"  导入统计：网格 {counts.get('mesh', 0)}、资源 {counts.get('asset', 0)}、"
        f"动作 {counts.get('motion', 0)}（重新打开核对：{rcounts.get('motion', 0)} 条动作、{rcounts.get('mesh', 0)} 个网格）"
    )
    warnings = res.get("warnings") or []
    diagnostics = res.get("diagnostics") or []
    if warnings:
        print(f"  警告（{len(warnings)} 项）：")
        for w in warnings:
            print(f"    - {w}")
    else:
        print("  警告：无。")
    if diagnostics:
        print(f"  诊断信息（{len(diagnostics)} 项）：")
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
        print(f"[movie] 错误：{res.get('error', '渲染失败')}", file=sys.stderr)
        return 1

    mb = res["size_bytes"] / (1024.0 * 1024.0)
    print(f"[movie] 渲染完成：{res['out_mp4']}（{mb:.2f} MB，耗时 {res['elapsed_sec']}s）")
    print(
        f"  动作：{res['clip']}｜{res['width']}x{res['height']} @ {res['fps']}fps｜"
        f"时长：{res['seconds']}s（含一圈物理预热）"
    )
    print(f"  ROI：{res['roi']}（来源：{res['roi_source']}）")
    for issue in res.get("plan_issues") or []:
        print(f"  [规划提示] {issue}")
    return 0


def _cmd_check_loop(args: argparse.Namespace) -> int:
    res = check_loop(Path(args.mp4))
    print(f"[check-loop] 检查循环视频：{res['file']}（共 {res['frames']} 帧）")
    print(
        f"  全画面相邻帧差：中位数 {res['median']:.2f}、p99 {res['p99']:.2f}、"
        f"内部最大 {res['max_interior']:.2f} (@第{res['max_interior_at']}帧)｜"
        f"尾→头衔接差 {res['seam']:.2f}"
    )
    print(
        f"  局部 40x40 跳变：中位数 {res['patch_median']:.1f}、p99 {res['patch_p99']:.1f}｜"
        f"尾→头衔接 {res['patch_seam']:.1f}｜前 6 高：{res['top_patches']}"
    )
    if res["ok"]:
        print("  结论：通过，首尾衔接平顺无明显跳变。")
        return 0
    for reason in res["reasons"]:
        print(f"  [失败原因] {reason}", file=sys.stderr)
    print("  结论：失败，首尾衔接不连续。", file=sys.stderr)
    return 1


def _cmd_all(args: argparse.Namespace) -> int:
    pack = Path(args.pack)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    print("=== 步骤 1/5：check-pack ===")
    cp = check_pack(pack, diff_out=outdir / "check_diff.png")
    if cp["diff"]:
        d = cp["diff"]
        print(f"  叠合误差：平均 {d['mean']:.4f}/255、p99 {d['p99']:.2f}/255")
    for w in cp["warnings"]:
        print(f"  [警告] {w}")
    for e in cp["errors"]:
        print(f"  [错误] {e}", file=sys.stderr)
    if not cp["ok"]:
        print("[all] 在 check-pack 步骤失败，已中止。", file=sys.stderr)
        return 1

    print("=== 步骤 2/5：checker ===")
    page_dir = Path(args.page) if args.page else (_TOOLS_DIR.parent / "检查台")
    if not page_dir.is_dir():
        print(
            f"[all] 找不到检查台页面文件夹：{page_dir}（请确认 tools/ 旁的 检查台/ 是否存在，或使用 --page 指定）。",
            file=sys.stderr,
        )
        return 1
    chk_dir = outdir / "检查台"
    chk = export_checker(pack, chk_dir, page_dir=page_dir)
    print(f"  已输出即开即用页面：{chk_dir / 'index.html'}（数据：{chk['project_js']}，{chk['layers_count']} 层）")

    print("=== 步骤 3/5：spine ===")
    spine_dir = outdir / "spine"
    if args.rig:
        if not args.images:
            raise ValueError("使用 --rig 时必须同时指定 --images。")
        sp = export_spine_from_rig(Path(args.rig), Path(args.images), spine_dir, name=args.name)
    else:
        sp = build_spine_from_pack(pack, spine_dir, name=args.name, seconds=args.seconds)
    print(f"  已输出：{sp['json']}")

    print("=== 步骤 4/5：check-spine ===")
    cs = check_spine(spine_dir)
    for w in cs["warnings"]:
        print(f"  [警告] {w}")
    for e in cs["errors"]:
        print(f"  [错误] {e}", file=sys.stderr)
    if not cs["ok"]:
        print("[all] 在 check-spine 步骤失败，已中止。", file=sys.stderr)
        return 1

    print("=== 步骤 5/5：zipzi ===")
    out_zipzi = outdir / f"{args.name}.zipzi"
    zp = import_to_zipzi(
        spine_dir,
        out_zipzi,
        force=args.force,
        zipzi_python=args.zipzi_python,
    )
    if not zp.get("ok"):
        print(f"  [错误] {zp.get('error', 'Zipzi 导入失败')}", file=sys.stderr)
        print("[all] 在 zipzi 步骤失败，已中止。", file=sys.stderr)
        return 1
    counts = zp.get("counts") or {}
    print(
        f"  已输出：{zp['out_zipzi']}（网格 {counts.get('mesh', 0)}、动作 {counts.get('motion', 0)}、"
        f"警告 {len(zp.get('warnings') or [])}）"
    )
    print("[all] 全部 5 个步骤通过！")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wallpaper.py",
        description="动态壁纸后端工具：分层图 → 图层包 → 检查台 → Spine 4.3 → Zipzi → 视频检查",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 0. split（转发至 split_job.py）
    p0 = sub.add_parser("split", help="转发至 split_job.py（plan / prepare / generate / place）")
    p0.add_argument("split_args", nargs=argparse.REMAINDER, help="传递给 split_job.py 的参数")

    # 本机服务（在 main 中提前分派，这里只为列入帮助）
    sub.add_parser("studio", help="在本机打开检查台，可以使用生图设置", add_help=False)

    # 1. psd2pack
    p1 = sub.add_parser("psd2pack", help="将 PSD 转换为 layer-pack/1 图层包")
    p1.add_argument("in_psd", help="输入 PSD 文件路径")
    p1.add_argument("pack", help="输出图层包文件夹")
    p1.add_argument("--canvas", default="2000x1125", help="画布单位尺寸（默认 2000x1125）")
    p1.add_argument("--ppu", type=float, default=2.0, help="每画布单位对应像素数（默认 2）")
    p1.add_argument("--meta", default=None, help="补充信息 meta.json 路径")
    p1.add_argument("--original", default=None, help="指定原图／参考图路径（默认取 PSD 内置合成图）")
    p1.set_defaults(func=_cmd_psd2pack)

    # 2. check-pack
    p2 = sub.add_parser("check-pack", help="检查图层包完整度、噪点与叠合还原误差")
    p2.add_argument("pack", help="图层包文件夹")
    p2.add_argument("--reference", default=None, help="另行指定对照参考图路径")
    p2.add_argument("--diff-out", default=None, help="差异图输出路径（默认保存于 PACK/check_diff.png）")
    p2.set_defaults(func=_cmd_check_pack)

    # 3. parts
    p3 = sub.add_parser("parts", help="导出部件清单 Markdown 与同名 UTF-8 BOM CSV")
    p3.add_argument("pack", help="图层包文件夹")
    p3.add_argument("out_md", help="输出 .md 路径（同步生成同名 .csv）")
    p3.set_defaults(func=_cmd_parts)

    # 4. checker
    p4 = sub.add_parser("checker", help="生成检查台用 project.js 与 drawings/<id>.js（加 --page 可输出即开即用页面）")
    p4.add_argument("pack", help="图层包文件夹")
    p4.add_argument("outdir", help="输出文件夹")
    p4.add_argument("--quality", type=int, default=90, help="WebP 压缩质量（默认 90）")
    p4.add_argument("--page", default=None, help="检查台页面文件夹；指定时会复制页面（不含原 data/）并将数据写入 data/")
    p4.set_defaults(func=_cmd_checker)

    # 5. spine
    p5 = sub.add_parser("spine", help="由图层包自动建立骨架或整理 --rig 成为 Spine 4.3 通用文件夹")
    p5.add_argument("pack", nargs="?", default=None, help="图层包文件夹（使用 --rig 时可省略或传入 -）")
    p5.add_argument("outdir", help="输出 Spine 项目文件夹")
    p5.add_argument("--name", default="wallpaper", help="输出 JSON 纯 ASCII 文件名（不含扩展名，默认 wallpaper）")
    p5.add_argument("--seconds", type=float, default=30.0, help="循环动作秒数（默认 30）")
    p5.add_argument("--rig", default=None, help="使用现有手工骨架 JSON")
    p5.add_argument("--images", default=None, help="配合 --rig 使用的图片文件夹")
    p5.set_defaults(func=_cmd_spine)

    # 6. check-spine
    p6 = sub.add_parser("check-spine", help="检查 Spine 4.3 项目文件夹")
    p6.add_argument("folder", help="Spine 项目文件夹或 JSON 文件")
    p6.set_defaults(func=_cmd_check_spine)

    # 7. zipzi
    p7 = sub.add_parser("zipzi", help="将 Spine 项目导入 Zipzi、保存并重新打开核对")
    p7.add_argument("folder", help="Spine 项目文件夹或 JSON 文件")
    p7.add_argument("out_zipzi", help="输出 .zipzi 文件路径")
    p7.add_argument("--force", action="store_true", help="若输出文件已存在则允许覆盖")
    p7.add_argument("--zipzi-python", default=None, help="Zipzi 独立环境 Python 路径（默认读取 ZIPZI_PYTHON）")
    p7.set_defaults(func=_cmd_zipzi)

    # 8. movie
    p8 = sub.add_parser("movie", help="从 .zipzi 渲染输出循环 MP4（含一圈物理预热）")
    p8.add_argument("in_zipzi", help="输入 .zipzi 文件路径")
    p8.add_argument("clip", help="动作名称")
    p8.add_argument("out_mp4", help="输出 MP4 文件路径")
    p8.add_argument("--size", default="3840x2160", help="输出分辨率（默认 3840x2160）")
    p8.add_argument("--fps", type=int, default=30, help="帧率（默认 30）")
    p8.add_argument("--seconds", type=float, default=None, help="录制秒数（默认采用该动作时长，否则为 30）")
    p8.add_argument("--roi", default=None, help="裁切范围 x0,y0,x1,y1（默认由项目画布计算）")
    p8.add_argument("--force", action="store_true", help="若输出文件已存在则允许覆盖")
    p8.add_argument("--zipzi-python", default=None, help="Zipzi 独立环境 Python 路径（默认读取 ZIPZI_PYTHON）")
    p8.set_defaults(func=_cmd_movie)

    # 9. check-loop
    p9 = sub.add_parser("check-loop", help="检查循环 MP4 的尾→头衔接是否平顺")
    p9.add_argument("mp4", help="输入 MP4 文件路径")
    p9.set_defaults(func=_cmd_check_loop)

    # 10. all
    p10 = sub.add_parser("all", help="串联运行 check-pack → checker → spine → check-spine → zipzi")
    p10.add_argument("pack", help="图层包文件夹")
    p10.add_argument("outdir", help="总输出文件夹")
    p10.add_argument("--name", default="wallpaper", help="Spine 与 .zipzi 文件名（默认 wallpaper）")
    p10.add_argument("--seconds", type=float, default=30.0, help="循环动作秒数（默认 30）")
    p10.add_argument("--rig", default=None, help="使用现有手工骨架 JSON")
    p10.add_argument("--images", default=None, help="配合 --rig 使用的图片文件夹")
    p10.add_argument("--force", action="store_true", help="允许覆盖已有 .zipzi")
    p10.add_argument("--page", default=None, help="检查台页面文件夹（默认使用 tools/ 旁的 检查台/）")
    p10.add_argument("--zipzi-python", default=None, help="Zipzi 独立环境 Python 路径（默认读取 ZIPZI_PYTHON）")
    p10.set_defaults(func=_cmd_all)

    return parser


def _normalize_argv(argv: Optional[List[str]]) -> List[str]:
    """支持 --roi 后面直接接负数坐标（如 --roi -2000,0,2000,2250），避免 argparse 误判为选项。"""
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
    if norm_argv and norm_argv[0] == "studio":
        import studio_server

        return int(studio_server.main(norm_argv[1:]))

    parser = build_parser()
    # 针对 `spine --rig ... --images ... OUTDIR`（省略 PACK 位置参数）作友好处理
    args = parser.parse_args(norm_argv)
    if args.command == "spine" and not args.rig and not args.pack:
        parser.error("spine 在未指定 --rig 时必须提供 PACK 图层包路径。")
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
