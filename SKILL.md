---
name: live-wallpaper-workflow
description: 将一张动漫插画拆成可动图层，修补被遮住的部分，在检查台逐层核对，再输出 Spine 通用文件夹和可在 Zipzi 打开的 .zipzi，做成 Live2D 风格动态壁纸。用户要求“拆分图层”“做动态壁纸”“立绘拆分”“导出 Spine”“用 Zipzi 打开”，或要对另一张图重复同一套流程时使用。
---

# 动态壁纸工作流

一张插画 → 拆分图层 → 修补 → 检查 → Spine 文件夹和 `.zipzi` → 循环视频。

| 步骤 | 工具 | 输出 | 详细做法 |
| --- | --- | --- | --- |
| 1 拆分 | UPdream、TapNow 或自己的 API，也可以用其他支持参考图和透明背景的生图工具 | 图层包 `pack/`、`部件清单.md` | [01-split.md](references/01-split.md) |
| 2 修补 | Nibelle（SVG，GPU 渲染） | 改好的图层、`.nibl` 画稿 | [02-nibelle.md](references/02-nibelle.md) |
| 3 检查 | 检查台 `index.html` | 用户确认 | [03-check.md](references/03-check.md) |
| 4 动态 | Spine、Zipzi | `spine/`、`.zipzi`、MP4 | [04-motion.md](references/04-motion.md) |

开始前先读 [pitfalls.md](references/pitfalls.md)。其中每一条都是实际发生过的错误。

## 开始之前

1. 看原图，列出部件表：会动的部件各一层，被遮住的部分要补画完整。表的写法见第 1 步。
2. 把部件表和预计生成张数给用户看。用户同意才开始生成。
3. 请用户打开“生图设置”，选好来源、登录和模型。运行 `python3 tools/wallpaper.py studio`，再点击页面右上角的设置按钮。登录和 Key 都由用户自己填写。
4. 为这张图开一个新文件夹，不要改动 `example_fox/`。那是完整示例，格式不清楚时对照它。

用户已有分层 PSD 时，跳过第 1 步：

```bash
python3 -W ignore tools/wallpaper.py psd2pack 图.psd 新图/pack --canvas 2000x1125 --ppu 2 --meta 新图/meta.json --original 原图.png
```

## 主要指令

在本文件夹运行。全部子命令见 [tools/README.md](tools/README.md)。

```bash
# 第 1 步：检查部件表、裁图、写好每件的提示词
python3 -W ignore tools/wallpaper.py split plan 新图/split_jobs.json
python3 -W ignore tools/wallpaper.py split prepare 新图/split_jobs.json --out 新图/pack

# 列出要生成的件、来源、模型和预估费用。不加 --yes 不会生成，也不会扣费
python3 -W ignore tools/wallpaper.py split generate 新图/split_jobs.json --out 新图/pack
# 用户看过张数和费用并同意之后，才加 --yes。结果存成 新图/pack/gen/<id>.png
python3 -W ignore tools/wallpaper.py split generate 新图/split_jobs.json --out 新图/pack --yes

# 对位、还原原图像素、组成图层包
python3 -W ignore tools/wallpaper.py split place 新图/split_jobs.json --out 新图/pack

# 部件清单和检查台
python3 -W ignore tools/wallpaper.py parts 新图/pack 新图/部件清单.md
python3 -W ignore tools/wallpaper.py checker 新图/pack 新图/检查台 --page 检查台

# 用户确认拆分之后，一次完成检查台、Spine 文件夹、检查和 .zipzi
export ZIPZI_PYTHON=<Zipzi 环境的 python>
python3 -W ignore tools/wallpaper.py all 新图/pack 新图/成品 --name <英文名> --seconds 30

# 导出视频，再检查首尾是否衔接
python3 -W ignore tools/wallpaper.py movie 新图/成品/<英文名>.zipzi loop 新图/成品/loop.mp4 --size 3840x2160
python3 -W ignore tools/wallpaper.py check-loop 新图/成品/loop.mp4

# 微调骨架：用户先在 Zipzi Editor 打开文件，再打开网页自己调
$ZIPZI_PYTHON -I tools/zipzi_live.py
```

有 `zipzi_*` 工具（来自 `tools/zipzi_mcp.py`）时，可以直接修改 Zipzi 里打开的文件，做法见 [04-motion.md](references/04-motion.md) 的“微调骨架”。没有时，征得用户同意后再接入，命令见 [tools/README.md](tools/README.md)。

## 每一步的完成标准

- **拆分**：`check-pack` 没有错误；叠合结果与原图一致；每层单独看都没有杂色、缺口和残缺的边缘。
- **修补**：修补处的线条粗细、锐利程度与周围一致；原图中可见的像素没有改变。
- **检查**：用户看过检查台并确认。没有确认就不要开始第 4 步。
- **动态**：`check-spine` 没有错误；`.zipzi` 重开后动作齐全；`check-loop` 通过；亲自打开视频查看，动作幅度最大的几帧没有露出空白。

## 不可以做的事

- 没有用户同意，不要开始生成。生成中断或网络出错时，原样重新运行同一条命令，不要改参数再提交，以免重复扣费。
- 不要读取、显示或存放任何密钥，也不要请用户把 Key 发到对话里。`~/.updream/cli.json` 和 `~/.live-wallpaper/credentials.json` 都不要打开。
- 不要覆盖用户的文件和正在打开的项目，尤其是 `.spine`、`.zipzi`、`.psd`。修改后另存为新文件名。
- 不要用模糊或羽化掩盖接缝。线条要保持锐利。
