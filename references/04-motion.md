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

## Zipzi 环境

`zipzi` 和 `movie` 需要独立的 Python 环境。安装前先征得用户同意：

```bash
uv venv ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python zipzi==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

编辑器是 Zipzi Editor，官方页面 <https://github.com/getzipzi/zipzi-2d>。打开文件：文件 → 打开… → 选 `.zipzi`。它仍是测试版，请保留 Spine 文件夹作为主文件。
