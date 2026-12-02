"""Prefixes: create, list, delete, and the Wine tools that act on one."""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from blacksail import icons, launch, runner
from blacksail.config import (
    PREFIX_FILE,
    ConfigError,
    GlobalConfig,
    PrefixConfig,
)

TOOLS = {
    "winecfg": ["winecfg"],
    "regedit": ["regedit"],
    "explorer": ["explorer"],
    "cmd": ["wineconsole", "cmd"],
    "taskmgr": ["taskmgr"],
    "control": ["control"],
}


class PrefixError(Exception):
    pass


@dataclass
class PrefixInfo:
    name: str
    path: Path
    kind: str  # "blacksail", "bottles" (not adopted yet) or "wine"
    shadowed: bool = False  # same name as a prefix in an earlier folder; can't be opened by name


def _check_name(name: str) -> None:
    if not name or name in {".", ".."} or "/" in name or name.startswith("."):
        raise PrefixError(f"invalid prefix name: {name!r}")


def _kind(d: Path) -> str | None:
    if (d / PREFIX_FILE).exists():
        return "blacksail"
    if (d / "bottle.yml").exists():
        return "bottles"
    if (d / "drive_c").is_dir():
        return "wine"
    return None


def find(name: str, gcfg: GlobalConfig | None = None) -> Path | None:
    """The prefix folder called `name`, searching the default location first."""
    _check_name(name)
    gcfg = gcfg or GlobalConfig.load()
    for root in gcfg.roots():
        d = root / name
        if d.is_dir() and _kind(d):
            return d
    return None


def prefix_path(name: str, gcfg: GlobalConfig | None = None) -> Path:
    """Where `name` is, or where it would be created (the default location)."""
    gcfg = gcfg or GlobalConfig.load()
    return find(name, gcfg) or gcfg.prefix_root / name


def open_prefix(name: str, gcfg: GlobalConfig | None = None) -> tuple[Path, PrefixConfig]:
    gcfg = gcfg or GlobalConfig.load()
    path = find(name, gcfg)
    if path is None:
        where = ", ".join(str(r) for r in gcfg.roots())
        raise PrefixError(f"no prefix named {name} (looked in {where})")
    if not (path / PREFIX_FILE).exists():
        if (path / "bottle.yml").exists():
            raise PrefixError(f"{name} is a Bottles prefix that hasn't been adopted yet")
        raise PrefixError(f"{path} is not a blacksail prefix (no {PREFIX_FILE})")
    try:
        return path, PrefixConfig.load(path)
    except ConfigError as e:
        raise PrefixError(str(e)) from e


def repair_users(path: Path) -> list[str]:
    """Fix a broken drive_c/users/<you> or steamuser link before umu trips over it.

    Bottles (flatpak) wrote some of these links with relative paths that only resolved
    inside its sandbox. umu then sees a "missing" user dir, tries to create the link,
    and crashes with FileExistsError. Point the broken link at the real dir instead.
    """
    users = path / "drive_c" / "users"
    me = pwd.getpwuid(os.getuid()).pw_name
    fixed = []
    for link_name, target_name in ((me, "steamuser"), ("steamuser", me)):
        link, target = users / link_name, users / target_name
        if link.is_symlink() and not link.exists() and target.is_dir() and not target.is_symlink():
            link.unlink()
            link.symlink_to(target_name)
            fixed.append(f"drive_c/users/{link_name} -> {target_name}")
    return fixed


def list_prefixes(gcfg: GlobalConfig | None = None) -> list[PrefixInfo]:
    gcfg = gcfg or GlobalConfig.load()
    out: list[PrefixInfo] = []
    seen: set[str] = set()
    for root in gcfg.roots():
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            kind = _kind(d)
            if kind is None:
                continue
            out.append(PrefixInfo(d.name, d, kind, shadowed=d.name in seen))
            seen.add(d.name)
    return out


def create(
    name: str,
    runner_name: str | None = None,
    gcfg: GlobalConfig | None = None,
    location: Path | None = None,
) -> Path:
    """Write blacksail.toml and let umu/Proton build the prefix.

    `location` overrides the default folder; a new folder is remembered as a library.
    """
    gcfg = gcfg or GlobalConfig.load()
    _check_name(name)
    existing = find(name, gcfg)
    if existing is not None:
        raise PrefixError(f"a prefix named {name} already exists: {existing}")
    root = Path(location).expanduser().resolve() if location else gcfg.prefix_root
    path = root / name
    if path.exists():
        raise PrefixError(f"{path} already exists")
    if runner_name is not None:
        runner_name = runner.normalize_name(runner_name)
    rpath = runner.resolve(runner_name, gcfg)  # fail before creating anything
    pcfg = PrefixConfig(name=name, runner=runner_name or rpath.name)
    path.mkdir(parents=True)
    try:
        pcfg.save(path)
        # Proton sets the prefix up before running anything; wineboot -u is a harmless target.
        spec = launch.build(
            path, pcfg, ["wineboot", "-u"], gcfg=gcfg, runner_path=rpath, wrappers=False
        )
        rc = launch.run(spec)
        if rc != 0 or not (path / "drive_c").is_dir():
            raise PrefixError(f"prefix setup failed (umu-run exited with {rc})")
    except BaseException:
        shutil.rmtree(path, ignore_errors=True)
        raise
    if gcfg.add_library(root):
        gcfg.save()
    return path


def delete(name: str, gcfg: GlobalConfig | None = None) -> None:
    gcfg = gcfg or GlobalConfig.load()
    path, _ = open_prefix(name, gcfg)  # only ever delete real blacksail prefixes
    roots = {r.resolve() for r in gcfg.roots()}
    if path.resolve() in roots or path.resolve().parent not in roots:
        raise PrefixError(f"refusing to delete {path}")
    kill(name, gcfg)
    shutil.rmtree(path)
    icons.remove(name)


def run_tool(name: str, tool: str, gcfg: GlobalConfig | None = None) -> int:
    if tool == "kill":
        return kill(name, gcfg)
    if tool not in TOOLS:
        raise PrefixError(f"unknown tool {tool}; pick one of: {', '.join([*TOOLS, 'kill'])}")
    path, pcfg = open_prefix(name, gcfg)
    repair_users(path)
    spec = launch.build(path, pcfg, TOOLS[tool], gcfg=gcfg, wrappers=False)
    return launch.run(spec)


def kill(name: str, gcfg: GlobalConfig | None = None) -> int:
    """wineserver -k for the prefix, using the prefix's runner."""
    path, pcfg = open_prefix(name, gcfg)
    try:
        rpath = runner.resolve(pcfg.runner, gcfg)
    except runner.RunnerError:
        return 0  # no runner, so nothing of ours can be running
    wineserver = rpath / "files" / "bin" / "wineserver"
    env = dict(os.environ, WINEPREFIX=str(path))
    rc = subprocess.run([str(wineserver), "-k"], env=env).returncode
    return 0 if rc in (0, 1) else rc  # 1 = no wineserver was running


def open_drive_c(name: str, gcfg: GlobalConfig | None = None) -> None:
    path, _ = open_prefix(name, gcfg)
    subprocess.Popen(
        ["xdg-open", str(path / "drive_c")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
