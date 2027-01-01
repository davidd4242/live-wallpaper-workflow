# Live Wallpaper Workflow

[简体中文](README.md) | [繁體中文](README.zh-Hant.md) | **English**

Split an anime illustration into movable layers, paint in the parts that were hidden, check every layer, then export a Spine folder, a Zipzi project and a seamlessly looping video.

![A 30-second looping live wallpaper of a fox-eared character](docs/images/wallpaper.webp)

The live wallpaper above was made from one still illustration. Its layer pack, rig, Zipzi project and drawings are all in [`example_fox/`](example_fox), ready to open.

| Layers | Bones | Animations | Repair drawings | Loop |
| --- | --- | --- | --- | --- |
| 141, in 9 folders | 307, plus 62 physics constraints | 16 | 7 `.nibl` files | 30 seconds, seamless |

The checker's interface, the detailed guides and the messages printed by the tools are in Simplified Chinese. Where a Chinese name matters, this page gives it with a translation.

## Contents

- [How it works](#how-it-works)
- [Step 1: Split](#step-1-split)
- [Step 2: Repair](#step-2-repair)
- [Step 3: Check](#step-3-check)
- [Step 4: Animate](#step-4-animate)
- [Quick start](#quick-start)
- [Use your own art](#use-your-own-art)
- [Fine-tune the rig in Zipzi](#fine-tune-the-rig-in-zipzi)
- [Commands](#commands)
- [Layer pack format](#layer-pack-format)
- [Project structure](#project-structure)
- [Known limits](#known-limits)
- [Open-source software used](#open-source-software-used)
- [License](#license)

## How it works

```mermaid
flowchart TD
  A[One illustration] --> B[1 Split<br>crop, fill in, align]
  P[Layered PSD] --> C
  B --> C[2 Repair<br>redraw lines and light as SVG]
  C --> D[3 Check<br>review each layer in a web page]
  D -- needs work --> C
  D -- approved --> E[4 Animate<br>build bones, bind meshes]
  E --> F[Spine folder]
  E --> G[Zipzi project]
  G --> H[Looping MP4]
```

Detailed instructions for each step are in [`references/`](references). Mistakes made while building the example, and how each was fixed, are listed in [common mistakes](references/pitfalls.md).

## Step 1: Split

Every part that moves gets its own layer. The eyes are divided into brows, lashes, eyelid creases, highlights, irises, whites, shadows on the whites and under-eye lines. Each lock of hair is one layer, and so is each foreground flower.

![A selection of parts: face, hair, eyes, bells, sleeve, flower, butterfly and clouds](docs/images/parts.en.webp)

The eyes are split the most finely. Here is the left eye, built up from the white of the eye one layer at a time:

| White | Shadow on the white | Iris | Highlights |
| --- | --- | --- | --- |
| ![White](docs/images/eye_1.webp) | ![Shadow on the white](docs/images/eye_2.webp) | ![Iris](docs/images/eye_3.webp) | ![Highlights](docs/images/eye_4.webp) |
| **Under-eye line** | **Lashes** | **Eyelid crease** | **Brow** |
| ![Under-eye line](docs/images/eye_5.webp) | ![Lashes](docs/images/eye_6.webp) | ![Eyelid crease](docs/images/eye_7.webp) | ![Brow](docs/images/eye_8.webp) |

When a part moves, it reveals what was behind it, so hidden areas have to be painted in. With the character removed, the background is still a complete picture. The same goes for the back hair and the flower field.

![The original, the background alone, the hair, ears and bells alone, and the foreground flowers alone](docs/images/fill.en.webp)

Below, each finished layer is on the left. On the right, green marks the areas that were hidden in the original and had to be painted:

| Layer | Painted area |
| --- | --- |
| ![Legs, hidden by flowers, leaves and the apron](docs/images/part_legs.webp)<br>Legs, hidden by flowers, leaves and the apron | ![Painted area: Legs, hidden by flowers, leaves and the apron](docs/images/painted_legs.webp) |
| ![Upper body, hidden by the head, bow, beads and arm](docs/images/part_torso.webp)<br>Upper body, hidden by the head, bow, beads and arm | ![Painted area: Upper body, hidden by the head, bow, beads and arm](docs/images/painted_torso.webp) |
| ![Back hair, hidden by the face and body](docs/images/part_hair.webp)<br>Back hair, hidden by the face and body | ![Painted area: Back hair, hidden by the face and body](docs/images/painted_hair.webp) |
| ![Clouds, hidden by the character and trees](docs/images/part_cloud.webp)<br>Clouds, hidden by the character and trees | ![Painted area: Clouds, hidden by the character and trees](docs/images/painted_cloud.webp) |

The tools handle the work before and after generation. For the painting itself, you can use any image generator that accepts reference images and outputs transparent backgrounds:

1. `split prepare` crops an image for each part in your parts table and writes its prompt.
2. You generate the parts one by one and put the results in `gen/`.
3. `split place` aligns each result to its original position. Pixels visible in the original are kept, and generated content is used only where something was hidden.

The same part at each of these three stages:

| Cropped image | Wanted part marked in red | Finished layer |
| --- | --- | --- |
| ![Bangs - Cropped image](docs/images/cut_bang_1.webp) | ![Bangs - Wanted part marked in red](docs/images/cut_bang_2.webp) | ![Bangs - Finished layer](docs/images/cut_bang_3.webp) |
| ![Red cuff - Cropped image](docs/images/cut_cuff_1.webp) | ![Red cuff - Wanted part marked in red](docs/images/cut_cuff_2.webp) | ![Red cuff - Finished layer](docs/images/cut_cuff_3.webp) |
| ![Rear leg - Cropped image](docs/images/cut_legb_1.webp) | ![Rear leg - Wanted part marked in red](docs/images/cut_legb_2.webp) | ![Rear leg - Finished layer](docs/images/cut_legb_3.webp) |

Once every part is done, stacking the layers from bottom to top rebuilds the whole picture:

![Layers stacking up from the background to the full picture](docs/images/stack.webp)

All 141 layers are listed in the [parts list](example_fox/部件清单.md). For prompts and the parts table format, see the [step 1 guide](references/01-split.md).

## Step 2: Repair

Content that must stay sharp, such as line art, hair edges and light, is redrawn as SVG with [Nibelle](https://github.com/luern0313/Nibelle-Studio) and rendered on the GPU. Drawings share the original's coordinate system, so they drop straight back into place.

Before and after repair:

| Before | After |
| --- | --- |
| ![Before - Irises: blurry texture replaced with a crisp diamond pattern and highlights](docs/images/before_eyes.webp)<br>Irises: blurry texture replaced with a crisp diamond pattern and highlights | ![After - Irises: blurry texture replaced with a crisp diamond pattern and highlights](docs/images/after_eyes.webp) |
| ![Before - Legs: stuck-on petals removed, skin and outlines restored](docs/images/before_legs.webp)<br>Legs: stuck-on petals removed, skin and outlines restored | ![After - Legs: stuck-on petals removed, skin and outlines restored](docs/images/after_legs.webp) |
| ![Before - Anklet: stray object removed, bell loops redrawn](docs/images/before_ankle.webp)<br>Anklet: stray object removed, bell loops redrawn | ![After - Anklet: stray object removed, bell loops redrawn](docs/images/after_ankle.webp) |

| Repair drawing | Playing back the strokes |
| --- | --- |
| ![A repair drawing open in the checker](docs/images/painting.webp) | ![Stroke-by-stroke playback over a faint copy of the finished drawing](docs/images/playback.webp) |

| Face drawing: flat color, blush and brows | Light drawing: glows, stars and shooting stars |
| --- | --- |
| ![Face drawing: flat color, blush and brows](docs/images/ui_face.webp) | ![Light drawing: glows, stars and shooting stars](docs/images/ui_light.webp) |

See the [step 2 guide](references/02-nibelle.md).

## Step 3: Check

The checker is an offline web page. Double-click `检查台/index.html` (`检查台` means "checker") to open it. There is nothing to install and no network connection is needed.

![Using the checker: spreading the layers, viewing one layer, opening a menu and switching to the drawing view](docs/images/checker.webp)

| Layers spread apart | One layer on its own |
| --- | --- |
| ![Side view showing the order of the layers](docs/images/explode.webp) | ![The left iris on its own, with its size, position and source on the right](docs/images/solo.webp) |

Drag to change the viewing angle:

![Turning the spread-out layers left and right to see the distance between them](docs/images/ui_turn.webp)

Use the 拆分图层 (Layers) view to check the split:

| Button | Key | What it does |
| --- | --- | --- |
| 选择部件 (Select part) | <kbd>V</kbd> | Click a part in the picture to see its name, size, position and source |
| 单独查看 (Solo) | <kbd>S</kbd> | Show only the selected layer, to find stray colors, gaps and cut-off edges |
| 对比原图 (Compare) | <kbd>C</kbd> | Switch between the stacked layers and the original. The picture should not jump |
| 分层展开 (Spread) | <kbd>E</kbd> | View the layer order from the side. Drag to change the angle |
| 上一层、下一层 (Previous, next) | <kbd>↑</kbd> <kbd>↓</kbd> | Step through the layers |
| 适应画面 (Fit) | <kbd>F</kbd> | Show the whole picture again |

The backdrop can be a checkerboard, white or dark. Stray colors and white fringes are easiest to see on dark, and gaps on the checkerboard. Layers can be filtered by source: original, AI-painted, Nibelle or script.

Stacked together, the layers should match the original. `check-pack` writes a difference image, amplified 10 times, where brighter areas differ more. In the example, the bright areas are the repaired irises, petals and lines:

| Original | Stacked layers | Difference |
| --- | --- | --- |
| ![Original](docs/images/compare_original.webp) | ![Stacked layers](docs/images/compare_stacked.webp) | ![Difference](docs/images/compare_diff.webp) |

The 绘画过程 (Drawing) view opens the `.nibl` repair drawings. You can play them back from the first stroke to the last, adjust brushes, and export a PNG or a layered PSD.

| Dark backdrop, for checking hair edges for stray colors | Parts are complete even outside the frame |
| --- | --- |
| ![Dark backdrop, for checking hair edges for stray colors](docs/images/ui_dark_hair.webp) | ![Parts are complete even outside the frame](docs/images/ui_info_leg.webp) |
| **Filtering layers by source** | **Menus list every feature and shortcut** |
| ![Filtering layers by source](docs/images/ui_filter.webp) | ![Menus list every feature and shortcut](docs/images/ui_menu.webp) |
| **Dark theme** | **Viewing and adjusting each brush** |
| ![Dark theme](docs/images/ui_night.webp) | ![Viewing and adjusting each brush](docs/images/ui_brush.webp) |
| **Splitting into a layered PSD** | **Exporting a PNG** |
| ![Splitting into a layered PSD](docs/images/ui_psd.webp) | ![Exporting a PNG](docs/images/ui_export.webp) |

For what to look for on each layer, see the [step 3 guide](references/03-check.md).

## Step 4: Animate

![The fox-eared character's skeleton drawn over the original](docs/images/rig.webp)

Hair, clothing and legs use mesh deformation. The color of each triangle shows which bone affects it most:

| Meshes for the hair, ears and ribbons | Meshes for the legs and apron |
| --- | --- |
| ![Meshes for the hair, ears and ribbons](docs/images/mesh_hair.webp) | ![Meshes for the legs and apron](docs/images/mesh_legs.webp) |

There are two ways to do this:

- **Automatic rig**: add a short `motion` entry to a layer, and the tool builds the bones, binds the meshes and creates one looping animation. This suits wallpapers where hair, flowers, clouds and petals move and the character only sways a little.
- **Hand-made rig**: if the character needs to turn their head, blink, talk or reach out, write your own rig JSON and let the tool organize and check it. The example uses this approach.

There are five kinds of `motion`:

| Type | Used for | Example |
| --- | --- | --- |
| `chain` | Long hair, ribbons, tassels | `{"type":"chain","root":[493,283],"tip":[200,724],"segments":4,"swing":5,"turns":6}` |
| `rotate` | Flowers, leaves, ears, bells | `{"type":"rotate","pivot":[58,923],"swing":1.4,"turns":5}` |
| `float` | Clouds, butterflies | `{"type":"float","dx":18,"dy":2,"turns":1}` |
| `breathe` | Upper body | `{"type":"breathe","pivot":[720,720],"sx":0.004,"sy":0.008,"turns":8}` |
| `fall` | Petals | `{"type":"fall","dx":-700,"dy":1000,"spin":200,"turns":2}` |

`turns` is the number of cycles in one loop. It must be a whole number, or the ends will not meet. For suggested swing amounts and advice on hand-made rigs, see the [step 4 guide](references/04-motion.md).

Here is what each type looks like. All five were made with the automatic rig:

| `chain`: long hair and ribbons | `rotate`: flowers |
| --- | --- |
| ![Long hair and ribbons swaying](docs/images/motion_chain.webp) | ![Flowers rocking from side to side](docs/images/motion_rotate.webp) |
| **`float`: clouds and butterfly** | **`breathe`: upper body** |
| ![Clouds and a butterfly drifting](docs/images/motion_float.webp) | ![The upper body breathing](docs/images/motion_breathe.webp) |
| **`fall`: petals** |  |
| ![Petals falling](docs/images/motion_fall.webp) |  |

A hand-made rig can do more complex animation. These all come from the example's `fox_girl.zipzi`:

| Blinking | Talking |
| --- | --- |
| ![Blinking](docs/images/act_blink.webp) | ![Talking](docs/images/act_talk.webp) |
| **Smiling** | **Looking around** |
| ![Smiling](docs/images/act_smile.webp) | ![Looking around](docs/images/act_look.webp) |
| **Butterfly landing on a finger** | **Petals drifting in front of the character** |
| ![Butterfly landing on a finger](docs/images/act_butterfly.webp) | ![Petals drifting in front of the character](docs/images/act_petals.webp) |
| **Cloud loop, sped up** |  |
| ![Cloud loop, sped up](docs/images/act_cloud.webp) |  |

Six frames from the 30-second loop. The last one leads back into the first, so there is no jump when it repeats:

| 0 s | 6 s | 12 s |
| --- | --- | --- |
| ![0 s](docs/images/loop_1.webp) | ![6 s](docs/images/loop_2.webp) | ![12 s](docs/images/loop_3.webp) |
| **18 s** | **24 s** | **Last frame** |
| ![18 s](docs/images/loop_4.webp) | ![24 s](docs/images/loop_5.webp) | ![Last frame](docs/images/loop_6.webp) |

## Quick start

```bash
git clone --depth 1 https://github.com/davidd4242/live-wallpaper-workflow.git
cd live-wallpaper-workflow
```

This downloads only the latest version, about 170 MB with the example and pictures. You can look at the finished work first, with no coding:

| What | How to open it |
| --- | --- |
| The 141 layers and 7 drawings | Open `检查台/index.html` in Chrome |
| The moving character | In [Zipzi Editor](https://github.com/getzipzi/zipzi-2d), choose File → Open…, pick `example_fox/fox_girl.zipzi`, then double-click `壁纸待机30秒` (30-second idle) or `循环30秒落花` (30-second loop with petals) at the lower left |
| The rig | Copy `example_fox/spine/` to a path with only English characters, then use Import Data in Spine 4.3 and choose `fox_girl.json` |

### Install the tools

You need Python 3.9 or later:

```bash
python3 -m pip install -r requirements.txt
```

Exporting `.zipzi` files and videos, and fine-tuning a rig, also need a separate Zipzi environment. It only supports Python 3.14, and both packages are required. Checking videos needs `ffmpeg` on your `PATH`.

```bash
uv venv --python 3.14 ~/zipzi_env
uv pip install --python ~/zipzi_env/bin/python "zipzi[inspection]==0.10.0a1" zipzi-native==0.10.0a1
export ZIPZI_PYTHON=~/zipzi_env/bin/python
```

### Try it on the example

```bash
python3 -W ignore tools/wallpaper.py check-pack example_fox/pack --diff-out try/diff.png
python3 -W ignore tools/wallpaper.py checker example_fox/pack try/checker --page 检查台
```

Then open `try/checker/index.html`.

`check-pack` passes with two warnings, which is expected. The floating light specks really are scattered dots, and the example's irises, petals and lines were repaired, so the stacked layers differ slightly from the original.

## Use your own art

### Start from one illustration

1. Write a parts table based on [`split_jobs.example.json`](references/split_jobs.example.json) and save it as `my_art/split_jobs.json`.
2. Check the table, crop the images and write the prompts:

   ```bash
   python3 -W ignore tools/wallpaper.py split plan my_art/split_jobs.json
   python3 -W ignore tools/wallpaper.py split prepare my_art/split_jobs.json --out my_art/pack
   ```

3. Open the checker, click "生图设置" (image generation settings) at the top right, choose UPdream, TapNow or your own API, then sign in and pick a model:

   ```bash
   python3 tools/wallpaper.py studio
   ```

   Then generate the parts. The first command only lists the parts and any cost estimate. The second one starts generating and spends credits:

   ```bash
   python3 -W ignore tools/wallpaper.py split generate my_art/split_jobs.json --out my_art/pack
   python3 -W ignore tools/wallpaper.py split generate my_art/split_jobs.json --out my_art/pack --yes
   ```

   You can also use any other image generator. Save each part as `my_art/pack/gen/<id>.png` or `.webp`, with a transparent background.
4. Align the parts and build the layer pack, then open `my_art/pack/compare.png` to see the result:

   ```bash
   python3 -W ignore tools/wallpaper.py split place my_art/split_jobs.json --out my_art/pack
   ```

### Start from a layered PSD

```bash
python3 -W ignore tools/wallpaper.py psd2pack art.psd my_art/pack --canvas 2000x1125 --ppu 2
```

`--canvas` is the canvas size in coordinate units, and `--ppu` is the number of pixels per unit. For a 4000 × 2250 PSD, you could use `2000x1125` and `2`.

### Check, rig and export

```bash
# Check the split first
python3 -W ignore tools/wallpaper.py checker my_art/pack my_art/checker --page 检查台

# Once it looks right, export the checker, Spine folder and .zipzi in one go
python3 -W ignore tools/wallpaper.py all my_art/pack my_art/out --name mychar --seconds 30

# Export the video, then check that the loop closes
python3 -W ignore tools/wallpaper.py movie my_art/out/mychar.zipzi loop my_art/out/loop.mp4 --size 3840x2160
python3 -W ignore tools/wallpaper.py check-loop my_art/out/loop.mp4
```

### Hand it to an AI agent

[`SKILL.md`](SKILL.md) contains the full procedure for an AI agent, including when each step counts as finished. Give the whole folder and your illustration to an agent that supports skills, such as Claude Code, and ask it to "follow SKILL.md for this picture". It lists the parts and the number of images to generate first, and starts only after you confirm.

## Fine-tune the rig in Zipzi

![Rig preview with all the long hair selected, ready to adjust together](docs/images/ui_rig.webp)

You can keep adjusting a finished `.zipzi`: how soft the hair is, the wind, bone angles and so on. There are two ways, and both change the file that is open in Zipzi Editor, so you can undo. First open Zipzi Editor and the file you want to adjust, and set `ZIPZI_PYTHON` as shown in [Install the tools](#install-the-tools).

**In the web page**

```bash
$ZIPZI_PYTHON -I tools/zipzi_live.py
```

Your browser opens 骨架预览 (Rig preview). Click a bone, or search for `长发` (long hair) and press 全选结果 (Select all results), then drag the sliders. After a few seconds it replays the motion as Zipzi calculates it. You can also compare before and after side by side.

**With Claude Code**

Run this once in this folder, then start a new conversation:

```bash
claude mcp add zipzi -- "$ZIPZI_PYTHON" -I "$PWD/tools/zipzi_mcp.py"
```

Then just ask, for example: "Make the long hair a little softer, measure how far it swings, and show me a frame."

When you like the result, use 另存为 (Save as) to save a new file. Existing files are never overwritten. After saving, Zipzi switches to the new file.

## Commands

| Command | What it does |
| --- | --- |
| `split plan` | Checks the parts table and lists how many images to generate |
| `split prepare` | Crops images, draws markers and writes prompts |
| `split generate` | Generates each part with your settings; starts only with `--yes` |
| `split place` | Aligns results, restores original pixels and builds the layer pack |
| `studio` | Opens the checker on this computer with image generation settings |
| `psd2pack` | Converts a layered PSD to a layer pack |
| `check-pack` | Checks files, sizes, clipping, stray specks and stacking error |
| `parts` | Writes the parts list as Markdown and CSV |
| `checker` | Builds the checker page |
| `spine` | Builds an automatic rig, or organizes a hand-made one |
| `check-spine` | Checks bones, weights, images and loops |
| `zipzi` | Imports into Zipzi, saves, then reopens the file to verify it |
| `movie` | Renders a looping MP4 from a `.zipzi` file |
| `check-loop` | Checks that the end of a video meets its start |
| `all` | Runs every step from `check-pack` to `zipzi` |

These all run through `tools/wallpaper.py`. Run `tools/zipzi_live.py` and `tools/zipzi_mcp.py` separately, with the Zipzi environment's Python. All options are listed in the [tools reference](tools/README.md).

## Layer pack format

Every tool works with a layer pack, which is an ordinary folder:

```text
pack/
  layers.json          layer order, position, blend mode, source and motion
  original.webp        the original picture
  layers/<id>.png      one transparent image per layer
  drawings/<id>.nibl   repair drawings (optional)
```

A layer in `layers.json` looks like this:

```json
{
  "id": "iris_l", "name": "左瞳孔", "group": "脸和眼睛",
  "file": "layers/iris_l.png", "x": 582, "y": 249, "w": 31, "h": 31,
  "blend": "normal", "hidden": false, "clip": "eye_white_l",
  "made": ["original", "generated"]
}
```

Layers are listed from bottom to top, and positions use the original picture's coordinates. `clip` names the layer this one is clipped to, and `made` records where its pixels came from. `name` and `group` can be in any language. Here they mean "left iris" and "face and eyes".

## Project structure

```text
README.en.md        this page, also in Simplified (README.md) and Traditional Chinese (README.zh-Hant.md)
SKILL.md            full procedure for AI agents
LICENSE             MIT License for the tools and documentation
LICENSE-ARTWORK.md  copyright notice for the example artwork
requirements.txt    Python packages the tools need
references/         a guide for each step, an example parts table and common mistakes
tools/              conversion and checking tools, run through wallpaper.py
检查台/             the offline checker page, loaded with the example character
骨架预览/           the rig preview page, opened by tools/zipzi_live.py
example_fox/        the full example: layer pack, parts list, Spine folder and Zipzi project
docs/images/        images for this page
```

## Known limits

- The checker has only been tested in Chrome. The 绘画过程 (Drawing) view needs a browser with WebGPU.
- Rigs target Spine 4.3. Zipzi does not support Spine's slider constraints, so the tool skips them on import and lists what it skipped.
- Zipzi is still in testing. Keep the Spine folder as your master copy.
- Fine-tuning has only been tested on macOS with the example character. The page adjusts physics values and the bones' starting positions. It cannot add bones, or edit meshes or keyframes.
- The character is rigged with bones, so it cannot be exported to the Live2D Cubism format.

## Open-source software used

This project uses the following open-source software. Thank you to the authors.

**Included in this repository**

| Software | Where it is used | License |
| --- | --- | --- |
| [Nibelle Studio](https://github.com/luern0313/Nibelle-Studio)<br>Copyright (c) 2026 luern0313 | `检查台/`, which is modified from its web editor and rendering engine | MIT, see [LICENSE](检查台/LICENSE). The engine's Rust packages are listed in [THIRD-PARTY.txt](检查台/THIRD-PARTY.txt) |
| [Meta Astryx](https://github.com/meta/astryx)<br>Copyright (c) 2026 Meta Platforms, Inc. | `检查台/checker/astryx.css` and `骨架预览/astryx.css`, which restate its design values and component sizes as plain CSS | MIT, see [ASTRYX-LICENSE.txt](检查台/checker/ASTRYX-LICENSE.txt) |

Main changes to Nibelle Studio: added the 拆分图层 (Layers) view and a drawing list, switched to separate floating panels, applied the Astryx look, added transitions, and removed scripts that connect to outside websites.

**Installed separately, not included**

| Software | Where it is used | License |
| --- | --- | --- |
| [Zipzi SDK](https://github.com/getzipzi/zipzi-2d) (Python packages `zipzi` and `zipzi-native`) | Exporting `.zipzi` files and videos, fine-tuning rigs | MIT |
| [Zipzi Editor](https://github.com/getzipzi/zipzi-2d) | Opening and editing `.zipzi` files | GPL-3.0-only |
| [NumPy](https://numpy.org), [SciPy](https://scipy.org) | Image calculations | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | Reading and writing images | MIT-CMU |
| [OpenCV](https://opencv.org) (`opencv-python`) | Alignment | Apache-2.0, with MIT packaging scripts |
| [psd-tools](https://github.com/psd-tools/psd-tools) | Reading PSD files | MIT |
| [FFmpeg](https://ffmpeg.org) | Checking videos | LGPL-2.1 or later, and GPL for some builds |

If you redistribute or modify this project, keep the copyright notices and license texts of the software above.

Spine is commercial software by Esoteric Software. This repository only writes its JSON format and does not include the Spine editor or the Spine Runtimes. Follow Spine's own license terms when you use it.

## License

| Content | License |
| --- | --- |
| Tools and documentation: `tools/`, `references/`, `SKILL.md`, the text of this page, and the changes made to the checker | [MIT](LICENSE) |
| Example artwork and layers: `example_fox/`, `检查台/data/`, `docs/images/` | All rights reserved, see [Example artwork](LICENSE-ARTWORK.md) |
| Third-party software | The original licenses listed above |

You are free to use and modify the tools for your own pictures. The example artwork is there only for trying them out, and may not be redistributed or used commercially.
