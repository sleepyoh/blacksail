"""Dialogs: new prefix, program editor, prefix settings, deps picker."""

from __future__ import annotations

import shlex
import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from blacksail import deps, launch, runner
from blacksail.config import GlobalConfig, PrefixConfig, Program


def _buttons(dialog: QDialog, ok_text: str = "OK") -> QDialogButtonBox:
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok_text)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


def _none_if_empty(text: str) -> str | None:
    text = text.strip()
    return text or None


class KeyValueTable(QWidget):
    """Two-column editor for env vars / DLL overrides."""

    def __init__(self, key_label: str, value_label: str, parent=None):
        super().__init__(parent)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([key_label, value_label])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        add = QPushButton("Add")
        rm = QPushButton("Remove")
        add.clicked.connect(lambda: self._add_row("", ""))
        rm.clicked.connect(self._remove_rows)
        buttons = QHBoxLayout()
        buttons.addWidget(add)
        buttons.addWidget(rm)
        buttons.addStretch()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.table)
        lay.addLayout(buttons)
        self.table.setMinimumHeight(110)

    def _add_row(self, k: str, v: str) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(k))
        self.table.setItem(r, 1, QTableWidgetItem(v))
        if not k:
            self.table.editItem(self.table.item(r, 0))

    def _remove_rows(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)

    def set_dict(self, d: dict[str, str]) -> None:
        self.table.setRowCount(0)
        for k, v in d.items():
            self._add_row(k, v)

    def get_dict(self) -> dict[str, str]:
        out = {}
        for r in range(self.table.rowCount()):
            k = self.table.item(r, 0)
            v = self.table.item(r, 1)
            key = k.text().strip() if k else ""
            if key:
                out[key] = v.text() if v else ""
        return out


def _runner_combo(current: str | None, *, allow_default: bool = True) -> QComboBox:
    combo = QComboBox()
    if allow_default:
        combo.addItem(f"Default ({runner.default_runner() or 'none installed'})", None)
    for name in reversed(runner.installed()):
        combo.addItem(name, name)
    i = combo.findData(current)
    if i >= 0:
        combo.setCurrentIndex(i)
    elif current:
        combo.addItem(f"{current} (not installed)", current)
        combo.setCurrentIndex(combo.count() - 1)
    return combo


# ---------------------------------------------------------------- new prefix


def _folder_row(edit: QLineEdit, parent: QWidget, title: str) -> QHBoxLayout:
    def pick():
        d = QFileDialog.getExistingDirectory(parent, title, edit.text() or str(Path.home()))
        if d:
            edit.setText(d)

    browse = QPushButton("Browse…")
    browse.clicked.connect(pick)
    row = QHBoxLayout()
    row.addWidget(edit)
    row.addWidget(browse)
    return row


class WrappedLabel(QLabel):
    """Word-wrapped label that keeps room for all its lines, growing the window if needed."""

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        self.setMinimumHeight(0)  # heightForWidth() never goes below the minimum
        self.setMinimumHeight(self.heightForWidth(self.width()))


