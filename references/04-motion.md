# 第 4 步：Spine 資料夾和 Zipzi

用戶確認拆分之後才開始。輸出兩樣：

- `spine/`：Spine 通用資料夾，`<英文名>.json` 加 `images/`。Spine 4.3 和支援 Spine JSON 的工具都可以匯入。
- `<英文名>.zipzi`：在 Zipzi 直接開啟。

## 兩種做法

**自動骨架**：在圖層寫 `motion`，工具起骨、綁網格、做一條 `loop`。適合環境會動、人物輕微擺動的壁紙，幾秒鐘做好。

**人手骨架**：人物要轉頭、眨眼、說話、伸手時，另外寫骨架 JSON，再用 `--rig` 整理成同一種資料夾。狐耳角色就是這種，307 條骨、16 條動作，成品在 `example_fox/spine/`。

```bash
# 自動骨架
python3 -W ignore tools/wallpaper.py spine 新圖/pack 新圖/spine --name mychar --seconds 30
# 人手骨架
python3 -W ignore tools/wallpaper.py spine 新圖/spine --rig 骨架.json --images 圖片資料夾 --name mychar

python3 -W ignore tools/wallpaper.py check-spine 新圖/spine
python3 -W ignore tools/wallpaper.py zipzi 新圖/spine 新圖/mychar.zipzi
```

## `motion` 怎樣寫

位置用原圖座標，`swing` 用度，`turns` 是整段循環走幾圈，必須是整數，否則頭尾接不上。

| 種類 | 用在 | 例子 |
| --- | --- | --- |
| `chain` | 長髮、側髮、飄帶、流蘇 | `{"type":"chain","root":[493,283],"tip":[200,724],"segments":4,"swing":5,"turns":6,"phase":0}` |
| `rotate` | 花、樹葉、耳、鈴鐺 | `{"type":"rotate","pivot":[58,923],"swing":1.4,"turns":5,"phase":0.13}` |
| `float` | 雲、蝴蝶、塵 | `{"type":"float","dx":18,"dy":2,"turns":1,"phase":0.3}` |
| `breathe` | 上身 | `{"type":"breathe","pivot":[720,720],"sx":0.004,"sy":0.008,"turns":8,"phase":0}` |
| `fall` | 花瓣 | `{"type":"fall","dx":-700,"dy":1000,"spin":200,"turns":2,"phase":0.4}` |

- `root` 是固定的一端，`tip` 是擺動的一端。`pivot` 放在莖底、耳根、鈴鐺的繩頭。
- 每件的 `phase` 要不同，否則全部一起動、一起消失。
- 相連的部件用相近的 `phase`，例如頭髮和同邊的流蘇。
- 風向一致：頭髮、飄帶、花、花瓣都向同一邊。

### 擺幅參考（狐耳角色，30 秒循環）

長髮 3 至 5 度，側髮和流蘇 5 至 6 度，中間劉海 3 度，左右劉海不動。前景花 1.4 度，樹葉 1.2 至 2.5 度，耳 1.2 度。呼吸橫 0.4%、直 0.8%。先用小的數值，用戶要大一點才加。

## 人手骨架的要點

1. 每個部位一條主骨，另加一條「動作」子骨。待機打在主骨，一次性動作打在「動作」骨，兩者可以疊加。
2. 頭髮和飄帶用物理約束，由根到尾逐節變軟。約束的數值以 Spine 4.3 為準。
3. 眨眼要把眼皮壓到眼線位置，另加一條閉眼線，並收起眼袋和眼尾陰影。左右眼都直接打網格變形，不要用滑桿。
4. 手腕、腳踝、大腿多留一段圖，網格權重在接位慢慢過渡。
5. 低頭看東西時，頭、頸、上身一起傾，頭髮的根骨保持向下。只動眼睛會很假。
6. 循環動作的雲、頭髮、呼吸、眨眼全部走整數圈，第一格和最後一格相同。
7. 花瓣要完全離開畫面才可以跳回起點。

## 出片

```bash
python3 -W ignore tools/wallpaper.py movie 新圖/mychar.zipzi loop 新圖/loop.mp4 --size 3840x2160 --fps 30
python3 -W ignore tools/wallpaper.py check-loop 新圖/loop.mp4
```

`movie` 會先跑一圈預熱，再錄第二圈，所以有物理的頭髮也接得上。`check-loop` 比較最後一格和第一格，同時查中間有沒有突然跳動。

看片時停在擺動最大的幾格，檢查露底、撕裂和網格穿插。

## Zipzi 環境

`zipzi` 和 `movie` 要用獨立的 Python 環境。安裝要先問用戶：

```bash
uv venv ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python zipzi==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

編輯器是 Zipzi Editor，官方頁 <https://github.com/getzipzi/zipzi-2d>。開檔：文件 → 打开… → 選 `.zipzi`。它仍然是測試版，保留 Spine 資料夾做主檔。
