# OpenDex

Finds, previews and searches all the 3D assets on your computer: textures, models, HDRIs,
project files and pictures. An open source take on Poliigon's Polydex, not made by or connected to
Poliigon. Free and open source, runs on Linux, nothing leaves your computer.

- **Point it at any messy folder.** Nothing gets moved, renamed or changed. Add as many folders
  and drives as you like.
- **Texture maps become one asset.** It knows how the common sites name their files
  (`wood_nor_gl_2k.png`, `Wood_1K-JPG_NormalGL.jpg`, `Normal_Wood.tif`, `T_Wood_N.tga`).
- **Previews** of materials, models (FBX, OBJ, glTF, STL, PLY, DAE, USD), HDRIs and .blend files.
  A model whose texture paths are broken gets the textures lying near it.
- **Search** as you type, over everything at once.
- **Space** opens an asset big: turn it around, see a texture tiled, look at each map.
- **Drag into Blender** (4.2 or newer): a texture becomes a finished material on the object under
  the mouse, a model lands where you drop it with its textures, an HDRI lights the scene.
  Click *Set up Blender* once.
- **Drag into anything else** as normal files.
- **Free online** tab: Poly Haven and ambientCG, all CC0.

## Easy on the computer

- Only what's on screen gets a preview, one at a time, with a rest after each. It's made once and
  kept on the drive.
- The 3D view is closed when it isn't used, and the graphics card only draws when something moves.
- With the window in the background or minimised it does nothing. No service, no autostart.
- Reading folders runs at the lowest processor and drive priority, and skips folders that didn't change.
- Textures go into Blender at 2K unless you pick a bigger size.
- Files that would fill the memory (a 16K HDRI, a 400 MB model) aren't opened, only listed.

## Where things are

| | |
|---|---|
| `src/opendex/naming.py` | which files belong together, from their names |
| `src/opendex/scan.py` | reads folders into the index, as its own process |
| `src/opendex/library.py` | search, and finding a model's textures |
| `src/opendex/render.py`, `web/` | previews and the 3D viewer (three.js) |
| `src/opendex/online.py` | Poly Haven and ambientCG |
| `src/opendex/app.py` | the window |
| `blender/opendex_drop` | the Blender add-on |

A map isn't recognised? Add the word to `_WORDS` in `naming.py` and raise `RULES` in `scan.py`.

Run it from here with `src/opendex-app`, and the tests with
`python3 -m unittest discover -s tests` and `QT_QPA_PLATFORM=offscreen python3 tests/smoke.py`.

## License

GPL-3.0-or-later. three.js (`web/three`) is MIT, its Draco decoder Apache-2.0.
