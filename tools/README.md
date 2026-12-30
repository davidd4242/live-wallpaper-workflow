# 動態壁紙後端工具（`wallpaper.py`）

離線 Python 工具組，負責把分層 PSD／圖層包轉換成檢查台資料、Spine 4.3 通用專案資料夾、Zipzi 專案檔、循環影片與接駁檢查。

## 環境需求

1. **主程式 Python（3.9+）**：需要 `numpy`、`Pillow`、`opencv-python`、`scipy`、`psd-tools`。
   執行方式：
   ```bash
   python3 -W ignore wallpaper.py <子命令> [選項]
   ```
2. **Zipzi 獨立 Python（僅 `zipzi`、`movie`、`all` 需要）**：
   透過 `--zipzi-python <路徑>` 或環境變數 `ZIPZI_PYTHON` 指定，主程式會用 `python -I` 子行程呼叫。
   若尚未建立 Zipzi 環境：
   ```bash
   uv venv /path/to/zipzi_env
   uv pip install --python /path/to/zipzi_env/bin/python zipzi==0.10.0a1
   export ZIPZI_PYTHON=/path/to/zipzi_env/bin/python
   ```
3. **影片解碼（`check-loop`）**：使用 `PATH` 中的 `ffmpeg`。
4. **生圖工具（僅 `split` 流程中間步驟需要）**：本工具組完全離線、不含內置生圖介面；`split prepare` 產出裁圖與提示詞後，可用任意支援透明背景的生圖工具生成 `<WORKDIR>/gen/<id>.png`（或 `.webp`），再由 `split place` 對位成圖層包。

## 模組結構

- `wallpaper.py`：主 CLI 入口（含 `split` 轉交與全部 10 個子命令）
- `split_job.py`：第一步「拆分」工具（`plan`、`prepare`、`place`）
- `pack_tools.py`：`psd2pack`、`check-pack`、`parts`、`checker`
- `spine_tools.py`：`spine`（自動起骨 + `--rig` 整理、網格繞向與骨序正規化）
- `spine_check.py`：`check-spine`（8 項骨架與動作驗證）
- `zipzi_bridge.py` + `_zipzi_worker.py`：`zipzi`、`movie`、`check-loop`
- `test_wallpaper.py`：以小型合成圖層包執行的自動化測試

## 子命令用法

### 0. `split`（轉交 `split_job.py`）：拆分裁圖與對位成圖層包
```bash
# 檢查 split_jobs.json 格式並列出部件表與預計生成張數
python3 -W ignore wallpaper.py split plan jobs.json [--no-source]

# 依 resolution 裁出白底輸入圖、紅色標記圖與完整提示詞至 <WORKDIR>/in/
python3 -W ignore wallpaper.py split prepare jobs.json --out WORKDIR [--only id,...]

# （外部步驟）使用任意生圖工具依 <WORKDIR>/in/ 生成透明背景部件，結果存為 <WORKDIR>/gen/<id>.png（或 .webp）

# ECC 對位、還原原圖可見像素、輸出 layer-pack/1 圖層包與 compare.png
python3 -W ignore wallpaper.py split place jobs.json --out WORKDIR
```
- `prepare` 完成時會列出每件部件的輸入裁圖、提示詞路徑與目標存檔名。
- `place` 支援 `.png` 與 `.webp`，以及尺寸與裁圖不同但比例相符的結果圖；若有缺檔會一次列出所有欠缺項目並以退出碼 `1` 停止；透明部件若完全不含透明像素會輸出警告。

### 1. `psd2pack`：PSD 轉圖層包
```bash
python3 -W ignore wallpaper.py psd2pack IN.psd PACK \
  --canvas 2000x1125 --ppu 2 [--meta meta.json] [--original ref.png]
```
- 讀取 PSD 全部圖層（Pascal 名作為英文 `id`、`luni` 作為中文 `name`、最近一層資料夾作為 `group`、混合模式、隱藏、剪貼與由底到頂次序）。
- 縮放全程於預乘 Alpha 空間並對齊目標像素格，避免白邊黑邊與半像素偏移。
- 若未傳 `--original`，會自動擷取 PSD 內置合成圖存為無損 `original.webp`。

### 2. `check-pack`：檢查圖層包
```bash
python3 -W ignore wallpaper.py check-pack PACK [--reference ref.png] [--diff-out diff.png]
```
- 檢查項目：檔案齊全、`id` 不重複、`clip` 目標存在且在下方、圖片像素與 `w/h` 吻合、完全透明圖層（警告）、離主體遙遠的零星雜點（僅報告不自動刪）、疊合還原與 `original`/`--reference` 誤差（平均差、p99，另存差異圖）。
- 有錯誤結束碼 `1`，僅有警告結束碼 `0`。

