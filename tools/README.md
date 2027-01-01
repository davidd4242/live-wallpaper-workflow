# 动态壁纸后端工具（`wallpaper.py`）

Python 工具组，负责将分层 PSD／图层包转换为检查台数据、Spine 4.3 通用项目文件夹、Zipzi 项目文件、循环视频与衔接检查。

## 环境需求

1. **主程序 Python（3.9+）**：需要 `numpy`、`Pillow`、`opencv-python`、`scipy`、`psd-tools`。
   运行方式：
   ```bash
   python3 -W ignore wallpaper.py <子命令> [选项]
   ```
2. **Zipzi 独立 Python 3.14（仅 `zipzi`、`movie`、`all`、`zipzi_live.py`、`zipzi_mcp.py` 需要）**：
   通过 `--zipzi-python <路径>` 或环境变量 `ZIPZI_PYTHON` 指定，主程序会使用 `python -I` 子进程调用。
   若尚未创建 Zipzi 环境：
   ```bash
   uv venv --python 3.14 /path/to/zipzi_env
   uv pip install --python /path/to/zipzi_env/bin/python "zipzi[inspection]==0.10.0a1" zipzi-native==0.10.0a1
   export ZIPZI_PYTHON=/path/to/zipzi_env/bin/python
   ```
3. **视频解码（`check-loop`）**：使用 `PATH` 中的 `ffmpeg`。
4. **生图来源（仅 `split` 流程中间步骤需要）**：`split generate` 可以使用 UPdream（需安装 `updream` 0.2.0 或以上）、TapNow 或兼容 OpenAI 的 API，在 `studio` 的“生图设置”中登录和选择。也可以用任意支持透明背景的生图工具生成 `<WORKDIR>/gen/<id>.png`（或 `.webp`），再由 `split place` 对位成图层包。

除了 `studio` 的登录与查询，以及 `split generate`，其他命令都不联网。`studio` 只用标准库，不需要安装第 1 项的依赖。

## 模块结构

- `wallpaper.py`：主 CLI 入口（含 `split` 转发与其余子命令）
- `split_job.py`：第一步“拆分”工具（`plan`、`prepare`、`generate`、`place`）
- `studio_server.py`：`studio`，本机页面与生图设置接口
- `gen_settings.py`：生图设置、登录凭证与三个来源的连接
- `gen_run.py`：`split generate` 的提交、等待、续跑与保存
- `pack_tools.py`：`psd2pack`、`check-pack`、`parts`、`checker`
- `spine_tools.py`：`spine`（自动建立骨架 + `--rig` 整理、网格绕向与骨骼顺序规范化）
- `spine_check.py`：`check-spine`（8 项骨架与动作验证）
- `zipzi_bridge.py` + `_zipzi_worker.py`：`zipzi`、`movie`、`check-loop`
- `zipzi_core.py`：连接打开中的 Zipzi Editor，读取、修改、采样和渲染
- `zipzi_live.py`：“骨架预览”网页的本机服务
- `zipzi_mcp.py`：供 Claude Code 等 MCP 客户端使用的 stdio 服务器
- `test_wallpaper.py`：基于小型合成图层包运行的自动化测试
- `test_generation.py`：生图设置与生成的自动化测试，只用假服务，不联网
- `test_zipzi_live.py`：骨架预览与 MCP 的自动化测试，只用临时文件，不连接打开中的编辑器

## 子命令用法

### `studio`：在本机打开检查台和生图设置
```bash
python3 tools/wallpaper.py studio [检查台文件夹] [--port 47700] [--no-open]
```
- 只有这台电脑能打开，按 Ctrl-C 结束。端口被占用时会往后找，实际地址显示在终端。
- 设置存在 `~/.live-wallpaper/config.json`，不含密钥。TapNow 登录凭证和自定义 API Key 存在同一文件夹的 `credentials.json`，没有加密，只有当前用户可以读取，不要分享或提交到仓库。
- UPdream 的 Key 直接交给 `updream` 命令行保存，登录后这台电脑的 `updream` 都会使用这个账号。
- 自定义 API 的 Key 只用于保存它时的主机，换了主机要重新填写。

