# 動態壁紙工作流

把一張動漫插畫拆成可以動的圖層，補畫被遮住的部分，逐層檢查，再輸出 Spine 資料夾、Zipzi 專案和頭尾相接的循環影片。

![狐耳角色的 30 秒循環動態壁紙](docs/images/wallpaper.webp)

上面這張動態壁紙由一張靜態插畫做成。它的圖層包、骨架、Zipzi 專案和畫稿都在 [`example_fox/`](example_fox)，可以直接打開看。

| 圖層 | 骨頭 | 動作 | 補畫畫稿 | 循環 |
| --- | --- | --- | --- | --- |
| 141 層，分 9 個資料夾 | 307 條，另有 62 個物理約束 | 16 條 | 7 份 `.nibl` | 30 秒，第一格和最後一格相同 |

## 目錄

- [流程](#流程)
- [第 1 步：拆分](#第-1-步拆分)
- [第 2 步：修補](#第-2-步修補)
- [第 3 步：檢查](#第-3-步檢查)
- [第 4 步：動態](#第-4-步動態)
- [快速開始](#快速開始)
- [做自己的圖](#做自己的圖)
- [指令一覽](#指令一覽)
- [圖層包格式](#圖層包格式)
- [專案結構](#專案結構)
- [已知限制](#已知限制)
- [使用的開源軟件與授權](#使用的開源軟件與授權)
- [本專案的授權](#本專案的授權)

## 流程

```mermaid
flowchart TD
  A[一張插畫] --> B[1 拆分<br>裁圖、補畫、對位]
  P[已分層的 PSD] --> C
  B --> C[2 修補<br>用 SVG 重畫線條和光]
  C --> D[3 檢查<br>在網頁逐層看]
  D -- 有問題 --> C
  D -- 確認 --> E[4 動態<br>起骨、綁網格]
  E --> F[Spine 資料夾]
  E --> G[Zipzi 專案]
  G --> H[循環 MP4]
```

每一步的詳細做法在 [`references/`](references)。做狐耳角色時遇過的錯誤和解決方法，記在 [出過的錯](references/pitfalls.md)。

## 第 1 步：拆分

會動的部件各佔一層。眼睛會分成眉毛、睫毛、雙眼皮、高光、瞳孔、眼白、眼白陰影和眼袋，頭髮每束一層，前景每朵花一層。

![部分部件：臉、頭髮、眼睛、鈴鐺、衣袖、花、蝴蝶和雲](docs/images/parts.webp)

部件動起來會露出後面的東西，所以被遮住的地方要補畫完整。背景拿走人物之後仍然是一張完整的畫，後髮和花田也一樣。

![原圖、只留背景、只留頭髮耳朵和鈴鐺、只留前景花田](docs/images/fill.webp)

工具負責前後兩段，中間的補畫可以用任何支援參考圖和透明背景的生圖工具：

1. `split prepare` 按部件表裁好每一張局部圖，並寫好提示詞。
2. 用生圖工具逐件生成，把結果放進 `gen/`。
3. `split place` 把結果對回原位。原圖看得見的地方用回原圖像素，只有被遮住的地方用生成的內容。

全部 141 層的名稱和做法見 [部件清單](example_fox/部件清單.md)，提示詞和部件表寫法見 [第 1 步詳解](references/01-split.md)。

## 第 2 步：修補

線條、髮絲邊緣和光這類需要銳利的內容，改用 [Nibelle](https://github.com/luern0313/Nibelle-Studio) 畫成 SVG，再用 GPU 渲染。畫稿和原圖用同一個座標系，可以直接疊回去。

| 補畫畫稿 | 播放繪畫過程 |
| --- | --- |
| ![在檢查台打開補畫畫稿](docs/images/painting.webp) | ![逐筆播放補畫過程，底下淡淡顯示完成圖](docs/images/playback.webp) |

詳細做法見 [第 2 步詳解](references/02-nibelle.md)。

## 第 3 步：檢查

檢查台是一個離線網頁，雙擊 `檢查台/index.html` 就能打開，不用安裝，也不用連網。

![檢查台操作：分層展開、單獨看一層、打開選單、切換到繪畫過程](docs/images/checker.webp)

| 分層展開 | 單獨看一層 |
| --- | --- |
| ![由側面看每一層的前後次序](docs/images/explode.webp) | ![單獨看左瞳孔，右邊列出大小、位置和做法](docs/images/solo.webp) |

**拆分圖層**畫面用來看拆得對不對：

| 操作 | 快速鍵 | 用途 |
| --- | --- | --- |
| 揀部件 | <kbd>V</kbd> | 點畫面上的部件，右邊顯示它的名稱、大小、位置和做法 |
| 單獨睇 | <kbd>S</kbd> | 只看選中的一層，找雜色、缺口和半截的邊 |
| 對比原圖 | <kbd>C</kbd> | 切換疊回的畫面和原圖，兩者不應該有跳動 |
| 分層展開 | <kbd>E</kbd> | 由側面看每一層的前後次序，可以拖動轉角度 |
| 上一層、下一層 | <kbd>↑</kbd> <kbd>↓</kbd> | 逐層檢查 |
| 適應畫面 | <kbd>F</kbd> | 回到完整畫面 |

底色可以選格仔、白或深色。深色底最容易看出雜色和白邊，格仔底最容易看出缺口。圖層可以按做法篩選：原圖、AI 補畫、Nibelle、程式。

**繪畫過程**畫面可以打開補畫的 `.nibl` 畫稿，由第一筆播放到完成，調整筆刷，再匯出 PNG 或分層 PSD。

逐層要看什麼，見 [第 3 步詳解](references/03-check.md)。

## 第 4 步：動態

![狐耳角色的骨架疊在原圖上](docs/images/rig.webp)

有兩種做法：

- **自動骨架**：在圖層寫一小段 `motion`，工具會起骨、綁網格，做出一條循環動作。適合頭髮、花、雲和花瓣會動，人物只有輕微擺動的壁紙。
- **人手骨架**：人物要轉頭、眨眼、說話或伸手時，自己寫骨架 JSON，再交給工具整理和檢查。狐耳角色用的是這一種。

`motion` 有五種：

| 種類 | 用在 | 例子 |
| --- | --- | --- |
| `chain` | 長髮、飄帶、流蘇 | `{"type":"chain","root":[493,283],"tip":[200,724],"segments":4,"swing":5,"turns":6}` |
| `rotate` | 花、樹葉、耳朵、鈴鐺 | `{"type":"rotate","pivot":[58,923],"swing":1.4,"turns":5}` |
| `float` | 雲、蝴蝶 | `{"type":"float","dx":18,"dy":2,"turns":1}` |
| `breathe` | 上身 | `{"type":"breathe","pivot":[720,720],"sx":0.004,"sy":0.008,"turns":8}` |
| `fall` | 花瓣 | `{"type":"fall","dx":-700,"dy":1000,"spin":200,"turns":2}` |

`turns` 是一次循環裏走幾圈，必須是整數，頭尾才接得上。擺幅參考和人手骨架的要點見 [第 4 步詳解](references/04-motion.md)。

## 快速開始

```bash
git clone https://github.com/davidd4242/live-wallpaper-workflow.git
cd live-wallpaper-workflow
```

倉庫連範例約 150 MB。下載後可以先看完成品，三樣都不用寫程式：

| 想看什麼 | 怎樣打開 |
| --- | --- |
| 141 層拆分和 7 份畫稿 | 用 Chrome 打開 `檢查台/index.html` |
| 會動的角色 | 在 [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) 選 文件 → 打开…，選 `example_fox/fox_girl.zipzi`，再雙擊左下角的「壁紙待機30秒」或「循環30秒落花」播放 |
| 骨架 | 把 `example_fox/spine/` 複製到全英文路徑，在 Spine 4.3 用「匯入資料」選 `fox_girl.json`。步驟見資料夾裏的 `匯入步驟.txt` |

### 安裝工具

需要 Python 3.9 或以上：

```bash
python3 -m pip install -r requirements.txt
```

輸出 `.zipzi` 和影片時，另外需要獨立的 Zipzi 環境。檢查影片時需要 `PATH` 裏有 `ffmpeg`。

```bash
uv venv ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python zipzi==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

### 用範例試一次

```bash
python3 -W ignore tools/wallpaper.py check-pack example_fox/pack --diff-out 試做/差異.png
python3 -W ignore tools/wallpaper.py checker example_fox/pack 試做/檢查台 --page 檢查台
```

完成後打開 `試做/檢查台/index.html`。

`check-pack` 會通過，但列出兩項警告，這是正常的：飄浮光點本來就是分散的小點；另外範例修補過瞳孔、花瓣和線條，所以疊回後和原圖有少許差別。

## 做自己的圖

### 由一張插畫開始

1. 參考 [`split_jobs.example.json`](references/split_jobs.example.json) 寫一份部件表，存成 `新圖/split_jobs.json`。
2. 檢查部件表，裁圖並寫好提示詞：

   ```bash
   python3 -W ignore tools/wallpaper.py split plan 新圖/split_jobs.json
   python3 -W ignore tools/wallpaper.py split prepare 新圖/split_jobs.json --out 新圖/pack
   ```

3. 用生圖工具逐件生成，存成 `新圖/pack/gen/<id>.png` 或 `.webp`，背景要透明。
4. 對位並組成圖層包，然後打開 `新圖/pack/compare.png` 看疊回的效果：

   ```bash
   python3 -W ignore tools/wallpaper.py split place 新圖/split_jobs.json --out 新圖/pack
   ```

### 由分層 PSD 開始

```bash
python3 -W ignore tools/wallpaper.py psd2pack 圖.psd 新圖/pack --canvas 2000x1125 --ppu 2
```

`--canvas` 是畫布的座標大小，`--ppu` 是每一格座標有多少像素。例如 4000 × 2250 的 PSD，可以寫 `2000x1125` 和 `2`。

### 檢查、起骨、出片

```bash
# 先檢查拆分
python3 -W ignore tools/wallpaper.py checker 新圖/pack 新圖/檢查台 --page 檢查台

# 確認之後，一次過輸出檢查台、Spine 資料夾和 .zipzi
python3 -W ignore tools/wallpaper.py all 新圖/pack 新圖/成品 --name mychar --seconds 30

# 出片，再檢查頭尾是否接得上
python3 -W ignore tools/wallpaper.py movie 新圖/成品/mychar.zipzi loop 新圖/成品/loop.mp4 --size 3840x2160
python3 -W ignore tools/wallpaper.py check-loop 新圖/成品/loop.mp4
```

### 交給 AI 代理做

[`SKILL.md`](SKILL.md) 是寫給 AI 代理看的完整步驟，包括每一步怎樣才算完成。把整個資料夾和插畫交給支援 Skill 的代理（例如 Claude Code），請它「跟 SKILL.md 做這張圖」。它會先列出部件表和要生成的張數，確認後才開始。

## 指令一覽

| 指令 | 用途 |
| --- | --- |
| `split plan` | 檢查部件表，列出要生成的張數 |
| `split prepare` | 裁圖、畫標記、寫提示詞 |
| `split place` | 對位、還原原圖像素、組成圖層包 |
| `psd2pack` | 把分層 PSD 轉成圖層包 |
| `check-pack` | 檢查檔案、尺寸、剪貼、雜點和疊回誤差 |
| `parts` | 輸出部件清單（Markdown 和 CSV） |
| `checker` | 輸出檢查台 |
| `spine` | 自動起骨，或整理人手骨架 |
| `check-spine` | 檢查骨架、權重、圖片和循環 |
| `zipzi` | 匯入 Zipzi，存檔後重開核對 |
| `movie` | 由 `.zipzi` 輸出循環 MP4 |
| `check-loop` | 檢查影片頭尾是否接得上 |
| `all` | 由 `check-pack` 一直做到 `zipzi` |

全部選項見 [工具說明](tools/README.md)。

## 圖層包格式

所有工具都以圖層包為中心。它是一個普通資料夾：

```text
pack/
  layers.json          圖層次序、位置、混合模式、做法和動作
  original.webp        原圖
  layers/<id>.png      每層一張透明圖
  drawings/<id>.nibl   補畫的畫稿，可以沒有
```

`layers.json` 裏每一層的樣子：

```json
{
  "id": "iris_l", "name": "左瞳孔", "group": "臉同眼",
  "file": "layers/iris_l.png", "x": 582, "y": 249, "w": 31, "h": 31,
  "blend": "normal", "hidden": false, "clip": "eye_white_l",
  "made": ["original", "generated"]
}
```

圖層由底到頂排列，位置用原圖座標。`clip` 是剪貼到哪一層，`made` 記錄這層怎樣做出來。

## 專案結構

```text
README.md
SKILL.md            給 AI 代理的完整步驟
LICENSE             工具和文件的 MIT 授權
LICENSE-ARTWORK.md  範例插畫和圖層的版權
requirements.txt    工具需要的 Python 套件
references/         每一步的詳細做法、部件表範例、出過的錯
tools/              轉檔和檢查工具，入口是 wallpaper.py
檢查台/             離線檢查網頁，內有狐耳角色的資料
example_fox/        完整範例：圖層包、部件清單、Spine 資料夾、Zipzi 專案
docs/images/        本頁的圖片
```

## 已知限制

- 檢查台只在 Chrome 試過。「繪畫過程」需要支援 WebGPU 的瀏覽器。
- 骨架以 Spine 4.3 為準。Zipzi 不支援 Spine 的滑桿約束，匯入時工具會自動略過，並列出略過了哪些。
- Zipzi 仍在測試階段，請保留 Spine 資料夾做主檔。
- 角色用骨架綁定，不能匯出成 Live2D Cubism 格式。

## 使用的開源軟件與授權

這個專案用到以下開源軟件，感謝各位作者。

**包含在本倉庫內**

| 軟件 | 用在哪裏 | 授權 |
| --- | --- | --- |
| [Nibelle Studio](https://github.com/luern0313/Nibelle-Studio)<br>Copyright (c) 2026 luern0313 | `檢查台/`。以它的網頁編輯器和渲染引擎為基礎修改 | MIT，見 [LICENSE](檢查台/LICENSE)。引擎用到的 Rust 套件見 [THIRD-PARTY.txt](檢查台/THIRD-PARTY.txt) |
| [Meta Astryx](https://github.com/meta/astryx)<br>Copyright (c) 2026 Meta Platforms, Inc. | `檢查台/checker/astryx.css`。把它的設計數值和元件尺寸寫成普通 CSS | MIT，見 [ASTRYX-LICENSE.txt](檢查台/checker/ASTRYX-LICENSE.txt) |

對 Nibelle Studio 的主要修改：加入「拆分圖層」畫面和畫稿列表，改成分離式面板，換上 Astryx 外觀，加入過渡動畫，移除連去外部網站的腳本。

**需要另外安裝，不包含在本倉庫內**

| 軟件 | 用在哪裏 | 授權 |
| --- | --- | --- |
| [Zipzi SDK](https://github.com/getzipzi/zipzi-2d)（Python 套件 `zipzi`） | 輸出 `.zipzi` 和影片 | MIT |
| [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) | 打開和編輯 `.zipzi` | GPL-3.0-only |
| [NumPy](https://numpy.org)、[SciPy](https://scipy.org) | 圖像計算 | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | 讀寫圖片 | MIT-CMU |
| [OpenCV](https://opencv.org)（`opencv-python`） | 對位 | Apache-2.0，打包程式為 MIT |
| [psd-tools](https://github.com/psd-tools/psd-tools) | 讀取 PSD | MIT |
| [FFmpeg](https://ffmpeg.org) | 檢查影片 | LGPL-2.1 或以上，視乎版本可能是 GPL |

轉載或修改這個專案時，請保留以上軟件的版權聲明和授權文字。

Spine 是 Esoteric Software 的商業軟件。本倉庫只輸出它的 JSON 格式，不包含 Spine 編輯器或 Spine Runtimes，使用時請遵守它自己的授權。

## 本專案的授權

| 內容 | 授權 |
| --- | --- |
| 工具和文件：`tools/`、`references/`、`SKILL.md`、本頁文字，以及對檢查台的修改 | [MIT](LICENSE) |
| 範例插畫和圖層：`example_fox/`、`檢查台/data/`、`docs/images/` | 保留所有權利，見 [範例插畫與圖層的版權](LICENSE-ARTWORK.md) |
| 第三方軟件 | 按上面列出的原有授權 |

你可以自由使用和修改工具，用來做自己的圖。範例插畫只供試用工具時打開看，不可以轉載或商用。
