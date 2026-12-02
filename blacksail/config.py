"""Global and per-prefix configuration, stored as TOML."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import tomli_w

PREFIX_FILE = "blacksail.toml"


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- paths


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "blacksail"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "blacksail"


def runners_dir() -> Path:
    return data_dir() / "runners"


def default_prefix_root() -> Path:
    """Where prefixes go until the user picks a folder: ~/Games/blacksail."""
    return Path.home() / "Games" / "blacksail"


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "blacksail"


def applications_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "applications"


# ---------------------------------------------------------------- helpers


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e


def _write_toml(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as f:
        tomli_w.dump(data, f)
    tmp.replace(path)


def _str_dict(value: Any, where: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a table")
    return {str(k): str(v) for k, v in value.items()}


def _prune(d: dict[str, Any]) -> dict[str, Any]:
    """Drop None and empty values so the TOML stays short (tomli-w can't write None)."""
    return {k: v for k, v in d.items() if v is not None and v != "" and v != {} and v != []}


# ---------------------------------------------------------------- global config


def _same(a: Path, b: Path) -> bool:
    """Same folder? Resolves symlinks, also for folders that don't exist yet."""
    return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()


@dataclass
class GlobalConfig:
    prefix_root: Path = field(default_factory=lambda: default_prefix_root())  # new prefixes go here
    default_runner: str | None = None
    libraries: list[Path] = field(default_factory=list)  # other folders scanned for prefixes

    @classmethod
    def path(cls) -> Path:
        return config_dir() / "config.toml"

    @classmethod
    def load(cls) -> GlobalConfig:
        p = cls.path()
        if not p.exists():
            return cls()
        d = _read_toml(p)
        cfg = cls()
        if "prefix_root" in d:
            cfg.prefix_root = Path(d["prefix_root"]).expanduser()
        cfg.default_runner = d.get("default_runner") or None
        cfg.libraries = [Path(x).expanduser() for x in d.get("libraries", [])]
        return cfg

    def save(self) -> None:
        p = self.path()
        p.parent.mkdir(parents=True, exist_ok=True)
        _write_toml(
            p,
            _prune(
                {
                    "prefix_root": str(self.prefix_root),
                    "default_runner": self.default_runner,
                    "libraries": [str(x) for x in self.roots()[1:]],
                }
            ),
        )

    def roots(self) -> list[Path]:
        """Every folder that holds prefixes: the default location first.

        Folders are compared by where they really are, so /mnt/x and /var/mnt/x
        (a symlinked path) count as one.
        """
        out: list[Path] = []
        for r in [self.prefix_root, *self.libraries]:
            if not any(_same(r, o) for o in out):
                out.append(r)
        return out

    def set_default_location(self, path: Path) -> None:
        """Change where new prefixes go; the old location stays scanned."""
        path = Path(path).expanduser()
        if _same(path, self.prefix_root):
            return
        old = self.prefix_root
        self.prefix_root = path
        self.libraries = [x for x in self.libraries if not _same(x, path)]
        if not any(_same(old, x) for x in self.libraries):
            self.libraries.insert(0, old)

    def add_library(self, path: Path) -> bool:
        path = Path(path).expanduser()
        if any(_same(path, r) for r in self.roots()):
            return False
        self.libraries.append(path)
        return True

    def remove_library(self, path: Path) -> None:
        path = Path(path).expanduser()
        if _same(path, self.prefix_root):
            raise ConfigError("that's the default location; set another default first")
        self.libraries = [x for x in self.libraries if not _same(x, path)]


# ---------------------------------------------------------------- prefix config


@dataclass
class Program:
    name: str
    path: str  # Windows path (C:\...) or host path
    args: str = ""  # shell-style string, split with shlex at launch
    workdir: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    gameid: str | None = None  # umu GAMEID, for protonfixes
    store: str | None = None  # umu STORE (gog, egs, ...)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Program:
        if "name" not in d or "path" not in d:
            raise ConfigError("each [[programs]] entry needs name and path")
        return cls(
            name=str(d["name"]),
            path=str(d["path"]),
            args=str(d.get("args", "")),
            workdir=d.get("workdir"),
            env=_str_dict(d.get("env"), f"programs.{d['name']}.env"),
            gameid=d.get("gameid"),
            store=d.get("store"),
        )

    def to_dict(self) -> dict[str, Any]:
        return _prune(
            {
                "name": self.name,
                "path": self.path,
                "args": self.args,
                "workdir": self.workdir,
                "gameid": self.gameid,
                "store": self.store,
                "env": self.env,
            }
        )


@dataclass
class Toggles:
    mangohud: bool = False
    gamemode: bool = False
    gamescope: bool = False
    gamescope_args: str = ""
    wayland: bool = False
    hdr: bool = False


_TOGGLE_NAMES = {f.name for f in fields(Toggles)}


@dataclass
class PrefixConfig:
    name: str
    runner: str | None = None  # None = use the global default
    gameid: str | None = None  # default GAMEID for programs in this prefix
    env: dict[str, str] = field(default_factory=dict)
    dll_overrides: dict[str, str] = field(default_factory=dict)
    toggles: Toggles = field(default_factory=Toggles)
    deps: list[str] = field(default_factory=list)
    programs: list[Program] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)  # unknown keys, kept on save

    @classmethod
    def from_dict(cls, d: dict[str, Any], *, default_name: str = "") -> PrefixConfig:
        d = dict(d)
        name = str(d.pop("name", default_name))
        runner = d.pop("runner", None) or None
        gameid = d.pop("gameid", None) or None
        env = _str_dict(d.pop("env", None), "env")
        dlls = _str_dict(d.pop("dll_overrides", None), "dll_overrides")
        t = d.pop("toggles", {}) or {}
        unknown = set(t) - _TOGGLE_NAMES
        if unknown:
            raise ConfigError(f"unknown toggles: {', '.join(sorted(unknown))}")
        toggles = Toggles(**t)
        deps = [str(x) for x in d.pop("deps", [])]
        programs = [Program.from_dict(p) for p in d.pop("programs", [])]
        return cls(name, runner, gameid, env, dlls, toggles, deps, programs, extra=d)

    def to_dict(self) -> dict[str, Any]:
        t = self.toggles
        toggles = {
            k: getattr(t, k)
            for k in ("mangohud", "gamemode", "gamescope", "gamescope_args", "wayland", "hdr")
        }
        out = _prune(
            {
                "name": self.name,
                "runner": self.runner,
                "gameid": self.gameid,
                "deps": self.deps,
            }
        )
        out.update(self.extra)
        out["toggles"] = toggles
        if self.env:
            out["env"] = self.env
        if self.dll_overrides:
            out["dll_overrides"] = self.dll_overrides
        if self.programs:
            out["programs"] = [p.to_dict() for p in self.programs]
        return out

    @classmethod
    def load(cls, prefix_dir: Path) -> PrefixConfig:
        p = prefix_dir / PREFIX_FILE
        if not p.exists():
            raise ConfigError(f"{prefix_dir} is not a blacksail prefix (no {PREFIX_FILE})")
        return cls.from_dict(_read_toml(p), default_name=prefix_dir.name)

    def save(self, prefix_dir: Path) -> None:
        _write_toml(prefix_dir / PREFIX_FILE, self.to_dict())

    def find_program(self, name: str) -> Program | None:
        for p in self.programs:
            if p.name == name:
                return p
        lowered = [p for p in self.programs if p.name.lower() == name.lower()]
        return lowered[0] if len(lowered) == 1 else None
