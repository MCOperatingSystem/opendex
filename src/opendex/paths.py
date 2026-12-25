# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the app keeps its own files. It never writes into the folders it lists."""
import json
import os

APP = "opendex"


def _xdg(var, default):
    return os.path.join(os.environ.get(var) or os.path.expanduser(default), APP)


CONFIG = _xdg("XDG_CONFIG_HOME", "~/.config")
DATA = _xdg("XDG_DATA_HOME", "~/.local/share")
CACHE = _xdg("XDG_CACHE_HOME", "~/.cache")
SETTINGS = os.path.join(CONFIG, "settings.json")
INDEX = os.path.join(DATA, "index.sqlite")
THUMBS = os.path.join(CACHE, "previews")
ONLINE = os.path.join(CACHE, "online")
# not in CACHE: Blender from Flatpak can read the home folder but not every hidden cache
DROPS = os.path.join(DATA, "drops")
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def inside(path, root):
    """True when path is this folder or somewhere in it."""
    return path == root or path.startswith(os.path.join(root, ""))


def move_old():
    """The very first version was called Asset Sorter: keep its folder list and previews."""
    for new in (CONFIG, DATA, CACHE):
        old = os.path.join(os.path.dirname(new), "asset-sorter")
        if os.path.isdir(old) and not os.path.exists(new):
            try:
                os.rename(old, new)
            except OSError:
                pass


def load_settings():
    try:
        with open(SETTINGS) as f:
            s = json.load(f)
            return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(s):
    os.makedirs(CONFIG, exist_ok=True)
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS)
