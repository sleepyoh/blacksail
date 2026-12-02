"""Build small .lnk files for tests."""

import struct

from blacksail import lnk


def _counted(s: str) -> bytes:
    return struct.pack("<H", len(s) + 1) + (s + "\0").encode("utf-16-le")  # Wine style: NUL counted


def _id_list(path: str) -> bytes:
    drive, *parts = path.split("\\")
    items = [b"\x1f\x50" + bytes(16)]  # root: My Computer (CLSID zeroed, ignored)
    items.append(b"\x2f" + (drive + "\\").encode() + bytes(19))
    for part in parts:
        short = part[:8].upper().encode() + b"\0"
        body = b"\x32\x00" + bytes(4) + bytes(4) + struct.pack("<H", 0x10) + short
        if len(body) % 2:
            body += b"\0"
        name = part.encode("utf-16-le") + b"\0\0"
        ext = struct.pack("<HH", 0, 9) + b"\x04\x00\xef\xbe" + bytes(0x2E - 8) + name + b"\0\0"
        ext = struct.pack("<H", len(ext)) + ext[2:]
        body += ext
        items.append(body)
    data = b"".join(struct.pack("<H", len(i) + 2) + i for i in items) + b"\0\0"
    return struct.pack("<H", len(data)) + data


def _link_info(path: str) -> bytes:
    base = path.encode("cp1252") + b"\0"
    header = 0x1C
    vol = struct.pack("<IIII", 0x11, 3, 0, 0x10) + b"\0"
    vol_off = header
    base_off = vol_off + len(vol)
    suffix_off = base_off + len(base)
    size = suffix_off + 1
    return (
        struct.pack("<IIIIIII", size, header, 1, vol_off, base_off, 0, suffix_off)
        + vol
        + base
        + b"\0"
    )


def build(target, args="", workdir=None, icon=None, *, link_info=True, id_list=True) -> bytes:
    flags = lnk.IS_UNICODE
    body = b""
    if id_list:
        flags |= lnk.HAS_ID_LIST
        body += _id_list(target)
    if link_info:
        flags |= lnk.HAS_LINK_INFO
        body += _link_info(target)
    if workdir is not None:
        flags |= lnk.HAS_WORKING_DIR
        body += _counted(workdir)
    if args:
        flags |= lnk.HAS_ARGUMENTS
        body += _counted(args)
    if icon is not None:
        flags |= lnk.HAS_ICON_LOCATION
        body += _counted(icon)
    header = struct.pack("<I", lnk.HEADER_SIZE) + lnk.LINK_CLSID + struct.pack("<I", flags)
    header += bytes(lnk.HEADER_SIZE - len(header))
    return header + body + bytes(4)
