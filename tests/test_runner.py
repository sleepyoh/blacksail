import io
import tarfile

import pytest

from blacksail import runner
from blacksail.config import GlobalConfig


def test_normalize():
    assert runner.normalize_name("ge-proton11-12") == "GE-Proton11-12"
    assert runner.normalize_name("GE-Proton9-27-rtsp") == "GE-Proton9-27-rtsp"
    assert runner.normalize_name("soda-11.0-10") == "soda-11.0-10"


def test_installed_sorted_numerically(home):
    assert runner.installed() == ["GE-Proton9-27", "GE-Proton10-3", "GE-Proton11-12"]
    assert runner.default_runner() == "GE-Proton11-12"


def test_default_from_config(home):
    cfg = GlobalConfig.load()
    cfg.default_runner = "GE-Proton10-3"
    assert runner.default_runner(cfg) == "GE-Proton10-3"
    assert runner.resolve(None, cfg).name == "GE-Proton10-3"


def test_resolve_missing(home):
    with pytest.raises(runner.RunnerError, match="not installed"):
        runner.resolve("GE-Proton1-1")
    assert runner.resolve("ge-proton11-12").name == "GE-Proton11-12"


def test_import_uses_version_file(home, tmp_path):
    src = tmp_path / "ge-proton11-12"
    (src / "files").mkdir(parents=True)
    (src / "proton").write_text("")
    (src / "version").write_text("1793687165 GE-Proton11-13\n")
    assert runner.import_dir(src) == "GE-Proton11-13"
    assert "GE-Proton11-13" in runner.installed()
    with pytest.raises(runner.RunnerError, match="already exists"):
        runner.import_dir(src)


def _tar(names):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for n in names:
            info = tarfile.TarInfo(n)
            t.addfile(info, io.BytesIO(b""))
    buf.seek(0)
    return tarfile.open(fileobj=buf)


def test_safe_members_rejects_escape():
    with pytest.raises(runner.RunnerError):
        list(runner._safe_members(_tar(["GE-Proton1-1/proton", "../evil"]), "GE-Proton1-1"))
    with pytest.raises(runner.RunnerError):
        list(runner._safe_members(_tar(["other/x"]), "GE-Proton1-1"))
    ok = list(runner._safe_members(_tar(["GE-Proton1-1/proton"]), "GE-Proton1-1"))
    assert len(ok) == 1


def test_top_dir():
    assert runner._top_dir(_tar(["GE-Proton11-16-x86_64/", "GE-Proton11-16-x86_64/proton"])) == (
        "GE-Proton11-16-x86_64"
    )
    assert runner._top_dir(_tar(["./GE-Proton9-1/proton"])) == "GE-Proton9-1"
    with pytest.raises(runner.RunnerError):
        runner._top_dir(_tar(["../x"]))
