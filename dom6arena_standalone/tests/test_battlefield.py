"""Battlefield-only dominion and scales. No game installation required."""
import struct
import tempfile
import unittest
from pathlib import Path

from dom6arena.jobs import inspection
from dom6arena import battlefield, desktop_map, savecrc, scenario, trn_parse


def province(number=5, owner=88, strength=2, name=b"MA Atlantis", original=b"Old Flood"):
    names = bytes(x ^ 79 for x in name + b"\0" + original + b"\0")
    body = bytearray(120)
    struct.pack_into("<HHH", body, 34, owner, owner, owner)
    struct.pack_into("<B6bHB", body, 44, 12, -1, 2, 1, -3, 0, -2, 59, strength)
    body[54:56] = b"\x63\x01"
    return struct.pack("<I", number) + names + body


def replay(record):
    return trn_parse.VCR_MAGIC.ljust(60, b"\0") + record + trn_parse.BCD_HEAD


class TerrainTests(unittest.TestCase):
    def setUp(self):
        self.xy = struct.pack("<HH", 140, 101)
        self.anchor = desktop_map.TerrainAnchor(self.xy, scenario.MOUNTAINS)

    def record(self, active, extra=0, *, number=5, fort=0, holder=88):
        record = bytearray(province(number))
        struct.pack_into("<H", record, len(record)-120+36, holder)
        record[-120+43] = fort
        return (bytes(record[:-38]) + bytes(extra) + struct.pack("<QQ", active, self.anchor.mask | scenario.NOSTART)
                + self.xy + bytes(100))

    def test_fort_types_share_four_map_frames_and_keep_their_own_holder(self):
        frames = {14: (1, 5, 11, 15, 20, 26, 27, 28), 15: (2, 6, 10, 12, 16, 21),
                  16: (3, 7, 9, 13, 17, 22, 24, 29, 30, 31), 17: (4, 8, 14, 18, 19, 23, 25)}
        for frame, kinds in frames.items():
            for kind in kinds:
                with self.subTest(kind=kind):
                    data = self.record(scenario.CAVE, 18, fort=kind, holder=12)
                    record = inspection.land_info(data, [5], {5: self.anchor})["5"]
                    self.assertEqual(record["owner"], 88)
                    self.assertEqual(record["field"]["pd"], 12)
                    fort = record["fort"]
                    self.assertEqual((fort["id"], fort["frame"], fort["owner"]), (kind, frame, 12))
                    self.assertTrue(fort["name"])
        for unknown in (0, 65535):
            record = battlefield.current_land(self.record(0, fort=3, holder=unknown), 5, (), self.anchor)
            self.assertIsNone(record["fort"]["owner"])

    def test_forts_require_visible_current_land_and_a_confirmed_map_position(self):
        past = replay(self.record(0, fort=4))
        current = self.record(0, fort=1)
        self.assertEqual(inspection.land_info(past + current, [5], {5: self.anchor})["5"]["fort"]["id"], 1)
        self.assertNotIn("fort", inspection.land_info(current, [5])["5"])
        for raw in (self.record(0), self.record(0, fort=255),
                    self.record(desktop_map.UNKNOWN | scenario.SEA, fort=2),
                    self.record(desktop_map.CAVE_WALL, fort=3)):
            self.assertNotIn("fort", inspection.land_info(past + raw, [5], {5: self.anchor})["5"])
        self.anchor = desktop_map.TerrainAnchor(self.xy, desktop_map.CAVE_WALL)
        self.assertNotIn("fort", battlefield.current_land(self.record(0, fort=2), 5, (), self.anchor))

    def test_province_79_ignores_false_header_at_a_name_terminator(self):
        # A string terminator followed by three zeroes also looks like ID 79.
        # Both apparent headers are within the coordinate search window.
        false_header = province(79, owner=70, name=b"\x01")
        data = false_header + self.record(scenario.MOUNTAINS, number=79, fort=16)
        record = inspection.land_info(data, [79], {79: self.anchor})["79"]
        self.assertEqual(record["owner"], 88)
        self.assertEqual(record["fort"]["name"], "巨人堡垒")

    def test_replay_and_current_masks_are_separate(self):
        forest = self.record(scenario.FOREST | scenario.MOUNTAINS | scenario.SMALL_PROVINCE, 18)
        farm = self.record(scenario.FARM | scenario.MOUNTAINS, 4)
        raw = replay(forest) + farm
        record = inspection.land_info(raw, [5], {5:self.anchor})["5"]
        self.assertEqual(record["terrain"], "farm+mountains")
        self.assertEqual(battlefield.reported_land(raw, 0, 5, self.anchor)[1], "forest+mountains")
        self.assertIsNone(battlefield.reported_land(raw, 0, 5,
                          desktop_map.TerrainAnchor(self.xy, scenario.SEA))[1])
        self.assertIsNone(battlefield.reported_land(raw, 0, 5,
                          desktop_map.TerrainAnchor(b"abcd", self.anchor.mask))[1])
        with self.assertRaisesRegex(ValueError, "地形"):
            battlefield.at_battle(raw, 0, 5, 88, 88, 70, {}, terrain=self.anchor)

    def test_map_overrides_and_plane_offsets(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "a.d6m"
            text = image.with_suffix(".map")
            image.write_bytes(desktop_map.HEADER.pack(0xDB775, 3, 230, 200, 2)
                              + desktop_map.ANCHOR.pack(140, 101, 0, 0)
                              + desktop_map.ANCHOR.pack(133, 17, scenario.CAVE, 0))
            text.write_text("#terrain 1 8388608\n")
            anchors = desktop_map.terrain_anchors(image, text, 271)
            self.assertEqual(anchors[271], self.anchor)
            self.assertEqual(anchors[272].mask, scenario.CAVE)

    def test_fog_is_neither_plains_nor_a_battlefield(self):
        for mask in (desktop_map.UNKNOWN, desktop_map.UNKNOWN | scenario.SEA):
            raw = self.record(mask)
            record = inspection.land_info(raw, [5], {5: self.anchor})["5"]
            self.assertTrue(record["hidden"])
            self.assertIsNone(record["terrain"])
            self.assertIsNone(record["owner"])
            self.assertIsNone(record["field"])
            self.assertEqual(desktop_map.terrain_types(mask), ["unknown"])
            self.assertIsNone(desktop_map.terrain_key(mask))
            broken_name = raw[:4] + bytes([1 ^ 79]) + raw[5:]
            self.assertTrue(inspection.land_info(broken_name, [5], {5: self.anchor})["5"]["hidden"])
        raw = self.record(0)
        self.assertEqual(inspection.land_info(raw, [5], {5: self.anchor})["5"]["terrain"], "plains")
        with self.assertRaises(ValueError):
            desktop_map.battle_mask("unknown")

    def test_preserve_combinations_and_reject_unrelated_flags(self):
        for key, mask in (("plains", 0), ("plains+freshwater", 8), ("deep", 2052),
                          ("sea+forest", 132), ("deep+highland", 2068),
                          ("farm+mountains", 8388864), ("swamp+cave", 4128)):
            self.assertEqual(desktop_map.battle_mask(key), mask)
            self.assertEqual(desktop_map.terrain_key(mask | scenario.NOSTART), key)
        for key in ("nostart", "wall", "forest+forest", "farm+missing", None):
            with self.assertRaises(ValueError):
                desktop_map.battle_mask(key)


class ConditionsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.save = Path(tmp.name)
        self.world = self.save / "ftherlnd"
        self.turns = [self.save / n for n in ("a.trn", "b.trn")]
        self.prefix = province(number=6, owner=70) + replay(province(strength=7))
        self.raw = self.prefix + province()
        self.world.write_bytes(self.raw)
        for turn in self.turns:
            turn.write_bytes(savecrc.fix(self.raw + b"\0\0"))

    def prepare(self, settings):
        return battlefield.prepare(self.save, 5, 88, 88, 70, settings)

    def test_side_is_independent_of_land_ownership_and_zero_is_explicit(self):
        expected = self.prepare(dict(dominion=-10, cold=0, drain=5))
        self.assertEqual(expected, dict(dominion=-10, turmoil=-1, sloth=2, cold=0,
                                        death=-3, misfortune=0, drain=5, pd=12, poptype=59))
        for file in (self.world, *self.turns):
            raw = file.read_bytes()
            if file != self.world:
                self.assertEqual(savecrc.fix(raw), raw)
                raw = raw[:-2]
            self.assertEqual(raw[:len(self.prefix)], self.prefix)
            body = len(raw) - 120
            self.assertEqual(struct.unpack_from("<3H", raw, body + 34), (88, 88, 70))
            self.assertEqual(raw[body + 44], 12)
            self.assertEqual(raw[body + 53], 10)
            self.assertEqual({i - body for i, (a, b) in enumerate(zip(raw, self.raw)) if a != b},
                             {38, 47, 50, 53})

    def test_neutral_dominion_does_not_reset_scales(self):
        self.assertEqual(self.prepare({"dominion": 0})["cold"], 1)
        raw = self.world.read_bytes()
        self.assertEqual(raw[-120 + 38:-120 + 40], b"\xff\xff")
        self.assertEqual(raw[-120 + 53], 0)
        self.assertEqual(self.prepare({"dominion": 10})["dominion"], 10)

    def test_defence_off_and_population_apply_to_both_views_without_touching_the_roster(self):
        self.prepare({"pd": 0, "poptype": 36})
        for file in (self.world, *self.turns):
            raw = file.read_bytes()
            if file != self.world:
                self.assertEqual(savecrc.fix(raw), raw)
                raw = raw[:-2]
            self.assertEqual({i-len(raw)+120 for i, (old,new) in enumerate(zip(self.raw, raw)) if old != new},
                             {44, 51})
            field = inspection.land_info(raw, [5])["5"]["field"]
            self.assertEqual((field["pd"], field["poptype"]), (0, 36))
        self.assertEqual(self.prepare({"pd": 125})["poptype"], 36)
        self.assertEqual(self.prepare({"poptype": 249})["pd"], 125)

    def test_defence_comes_from_selected_replay_even_when_current_values_differ(self):
        before = bytearray(province())
        before[-120+44] = 6
        before[-120+51] = 52
        raw = province() + replay(before)
        field = battlefield.reported_field(raw, len(province()), 5)
        self.assertEqual((field["pd"], field["poptype"]), (6, 52))
        now = inspection.land_info(raw, [5])["5"]["field"]
        self.assertEqual((now["pd"], now["poptype"]), (12, 59))
        for wrong in ({"pd": 0}, {"poptype": 29}):
            with self.assertRaisesRegex(ValueError, "省防"):
                battlefield.at_battle(raw, len(province()), 5, 88, 88, 70, wrong)

    def test_rejects_bad_province_defence_and_poptype(self):
        for settings in ({"pd": -1}, {"pd": 126}, {"pd": True}, {"pd": "9"}, {"pd": 1.5},
                         {"poptype": 0}, {"poptype": 250}, {"poptype": True}, {"poptype": "36"}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.prepare(settings)
        self.assertEqual(self.world.read_bytes(), self.raw)

    def test_untouched_legacy_save(self):
        files = [self.world, *self.turns]
        before = [f.read_bytes() for f in files]
        self.assertEqual(self.prepare({})["dominion"], 2)
        self.assertEqual(before, [f.read_bytes() for f in files])
        self.world.write_bytes(b"unrecognized")
        self.assertIsNone(self.prepare({}))

    def test_replay_uses_opening_record_not_later_turn(self):
        args = (self.raw, len(province()), 5, 88, 88, 70)
        self.assertEqual(battlefield.at_battle(*args, {"dominion": 7})["dominion"], 7)
        with self.assertRaisesRegex(ValueError, "不符"):
            battlefield.at_battle(*args, {"dominion": 2})
        with self.assertRaisesRegex(ValueError, "不符"):
            battlefield.at_battle(*args, {"cold": 0})

    def test_current_land_and_different_reports_keep_their_own_values(self):
        opening = bytearray(province(owner=70, strength=4))
        opening[-120 + 47] = 5
        second = replay(province(strength=8))
        raw = replay(opening) + second + province()
        current = inspection.land_info(raw, [5])["5"]
        self.assertEqual(current["name"], "MA Atlantis")
        self.assertEqual(current["owner"], 88)
        self.assertEqual(current["field"]["dominion"], 2)
        self.assertEqual(current["field"]["cold"], 1)
        field = battlefield.reported_field(raw, 0, 5)
        self.assertEqual((field["dominion_nation"], field["dominion"], field["cold"]), (70, 4, 5))
        self.assertEqual(battlefield.reported_field(raw, len(replay(opening)), 5)["dominion"], 8)
        self.assertIsNone(battlefield.reported_field(raw, 0, 6))
        self.assertIsNone(battlefield.reported_field(raw, len(raw) - len(province()), 5))

    def test_fog_and_corrupt_records_are_not_neutral_scales(self):
        hidden = bytearray(province())
        hidden[-120:-120 + 54] = bytes(54)
        self.assertIsNone(battlefield.current_land(hidden, 5, ())["field"])
        struct.pack_into("<H", hidden, len(hidden) - 120 + 38, 65535)
        actual = battlefield.current_land(hidden, 5, ())["field"]
        self.assertEqual(actual, dict.fromkeys(["dominion", *battlefield.SCALES], 0))
        hidden[-120 + 45] = 7
        self.assertIsNone(battlefield.reported_field(replay(hidden), 0, 5))

    def test_third_country_dominion_is_not_assigned_to_either_army(self):
        settings = dict(dominion=4, dominion_nation=6, cold=-3)
        result = self.prepare(settings)
        self.assertEqual(result["dominion_nation"], 6)
        for path in (self.world, *self.turns):
            raw = path.read_bytes()
            if path != self.world:
                raw = raw[:-2]
            record = raw[len(self.prefix):]
            self.assertEqual(battlefield.at_battle(replay(record), 0, 5, 88, 88, 70, settings), result)
            with self.assertRaisesRegex(ValueError, "不符"):
                battlefield.at_battle(replay(record), 0, 5, 88, 88, 70, {"dominion": 4})
        self.assertNotIn("dominion_nation", self.prepare({"dominion": -4}))

    def test_refuses_ambiguous_or_missing_land_before_any_write(self):
        for bad in (province(owner=70), province() * 2, province(original=b"Elsewhere"),
                    replay(province()), province()[:60]):
            with self.subTest(length=len(bad)):
                self.turns[1].write_bytes(bad)
                with self.assertRaises(ValueError):
                    self.prepare({"death": -5})
                self.assertEqual(self.world.read_bytes(), self.raw)
                self.assertEqual(self.turns[0].read_bytes(), savecrc.fix(self.raw + b"\0\0"))

    def test_rejects_invalid_values(self):
        for settings in (None, [], {"unknown": 1}, {"cold": -6}, {"sloth": 6},
                         {"dominion": 11}, {"dominion": -11}, {"death": 1.5},
                         {"cold": True}, {"drain": "3"}, {"misfortune": None},
                         {"dominion_nation": 6}, {"dominion_nation": 6, "dominion": 0},
                         {"dominion_nation": 6, "dominion": -2}, {"dominion_nation": 88, "dominion": 2},
                         {"dominion_nation": 65535, "dominion": 2}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.prepare(settings)
        self.assertEqual(self.world.read_bytes(), self.raw)
