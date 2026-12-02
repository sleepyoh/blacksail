"""Build the environment and command line for umu-run, and run it.

The env merge follows the idea of Bottles' WineEnv (bottles/backend/wine/winecommand.py):
start from the caller's environment, layer the prefix env, then the program env, and
merge every source of WINEDLLOVERRIDES per DLL instead of letting the last one win.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from blacksail import runner
from blacksail.config import GlobalConfig, PrefixConfig, Program

DEFAULT_GAMEID = "umu-default"
UMU = "umu-run"


class LaunchError(Exception):
    pass


# ---------------------------------------------------------------- paths

_WIN_PATH = re.compile(r"^[A-Za-z]:[\\/]")


def is_windows_path(path: str) -> bool:
    return bool(_WIN_PATH.match(path))


def _ci_join(base: Path, parts: list[str]) -> Path:
    """Join parts onto base, matching each existing component case-insensitively."""
    cur = base
    for part in parts:
        exact = cur / part
        if exact.exists() or not cur.is_dir():
            cur = exact
            continue
        low = part.lower()
        match = next((c for c in cur.iterdir() if c.name.lower() == low), None)
        cur = match if match is not None else exact
    return cur


def windows_to_host(prefix_dir: Path, path: str) -> Path:
    """C:\\Program Files\\X\\x.exe -> <prefix>/drive_c/Program Files/X/x.exe."""
    win = PureWindowsPath(path)
    letter = win.drive[0].lower()
    dosdev = prefix_dir / "dosdevices" / f"{letter}:"
    if dosdev.exists():
        root = dosdev.resolve()
    elif letter == "c":
        root = prefix_dir / "drive_c"
    else:
        raise LaunchError(f"drive {letter.upper()}: is not mapped in {prefix_dir}")
    return _ci_join(root, list(win.parts[1:]))


def host_to_windows(prefix_dir: Path, path: Path) -> str:
    """<prefix>/drive_c/x/y.exe -> C:\\x\\y.exe; paths outside drive_c stay host paths."""
    drive_c = (prefix_dir / "drive_c").resolve()
    try:
        rel = Path(path).resolve().relative_to(drive_c)
    except ValueError:
        return str(path)
    return "C:\\" + "\\".join(rel.parts)


def host_path(prefix_dir: Path, path: str) -> Path:
    if is_windows_path(path):
        return windows_to_host(prefix_dir, path)
    return Path(path).expanduser()


# ---------------------------------------------------------------- DLL overrides


def parse_dll_overrides(value: str) -> dict[str, str]:
    """'a,b=n,b;c=' -> {'a': 'n,b', 'b': 'n,b', 'c': ''}."""
    out: dict[str, str] = {}
    for entry in value.split(";"):
        entry = entry.strip()
        if not entry:
            continue
        names, _, mode = entry.partition("=")
        for n in names.split(","):
            n = n.strip()
            if n:
                out[n] = mode.strip()
    return out


def format_dll_overrides(d: Mapping[str, str]) -> str:
    return ";".join(f"{k}={v}" for k, v in d.items())


# ---------------------------------------------------------------- command building


@dataclass
class LaunchSpec:
    argv: list[str]
    env: dict[str, str]
    cwd: Path | None = None
    changed_env: dict[str, str] = field(default_factory=dict)  # what we set, for display

    def describe(self) -> str:
        lines = [f"{k}={shlex.quote(v)}" for k, v in sorted(self.changed_env.items())]
        if self.cwd:
            lines.append(f"cd {shlex.quote(str(self.cwd))}")
        lines.append(shlex.join(self.argv))
        return "\n".join(lines)


def _wrappers(pcfg: PrefixConfig) -> list[str]:
    t = pcfg.toggles
    out: list[str] = []
    if t.gamescope:
        if not shutil.which("gamescope"):
            raise LaunchError("gamescope is enabled for this prefix but isn't installed")
        out += ["gamescope", *shlex.split(t.gamescope_args), "--"]
    if t.gamemode:
        if not shutil.which("gamemoderun"):
            raise LaunchError("gamemode is enabled for this prefix but isn't installed")
        out.append("gamemoderun")
    if t.mangohud:
        if not shutil.which("mangohud"):
            raise LaunchError("mangohud is enabled for this prefix but isn't installed")
        out.append("mangohud")
    return out


def build(
    prefix_dir: Path,
    pcfg: PrefixConfig,
    command: list[str],
    *,
    program: Program | None = None,
    cwd: Path | None = None,
    gcfg: GlobalConfig | None = None,
    base_env: Mapping[str, str] | None = None,
    runner_path: Path | None = None,
    wrappers: bool = True,
) -> LaunchSpec:
    """Build the umu-run invocation for `command` (an exe path or a wine builtin + args)."""
    if runner_path is None:
        runner_path = runner.resolve(pcfg.runner, gcfg)
    env = dict(os.environ if base_env is None else base_env)
    prog_env = dict(program.env) if program else {}

    dlls: dict[str, str] = {}
    dlls.update(pcfg.dll_overrides)
    dlls.update(parse_dll_overrides(pcfg.env.get("WINEDLLOVERRIDES", "")))
    dlls.update(parse_dll_overrides(prog_env.get("WINEDLLOVERRIDES", "")))

    changed: dict[str, str] = {
        "WINEPREFIX": str(prefix_dir),
        "PROTONPATH": str(runner_path),
        "GAMEID": (program.gameid if program and program.gameid else None)
        or pcfg.gameid
        or DEFAULT_GAMEID,
    }
    store = program.store if program else None
    if store:
        changed["STORE"] = store
    if pcfg.toggles.wayland:
        changed["PROTON_ENABLE_WAYLAND"] = "1"
    if pcfg.toggles.hdr:
        changed["DXVK_HDR"] = "1"
        changed["PROTON_ENABLE_HDR"] = "1"
    changed.update({k: v for k, v in pcfg.env.items() if k != "WINEDLLOVERRIDES"})
    changed.update({k: v for k, v in prog_env.items() if k != "WINEDLLOVERRIDES"})
    if dlls:
        changed["WINEDLLOVERRIDES"] = format_dll_overrides(dlls)

    env.update(changed)
    argv = (_wrappers(pcfg) if wrappers else []) + [UMU, *command]
    return LaunchSpec(argv=argv, env=env, cwd=cwd, changed_env=changed)


def is_builtin(runner_path: Path, name: str) -> bool:
    """Is `name` one of Wine's own programs (notepad, winecfg, regedit...) in this runner?"""
    exe = name if name.lower().endswith(".exe") else name + ".exe"
    lib = runner_path / "files" / "lib" / "wine"
    return any((lib / arch / exe.lower()).is_file() for arch in ("x86_64-windows", "i386-windows"))


