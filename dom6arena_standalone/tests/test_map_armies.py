"""Strategic map intelligence, isolated from the multi-view army picker."""
from collections import Counter
import json
import struct
import unittest
from unittest.mock import patch

from dom6arena import inspector_game, map_art, trn_parse
from dom6arena.jobs import inspection


class ObserverTests(unittest.TestCase):
    def test_live_province_and_valid_rider_are_counted_once(self):
        rows, raw = [], bytearray()
        for kind, master, nation, province, hp in [
            (221, -1, 61, 143, 10), (46, -2, 61, 143, 10),
            (3513, 2, 61, 143, 10), (221, -1, 61, 130, 10),
            (221, -1, 61, 143, 0), (221, -1, 88, 143, 10),
            (221, 0, 61, 143, 10), (221, -1024, 61, 143, 10),
        ]:
            start = len(raw)
            raw.extend(bytes(173))
            struct.pack_into("<i", raw, start+85, master)
            rows.append(dict(pos=start, uid=len(rows)+1, hp=hp, nation=nation, type=kind,
                             province=province, origin=143))
        with patch.object(trn_parse, "current_unit_records", return_value=rows):
            armies = inspection.standing_armies(bytes(raw), 61, {130, 143})
        self.assertEqual(armies, {143: {221: 1, 46: 1}, 130: {221: 1}})

    def test_siege_and_away_scout_use_only_observer_intel(self):
        siege = dict(terrain="forest", owner=6, fort=dict(owner=88))
        provinces = {
            "167": dict(siege, forces=[dict(nation=6, count=750)]),
            "189": dict(siege),
            "188": dict(terrain="farm", owner=88, fort=dict(owner=6)),
            "85": dict(terrain="plains", owner=6),
            "202": dict(terrain="cave", owner=6, forces=[dict(nation=6, count=230)]),
            "250": dict(terrain="cave", hidden=True),
            "251": dict(terrain=None),
        }
        own = {167: Counter({209: 1}), 189: Counter({209: 10}),
               188: Counter({209: 129, 1622: 33, 1: 30, 2: 30, 3: 23}), 85: Counter({426: 1})}
        report = trn_parse.ScoutReport([(3110, 130), (3114, 20), (3109, None)], 170,
                                       text="besieging enemy army is about 170 units large.")
        with patch.object(trn_parse, "_intel_index", return_value={167: 1, 85: 2, 250: 3, 251: 4}), \
             patch.object(trn_parse, "scout_report", return_value=report) as reader, \
             patch.object(trn_parse, "scout_intel", return_value={3114: 20, 3110: 130}):
            inspection.map_armies(b"", 88, provinces, own)
        self.assertEqual(reader.call_count, 2)
        for num in ("167", "85"):
            self.assertEqual(provinces[num]["army"],
                             dict(kind="scout", count=170, types=[(3110, 130), (3114, 20)]))
            self.assertEqual(provinces[num]["own_units"], 1)
        self.assertTrue(provinces["167"]["besieged"])
        self.assertNotIn("besieged", provinces["85"])
        self.assertEqual(provinces["189"]["army"], dict(kind="scout", count=None, types=[]))
        self.assertEqual(provinces["189"]["own_units"], 10)
        self.assertEqual(provinces["188"]["army"],
                         dict(kind="own", count=245, types=[(209, 129), (1622, 33)]))
        for num in ("202", "250", "251"):
            self.assertNotIn("army", provinces[num])
            self.assertNotIn("scout_report", provinces[num])

    def test_known_inferred_unmatched_and_separate_sightings(self):
        report = trn_parse.ScoutReport([(3110, 130), (3114, 20), (3109, None),
                                        (478, None), (3111, None)], 170, ("Unknown",),
                                       text="besieging enemy army is about 170 units large. "
                                            "A Elder Cyclops was also seen in the army, it radiated power.")
        data = inspection.scout_summary(report)
        self.assertTrue(data["text"].startswith("The besieging enemy army"))
        self.assertEqual(data["unmatched"], report.unmatched)
        self.assertEqual([u["count"] for u in data["units"]], [130, 20, 8, 6, 5, 1])
        self.assertEqual([u["estimated"] for u in data["units"]], [False, False, True, True, True, False])
        self.assertEqual(data["units"][-1]["name"], "Elder Cyclops")
        self.assertIsNone(report.units[2][1])
        self.assertEqual(report.total, 170)

    def test_headline_and_type_counts_are_not_forced_to_agree(self):
        for total in (40, 80, None):
            report = trn_parse.ScoutReport([(1611, 44), (1610, 34)], total)
            data = inspection.scout_summary(report)
            self.assertEqual(data["total"], total)
            self.assertEqual([r["count"] for r in data["units"]], [44, 34])


class MapUnitArtTests(unittest.TestCase):
    def test_unit_bundle_uses_visible_types_for_one_plane_and_survives_bad_frames(self):
        p = dict(army=dict(types=[(221, 1), (218, 3)]))
        other = dict(army=dict(types=[(17, 32)]))
        info = dict(planes=[dict(first=140, last=149)], provinces={
            "143": p, "144": p, "150": other, "142": dict(other, hidden=True)})
        pack = (b"TCSF" + struct.pack(">H", 1) + bytes(6)
                + struct.pack(">BB6xI", 4, 3, 28) + b"\xff"*4
                + struct.pack(">HHHHH", 0, 3202, 1, 0xf800, 0xf81f))
        w, h, pixels = inspector_game.sprite_rgba(pack, 0, crop=False)
        with patch.object(map_art.game_snapshot, "standing",
                          return_value=[(221, w, h, 142, pixels), (218, 1, 1, 100, bytes(4))]) as poses:
            bundle = map_art.army_bundle(info, 0)
            poses.assert_called_once_with({221, 218})
        end = 4 + struct.unpack_from("<I", bundle)[0]
        self.assertEqual(json.loads(bundle[4:end]), [[221, 4, 3, 142]])
        self.assertEqual(bundle[end:], inspector_game.sprite_rgba(pack, 0, crop=False)[2])
        with patch.object(map_art.game_snapshot, "standing", side_effect=OSError):
            self.assertEqual(map_art.army_bundle(info, 0), struct.pack("<I", 2) + b"[]")
        with self.assertRaises(ValueError):
            map_art.army_bundle(info, -1)
