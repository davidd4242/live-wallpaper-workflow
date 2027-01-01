# 动态壁纸工作流

**简体中文** | [繁體中文](README.zh-Hant.md) | [English](README.en.md)

将一张动漫插画拆分成可以活动的图层，补画被遮住的部分，逐层检查，再输出 Spine 文件夹、Zipzi 项目和首尾相接的循环视频。

![狐耳角色的 30 秒循环动态壁纸](docs/images/wallpaper.webp)

上面的动态壁纸由一张静态插画制作而成。它的图层包、骨架、Zipzi 项目和画稿都在 [`example_fox/`](example_fox)，可以直接打开查看。

| 图层 | 骨骼 | 动作 | 补画画稿 | 循环 |
| --- | --- | --- | --- | --- |
| 141 层，分 9 个文件夹 | 307 根，另有 62 个物理约束 | 16 个 | 7 份 `.nibl` | 30 秒，首尾相接 |

## 目录

- [流程](#流程)
- [第 1 步：拆分](#第-1-步拆分)
- [第 2 步：修补](#第-2-步修补)
- [第 3 步：检查](#第-3-步检查)
- [第 4 步：动态](#第-4-步动态)
- [快速开始](#快速开始)
- [处理自己的图片](#处理自己的图片)
- [在 Zipzi 里微调骨架](#在-zipzi-里微调骨架)
- [命令一览](#命令一览)
- [图层包格式](#图层包格式)
- [项目结构](#项目结构)
- [已知限制](#已知限制)
- [使用的开源软件与授权](#使用的开源软件与授权)
- [本项目的授权](#本项目的授权)

## 流程

```mermaid
flowchart TD
  A[一张插画] --> B[1 拆分<br>裁图、补画、对位]
  P[已分层的 PSD] --> C
  B --> C[2 修补<br>用 SVG 重画线条和光效]
  C --> D[3 检查<br>在网页中逐层查看]
  D -- 有问题 --> C
  D -- 确认 --> E[4 动态<br>建立骨架、绑定网格]
  E --> F[Spine 文件夹]
  E --> G[Zipzi 项目]
  G --> H[循环 MP4]
```

每一步的详细做法在 [`references/`](references)。制作狐耳角色时遇到的错误和解决方法，记录在 [常见错误](references/pitfalls.md)。

## 第 1 步：拆分

会动的部件各占一层。眼睛会分成眉毛、睫毛、双眼皮、高光、瞳孔、眼白、眼白阴影和眼袋，头发每束一层，前景每朵花一层。

![部分部件：脸、头发、眼睛、铃铛、衣袖、花、蝴蝶和云](docs/images/parts.webp)

眼睛的拆分最细。下面从眼白开始，逐层叠加到完整的左眼：

| 眼白 | 眼白阴影 | 瞳孔 | 高光 |
| --- | --- | --- | --- |
| ![眼白](docs/images/eye_1.webp) | ![眼白阴影](docs/images/eye_2.webp) | ![瞳孔](docs/images/eye_3.webp) | ![高光](docs/images/eye_4.webp) |
| **眼袋** | **睫毛** | **双眼皮** | **眉毛** |
| ![眼袋](docs/images/eye_5.webp) | ![睫毛](docs/images/eye_6.webp) | ![双眼皮](docs/images/eye_7.webp) | ![眉毛](docs/images/eye_8.webp) |

部件活动时会露出后面的内容，因此被遮住的部分要补画完整。移除人物之后，背景仍然是一张完整的画，后发和花田也是如此。

![原图、只留背景、只留头发耳朵和铃铛、只留前景花田](docs/images/fill.webp)

下面左边是完成的图层，右边用绿色标出原图中被遮住、需要补画的范围：

| 图层 | 补画范围 |
| --- | --- |
| ![双腿：被花、叶子和围裙遮住](docs/images/part_legs.webp)<br>双腿：被花、叶子和围裙遮住 | ![补画范围：双腿：被花、叶子和围裙遮住](docs/images/painted_legs.webp) |
| ![上身：被头、蝴蝶结、珠链和手臂遮住](docs/images/part_torso.webp)<br>上身：被头、蝴蝶结、珠链和手臂遮住 | ![补画范围：上身：被头、蝴蝶结、珠链和手臂遮住](docs/images/painted_torso.webp) |
| ![后发：被脸和身体遮住](docs/images/part_hair.webp)<br>后发：被脸和身体遮住 | ![补画范围：后发：被脸和身体遮住](docs/images/painted_hair.webp) |
| ![云：被人物和树丛遮住](docs/images/part_cloud.webp)<br>云：被人物和树丛遮住 | ![补画范围：云：被人物和树丛遮住](docs/images/painted_cloud.webp) |

工具负责前后两个阶段，中间的补画可以使用任何支持参考图和透明背景的生图工具：

1. `split prepare` 按部件表裁出每一张局部图，并写好提示词。
2. 用生图工具逐件生成，把结果放进 `gen/`。
3. `split place` 把结果对齐到原位。原图中可见的部分使用原图像素，只有被遮住的部分使用生成的内容。

同一个部件在这三个阶段的样子：

| 裁出的局部图 | 红色标记需要的部件 | 完成的图层 |
| --- | --- | --- |
| ![刘海 - 裁出的局部图](docs/images/cut_bang_1.webp) | ![刘海 - 红色标记需要的部件](docs/images/cut_bang_2.webp) | ![刘海 - 完成的图层](docs/images/cut_bang_3.webp) |
| ![红袖口 - 裁出的局部图](docs/images/cut_cuff_1.webp) | ![红袖口 - 红色标记需要的部件](docs/images/cut_cuff_2.webp) | ![红袖口 - 完成的图层](docs/images/cut_cuff_3.webp) |
| ![后面的腿 - 裁出的局部图](docs/images/cut_legb_1.webp) | ![后面的腿 - 红色标记需要的部件](docs/images/cut_legb_2.webp) | ![后面的腿 - 完成的图层](docs/images/cut_legb_3.webp) |

全部完成后，从底到顶逐层叠回原位，就能还原整张画：

![从背景开始，逐层叠加到完整画面](docs/images/stack.webp)

全部 141 层的名称和制作方式见 [部件清单](example_fox/部件清单.md)，提示词和部件表写法见 [第 1 步详解](references/01-split.md)。

## 第 2 步：修补

线条、发丝边缘和光效等需要保持锐利的内容，改用 [Nibelle](https://github.com/luern0313/Nibelle-Studio) 绘制成 SVG，再用 GPU 渲染。画稿和原图使用同一个坐标系，可以直接叠放到原位。

修补前后的对比：

| 修补前 | 修补后 |
| --- | --- |
| ![修补前 - 瞳孔：纹理模糊，改为清晰的菱形纹理和高光](docs/images/before_eyes.webp)<br>瞳孔：纹理模糊，改为清晰的菱形纹理和高光 | ![修补后 - 瞳孔：纹理模糊，改为清晰的菱形纹理和高光](docs/images/after_eyes.webp) |
| ![修补前 - 双腿：移除粘在腿上的花瓣，补回皮肤和边线](docs/images/before_legs.webp)<br>双腿：移除粘在腿上的花瓣，补回皮肤和边线 | ![修补后 - 双腿：移除粘在腿上的花瓣，补回皮肤和边线](docs/images/after_legs.webp) |
| ![修补前 - 脚环：移除杂物，重画铃铛的挂环](docs/images/before_ankle.webp)<br>脚环：移除杂物，重画铃铛的挂环 | ![修补后 - 脚环：移除杂物，重画铃铛的挂环](docs/images/after_ankle.webp) |

| 补画画稿 | 播放绘画过程 |
| --- | --- |
| ![在检查台打开补画画稿](docs/images/painting.webp) | ![逐笔播放补画过程，下方以淡色显示完成图](docs/images/playback.webp) |

| 脸部画稿：平涂、腮红和眉毛 | 环境光画稿：光斑、星光和流星 |
| --- | --- |
| ![脸部画稿：平涂、腮红和眉毛](docs/images/ui_face.webp) | ![环境光画稿：光斑、星光和流星](docs/images/ui_light.webp) |

详细做法见 [第 2 步详解](references/02-nibelle.md)。

## 第 3 步：检查

检查台是一个离线网页，双击 `检查台/index.html` 即可打开，无需安装，也无需联网。界面使用简体中文，下文的按钮名称与界面一致。

![检查台操作：分层展开、单独查看一层、打开菜单、切换到绘画过程](docs/images/checker.webp)

| 分层展开 | 单独查看一层 |
| --- | --- |
| ![从侧面查看每一层的前后顺序](docs/images/explode.webp) | ![单独查看左瞳孔，右侧列出大小、位置和制作方式](docs/images/solo.webp) |

拖动画面可以改变观察角度：

![分层展开后左右转动，查看各层的前后距离](docs/images/ui_turn.webp)

“拆分图层”画面用于检查拆分是否正确：

| 按钮 | 快捷键 | 用途 |
| --- | --- | --- |
| 选择部件 | <kbd>V</kbd> | 点击画面中的部件，右侧显示它的名称、大小、位置和制作方式 |
| 单独查看 | <kbd>S</kbd> | 只显示选中的图层，查找杂色、缺口和残缺的边缘 |
| 对比原图 | <kbd>C</kbd> | 在叠合画面和原图之间切换，画面不应该跳动 |
| 分层展开 | <kbd>E</kbd> | 从侧面查看每一层的前后顺序，可以拖动改变角度 |
| 上一层、下一层 | <kbd>↑</kbd> <kbd>↓</kbd> | 逐层检查 |
| 适应画面 | <kbd>F</kbd> | 恢复显示完整画面 |

底色可以选择格子、白色或深色。深色底最容易看出杂色和白边，格子底最容易看出缺口。图层可以按制作方式筛选：原图、AI 补画、Nibelle、程序。

把全部图层叠起来，应该与原图一致。`check-pack` 会输出放大 10 倍的差异图，越亮的地方差别越大。示例中的亮处，是修补过的瞳孔、花瓣和线条：

| 原图 | 图层叠合 | 差异 |
| --- | --- | --- |
| ![原图](docs/images/compare_original.webp) | ![图层叠合](docs/images/compare_stacked.webp) | ![差异](docs/images/compare_diff.webp) |

“绘画过程”画面可以打开补画的 `.nibl` 画稿，从第一笔播放到完成，也可以调整笔刷，再导出 PNG 或分层 PSD。

| 深色底：检查发丝边缘有没有杂色 | 超出画面的部分也要画完整 |
| --- | --- |
| ![深色底：检查发丝边缘有没有杂色](docs/images/ui_dark_hair.webp) | ![超出画面的部分也要画完整](docs/images/ui_info_leg.webp) |
| **按制作方式筛选图层** | **菜单列出全部功能和快捷键** |
| ![按制作方式筛选图层](docs/images/ui_filter.webp) | ![菜单列出全部功能和快捷键](docs/images/ui_menu.webp) |
| **深色界面** | **查看和调整每一支笔刷** |
| ![深色界面](docs/images/ui_night.webp) | ![查看和调整每一支笔刷](docs/images/ui_brush.webp) |
| **拆分成分层 PSD** | **导出 PNG** |
| ![拆分成分层 PSD](docs/images/ui_psd.webp) | ![导出 PNG](docs/images/ui_export.webp) |

逐层检查的内容见 [第 3 步详解](references/03-check.md)。

## 第 4 步：动态

![狐耳角色的骨架叠加在原图上](docs/images/rig.webp)

头发、衣服和双腿使用网格变形。每个三角形的颜色，代表对它影响最大的骨骼：

| 头发、耳朵和飘带的网格 | 双腿和围裙的网格 |
| --- | --- |
| ![头发、耳朵和飘带的网格](docs/images/mesh_hair.webp) | ![双腿和围裙的网格](docs/images/mesh_legs.webp) |

有两种做法：

- **自动骨架**：在图层中写一小段 `motion`，工具会建立骨架、绑定网格，并生成一个循环动作。适合头发、花、云和花瓣会动，而人物只有轻微摆动的壁纸。
- **手工骨架**：人物需要转头、眨眼、说话或伸手时，自行编写骨架 JSON，再交给工具整理和检查。狐耳角色用的是这一种。

`motion` 有五种：

| 种类 | 适用部件 | 示例 |
| --- | --- | --- |
| `chain` | 长发、飘带、流苏 | `{"type":"chain","root":[493,283],"tip":[200,724],"segments":4,"swing":5,"turns":6}` |
| `rotate` | 花、树叶、耳朵、铃铛 | `{"type":"rotate","pivot":[58,923],"swing":1.4,"turns":5}` |
| `float` | 云、蝴蝶 | `{"type":"float","dx":18,"dy":2,"turns":1}` |
| `breathe` | 上身 | `{"type":"breathe","pivot":[720,720],"sx":0.004,"sy":0.008,"turns":8}` |
| `fall` | 花瓣 | `{"type":"fall","dx":-700,"dy":1000,"spin":200,"turns":2}` |

`turns` 是一次循环中运行的圈数，必须是整数，首尾才能衔接。摆动幅度参考和手工骨架的要点见 [第 4 步详解](references/04-motion.md)。

五种动作的实际效果，全部由自动骨架生成：

| `chain`：长发和飘带 | `rotate`：花 |
| --- | --- |
| ![长发和飘带摆动](docs/images/motion_chain.webp) | ![花左右摇摆](docs/images/motion_rotate.webp) |
| **`float`：云和蝴蝶** | **`breathe`：上身** |
| ![云和蝴蝶浮动](docs/images/motion_float.webp) | ![上身呼吸](docs/images/motion_breathe.webp) |
| **`fall`：花瓣** |  |
| ![花瓣飘落](docs/images/motion_fall.webp) |  |

手工骨架可以做出更复杂的动作。以下都来自示例的 `fox_girl.zipzi`：

| 眨眼 | 说话 |
| --- | --- |
| ![眨眼](docs/images/act_blink.webp) | ![说话](docs/images/act_talk.webp) |
| **微笑** | **环顾四周** |
| ![微笑](docs/images/act_smile.webp) | ![环顾四周](docs/images/act_look.webp) |
| **蝴蝶停在手指上** | **花瓣飘过人物前面** |
| ![蝴蝶停在手指上](docs/images/act_butterfly.webp) | ![花瓣飘过人物前面](docs/images/act_petals.webp) |
| **云循环（加速播放）** |  |
| ![云循环（加速播放）](docs/images/act_cloud.webp) |  |

30 秒循环中的六个画面。最后一个画面与第一个画面衔接，重复播放时没有跳动：

| 0 秒 | 6 秒 | 12 秒 |
| --- | --- | --- |
| ![0 秒](docs/images/loop_1.webp) | ![6 秒](docs/images/loop_2.webp) | ![12 秒](docs/images/loop_3.webp) |
| **18 秒** | **24 秒** | **最后一帧** |
| ![18 秒](docs/images/loop_4.webp) | ![24 秒](docs/images/loop_5.webp) | ![最后一帧](docs/images/loop_6.webp) |

## 快速开始

```bash
git clone --depth 1 https://github.com/davidd4242/live-wallpaper-workflow.git
cd live-wallpaper-workflow
```

以上命令只下载最新版本，连同示例和图片约 170 MB。下载后可以先查看完成品，以下三项都无需编写程序：

| 内容 | 打开方法 |
| --- | --- |
| 141 层拆分和 7 份画稿 | 用 Chrome 打开 `检查台/index.html` |
| 会动的角色 | 在 [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) 选择 文件 → 打开…，打开 `example_fox/fox_girl.zipzi`，再双击左下角的“壁纸待机30秒”或“循环30秒落花”播放 |
| 骨架 | 把 `example_fox/spine/` 复制到全英文路径，在 Spine 4.3 中用“导入数据”（Import Data）选择 `fox_girl.json`。步骤见该文件夹中的 `导入步骤.txt` |

### 安装工具

需要 Python 3.9 或以上版本：

```bash
python3 -m pip install -r requirements.txt
```

输出 `.zipzi` 和视频，以及微调骨架时，还需要一个独立的 Zipzi 环境。它只支持 Python 3.14，两个包都要安装。检查视频时，`PATH` 中需要有 `ffmpeg`。

```bash
uv venv --python 3.14 ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python "zipzi[inspection]==0.10.0a1" zipzi-native==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

### 用示例试运行

```bash
python3 -W ignore tools/wallpaper.py check-pack example_fox/pack --diff-out 试做/差异.png
python3 -W ignore tools/wallpaper.py checker example_fox/pack 试做/检查台 --page 检查台
```

完成后打开 `试做/检查台/index.html`。

`check-pack` 会通过，同时列出两项警告，这是正常的：飘浮光点本来就是分散的小点；示例修补过瞳孔、花瓣和线条，因此叠合结果与原图略有差别。

## 处理自己的图片

### 从一张插画开始

1. 参考 [`split_jobs.example.json`](references/split_jobs.example.json) 编写一份部件表，保存为 `新图/split_jobs.json`。
2. 检查部件表，裁图并写好提示词：

   ```bash
   python3 -W ignore tools/wallpaper.py split plan 新图/split_jobs.json
   python3 -W ignore tools/wallpaper.py split prepare 新图/split_jobs.json --out 新图/pack
   ```

3. 打开检查台，点击右上角的“生图设置”，选择 UPdream、TapNow 或自己的 API，登录并选好模型：

   ```bash
   python3 tools/wallpaper.py studio
   ```

   然后逐件生成。第一条只列出件数和预估费用，第二条才会开始生成并扣费：

   ```bash
   python3 -W ignore tools/wallpaper.py split generate 新图/split_jobs.json --out 新图/pack
   python3 -W ignore tools/wallpaper.py split generate 新图/split_jobs.json --out 新图/pack --yes
   ```

   也可以用其他生图工具，保存为 `新图/pack/gen/<id>.png` 或 `.webp`，背景要透明。
4. 对位并组成图层包，然后打开 `新图/pack/compare.png` 查看叠合效果：

   ```bash
   python3 -W ignore tools/wallpaper.py split place 新图/split_jobs.json --out 新图/pack
   ```

### 从分层 PSD 开始

```bash
python3 -W ignore tools/wallpaper.py psd2pack 图.psd 新图/pack --canvas 2000x1125 --ppu 2
```

`--canvas` 是画布的坐标大小，`--ppu` 是每个坐标单位对应的像素数。例如 4000 × 2250 的 PSD，可以写 `2000x1125` 和 `2`。

### 检查、建立骨架、导出视频

```bash
# 先检查拆分
python3 -W ignore tools/wallpaper.py checker 新图/pack 新图/检查台 --page 检查台

# 确认之后，一次输出检查台、Spine 文件夹和 .zipzi
python3 -W ignore tools/wallpaper.py all 新图/pack 新图/成品 --name mychar --seconds 30

# 导出视频，再检查首尾是否衔接
python3 -W ignore tools/wallpaper.py movie 新图/成品/mychar.zipzi loop 新图/成品/loop.mp4 --size 3840x2160
python3 -W ignore tools/wallpaper.py check-loop 新图/成品/loop.mp4
```

### 交给 AI 代理处理

[`SKILL.md`](SKILL.md) 是写给 AI 代理的完整步骤，包括每一步的完成标准。把整个文件夹和插画交给支持 Skill 的代理（例如 Claude Code），要求它“按照 SKILL.md 处理这张图”。它会先列出部件表和需要生成的张数，确认后才开始。

## 在 Zipzi 里微调骨架

![骨架预览：选中全部长发，一起调整物理数值](docs/images/ui_rig.webp)

做好的 `.zipzi` 可以继续调整头发的软硬、风、骨骼角度等数值。有两种方法，改的都是 Zipzi Editor 里正打开的文件，可以撤销。先打开 Zipzi Editor 和要调的文件，并按[安装工具](#安装工具)设置好 `ZIPZI_PYTHON`。

**在网页里调**

```bash
$ZIPZI_PYTHON -I tools/zipzi_live.py
```

浏览器会打开“骨架预览”。点选骨骼，或搜索“长发”再按“全选结果”，然后拖动滑块。几秒后会按 Zipzi 的计算结果重新播放，也可以左右对比改动前后。

**让 Claude Code 调**

在本文件夹运行一次，然后开一个新对话：

```bash
claude mcp add zipzi -- "$ZIPZI_PYTHON" -I "$PWD/tools/zipzi_mcp.py"
```

之后可以直接说“把长发放软一点，量一下摆幅，再出一张图给我看”。

满意后用“另存为”保存成新文件。已有的文件不会被覆盖。另存后，Zipzi 会改为打开新文件。

## 命令一览

| 命令 | 用途 |
| --- | --- |
| `split plan` | 检查部件表，列出需要生成的张数 |
| `split prepare` | 裁图、画标记、写提示词 |
| `split generate` | 按生图设置逐件生成，加 `--yes` 才会开始 |
| `split place` | 对位、还原原图像素、组成图层包 |
| `studio` | 在本机打开检查台，可以使用生图设置 |
| `psd2pack` | 把分层 PSD 转成图层包 |
| `check-pack` | 检查文件、尺寸、剪贴、噪点和叠合误差 |
| `parts` | 输出部件清单（Markdown 和 CSV） |
| `checker` | 输出检查台 |
| `spine` | 自动建立骨架，或整理手工骨架 |
| `check-spine` | 检查骨架、权重、图片和循环 |
| `zipzi` | 导入 Zipzi，保存后重新打开核对 |
| `movie` | 将 `.zipzi` 输出为循环 MP4 |
| `check-loop` | 检查视频首尾是否衔接 |
| `all` | 依次运行从 `check-pack` 到 `zipzi` 的步骤 |

以上命令都通过 `tools/wallpaper.py` 运行。`tools/zipzi_live.py` 和 `tools/zipzi_mcp.py` 要用 Zipzi 环境的 Python 单独运行。全部选项见 [工具说明](tools/README.md)。

## 图层包格式

所有工具都以图层包为中心。它是一个普通文件夹：

```text
pack/
  layers.json          图层顺序、位置、混合模式、制作方式和动作
  original.webp        原图
  layers/<id>.png      每层一张透明图
  drawings/<id>.nibl   补画的画稿，可以省略
```

`layers.json` 中每一层的写法：

```json
{
  "id": "iris_l", "name": "左瞳孔", "group": "脸和眼睛",
  "file": "layers/iris_l.png", "x": 582, "y": 249, "w": 31, "h": 31,
  "blend": "normal", "hidden": false, "clip": "eye_white_l",
  "made": ["original", "generated"]
}
```

图层从底到顶排列，位置使用原图坐标。`clip` 是剪贴到的图层，`made` 记录图层的制作方式。

## 项目结构

```text
README.md           简体中文说明，另有繁体（README.zh-Hant.md）和英文（README.en.md）
SKILL.md            写给 AI 代理的完整步骤
LICENSE             工具和文档的 MIT 许可证
LICENSE-ARTWORK.md  示例插画和图层的版权
requirements.txt    工具需要的 Python 依赖包
references/         每一步的详细做法、部件表示例、常见错误
tools/              格式转换和检查工具，入口是 wallpaper.py
检查台/             离线检查网页，内含狐耳角色的数据
骨架预览/           微调骨架的网页，由 tools/zipzi_live.py 打开
example_fox/        完整示例：图层包、部件清单、Spine 文件夹、Zipzi 项目
docs/images/        本页的图片
```

## 已知限制

- 检查台只在 Chrome 中测试过。“绘画过程”需要支持 WebGPU 的浏览器。
- 骨架以 Spine 4.3 为准。Zipzi 不支持 Spine 的滑块（slider）约束，导入时工具会自动略过，并列出略过了哪些。
- Zipzi 仍在测试阶段，请保留 Spine 文件夹作为主文件。
- 微调骨架只在 macOS 和狐耳角色上测试过。网页可以调物理数值和骨骼初始位置，不能新增骨骼、改网格或改关键帧。
- 角色用骨架绑定，不能导出成 Live2D Cubism 格式。

## 使用的开源软件与授权

本项目使用了以下开源软件，感谢各位作者。

**包含在本仓库内**

| 软件 | 用途 | 许可证 |
| --- | --- | --- |
| [Nibelle Studio](https://github.com/luern0313/Nibelle-Studio)<br>Copyright (c) 2026 luern0313 | `检查台/`，以它的网页编辑器和渲染引擎为基础修改 | MIT，见 [LICENSE](检查台/LICENSE)。引擎用到的 Rust 依赖包见 [THIRD-PARTY.txt](检查台/THIRD-PARTY.txt) |
| [Meta Astryx](https://github.com/meta/astryx)<br>Copyright (c) 2026 Meta Platforms, Inc. | `检查台/checker/astryx.css` 和 `骨架预览/astryx.css`，把它的设计数值和组件尺寸写成普通 CSS | MIT，见 [ASTRYX-LICENSE.txt](检查台/checker/ASTRYX-LICENSE.txt) |

对 Nibelle Studio 的主要修改：加入“拆分图层”画面和画稿列表，改成分离式面板，换上 Astryx 外观，加入过渡动画，移除连接外部网站的脚本。

**需要另外安装，不包含在本仓库内**

| 软件 | 用途 | 许可证 |
| --- | --- | --- |
| [Zipzi SDK](https://github.com/getzipzi/zipzi-2d)（Python 包 `zipzi` 和 `zipzi-native`） | 输出 `.zipzi` 和视频，微调骨架 | MIT |
| [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) | 打开和编辑 `.zipzi` | GPL-3.0-only |
| [NumPy](https://numpy.org)、[SciPy](https://scipy.org) | 图像计算 | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | 读写图片 | MIT-CMU |
| [OpenCV](https://opencv.org)（`opencv-python`） | 对位 | Apache-2.0，打包脚本为 MIT |
| [psd-tools](https://github.com/psd-tools/psd-tools) | 读取 PSD | MIT |
| [FFmpeg](https://ffmpeg.org) | 检查视频 | LGPL-2.1 或以上版本，部分编译版本为 GPL |

转载或修改本项目时，请保留以上软件的版权声明和许可证文本。

Spine 是 Esoteric Software 的商业软件。本仓库只输出它的 JSON 格式，不包含 Spine 编辑器或 Spine Runtimes，使用时请遵守其授权条款。

## 本项目的授权

| 内容 | 授权 |
| --- | --- |
| 工具和文档：`tools/`、`references/`、`SKILL.md`、本页文字，以及对检查台的修改 | [MIT](LICENSE) |
| 示例插画和图层：`example_fox/`、`检查台/data/`、`docs/images/` | 保留所有权利，见 [示例插画与图层的版权](LICENSE-ARTWORK.md) |
| 第三方软件 | 遵循上面列出的原有许可证 |

你可以自由使用和修改这些工具，处理自己的图片。示例插画仅供试用工具时查看，不得转载或商用。
