from blacksail import programs
from blacksail.config import PrefixConfig, Program
from lnkbuild import build


def test_windows_split():
    w = programs.windows_split
    assert w("") == []
    assert w("--productcode=w3") == ["--productcode=w3"]
    assert w(r'-a "C:\Program Files\x" b\c') == ["-a", r"C:\Program Files\x", r"b\c"]
    assert w(r'"a\"b" "q""x"') == ['a"b', 'q"x']
    assert w(r'"dir\\" next') == ["dir\\", "next"]


def make_menu(prefix, rel, name, data):
    d = prefix / "drive_c" / rel / "Microsoft/Windows/Start Menu/Programs/Game"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.lnk").write_bytes(data)


def test_scan(tmp_path):
    p = tmp_path / "pfx"
    make_menu(p, "ProgramData", "Game", build(r"C:\Games\G\game.exe", "-x", r"C:\Games\G"))
    make_menu(p, "ProgramData", "Uninstall Game", build(r"C:\Games\G\unins000.exe"))
    make_menu(p, "ProgramData", "Manual", build(r"C:\Games\G\manual.pdf"))
    make_menu(p, "users/steamuser/AppData/Roaming", "Tool", build(r"C:\Games\G\tool.exe", "/s path", r"C:\Other"))
    (p / "drive_c/users/me").symlink_to("steamuser")  # Proton's username link: no duplicates
    found = programs.scan(p)
    assert [(f.program.name, f.program.args, f.program.workdir) for f in found] == [
        ("Game", "-x", None),
        ("Tool", "/s path", r"C:\Other"),
    ]
    assert [f.program.name for f in programs.scan(p, include_uninstallers=True)] == [
        "Game", "Uninstall Game", "Tool",
    ]
    cfg = PrefixConfig("x", programs=[Program("Tool", "elsewhere.exe")])
    assert [a.name for a in programs.add_found(cfg, found)] == ["Game"]
    assert programs.add_found(cfg, found) == []
