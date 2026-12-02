"""GE-Proton runners: list, install from GitHub, import, remove."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from blacksail.config import GlobalConfig, runners_dir

GE_REPO = "GloriousEggroll/proton-ge-custom"
API = f"https://api.github.com/repos/{GE_REPO}/releases"
USER_AGENT = "blacksail"


class RunnerError(Exception):
    pass


# ---------------------------------------------------------------- names


_GE_RE = re.compile(r"^ge-proton(\d+)-(\d+)(.*)$", re.IGNORECASE)


def normalize_name(name: str) -> str:
    """'ge-proton11-12' (Bottles) -> 'GE-Proton11-12'. Other names are kept."""
    m = _GE_RE.match(name)
    if m:
        return f"GE-Proton{m.group(1)}-{m.group(2)}{m.group(3)}"
    return name


def _sort_key(name: str) -> tuple:
    m = _GE_RE.match(name)
    if m:
        return (1, int(m.group(1)), int(m.group(2)), m.group(3))
    return (0, 0, 0, name)


def is_runner_dir(path: Path) -> bool:
    return (path / "proton").is_file() and (path / "files").is_dir()


# ---------------------------------------------------------------- local


def installed() -> list[str]:
    d = runners_dir()
    if not d.is_dir():
        return []
    names = [p.name for p in d.iterdir() if not p.name.startswith(".") and is_runner_dir(p)]
    return sorted(names, key=_sort_key)


def default_runner(cfg: GlobalConfig | None = None) -> str | None:
    cfg = cfg or GlobalConfig.load()
    have = installed()
    if cfg.default_runner and cfg.default_runner in have:
        return cfg.default_runner
    return have[-1] if have else None


def resolve(name: str | None, cfg: GlobalConfig | None = None) -> Path:
    """Path of an installed runner; None means the default runner."""
    if name is None:
        name = default_runner(cfg)
        if name is None:
            raise RunnerError("no runner installed: run 'blacksail runner install'")
    path = runners_dir() / normalize_name(name)
    if not is_runner_dir(path):
        raise RunnerError(f"runner {name} is not installed: run 'blacksail runner install {name}'")
    return path


def remove(name: str) -> None:
    path = runners_dir() / normalize_name(name)
    if not is_runner_dir(path):
        raise RunnerError(f"runner {name} is not installed")
    shutil.rmtree(path)


def import_dir(src: Path, name: str | None = None) -> str:
    """Copy an existing Proton dir (e.g. Bottles' ge-proton11-12) into the runners dir."""
    src = src.expanduser().resolve()
    if not is_runner_dir(src):
        raise RunnerError(f"{src} doesn't look like a Proton runner (no proton script / files dir)")
    if name is None:
        version_file = src / "version"
        name = src.name
        if version_file.is_file():
            parts = version_file.read_text().split()
            if len(parts) >= 2:
                name = parts[1]
    name = normalize_name(name)
    dest = runners_dir() / name
    if dest.exists():
        raise RunnerError(f"runner {name} already exists")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".import-{name}")
    if tmp.exists():
        shutil.rmtree(tmp)
    subprocess.run(["cp", "-a", "--reflink=auto", str(src), str(tmp)], check=True)
    tmp.rename(dest)
    return name


# ---------------------------------------------------------------- remote


@dataclass
class Release:
    tag: str
    tarball_url: str
    tarball_name: str
    size: int
    checksum_url: str | None


def _get_json(url: str):
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RunnerError(f"release not found: {url}") from e
        raise RunnerError(f"GitHub API error {e.code}: {url}") from e
    except urllib.error.URLError as e:
        raise RunnerError(f"can't reach GitHub: {e.reason}") from e


def _parse_release(data: dict) -> Release:
    tag = data["tag_name"]
    tarball = checksum = None
    for a in data.get("assets", []):
        if a["name"].endswith(".tar.gz"):
            tarball = a
        elif a["name"].endswith(".sha512sum"):
            checksum = a
    if tarball is None:
        raise RunnerError(f"release {tag} has no .tar.gz asset")
    return Release(
        tag=tag,
        tarball_url=tarball["browser_download_url"],
        tarball_name=tarball["name"],
        size=tarball.get("size", 0),
        checksum_url=checksum["browser_download_url"] if checksum else None,
    )


def get_release(version: str | None = None) -> Release:
    if version is None:
        return _parse_release(_get_json(f"{API}/latest"))
    return _parse_release(_get_json(f"{API}/tags/{normalize_name(version)}"))


def list_remote(limit: int = 15) -> list[str]:
    return [r["tag_name"] for r in _get_json(f"{API}?per_page={limit}")]


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode()


def _top_dir(tar: tarfile.TarFile) -> str:
    """The single top-level folder of a runner archive (e.g. GE-Proton11-16-x86_64)."""
    first = next(iter(tar), None)
    if first is None:
        raise RunnerError("empty archive")
    top = first.name.removeprefix("./").split("/", 1)[0]
    if not top or top == "..":
        raise RunnerError(f"unsafe path in archive: {first.name}")
    return top


def _safe_members(tar: tarfile.TarFile, top: str):
    for m in tar:
        name = m.name.removeprefix("./")
        if name.startswith("/") or ".." in Path(name).parts:
            raise RunnerError(f"unsafe path in archive: {m.name}")
        if name != top and not name.startswith(top + "/"):
            raise RunnerError(f"unexpected path in archive: {m.name}")
        yield m


def install(
    version: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """Download, verify and unpack a GE-Proton release. Returns the runner name."""
    rel = get_release(version)
    dest = runners_dir() / rel.tag
    if is_runner_dir(dest):
        raise RunnerError(f"runner {rel.tag} is already installed")
    if rel.checksum_url is None:
        raise RunnerError(f"release {rel.tag} has no .sha512sum, refusing to install unverified")
    expected = _fetch_text(rel.checksum_url).split()[0].lower()

    runners_dir().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runners_dir(), prefix=".install-") as tmpdir:
        tmp = Path(tmpdir)
        archive = tmp / rel.tarball_name
        h = hashlib.sha512()
        req = urllib.request.Request(rel.tarball_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r, archive.open("wb") as f:
            total = int(r.headers.get("Content-Length") or rel.size or 0)
            done = 0
            while chunk := r.read(1 << 20):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if h.hexdigest() != expected:
            raise RunnerError(f"checksum mismatch for {rel.tarball_name}, download discarded")

        out = tmp / "out"
        out.mkdir()
        with tarfile.open(archive) as tar:
            top = _top_dir(tar)
            tar.extractall(out, members=_safe_members(tar, top), filter="tar")
        unpacked = out / top
        if not is_runner_dir(unpacked):
            raise RunnerError(f"{rel.tarball_name} didn't unpack to a Proton runner")
        unpacked.rename(dest)
    return rel.tag
