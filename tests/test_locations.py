import pytest

from blacksail import cli, launch, prefix
from blacksail.config import GlobalConfig
from conftest import make_prefix


def test_set_default_location_keeps_old(home):
    g = GlobalConfig.load()
    old = g.prefix_root
    g.set_default_location(home / "new")
    g.save()
    g = GlobalConfig.load()
    assert g.prefix_root == home / "new" and g.libraries == [old]
    assert g.roots() == [home / "new", old]
    g.set_default_location(old)  # switching back: no duplicates
    assert g.roots() == [old, home / "new"]
    with pytest.raises(Exception, match="default location"):
        g.remove_library(old)


def test_lookup_across_folders(home):
    other = home / "elsewhere"
    make_prefix(home / "games", "a")
    make_prefix(other, "b")
    make_prefix(other, "a")  # same name as one in the default folder
    g = GlobalConfig.load()
    assert prefix.find("b", g) is None
    g.add_library(other)
    g.save()
    assert prefix.find("b") == other / "b"
    assert prefix.find("a") == home / "games" / "a"  # default location wins
    infos = prefix.list_prefixes()
    assert [(i.name, i.shadowed) for i in infos] == [("a", False), ("a", True), ("b", False)]
    assert prefix.open_prefix("b")[1].name == "b"


def test_create_with_location(home, monkeypatch):
    monkeypatch.setattr(launch, "run", lambda spec: (spec.cwd, (lambda d: d.mkdir())(
        __import__("pathlib").Path(spec.env["WINEPREFIX"]) / "drive_c"), 0)[2])
    other = home / "fast-ssd"
    path = prefix.create("x", gcfg=GlobalConfig.load(), location=other)
    assert path == other / "x" and (path / "blacksail.toml").exists()
    assert GlobalConfig.load().libraries == [other]  # remembered
    assert prefix.find("x") == path
    with pytest.raises(prefix.PrefixError, match="already exists"):
        prefix.create("x", gcfg=GlobalConfig.load())  # unique across folders
    monkeypatch.setattr(prefix, "kill", lambda *a: 0)
    prefix.delete("x")
    assert not path.exists() and other.exists()


def test_cli_config_and_list(home, capsys):
    make_prefix(home / "games", "a")
    make_prefix(home / "lib", "b")
    assert cli.main(["config", "--add-folder", str(home / "lib")]) == 0
    capsys.readouterr()
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "a" and f"b  in {home / 'lib'}" in out
    assert cli.main(["config", "--prefix-root", str(home / "lib")]) == 0
    assert "also scanned: " + str(home / "games") in capsys.readouterr().out
    assert cli.main(["config", "--remove-folder", str(home / "games")]) == 0
    assert GlobalConfig.load().roots() == [home / "lib"]


def test_adopt_path_outside_registers_folder(home):
    from test_importer import BLIZZ

    d = home / "old-bottles" / "blizz"
    d.mkdir(parents=True)
    (d / "bottle.yml").write_text(BLIZZ)
    assert cli.main(["adopt", str(d)]) == 0
    assert prefix.find("blizz") == d


def test_symlinked_folder_counts_once(home):
    real = home / "var-mnt" / "Games"
    real.mkdir(parents=True)
    (home / "mnt").symlink_to(home / "var-mnt")
    g = GlobalConfig(prefix_root=home / "mnt" / "Games")
    g.set_default_location(real)  # same folder, other spelling: no change
    assert g.prefix_root == home / "mnt" / "Games" and g.libraries == []
    assert not g.add_library(real)
    g.libraries.append(real)  # even if one sneaks in by hand
    assert g.roots() == [home / "mnt" / "Games"]


def test_default_root_is_neutral(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert GlobalConfig.load().prefix_root == tmp_path / "home" / "Games" / "blacksail"
