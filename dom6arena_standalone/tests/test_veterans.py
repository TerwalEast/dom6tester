"""Synthetic 641 unit and commander records, independent of private saves."""
import struct
import unittest

from dom6arena.arena import army_sources, battle_reports
from dom6arena import inspector_game, trn_parse, veterans


def unit(uid=72, kind=209):
    record = bytearray(173)
    flags = (1 << 23) | (1 << 26) | 1
    struct.pack_into("<IQ", record, 0, uid, flags | (1 << 9) | (1 << 11))
    struct.pack_into("<IHHHHH", record, 28, 443, kind, 12, 3, 14, 279)
    struct.pack_into("<H", record, 64, 88)
    record[75] = 6
    struct.pack_into("<i", record, 81, -1)
    return record


class PersonalState(unittest.TestCase):
    def test_map_bounds_cannot_reorder_another_campaign(self):
        # The first occurrence of uid 195 has an impossible province for
        # this view. It must not affect the insertion order of the real one.
        false = unit(uid=195)
        struct.pack_into("<HH", false, 36, 233, 188)
        a, b = unit(uid=19), unit(uid=195)
        for r in (a, b):
            struct.pack_into("<H", r, 38, 3)
        small = b"test" + bytes(false + a + b) + b"end"
        large = b"view" + small[4:]
        self.addCleanup(trn_parse.set_map_provinces, [])
        trn_parse.set_map_provinces([450], source_limits={small: 10, large: 450})
        def rows(data):
            return [r["uid"] for r in trn_parse.unit_records(data) if r["nation"] == 88]
        self.assertEqual(rows(small), [19, 195])
        self.assertEqual(rows(large), [195, 19])

    def test_turn_prefix_and_replay_match(self):
        raw = unit()
        rows = [dict(pos=0, type=209, uid=72, hp=12)]
        spec, = army_sources.army_unitspecs(b"view" + raw, rows)
        replay = battle_reports.scan_vcr_snapshots(b"header" + raw, 6, 179, 88)
        self.assertEqual(spec["veteran"], replay[72]["veteran"])
        self.assertEqual(spec["veteran"], dict(xp=279, hp=12, loss=6, conditions=1 | 1 << 23 | 1 << 26))
        self.assertEqual(replay[72]["squad"], 443)
        self.assertFalse(battle_reports.scan_vcr_snapshots(raw, 0, 173, 6))

    def test_only_state_moves_and_commander_script_survives(self):
        state = veterans.read(unit(), 0)
        buf = bytearray(b"\x17" * 380)
        before = bytes(buf)
        patch = veterans.prepare(state, veterans.options({}), (4, 188))
        veterans.apply(buf, 0, patch, 182)
        touched = {*range(4, 12), 34, 35, 40, 41, 75, *range(304, 308)}
        self.assertTrue(all(a == b for i, (a, b) in enumerate(zip(before, buf)) if i not in touched))
        self.assertEqual(veterans.read(buf, 0), state)
        self.assertEqual(veterans.ability(buf[182:]), (4, 188))
        card = veterans.describe(state, {"tail": buf[182:]})
        self.assertEqual(card["wounds"], ["疾病", "胸伤", "不愈之伤"])
        self.assertEqual(card["hero"]["name"], "Iron Will")
        self.assertIsNone(veterans.describe(None, None))

    def test_independent_controls_and_unknowns(self):
        src = veterans.read(unit(), 0)
        patch = veterans.prepare(src, veterans.options({"health": False}), (10, 100))
        self.assertEqual(patch, dict(xp=279, conditions=0, hp=None, loss=0, hero=(10, 100)))
        patch = veterans.prepare(src, veterans.options({"hero": False, "xp": False}), (10, 100))
        self.assertEqual((patch["xp"], patch["loss"], patch["hero"]), (0, 6, (0, 0)))
        empty = veterans.prepare(None, veterans.options({}), (10, 100))
        self.assertEqual(empty["hero"], (0, 0))
        self.assertIsNone(empty["hp"])
        for invalid in (True, {"xp": "false"}, {"unknown": False}, {"health": 1}):
            with self.assertRaises(ValueError):
                veterans.options(invalid)

    def test_healthy_record_ignores_loss_byte(self):
        raw = unit()
        raw[4] &= 254
        self.assertEqual(veterans.read(raw, 0)["loss"], 0)

    def test_hero_table_anchors(self):
        text = b"".join(name.encode() + b"\0description\0" for name in inspector_game.HERO_LABELS)
        text += b"Unknown Ability %d\0"
        self.assertEqual(inspector_game.hero_labels(text)["9"], "Heroic Precision")
        self.assertEqual(inspector_game.hero_labels(text)["10"], "Heroic Endurance")
        self.assertEqual(inspector_game.hero_labels(text.replace(b"Tough Skin", b"Changed")), {})
        self.assertEqual(inspector_game.hero_labels(b"short"), {})
