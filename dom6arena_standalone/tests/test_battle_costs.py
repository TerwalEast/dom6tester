"""End-of-turn accounting, including single battles with no selected key units."""
import gzip
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import battle_costs as costs, battle_details, research, savecrc, trn_parse
from dom6arena.arena import commander_io
from dom6arena.jobs import trial


def mage(fire=0, items=(), blood=0, *, name="Ada", nation=88, province=3, hp=10):
    tail = bytearray(commander_io.COM_TAIL)
    for index, item in enumerate(items):
        struct.pack_into("<H", tail, 2 * index, item)
    tail[commander_io.T_GEMS] = fire
    tail[commander_io.T_GEMS + 8] = blood
    return costs.Unit(nation, 43, province, hp, name, bytes(tail))


def troop(province=3):
    return costs.Unit(88, 44, province, 10)


def tables(army):
    raw = bytearray()
    commanders = bytearray()
    for uid, unit in army.items():
        row = bytearray(trn_parse.TRN_STRIDE)
        struct.pack_into("<I", row, 0, uid)
        struct.pack_into("<iHhhH", row, 28, -1 if unit.commander else 77, unit.kind,
                         unit.hp, unit.location, 3)
        struct.pack_into("<H", row, 64, unit.nation)
        raw.extend(row)
        if unit.commander:
            commanders.extend(struct.pack("<I", uid))
            commanders.extend(bytes(b ^ 79 for b in unit.name.encode() + b"\0"))
            commanders.extend(struct.pack("<I", uid) + b"\xff" * 20 + unit.tail)
    return bytes(raw + research.VECTOR_END + commanders + research.VECTOR_END + bytes(4) + b"\x02\x31")


def replay(seed, army, end, province=3):
    # BCD command/regular tallies are independent of the national table.
    head = trn_parse.VCR_MAGIC + struct.pack("<8I", 4, province, 6, 88, 0, seed, 0, 0)
    stats = bytearray()
    for side, roster in enumerate((army, end)):
        for kind in (43, 44):
            count = sum(u.kind == kind for u in roster.values())
            if count:
                stats.extend(bytes([side, kind, count if kind == 44 else 0,
                                    count if kind == 43 else 0]) + bytes(4))
    return (head + b"\x02\x01" + b"\xff" * 6 + tables(army)
            + trn_parse.BCD_HEAD + bytes(stats) + b"\xff," + bytes(8))


def turn(post, *battles, nation=88):
    head = research.TURN_MAGIC + struct.pack("<4x5I8x", 641, 30, 1, 123, nation)
    return savecrc.fix(head + b"testO\x86\x22" + research.VECTOR_END + tables(post)
                       + b"".join(battles) + bytes(2))


def read(raw):
    return [b["sides"][88] for b in costs.turn_costs([(None, raw, research.file_nation(raw))])]


