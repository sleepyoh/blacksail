import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402

from blacksail.config import GlobalConfig, PrefixConfig, Program  # noqa: E402
from conftest import make_prefix  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def no_popups(monkeypatch):
    """Modal message boxes would block forever offscreen; record them instead."""
    shown = []
    for name in ("warning", "information"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name, lambda *a, _n=name: shown.append(_n))
    return shown


@pytest.fixture
def window(app, home):
    from blacksail.gui.window import MainWindow

    toml = 'name = "g"\n[[programs]]\nname = "Game"\npath = \'C:\\Program Files (x86)\\Game\\Game.exe\'\n'
    make_prefix(home / "games", "g", toml)
    (home / "games" / "old").mkdir()
    (home / "games" / "old" / "bottle.yml").write_text("Name: old\nRunner: ge-proton11-12\n")
    w = MainWindow()
    yield w
    w.pool.waitForDone(5000)
    w.close()


def names(lw):
    return [lw.item(i).text() for i in range(lw.count())]


def test_lists_and_selection(window):
    assert names(window.prefixes) == ["g", "old"]
    assert window.current[1].name == "g"
    assert names(window.programs) == ["Game"]
    assert window.btn_play.isEnabled() and not window.btn_adopt.isVisible()
    window.prefixes.setCurrentRow(1)
    assert window.current is None and window.programs.count() == 0
    assert window.current_kind == "bottles" and not window.btn_play.isEnabled()


def test_program_dialog(window, home, no_popups):
    from blacksail.gui.dialogs import ProgramDialog

    path, pcfg = window.current
    d = ProgramDialog(path, pcfg.programs[0], {"Game", "Other"})
    d.args.setText("-dx12 -windowed")
    d.env.set_dict({"A": "1"})
    p = d.program()
    assert (p.name, p.args, p.env, p.workdir) == ("Game", "-dx12 -windowed", {"A": "1"}, None)
    d.name.setText("other")
    d.accept()
    assert d.result() == 0 and no_popups == ["warning"]  # name taken: warned, stays open
    d.name.setText("New")
    d.accept()
    assert d.result() == 1


def test_settings_dialog_roundtrip(window):
    from blacksail.gui.dialogs import SettingsDialog

    path, pcfg = window.current
    d = SettingsDialog(pcfg)
    d.mangohud.setChecked(True)
    d.gamescope.setChecked(True)
    d.gamescope_args.setText("-f")
    d.dlls.set_dict({"d3d9": "n"})
    d.runner.setCurrentIndex(d.runner.findData("GE-Proton10-3"))
    window._save(d.apply())
    cfg = PrefixConfig.load(path)
    assert cfg.toggles.mangohud and cfg.toggles.gamescope and cfg.toggles.gamescope_args == "-f"
    assert cfg.dll_overrides == {"d3d9": "n"} and cfg.runner == "GE-Proton10-3"
    assert "MangoHud, Gamescope" in window.subheader.text()


def test_settings_dialog_greys_out_missing_tools(window, monkeypatch):
    from blacksail.gui import dialogs

    monkeypatch.setattr(dialogs.shutil, "which", lambda c: "/usr/bin/mangohud" if c == "mangohud" else None)
    pcfg = window.current[1]
    pcfg.toggles.gamescope = True
    d = dialogs.SettingsDialog(pcfg)
    assert d.mangohud.isEnabled() and d.mangohud.text() == "MangoHud overlay"
    assert not d.gamemode.isEnabled() and "not installed" in d.gamemode.text()
    # already on: can be turned off, but not back on
    assert d.gamescope.isEnabled()
    d.gamescope.setChecked(False)
    assert not d.gamescope.isEnabled()


def test_new_prefix_dialog_args(app, home):
    from blacksail.gui.dialogs import NewPrefixDialog

    d = NewPrefixDialog({"g"}, GlobalConfig.load())
    d.name.setText("g")
    d.accept()
    assert d.result() == 0
    d.name.setText("Witcher3")
    d.deps.setText("d3dx9, vcrun2022")
    assert d.cli_args() == ["new", "Witcher3", "--deps", "d3dx9,vcrun2022"]
    d.runner.setCurrentIndex(d.runner.findData("GE-Proton9-27"))
    assert d.cli_args()[2:4] == ["--runner", "GE-Proton9-27"]


def test_deps_dialog(window):
    from blacksail.gui.dialogs import DepsDialog

    path, pcfg = window.current
    d = DepsDialog(path, pcfg)
    assert sorted(d.list.item(i).data(Qt.UserRole) for i in range(d.list.count())) == [
        "vcrun2022", "webview2",
    ]  # settings verbs aren't offered
    d.search.setText("edge")
    hidden = [d.list.item(i).isHidden() for i in range(d.list.count())]
    assert sorted(hidden) == [False, True]
    d.list.item(0).setCheckState(Qt.Checked)
    assert len(d.selected()) == 1


def test_job_runs_cli_and_refreshes(window):
    loop = QEventLoop()
    results = []
    window.run_job(["adopt", "old"], "Adopt old", lambda ok: (results.append(ok), loop.quit()))
    assert not window.btn_add.isEnabled() or window.job is not None
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    assert results == [True]
    assert "✓ Adopt old" in window.log.toPlainText()
    window.refresh(select="old")
    assert window.current_kind == "blacksail"


def test_scan_and_remove(window, monkeypatch):
    from blacksail.gui import window as win

    path, pcfg = window.current
    monkeypatch.setattr(win.programs, "scan", lambda p: [win.programs.Found(Program("Tool", "t.exe"), path)])
    window.scan()
    assert names(window.programs) == ["Game", "Tool"]
    window.programs.setCurrentRow(1)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a: QtWidgets.QMessageBox.Yes)
    window.remove_program()
    assert names(window.programs) == ["Game"]
    assert [p.name for p in PrefixConfig.load(path).programs] == ["Game"]


def test_new_prefix_dialog_location(app, home):
    from blacksail.gui.dialogs import NewPrefixDialog

    g = GlobalConfig.load()
    d = NewPrefixDialog(set(), g)
    d.name.setText("W")
    assert d.cli_args() == ["new", "W"]
    assert d.where.text().endswith(str(g.prefix_root / "W"))
    d.location.setText(str(home / "ssd"))
    assert d.cli_args() == ["new", "W", "--location", str(home / "ssd")]


def test_new_prefix_dialog_grows_for_long_path(app, home):
    from blacksail.gui.dialogs import NewPrefixDialog

    d = NewPrefixDialog(set(), GlobalConfig.load())
    d.show()
    d.location.setText("/mnt/" + "/".join(["some long folder name"] * 8))
    app.processEvents()
    needed = d.where.heightForWidth(d.where.width())
    assert needed > d.where.fontMetrics().height()  # it wrapped
    assert d.where.height() >= needed
    d.close()


def test_preferences_dialog(app, home):
    from blacksail.gui.dialogs import PreferencesDialog

    g = GlobalConfig.load()
    old = g.prefix_root
    d = PreferencesDialog(g)
    d.location.setText(str(home / "new"))
    d.runner.setCurrentIndex(d.runner.findData("GE-Proton10-3"))
    d.folders.addItem(str(home / "extra"))
    d.apply().save()
    g = GlobalConfig.load()
    assert g.prefix_root == home / "new" and g.default_runner == "GE-Proton10-3"
    assert g.libraries == [old, home / "extra"]