def target_command(
    prefix_dir: Path, target: str, args: list[str], runner_path: Path | None = None
) -> tuple[list[str], Path | None]:
    """Turn a host file or a wine builtin into (command, cwd).

    With runner_path, a bare name must be a Wine builtin of that runner, so a typo in a
    program name fails here instead of as a Wine "file not found" dialog.
    """
    p = host_path(prefix_dir, target)
    if p.is_file() or is_windows_path(target) or "/" in target:
        if not p.is_file():
            raise LaunchError(f"no such file: {p}")
        p = p.resolve()
        if p.suffix.lower() == ".msi":
            return ["msiexec", "/i", str(p), *args], p.parent
        return [str(p), *args], p.parent
    if runner_path is not None and not is_builtin(runner_path, target):
        raise LaunchError(f"not a saved program, a file, or a Wine builtin: {target}")
    return [target, *args], None  # wine builtin such as notepad or winecfg


def program_command(
    prefix_dir: Path, prog: Program, extra_args: list[str]
) -> tuple[list[str], Path | None]:
    exe = host_path(prefix_dir, prog.path)
    if not exe.is_file():
        raise LaunchError(f"{prog.name}: executable not found: {exe}")
    cwd = host_path(prefix_dir, prog.workdir) if prog.workdir else exe.parent
    return [str(exe), *shlex.split(prog.args), *extra_args], cwd


def run(spec: LaunchSpec) -> int:
    try:
        return subprocess.run(spec.argv, env=spec.env, cwd=spec.cwd).returncode
    except FileNotFoundError as e:
        raise LaunchError(f"{e.filename} not found; is umu-launcher installed?") from e
