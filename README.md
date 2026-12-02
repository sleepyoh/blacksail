# blacksail

A small Wine prefix manager for running Windows games on Linux. It's a lightweight
replacement for Bottles, built on [umu-launcher](https://github.com/Open-Wine-Components/umu-launcher)
and [GE-Proton](https://github.com/GloriousEggroll/proton-ge-custom).

- One folder per game prefix, each with a readable `blacksail.toml`
- Launch games from the window or the `blacksail` command; nothing gets added to your menus
- Install winetricks components (vcrun, d3dx9, webview2, …) with GE-Proton's bundled winetricks
- Adopt existing Bottles prefixes in place (`bottle.yml` is left alone)
- Optional MangoHud, GameMode, Gamescope, native Wayland and HDR per prefix

## Install

Arch Linux: `makepkg -si` in [`packaging/arch`](packaging/arch) builds the latest commit
from GitHub. Other distros: blacksail is a normal
Python package (`pyproject.toml`).

Runtime dependencies: Python 3.11+, `tomli-w`, `umu-launcher`. Optional: `pyside6` (the
window), `cabextract` (winetricks), `icoutils` (game icons), `mangohud`, `gamemode`,
`gamescope`, `xdg-utils`.

## Quick start

```sh
blacksail runner install                 # latest GE-Proton
blacksail new Witcher3                   # creates ~/Games/blacksail/Witcher3
blacksail run Witcher3 ~/Downloads/setup.exe
blacksail scan Witcher3                  # pick up the game from the Start Menu
blacksail run Witcher3 "The Witcher 3"
blacksail gui                            # or open the window
```

New prefixes go in `~/Games/blacksail` until you pick another folder in Preferences
(or `blacksail config --prefix-root DIR`).

## Commands

```
blacksail list                         prefixes in all folders
blacksail new NAME [--location DIR] [--runner R] [--deps d3dx9,vcrun2022]
blacksail run NAME PROGRAM|FILE.exe… [-n] [-- args]
blacksail scan NAME                    add Start Menu shortcuts as programs
blacksail program ls|add|rm NAME …     saved programs (add: args after --)
blacksail deps NAME [VERB…]            winetricks; --search TEXT to find verbs
blacksail tool NAME winecfg|regedit|explorer|cmd|taskmgr|control|kill
blacksail open NAME                    drive_c in the file manager
blacksail rm NAME                      delete a prefix (asks you to type its name)
blacksail runner ls|install|rm|import|default
blacksail adopt [DIR…]                 take over Bottles prefixes in place
blacksail config [--prefix-root DIR] [--add-folder DIR] [--remove-folder DIR]
blacksail gui
```

## Files

| What | Where |
|---|---|
| Settings | `~/.config/blacksail/config.toml` |
| Runners | `~/.local/share/blacksail/runners/` |
| Icon cache | `~/.local/share/blacksail/icons/` |
| Game logs (from the window) | `~/.local/state/blacksail/logs/<prefix>.log` |
| Prefix settings | `<prefix>/blacksail.toml` |

## Development

```sh
python -m venv --system-site-packages .venv
.venv/bin/pip install -e . pytest
.venv/bin/pytest
```

## License

GPL-3.0-or-later. Some approaches follow Bottles (also GPL-3.0).
