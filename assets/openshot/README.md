# OpenShot assets (curated subset)

Copied from **OpenShot Video Editor 4.2.0-dev** (`openshot-qt-develop.zip`) on 2026-11-19.
Only rendering assets were copied; the application code, Qt UI, libopenshot C++ engine,
translations, export presets/profiles, Blender assets and tests were not.

| Folder | Count | Source | Notes |
|---|---:|---|---|
| `luts/` | 50 | `src/colors/**/*.cube` | `.cube` 3D LUTs, category folders preserved |
| `titles/` | 50 | `src/titles/*.svg` | SVG title templates |
| `transitions/` | 7 | `src/transitions/common/*.svg` | SVG transition masks (the 400 `extra/*.jpg` masks were not copied) |
| `emojis/` | 1,239 | `src/emojis/color/svg/*.svg` | OpenMoji color SVGs |

## Licenses and attribution

- OpenShot is **GPLv3**. The full license text is in [`COPYING`](./COPYING). The LUTs, titles and
  transition masks come from the GPLv3 OpenShot tree. If you distribute a build that includes
  these assets, keep the GPLv3 notices and make the corresponding source available.
- The emoji sprites are **OpenMoji**, licensed **CC BY-SA 4.0**. See
  [`emojis/OPENMOJI-README.md`](./emojis/OPENMOJI-README.md). Attribution:
  “All emojis designed by [OpenMoji](https://openmoji.org/) – the open-source emoji and icon
  project. License: [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).”
- LUT authors are listed in [`luts/AUTHORS.md`](./luts/AUTHORS.md).

## Using a LUT

`clip` and `rerender` accept `--lut` with either a `.cube` path or a name under this folder.
Bare names are searched recursively, so the category is optional:

```powershell
run.py clip --file "D:\vods\stream.mp4" --style reel --lut teal_cinema
run.py rerender <clip_id> --style reel --lut "cinematic_&_blockbuster/teal_&_orange_cinema"
```

The LUT is applied to the video **before** the watermark and captions are burned, so text keeps
its original colors. Set `video.lut` in `config.json` to make one the default.

Titles, transitions and emoji sprites are copied and ready to be used as overlay assets, but the
pipeline does not render them automatically yet.
