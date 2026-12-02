"""Adopt Bottles prefixes: turn bottle.yml into blacksail.toml, in place.

bottle.yml is left untouched, so Bottles can still open the prefix.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from blacksail import programs, runner
from blacksail.config import PREFIX_FILE, PrefixConfig, Program, Toggles


class AdoptError(Exception):
    pass


# ---------------------------------------------------------------- a small YAML reader
#
# Enough YAML for what Bottles writes with PyYAML's safe_dump: block mappings and
# sequences (including PyYAML's unindented "- item" lists), plain / quoted scalars,
# folded continuation lines, and the empty flow collections {} and []. Anything else
# (anchors, block scalars, non-empty flow collections) raises an error.


class YamlError(AdoptError):
    pass


_KEY = re.compile(r"""^('(?:[^']|'')*'|"(?:[^"\\]|\\.)*"|[^'"#][^:#]*?)\s*:(?:\s+(.*)|\s*)$""")


_QUOTED = {"'": re.compile(r"'(?:[^']|'')*'"), '"': re.compile(r'"(?:[^"\\]|\\.)*"')}


def _scalar(text: str) -> Any:
    t = text.strip()
    if t == "" or t in ("~", "null", "Null", "NULL"):
        return None
    if t.startswith("'"):
        if not t.endswith("'") or len(t) < 2:
            raise YamlError(f"unterminated string: {t}")
        return t[1:-1].replace("''", "'")
    if t.startswith('"'):
        try:
            return json.loads(t)
        except json.JSONDecodeError as e:
            raise YamlError(f"bad string: {t}") from e
    if t == "{}":
        return {}
    if t == "[]":
        return []
    if t[0] in "{[&*!|>":
        raise YamlError(f"unsupported YAML: {t}")
    if t in ("true", "True", "TRUE"):
        return True
    if t in ("false", "False", "FALSE"):
        return False
    if re.fullmatch(r"[-+]?\d+", t):
        return int(t)
    if re.fullmatch(r"[-+]?(\d+\.\d*|\.\d+)([eE][-+]?\d+)?", t):
        return float(t)
    return t


@dataclass
class _Line:
    indent: int
    text: str
    no: int


