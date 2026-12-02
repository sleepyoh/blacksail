from blacksail import cli, launch
from conftest import make_prefix


def test_list(home, capsys):
    make_prefix(home / "games", "mine")
    (home / "games" / "old").mkdir()
    (home / "games" / "old" / "bottle.yml").write_text("")
    (home / "games" / "junk").mkdir()
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "mine" in out and "(Bottles, not adopted)" in out and "junk" not in out


def test_run_dry_run_program_and_chain(home, tmp_path, capsys):
    toml = 'name = "g"\n[[programs]]\nname = "Game"\npath = \'C:\\Program Files (x86)\\Game\\Game.exe\'\n'
    make_prefix(home / "games", "g", toml)
    assert cli.main(["run", "-n", "g", "game", "--", "-windowed"]) == 0
    out = capsys.readouterr().out
    assert "Game.exe' -windowed" in out and "GAMEID=umu-default" in out
    a, b = tmp_path / "a.exe", tmp_path / "b.exe"
    a.write_bytes(b"")
    b.write_bytes(b"")
    assert cli.main(["run", "-n", "g", str(a), str(b)]) == 0
    out = capsys.readouterr().out
    assert out.index("a.exe") < out.index("b.exe")


def test_run_chain_stops_on_failure(home, tmp_path, monkeypatch):
    make_prefix(home / "games", "g")
    ran = []
    monkeypatch.setattr(launch, "run", lambda spec: ran.append(spec.argv[-1]) or 1)
    a, b = tmp_path / "a.exe", tmp_path / "b.exe"
    a.write_bytes(b"")
    b.write_bytes(b"")
    assert cli.main(["run", "g", str(a), str(b)]) == 1
    assert ran == [str(a)]


def test_run_errors(home, capsys):
    make_prefix(home / "games", "g")
    (home / "games" / "old").mkdir()
    (home / "games" / "old" / "bottle.yml").write_text("")
    assert cli.main(["run", "old", "x"]) == 1
    assert "hasn't been adopted" in capsys.readouterr().err
    assert cli.main(["run", "nope", "x"]) == 1
    assert cli.main(["run", "g"]) == 1
    assert cli.main(["run", "g", "a", "b", "--", "x"]) == 1


def test_rm(home, monkeypatch):
    d = make_prefix(home / "games", "g")
    icons = home / "data" / "blacksail" / "icons"
    (icons / "g").mkdir(parents=True)
    (icons / "g-x").mkdir()
    monkeypatch.setattr("blacksail.prefix.kill", lambda *a: 0)
    assert cli.main(["rm", "g"]) == 1  # no tty, no --yes
    assert d.exists()
    assert cli.main(["rm", "--yes", "g"]) == 0
    assert not d.exists()
    assert [p.name for p in icons.iterdir()] == ["g-x"]


def test_rm_refuses_bottles_prefix(home):
    (home / "games" / "old").mkdir()
    (home / "games" / "old" / "bottle.yml").write_text("")
    assert cli.main(["rm", "--yes", "old"]) == 1
    assert (home / "games" / "old").exists()


def test_program_add_ls_rm(home, tmp_path, capsys):
    make_prefix(home / "games", "g")
    exe = tmp_path / "Assetto" / "acr.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    assert cli.main(["program", "add", "g", "Rally", str(exe), "--env", "A=1", "--", "-dx12"]) == 0
    assert cli.main(["program", "add", "g", "Rally", str(exe)]) == 1  # exists
    assert cli.main(["program", "add", "g", "Win", r"C:\Program Files (x86)\Game\Game.exe"]) == 0
    assert cli.main(["program", "add", "g", "Bad", r"C:\nope.exe"]) == 1
    capsys.readouterr()
    assert cli.main(["program", "ls", "g"]) == 0
    out = capsys.readouterr().out
    assert f"Rally: {exe}  -dx12" in out and "env: A=1" in out and "Win: C:" in out
    assert cli.main(["run", "-n", "g", "rally"]) == 0
    assert "A=1" in capsys.readouterr().out
    assert cli.main(["program", "add", "g", "Rally", str(exe), "--replace", "--args=-a 'b c'"]) == 0
    assert cli.main(["run", "-n", "g", "rally"]) == 0
    assert "acr.exe -a 'b c'" in capsys.readouterr().out
    assert cli.main(["program", "rm", "g", "Rally"]) == 0
    assert cli.main(["program", "rm", "g", "Rally"]) == 1


def test_adopt_cli_dry_run(home, capsys):
    from test_importer import BLIZZ

    (home / "games" / "blizz").mkdir()
    (home / "games" / "blizz" / "bottle.yml").write_text(BLIZZ)
    assert cli.main(["adopt", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would adopt blizz" in out and "Battle.net" in out
    assert not (home / "games" / "blizz" / "blacksail.toml").exists()
    assert cli.main(["adopt"]) == 0
    assert (home / "games" / "blizz" / "blacksail.toml").exists()
    assert cli.main(["adopt"]) == 0
    assert "no Bottles prefixes left" in capsys.readouterr().out


def test_repair_users(home):
    import os
    import pwd

    from blacksail import prefix

    me = pwd.getpwuid(os.getuid()).pw_name
    d = make_prefix(home / "games", "g")
    users = d / "drive_c" / "users"
    (users / "steamuser").mkdir(parents=True)
    (users / me).symlink_to("../../../../../../var/elsewhere/steamuser")  # Bottles-style, broken
    assert prefix.repair_users(d) == [f"drive_c/users/{me} -> steamuser"]
    assert os.readlink(users / me) == "steamuser" and (users / me).is_dir()
    assert prefix.repair_users(d) == []  # healthy links are left alone


def test_run_unknown_name(home, capsys):
    make_prefix(home / "games", "g", 'name = "g"\n[[programs]]\nname = "Game"\npath = "C:\\\\x.exe"\n')
    wine = home / "data/blacksail/runners/GE-Proton11-12/files/lib/wine/x86_64-windows"
    wine.mkdir(parents=True)
    (wine / "notepad.exe").write_bytes(b"MZ")
    assert cli.main(["run", "-n", "g", "notepad"]) == 0
    capsys.readouterr()
    assert cli.main(["run", "-n", "g", "gmae"]) == 1
    err = capsys.readouterr().err
    assert "not a saved program" in err and '"Game"' in err
