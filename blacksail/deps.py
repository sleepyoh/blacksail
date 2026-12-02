"""Dependencies through winetricks: `umu-run winetricks <verbs>`.

GE-Proton ships winetricks in <runner>/protonfixes/winetricks; umu runs that copy
inside the runtime with -q. umu refuses the whole call (exit 1) if any one verb is
already listed in <prefix>/winetricks.log, so installed verbs are filtered out first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from blacksail import launch, runner
from blacksail.config import GlobalConfig, PrefixConfig

_META = re.compile(r"^w_metadata\s+(\S+)\s+(\S+)")
_TITLE = re.compile(r'^\s*title="(.*)"\s*\\?$')


class DepsError(Exception):
    pass


@dataclass(frozen=True)
class Verb:
    name: str
    category: str
    title: str


def winetricks_path(runner_path: Path) -> Path:
    p = runner_path / "protonfixes" / "winetricks"
    if not p.is_file():
        raise DepsError(f"{runner_path.name} has no bundled winetricks (needs GE-Proton)")
    return p


@lru_cache(maxsize=4)
def _verbs_cached(path: str, mtime: float) -> dict[str, Verb]:
    verbs: dict[str, Verb] = {}
    current: tuple[str, str] | None = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if m := _META.match(line):
                current = (m.group(1), m.group(2))
                verbs[current[0]] = Verb(current[0], current[1], "")
            elif current and (m := _TITLE.match(line)):
                verbs[current[0]] = Verb(current[0], current[1], m.group(1))
                current = None
            elif current and not line.rstrip().endswith("\\"):
                current = None
    return verbs


def available(runner_path: Path) -> dict[str, Verb]:
    p = winetricks_path(runner_path)
    return _verbs_cached(str(p), p.stat().st_mtime)


def search(runner_path: Path, text: str) -> list[Verb]:
    t = text.lower()
    return [
        v
        for v in available(runner_path).values()
        if t in v.name.lower() or t in v.title.lower()
    ]


def installed(prefix_dir: Path) -> list[str]:
    log = prefix_dir / "winetricks.log"
    if not log.is_file():
        return []
    seen: list[str] = []
    for line in log.read_text(errors="replace").splitlines():
        v = line.strip()
        if v and v not in seen:
            seen.append(v)
    return seen


@dataclass
class Plan:
    install: list[str]
    already: list[str]


def plan(
    prefix_dir: Path, runner_path: Path, verbs: list[str], *, check: bool = True
) -> Plan:
    if not verbs:
        raise DepsError("no verbs given")
    known = available(runner_path)
    if check:
        # key=value settings (vd=1280x720, renderer=vulkan) are left for winetricks to judge
        unknown = [v for v in verbs if "=" not in v and v not in known]
        if unknown:
            raise DepsError(
                f"unknown winetricks verb(s): {', '.join(unknown)} "
                "(try 'blacksail deps --search TEXT')"
            )
    done = set(installed(prefix_dir))
    todo: list[str] = []
    already: list[str] = []
    for v in verbs:
        if v in done and not is_setting(runner_path, v):
            already.append(v)
        elif v not in todo:
            todo.append(v)
    return Plan(todo, already)


def build(
    prefix_dir: Path,
    pcfg: PrefixConfig,
    verbs: list[str],
    *,
    gcfg: GlobalConfig | None = None,
) -> launch.LaunchSpec:
    return launch.build(prefix_dir, pcfg, ["winetricks", *verbs], gcfg=gcfg, wrappers=False)


def is_setting(runner_path: Path, verb: str) -> bool:
    v = available(runner_path).get(verb)
    return "=" in verb or (v is not None and v.category == "settings")


def record(pcfg: PrefixConfig, runner_path: Path, verbs: list[str]) -> None:
    """Remember installed components in blacksail.toml (settings like win10 aren't deps)."""
    for v in verbs:
        if not is_setting(runner_path, v) and v not in pcfg.deps:
            pcfg.deps.append(v)


def runner_for(pcfg: PrefixConfig, gcfg: GlobalConfig | None = None) -> Path:
    return runner.resolve(pcfg.runner, gcfg)
