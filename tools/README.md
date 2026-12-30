# 动态壁纸后端工具（`wallpaper.py`）

离线 Python 工具组，负责将分层 PSD／图层包转换为检查台数据、Spine 4.3 通用项目文件夹、Zipzi 项目文件、循环视频与衔接检查。

## 环境需求

1. **主程序 Python（3.9+）**：需要 `numpy`、`Pillow`、`opencv-python`、`scipy`、`psd-tools`。
   运行方式：
   ```bash
   python3 -W ignore wallpaper.py <子命令> [选项]
   ```
2. **Zipzi 独立 Python（仅 `zipzi`、`movie`、`all` 需要）**：
   通过 `--zipzi-python <路径>` 或环境变量 `ZIPZI_PYTHON` 指定，主程序会使用 `python -I` 子进程调用。
   若尚未创建 Zipzi 环境：
   ```bash
   uv venv /path/to/zipzi_env
   uv pip install --python /path/to/zipzi_env/bin/python zipzi==0.10.0a1
   export ZIPZI_PYTHON=/path/to/zipzi_env/bin/python
   ```
3. **视频解码（`check-loop`）**：使用 `PATH` 中的 `ffmpeg`。
4. **生图工具（仅 `split` 流程中间步骤需要）**：本工具组完全离线、不含内置生图界面；`split prepare` 产出裁图与提示词后，可用任意支持透明背景的生图工具生成 `<WORKDIR>/gen/<id>.png`（或 `.webp`），再由 `split place` 对位成图层包。

## 模块结构

- `wallpaper.py`：主 CLI 入口（含 `split` 转发与全部 10 个子命令）
- `split_job.py`：第一步“拆分”工具（`plan`、`prepare`、`place`）
- `pack_tools.py`：`psd2pack`、`check-pack`、`parts`、`checker`
- `spine_tools.py`：`spine`（自动建立骨架 + `--rig` 整理、网格绕向与骨骼顺序规范化）
- `spine_check.py`：`check-spine`（8 项骨架与动作验证）
- `zipzi_bridge.py` + `_zipzi_worker.py`：`zipzi`、`movie`、`check-loop`
- `test_wallpaper.py`：基于小型合成图层包运行的自动化测试

## 子命令用法

### 0. `split`（转发至 `split_job.py`）：拆分裁图与对位成图层包
```bash
# 检查 split_jobs.json 格式并列出部件表与预计生成张数
python3 -W ignore wallpaper.py split plan jobs.json [--no-source]

# 按 resolution 裁出白底输入图、红色标记图与完整提示词至 <WORKDIR>/in/
python3 -W ignore wallpaper.py split prepare jobs.json --out WORKDIR [--only id,...]

# （外部步骤）使用任意生图工具根据 <WORKDIR>/in/ 生成透明背景部件，结果保存为 <WORKDIR>/gen/<id>.png（或 .webp）

# ECC 对位、还原原图可见像素、输出 layer-pack/1 图层包与 compare.png
python3 -W ignore wallpaper.py split place jobs.json --out WORKDIR
```
- `prepare` 完成时会列出每个部件的输入裁图、提示词路径与目标保存文件名。
- `place` 支持 `.png` 与 `.webp`，以及尺寸与裁图不同但比例相符的结果图；若有缺文件会一次性列出所有缺失项并以退出码 `1` 停止；透明部件若完全不含透明像素会输出警告。

### 1. `psd2pack`：PSD 转图层包
```bash
python3 -W ignore wallpaper.py psd2pack IN.psd PACK \
  --canvas 2000x1125 --ppu 2 [--meta meta.json] [--original ref.png]
```
- 读取 PSD 全部图层（Pascal 名称作为英文 `id`、`luni` 作为中文 `name`、最近一层文件夹作为 `group`、混合模式、隐藏、剪贴以及由底到顶顺序）。
- 缩放全程在预乘 Alpha 空间进行并对齐目标像素网格，避免白边黑边与半像素偏移。
- 若未传入 `--original`，会自动提取 PSD 内置合成图保存为无损 `original.webp`。

### 2. `check-pack`：检查图层包
```bash
python3 -W ignore wallpaper.py check-pack PACK [--reference ref.png] [--diff-out diff.png]
```
- 检查项目：文件齐全、`id` 不重复、`clip` 目标存在且位于下方、图片像素与 `w/h` 一致、完全透明图层（警告）、远离主体的零星噪点（仅报告不自动删除）、叠合还原与 `original`/`--reference` 误差（平均差、p99，另存差异图）。
- 有错误时退出码为 `1`，仅有警告时退出码为 `0`。

