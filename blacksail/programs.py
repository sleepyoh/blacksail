"""Program entries of a prefix, and Start Menu scanning."""

from __future__ import annotations

import os
import shlex
import struct
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from blacksail import lnk
from blacksail.config import PrefixConfig, Program

START_MENU = Path("Microsoft/Windows/Start Menu")
SKIP_EXE_PREFIXES = ("unins", "uninst", "uninstall")
RUNNABLE = {".exe", ".bat", ".cmd", ".msi"}


class ProgramError(Exception):
    pass


@dataclass
class Found:
    program: Program
    lnk: Path


def start_menu_dirs(prefix_dir: Path) -> list[Path]:
    c = prefix_dir / "drive_c"
    dirs = [c / "ProgramData" / START_MENU]
    users = c / "users"
    if users.is_dir():
        for u in sorted(users.iterdir()):
            if u.name != "Public":
                dirs.append(u / "AppData" / "Roaming" / START_MENU)
    seen: set[Path] = set()
    out = []
    for d in dirs:
        if d.is_dir() and (r := d.resolve()) not in seen:  # users/x may link to steamuser
            seen.add(r)
            out.append(d)
    return out


def _is_uninstaller(name: str, target: str) -> bool:
    exe = PureWindowsPath(target).name.lower()
    return name.lower().startswith("uninstall") or exe.startswith(SKIP_EXE_PREFIXES)


def scan(prefix_dir: Path, *, include_uninstallers: bool = False) -> list[Found]:
    found: list[Found] = []
    seen_targets: set[tuple[str, str]] = set()
    for d in start_menu_dirs(prefix_dir):
        for f in sorted(d.rglob("*")):
            if f.suffix.lower() != ".lnk" or not f.is_file():
                continue
            try:
                sc = lnk.read(f)
            except (lnk.LnkError, OSError, struct.error):
                continue
            if not sc.target or PureWindowsPath(sc.target).suffix.lower() not in RUNNABLE:
                continue
            if not include_uninstallers and _is_uninstaller(f.stem, sc.target):
                continue
            key = (sc.target.lower(), sc.arguments)
            if key in seen_targets:
                continue
            seen_targets.add(key)
            workdir = sc.workdir.rstrip("\\") if sc.workdir else None
            if workdir and workdir.lower() == str(PureWindowsPath(sc.target).parent).lower():
                workdir = None  # the default anyway
            args = shlex.join(windows_split(sc.arguments))
            prog = Program(name=f.stem, path=sc.target, args=args, workdir=workdir)
            found.append(Found(prog, f))
    return found


def windows_split(cmdline: str) -> list[str]:
    """Split a Windows command line (CommandLineToArgvW rules for arguments)."""
    args: list[str] = []
    cur: list[str] = []
    in_arg = in_quotes = False
    i, n = 0, len(cmdline)
    while i < n:
        c = cmdline[i]
        if c == "\\":
            j = i
            while j < n and cmdline[j] == "\\":
                j += 1
            count = j - i
            if j < n and cmdline[j] == '"':
                cur.append("\\" * (count // 2))
                if count % 2:
                    cur.append('"')
                    j += 1
            else:
                cur.append("\\" * count)
            i = j
            in_arg = True
            continue
        if c == '"':
            if in_quotes and i + 1 < n and cmdline[i + 1] == '"':
                cur.append('"')
                i += 2
                continue
            in_quotes = not in_quotes
            in_arg = True
        elif c in " \t" and not in_quotes:
            if in_arg:
                args.append("".join(cur))
                cur = []
                in_arg = False
        else:
            cur.append(c)
            in_arg = True
        i += 1
    if in_arg:
        args.append("".join(cur))
    return args


def add_found(pcfg: PrefixConfig, found: list[Found]) -> list[Program]:
    """Add scanned programs that aren't saved yet (by name or by path). Returns the new ones."""
    names = {p.name.lower() for p in pcfg.programs}
    paths = {p.path.lower() for p in pcfg.programs}
    added = []
    for f in found:
        p = f.program
        if p.name.lower() in names or p.path.lower() in paths:
            continue
        pcfg.programs.append(p)
        names.add(p.name.lower())
        paths.add(p.path.lower())
        added.append(p)
    return added


def add(pcfg: PrefixConfig, prog: Program, *, replace: bool = False) -> None:
    existing = pcfg.find_program(prog.name)
    if existing is not None:
        if not replace:
            raise ProgramError(f"{pcfg.name} already has a program named {existing.name}")
        pcfg.programs[pcfg.programs.index(existing)] = prog
    else:
        pcfg.programs.append(prog)


def remove(pcfg: PrefixConfig, name: str) -> Program:
    prog = pcfg.find_program(name)
    if prog is None:
        raise ProgramError(f"{pcfg.name} has no program named {name}")
    pcfg.programs.remove(prog)
    return prog


def normalize_path(path: str) -> str:
    """Keep Windows paths as they are; make host paths absolute."""
    if len(path) >= 3 and path[1] == ":" and path[2] in "\\/":
        return path
    return os.path.abspath(os.path.expanduser(path))
