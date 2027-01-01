# 動態壁紙工作流

[简体中文](README.md) | **繁體中文** | [English](README.en.md)

將一張動漫插畫拆分成可以活動的圖層，補畫被遮住的部分，逐層檢查，再輸出 Spine 資料夾、Zipzi 專案和首尾相接的循環影片。

![狐耳角色的 30 秒循環動態壁紙](docs/images/wallpaper.webp)

上面的動態壁紙由一張靜態插畫製作而成。它的圖層包、骨架、Zipzi 專案和畫稿都在 [`example_fox/`](example_fox)，可以直接打開查看。

| 圖層 | 骨骼 | 動作 | 補畫畫稿 | 循環 |
| --- | --- | --- | --- | --- |
| 141 層，分 9 個資料夾 | 307 根，另有 62 個物理約束 | 16 個 | 7 份 `.nibl` | 30 秒，首尾相接 |

## 目錄

- [流程](#流程)
- [第 1 步：拆分](#第-1-步拆分)
- [第 2 步：修補](#第-2-步修補)
- [第 3 步：檢查](#第-3-步檢查)
- [第 4 步：動態](#第-4-步動態)
- [快速開始](#快速開始)
- [處理自己的圖片](#處理自己的圖片)
- [在 Zipzi 裡微調骨架](#在-zipzi-裡微調骨架)
- [命令一覽](#命令一覽)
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
  B --> C[2 修補<br>用 SVG 重畫線條和光效]
  C --> D[3 檢查<br>在網頁中逐層查看]
  D -- 有問題 --> C
  D -- 確認 --> E[4 動態<br>建立骨架、綁定網格]
  E --> F[Spine 資料夾]
  E --> G[Zipzi 專案]
  G --> H[循環 MP4]
```

每一步的詳細做法在 [`references/`](references)。製作狐耳角色時遇到的錯誤和解決方法，記錄在 [常見錯誤](references/pitfalls.md)。

## 第 1 步：拆分

會動的部件各佔一層。眼睛會分成眉毛、睫毛、雙眼皮、高光、瞳孔、眼白、眼白陰影和眼袋，頭髮每束一層，前景每朵花一層。

![部分部件：臉、頭髮、眼睛、鈴鐺、衣袖、花、蝴蝶和雲](docs/images/parts.zh-Hant.webp)

眼睛的拆分最細。下面從眼白開始，逐層疊加到完整的左眼：

| 眼白 | 眼白陰影 | 瞳孔 | 高光 |
| --- | --- | --- | --- |
| ![眼白](docs/images/eye_1.webp) | ![眼白陰影](docs/images/eye_2.webp) | ![瞳孔](docs/images/eye_3.webp) | ![高光](docs/images/eye_4.webp) |
| **眼袋** | **睫毛** | **雙眼皮** | **眉毛** |
| ![眼袋](docs/images/eye_5.webp) | ![睫毛](docs/images/eye_6.webp) | ![雙眼皮](docs/images/eye_7.webp) | ![眉毛](docs/images/eye_8.webp) |

部件活動時會露出後面的內容，因此被遮住的部分要補畫完整。移除人物之後，背景仍然是一張完整的畫，後髮和花田也是如此。

![原圖、只留背景、只留頭髮耳朵和鈴鐺、只留前景花田](docs/images/fill.zh-Hant.webp)

下面左邊是完成的圖層，右邊用綠色標出原圖中被遮住、需要補畫的範圍：

| 圖層 | 補畫範圍 |
| --- | --- |
| ![雙腿：被花、葉子和圍裙遮住](docs/images/part_legs.webp)<br>雙腿：被花、葉子和圍裙遮住 | ![補畫範圍：雙腿：被花、葉子和圍裙遮住](docs/images/painted_legs.webp) |
| ![上身：被頭、蝴蝶結、珠鏈和手臂遮住](docs/images/part_torso.webp)<br>上身：被頭、蝴蝶結、珠鏈和手臂遮住 | ![補畫範圍：上身：被頭、蝴蝶結、珠鏈和手臂遮住](docs/images/painted_torso.webp) |
| ![後髮：被臉和身體遮住](docs/images/part_hair.webp)<br>後髮：被臉和身體遮住 | ![補畫範圍：後髮：被臉和身體遮住](docs/images/painted_hair.webp) |
| ![雲：被人物和樹叢遮住](docs/images/part_cloud.webp)<br>雲：被人物和樹叢遮住 | ![補畫範圍：雲：被人物和樹叢遮住](docs/images/painted_cloud.webp) |

工具負責前後兩個階段，中間的補畫可以使用任何支援參考圖和透明背景的生圖工具：

1. `split prepare` 按部件表裁出每一張局部圖，並寫好提示詞。
2. 用生圖工具逐件生成，把結果放進 `gen/`。
3. `split place` 把結果對齊到原位。原圖中可見的部分使用原圖像素，只有被遮住的部分使用生成的內容。

同一個部件在這三個階段的樣子：

| 裁出的局部圖 | 紅色標記需要的部件 | 完成的圖層 |
| --- | --- | --- |
| ![瀏海 - 裁出的局部圖](docs/images/cut_bang_1.webp) | ![瀏海 - 紅色標記需要的部件](docs/images/cut_bang_2.webp) | ![瀏海 - 完成的圖層](docs/images/cut_bang_3.webp) |
| ![紅袖口 - 裁出的局部圖](docs/images/cut_cuff_1.webp) | ![紅袖口 - 紅色標記需要的部件](docs/images/cut_cuff_2.webp) | ![紅袖口 - 完成的圖層](docs/images/cut_cuff_3.webp) |
| ![後面的腿 - 裁出的局部圖](docs/images/cut_legb_1.webp) | ![後面的腿 - 紅色標記需要的部件](docs/images/cut_legb_2.webp) | ![後面的腿 - 完成的圖層](docs/images/cut_legb_3.webp) |

全部完成後，從底到頂逐層疊回原位，就能還原整張畫：

![從背景開始，逐層疊加到完整畫面](docs/images/stack.webp)

全部 141 層的名稱和製作方式見 [部件清單](example_fox/部件清单.md)，提示詞和部件表寫法見 [第 1 步詳解](references/01-split.md)。

## 第 2 步：修補

線條、髮絲邊緣和光效等需要保持銳利的內容，改用 [Nibelle](https://github.com/luern0313/Nibelle-Studio) 繪製成 SVG，再用 GPU 渲染。畫稿和原圖使用同一個座標系，可以直接疊放到原位。

修補前後的對比：

| 修補前 | 修補後 |
| --- | --- |
| ![修補前 - 瞳孔：紋理模糊，改為清晰的菱形紋理和高光](docs/images/before_eyes.webp)<br>瞳孔：紋理模糊，改為清晰的菱形紋理和高光 | ![修補後 - 瞳孔：紋理模糊，改為清晰的菱形紋理和高光](docs/images/after_eyes.webp) |
| ![修補前 - 雙腿：移除黏在腿上的花瓣，補回皮膚和邊線](docs/images/before_legs.webp)<br>雙腿：移除黏在腿上的花瓣，補回皮膚和邊線 | ![修補後 - 雙腿：移除黏在腿上的花瓣，補回皮膚和邊線](docs/images/after_legs.webp) |
| ![修補前 - 腳環：移除雜物，重畫鈴鐺的掛環](docs/images/before_ankle.webp)<br>腳環：移除雜物，重畫鈴鐺的掛環 | ![修補後 - 腳環：移除雜物，重畫鈴鐺的掛環](docs/images/after_ankle.webp) |

| 補畫畫稿 | 播放繪畫過程 |
| --- | --- |
| ![在檢查台打開補畫畫稿](docs/images/painting.webp) | ![逐筆播放補畫過程，下方以淡色顯示完成圖](docs/images/playback.webp) |

| 臉部畫稿：平塗、腮紅和眉毛 | 環境光畫稿：光斑、星光和流星 |
| --- | --- |
| ![臉部畫稿：平塗、腮紅和眉毛](docs/images/ui_face.webp) | ![環境光畫稿：光斑、星光和流星](docs/images/ui_light.webp) |

詳細做法見 [第 2 步詳解](references/02-nibelle.md)。

## 第 3 步：檢查

檢查台是一個離線網頁，雙擊 `检查台/index.html` 即可打開，無需安裝，也無需聯網。介面使用簡體中文，下文的按鈕名稱與介面一致。

![檢查台操作：分層展開、單獨查看一層、打開選單、切換到繪畫過程](docs/images/checker.webp)

| 分層展開 | 單獨查看一層 |
| --- | --- |
| ![從側面查看每一層的前後順序](docs/images/explode.webp) | ![單獨查看左瞳孔，右側列出大小、位置和製作方式](docs/images/solo.webp) |

拖動畫面可以改變觀察角度：

![分層展開後左右轉動，查看各層的前後距離](docs/images/ui_turn.webp)

「拆分图层」畫面用於檢查拆分是否正確：

| 按鈕 | 快速鍵 | 用途 |
| --- | --- | --- |
| 选择部件 | <kbd>V</kbd> | 點擊畫面中的部件，右側顯示它的名稱、大小、位置和製作方式 |
| 单独查看 | <kbd>S</kbd> | 只顯示選中的圖層，查找雜色、缺口和殘缺的邊緣 |
| 对比原图 | <kbd>C</kbd> | 在疊合畫面和原圖之間切換，畫面不應該跳動 |
| 分层展开 | <kbd>E</kbd> | 從側面查看每一層的前後順序，可以拖動改變角度 |
| 上一层、下一层 | <kbd>↑</kbd> <kbd>↓</kbd> | 逐層檢查 |
| 适应画面 | <kbd>F</kbd> | 恢復顯示完整畫面 |

底色可以選擇格子、白色或深色。深色底最容易看出雜色和白邊，格子底最容易看出缺口。圖層可以按製作方式篩選：原圖、AI 補畫、Nibelle、程式。

把全部圖層疊起來，應該與原圖一致。`check-pack` 會輸出放大 10 倍的差異圖，越亮的地方差別越大。示例中的亮處，是修補過的瞳孔、花瓣和線條：

| 原圖 | 圖層疊合 | 差異 |
| --- | --- | --- |
| ![原圖](docs/images/compare_original.webp) | ![圖層疊合](docs/images/compare_stacked.webp) | ![差異](docs/images/compare_diff.webp) |

「绘画过程」畫面可以打開補畫的 `.nibl` 畫稿，從第一筆播放到完成，也可以調整筆刷，再匯出 PNG 或分層 PSD。

| 深色底：檢查髮絲邊緣有沒有雜色 | 超出畫面的部分也要畫完整 |
| --- | --- |
| ![深色底：檢查髮絲邊緣有沒有雜色](docs/images/ui_dark_hair.webp) | ![超出畫面的部分也要畫完整](docs/images/ui_info_leg.webp) |
| **按製作方式篩選圖層** | **選單列出全部功能和快速鍵** |
| ![按製作方式篩選圖層](docs/images/ui_filter.webp) | ![選單列出全部功能和快速鍵](docs/images/ui_menu.webp) |
| **深色介面** | **查看和調整每一支筆刷** |
| ![深色介面](docs/images/ui_night.webp) | ![查看和調整每一支筆刷](docs/images/ui_brush.webp) |
| **拆分成分層 PSD** | **匯出 PNG** |
| ![拆分成分層 PSD](docs/images/ui_psd.webp) | ![匯出 PNG](docs/images/ui_export.webp) |

逐層檢查的內容見 [第 3 步詳解](references/03-check.md)。

## 第 4 步：動態

![狐耳角色的骨架疊加在原圖上](docs/images/rig.webp)

頭髮、衣服和雙腿使用網格變形。每個三角形的顏色，代表對它影響最大的骨骼：

| 頭髮、耳朵和飄帶的網格 | 雙腿和圍裙的網格 |
| --- | --- |
| ![頭髮、耳朵和飄帶的網格](docs/images/mesh_hair.webp) | ![雙腿和圍裙的網格](docs/images/mesh_legs.webp) |

有兩種做法：

- **自動骨架**：在圖層中寫一小段 `motion`，工具會建立骨架、綁定網格，並生成一個循環動作。適合頭髮、花、雲和花瓣會動，而人物只有輕微擺動的壁紙。
- **手工骨架**：人物需要轉頭、眨眼、說話或伸手時，自行編寫骨架 JSON，再交給工具整理和檢查。狐耳角色用的是這一種。

`motion` 有五種：

| 種類 | 適用部件 | 示例 |
| --- | --- | --- |
| `chain` | 長髮、飄帶、流蘇 | `{"type":"chain","root":[493,283],"tip":[200,724],"segments":4,"swing":5,"turns":6}` |
| `rotate` | 花、樹葉、耳朵、鈴鐺 | `{"type":"rotate","pivot":[58,923],"swing":1.4,"turns":5}` |
| `float` | 雲、蝴蝶 | `{"type":"float","dx":18,"dy":2,"turns":1}` |
| `breathe` | 上身 | `{"type":"breathe","pivot":[720,720],"sx":0.004,"sy":0.008,"turns":8}` |
| `fall` | 花瓣 | `{"type":"fall","dx":-700,"dy":1000,"spin":200,"turns":2}` |

`turns` 是一次循環中運行的圈數，必須是整數，首尾才能銜接。擺動幅度參考和手工骨架的要點見 [第 4 步詳解](references/04-motion.md)。

五種動作的實際效果，全部由自動骨架生成：

| `chain`：長髮和飄帶 | `rotate`：花 |
| --- | --- |
| ![長髮和飄帶擺動](docs/images/motion_chain.webp) | ![花左右搖擺](docs/images/motion_rotate.webp) |
| **`float`：雲和蝴蝶** | **`breathe`：上身** |
| ![雲和蝴蝶浮動](docs/images/motion_float.webp) | ![上身呼吸](docs/images/motion_breathe.webp) |
| **`fall`：花瓣** |  |
| ![花瓣飄落](docs/images/motion_fall.webp) |  |

手工骨架可以做出更複雜的動作。以下都來自示例的 `fox_girl.zipzi`：

| 眨眼 | 說話 |
| --- | --- |
| ![眨眼](docs/images/act_blink.webp) | ![說話](docs/images/act_talk.webp) |
| **微笑** | **環顧四周** |
| ![微笑](docs/images/act_smile.webp) | ![環顧四周](docs/images/act_look.webp) |
| **蝴蝶停在手指上** | **花瓣飄過人物前面** |
| ![蝴蝶停在手指上](docs/images/act_butterfly.webp) | ![花瓣飄過人物前面](docs/images/act_petals.webp) |
| **雲循環（加速播放）** |  |
| ![雲循環（加速播放）](docs/images/act_cloud.webp) |  |

30 秒循環中的六個畫面。最後一個畫面與第一個畫面銜接，重複播放時沒有跳動：

| 0 秒 | 6 秒 | 12 秒 |
| --- | --- | --- |
| ![0 秒](docs/images/loop_1.webp) | ![6 秒](docs/images/loop_2.webp) | ![12 秒](docs/images/loop_3.webp) |
| **18 秒** | **24 秒** | **最後一幀** |
| ![18 秒](docs/images/loop_4.webp) | ![24 秒](docs/images/loop_5.webp) | ![最後一幀](docs/images/loop_6.webp) |

## 快速開始

```bash
git clone --depth 1 https://github.com/davidd4242/live-wallpaper-workflow.git
cd live-wallpaper-workflow
```

以上命令只下載最新版本，連同示例和圖片約 170 MB。下載後可以先查看完成品，以下三項都無需編寫程式：

| 內容 | 打開方法 |
| --- | --- |
| 141 層拆分和 7 份畫稿 | 用 Chrome 打開 `检查台/index.html` |
| 會動的角色 | 在 [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) 選擇 文件 → 打开…，打開 `example_fox/fox_girl.zipzi`，再雙擊左下角的「壁纸待机30秒」或「循环30秒落花」播放 |
| 骨架 | 把 `example_fox/spine/` 複製到全英文路徑，在 Spine 4.3 中用「匯入資料」（Import Data）選擇 `fox_girl.json`。步驟見該資料夾中的 `导入步骤.txt` |

### 安裝工具

需要 Python 3.9 或以上版本：

```bash
python3 -m pip install -r requirements.txt
```

輸出 `.zipzi` 和影片，以及微調骨架時，還需要一個獨立的 Zipzi 環境。它只支援 Python 3.14，兩個套件都要安裝。檢查影片時，`PATH` 中需要有 `ffmpeg`。

```bash
uv venv --python 3.14 ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python "zipzi[inspection]==0.10.0a1" zipzi-native==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

### 用示例試運行

```bash
python3 -W ignore tools/wallpaper.py check-pack example_fox/pack --diff-out try/diff.png
python3 -W ignore tools/wallpaper.py checker example_fox/pack try/checker --page 检查台
```

完成後打開 `try/checker/index.html`。

`check-pack` 會通過，同時列出兩項警告，這是正常的：飄浮光點本來就是分散的小點；示例修補過瞳孔、花瓣和線條，因此疊合結果與原圖略有差別。

## 處理自己的圖片

### 從一張插畫開始

1. 參考 [`split_jobs.example.json`](references/split_jobs.example.json) 編寫一份部件表，存成 `my_art/split_jobs.json`。
2. 檢查部件表，裁圖並寫好提示詞：

   ```bash
   python3 -W ignore tools/wallpaper.py split plan my_art/split_jobs.json
   python3 -W ignore tools/wallpaper.py split prepare my_art/split_jobs.json --out my_art/pack
   ```

3. 打開檢查台，點選右上角的「生图设置」，選擇 UPdream、TapNow 或自己的 API，登入並選好模型：

   ```bash
   python3 tools/wallpaper.py studio
   ```

   然後逐件生成。第一條只列出件數和預估費用，第二條才會開始生成並扣費：

   ```bash
   python3 -W ignore tools/wallpaper.py split generate my_art/split_jobs.json --out my_art/pack
   python3 -W ignore tools/wallpaper.py split generate my_art/split_jobs.json --out my_art/pack --yes
   ```

   也可以用其他生圖工具，存成 `my_art/pack/gen/<id>.png` 或 `.webp`，背景要透明。
4. 對位並組成圖層包，然後打開 `my_art/pack/compare.png` 查看疊合效果：

   ```bash
   python3 -W ignore tools/wallpaper.py split place my_art/split_jobs.json --out my_art/pack
   ```

### 從分層 PSD 開始

```bash
python3 -W ignore tools/wallpaper.py psd2pack art.psd my_art/pack --canvas 2000x1125 --ppu 2
```

`--canvas` 是畫布的座標大小，`--ppu` 是每個座標單位對應的像素數。例如 4000 × 2250 的 PSD，可以寫 `2000x1125` 和 `2`。

### 檢查、建立骨架、匯出影片

```bash
# 先檢查拆分
python3 -W ignore tools/wallpaper.py checker my_art/pack my_art/checker --page 检查台

# 確認之後，一次輸出檢查台、Spine 資料夾和 .zipzi
python3 -W ignore tools/wallpaper.py all my_art/pack my_art/out --name mychar --seconds 30

# 匯出影片，再檢查首尾是否銜接
python3 -W ignore tools/wallpaper.py movie my_art/out/mychar.zipzi loop my_art/out/loop.mp4 --size 3840x2160
python3 -W ignore tools/wallpaper.py check-loop my_art/out/loop.mp4
```

### 交給 AI 代理處理

[`SKILL.md`](SKILL.md) 是寫給 AI 代理的完整步驟，包括每一步的完成標準。把整個資料夾和插畫交給支援 Skill 的代理（例如 Claude Code），要求它「按照 SKILL.md 處理這張圖」。它會先列出部件表和需要生成的張數，確認後才開始。

## 在 Zipzi 裡微調骨架

![骨架預覽：選中全部長髮，一起調整物理數值](docs/images/ui_rig.webp)

做好的 `.zipzi` 可以繼續調整頭髮的軟硬、風、骨骼角度等數值。有兩種方法，改的都是 Zipzi Editor 裡正打開的檔案，可以復原。先打開 Zipzi Editor 和要調的檔案，並按[安裝工具](#安裝工具)設定好 `ZIPZI_PYTHON`。

**在網頁裡調**

```bash
$ZIPZI_PYTHON -I tools/zipzi_live.py
```

瀏覽器會打開「骨架预览」。點選骨骼，或搜尋「长发」再按「全选结果」，然後拖動滑桿。幾秒後會按 Zipzi 的計算結果重新播放，也可以左右對比改動前後。

**讓 Claude Code 調**

在本資料夾執行一次，然後開一個新對話：

```bash
claude mcp add zipzi -- "$ZIPZI_PYTHON" -I "$PWD/tools/zipzi_mcp.py"
```

之後可以直接說「把長髮放軟一點，量一下擺幅，再出一張圖給我看」。

滿意後用「另存为」存成新檔案。已有的檔案不會被覆蓋。另存後，Zipzi 會改為打開新檔案。

## 命令一覽

| 命令 | 用途 |
| --- | --- |
| `split plan` | 檢查部件表，列出需要生成的張數 |
| `split prepare` | 裁圖、畫標記、寫提示詞 |
| `split generate` | 按生圖設定逐件生成，加 `--yes` 才會開始 |
| `split place` | 對位、還原原圖像素、組成圖層包 |
| `studio` | 在本機打開檢查台，可以使用生圖設定 |
| `psd2pack` | 把分層 PSD 轉成圖層包 |
| `check-pack` | 檢查檔案、尺寸、剪貼、雜點和疊合誤差 |
| `parts` | 輸出部件清單（Markdown 和 CSV） |
| `checker` | 輸出檢查台 |
| `spine` | 自動建立骨架，或整理手工骨架 |
| `check-spine` | 檢查骨架、權重、圖片和循環 |
| `zipzi` | 匯入 Zipzi，存檔後重新打開核對 |
| `movie` | 由 `.zipzi` 輸出循環 MP4 |
| `check-loop` | 檢查影片首尾是否銜接 |
| `all` | 依次執行從 `check-pack` 到 `zipzi` 的步驟 |

以上命令都透過 `tools/wallpaper.py` 執行。`tools/zipzi_live.py` 和 `tools/zipzi_mcp.py` 要用 Zipzi 環境的 Python 單獨執行。全部選項見 [工具說明](tools/README.md)。

## 圖層包格式

所有工具都以圖層包為中心。它是一個普通資料夾：

```text
pack/
  layers.json          圖層順序、位置、混合模式、製作方式和動作
  original.webp        原圖
  layers/<id>.png      每層一張透明圖
  drawings/<id>.nibl   補畫的畫稿，可以省略
```

`layers.json` 中每一層的寫法：

```json
{
  "id": "iris_l", "name": "左瞳孔", "group": "脸和眼睛",
  "file": "layers/iris_l.png", "x": 582, "y": 249, "w": 31, "h": 31,
  "blend": "normal", "hidden": false, "clip": "eye_white_l",
  "made": ["original", "generated"]
}
```

圖層從底到頂排列，位置使用原圖座標。`clip` 是剪貼到的圖層，`made` 記錄圖層的製作方式。

## 專案結構

```text
README.md           簡體中文說明，另有繁體（README.zh-Hant.md）和英文（README.en.md）
SKILL.md            寫給 AI 代理的完整步驟
LICENSE             工具和文件的 MIT 授權
LICENSE-ARTWORK.md  示例插畫和圖層的版權
requirements.txt    工具需要的 Python 套件
references/         每一步的詳細做法、部件表示例、常見錯誤
tools/              轉檔和檢查工具，入口是 wallpaper.py
检查台/             離線檢查網頁，內含狐耳角色的資料
骨架预览/           微調骨架的網頁，由 tools/zipzi_live.py 打開
example_fox/        完整示例：圖層包、部件清單、Spine 資料夾、Zipzi 專案
docs/images/        本頁的圖片
```

## 已知限制

- 檢查台只在 Chrome 中測試過。「绘画过程」需要支援 WebGPU 的瀏覽器。
- 骨架以 Spine 4.3 為準。Zipzi 不支援 Spine 的滑桿（slider）約束，匯入時工具會自動略過，並列出略過了哪些。
- Zipzi 仍在測試階段，請保留 Spine 資料夾作為主檔案。
- 微調骨架只在 macOS 和狐耳角色上測試過。網頁可以調物理數值和骨骼初始位置，不能新增骨骼、改網格或改關鍵影格。
- 角色用骨架綁定，不能匯出成 Live2D Cubism 格式。

## 使用的開源軟件與授權

本專案使用了以下開源軟件，感謝各位作者。

**包含在本倉庫內**

| 軟件 | 用途 | 授權 |
| --- | --- | --- |
| [Nibelle Studio](https://github.com/luern0313/Nibelle-Studio)<br>Copyright (c) 2026 luern0313 | `检查台/`，以它的網頁編輯器和渲染引擎為基礎修改 | MIT，見 [LICENSE](检查台/LICENSE)。引擎用到的 Rust 套件見 [THIRD-PARTY.txt](检查台/THIRD-PARTY.txt) |
| [Meta Astryx](https://github.com/meta/astryx)<br>Copyright (c) 2026 Meta Platforms, Inc. | `检查台/checker/astryx.css` 和 `骨架预览/astryx.css`，把它的設計數值和元件尺寸寫成普通 CSS | MIT，見 [ASTRYX-LICENSE.txt](检查台/checker/ASTRYX-LICENSE.txt) |

對 Nibelle Studio 的主要修改：加入「拆分图层」畫面和畫稿列表，改成分離式面板，換上 Astryx 外觀，加入過渡動畫，移除連接外部網站的腳本。

**需要另外安裝，不包含在本倉庫內**

| 軟件 | 用途 | 授權 |
| --- | --- | --- |
| [Zipzi SDK](https://github.com/getzipzi/zipzi-2d)（Python 套件 `zipzi` 和 `zipzi-native`） | 輸出 `.zipzi` 和影片，微調骨架 | MIT |
| [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) | 打開和編輯 `.zipzi` | GPL-3.0-only |
| [NumPy](https://numpy.org)、[SciPy](https://scipy.org) | 圖像計算 | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | 讀寫圖片 | MIT-CMU |
| [OpenCV](https://opencv.org)（`opencv-python`） | 對位 | Apache-2.0，打包程式為 MIT |
| [psd-tools](https://github.com/psd-tools/psd-tools) | 讀取 PSD | MIT |
| [FFmpeg](https://ffmpeg.org) | 檢查影片 | LGPL-2.1 或以上版本，部分編譯版本為 GPL |

轉載或修改本專案時，請保留以上軟件的版權聲明和授權文字。

Spine 是 Esoteric Software 的商業軟件。本倉庫只輸出它的 JSON 格式，不包含 Spine 編輯器或 Spine Runtimes，使用時請遵守其授權條款。

## 本專案的授權

| 內容 | 授權 |
| --- | --- |
| 工具和文件：`tools/`、`references/`、`SKILL.md`、本頁文字，以及對檢查台的修改 | [MIT](LICENSE) |
| 示例插畫和圖層：`example_fox/`、`检查台/data/`、`docs/images/` | 保留所有權利，見 [示例插畫與圖層的版權](LICENSE-ARTWORK.md) |
| 第三方軟件 | 按上面列出的原有授權 |

你可以自由使用和修改這些工具，處理自己的圖片。示例插畫僅供試用工具時查看，不得轉載或商用。