### 3. `parts`：輸出部件清單
```bash
python3 -W ignore wallpaper.py parts PACK OUT.md
```
- 依資料夾列出中文名、ID、製作方式、混合模式、剪貼目標、預設隱藏，同時產生同名 UTF-8 BOM `.csv`。

### 4. `checker`：輸出檢查台資料檔或即開即用頁面
```bash
python3 -W ignore wallpaper.py checker PACK OUTDIR [--quality 90] [--page 檢查台資料夾]
```
- 不加 `--page`：產生 `OUTDIR/project.js`（`window.SPLIT_PROJECT={...}`，帶 `visible`／`motion`）與 `OUTDIR/drawings/<id>.js`。
- 加上 `--page`：將頁面資料夾複製到 `OUTDIR`（不複製原 `data/`），並將 `project.js` 與 `drawings/` 寫入 `OUTDIR/data/`，雙擊 `OUTDIR/index.html` 即可離線檢視。

### 5. `spine`：產生或整理 Spine 4.3 通用資料夾
```bash
# 由圖層包自動起骨
python3 -W ignore wallpaper.py spine PACK OUTDIR [--name wallpaper] [--seconds 30]

# 整理人手綁好的骨架（不改動任何數值）
python3 -W ignore wallpaper.py spine OUTDIR --rig RIG.json --images DIR [--name wallpaper]
```
- 產出 `OUTDIR/<name>.json`、`OUTDIR/images/`、`OUTDIR/匯入步驟.txt`（全部檔名與路徑皆純 ASCII）。
- 剪貼層自動取底層 Alpha 輪廓簡化（`<= 40` 點、顏色 alpha `00`、`end` 指向最後一個被剪插槽）。
- 支援五種 `motion`（未寫視為 `still`），`turns` 須為正整數：
  - `rotate`：`{"type":"rotate","pivot":[x,y],"swing":6,"turns":2,"phase":0}`
  - `chain`：`{"type":"chain","root":[x0,y0],"tip":[x1,y1],"segments":4,"swing":10,"turns":2,"phase":0}`（加權網格 `<= 6x16`、相鄰兩骨線性權重、越近尾擺幅越大且相位越遲）
  - `float`：`{"type":"float","dx":12,"dy":8,"turns":1,"phase":0}`
  - `breathe`：`{"type":"breathe","pivot":[x,y],"sx":0.02,"sy":0.03,"turns":2,"phase":0}`
  - `fall`：`{"type":"fall","dx":-200,"dy":1125,"spin":360,"turns":2}`（保證飛出畫面外才跳回畫面外起點，絕不突然出現或消失）

### 6. `check-spine`：檢查 Spine 4.3 資料夾
```bash
python3 -W ignore wallpaper.py check-spine FOLDER
```
- 檢查父骨先於子骨、全部引用存在、圖片存在且尺寸吻合、權重總和 = 1、同一網格骨頭次序一致、無科學記號數字（如 `e-05`）、循環動作頭尾關鍵格相同、檔名全 ASCII。

### 7. `zipzi`：匯入 Zipzi 並重開核對
```bash
python3 -W ignore wallpaper.py zipzi FOLDER OUT.zipzi [--force] [--zipzi-python PATH]
```
- 若骨架含 `type=slider` 約束，會複製至暫存檔去除該約束後匯入（不修改原檔），並列出已去除的約束名稱。
- 匯入、存檔後會關閉再重開核對動作與網格數目，並列印全部警告。輸出檔若已存在預設拒絕覆蓋，除非加上 `--force`。

### 8. `movie`：由 `.zipzi` 算圖輸出循環 MP4
```bash
python3 -W ignore wallpaper.py movie IN.zipzi 動作名 OUT.mp4 \
  [--size 3840x2160 --fps 30 --seconds 30 --roi x0,y0,x1,y1] [--force]
```
- 物理先預熱一整圈，再錄製第二圈；未指定 `--roi` 時自動由專案畫布／網格範圍計算。

### 9. `check-loop`：檢查 MP4 尾→頭無縫接駁
```bash
python3 -W ignore wallpaper.py check-loop OUT.mp4
```
- 比較尾→頭差異與鄰格中位數／p99（含全畫面與 40×40 局部區塊），接駁失敗時結束碼為 `1`。

### 10. `all`：一鍵串接流程
```bash
python3 -W ignore wallpaper.py all PACK OUTDIR [--name wallpaper] [--seconds 30] [--page 檢查台資料夾] [--force]
```
- 依序執行 `check-pack` → `checker`（預設取 `tools/` 旁的 `檢查台/` 輸出即開即用的 `<OUTDIR>/檢查台/`）→ `spine` → `check-spine` → `zipzi`，任何一步失敗即刻中止。

## 執行自動化測試
```bash
python3 -W ignore test_wallpaper.py
```
