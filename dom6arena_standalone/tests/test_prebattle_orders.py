"""Small local format-641 arenas, without any original game data."""
from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena.arena import commander_io
from dom6arena import turn_sources
from dom6arena import prebattle_orders, savecrc


END = b"\xff" * 4
TAG = b"\x02\x31"
HEADER_TAIL = b"xx\x78\x56\x34\x00" + TAG + bytes(2)
RESEARCH = struct.pack("<HH8H72xBB", 245, 65535, 6, 3, 5, 5, 4, 4, 0, 0, 2, 0)
ROW = dict(player=88, enemy=6, turn=2)


def name(text):
    return bytes(c ^ 79 for c in text.encode() + b"\0")


def header(nation, kind=1, number=2):
    return b"\1\2\4DOM" + struct.pack("<4x5I8x", 641, number, kind, 4567, nation)


def province(nation):
    number = 1 if nation == 6 else 2
    return (struct.pack("<I", number) + name("Land") + name("Capital")
            + struct.pack("<34xH18x", nation) + b"\x63\x01\x1a\x02")


def state(nation):
    return struct.pack("<I", nation) + TAG + bytes(12) + b"\x86\x22"


def unit(nation):
    return struct.pack("<I60xH107x", nation + 100, nation)


def leader(nation):
    tail = bytearray(181)
    struct.pack_into("<H", tail, 0, nation + 1)
    struct.pack_into("<5h", tail, 112, 245, -3, -3, -1, -1)
    tail[141] = 2
    return (struct.pack("<I", nation + 1) + name("Mage") +
            struct.pack("<II", nation + 100, 12) + END * 4 + tail)


def turn(nation):
    data = header(nation) + name("Arena") + HEADER_TAIL
    data += struct.pack("<II6x", 2, 2) + b"\xff" * 6 + b"\x02\x00"
    data += province(6) + province(88) + END
    data += b"".join(state(n) for n in [0, 1, 2, 3, 4, 6, 88]) + END
    data += unit(6) + unit(88) + END + leader(6) + leader(88) + END
    data += bytes(4) + TAG + bytes(8) + struct.pack("<I", nation) + RESEARCH + END
    return savecrc.fix(data + bytes(2))


def unchanged(nation, folder):
    data = header(nation, 0) + name(folder) + HEADER_TAIL
    data += province(nation) + END + state(nation) + RESEARCH + END
    data += unit(nation) + END + leader(nation) + END * 2
    return savecrc.fix(data + b"\x00" + TAG + bytes(4))


class PrebattleOrders(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.save = Path(temp.name) / "NewName"
        self.save.mkdir()
        (self.save / "ftherlnd").write_bytes(header(0xffffffff))
        for n in (6, 88):
            (self.save / f"{n}.trn").write_bytes(turn(n))

    def test_missing_and_creation_orders_replaced_for_both_views(self):
        template = header(6, 0, 0) + name("newlords") + bytes(80)
        (self.save / "6.2h").write_bytes(template)
        prebattle_orders.ensure_prebattle(self.save, ROW)
        for n in (6, 88):
            path = self.save / f"{n}.trn"
            self.assertEqual(path.read_bytes(), turn(n))
            orders, stale = turn_sources.paired_orders(path, turn(n))
            self.assertFalse(stale)
            self.assertEqual(orders, unchanged(n, self.save.name))
            com = commander_io.source_com(orders, b"", n + 100)
            self.assertEqual(com["tail"], leader(n)[-181:])

    def test_export_preserves_manual_changes_and_client_stamp(self):
        path = self.save / "88.2h"
        def edited(folder):
            data = bytearray(unchanged(88, folder))
            data[34:38] = b"ABCD"
            struct.pack_into("<h", data, data.index(leader(88)) + len(leader(88)) - 181 + 112, -3)
            return savecrc.fix(bytes(data))
        path.write_bytes(edited("Original"))
        prebattle_orders.ensure_prebattle(self.save, ROW)
        prebattle_orders.ensure_prebattle(self.save, ROW)
        self.assertEqual(path.read_bytes(), edited("NewName"))
        self.assertEqual((self.save / "6.2h").read_bytes(), unchanged(6, self.save.name))

    def test_bad_second_view_does_not_publish_one_side(self):
        path = self.save / "88.trn"
        damaged = turn(88).replace(b"\x63\x01\x1a\x02", bytes(4), 1)
        for data in [damaged, savecrc.fix(damaged), turn(88)[:22] + b"XXXX" + turn(88)[26:]]:
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                prebattle_orders.ensure_prebattle(self.save, ROW)
            self.assertFalse(list(self.save.glob("*.2h")))

    def test_unknown_orders_never_overwritten(self):
        path = self.save / "88.2h"
        path.write_bytes(unchanged(6, "Other"))
        with self.assertRaisesRegex(ValueError, "88.2h"):
            prebattle_orders.ensure_prebattle(self.save, ROW)
        self.assertEqual(path.read_bytes(), unchanged(6, "Other"))
        self.assertFalse((self.save / "6.2h").exists())
