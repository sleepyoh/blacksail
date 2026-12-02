import pytest

from blacksail import importer
from blacksail.config import PrefixConfig
from lnkbuild import build
from test_programs import make_menu

BLIZZ = """\
Arch: win64
CompatData: ''
DLL_Overrides: {}
Environment_Variables:
    DXVK_HUD: api
External_Programs:
    a46ec889-034a-4c44-8a29-2094055e443e:
        arguments: WINEDLLOVERRIDES="locationapi=d" %command% --in-process-gpu
        executable: Battle.net.exe
        id: a46ec889-034a-4c44-8a29-2094055e443e
        name: Battle.net
        path: C:\\Program Files (x86)\\Battle.net\\Battle.net Launcher.exe
Inherited_Environment_Variables:
- DBUS_SESSION_BUS_ADDRESS
- DISPLAY
Installed_Dependencies:
- d3dx9
- vcredist2022
Name: blizz
Parameters:
    custom_dpi: 96
    gamemode: false
    gamescope: true
    gamescope_custom_options: '--hdr-enabled'
    gamescope_fps: 0
    gamescope_fullscreen: true
    gamescope_game_height: 1440
    gamescope_game_width: 2560
    hdr: false
    lsfg_vk_flow_scale: 1.0
    mangohud: true
    sync: ntsync
    vkbasalt: true
    wayland: false
Runner: ge-proton11-12
Sandbox:
    share_net: true
Windows: win10
"""


def test_yaml_subset():
    d = importer.load_yaml(BLIZZ)
    assert d["CompatData"] == "" and d["DLL_Overrides"] == {}
    assert d["Inherited_Environment_Variables"] == ["DBUS_SESSION_BUS_ADDRESS", "DISPLAY"]
    assert d["Parameters"]["custom_dpi"] == 96 and d["Parameters"]["lsfg_vk_flow_scale"] == 1.0
    assert d["Parameters"]["gamescope"] is True
    prog = d["External_Programs"]["a46ec889-034a-4c44-8a29-2094055e443e"]
    assert prog["path"] == r"C:\Program Files (x86)\Battle.net\Battle.net Launcher.exe"
    assert d["Sandbox"] == {"share_net": True}


def test_yaml_folded_and_quoted():
    src = "a: this is a long\n  plain value\nb: 'it''s\n  wrapped'\nc: \"x\\ty\"\nd:\n- k: 1\n  j: 2\n- 3\n"
    assert importer.load_yaml(src) == {
        "a": "this is a long plain value",
        "b": "it's wrapped",
        "c": "x\ty",
        "d": [{"k": 1, "j": 2}, 3],
    }
    with pytest.raises(importer.YamlError):
        importer.load_yaml("a: |\n  block\n")


def test_split_command_args():
    f = importer.split_command_args
    assert f('WINEDLLOVERRIDES="locationapi=d" %command% --in-process-gpu') == (
        {"WINEDLLOVERRIDES": "locationapi=d"}, [], ["--in-process-gpu"],
    )
    assert f("A=1 gamemoderun %command%") == ({"A": "1"}, ["gamemoderun"], [])
    assert f("-windowed -nosound") == ({}, [], ["-windowed", "-nosound"])


def test_adopt(home, tmp_path):
    p = home / "games" / "blizz"
    p.mkdir()
    (p / "bottle.yml").write_text(BLIZZ)
    make_menu(p, "ProgramData", "Battle.net", build(r"C:\Program Files (x86)\Battle.net\Battle.net Launcher.exe"))
    make_menu(p, "ProgramData", "Warcraft III", build(r"C:\W3\Warcraft III Launcher.exe", "--productcode=w3"))

    dry = importer.adopt(p, write=False)
    assert not (p / "blacksail.toml").exists()

    res = importer.adopt(p)
    cfg = PrefixConfig.load(p)
    assert cfg == res.config == dry.config
    assert cfg.name == "blizz" and cfg.runner == "GE-Proton11-12"
    assert cfg.env == {"DXVK_HUD": "api"} and cfg.deps == ["d3dx9", "vcredist2022"]
    assert cfg.toggles.mangohud and cfg.toggles.gamescope
    assert cfg.toggles.gamescope_args == "-w 2560 -h 1440 -f --hdr-enabled"
    bnet, w3 = cfg.programs  # Battle.net shortcut deduped against the Bottles entry
    assert bnet.env == {"WINEDLLOVERRIDES": "locationapi=d"} and bnet.args == "--in-process-gpu"
    assert w3.name == "Warcraft III" and w3.args == "--productcode=w3"
    assert any("vkBasalt" in n for n in res.notes)
    assert (p / "bottle.yml").read_text() == BLIZZ  # untouched
    with pytest.raises(importer.AdoptError, match="already"):
        importer.adopt(p)
