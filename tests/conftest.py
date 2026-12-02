import pytest

from blacksail.config import GlobalConfig


WINETRICKS = """\
w_metadata vcrun2022 dlls \\
    title="Visual C++ 2015-2022 libraries" \\
    publisher="Microsoft"
w_metadata webview2 dlls \\
    title="Microsoft Edge WebView2 Evergreen Runtime" \\
    year="2023"
w_metadata win10 settings \\
    title_bg="x" \\
    title="Set Windows version to Windows 10"
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Isolated XDG dirs, a prefix root and a fake installed runner."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    root = tmp_path / "games"
    root.mkdir()
    for name in ("GE-Proton10-3", "GE-Proton11-12", "GE-Proton9-27"):
        r = tmp_path / "data" / "blacksail" / "runners" / name
        (r / "files" / "bin").mkdir(parents=True)
        (r / "proton").write_text("#!/bin/sh\n")
        (r / "protonfixes").mkdir()
        (r / "protonfixes" / "winetricks").write_text(WINETRICKS)
    cfg = GlobalConfig(prefix_root=root)
    cfg.save()
    return tmp_path


def make_prefix(root, name, toml='name = "{name}"\n'):
    d = root / name
    (d / "drive_c" / "Program Files (x86)" / "Game").mkdir(parents=True)
    (d / "drive_c" / "Program Files (x86)" / "Game" / "Game.exe").write_bytes(b"MZ")
    (d / "dosdevices").mkdir()
    (d / "dosdevices" / "c:").symlink_to("../drive_c")
    (d / "blacksail.toml").write_text(toml.format(name=name))
    return d
