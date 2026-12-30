---
name: live-wallpaper-workflow
description: 將一張動漫插畫拆成可動圖層，修補被遮住的部分，在檢查台逐層核對，再輸出 Spine 通用資料夾和可在 Zipzi 開啟的 .zipzi，做成 Live2D 風格動態壁紙。用戶要求「拆分圖層」「做動態壁紙」「立繪拆分」「匯出 Spine」「用 Zipzi 開」，或要對另一張圖重複同一套流程時使用。
---

# 動態壁紙工作流

一張插畫 → 拆分圖層 → 修補 → 檢查 → Spine 資料夾和 `.zipzi` → 循環影片。

| 步驟 | 工具 | 輸出 | 詳細做法 |
| --- | --- | --- | --- |
| 1 拆分 | 任何支援參考圖和透明背景的生圖工具 | 圖層包 `pack/`、`部件清單.md` | [01-split.md](references/01-split.md) |
| 2 修補 | Nibelle（SVG，GPU 渲染） | 改好的圖層、`.nibl` 畫稿 | [02-nibelle.md](references/02-nibelle.md) |
| 3 檢查 | 檢查台 `index.html` | 用戶確認 | [03-check.md](references/03-check.md) |
| 4 動態 | Spine、Zipzi | `spine/`、`.zipzi`、MP4 | [04-motion.md](references/04-motion.md) |

開始前先讀 [pitfalls.md](references/pitfalls.md)。裏面每一條都真的出過錯。

## 開工前

1. 看原圖，列出部件表：會動的部件各一層，被遮住的部分要補畫完整。表的寫法見第 1 步。
2. 把部件表和預計生成張數給用戶看。用戶同意才開始生成。
3. 為這張圖開一個新資料夾，不要改動 `example_fox/`。那是完整範例，格式不清楚時對照它。

用戶已有分層 PSD 時，跳過第 1 步：

```bash
python3 -W ignore tools/wallpaper.py psd2pack 圖.psd 新圖/pack --canvas 2000x1125 --ppu 2 --meta 新圖/meta.json --original 原圖.png
```

## 主要指令

在本資料夾執行。全部子命令見 [tools/README.md](tools/README.md)。

```bash
# 第 1 步：檢查部件表、裁圖、寫好每件的提示詞
python3 -W ignore tools/wallpaper.py split plan 新圖/split_jobs.json
python3 -W ignore tools/wallpaper.py split prepare 新圖/split_jobs.json --out 新圖/pack

# 用生圖工具逐件生成，存成 新圖/pack/gen/<id>.png（透明背景）。然後對位、還原原圖像素、組成圖層包
python3 -W ignore tools/wallpaper.py split place 新圖/split_jobs.json --out 新圖/pack

# 部件清單和檢查台
python3 -W ignore tools/wallpaper.py parts 新圖/pack 新圖/部件清單.md
python3 -W ignore tools/wallpaper.py checker 新圖/pack 新圖/檢查台 --page 檢查台

# 用戶確認拆分之後，一次過做檢查台、Spine 資料夾、檢查和 .zipzi
export ZIPZI_PYTHON=<Zipzi 環境的 python>
python3 -W ignore tools/wallpaper.py all 新圖/pack 新圖/成品 --name <英文名> --seconds 30

# 出片，再查頭尾接不接得上
python3 -W ignore tools/wallpaper.py movie 新圖/成品/<英文名>.zipzi loop 新圖/成品/loop.mp4 --size 3840x2160
python3 -W ignore tools/wallpaper.py check-loop 新圖/成品/loop.mp4
```

## 每一步怎樣算完成

- **拆分**：`check-pack` 沒有錯誤；疊回去和原圖一樣；每層單獨看都沒有雜色、缺口和半截的邊。
- **修補**：修補位的線條粗細、銳利程度和旁邊一致；原圖看得見的像素沒有變。
- **檢查**：用戶看過檢查台並確認。沒有確認就不要開始第 4 步。
- **動態**：`check-spine` 沒有錯誤；`.zipzi` 重開後動作齊全；`check-loop` 通過；自己打開影片看過，動作最大那幾格沒有露底。

## 不可以做的事

- 沒有用戶同意，不要開始生成。
- 不要讀取、顯示或存放任何密鑰。
- 不要覆蓋用戶的檔案和正在開啟的專案，尤其是 `.spine`、`.zipzi`、`.psd`。改版另存新檔名。
- 不要用模糊或羽化遮掩接縫。線條要保持銳利。
