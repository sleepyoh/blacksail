"""Command-line interface."""

from __future__ import annotations

import argparse
import shlex
import shutil
import sys
from pathlib import Path

from blacksail import __version__, deps, importer, launch, prefix, programs, runner
from blacksail.config import ConfigError, GlobalConfig, Program


class CliError(Exception):
    pass


def _err(msg: str) -> None:
    print(f"blacksail: {msg}", file=sys.stderr)


# ---------------------------------------------------------------- commands


def cmd_list(args, gcfg: GlobalConfig) -> int:
    items = prefix.list_prefixes(gcfg)
    if not items:
        print(f"no prefixes in {', '.join(str(r) for r in gcfg.roots())}")
        return 0
    width = max(len(i.name) for i in items)
    kinds = {"blacksail": "", "bottles": "(Bottles, not adopted)", "wine": "(plain wine)"}
    for i in items:
        notes = [kinds[i.kind]]
        if i.path.parent != gcfg.prefix_root:
            notes.append(f"in {i.path.parent}")
        if i.shadowed:
            notes.append("(hidden: an earlier folder has the same name)")
        note = "  ".join(n for n in notes if n)
        print(f"{i.name:<{width}}  {note}" if note else i.name)
    return 0


def cmd_new(args, gcfg: GlobalConfig) -> int:
    verbs = [v for v in (args.deps or "").replace(",", " ").split() if v]
    if verbs:  # check verb names before building a prefix
        rpath = runner.resolve(runner.normalize_name(args.runner) if args.runner else None, gcfg)
        deps.plan(Path("/nonexistent"), rpath, verbs)
    path = prefix.create(args.name, args.runner, gcfg, location=args.location)
    print(f"created {path}")
    if verbs:
        return _install_deps(args.name, verbs, gcfg)
    return 0


def _install_deps(
    name: str, verbs: list[str], gcfg: GlobalConfig, *, check: bool = True, dry_run: bool = False
) -> int:
    path, pcfg = prefix.open_prefix(name, gcfg)
    rpath = deps.runner_for(pcfg, gcfg)
    todo = deps.plan(path, rpath, verbs, check=check)
    if todo.already:
        print(f"already installed: {' '.join(todo.already)}")
    if not todo.install:
        return 0
    spec = deps.build(path, pcfg, todo.install, gcfg=gcfg)
    if dry_run:
        print(spec.describe())
        return 0
    prefix.repair_users(path)
    print(f"installing into {name}: {' '.join(todo.install)} (this can take a while)")
    rc = launch.run(spec)
    if rc != 0:
        raise CliError(f"winetricks failed (exit {rc}); set UMU_LOG=debug to see its output")
    deps.record(pcfg, rpath, todo.install)
    pcfg.save(path)
    print("done")
    return 0


def cmd_deps(args, gcfg: GlobalConfig) -> int:
    if args.search is not None:
        if args.name:
            _, pcfg = prefix.open_prefix(args.name, gcfg)
            rpath = deps.runner_for(pcfg, gcfg)
        else:
            rpath = runner.resolve(None, gcfg)
        found = deps.search(rpath, args.search)
        width = max((len(v.name) for v in found), default=0)
        for v in sorted(found, key=lambda v: (v.category, v.name)):
            print(f"{v.name:<{width}}  {v.category:<9} {v.title}")
        if not found:
            print(f"no verbs match {args.search!r}")
        return 0
    if not args.name:
        raise CliError("give a prefix name (or --search TEXT)")
    if not args.verbs:
        path, pcfg = prefix.open_prefix(args.name, gcfg)
        print(f"recorded in blacksail.toml: {' '.join(pcfg.deps) or '(none)'}")
        print(f"winetricks.log:             {' '.join(deps.installed(path)) or '(none)'}")
        return 0
    return _install_deps(args.name, args.verbs, gcfg, check=not args.no_check, dry_run=args.dry_run)