### 0. `split`（转发至 `split_job.py`）：拆分裁图与对位成图层包
```bash
# 检查 split_jobs.json 格式并列出部件表与预计生成张数
python3 -W ignore wallpaper.py split plan jobs.json [--no-source]

# 按 resolution 裁出白底输入图、红色标记图与完整提示词至 <WORKDIR>/in/
python3 -W ignore wallpaper.py split prepare jobs.json --out WORKDIR [--only id,...]

# 按生图设置逐件生成，结果保存为 <WORKDIR>/gen/<id>.png（或 .webp）。不加 --yes 只列出内容，不上传也不生成
python3 -W ignore wallpaper.py split generate jobs.json --out WORKDIR [--only id,...] \
  [--provider updream|tapnow|api] [--model M] [--resolution 2K] [--yes] [--force] [--resubmit]

# ECC 对位、还原原图可见像素、输出 layer-pack/1 图层包与 compare.png
python3 -W ignore wallpaper.py split place jobs.json --out WORKDIR
```
- `prepare` 完成时会列出每个部件的输入裁图、提示词路径与目标保存文件名。
- `generate` 一件失败就停止，不会继续扣费。已有结果的会跳过，`--force` 才会重做，旧图移到 `gen/old/`。
- 提交记录存在 `gen/.tasks.json`。中断或断网后重新运行同一条命令：UPdream 和 TapNow 用同一个编号继续，不会重复扣费；自定义 API 没有这种编号，没收到确认时会停下来，先到平台核对，确认没有生成后再加 `--resubmit`。
- 需要透明背景而结果没有时，会存成 `gen/<id>.opaque.png`。去背后另存为 `gen/<id>.png`，`place` 才会使用。TapNow 的结果都属于这种情况。
- `place` 不会从原图还原前面图层边缘附近的像素（约 1 个坐标单位宽），改用生成图的颜色，避免部件移动时露出淡淡的边线。要把整套图层一起对位；只有一件时，遮住它的头发等会被当成它的一部分。
- `place` 会比较每件露出来的部分与原图。角度、位置明显不对的会警告并标为“与原图不吻合”，不贴回原图像素，只用生成图；露出太少的无法判断，不会警告。分数只能找出明显的错误，仍要看 `compare.png`。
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

## 微调骨架

以下两个程序都连接打开中的 Zipzi Editor，要用 Zipzi 环境的 Python 运行。

### `zipzi_live.py`：骨架预览
```bash
$ZIPZI_PYTHON -I tools/zipzi_live.py [页面文件夹] [--port 47720] [--no-open]
```
- 只有这台电脑能打开，按 Ctrl-C 结束。端口被占用时会往后找，实际地址显示在终端。
- 数值直接写入 Zipzi 里打开的文件，每次修改是一个撤销步骤。Zipzi 或 MCP 做了其他修改时，页面会自动更新。

### `zipzi_mcp.py`：MCP 服务器
在仓库文件夹运行一次，加入 Claude Code，然后开一个新对话：
```bash
claude mcp add zipzi -- "$ZIPZI_PYTHON" -I "$PWD/tools/zipzi_mcp.py"
```
移除：`claude mcp remove zipzi`。设置里是绝对路径，移动文件夹后要重新加入。

| 工具 | 用途 |
| --- | --- |
| `zipzi_status` | 打开的文件、版本号、有没有未保存的修改 |
| `zipzi_motions` | 动作列表 |
| `zipzi_constraints`、`zipzi_bones` | 读取约束和骨骼的数值，可按名称筛选 |
| `zipzi_edit` | 批量修改，可用 `set`、`scale`、`add`；有一项无效就全部不改 |
| `zipzi_undo`、`zipzi_redo` | 撤销、重做一步 |
| `zipzi_measure` | 量出骨骼末端的摆动范围 |
| `zipzi_render` | 输出某一时刻的 PNG |
| `zipzi_save_as` | 另存为新文件，目标已存在时拒绝。之后编辑器打开的是新文件 |

修改、撤销、重做和另存都要带上最近读到的 `version`。文件在这之后改过就返回 `STALE`，不会写入。

## 运行自动化测试
```bash
python3 -W ignore test_wallpaper.py
python3 -W ignore test_generation.py
$ZIPZI_PYTHON -I test_zipzi_live.py
```
