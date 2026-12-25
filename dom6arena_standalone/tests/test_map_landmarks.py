"""Synthetic province and site records. No installation or save required."""
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena import desktop_map, map_landmarks, trn_parse
from dom6arena.jobs import inspection


def land(num, name, original, site=0, *, owner=0, mask=desktop_map.UNKNOWN,
         slot=0, points=0, claimant=0, extra=0):
    names = (name + "\0" + original + "\0").encode("utf-8")
    body = bytearray(82 + extra)
    struct.pack_into("<H", body, 2 * slot, site)
    struct.pack_into("<HH", body, 34, owner, owner)
    body[54:56] = b"\x63\x01"
    body[-8] = points
    tail = bytearray(240)
    struct.pack_into("<QQHH", tail, 0, mask, 0, num, 20)
    struct.pack_into("<H", tail, 183, claimant)
    return struct.pack("<I", num) + bytes(b ^ 79 for b in names) + body + tail


def read(raw, ids, participants=(61, 77, 75)):
    anchors = {n: desktop_map.TerrainAnchor(struct.pack("<HH", n, 20), 0) for n in ids}
    locations = {}
    provinces = inspection.land_info(raw, ids, anchors, locations=locations)
    map_landmarks.attach(provinces, locations, participants)
    return provinces


class LandmarkTests(unittest.TestCase):
    def test_hidden_capital_and_throne_preserve_fog_and_have_no_garrison(self):
        data = land(143, "MA Marignon", "Range of Light", 13, owner=61)
        data += land(118, "Jankeep", "Jankeep", 1339, owner=75, points=1)
        places = read(data, [143, 118])
        self.assertEqual(places["143"]["capital"],
                         dict(name="MA Marignon", nation=61, original="Range of Light"))
        self.assertEqual(places["118"]["throne"], dict(id=1339, level=1,
                         name="The Throne of Storms", claimant=0))
        self.assertNotIn("throne", places["143"])
        self.assertNotIn("capital", places["118"])
        for record in places.values():
            self.assertTrue(record["hidden"])
            for key in ("name", "terrain", "field", "owner", "fort", "army", "sites"):
                self.assertIsNone(record.get(key))

    def test_claim_and_control_are_independent_and_isolated_between_turns(self):
        data = land(12, "Bay", "Bay", 1364, slot=11, owner=77, mask=0,
                    points=0x82, claimant=75, extra=23)
        p = read(data, [12])["12"]
        self.assertEqual(p["owner"], 77)
        self.assertEqual(p["sites"], [1364])
        self.assertEqual(p["throne"], dict(id=1364, name="The Silver Throne", level=2, claimant=75))
        other = read(land(12, "Bay", "Bay", 1364, owner=75, mask=0, points=2), [12])
        self.assertEqual(other["12"]["throne"]["claimant"], 0)
        self.assertEqual(p["throne"]["claimant"], 75)
        for points, claimant in ((2, 900), (3, 75), (0, 0)):
            unknown = read(land(12, "Bay", "Bay", 1364, points=points, claimant=claimant), [12])
            self.assertNotIn("claimant", unknown["12"]["throne"])

    def test_missing_catalogue_uses_known_numbers_and_victory_points(self):
        map_landmarks.thrones.cache_clear()
        self.addCleanup(map_landmarks.thrones.cache_clear)
        with patch.object(map_landmarks.game_snapshot, "document", return_value=None), \
             patch.object(map_landmarks, "CATALOGUE", Path("missing-thrones.csv")):
            p = read(land(12, "Bay", "Bay", 1364, points=2), [12])["12"]
        self.assertEqual(p["throne"], dict(id=1364, level=2, claimant=0))

    def test_capital_can_change_hands_and_has_to_match_one_participant(self):
        data = (land(28, "MA Phaeacia", "Bergamum", owner=75, mask=0)
                + land(44, "MA Pangaea", "Elsewhere")
                + land(55, "MA Marignon", "MA Marignon")
                + land(221, "Old Village", "Village"))
        places = read(data, [28, 44, 55, 221])
        self.assertEqual(places["28"]["owner"], 75)
        self.assertEqual(places["28"]["capital"]["nation"], 77)
        for num in ("44", "55", "221"):
            self.assertNotIn("capital", places[num])
        ambiguous = read(data + land(100, "Phaeacia", "Bay"), [28, 100])
        self.assertFalse(any("capital" in p for p in ambiguous.values()))

    def test_current_record_excludes_replay_false_header_and_unmatched_coordinates(self):
        past = trn_parse.VCR_MAGIC.ljust(60, b"\0") + land(79, "Past", "Old", 1348) + trn_parse.BCD_HEAD
        false = land(79, "\x01", "Invalid", 1332)
        data = past + false + land(79, "MA Marignon", "High Moor", 13)
        p = read(data, [79])["79"]
        self.assertNotIn("throne", p)
        self.assertEqual(p["capital"]["nation"], 61)
        wrong = land(80, "MA Marignon", "Other", 1332).replace(struct.pack("<HH", 80, 20), bytes(4))
        self.assertFalse(read(wrong, [80]).get("80", {}).get("capital"))
        self.assertNotIn("throne", read(wrong, [80]).get("80", {}))

    def test_site_table_validates_anchors_and_uses_the_installed_names_and_levels(self):
        stride = map_landmarks.SITE_SIZE
        data = bytearray(19 + stride * 205)
        names = {**map_landmarks.SITE_ANCHORS, 200: "Oak Throne", 201: "Silver Throne",
                 202: "Star Throne", 203: "Ordinary Site", 204: "end"}
        for num, name in names.items():
            pos = 19 + num * stride
            data[pos:pos + len(name)] = name.encode()
            struct.pack_into("<H", data, pos + 46, 11 + num % 3)
        table = map_landmarks.throne_table(data)
        self.assertEqual(set(table), {200, 201, 202})
        self.assertEqual(table[200], dict(id=200, level=3, name="Oak Throne"))
        pos = 19 + 203 * stride
        struct.pack_into("<4h6q", data, pos+40, -1, 2, 4, 1, 3, 1, 276, 1, 3, 2)
        site = map_landmarks.site_table(data)[203]
        self.assertEqual(site["effects"], [[3, 1], [276, 1], [3, 2]])
        self.assertEqual(map_landmarks.site_sprite(site), 3003)
        self.assertEqual(map_landmarks.site_sprite(dict(site, look=0)), 3000)
        data[19 + 13 * stride] = 0
        with self.assertRaises(ValueError):
            map_landmarks.throne_table(data)