def _lines(src: str) -> list[_Line]:
    out = []
    for no, raw in enumerate(src.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise YamlError(f"line {no}: tab indentation")
        s = raw.strip()
        if not s or s.startswith("#") or s in ("---", "..."):
            continue
        out.append(_Line(len(raw) - len(raw.lstrip(" ")), raw.strip(), no))
    return out


class _Parser:
    def __init__(self, src: str):
        self.lines = _lines(src)
        self.i = 0

    def peek(self) -> _Line | None:
        return self.lines[self.i] if self.i < len(self.lines) else None

    def parse(self) -> Any:
        if not self.lines:
            return {}
        v = self.block(self.lines[0].indent)
        if self.peek() is not None:
            ln = self.peek()
            raise YamlError(f"line {ln.no}: unexpected indentation")
        return v

    def block(self, indent: int) -> Any:
        ln = self.peek()
        if ln.text == "-" or ln.text.startswith("- "):
            return self.sequence(indent)
        return self.mapping(indent)

    def continuation(self, first: str, parent_indent: int) -> str:
        """Join folded continuation lines of a scalar (PyYAML wraps at 80 columns)."""
        parts = [first]
        quoted = _QUOTED.get(first[:1])
        while (ln := self.peek()) is not None and ln.indent > parent_indent:
            if quoted is None and (_KEY.match(ln.text) or ln.text.startswith("- ")):
                break
            if quoted is not None and quoted.fullmatch(" ".join(parts)):
                break
            parts.append(ln.text)
            self.i += 1
        return " ".join(parts)

    def mapping(self, indent: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while (ln := self.peek()) is not None and ln.indent == indent:
            if ln.text.startswith("- "):
                break
            m = _KEY.match(ln.text)
            if not m:
                raise YamlError(f"line {ln.no}: can't read {ln.text!r}")
            key = _scalar(m.group(1)) if m.group(1)[0] in "'\"" else m.group(1)
            rest = m.group(2)
            self.i += 1
            if rest:
                out[str(key)] = _scalar(self.continuation(rest, indent))
                continue
            nxt = self.peek()
            if nxt is not None and nxt.indent > indent:
                out[str(key)] = self.block(nxt.indent)
            elif nxt is not None and nxt.indent == indent and (
                nxt.text == "-" or nxt.text.startswith("- ")
            ):
                out[str(key)] = self.sequence(indent)  # PyYAML's unindented list
            else:
                out[str(key)] = None
        return out

    def sequence(self, indent: int) -> list[Any]:
        out: list[Any] = []
        while (ln := self.peek()) is not None and ln.indent == indent and (
            ln.text == "-" or ln.text.startswith("- ")
        ):
            rest = ln.text[1:].strip()
            if not rest:
                self.i += 1
                nxt = self.peek()
                out.append(self.block(nxt.indent) if nxt and nxt.indent > indent else None)
            elif _KEY.match(rest) and not rest.startswith(("'", '"')):
                # "- key: value" starts a mapping item; reparse it at the item's indent.
                item_indent = indent + 2
                self.lines[self.i] = _Line(item_indent, rest, ln.no)
                out.append(self.mapping(item_indent))
            else:
                self.i += 1
                out.append(_scalar(self.continuation(rest, indent)))
        return out


def load_yaml(src: str) -> Any:
    return _Parser(src).parse()


# ---------------------------------------------------------------- conversion


@dataclass
class Adoption:
    path: Path
    config: PrefixConfig
    notes: list[str] = field(default_factory=list)


_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def split_command_args(arguments: str) -> tuple[dict[str, str], list[str], list[str]]:
    """Bottles' "ENV=x %command% --flag" -> (env, wrappers, args).

    Without %command% the whole string is program arguments.
    """
    if "%command%" not in arguments:
        return {}, [], shlex.split(arguments)
    before, _, after = arguments.partition("%command%")
    env: dict[str, str] = {}
    wrappers: list[str] = []
    for tok in shlex.split(before):
        if _ENV_ASSIGN.match(tok) and not wrappers:
            k, _, v = tok.partition("=")
            env[k] = v
        else:
            wrappers.append(tok)
    return env, wrappers, shlex.split(after)


def _gamescope_args(p: dict[str, Any]) -> str:
    args: list[str] = []
    if p.get("gamescope_game_width") and p.get("gamescope_game_height"):
        args += ["-w", str(p["gamescope_game_width"]), "-h", str(p["gamescope_game_height"])]
    if p.get("gamescope_window_width") and p.get("gamescope_window_height"):
        args += ["-W", str(p["gamescope_window_width"]), "-H", str(p["gamescope_window_height"])]
    if p.get("gamescope_fps"):
        args += ["-r", str(p["gamescope_fps"])]
    if p.get("gamescope_fps_no_focus"):
        args += ["-o", str(p["gamescope_fps_no_focus"])]
    if p.get("gamescope_scaling"):
        args += ["-S", "integer"]
    if p.get("gamescope_borderless"):
        args.append("-b")
    if p.get("gamescope_fullscreen"):
        args.append("-f")
    if p.get("gamescope_custom_options"):
        args += shlex.split(str(p["gamescope_custom_options"]))
    return shlex.join(args)


def convert(bottle: dict[str, Any], prefix_dir: Path) -> Adoption:
    notes: list[str] = []
    name = prefix_dir.name
    raw_runner = str(bottle.get("Runner") or "")
    run = runner.normalize_name(raw_runner) if raw_runner else None
    if run and not runner.is_runner_dir(runner.runners_dir() / run):
        notes.append(f"runner {run} is not installed yet")
    if raw_runner and not raw_runner.lower().startswith("ge-proton"):
        notes.append(f"Bottles runner {raw_runner} is not GE-Proton; using the default runner")
        run = None

    params = bottle.get("Parameters") or {}
    toggles = Toggles(
        mangohud=bool(params.get("mangohud")),
        gamemode=bool(params.get("gamemode")),
        gamescope=bool(params.get("gamescope")),
        wayland=bool(params.get("wayland")),
        hdr=bool(params.get("hdr")),
    )
    if toggles.gamescope:
        toggles.gamescope_args = _gamescope_args(params)
    for flag, what in (
        ("fsr", "FSR"),
        ("vkbasalt", "vkBasalt"),
        ("virtual_desktop", "the virtual desktop"),
        ("dxvk_nvapi", "DXVK-NVAPI"),
        ("latencyflex", "LatencyFleX"),
        ("lsfg_vk", "lsfg-vk"),
    ):
        if params.get(flag):
            notes.append(f"{what} was on in Bottles; blacksail doesn't carry it over")
    win = bottle.get("Windows")
    if win and win != "win10":
        notes.append(f"Bottles set Windows version {win}; Proton defaults to win10 (use winecfg)")

    env = {str(k): str(v) for k, v in (bottle.get("Environment_Variables") or {}).items()}
    dlls = {str(k): str(v) for k, v in (bottle.get("DLL_Overrides") or {}).items()}

    progs: list[Program] = []
    for entry in (bottle.get("External_Programs") or {}).values():
        if not isinstance(entry, dict) or entry.get("removed"):
            continue
        pname = str(entry.get("name") or entry.get("executable") or "program")
        path = entry.get("path")
        if not path:
            notes.append(f"program {pname} has no path; skipped")
            continue
        p_env, wrappers, args = split_command_args(str(entry.get("arguments") or ""))
        if wrappers:
            notes.append(f"program {pname}: dropped launch wrapper {shlex.join(wrappers)}")
        folder = entry.get("folder")
        workdir = str(folder) if folder and folder != str(Path(str(path)).parent) else None
        progs.append(Program(pname, str(path), shlex.join(args), workdir=workdir, env=p_env))

    deps = [str(d) for d in (bottle.get("Installed_Dependencies") or [])]
    cfg = PrefixConfig(
        name=name,
        runner=run,
        env=env,
        dll_overrides=dlls,
        toggles=toggles,
        deps=deps,
        programs=progs,
    )
    return Adoption(prefix_dir, cfg, notes)


def adopt(prefix_dir: Path, *, scan: bool = True, write: bool = True) -> Adoption:
    yml = prefix_dir / "bottle.yml"
    if (prefix_dir / PREFIX_FILE).exists():
        raise AdoptError(f"{prefix_dir.name} is already a blacksail prefix")
    if not yml.is_file():
        raise AdoptError(f"{prefix_dir} has no bottle.yml")
    try:
        bottle = load_yaml(yml.read_text(encoding="utf-8"))
    except YamlError as e:
        raise AdoptError(f"{yml}: {e}") from e
    if not isinstance(bottle, dict):
        raise AdoptError(f"{yml}: not a Bottles config")
    result = convert(bottle, prefix_dir)
    if scan:
        programs.add_found(result.config, programs.scan(prefix_dir))
    if not result.config.programs:
        result.notes.append("no programs found; add one with 'blacksail program add'")
    if write:
        from blacksail.prefix import repair_users

        result.config.save(prefix_dir)
        result.notes += [f"repaired broken link {f}" for f in repair_users(prefix_dir)]
    return result
