# OpenDex

Finds, previews and searches all the 3D assets on your computer: textures, models, HDRIs,
project files and pictures. An open source take on Poliigon's Polydex, not made by or connected to
Poliigon. Free and open source, runs on Linux, nothing leaves your computer.

- **Point it at any messy folder.** Nothing gets moved, renamed or changed by itself. Add as many folders
  and drives as you like.
- **Texture maps become one asset.** It knows how the common sites name their files
  (`wood_nor_gl_2k.png`, `Wood_1K-JPG_NormalGL.jpg`, `Normal_Wood.tif`, `T_Wood_N.tga`).
- **A model's textures stay with the model** instead of filling the grid as assets of their own. "Textures of models" under the folders lists them too.
- **Zipped downloads** are listed with a picture of what's inside. Space unpacks one into a folder beside it.
- **Previews** of materials, models (FBX, OBJ, glTF, STL, PLY, DAE, USD), HDRIs and .blend files.
  A model whose texture paths are broken gets the textures lying near it.
- **Search** as you type, over everything at once.
- **Search by look** (off until you turn it on): a small AI model on your computer looks at your
  assets and labels them, so "mossy rock" finds the right one even when the file is called
  `IMG_0231`. Click a label to find more like it, click the camera or drop a picture on the window to
  find what looks like it, in your own assets and the free online ones. It only looks, it never makes
  pictures, and nothing of yours is sent anywhere.
- **Space** opens an asset big: turn it around, see a texture tiled, look at each map.
- **Drag into Blender** (4.2 or newer): a texture becomes a finished material on the object under
  the mouse, a box shows where a model will stand until you click, an HDRI lights the scene.
  The first drag asks to install the add-on in Blender, then goes on. Nothing needs a restart.
- **Drag into anything else** as normal files.
- **Free online** tab: Poly Haven and ambientCG, all CC0. Drag one straight into Blender: it gets its place
  right away and appears there when it's downloaded. Select many, or search and take all that's shown:
  it says how much it is before it downloads them, one after another. **Archive mode** takes whole
  categories, or everything, at the size and into the folder or drive you pick.

## Install

MC OS, Fedora, Debian, Ubuntu, Arch: from the MCOS Store. Windows: get `opendex-…-windows-setup.exe` from
[Releases](https://github.com/MCOperatingSystem/opendex/releases/latest) and open it
(`…-windows-arm64-setup.exe` on a PC with an ARM processor).

**Mac (not tested):** `opendex-…-mac-apple-silicon-untested.dmg`, or `mac-intel` for an Intel Mac, from
[Releases](https://github.com/MCOperatingSystem/opendex/releases/latest). Nobody has tried it on a real
Mac, so parts of it may not work. macOS 14 or newer; the first time, allow it in System Settings > Privacy & Security.

**Phone:** install it with MCOS Updater, or take `opendex-VERSION.apk` from
[Releases](https://github.com/MCOperatingSystem/opendex/releases/latest). It finds and previews what's on the phone,
with the same 3D view, and downloads from the free sites. Search by look and Archive mode are only on the
computer. It's in `phone/`, built with
[the MCOS phone kit](https://github.com/Kinggregv2/MCOS-store/tree/main/phone-kit).

## Easy on the computer

- Only what's on screen gets a preview, one at a time, with a rest after each. It's made once and
  kept on the drive.
- The 3D view is closed when it isn't used, and the graphics card only draws when something moves.
- With the window in the background or minimised it does nothing, except labelling if you turned on
  search by look. No service, no autostart.
- Labelling is done once for each asset, by a program of its own with the lowest priority that works a
  third of the time on one processor core. It waits while the computer is busy or on battery, can be
  paused, and closes itself when it's done.
- Reading folders runs at the lowest processor and drive priority, and skips folders that didn't change.
- Textures go into Blender at 2K unless you pick a bigger size.
- Files that would fill the memory (a 16K HDRI, a 400 MB model) aren't opened, only listed.

## Where things are

| | |
|---|---|
| `src/opendex/naming.py` | which files belong together, from their names |
| `src/opendex/scan.py` | reads folders into the index, as its own process |
| `src/opendex/batch.py` | many downloads in one go |
| `src/opendex/collect.py` | archive mode: picking whole categories |
| `src/opendex/archive.py` | looks into zips and unpacks them |
| `src/opendex/library.py` | search, and finding a model's textures |
| `src/opendex/render.py`, `specs.py`, `web/` | previews and the 3D viewer (three.js) |
| `src/opendex/online.py` | Poly Haven and ambientCG |
| `src/opendex/look/` | search by look: `worker.py` does the work, `client.py` is the window's side |
| `tools/` | how its model is made and what it learned about 3D assets |
| `src/opendex/app.py` | the window |
| `blender/opendex_drop` | the Blender add-on |

A map isn't recognised? Add the word to `_WORDS` in `naming.py` and raise `RULES` in `scan.py`.

Run it from here with `src/opendex-app`, and the tests with
`python3 -m unittest discover -s tests` and `QT_QPA_PLATFORM=offscreen python3 tests/smoke.py`.

## The model for search by look

[SigLIP 2](https://arxiv.org/abs/2502.14786) base (patch 32, 256 pixels) from Google, in 8 bits, plus one step
learned from the CC0 pictures and labels of Poly Haven and ambientCG (`tools/train-look.py`). Tested on assets it
hadn't seen, that step raised how well the right ones come first (mean average precision) from 0.20 to 0.33 for
words it was taught, and from 0.21 to 0.28 for words it wasn't.

After changing something in `tools/`: make the model with `--write look-2` (the next number), and a merge to main
publishes it. `tests/look.py` tries it all for real.

## License

GPL-3.0-or-later. three.js (`web/three`) is MIT, its Draco decoder Apache-2.0. The model for
search by look is made from SigLIP 2 (Apache-2.0) and downloaded separately.
