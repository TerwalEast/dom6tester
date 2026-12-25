"""Small game-format fixtures for solo pretenders and neutral garrisons."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena import battle_costs, battlelog, combat_journal, research, savecrc, trn_parse
from dom6arena.arena import army_writer, battle_reports, builder, commander_io, independent
from dom6arena.jobs import recapture, trial


def slot(uid, nation, kind):
    row = bytearray(trn_parse.TRN_STRIDE)
    struct.pack_into("<I", row, 0, uid)
    struct.pack_into("<iHHHH", row, 28, -1, kind, 12, 3, 3)
    struct.pack_into("<H", row, 64, nation)
    return bytes(row)


def turn(view, defender=0, seed=415):
    head = research.TURN_MAGIC + struct.pack("<4x5I8x", 641, 3, 1, 123, view)
    if view not in (61, defender):
        return savecrc.fix(head + b"testO" + bytes(18))
    vcr = trn_parse.VCR_MAGIC + struct.pack("<8I", 4, 3, defender, 61, 0, seed, 0, 0)
    # The extra candidate is outside the packed vector, just like unaligned
    # bytes elsewhere in a real replay. The last slot is cleared, not a unit.
    vector = trn_parse.REPLAY_ARMY + slot(1, 61, 43) + slot(2, defender, 44) + slot(3, 0, 0)
    commanders = b"".join(commander_io.com_record(uid, name, uid, [], bytes(commander_io.COM_TAIL))
                          for uid, name in ((1, "ARCHON"), (2, "Guard")))
    bcd = trn_parse.BCD_HEAD + b"".join(bytes([side, kind, 0, 1]) + bytes(4)
                                       for side, kind in ((0, 43), (1, 43), (2, 44)))
    end = research.VECTOR_END
    return savecrc.fix(head + b"testO" + vcr + slot(768, 0, 2) + vector + end + commanders
                       + end * 2 + bcd + b"\xff," + bytes(10))


HOST = """61 vs 0 in lnr 3 (castlemode 2)
  createvcr to61 lnr3 (own 0/0) def0 att61 cstlmode2 seed415
