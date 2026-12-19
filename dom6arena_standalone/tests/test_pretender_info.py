"""Synthetic 641 turns, including nations never seen in a replay."""
import struct
import tempfile
import unittest
from pathlib import Path

from dom6arena.jobs import inspection
from dom6arena import pretender_info, research, savecrc, trn_parse


def encoded(text):
    return bytes(x ^ 79 for x in text.encode("utf8") + b"\0")


def design(nation, name="", *, values=(), title="", state=0, attributes=()):
    header = struct.pack("<HIH6b", 0xBAC, nation, 0x3102, -2, 1, 2, 0, 0, -1)
    extras = b"".join(struct.pack("<III", key, value, 0) for key, value in attributes)
    return (header + encoded(title) + struct.pack("<ii", state, 0) + extras
            + struct.pack("<III", 0, len(values), 0)
            + b"".join(struct.pack("<I", v) for v in values) + encoded(name) + b"OO")


def entity(nation, uid, name, levels=bytes(9), kind=250):
    body = bytearray(173)
    struct.pack_into("<I", body, 4, uid)
    struct.pack_into("<H", body, 36, kind)
    struct.pack_into("<h", body, 40, -7)
    struct.pack_into("<H", body, 46, 636)
    struct.pack_into("<H", body, 68, nation)
    struct.pack_into("<H", body, 89, 250)
    tail = bytearray(181)
    tail[130:139] = levels
    return (body + struct.pack("<I", uid + 5) + encoded(name)
            + struct.pack("<I", uid) + b"\xff"*20 + tail)


def turn(*records, prefix=b"", owner=88, number=38, game="Realm", version=641):
    head = research.TURN_MAGIC + struct.pack("<4x5I8x", version, number, 1, 123, owner)
    return savecrc.fix(head + encoded(game) + prefix + design(1) + b"".join(records) + b"\0\0")


class Pretenders(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "main.trn"

    def overview(self, raw):
        return pretender_info.overview(self.path, raw)

    def test_whole_world_counts_and_scales(self):
        raw = turn(design(5), design(6, "a", values=(41,), state=-1, attributes=((1016, 3),)),
                   design(77, "星·A", title="守望者", state=2),
                   design(88, "b", values=(27, 86, 27, 27, 27, 27, 125)), design(90))
        world = self.overview(raw)
        self.assertEqual(set(world), {6, 77, 88})
        self.assertEqual(world[6]["attributes"], [(1016, 3)])
        self.assertEqual(world[6]["state"], -1)
        self.assertEqual(world[77]["state"], 2)
        self.assertEqual(world[77]["god"], "星·A")
        self.assertEqual(world[77]["title"], "守望者")
        self.assertIsNone(world[77]["entity"])
        self.assertEqual(world[88]["scales"]["turmoil"], -2)
        self.assertEqual(world[88]["scales"]["cold"], 2)
        gifts = world[88]["blessings"]
        self.assertEqual([(b["id"], b["count"]) for b in gifts], [(27, 5), (86, 1), (125, 1)])
        self.assertEqual(gifts[0]["name"], "Defence Skill")
        self.assertEqual(gifts[2]["name"], "#125")

    def test_same_name_and_replay_copy(self):
        prefix = b"\xff"*20 + encoded("twin") + bytes([4]*9)
        prefix += entity(6, 101, "twin", bytes(range(9)), 251)
        prefix += entity(88, 102, "twin")
        prefix += trn_parse.VCR_MAGIC + entity(6, 103, "twin", bytes([6]*9)) + trn_parse.BCD_HEAD
        world = self.overview(turn(design(6, "twin"), design(88, "twin"), prefix=prefix))
        unit = world[6]["entity"]
        self.assertEqual((unit["uid"], unit["type"], unit["base"]), (101, 251, 250))
        self.assertEqual(unit["paths"]["G"], 7)
        self.assertEqual(unit["paths"]["B"], 8)
        self.assertEqual(world[88]["entity"]["uid"], 102)
        self.assertIsNone(world[88]["entity"]["paths"])
        self.assertIsNone(world[88]["private_paths"])

    def test_owner_blurb_separate_from_current_paths(self):
        prefix = b"\xff"*20 + encoded("神") + bytes([4]*9)
        prefix += entity(88, 10, "神", bytes([3]*9))
        d = self.overview(turn(design(88, "神"), prefix=prefix))[88]
        self.assertEqual(d["private_paths"]["S"], 4)
        self.assertEqual(d["entity"]["paths"]["S"], 3)

    def test_same_turn_priority_and_conflicts(self):
        self.assertEqual(self.overview(turn()), {})
        broken = turn(design(22, "Bad"))
        for filename, raw in {
            "old": turn(design(12, "Old"), number=37),
            "other": turn(design(14, "Other"), game="Away"),
            "bad": broken[:-1] + bytes([broken[-1] ^ 1]),
            "unknown": turn(design(59, "Unknown"), version=640),
            "six": turn(design(6, "Own"), design(67, "Foreign"), design(69, "Extra"), owner=6),
        }.items():
            self.path.with_name(filename+".trn").write_bytes(raw)
        main = turn(design(6, "Observed"), design(67, "Different"), design(88, "Home"))
        world = self.overview(main)
        self.assertEqual(set(world), {6, 67, 69, 88})
        self.assertEqual(world[6]["file"], "six.trn")
        self.assertEqual(world[6]["god"], "Own")
        self.assertTrue(world[67]["conflict"])
        self.assertEqual(world[69]["god"], "Extra")
        self.assertEqual(self.overview(main[:-1]+bytes([main[-1]^1])), {})
        self.assertEqual(set(self.overview(turn())), {6, 67, 69})

    def test_ambiguous_body_keeps_design(self):
        bodies = entity(6, 100, "a") + entity(6, 101, "a")
        d = self.overview(turn(design(6, "a", values=(41,)), prefix=bodies))[6]
        self.assertTrue(d["ambiguous"])
        self.assertIsNone(d["entity"])
        self.assertEqual(d["blessings"][0]["name"], "Hard Skin")

    def test_no_map_or_battle_needed_for_foreign_designs(self):
        raw = turn(design(6, "Other"), design(88, "Home"))
        self.path.write_bytes(raw)
        self.path.with_name("second.trn").write_bytes(turn(design(70, "Far"), owner=70))
        snapshot = inspection.inspect(self.path)
        self.assertEqual(snapshot["planes"], [])
        self.assertEqual(snapshot["participants"], [6, 70, 88])
        self.assertEqual(snapshot["designs"][70]["god"], "Far")
        self.assertEqual(self.path.read_bytes(), raw)
