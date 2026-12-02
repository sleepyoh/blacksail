"""Read Windows .lnk shortcuts (MS-SHLLINK).

Written for blacksail, replacing Bottles' bottles/backend/utils/lnk.py, which only
read the target path. This also reads arguments, working directory and icon, and
falls back to the shell item ID list when a link has no LinkInfo block.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

HEADER_SIZE = 0x4C
LINK_CLSID = bytes.fromhex("0114020000000000c000000000000046")

HAS_ID_LIST = 0x01
HAS_LINK_INFO = 0x02
HAS_NAME = 0x04
HAS_RELATIVE_PATH = 0x08
HAS_WORKING_DIR = 0x10
HAS_ARGUMENTS = 0x20
HAS_ICON_LOCATION = 0x40
IS_UNICODE = 0x80

ENV_BLOCK = 0xA0000001


class LnkError(Exception):
    pass


@dataclass
class Shortcut:
    target: str | None = None  # Windows path, e.g. C:\Games\x.exe
    arguments: str = ""
    workdir: str | None = None
    icon: str | None = None
    icon_index: int = 0
    description: str | None = None
    relative_path: str | None = None


def _u16(b: bytes, off: int) -> int:
    return struct.unpack_from("<H", b, off)[0]


def _u32(b: bytes, off: int) -> int:
    return struct.unpack_from("<I", b, off)[0]


def _cstr(b: bytes, off: int, *, wide: bool = False) -> str:
    if wide:
        end = off
        while end + 1 < len(b) and b[end : end + 2] != b"\0\0":
            end += 2
        return b[off:end].decode("utf-16-le", errors="replace")
    end = b.find(b"\0", off)
    if end < 0:
        end = len(b)
    return b[off:end].decode("cp1252", errors="replace")


def _link_info(b: bytes, off: int) -> str | None:
    size = _u32(b, off)
    header = _u32(b, off + 4)
    flags = _u32(b, off + 8)
    if not flags & 0x1:  # VolumeIDAndLocalBasePath
        return None
    if header >= 0x24:
        base_u = _u32(b, off + 0x1C)
        suffix_u = _u32(b, off + 0x20)
        if base_u:
            base = _cstr(b, off + base_u, wide=True)
            suffix = _cstr(b, off + suffix_u, wide=True) if suffix_u else ""
            return _join(base, suffix)
    base = _cstr(b, off + _u32(b, off + 0x10))
    suffix = _cstr(b, off + _u32(b, off + 0x18))
    if off + size > len(b):
        raise LnkError("truncated LinkInfo")
    return _join(base, suffix)


def _join(base: str, suffix: str) -> str:
    if not suffix:
        return base
    return base.rstrip("\\") + "\\" + suffix


def _id_list_path(b: bytes, off: int, end: int) -> str | None:
    """Rebuild a path from shell items: a drive item, then file entries."""
    parts: list[str] = []
    while off + 2 <= end:
        size = _u16(b, off)
        if size == 0:
            break
        item = b[off : off + size]
        off += size
        if len(item) < 3:
            continue
        kind = item[2] & 0x70
        if kind == 0x20 and len(item) >= 6 and item[4:5] == b":":  # volume, e.g. "C:\"
            parts = [item[3:5].decode("ascii", errors="replace")]
        elif kind == 0x30 and parts:  # file entry
            parts.append(_file_entry_name(item))
    if not parts:
        return None
    return "\\".join(parts)


def _file_entry_name(item: bytes) -> str:
    short = _cstr(item, 14)
    # The long Unicode name lives in a 0xBEEF0004 extension block.
    sig = item.find(b"\x04\x00\xef\xbe")
    if sig >= 4:
        ext = sig - 4
        ext_size = _u16(item, ext)
        version = _u16(item, ext + 2)
        name_off = ext + (0x2E if version >= 9 else 0x2A if version >= 8 else 0x1A if version >= 7 else 0x16)
        if ext + ext_size <= len(item) and name_off < ext + ext_size:
            name = _cstr(item, name_off, wide=True)
            if name:
                return name
    return short


def parse(data: bytes) -> Shortcut:
    if len(data) < HEADER_SIZE or _u32(data, 0) != HEADER_SIZE or data[4:20] != LINK_CLSID:
        raise LnkError("not a Windows shortcut")
    flags = _u32(data, 0x14)
    icon_index = struct.unpack_from("<i", data, 0x38)[0]
    off = HEADER_SIZE
    sc = Shortcut(icon_index=icon_index)

    id_path = None
    if flags & HAS_ID_LIST:
        size = _u16(data, off)
        id_path = _id_list_path(data, off + 2, off + 2 + size)
        off += 2 + size
    if flags & HAS_LINK_INFO:
        size = _u32(data, off)
        sc.target = _link_info(data, off)
        off += size
    if not sc.target:
        sc.target = id_path

    wide = bool(flags & IS_UNICODE)

    def string() -> str:
        nonlocal off
        count = _u16(data, off)
        off += 2
        n = count * 2 if wide else count
        raw = data[off : off + n]
        off += n
        text = raw.decode("utf-16-le" if wide else "cp1252", errors="replace")
        return text.split("\0", 1)[0]  # Wine counts a trailing NUL

    if flags & HAS_NAME:
        sc.description = string()
    if flags & HAS_RELATIVE_PATH:
        sc.relative_path = string()
    if flags & HAS_WORKING_DIR:
        sc.workdir = string() or None
    if flags & HAS_ARGUMENTS:
        sc.arguments = string()
    if flags & HAS_ICON_LOCATION:
        sc.icon = string() or None

    if not sc.target:  # last resort: EnvironmentVariableDataBlock
        while off + 8 <= len(data):
            size = _u32(data, off)
            if size < 4:
                break
            if _u32(data, off + 4) == ENV_BLOCK and size >= 0x314:
                sc.target = _cstr(data, off + 0x10C, wide=True) or _cstr(data, off + 8)
                break
            off += size
    return sc


def read(path: Path) -> Shortcut:
    return parse(Path(path).read_bytes())