def cmd_run(args, gcfg: GlobalConfig) -> int:
    path, pcfg = prefix.open_prefix(args.name, gcfg)
    targets: list[str] = args.targets
    extra: list[str] = args.args
    if not targets:
        progs = ", ".join(p.name for p in pcfg.programs) or "none saved"
        raise CliError(f"say what to run (programs in {args.name}: {progs})")
    if extra and len(targets) > 1:
        raise CliError("extra arguments after -- only work with a single program")

    specs = []
    rpath = runner.resolve(pcfg.runner, gcfg)
    for t in targets:  # build all first, so a typo fails before anything starts
        prog = pcfg.find_program(t)
        if prog is not None:
            command, cwd = launch.program_command(path, prog, extra)
        else:
            try:
                command, cwd = launch.target_command(path, t, extra, rpath)
            except launch.LaunchError as e:
                names = ", ".join(f'"{p.name}"' for p in pcfg.programs) or "none saved"
                raise CliError(f"{e}\nprograms in {args.name}: {names}") from e
        specs.append(launch.build(path, pcfg, command, program=prog, cwd=cwd, gcfg=gcfg))

    if not args.dry_run:
        for fix in prefix.repair_users(path):
            print(f"blacksail: repaired broken link {fix}", file=sys.stderr)
    rc = 0
    for spec in specs:
        if args.dry_run:
            print(spec.describe())
            print()
            continue
        rc = launch.run(spec)
        if rc != 0 and len(specs) > 1:
            _err(f"{spec.argv[-1]} exited with {rc}, stopping")
            return rc
    return rc


def cmd_rm(args, gcfg: GlobalConfig) -> int:
    path, _ = prefix.open_prefix(args.name, gcfg)
    if not args.yes:
        print(f"This deletes {path} and everything in it, including installed games.")
        if not sys.stdin.isatty():
            raise CliError("refusing to delete without a terminal to confirm; pass --yes")
        answer = input(f"Type the prefix name ({args.name}) to confirm: ")
        if answer != args.name:
            print("cancelled")
            return 1
    prefix.delete(args.name, gcfg)
    print(f"deleted {path}")
    return 0


def cmd_open(args, gcfg: GlobalConfig) -> int:
    prefix.open_drive_c(args.name, gcfg)
    return 0


def cmd_tool(args, gcfg: GlobalConfig) -> int:
    return prefix.run_tool(args.name, args.tool, gcfg)


def _progress(done: int, total: int) -> None:
    mib = done / (1 << 20)
    if total:
        pct = done * 100 // total
        print(f"\r  {mib:7.1f} / {total / (1 << 20):.1f} MiB  {pct:3d}%", end="", file=sys.stderr)
    else:
        print(f"\r  {mib:7.1f} MiB", end="", file=sys.stderr)
    if total and done >= total:
        print(file=sys.stderr)


def cmd_runner(args, gcfg: GlobalConfig) -> int:
    match args.runner_cmd:
        case "ls" | None:
            have = runner.installed()
            default = runner.default_runner(gcfg)
            for name in have:
                print(f"{name}{'  (default)' if name == default else ''}")
            if not have:
                print("no runners installed: run 'blacksail runner install'")
            if getattr(args, "remote", False):
                print("\navailable:")
                for tag in runner.list_remote():
                    print(f"  {tag}{'  (installed)' if tag in have else ''}")
        case "install":
            rel = runner.get_release(args.version)
            print(f"installing {rel.tag}", file=sys.stderr)
            name = runner.install(rel.tag, progress=_progress)
            print(f"installed {name}")
        case "rm":
            runner.remove(args.version)
            print(f"removed {runner.normalize_name(args.version)}")
        case "import":
            name = runner.import_dir(Path(args.path), args.as_name)
            print(f"imported {name}")
        case "default":
            name = runner.normalize_name(args.version)
            if name not in runner.installed():
                raise CliError(f"runner {name} is not installed")
            gcfg.default_runner = name
            gcfg.save()
            print(f"default runner is now {name}")
    return 0


def _print_program(p: Program, indent: str = "  ") -> None:
    line = f"{indent}{p.name}: {p.path}"
    if p.args:
        line += f"  {p.args}"
    print(line)
    if p.workdir:
        print(f"{indent}    workdir: {p.workdir}")
    for k, v in p.env.items():
        print(f"{indent}    env: {k}={v}")
    if p.gameid or p.store:
        print(f"{indent}    gameid: {p.gameid or '-'}  store: {p.store or '-'}")


def cmd_adopt(args, gcfg: GlobalConfig) -> int:
    if args.dirs:
        dirs = []
        for d in args.dirs:
            if "/" in d:
                path = Path(d).expanduser().resolve()
                if gcfg.add_library(path.parent) and not args.dry_run:
                    gcfg.save()  # so 'run NAME' can find it afterwards
                dirs.append(path)
            else:
                dirs.append(prefix.prefix_path(d, gcfg))
    else:
        dirs = [i.path for i in prefix.list_prefixes(gcfg) if i.kind == "bottles"]
        if not dirs:
            print("no Bottles prefixes left to adopt")
            return 0
    failed = 0
    for d in dirs:
        try:
            res = importer.adopt(d, write=not args.dry_run)
        except importer.AdoptError as e:
            _err(str(e))
            failed += 1
            continue
        verb = "would adopt" if args.dry_run else "adopted"
        print(f"{verb} {d.name} (runner {res.config.runner or 'default'})")
        for p in res.config.programs:
            _print_program(p)
        for n in res.notes:
            print(f"  note: {n}")
    if args.dry_run:
        print("\n(dry run: nothing written)")
    return 1 if failed else 0


