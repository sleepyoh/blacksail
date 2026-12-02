import pytest

from blacksail import launch
from blacksail.config import PrefixConfig, Program, Toggles
from conftest import make_prefix

BASE = {"HOME": "/home/x", "PATH": "/usr/bin", "WINEDLLOVERRIDES": "ignored=n"}


def test_dll_override_parsing():
    assert launch.parse_dll_overrides("a,b=n,b; c=;") == {"a": "n,b", "b": "n,b", "c": ""}
    assert launch.format_dll_overrides({"a": "n", "b": ""}) == "a=n;b="


def test_windows_path_case_insensitive(home):
    d = make_prefix(home / "games", "p")
    got = launch.windows_to_host(d, r"c:\program files (X86)\game\GAME.EXE")
    assert got == (d / "drive_c" / "Program Files (x86)" / "Game" / "Game.exe").resolve()
    with pytest.raises(launch.LaunchError):
        launch.windows_to_host(d, r"Q:\x.exe")


def test_build_basic(home):
    d = make_prefix(home / "games", "p")
    spec = launch.build(d, PrefixConfig("p"), ["notepad"], base_env=BASE)
    assert spec.argv == ["umu-run", "notepad"]
    assert spec.env["WINEPREFIX"] == str(d)
    assert spec.env["PROTONPATH"].endswith("GE-Proton11-12")
    assert spec.env["GAMEID"] == "umu-default"
    assert spec.env["HOME"] == "/home/x"
    assert "STORE" not in spec.env


def test_build_merges_env_and_dlls(home):
    d = make_prefix(home / "games", "p")
    cfg = PrefixConfig(
        "p",
        runner="GE-Proton10-3",
        gameid="umu-prefix",
        env={"A": "prefix", "B": "prefix", "WINEDLLOVERRIDES": "x=n;riched20=b"},
        dll_overrides={"riched20": "n,b", "d3d9": "n"},
        toggles=Toggles(wayland=True, hdr=True),
    )
    prog = Program(
        "Battle.net",
        r"C:\Program Files (x86)\Game\Game.exe",
        args="--in-process-gpu",
        env={"B": "prog", "WINEDLLOVERRIDES": "locationapi=d;d3d9="},
        gameid="umu-1234",
        store="none",
    )
    cmd, cwd = launch.program_command(d, prog, ["--extra"])
    spec = launch.build(d, cfg, cmd, program=prog, cwd=cwd, base_env=BASE)
    e = spec.env
    assert e["PROTONPATH"].endswith("GE-Proton10-3")
    assert (e["A"], e["B"]) == ("prefix", "prog")
    assert launch.parse_dll_overrides(e["WINEDLLOVERRIDES"]) == {
        "riched20": "b",
        "d3d9": "",
        "x": "n",
        "locationapi": "d",
    }
    assert e["GAMEID"] == "umu-1234" and e["STORE"] == "none"
    assert e["PROTON_ENABLE_WAYLAND"] == "1" and e["DXVK_HDR"] == "1"
    assert spec.argv[0] == "umu-run"
    assert spec.argv[1].endswith("Game/Game.exe")
    assert spec.argv[2:] == ["--in-process-gpu", "--extra"]
    assert cwd.name == "Game"


def test_wrappers_order(home, monkeypatch):
    monkeypatch.setattr(launch.shutil, "which", lambda n: f"/usr/bin/{n}")
    d = make_prefix(home / "games", "p")
    t = Toggles(mangohud=True, gamemode=True, gamescope=True, gamescope_args="-W 1920 -f")
    spec = launch.build(d, PrefixConfig("p", toggles=t), ["x.exe"], base_env=BASE)
    assert spec.argv == [
        "gamescope", "-W", "1920", "-f", "--", "gamemoderun", "mangohud", "umu-run", "x.exe",
    ]


def test_missing_wrapper(home, monkeypatch):
    monkeypatch.setattr(launch.shutil, "which", lambda n: None)
    d = make_prefix(home / "games", "p")
    with pytest.raises(launch.LaunchError, match="gamemode"):
        launch.build(d, PrefixConfig("p", toggles=Toggles(gamemode=True)), ["x"], base_env=BASE)


def test_target_command(home, tmp_path):
    d = make_prefix(home / "games", "p")
    assert launch.target_command(d, "notepad", []) == (["notepad"], None)
    setup = tmp_path / "setup.exe"
    setup.write_bytes(b"MZ")
    assert launch.target_command(d, str(setup), ["/S"]) == ([str(setup), "/S"], tmp_path)
    msi = tmp_path / "x.MSI"
    msi.write_bytes(b"")
    assert launch.target_command(d, str(msi), [])[0] == ["msiexec", "/i", str(msi)]
    with pytest.raises(launch.LaunchError, match="no such file"):
        launch.target_command(d, "./missing.exe", [])