battle winner 61, afterbatticks 100
"""


class IndependentArenaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.save = Path(temp.name)
        (self.save / "national.trn").write_bytes(turn(61))
        (self.save / "reserve.trn").write_bytes(turn(50))

    def result(self, log=HOST, roster=None):
        return trial.read_result(self.save, log, 61, 0, 3, {1}, 1,
                                 independents={2: 44} if roster is None else roster)

    def test_muster_preserves_identity_guard_slots_and_total_across_two_leaders(self):
        group = dict(row="G061.02", index=1, id=541, count=2, troops=[
            dict(line=0, id=541, count=3), dict(line=2, id=541, count=5)])
        pick = dict(kind="scout", province=3, nation=0, formation=dict(
            version=1, base="G061.02", extra="none", groups=[group]))
        units = independent.members(pick)
        self.assertEqual([u.kind for u in units], [541] * 10)
        self.assertEqual([(i, u.name, u.gear) for i, u in enumerate(units) if u.leader is None],
                         [(0, "Villvacke", (42, 233, 316)), (6, "Villvacke", (42, 233, 316))])
        self.assertEqual([(u.leader, u.slot) for u in units if u.leader is not None],
                         [(0, 0)] * 2 + [(0, 1)] * 3 + [(6, 0)] + [(6, 1)] * 2)
        for changed in (dict(count=11), dict(count=-1), dict(id=0), dict(id=518)):
            group["troops"][0] = {**dict(line=0, id=541, count=3), **changed}
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                independent.members(pick)

    def test_neutral_view_checked_against_log_and_exact_roster(self):
        row = self.result()
        self.assertEqual(row["winner"], 61)
        self.assertEqual(row["sides"][0]["starting_units"], 1)
        self.assertEqual(row["sides"][0]["lost_commanders"], 1)
        row.update(player=61, enemy=0, turn=3)
        self.assertEqual(recapture.check_turns(self.save, row, 61, 0), 61)
        row.update(player=0, enemy=61)
        self.assertEqual(recapture.check_turns(self.save, row, 61, 0), 61)
        for wrong in ({}, {3: 44}, {2: 43}, {2: 44, 768: 2}):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "独立势力参战名单"):
                self.result(roster=wrong)

    def test_distinct_counterattack_does_not_replace_original_battle(self):
        other = HOST.replace("61 vs 0", "0 vs 61").replace("def0 att61", "def61 att0").replace("415", "416")
        self.assertEqual(self.result(HOST + other)["seed"], 415)
        for log in (HOST + HOST, HOST.replace("to61", "to50"), HOST.replace("415", "999"),
                    HOST.replace("def0 att61", "def61 att0"), HOST.replace("lnr3", "lnr4")):
            with self.subTest(log=log), self.assertRaises(ValueError):
                self.result(log)
        combat_journal.check_host(other, {"province": 3, "seed": 416}, 0, 61)

    def test_standby_cannot_replace_real_view(self):
        raw = bytearray(turn(61))
        struct.pack_into("<I", raw, 26, 50)
        (self.save / "national.trn").write_bytes(savecrc.fix(raw))
        with self.assertRaisesRegex(ValueError, "缺失"):
            self.result()

    def test_two_real_players_still_need_two_matching_distinct_views(self):
        (self.save / "national.trn").write_bytes(turn(61, 6))
        other = self.save / "other.trn"
        log = HOST.replace("61 vs 0", "61 vs 6").replace("def0", "def6")
        for view in (None, turn(6, 6, 416), turn(61, 6)):
            if view:
                other.write_bytes(view)
            with self.assertRaises(ValueError):
                trial.read_result(self.save, log, 61, 6, 3, {1}, 1)
        other.write_bytes(turn(6, 6))
        self.assertEqual(trial.read_result(self.save, log, 61, 6, 3, {1}, 1)["seed"], 415)
        self.assertEqual(battlelog.player_views(61, 6), {61, 6})

    def test_packed_vector_excludes_unaligned_and_empty_records(self):
        raw = turn(61)
        report, = trn_parse.battle_reports(raw, 3)
        snaps = battle_reports.scan_vcr_snapshots(raw, report["vcr"], report["bcd"], 0)
        self.assertEqual({i: s["type"] for i, s in snaps.items()}, {2: 44})
        self.assertEqual(set(battle_costs.starting_army(raw, report)), {1, 2})

    def test_surplus_slots_are_free_before_hosting(self):
        stride = trn_parse.TRN_STRIDE
        claimed = slot(1, 61, 43)
        raw = bytearray(claimed + slot(2, 0, 0) + slot(3, 0xFFFF, 44))
        for off in (stride, stride * 2):
            struct.pack_into("<i", raw, off + 66, -1)
        cleared = army_writer.clear_independents(raw, 0, stride, 3, {61, 50})
        self.assertEqual(cleared, [stride, stride * 2])
        self.assertEqual(raw[:stride], claimed)
        for uid, off in enumerate(cleared, 2):
            self.assertEqual(struct.unpack_from("<I", raw, off)[0], uid)
            self.assertEqual(struct.unpack_from("<4H", raw, off + 32), (0, 0, 0xFFFF, 0xFFFF))
            self.assertEqual(struct.unpack_from("<Hi", raw, off + 64), (0xFFFF, 0))

    def test_live_no_one_cannot_pass_roster_validation(self):
        raw = bytearray(turn(61))
        struct.pack_into("<i", raw, raw.index(slot(3, 0, 0)) + 66, -1)
        (self.save / "national.trn").write_bytes(savecrc.fix(raw))
        with self.assertRaisesRegex(ValueError, "no one"):
            self.result()

    def test_custom_pretender_uses_orders_then_original_turn(self):
        name = "STAR IN THE NIGHT"
        tail = bytearray(commander_io.COM_TAIL)
        tail[130:135] = bytes([6, 0, 0, 3, 8])
        struct.pack_into("<5h", tail, 112, -1, -1, -1, -1, -1)
        raw = commander_io.com_record(42, name, 123, [], tail)
        struct.pack_into("<h", tail, 112, 0)
        orders = commander_io.com_record(42, name, 123, [], tail)
        self.assertIsNone(commander_io.source_com(orders, raw, 123, god_name="OTHER"))
        self.assertIsNone(commander_io.source_com(orders, raw, 124, god_name=name))
        com = commander_io.source_com(orders, raw, 123, god_name=name)
        self.assertTrue(com["from_orders"])
        self.assertEqual(com["tail"], bytes(tail))
        fallback = commander_io.source_com(None, raw, 123, god_name=name)
        self.assertEqual(struct.unpack_from("<h", fallback["tail"], 112)[0], -1)

    def test_setup_victory_stops_after_one_attempt(self):
        cfg = {"player": {"nation": 61}, "enemy": {"nation": 0}}
        result = {"game": "trial", "mods": []}
        with patch.object(builder.turn_picks, "apply_side_picks"), patch.object(builder.config, "save_dir"), \
                patch.object(builder, "build", return_value=result) as build, \
                patch.object(builder.runner, "host_turn", return_value=("Game Victory: 61\nhostack 3", False)), \
                redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, "Game Victory: 61"):
            builder.prepare(cfg)
        build.assert_called_once()

    def test_real_transient_failure_can_rebuild_with_columns_swapped(self):
        cfg = {"player": {"nation": 0}, "enemy": {"nation": 61}}
        result = dict(game="trial", mods=[], patch=Mock(), player_nation=61, enemy_nation=0,
                      player_province=3, enemy_province=4, personal={42: ("player", 43, {}, True)},
                      tracked={"player": {"god": 42}, "enemy": {}})
        progress = []
        with patch.object(builder.turn_picks, "apply_side_picks"), patch.object(builder.config, "save_dir"), \
                patch.object(builder, "build", return_value=result) as build, \
                patch.object(builder.runner, "host_turn", side_effect=[("getarray: bad fsize\nhostack 2", False),
                                                                       ("hostack 1", False)]), \
                redirect_stdout(StringIO()):
            prepared = builder.prepare(cfg, progress=progress.append)
        self.assertEqual(build.call_count, 2)
        self.assertIn("hostack 2", " ".join(progress))
        self.assertEqual(build.call_args.args[0]["player"]["nation"], 61)
        self.assertEqual((prepared["player_nation"], prepared["player_province"]), (0, 4))
        self.assertEqual(prepared["personal"][42][0], "enemy")
        self.assertEqual(prepared["tracked"]["enemy"]["god"], 42)