### 3. `parts`：输出部件清单
```bash
python3 -W ignore wallpaper.py parts PACK OUT.md
```
- 按文件夹列出中文名、ID、制作方式、混合模式、剪贴目标、默认隐藏，同时生成同名 UTF-8 BOM `.csv`。

### 4. `checker`：输出检查台数据文件或即开即用页面
```bash
python3 -W ignore wallpaper.py checker PACK OUTDIR [--quality 90] [--page 检查台文件夹]
```
- 不加 `--page`：生成 `OUTDIR/project.js`（`window.SPLIT_PROJECT={...}`，包含 `visible`／`motion`）与 `OUTDIR/drawings/<id>.js`。
- 加上 `--page`：将页面文件夹复制到 `OUTDIR`（不复制原 `data/`），并将 `project.js` 与 `drawings/` 写入 `OUTDIR/data/`，双击 `OUTDIR/index.html` 即可离线查看。

### 5. `spine`：生成或整理 Spine 4.3 通用文件夹
```bash
# 由图层包自动建立骨架
python3 -W ignore wallpaper.py spine PACK OUTDIR [--name wallpaper] [--seconds 30]

# 整理手工骨架（不改动任何数值）
python3 -W ignore wallpaper.py spine OUTDIR --rig RIG.json --images DIR [--name wallpaper]
```
- 产出 `OUTDIR/<name>.json`、`OUTDIR/images/`、`OUTDIR/导入步骤.txt`（全部文件名与路径均为纯 ASCII，导入说明除外）。
- 剪贴层自动提取底层 Alpha 轮廓并简化（`<= 40` 点、颜色 alpha `00`、`end` 指向最后一个被剪贴插槽）。
- 支持五种 `motion`（未填写视为 `still`），`turns` 须为正整数：
  - `rotate`：`{"type":"rotate","pivot":[x,y],"swing":6,"turns":2,"phase":0}`
  - `chain`：`{"type":"chain","root":[x0,y0],"tip":[x1,y1],"segments":4,"swing":10,"turns":2,"phase":0}`（加权网格 `<= 6x16`、相邻两骨骼线性权重、越近尾部摆幅越大且相位越滞后）
  - `float`：`{"type":"float","dx":12,"dy":8,"turns":1,"phase":0}`
  - `breathe`：`{"type":"breathe","pivot":[x,y],"sx":0.02,"sy":0.03,"turns":2,"phase":0}`
  - `fall`：`{"type":"fall","dx":-200,"dy":1125,"spin":360,"turns":2}`（保证飞出画面外才跳回画面外起点，绝不突然出现或消失）

### 6. `check-spine`：检查 Spine 4.3 文件夹
```bash
python3 -W ignore wallpaper.py check-spine FOLDER
```
- 检查父骨骼先于子骨骼、全部引用存在、图片存在且尺寸一致、权重总和 = 1、同一网格骨骼顺序一致、无科学记数法数字（如 `e-05`）、循环动作首尾关键帧相同、文件名全 ASCII。

### 7. `zipzi`：导入 Zipzi 并重新打开核对
```bash
python3 -W ignore wallpaper.py zipzi FOLDER OUT.zipzi [--force] [--zipzi-python PATH]
```
- 若骨架含 `type=slider` 约束，会复制到临时文件移除该约束后导入（不修改原文件），并列出已移除的约束名称。
- 导入并保存后会关闭再重新打开核对动作与网格数量，并打印全部警告。输出文件若已存在默认拒绝覆盖，除非加上 `--force`。

### 8. `movie`：由 `.zipzi` 渲染输出循环 MP4
```bash
python3 -W ignore wallpaper.py movie IN.zipzi 动作名 OUT.mp4 \
  [--size 3840x2160 --fps 30 --seconds 30 --roi x0,y0,x1,y1] [--force]
```
- 物理先预热一整圈，再录制第二圈；未指定 `--roi` 时自动根据项目画布／网格范围计算。

### 9. `check-loop`：检查 MP4 尾→头无缝衔接
```bash
python3 -W ignore wallpaper.py check-loop OUT.mp4
```
- 比较尾→头差异与相邻帧中位数／p99（含全画面与 40×40 局部区块），衔接失败时退出码为 `1`。

### 10. `all`：一键串联流程
```bash
python3 -W ignore wallpaper.py all PACK OUTDIR [--name wallpaper] [--seconds 30] [--page 检查台文件夹] [--force]
```
- 依次运行 `check-pack` → `checker`（默认取 `tools/` 旁的 `检查台/` 输出即开即用的 `<OUTDIR>/检查台/`）→ `spine` → `check-spine` → `zipzi`，任何一步失败立即中止。

## 运行自动化测试
```bash
python3 -W ignore test_wallpaper.py
```
