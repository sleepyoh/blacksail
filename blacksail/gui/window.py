"""Main window: prefixes on the left, the selected prefix's programs on the right."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

from PySide6.QtCore import (
    QIODevice,
    QObject,
    QProcess,
    QProcessEnvironment,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import QAction, QFont, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from blacksail import icons, prefix, programs, runner
from blacksail.config import ConfigError, GlobalConfig, PrefixConfig, state_dir
from blacksail.gui.dialogs import (
    DepsDialog,
    NewPrefixDialog,
    PreferencesDialog,
    ProgramDialog,
    SettingsDialog,
)

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
NOISE = ("WARNING: radv is not a conformant Vulkan implementation",)


def cli_command(args: list[str]) -> tuple[str, list[str]]:
    """The blacksail CLI, run with the same Python as the GUI."""
    return sys.executable, ["-m", "blacksail", *args]


def log_path(prefix_name: str) -> Path:
    return state_dir() / "logs" / f"{prefix_name}.log"


# ---------------------------------------------------------------- background icon loading


class _IconSignals(QObject):
    loaded = Signal(str, str, str)  # prefix, program, png path ("" = none)


class _IconTask(QRunnable):
    def __init__(self, signals, prefix_dir, pcfg, prog):
        super().__init__()
        self.signals, self.prefix_dir, self.pcfg, self.prog = signals, prefix_dir, pcfg, prog

    def run(self):
        try:
            path = icons.find_icon(self.prefix_dir, self.pcfg, self.prog) or ""
        except Exception:  # a broken exe must not take the GUI down
            path = ""
        self.signals.loaded.emit(self.pcfg.name, self.prog.name, path)


# ---------------------------------------------------------------- window


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("blacksail")
        self.resize(1000, 680)
        self.gcfg = GlobalConfig.load()
        self.current: tuple[Path, PrefixConfig] | None = None
        self.current_kind: str | None = None
        self.job: QProcess | None = None
        self.job_done = None
        self.pool = QThreadPool.globalInstance()
        self.icon_signals = _IconSignals()
        self.icon_signals.loaded.connect(self._icon_loaded)
        self.icon_cache: dict[tuple[str, str], QIcon] = {}
        self.fallback_icon = QIcon.fromTheme("applications-games", QIcon.fromTheme("wine"))

        # left: prefixes
        self.prefixes = QListWidget()
        self.prefixes.currentItemChanged.connect(lambda *_: self.show_prefix())

        # right: header + programs + buttons
        self.header = QLabel()
        f = self.header.font()
        f.setPointSizeF(f.pointSizeF() * 1.3)
        f.setBold(True)
        self.header.setFont(f)
        self.subheader = QLabel()
        self.subheader.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.subheader.setWordWrap(True)
        self.programs = QListWidget()
        self.programs.setIconSize(QSize(48, 48))
        self.programs.setSpacing(2)
        self.programs.itemDoubleClicked.connect(lambda *_: self.play())
        self.programs.currentItemChanged.connect(lambda *_: self._update_buttons())

        self.btn_play = QPushButton(QIcon.fromTheme("media-playback-start"), "Play")
        self.btn_play.clicked.connect(self.play)
        self.btn_add = QPushButton("Add…")
        self.btn_add.clicked.connect(self.add_program)
        self.btn_edit = QPushButton("Edit…")
        self.btn_edit.clicked.connect(self.edit_program)
        self.btn_remove = QPushButton("Remove")
        self.btn_remove.clicked.connect(self.remove_program)
        self.btn_scan = QPushButton("Scan Start Menu")
        self.btn_scan.clicked.connect(self.scan)
        self.btn_adopt = QPushButton("Adopt from Bottles")
        self.btn_adopt.clicked.connect(self.adopt)
        row = QHBoxLayout()
        for b in (self.btn_play, self.btn_add, self.btn_edit, self.btn_remove, self.btn_scan):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.btn_adopt)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.addWidget(self.header)
        rl.addWidget(self.subheader)
        rl.addWidget(self.programs, 1)
        rl.addLayout(row)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.prefixes)
        top.addWidget(right)
        top.setStretchFactor(1, 1)
        top.setSizes([230, 770])

        # bottom: log
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        self.log.setFont(mono)
        self.log.setPlaceholderText("Output of jobs (create, deps, kill, …) shows up here.")

        main = QSplitter(Qt.Vertical)
        main.addWidget(top)
        main.addWidget(self.log)
        main.setStretchFactor(0, 1)
        main.setSizes([500, 180])
        self.setCentralWidget(main)

        self._build_toolbar()
        self.statusBar()
        self.refresh()

    # ------------------------------------------------------------ toolbar

    def _action(self, text, icon, slot, shortcut=None, prefix_only=True) -> QAction:
        a = QAction(QIcon.fromTheme(icon), text, self)
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.setProperty("prefix_only", prefix_only)
        return a

    def _build_toolbar(self) -> None:
        """Menus hold every action; the toolbar only the everyday ones."""
        new = self._action("New prefix…", "list-add", self.new_prefix, "Ctrl+N", prefix_only=False)
        run_exe = self._action("Run .exe…", "system-run", self.run_exe, "Ctrl+R")
        browse = self._action("Browse C:", "folder-open", self.browse)
        winecfg = self._action("Winecfg", "preferences-system", lambda: self.tool("winecfg"))
        regedit = self._action("Regedit", "document-edit", lambda: self.tool("regedit"))
        deps_ = self._action("Dependencies…", "package-x-generic", self.install_deps)
        settings = self._action("Settings…", "configure", self.settings)
        log = self._action("Show last log", "text-x-generic", self.show_log, "Ctrl+L")
        kill = self._action("Kill", "process-stop", self.kill)
        delete = self._action("Delete prefix…", "edit-delete", self.delete)
        self.actions_ = [run_exe, browse, winecfg, regedit, deps_, settings, log, kill, delete]
        self.runner_action = self._action(
            "Install latest GE-Proton", "download", self.install_runner, prefix_only=False
        )
        self.prefs_action = self._action(
            "Preferences…", "preferences-other", self.preferences, "Ctrl+,", prefix_only=False
        )
        self.new_action = new
        quit_ = self._action("Quit", "application-exit", self.close, "Ctrl+Q", prefix_only=False)

        app_menu = self.menuBar().addMenu("&blacksail")
        app_menu.addAction(new)
        app_menu.addSeparator()
        app_menu.addAction(self.prefs_action)
        app_menu.addAction(self.runner_action)
        app_menu.addSeparator()
        app_menu.addAction(quit_)
        pm = self.menuBar().addMenu("&Prefix")
        for act in (run_exe, browse, None, winecfg, regedit, deps_, settings, None, log, kill,
                    None, delete):
            pm.addSeparator() if act is None else pm.addAction(act)

        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.toggleViewAction().setVisible(False)  # no "hide toolbar" right-click entry
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        for act in (new, None, run_exe, browse, winecfg, deps_, settings, None, kill):
            tb.addSeparator() if act is None else tb.addAction(act)
        self.toolbar = tb
        # Never narrower than the toolbar, so Qt doesn't fold actions into its » popup.
        self.setMinimumWidth(max(tb.sizeHint().width() + 24, 640))

    # ------------------------------------------------------------ state

    def refresh(self, select: str | None = None) -> None:
        self.gcfg = GlobalConfig.load()
        cur = self.prefixes.currentItem()
        keep = select or (cur.data(Qt.UserRole) if cur else None)
        self.prefixes.blockSignals(True)
        self.prefixes.clear()
        for info in prefix.list_prefixes(self.gcfg):
            item = QListWidgetItem(info.name)
            item.setData(Qt.UserRole, info.name)
            item.setData(Qt.UserRole + 1, info.kind)
            item.setToolTip(str(info.path))
            if info.shadowed:
                item.setData(Qt.UserRole + 1, "shadowed")
                item.setText(f"{info.name}  ({info.path.parent})")
            if info.kind != "blacksail" or info.shadowed:
                item.setForeground(self.palette().placeholderText())
            self.prefixes.addItem(item)
            if info.name == keep and not info.shadowed:
                self.prefixes.setCurrentItem(item)
        if self.prefixes.currentItem() is None and self.prefixes.count():
            self.prefixes.setCurrentRow(0)
        self.prefixes.blockSignals(False)
        self.show_prefix()
        rname = runner.default_runner(self.gcfg)
        self.statusBar().showMessage(
            f"New prefixes go in {self.gcfg.prefix_root}  ·  runner {rname or 'none installed'}"
        )

    def show_prefix(self) -> None:
        item = self.prefixes.currentItem()
        self.programs.clear()
        self.current = None
        self.current_kind = item.data(Qt.UserRole + 1) if item else None
        if item is None:
            self.header.setText("No prefixes")
            self.subheader.setText(f"Create one with New, or put prefixes in {self.gcfg.prefix_root}.")
        elif self.current_kind != "blacksail":
            name = item.data(Qt.UserRole)
            self.header.setText(name)
            self.subheader.setText(
                {
                    "bottles": "This is a Bottles prefix that blacksail hasn't adopted yet. "
                    "Adopting adds a blacksail.toml next to bottle.yml and leaves Bottles' "
                    "files alone.",
                    "shadowed": f"{item.toolTip()} has the same name as a prefix in an earlier "
                    "folder, so it can't be opened by name. Rename one of the folders.",
                }.get(self.current_kind, "A plain Wine prefix without blacksail.toml.")
            )
        else:
            try:
                self.current = prefix.open_prefix(item.data(Qt.UserRole), self.gcfg)
            except (prefix.PrefixError, ConfigError) as e:
                self.header.setText(item.data(Qt.UserRole))
                self.subheader.setText(f"Can't read this prefix: {e}")
            else:
                path, pcfg = self.current
                self.header.setText(pcfg.name)
                t = pcfg.toggles
                on = [n for n, v in (("MangoHud", t.mangohud), ("GameMode", t.gamemode),
                                     ("Gamescope", t.gamescope), ("Wayland", t.wayland), ("HDR", t.hdr)) if v]
                self.subheader.setText(
                    f"{path}  ·  {pcfg.runner or 'default runner'}"
                    + (f"  ·  {', '.join(on)}" if on else "")
                )
                for prog in pcfg.programs:
                    it = QListWidgetItem(prog.name)
                    it.setData(Qt.UserRole, prog.name)
                    it.setToolTip(prog.path + (f"  {prog.args}" if prog.args else ""))
                    key = (pcfg.name, prog.name)
                    if key in self.icon_cache:
                        it.setIcon(self.icon_cache[key])
                    else:
                        it.setIcon(self.fallback_icon)
                        self.pool.start(_IconTask(self.icon_signals, path, pcfg, prog))
                    self.programs.addItem(it)
                if pcfg.programs:
                    self.programs.setCurrentRow(0)
        self._update_buttons()

    def _icon_loaded(self, prefix_name: str, prog_name: str, path: str) -> None:
        icon = QIcon(path) if path else self.fallback_icon
        self.icon_cache[(prefix_name, prog_name)] = icon
        if self.current and self.current[1].name == prefix_name:
            for i in range(self.programs.count()):
                it = self.programs.item(i)
                if it.data(Qt.UserRole) == prog_name:
                    it.setIcon(icon)

    def _update_buttons(self) -> None:
        busy = self.job is not None
        have = self.current is not None
        prog = have and self.programs.currentItem() is not None
        self.btn_play.setEnabled(prog)
        self.btn_edit.setEnabled(prog and not busy)
        self.btn_remove.setEnabled(prog and not busy)
        self.btn_add.setEnabled(have and not busy)
        self.btn_scan.setEnabled(have and not busy)
        self.btn_adopt.setVisible(self.current_kind == "bottles")
        self.btn_adopt.setEnabled(not busy)
        jobby = {"Dependencies…", "Kill", "Delete prefix…", "Settings…"}
        for a in self.actions_:
            if a.property("prefix_only"):
                a.setEnabled(have and not (busy and a.text() in jobby))
            else:
                a.setEnabled(not busy)
        self.runner_action.setEnabled(not busy)
        self.prefs_action.setEnabled(not busy)
        self.new_action.setEnabled(not busy)

    def _selected_program(self):
        if not self.current or not self.programs.currentItem():
            return None
        return self.current[1].find_program(self.programs.currentItem().data(Qt.UserRole))

    def _save(self, pcfg: PrefixConfig) -> None:
        path = self.current[0]
        pcfg.save(path)
        self.show_prefix()

    # ------------------------------------------------------------ output

    def append_log(self, text: str) -> None:
        text = ANSI.sub("", text).replace("\r\n", "\n")
        lines = [ln for ln in text.split("\n") if not any(n in ln for n in NOISE)]
        text = "\n".join(lines)
        if text.strip():
            self.log.appendPlainText(text.rstrip("\n"))
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def run_job(self, args: list[str], title: str, on_done=None) -> None:
        """Run a blacksail CLI command, streaming its output into the log pane."""
        if self.job is not None:
            QMessageBox.information(self, "blacksail", "Wait for the running job to finish.")
            return
        prog, argv = cli_command(args)
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.MergedChannels)
        p.readyReadStandardOutput.connect(
            lambda: self.append_log(bytes(p.readAllStandardOutput()).decode(errors="replace"))
        )
        p.finished.connect(lambda code, _status: self._job_finished(title, code))
        p.errorOccurred.connect(lambda err: self._job_failed(title, err))
        self.job, self.job_done = p, on_done
        self.append_log(f"\n▶ {title}")
        self.statusBar().showMessage(f"{title}…")
        self._update_buttons()
        p.start(prog, argv)

    def _job_failed(self, title, err) -> None:
        if err == QProcess.FailedToStart:
            self.append_log(f"✗ {title}: couldn't start {sys.executable}")
            self._job_finished(title, -1)

    def _job_finished(self, title: str, code: int) -> None:
        if self.job is None:
            return
        self.job.deleteLater()
        done = self.job_done
        self.job = self.job_done = None
        ok = code == 0
        self.append_log(f"{'✓' if ok else '✗'} {title}" + ("" if ok else f" (exit {code})"))
        self.statusBar().showMessage(f"{title}: {'done' if ok else 'failed'}", 8000)
        if done:
            done(ok)
        else:
            self.refresh()
        self._update_buttons()

    def launch_detached(self, args: list[str], what: str) -> None:
        """Start a game/tool that outlives the window; output goes to the prefix log."""
        name = self.current[1].name
        log = log_path(name)
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.is_file() and log.stat().st_size > 1 << 20:
            log.unlink()  # start fresh once it gets big
        with log.open("a") as f:
            f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}  {what}\n")
        prog, argv = cli_command(args)
        p = QProcess()
        p.setProgram(prog)
        p.setArguments(argv)
        p.setStandardOutputFile(str(log), QIODevice.Append)
        p.setStandardErrorFile(str(log), QIODevice.Append)
        result = p.startDetached()
        ok = result[0] if isinstance(result, tuple) else result  # PySide6 returns a bare bool
        if ok:
            self.append_log(f"▶ started {what}; output in {log}")
            self.statusBar().showMessage(f"Started {what}", 8000)
        else:
            self.append_log(f"✗ couldn't start {what}")

    # ------------------------------------------------------------ actions

    def play(self) -> None:
        prog = self._selected_program()
        if prog:
            self.launch_detached(["run", self.current[1].name, prog.name], prog.name)

    def run_exe(self) -> None:
        f, _ = QFileDialog.getOpenFileName(
            self, "Run in " + self.current[1].name, str(Path.home() / "Downloads"),
            "Windows programs (*.exe *.msi *.bat);;All files (*)",
        )
        if f:
            self.launch_detached(["run", self.current[1].name, f], Path(f).name)

    def tool(self, which: str) -> None:
        self.launch_detached(["tool", self.current[1].name, which], which)

    def browse(self) -> None:
        prefix.open_drive_c(self.current[1].name, self.gcfg)

    def show_log(self) -> None:
        log = log_path(self.current[1].name)
        if not log.is_file():
            self.append_log(f"No log yet for {self.current[1].name}.")
            return
        text = log.read_text(errors="replace")
        last = text.rfind("\n=== ")  # only the most recent launch
        self.append_log(f"\n--- {log} ---" + text[last if last >= 0 else 0 :][-60000:])

    def kill(self) -> None:
        self.run_job(["tool", self.current[1].name, "kill"], f"Stop everything in {self.current[1].name}")

    def new_prefix(self) -> None:
        if not runner.installed():
            QMessageBox.information(self, "New prefix", "Install a runner first (Install latest GE-Proton).")
            return
        existing = {self.prefixes.item(i).data(Qt.UserRole) for i in range(self.prefixes.count())}
        d = NewPrefixDialog(existing, self.gcfg, self)
        if d.exec():
            args = d.cli_args()
            self.run_job(args, f"Create {args[1]}", lambda ok: self.refresh(select=args[1]))

    def delete(self) -> None:
        name = self.current[1].name
        text, ok = QInputDialog.getText(
            self, "Delete prefix",
            f"This deletes {self.current[0]}\nand everything in it, including installed games "
            f"and saves.\n\nType {name} to confirm:",
        )
        if ok and text == name:
            self.run_job(["rm", "--yes", name], f"Delete {name}")
        elif ok:
            QMessageBox.information(self, "Delete prefix", "Name didn't match; nothing deleted.")

    def adopt(self) -> None:
        name = self.prefixes.currentItem().data(Qt.UserRole)
        self.run_job(["adopt", name], f"Adopt {name}", lambda ok: self.refresh(select=name))

    def preferences(self) -> None:
        d = PreferencesDialog(GlobalConfig.load(), self)
        if d.exec():
            d.apply().save()
            self.refresh()

    def install_runner(self) -> None:
        self.run_job(["runner", "install"], "Install latest GE-Proton")

    def install_deps(self) -> None:
        path, pcfg = self.current
        try:
            d = DepsDialog(path, pcfg, self)
        except Exception as e:  # no runner / no winetricks
            QMessageBox.warning(self, "Dependencies", str(e))
            return
        if d.exec() and d.selected():
            self.run_job(["deps", pcfg.name, *d.selected()], f"Install {' '.join(d.selected())} into {pcfg.name}")

    def settings(self) -> None:
        d = SettingsDialog(self.current[1], self)
        if d.exec():
            self._save(d.apply())
        else:
            self.show_prefix()  # drop unsaved edits to the loaded config

    def scan(self) -> None:
        path, pcfg = self.current
        added = programs.add_found(pcfg, programs.scan(path))
        if added:
            self._save(pcfg)
            self.append_log(f"Added from the Start Menu: {', '.join(p.name for p in added)}")
        else:
            self.append_log("Nothing new in the Start Menu.")

    def add_program(self) -> None:
        path, pcfg = self.current
        d = ProgramDialog(path, None, {p.name for p in pcfg.programs}, self)
        if d.exec():
            pcfg.programs.append(d.program())
            self._save(pcfg)

    def edit_program(self) -> None:
        prog = self._selected_program()
        if not prog:
            return
        path, pcfg = self.current
        d = ProgramDialog(path, prog, {p.name for p in pcfg.programs}, self)
        if d.exec():
            new = d.program()
            pcfg.programs[pcfg.programs.index(prog)] = new
            self.icon_cache.pop((pcfg.name, prog.name), None)
            icons.forget(pcfg.name, prog.name)
            self._save(pcfg)

    def remove_program(self) -> None:
        prog = self._selected_program()
        if prog and QMessageBox.question(
            self, "Remove program",
            f"Remove {prog.name} from the list?\nThe game's files are not touched.",
        ) == QMessageBox.Yes:
            path, pcfg = self.current
            programs.remove(pcfg, prog.name)
            self._save(pcfg)