class NewPrefixDialog(QDialog):
    def __init__(self, existing: set[str], gcfg: GlobalConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New prefix")
        self.existing = existing
        self.default_location = gcfg.prefix_root
        self.name = QLineEdit()
        self.name.setPlaceholderText("folder name, e.g. Witcher3")
        self.location = QLineEdit(str(gcfg.prefix_root))
        self.location.setToolTip(
            "Folder the prefix is created in. The default is set in Preferences; "
            "another folder is remembered so the prefix shows up in the list."
        )
        self.runner = _runner_combo(None)
        self.deps = QLineEdit()
        self.deps.setPlaceholderText("optional winetricks verbs, e.g. d3dx9 vcrun2022")
        self.where = WrappedLabel()
        self.name.textChanged.connect(self._update_where)
        self.location.textChanged.connect(self._update_where)
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Location", _folder_row(self.location, self, "Create the prefix in"))
        form.addRow("", self.where)
        form.addRow("Runner", self.runner)
        form.addRow("Dependencies", self.deps)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(_buttons(self, "Create"))
        self._update_where()
        self.resize(560, 0)

    def _location(self) -> Path:
        text = self.location.text().strip()
        return Path(text).expanduser() if text else self.default_location

    def _update_where(self, *_):
        n = self.name.text().strip() or "<name>"
        self.where.setText(f"→ {self._location() / n}")

    def accept(self) -> None:
        n = self.name.text().strip()
        if not n or "/" in n or n.startswith(".") or n in self.existing:
            QMessageBox.warning(self, "New prefix", "Pick a new name without '/'.")
            return
        loc = self._location()
        if not loc.is_absolute():
            QMessageBox.warning(self, "New prefix", "Location must be a full path.")
            return
        if (loc / n).exists():
            QMessageBox.warning(self, "New prefix", f"{loc / n} already exists.")
            return
        super().accept()

    def cli_args(self) -> list[str]:
        args = ["new", self.name.text().strip()]
        if self._location() != self.default_location:
            args += ["--location", str(self._location())]
        if self.runner.currentData():
            args += ["--runner", self.runner.currentData()]
        verbs = self.deps.text().replace(",", " ").split()
        if verbs:
            args += ["--deps", ",".join(verbs)]
        return args


class PreferencesDialog(QDialog):
    """Global settings: default location for new prefixes, other folders, default runner."""

    def __init__(self, gcfg: GlobalConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.gcfg = gcfg
        self.location = QLineEdit(str(gcfg.prefix_root))
        self.runner = QComboBox()
        self.runner.addItem("Newest installed", None)
        for name in reversed(runner.installed()):
            self.runner.addItem(name, name)
        i = self.runner.findData(gcfg.default_runner)
        self.runner.setCurrentIndex(max(i, 0))

        self.folders = QListWidget()
        for lib in gcfg.libraries:
            self.folders.addItem(str(lib))
        add = QPushButton("Add…")
        rm = QPushButton("Remove")
        add.clicked.connect(self._add_folder)
        rm.clicked.connect(self._remove_folder)
        frow = QHBoxLayout()
        frow.addWidget(add)
        frow.addWidget(rm)
        frow.addStretch()
        folders = QGroupBox("Other folders with prefixes")
        fl = QVBoxLayout(folders)
        note = QLabel(
            "blacksail also lists prefixes found here. Removing a folder only stops "
            "listing it; nothing is deleted. Changing the default location keeps the "
            "old one here."
        )
        note.setWordWrap(True)
        fl.addWidget(note)
        fl.addWidget(self.folders)
        fl.addLayout(frow)

        form = QFormLayout()
        form.addRow("New prefixes go in", _folder_row(self.location, self, "Default location"))
        form.addRow("Default runner", self.runner)
        form.addRow("", QLabel("Used by new prefixes and by prefixes without a runner set."))
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(folders)
        lay.addWidget(_buttons(self, "Save"))
        self.resize(600, 460)

    def _add_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder with prefixes", str(Path.home()))
        if d and not self.folders.findItems(d, Qt.MatchExactly):
            self.folders.addItem(d)

    def _remove_folder(self) -> None:
        for item in self.folders.selectedItems():
            self.folders.takeItem(self.folders.row(item))

    def accept(self) -> None:
        loc = Path(self.location.text().strip()).expanduser()
        if not loc.is_absolute():
            QMessageBox.warning(self, "Preferences", "The default location must be a full path.")
            return
        super().accept()

    def apply(self) -> GlobalConfig:
        g = self.gcfg
        g.libraries = [Path(self.folders.item(i).text()) for i in range(self.folders.count())]
        g.set_default_location(Path(self.location.text().strip()).expanduser())
        g.default_runner = self.runner.currentData()
        return g


# ---------------------------------------------------------------- program


class ProgramDialog(QDialog):
    def __init__(self, prefix_dir: Path, prog: Program | None, taken: set[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit program" if prog else "Add program")
        self.prefix_dir = prefix_dir
        self.taken = {t.lower() for t in taken} - ({prog.name.lower()} if prog else set())
        prog = prog or Program(name="", path="")

        self.name = QLineEdit(prog.name)
        self.path = QLineEdit(prog.path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path)
        path_row.addWidget(browse)
        self.args = QLineEdit(prog.args)
        self.args.setPlaceholderText("e.g. -dx12 -windowed")
        self.workdir = QLineEdit(prog.workdir or "")
        self.workdir.setPlaceholderText("default: the exe's folder")
        self.gameid = QLineEdit(prog.gameid or "")
        self.gameid.setPlaceholderText("umu-default")
        self.store = QLineEdit(prog.store or "")
        self.store.setPlaceholderText("e.g. gog, egs (optional)")
        self.env = KeyValueTable("Variable", "Value")
        self.env.set_dict(prog.env)

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Executable", path_row)
        form.addRow("Arguments", self.args)
        form.addRow("Working dir", self.workdir)
        form.addRow("umu GAMEID", self.gameid)
        form.addRow("umu STORE", self.store)
        env_box = QGroupBox("Environment (WINEDLLOVERRIDES is merged with the prefix's)")
        QVBoxLayout(env_box).addWidget(self.env)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(env_box)
        lay.addWidget(_buttons(self, "Save"))
        self.resize(620, 480)

    def _browse(self) -> None:
        start = str(self.prefix_dir / "drive_c")
        try:
            current = launch.host_path(self.prefix_dir, self.path.text()) if self.path.text() else None
            if current and current.parent.is_dir():
                start = str(current.parent)
        except launch.LaunchError:
            pass
        f, _ = QFileDialog.getOpenFileName(
            self, "Executable", start, "Windows programs (*.exe *.msi *.bat);;All files (*)"
        )
        if f:
            self.path.setText(launch.host_to_windows(self.prefix_dir, Path(f)))
            if not self.name.text().strip():
                self.name.setText(Path(f).stem)

    def accept(self) -> None:
        name = self.name.text().strip()
        if not name or name.lower() in self.taken:
            QMessageBox.warning(self, "Program", "Give the program a name that isn't used yet.")
            return
        try:
            exe = launch.host_path(self.prefix_dir, self.path.text().strip())
        except launch.LaunchError as e:
            QMessageBox.warning(self, "Program", str(e))
            return
        if not exe.is_file():
            QMessageBox.warning(self, "Program", f"No such file:\n{exe}")
            return
        try:
            shlex.split(self.args.text())
        except ValueError as e:
            QMessageBox.warning(self, "Program", f"Arguments: {e}")
            return
        super().accept()

    def program(self) -> Program:
        return Program(
            name=self.name.text().strip(),
            path=self.path.text().strip(),
            args=self.args.text().strip(),
            workdir=_none_if_empty(self.workdir.text()),
            env=self.env.get_dict(),
            gameid=_none_if_empty(self.gameid.text()),
            store=_none_if_empty(self.store.text()),
        )


# ---------------------------------------------------------------- prefix settings


class SettingsDialog(QDialog):
    def __init__(self, pcfg: PrefixConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Settings: {pcfg.name}")
        self.pcfg = pcfg
        t = pcfg.toggles

        self.runner = _runner_combo(pcfg.runner)
        self.gameid = QLineEdit(pcfg.gameid or "")
        self.gameid.setPlaceholderText("umu-default")
        form = QFormLayout()
        form.addRow("Runner", self.runner)
        form.addRow("Default GAMEID", self.gameid)

        self.mangohud = QCheckBox("MangoHud overlay")
        self.gamemode = QCheckBox("GameMode")
        self.wayland = QCheckBox("Native Wayland (PROTON_ENABLE_WAYLAND)")
        self.hdr = QCheckBox("HDR (DXVK_HDR + PROTON_ENABLE_HDR)")
        self.gamescope = QCheckBox("Gamescope")
        self.gamescope_args = QLineEdit(t.gamescope_args)
        self.gamescope_args.setPlaceholderText("e.g. -W 2560 -H 1440 -f")
        for box, on in (
            (self.mangohud, t.mangohud),
            (self.gamemode, t.gamemode),
            (self.wayland, t.wayland),
            (self.hdr, t.hdr),
            (self.gamescope, t.gamescope),
        ):
            box.setChecked(on)
        for box, cmd in (
            (self.mangohud, "mangohud"),
            (self.gamemode, "gamemoderun"),
            (self.gamescope, "gamescope"),
        ):
            if not shutil.which(cmd):
                box.setText(f"{box.text()} (not installed)")
                # One that's already on stays clickable so it can be turned off.
                box.setEnabled(box.isChecked())
                box.toggled.connect(box.setEnabled)
        self.gamescope.toggled.connect(self.gamescope_args.setEnabled)
        self.gamescope_args.setEnabled(t.gamescope)
        toggles = QGroupBox("Toggles")
        tl = QVBoxLayout(toggles)
        for w in (self.mangohud, self.gamemode, self.wayland, self.hdr, self.gamescope):
            tl.addWidget(w)
        gs = QFormLayout()
        gs.addRow("Gamescope arguments", self.gamescope_args)
        tl.addLayout(gs)

        self.env = KeyValueTable("Variable", "Value")
        self.env.set_dict(pcfg.env)
        env_box = QGroupBox("Environment")
        QVBoxLayout(env_box).addWidget(self.env)
        self.dlls = KeyValueTable("DLL", "Mode (n, b, n,b, or empty to disable)")
        self.dlls.set_dict(pcfg.dll_overrides)
        dll_box = QGroupBox("DLL overrides")
        QVBoxLayout(dll_box).addWidget(self.dlls)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(toggles)
        lay.addWidget(env_box)
        lay.addWidget(dll_box)
        lay.addWidget(_buttons(self, "Save"))
        self.resize(560, 720)

    def apply(self) -> PrefixConfig:
        p = self.pcfg
        p.runner = self.runner.currentData()
        p.gameid = _none_if_empty(self.gameid.text())
        t = p.toggles
        t.mangohud = self.mangohud.isChecked()
        t.gamemode = self.gamemode.isChecked()
        t.wayland = self.wayland.isChecked()
        t.hdr = self.hdr.isChecked()
        t.gamescope = self.gamescope.isChecked()
        t.gamescope_args = self.gamescope_args.text().strip()
        p.env = self.env.get_dict()
        p.dll_overrides = self.dlls.get_dict()
        return p


# ---------------------------------------------------------------- deps


class DepsDialog(QDialog):
    def __init__(self, prefix_dir: Path, pcfg: PrefixConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Install dependencies: {pcfg.name}")
        rpath = runner.resolve(pcfg.runner)
        self.verbs = deps.available(rpath)
        have = set(deps.installed(prefix_dir)) | set(pcfg.deps)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search, e.g. vcrun, d3dx, webview, font")
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        for v in sorted(self.verbs.values(), key=lambda v: (v.category != "dlls", v.name)):
            if v.category == "settings":
                continue
            mark = "  ✓ installed" if v.name in have else ""
            title = v.title if len(v.title) <= 70 else v.title[:67] + "…"
            item = QListWidgetItem(f"{v.name}  —  {title}{mark}")
            item.setData(Qt.UserRole, v.name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            item.setToolTip(f"{v.category}: {v.title}")
            self.list.addItem(item)
        self.list.itemChanged.connect(self._update_label)
        self.picked = QLabel()
        lay = QVBoxLayout(self)
        recorded = QLabel(f"Recorded: {' '.join(pcfg.deps) or 'none'}")
        recorded.setWordWrap(True)
        lay.addWidget(recorded)
        lay.addWidget(self.search)
        lay.addWidget(self.list)
        lay.addWidget(self.picked)
        lay.addWidget(_buttons(self, "Install"))
        self._update_label()
        self.resize(640, 560)

    def _filter(self, text: str) -> None:
        t = text.lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(t) and t not in item.text().lower())

    def selected(self) -> list[str]:
        return [
            self.list.item(i).data(Qt.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.Checked
        ]

    def _update_label(self, *_):
        s = self.selected()
        self.picked.setText(f"Selected: {' '.join(s)}" if s else "Tick the ones to install.")