def cmd_scan(args, gcfg: GlobalConfig) -> int:
    path, pcfg = prefix.open_prefix(args.name, gcfg)
    found = programs.scan(path, include_uninstallers=args.all)
    added = programs.add_found(pcfg, found)
    if added:
        pcfg.save(path)
        print(f"added {len(added)} program(s) to {args.name}:")
        for p in added:
            _print_program(p)
    else:
        print(f"nothing new in {args.name}'s Start Menu ({len(found)} shortcut(s) seen)")
    return 0


def _parse_env(items: list[str]) -> dict[str, str]:
    env = {}
    for item in items:
        k, sep, v = item.partition("=")
        if not sep or not k:
            raise CliError(f"--env wants KEY=VALUE, got {item!r}")
        env[k] = v
    return env


def cmd_program(args, gcfg: GlobalConfig) -> int:
    path, pcfg = prefix.open_prefix(args.name, gcfg)
    match args.program_cmd:
        case "ls" | None:
            if not pcfg.programs:
                print(f"{args.name} has no programs; try 'blacksail scan {args.name}'")
            for p in pcfg.programs:
                _print_program(p, indent="")
            return 0
        case "add":
            exe = programs.normalize_path(args.path)
            if not launch.host_path(path, exe).is_file():
                raise CliError(f"no such file: {launch.host_path(path, exe)}")
            prog = Program(
                name=args.program,
                path=exe,
                args=shlex.join(args.args) if args.args else (args.args_str or ""),
                workdir=programs.normalize_path(args.workdir) if args.workdir else None,
                env=_parse_env(args.env),
                gameid=args.gameid,
                store=args.store,
            )
            programs.add(pcfg, prog, replace=args.replace)
            pcfg.save(path)
            print(f"saved {prog.name} in {args.name}")
        case "rm":
            prog = programs.remove(pcfg, args.program)
            pcfg.save(path)
            print(f"removed {prog.name} from {args.name}")
    return 0


def cmd_gui(args, gcfg: GlobalConfig) -> int:
    from blacksail.gui import main as gui_main

    return gui_main([sys.argv[0]])


def cmd_config(args, gcfg: GlobalConfig) -> int:
    changed = False
    if args.prefix_root:
        gcfg.set_default_location(Path(args.prefix_root).expanduser().absolute())
        changed = True
    for d in args.add_folder:
        changed |= gcfg.add_library(Path(d).expanduser().absolute())
    for d in args.remove_folder:
        gcfg.remove_library(Path(d).expanduser().absolute())
        changed = True
    if changed:
        gcfg.save()
    print(f"config file:  {GlobalConfig.path()}")
    print(f"new prefixes: {gcfg.prefix_root}")
    for lib in gcfg.libraries:
        print(f"also scanned: {lib}")
    print(f"runner:       {runner.default_runner(gcfg) or '(none installed)'}")
    print(f"umu-run:      {shutil.which('umu-run') or 'not found'}")
    return 0


