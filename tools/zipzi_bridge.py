"""Zipzi 导入、视频渲染与循环衔接检查（zipzi、movie、check-loop）。

所有 Zipzi 操作均通过 subprocess 以 `python -I` 调用独立 Zipzi Python，
不写死任何本机路径；视频衔接检查调用 PATH 内的 ffmpeg。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from spine_check import resolve_spine_json
from spine_tools import format_spine_json


WORKER_SCRIPT = Path(__file__).resolve().parent / "_zipzi_worker.py"
MARKER = "__ZIPZI_RESULT__="


def resolve_zipzi_python(cli_path: Optional[str] = None) -> Path:
    """从 --zipzi-python 或环境变量 ZIPZI_PYTHON 获取 Zipzi Python 可执行文件路径。"""
    raw = cli_path or os.environ.get("ZIPZI_PYTHON")
    if not raw:
        raise RuntimeError(
            "未设置 Zipzi Python 路径！请通过 --zipzi-python <路径> 或环境变量 ZIPZI_PYTHON 指定。\n"
            "若尚未安装 Zipzi 独立环境，请按以下步骤创建（需要 Python 3.14）：\n"
            "  uv venv --python 3.14 <环境目录>\n"
            "  uv pip install --python <环境目录>/bin/python \"zipzi[inspection]==0.10.0a1\" zipzi-native==0.10.0a1\n"
            "完成后设置：export ZIPZI_PYTHON=<环境目录>/bin/python"
        )
    exe = Path(raw)
    if not exe.is_file():
        raise FileNotFoundError(
            f"找不到指定的 Zipzi Python 可执行文件：{exe}\n"
            "请确认 --zipzi-python / ZIPZI_PYTHON 路径是否正确，或按 tools/README.md 的“环境需求”重新安装。"
        )
    return exe


def _call_worker(zipzi_py: Path, action: str, args: Sequence[str]) -> Dict[str, Any]:
    cmd = [str(zipzi_py), "-I", str(WORKER_SCRIPT), action, *args]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    result: Optional[Dict[str, Any]] = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            result = json.loads(line[len(MARKER) :])
    if result is None:
        err_msg = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return {"ok": False, "error": f"Zipzi worker 运行失败：{err_msg}"}
    if proc.returncode != 0 and result.get("ok", True):
        result["ok"] = False
    return result


def import_to_zipzi(
    folder_or_json: Path,
    out_zipzi: Path,
    force: bool = False,
    zipzi_python: Optional[str] = None,
) -> Dict[str, Any]:
    """将 Spine 项目导入 Zipzi、保存并重新打开核对动作数量。

    若原文件含 type=slider 约束，会在临时目录复制一份并移除 slider 约束后再导入（不修改原文件）。
    """
    if out_zipzi.exists() and not force:
        raise FileExistsError(
            f"输出文件已存在，拒绝覆盖：{out_zipzi}（若确定要覆盖，请加上 --force）。"
        )

    zipzi_py = resolve_zipzi_python(zipzi_python)
    folder, json_path = resolve_spine_json(folder_or_json)

    raw_text = json_path.read_text(encoding="utf-8")
    data = json.loads(raw_text)

    constraints = data.get("constraints") or []
    removed_sliders = [
        str(c.get("name", "<unnamed>"))
        for c in constraints
        if isinstance(c, dict) and c.get("type") == "slider"
    ]

    with tempfile.TemporaryDirectory(prefix="zipzi_import_") as tmp_str:
        tmp_dir = Path(tmp_str)
        if removed_sliders:
            cleaned = dict(data)
            cleaned["constraints"] = [
                c for c in constraints if not (isinstance(c, dict) and c.get("type") == "slider")
            ]
            # Zipzi 会拒绝指向项目外的符号链接，因此将图片目录复制到临时项目内（不改动原文件）
            images_rel = str((data.get("skeleton") or {}).get("images") or "./images/")
            src_images = (folder / images_rel).resolve()
            if src_images.is_dir():
                shutil.copytree(
                    src_images,
                    tmp_dir / "images",
                    ignore=shutil.ignore_patterns(".*"),
                )
                cleaned["skeleton"] = dict(data.get("skeleton") or {})
                cleaned["skeleton"]["images"] = "./images/"
            import_json = tmp_dir / json_path.name
            with import_json.open("w", encoding="utf-8", newline="\n") as jf:
                jf.write(format_spine_json(cleaned))
        else:
            import_json = json_path

        worker_args = [str(import_json), str(out_zipzi)]
        if force:
            worker_args.append("--force")
        res = _call_worker(zipzi_py, "import_spine", worker_args)

    res["source_json"] = str(json_path)
    res["removed_sliders"] = removed_sliders
    return res


def render_movie(
    in_zipzi: Path,
    clip_name: str,
    out_mp4: Path,
    size: Tuple[int, int] = (3840, 2160),
    fps: int = 30,
    seconds: Optional[float] = None,
    roi: Optional[Tuple[float, float, float, float]] = None,
    force: bool = False,
    zipzi_python: Optional[str] = None,
) -> Dict[str, Any]:
    """从 .zipzi 渲染输出 MP4（物理先预热一圈再录制第二圈）。"""
    if not in_zipzi.is_file():
        raise FileNotFoundError(f"找不到输入 .zipzi 文件：{in_zipzi}")
    if out_mp4.exists() and not force:
        raise FileExistsError(
            f"输出视频已存在，拒绝覆盖：{out_mp4}（若确定要覆盖，请加上 --force）。"
        )
    if fps <= 0:
        raise ValueError(f"--fps 必须大于 0，当前为 {fps}。")

    zipzi_py = resolve_zipzi_python(zipzi_python)
    payload = {
        "in_zipzi": str(in_zipzi.resolve()),
        "clip": clip_name,
        "out_mp4": str(out_mp4.resolve()),
        "width": int(size[0]),
        "height": int(size[1]),
        "fps": int(fps),
        "seconds": float(seconds) if seconds is not None else None,
        "roi": list(roi) if roi is not None else None,
    }
    return _call_worker(zipzi_py, "render_movie", [json.dumps(payload, ensure_ascii=False)])


def _decode_mp4_rgb(mp4_path: Path, width: int = 640, height: int = 360) -> np.ndarray:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("在 PATH 中找不到 ffmpeg，无法运行 check-loop 检查。")

    attempts = [
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-hwaccel",
            "videotoolbox",
            "-i",
            str(mp4_path),
            "-vf",
            f"scale={width}:{height}:flags=area",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-i",
            str(mp4_path),
            "-vf",
            f"scale={width}:{height}:flags=area",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
    ]

    last_err = ""
    frame_bytes = width * height * 3
    for cmd in attempts:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        raw = proc.stdout
        if proc.returncode == 0 and len(raw) >= frame_bytes * 2 and len(raw) % frame_bytes == 0:
            return np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width, 3).astype(np.int16)
        last_err = proc.stderr.decode("utf-8", errors="ignore").strip()

    raise RuntimeError(f"ffmpeg 无法解码视频 {mp4_path}：{last_err or '帧数不足'}")


def check_loop(mp4_path: Path) -> Dict[str, Any]:
    """按 ref/seam.py 算法检查视频尾→头衔接是否无缝。"""
    if not mp4_path.is_file():
        raise FileNotFoundError(f"找不到视频文件：{mp4_path}")

    w, h = 640, 360
    frames = _decode_mp4_rgb(mp4_path, width=w, height=h)
    n = len(frames)
    if n < 3:
        raise ValueError(f"视频帧数太少（仅 {n} 帧），无法评估循环衔接。")

    # 计算相邻帧全画面平均差（最后一项 d[-1] 为尾→头衔接差）
    diffs = np.array([np.abs(frames[(i + 1) % n] - frames[i]).mean() for i in range(n)], dtype=np.float64)

    # 计算 40x40 局部区块最大跳变（捕捉单个小花瓣／物体突然弹跳）
    def worst_patch(f1: np.ndarray, f2: np.ndarray) -> Tuple[float, Tuple[int, int]]:
        grid = np.abs(f1 - f2).mean(axis=2).reshape(9, 40, 16, 40).mean(axis=(1, 3))
        val = float(grid.max())
        pos = tuple(int(z) for z in np.unravel_index(int(grid.argmax()), grid.shape))
        return val, pos

    patch_info = [worst_patch(frames[(i + 1) % n], frames[i]) for i in range(n)]
    patch_vals = np.array([x[0] for x in patch_info], dtype=np.float64)
    top_idx = np.argsort(-patch_vals)[:6]

    interior_d = diffs[:-1]
    interior_p = patch_vals[:-1]

    med_d = float(np.median(interior_d))
    p99_d = float(np.percentile(interior_d, 99))
    max_d = float(interior_d.max())
    max_d_at = int(interior_d.argmax())
    seam_d = float(diffs[-1])

    med_p = float(np.median(interior_p))
    p99_p = float(np.percentile(interior_p, 99))
    seam_p = float(patch_vals[-1])

    # 判定阈值：尾→头全画面或局部 40x40 区块跳变显著高于相邻帧 p99 与中位数则判为衔接失败
    whole_fail = seam_d > max(p99_d * 2.0, med_d * 3.0 + 0.5) and seam_d > 0.5
    patch_fail = seam_p > max(p99_p * 2.0, med_p * 3.0 + 2.0) and seam_p > 3.0
    ok = not (whole_fail or patch_fail)

    reasons: List[str] = []
    if whole_fail:
        reasons.append(f"全画面尾→头差异 {seam_d:.2f} 远高于相邻帧中位数 {med_d:.2f}／p99 {p99_d:.2f}")
    if patch_fail:
        reasons.append(f"局部 40x40 区块尾→头跳变 {seam_p:.1f} 远高于相邻帧中位数 {med_p:.1f}／p99 {p99_p:.1f}")

    return {
        "ok": ok,
        "file": str(mp4_path),
        "frames": n,
        "median": med_d,
        "p99": p99_d,
        "max_interior": max_d,
        "max_interior_at": max_d_at,
        "seam": seam_d,
        "patch_median": med_p,
        "patch_p99": p99_p,
        "patch_seam": seam_p,
        "top_patches": [
            (int(i), round(float(patch_vals[i]), 1), patch_info[i][1])
            for i in top_idx
        ],
        "reasons": reasons,
    }