class BattleCosts(unittest.TestCase):
    @patch("dom6arena.recruitment_cost.gold_price",
           side_effect=lambda kind, commander: (100 if commander else 10, "test"))
    def test_single_battle_accounts_for_retreats_without_a_second_snapshot(self, price):
        start = {1: mage(6, [13]), 2: mage(4, [13, 13], 2), 3: troop(), 4: troop(), 5: troop()}
        finish = {1: mage(2, [13, 13], province=7), 3: troop(province=7)}
        report = replay(100, start, {i: start[i] for i in [1, 2, 3, 4]})
        result, = read(turn(finish, report))
        self.assertEqual(result["spent"], {"F": 4})
        self.assertEqual(result["fallen"], {"F": 4, "B": 2})
        self.assertEqual(result["gems"], {"F": 8, "B": 2})
        self.assertEqual(result["additional"], 2)
        self.assertEqual(result["gold"], 120)
        self.assertEqual(result["incomplete"], [])
        self.assertEqual(result["retreat_ids"], [])  # no host log to prove the cause
        mage_row, soldier_row = sorted(result["rows"], key=lambda r: r["type"])
        self.assertEqual(mage_row["lost_ids"], [2])
        self.assertEqual(soldier_row["lost_ids"], [4, 5])
        self.assertEqual(soldier_row["escaped_ids"], [3])
        self.assertEqual(soldier_row["battle_lost"], 1)
        self.assertEqual(soldier_row["additional"], 1)
        item, = result["items"]
        self.assertEqual((item["dropped"], item["recovered"], item["lost"]), (2, 1, 1))

    def test_killed_on_field_not_counted_twice_and_enemy_loot_is_not_recovery(self):
        start = {1: mage(5, [12]), 2: mage(0, [12])}
        after = {2: mage(0, [12]), 3: mage(0, [12], nation=6)}
        side, = read(turn(after, replay(10, start, {2: start[2]})))
        self.assertEqual(side["additional"], 0)
        self.assertEqual(side["gems"], {"F": 5})
        self.assertEqual(side["items"][0]["lost"], 1)
        self.assertEqual(side["items"][0]["recovered"], 0)

    def test_same_uid_next_battle_is_the_boundary_even_in_another_province(self):
        first = {100: mage(6, [12])}
        second = {100: mage(4, [12], province=7)}
        first_battle = replay(10, first, first)
        second_battle = replay(11, second, second, 7)
        one, two = read(turn({100: mage(1, [12], province=7)}, first_battle, second_battle))
        self.assertEqual([one["spent"], two["spent"]], [{"F": 2}, {"F": 3}])
        self.assertEqual(one["commanders"][0]["state"], "next")
        one, two = read(turn({}, first_battle, second_battle))
        self.assertEqual(one["items"], [])
        self.assertEqual(one["additional"], 0)
        self.assertEqual(two["fallen"], {"F": 4})
        self.assertEqual(two["items"][0]["lost"], 1)
        self.assertEqual(two["additional"], 1)

    def test_intermediate_broken_replay_prevents_false_attribution(self):
        start = {1: mage(6)}
        broken = replay(11, start, start).replace(b"\x02\x01" + b"\xff" * 6, bytes(8))
        initial, middle, final = read(turn({1: mage(1)}, replay(10, start, start),
                                           broken, replay(12, {1: mage(3)}, start)))
        self.assertEqual(initial["spent"], {})
        self.assertIn("no_post", initial["incomplete"])
        self.assertIn("alignment", middle["incomplete"])
        self.assertEqual(final["spent"], {"F": 2})

    def test_observer_view_is_incomplete_and_own_copy_wins(self):
        start = {1: mage(4), 2: mage(5)}
        rep = replay(10, start, {2: start[2]})
        foreign = turn({}, rep, nation=6)
        observed, = read(foreign)
        self.assertEqual(observed["gems"], {})
        self.assertIn("no_post", observed["incomplete"])
        self.assertEqual(observed["additional"], 0)
        own = turn({2: mage(2)}, rep)
        for views in [[(None, foreign, 6), (None, own, 88)], [(None, own, 88), (None, foreign, 6)]]:
            battle, = costs.turn_costs(views)
            self.assertEqual(battle["sides"][88]["gems"], {"F": 7})

    def test_no_inference_from_a_bad_checksum_or_a_reused_id(self):
        start = {1: mage(5)}
        battle = replay(12, start, start)
        bad = bytearray(turn({}, battle))
        bad[-1] ^= 1
        for raw in (bytes(bad), turn({1: mage(0, name="Bea")}, battle)):
            side, = read(raw)
            self.assertEqual(side["gems"], {})
            self.assertEqual(side["additional"], 0)
            self.assertEqual(side["unresolved"], 1)

    def test_invalid_equipment_slot_keeps_known_gem_balance(self):
        start = {1: mage(5, [23])}
        finish = {1: mage(2, [65513])}
        side, = read(turn(finish, replay(2, start, start)))
        self.assertEqual(side["gems"], {"F": 3})
        self.assertEqual(side["incomplete"], ["gear"])
        self.assertEqual(side["items"][0]["pending"], 1)
        self.assertEqual(side["items"][0]["lost"], 0)

    def test_foreign_group_wiped_but_item_could_be_recovered_by_unseen_survivor(self):
        start = {1: mage(5, [23]), 2: costs.Unit(88, 45, 3, 10, "Bea", mage().tail)}
        side, = read(turn({}, replay(2, start, {2: start[2]}), nation=6))
        self.assertEqual(side["fallen"], {"F": 5})
        self.assertEqual(side["items"][0]["pending"], 1)
        self.assertEqual(side["items"][0]["holders"], [1])

    def test_loadout_transfers_and_recovery_are_scoped_to_the_same_battle(self):
        first = {1: mage(4, [23]), 2: mage(2)}
        second = {2: mage(2, [23])}
        one, two = read(turn({}, replay(1, first, second), replay(2, second, {})))
        self.assertEqual(one["items"][0]["recipients"], [2])
        self.assertEqual(one["items"][0]["lost"], 0)
        self.assertEqual(two["items"][0]["lost"], 1)
        self.assertEqual(one["fallen"], {"F": 4})
        self.assertEqual(two["fallen"], {"F": 2})

    def test_dead_god_slot_and_unpriced_death(self):
        start = {1: mage(4)}
        with patch("dom6arena.recruitment_cost.gold_price", return_value=(None, None)):
            side, = read(turn({1: mage(4, hp=-1, province=-7)}, replay(1, start, start)))
        self.assertEqual(side["fallen"], {"F": 4})
        self.assertEqual(side["unpriced"], 1)
        self.assertEqual(side["gold"], 0)

    def test_retreat_evidence_matches_soldier_id_and_excludes_disease(self):
        lines = ["battle winner 6", "flee: unit Foo (unr 10, hp 4, lnr -10), smart 0, lnr 3, dest 4",
                 "expirebattleenches Foo (unr 10, hp -995, lnr 3)",
                 "flee: unit Foo (unr 12, hp 4, lnr -10), smart 0, lnr 3, dest 2",
                 "expirebattleenches Foo (unr 11, hp -1, lnr 3)",
                 "Foo (unr 12, hp 0, lnr 3) died from disease"]
        people = [(dict(name="Foo", uid=i, type="Foo", type_id=44, nation=88, commander=False,
                        starting=True), None) for i in range(10, 13)]
        with patch.object(battle_details, "starting_roster", return_value=people), \
                patch.object(battle_details, "battle_block", return_value=(lines, 1)):
            analysis = battle_details.analyze(b"", {}, "", 3)
        self.assertEqual(costs.retreat_deaths(analysis), {10})

    def test_trial_even_without_any_key_unit_selection(self):
        opening = {1: mage(4, [12]), 2: troop()}
        battle = replay(2, opening, opening)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(trial.battlelog, "outcome", return_value=6), \
                patch.object(battle_details, "battle_block", return_value=([], 1)):
            save = Path(folder)
            for nation in (6, 88):
                (save / f"{nation}.trn").write_bytes(turn({}, battle, nation=nation))
            dest = save / "details.gz"
            result = trial.read_result(save, "", 88, 6, 3, {1, 2}, 1, dest)
            with gzip.open(dest, "rt") as stream:
                details = json.load(stream)
            side = result["sides"][88]
            self.assertEqual((side["lost_units"], side["lost_commanders"]), (2, 1))
            self.assertEqual(details["costs"]["88"]["fallen"], {"F": 4})
            self.assertEqual(details["costs"]["88"]["gold"], side["gold_loss"])
            self.assertEqual(details["costs"]["88"]["items"][0]["lost"], 1)
            self.assertNotIn("tracking", result)