# ---------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="blacksail", description="Wine prefixes on umu + GE-Proton")
    p.add_argument("--version", action="version", version=f"blacksail {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND")

    s = sub.add_parser("list", aliases=["ls"], help="list prefixes")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("new", help="create a prefix")
    s.add_argument("name")
    s.add_argument("--runner", help="runner to use (default: the default runner)")
    s.add_argument("--deps", help="winetricks verbs to install, e.g. d3dx9,vcrun2022")
    s.add_argument("--location", metavar="DIR", help="folder to create it in (default: see config)")
    s.set_defaults(func=cmd_new)

    s = sub.add_parser(
        "deps",
        help="install winetricks verbs, or list what's installed",
        description="Install winetricks verbs (GE-Proton's bundled winetricks, through umu). "
        "With no verbs, show what's installed.",
    )
    s.add_argument("name", nargs="?")
    s.add_argument("verbs", nargs="*", metavar="VERB")
    s.add_argument("-s", "--search", metavar="TEXT", help="list verbs matching TEXT")
    s.add_argument("-n", "--dry-run", action="store_true", help="print the command, don't run")
    s.add_argument("--no-check", action="store_true", help="don't check verb names first")
    s.set_defaults(func=cmd_deps)

    s = sub.add_parser(
        "run",
        help="run programs in a prefix",
        description="Run a saved program, a host .exe/.msi, a C:\\ path, or a wine builtin "
        "(notepad, winecfg...). Several targets run one after another. "
        "Arguments after -- go to the program.",
    )
    s.add_argument("name")
    s.add_argument("targets", nargs="*", metavar="PROGRAM")
    s.add_argument("-n", "--dry-run", action="store_true", help="print the command, don't run")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("rm", help="delete a prefix")
    s.add_argument("name")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask")
    s.set_defaults(func=cmd_rm)

    s = sub.add_parser("open", help="open drive_c in the file manager")
    s.add_argument("name")
    s.set_defaults(func=cmd_open)

    s = sub.add_parser("tool", help="run a Wine tool or kill the prefix")
    s.add_argument("name")
    s.add_argument("tool", choices=[*prefix.TOOLS, "kill"])
    s.set_defaults(func=cmd_tool)

    s = sub.add_parser("runner", help="manage GE-Proton runners")
    rsub = s.add_subparsers(dest="runner_cmd", metavar="ACTION")
    r = rsub.add_parser("ls", help="list installed runners")
    r.add_argument("-r", "--remote", action="store_true", help="also list releases on GitHub")
    r = rsub.add_parser("install", help="install a GE-Proton release (default: latest)")
    r.add_argument("version", nargs="?")
    r = rsub.add_parser("rm", help="remove a runner")
    r.add_argument("version")
    r = rsub.add_parser("import", help="copy an existing Proton dir in")
    r.add_argument("path")
    r.add_argument("--as", dest="as_name", help="name to give it")
    r = rsub.add_parser("default", help="set the default runner")
    r.add_argument("version")
    s.set_defaults(func=cmd_runner)

    s = sub.add_parser("adopt", help="take over Bottles prefixes in place")
    s.add_argument("dirs", nargs="*", metavar="DIR", help="prefix names or paths (default: all)")
    s.add_argument("-n", "--dry-run", action="store_true", help="show what would happen")
    s.set_defaults(func=cmd_adopt)

    s = sub.add_parser("scan", help="add Start Menu shortcuts as programs")
    s.add_argument("name")
    s.add_argument("--all", action="store_true", help="include uninstallers")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("program", help="list, add or remove saved programs")
    psub = s.add_subparsers(dest="program_cmd", metavar="ACTION", required=True)
    r = psub.add_parser("ls", help="list programs")
    r.add_argument("name")
    r = psub.add_parser("add", help="save a program (C:\\ path or host path)")
    r.add_argument("name")
    r.add_argument("program", help="name to save it as")
    r.add_argument("path")
    r.add_argument(
        "--args", dest="args_str", help="arguments as one shell-quoted string (or put them after --)"
    )
    r.add_argument("--workdir")
    r.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    r.add_argument("--gameid", help="umu GAMEID, for protonfixes")
    r.add_argument("--store", help="umu STORE (gog, egs, ...)")
    r.add_argument("--replace", action="store_true", help="overwrite a program of that name")
    r = psub.add_parser("rm", help="remove a program")
    r.add_argument("name")
    r.add_argument("program")
    s.set_defaults(func=cmd_program)

    s = sub.add_parser("gui", help="open the window")
    s.set_defaults(func=cmd_gui)

    s = sub.add_parser("config", help="show or change global settings")
    s.add_argument("--prefix-root", metavar="DIR", help="default folder for new prefixes "
                   "(the old one stays scanned)")
    s.add_argument("--add-folder", action="append", default=[], metavar="DIR",
                   help="also look for prefixes in DIR")
    s.add_argument("--remove-folder", action="append", default=[], metavar="DIR",
                   help="stop looking in DIR (nothing is deleted)")
    s.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1 :]
    parser = build_parser()
    args = parser.parse_args(argv)
    args.args = extra
    if extra and not (args.cmd == "run" or getattr(args, "program_cmd", None) == "add"):
        parser.error("-- ARGS is only for 'run' and 'program add'")
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        gcfg = GlobalConfig.load()
        return args.func(args, gcfg)
    except (
        CliError,
        ConfigError,
        prefix.PrefixError,
        runner.RunnerError,
        launch.LaunchError,
        programs.ProgramError,
        importer.AdoptError,
        deps.DepsError,
    ) as e:
        _err(str(e))
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
