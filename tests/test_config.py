import pytest

from blacksail.config import ConfigError, GlobalConfig, PrefixConfig, Program, Toggles

FULL = """\
name = "blizz"
runner = "GE-Proton11-12"
deps = ["d3dx9", "vcredist2022"]
custom_key = "kept"

[toggles]
mangohud = true
gamescope = true
gamescope_args = "-W 2560 -H 1440"

[env]
DXVK_HUD = "api"

[dll_overrides]
riched20 = "n,b"

[[programs]]
name = "Battle.net"
path = 'C:\\Program Files (x86)\\Battle.net\\Battle.net Launcher.exe'
args = "--in-process-gpu"

[programs.env]
WINEDLLOVERRIDES = "locationapi=d"
"""


def test_roundtrip(tmp_path):
    (tmp_path / "blacksail.toml").write_text(FULL)
    cfg = PrefixConfig.load(tmp_path)
    assert cfg.runner == "GE-Proton11-12"
    assert cfg.toggles.mangohud and cfg.toggles.gamescope and not cfg.toggles.hdr
    assert cfg.programs[0].env == {"WINEDLLOVERRIDES": "locationapi=d"}
    assert cfg.extra == {"custom_key": "kept"}
    cfg.save(tmp_path)
    again = PrefixConfig.load(tmp_path)
    assert again == cfg


def test_minimal_and_defaults(tmp_path):
    (tmp_path / "blacksail.toml").write_text("")
    cfg = PrefixConfig.load(tmp_path)
    assert cfg.name == tmp_path.name
    assert cfg.runner is None and cfg.toggles == Toggles() and cfg.programs == []


def test_unknown_toggle(tmp_path):
    (tmp_path / "blacksail.toml").write_text("[toggles]\nmangohd = true\n")
    with pytest.raises(ConfigError, match="mangohd"):
        PrefixConfig.load(tmp_path)


def test_bad_toml(tmp_path):
    (tmp_path / "blacksail.toml").write_text("name = ")
    with pytest.raises(ConfigError):
        PrefixConfig.load(tmp_path)


def test_find_program():
    cfg = PrefixConfig("x", programs=[Program("Battle.net", "a.exe")])
    assert cfg.find_program("battle.net").name == "Battle.net"
    assert cfg.find_program("nope") is None


def test_global_config(home):
    cfg = GlobalConfig.load()
    assert cfg.prefix_root == home / "games"
    cfg.default_runner = "GE-Proton10-3"
    cfg.save()
    assert GlobalConfig.load().default_runner == "GE-Proton10-3"
