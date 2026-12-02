import pytest

from blacksail import lnk
from lnkbuild import build

TARGET = r"C:\Program Files (x86)\Warcraft III\Warcraft III Launcher.exe"


def test_link_info_and_strings():
    sc = lnk.parse(build(TARGET, "--productcode=w3", r"C:\Program Files (x86)\Warcraft III", "x.ico"))
    assert sc.target == TARGET
    assert sc.arguments == "--productcode=w3"
    assert sc.workdir == r"C:\Program Files (x86)\Warcraft III"
    assert sc.icon == "x.ico"


def test_id_list_only():
    sc = lnk.parse(build(TARGET, link_info=False))
    assert sc.target == TARGET


def test_not_a_link():
    with pytest.raises(lnk.LnkError):
        lnk.parse(b"MZ" + bytes(100))
