import pytest

from blacksail import cli, deps, launch
from blacksail.config import PrefixConfig
from conftest import make_prefix


@pytest.fixture
def rpath(home):
    return home / "data" / "blacksail" / "runners" / "GE-Proton11-12"


def test_available_and_search(rpath):
    v = deps.available(rpath)
    assert set(v) == {"vcrun2022", "webview2", "win10"}
    assert v["win10"].category == "settings" and v["win10"].title.startswith("Set Windows")
    assert [x.name for x in deps.search(rpath, "edge")] == ["webview2"]


def test_plan(home, rpath):
    d = make_prefix(home / "games", "p")
    (d / "winetricks.log").write_text("vcrun2022\nwin10\n")
    plan = deps.plan(d, rpath, ["vcrun2022", "webview2", "win10", "vd=1280x720", "webview2"])
    assert plan.already == ["vcrun2022"]
    assert plan.install == ["webview2", "win10", "vd=1280x720"]  # settings can be reapplied
    with pytest.raises(deps.DepsError, match="vcrun2099"):
        deps.plan(d, rpath, ["vcrun2099"])
    assert deps.plan(d, rpath, ["vcrun2099"], check=False).install == ["vcrun2099"]


def test_record_skips_settings(rpath):
    cfg = PrefixConfig("p", deps=["d3dx9"])
    deps.record(cfg, rpath, ["vcrun2022", "win10", "d3dx9", "vd=1x1"])
    assert cfg.deps == ["d3dx9", "vcrun2022"]


def test_cli_install(home, monkeypatch, capsys):
    d = make_prefix(home / "games", "p")
    (d / "winetricks.log").write_text("vcrun2022\n")
    ran = []
    monkeypatch.setattr(launch, "run", lambda spec: ran.append(spec.argv) or 0)
    assert cli.main(["deps", "p", "vcrun2022", "webview2", "win10"]) == 0
    assert ran == [["umu-run", "winetricks", "webview2", "win10"]]
    assert PrefixConfig.load(d).deps == ["webview2"]
    assert "already installed: vcrun2022" in capsys.readouterr().out

    ran.clear()
    assert cli.main(["deps", "p", "vcrun2022"]) == 0
    assert ran == []  # nothing left to do, umu isn't called

    monkeypatch.setattr(launch, "run", lambda spec: 1)
    assert cli.main(["deps", "p", "webview2"]) == 1
    assert "winetricks failed" in capsys.readouterr().err


def test_cli_new_checks_verbs_first(home):
    assert cli.main(["new", "q", "--deps", "vcrun2022,nope"]) == 1
    assert not (home / "games" / "q").exists()
