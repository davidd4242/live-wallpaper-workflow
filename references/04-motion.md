# 第 4 步：Spine 文件夹和 Zipzi

用户确认拆分之后再开始。输出两项内容：

- `spine/`：Spine 通用文件夹，`<英文名>.json` 加 `images/`。Spine 4.3 和支持 Spine JSON 的工具都可以导入。
- `<英文名>.zipzi`：可在 Zipzi 中直接打开。

## 两种做法

**自动骨架**：在图层写 `motion`，工具会建立骨架、绑定网格，并生成一个 `loop` 动作。适合环境会动、人物轻微摆动的壁纸，几秒即可完成。

**手工骨架**：人物要转头、眨眼、说话、伸手时，另外写骨架 JSON，再用 `--rig` 整理成同一种文件夹。狐耳角色就是这种，307 根骨骼、16 个动作，成品在 `example_fox/spine/`。

```bash
# 自动骨架
python3 -W ignore tools/wallpaper.py spine 新图/pack 新图/spine --name mychar --seconds 30
# 手工骨架
python3 -W ignore tools/wallpaper.py spine 新图/spine --rig 骨架.json --images 图片文件夹 --name mychar

python3 -W ignore tools/wallpaper.py check-spine 新图/spine
python3 -W ignore tools/wallpaper.py zipzi 新图/spine 新图/mychar.zipzi
```

## `motion` 的写法

位置用原图坐标，`swing` 的单位是度，`turns` 是整段循环运行的圈数，必须是整数，否则首尾无法衔接。

| 种类 | 适用部件 | 示例 |
| --- | --- | --- |
| `chain` | 长发、侧发、飘带、流苏 | `{"type":"chain","root":[493,283],"tip":[200,724],"segments":4,"swing":5,"turns":6,"phase":0}` |
| `rotate` | 花、树叶、耳朵、铃铛 | `{"type":"rotate","pivot":[58,923],"swing":1.4,"turns":5,"phase":0.13}` |
| `float` | 云、蝴蝶、灰尘 | `{"type":"float","dx":18,"dy":2,"turns":1,"phase":0.3}` |
| `breathe` | 上身 | `{"type":"breathe","pivot":[720,720],"sx":0.004,"sy":0.008,"turns":8,"phase":0}` |
| `fall` | 花瓣 | `{"type":"fall","dx":-700,"dy":1000,"spin":200,"turns":2,"phase":0.4}` |

- `root` 是固定的一端，`tip` 是摆动的一端。`pivot` 放在茎的底部、耳根或铃铛系绳的顶端。
- 每个部件的 `phase` 要不同，否则会同时运动、同时消失。
- 相连的部件用相近的 `phase`，例如头发和同侧的流苏。
- 风向一致：头发、飘带、花、花瓣都朝同一方向。

### 摆动幅度参考（狐耳角色，30 秒循环）

长发 3 至 5 度，侧发和流苏 5 至 6 度，中间刘海 3 度，左右刘海不动。前景花 1.4 度，树叶 1.2 至 2.5 度，耳朵 1.2 度。呼吸横向 0.4%、纵向 0.8%。先使用较小的数值，用户要求时再加大。

## 手工骨架的要点

1. 每个部位设一根主骨骼，另加一根“动作”子骨骼。待机动画的关键帧放在主骨骼上，一次性动作放在“动作”骨骼上，两者可以叠加。
2. 头发和飘带用物理约束，从根部到末端逐节变软。约束的数值以 Spine 4.3 为准。
3. 眨眼时把眼皮压到眼线位置，另加一条闭眼线，并隐藏眼袋和眼尾阴影。左右眼都直接使用网格变形，不要使用滑块。
4. 手腕、脚踝、大腿多留一段图像，网格权重在衔接处逐渐过渡。
5. 低头看物体时，头、颈和上身一起倾斜，头发的根骨骼保持向下。只移动眼睛会显得不自然。
6. 循环动作的云、头发、呼吸、眨眼全部运行整数圈，第一帧和最后一帧相同。
7. 花瓣要完全离开画面才能跳回起点。

## 导出视频

```bash
python3 -W ignore tools/wallpaper.py movie 新图/mychar.zipzi loop 新图/loop.mp4 --size 3840x2160 --fps 30
python3 -W ignore tools/wallpaper.py check-loop 新图/loop.mp4
```

`movie` 会先运行一圈预热，再录制第二圈，因此带物理效果的头发也能首尾衔接。`check-loop` 比较最后一帧和第一帧，同时检查中间是否有突然的跳动。

检查视频时，停在摆动幅度最大的几帧，查看是否有露出空白、撕裂和网格穿插。

## 微调骨架

`.zipzi` 做好之后，头发太硬、摆幅太大这类问题，可以直接在 Zipzi 里改数值，不用重做骨架。用户要先打开 Zipzi Editor 和要调的文件。

- **网页**：`$ZIPZI_PYTHON -I tools/zipzi_live.py` 打开“骨架预览”，由用户自己拖滑块。
- **MCP**：`tools/zipzi_mcp.py` 让 AI 代理读写同一个文件。两边可以同时开着，网页会自动更新。

用 MCP 时按以下顺序：

1. `zipzi_status` 看打开的是哪个文件。不是用户要改的那个，就先问清楚。
2. `zipzi_constraints`、`zipzi_bones` 读出现在的数值，`zipzi_measure` 量出现在的摆幅。
3. `zipzi_edit` 修改。整束头发用 `match` 加 `scale`（倍数）或 `add`（增减），可以保留从根到尾逐节变软的差别；用 `set` 会把每一节变成同一个数值。
4. 再量一次摆幅，用 `zipzi_render` 出图，把前后的数值和图给用户看。
5. 用户满意后，用 `zipzi_save_as` 另存为新文件名。另存后编辑器会改为打开新文件。

每次修改都要带上最近读到的 `version`。返回 `STALE` 表示文件刚被改过，要重新读取，再决定怎么改，不要直接重发。

| 数值 | 作用 |
| --- | --- |
| `strength` 回弹力 | 越小越软，摆得越宽 |
| `damping` 阻尼 | 越接近 1，停下来越慢 |
| `inertia` 惯性 | 越大，越容易被身体的移动带动，甩得越开 |
| `mix` 物理强度 | 0 为只用动作，1 为完全用物理 |
| `wind`、`gravity` | 持续的风和重力，默认为 0 |

调完后要重新用 `movie` 导出视频，再运行 `check-loop`。

## Zipzi 环境

`zipzi`、`movie` 和微调骨架需要独立的 Python 环境。安装前先征得用户同意：

```bash
uv venv --python 3.14 ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python "zipzi[inspection]==0.10.0a1" zipzi-native==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

只支持 Python 3.14。`zipzi-native` 是计算部分，缺少时会报 `LOCAL_BACKEND_MISSING`；`inspection` 会装上 Pillow，“骨架预览”要用它读取图片。

编辑器是 Zipzi Editor，官方页面 <https://github.com/getzipzi/zipzi-2d>。打开文件：文件 → 打开… → 选 `.zipzi`。它仍是测试版，请保留 Spine 文件夹作为主文件。
