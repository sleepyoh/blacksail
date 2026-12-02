"""Program icons, pulled from the .exe (wrestool + icotool), for the GUI."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from blacksail import launch
from blacksail.config import PrefixConfig, Program, data_dir


def icons_dir() -> Path:
    return data_dir() / "icons"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "program"


def _largest_png(folder: Path) -> Path | None:
    best, best_size = None, -1
    for p in folder.glob("*.png"):
        m = re.search(r"_(\d+)x(\d+)x(\d+)\.png$", p.name)
        size = int(m.group(1)) * 1000 + int(m.group(3)) if m else p.stat().st_size // 1000
        if size > best_size:
            best, best_size = p, size
    return best


def extract_icon(exe: Path, dest: Path) -> bool:
    """Pull the biggest icon out of an .exe (wrestool + icotool), or convert an .ico."""
    if not shutil.which("icotool"):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        if exe.suffix.lower() == ".ico":
            icos = [exe]
        else:
            if not shutil.which("wrestool"):
                return False
            r = subprocess.run(
                ["wrestool", "-x", "-t", "14", "-o", str(t), str(exe)],
                capture_output=True,
            )
            if r.returncode != 0:
                return False
            icos = sorted(t.glob("*.ico"))
        for ico in icos:
            subprocess.run(
                ["icotool", "-x", "-o", str(t), str(ico)], capture_output=True
            )
        png = _largest_png(t)
        if png is None:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, dest)
        return True


def find_icon(prefix_dir: Path, pcfg: PrefixConfig, prog: Program) -> str | None:
    """Path of a PNG icon for the program, extracting it on first use."""
    dest = icons_dir() / _slug(pcfg.name) / f"{_slug(prog.name)}.png"
    if dest.is_file():
        return str(dest)
    try:
        exe = launch.host_path(prefix_dir, prog.path)
    except launch.LaunchError:
        exe = None
    if exe is not None and exe.is_file():
        candidates = [exe, *sorted(exe.parent.glob("goggame-*.ico"))]
        for c in candidates:
            if extract_icon(c, dest):
                return str(dest)
        # Bottles kept icons in <prefix>/icons, named after the exe.
        bottles_icon = prefix_dir / "icons" / f"{exe.stem}.png"
        if bottles_icon.is_file():
            return str(bottles_icon)
    return None


def remove(prefix_name: str) -> None:
    shutil.rmtree(icons_dir() / _slug(prefix_name), ignore_errors=True)


def forget(prefix_name: str, prog_name: str) -> None:
    """Drop a cached icon (e.g. after the program's exe changed)."""
    (icons_dir() / _slug(prefix_name) / f"{_slug(prog_name)}.png").unlink(missing_ok=True)
