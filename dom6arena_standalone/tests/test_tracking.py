"""Source selection, uid allocation and battle evidence without the game executable."""
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena.arena import army_writer, commander_io, god_records
from dom6arena import battle_details as details, roster, tracking


class TrackingTests(unittest.TestCase):
    def test_overlaps_and_side_local_indices_do_not_change_deployment(self):
        identities = [(10, 12), (10, 40), (20, None)]
        key = roster.fingerprint(identities)
        pick = dict(province=188, selection=dict(key=key, ids=[1]))
        def group(side, name, ids):
            return dict(side=side, name=name, sources=[dict(province=188, key=key, ids=ids)])
        req = dict(player=dict(picks=[pick]), enemy=dict(picks=[pick]), tracks=[
            group("player", "A", [0, 1]), group("player", "B", [1, 2]), group("enemy", "A", [1])])
        marked = tracking.marked(req)
        self.assertEqual(marked["enemy", 188]["ids"], [1])
        annotated = dict(pick, _track=marked["player", 188])
        self.assertEqual(roster.selected(annotated, identities), [1])
        self.assertEqual(roster.tracking_refs(annotated, identities), {i: (188, i) for i in range(3)})
        with self.assertRaises(ValueError):
            roster.tracking_refs(annotated, list(reversed(identities)))
        for bad in [[], [True], [-1], [0, 0]]:
            req["tracks"] = [group("player", "A", bad)]
            with self.assertRaises(ValueError):
                tracking.marked(req)

    def test_same_name_different_nations_and_recycled_commander(self):
        def member(uid, nation):
            return dict(name="Shan the Sage", uid=uid, type="Sage", type_id=7,
                        nation=nation, commander=True, starting=True), dict(comid=uid+70, name="Shan")
        lines = [
            "Saving checksum 2 (2342) (batround 5, ticks 24)",
            "===== Shan the Sage cast spell (spellscast 0, ideal 1)",
            "castspell: cnr5 spl1264 (Communion Slave) vis0",
            "castspell: cnr6 spl1263 (Communion Master) vis0",
            "Shan the Sage (lvl 1) got 3 fat -> 95",
            "expirebattleenches Shan the Sage (unr 10, hp -1, lnr 3)",
            "castspell: cnr5 spl661 (Rain) vis0",
            "battle winner 88",
        ]
        targets = {str(i):dict(uid=i, cnr=i-5, type=7, nation=i) for i in [10, 11]}
        with patch.object(details, "starting_roster", return_value=[member(10, 10), member(11, 11)]), \
                patch.object(details, "battle_block", return_value=(lines, 1)):
            result = details.analyze(b"", {}, "", 3, targets=targets)
        a, b = result["participants"]
        self.assertEqual(a["casts"], [[1264, 5]])
        self.assertEqual(b["casts"], [[1263, 5]])
        self.assertEqual(result["unlinked_casts"], 1)
        self.assertNotIn("fatigue", a)
        self.assertNotIn("fatigue", b)
        self.assertEqual(a["death"]["cause"], "unknown")
        self.assertFalse(a["death"]["after"])
        self.assertIsNone(b["death"])

    def test_fatigue_is_context_and_an_after_battle_loss_is_separate(self):
        people = [(dict(name=s, uid=i, type=s, type_id=43, nation=88, commander=True,
                        starting=True), None) for i, s in enumerate(["Ada", "Bea"], 1)]
        lines = ["expirebattleenches Ada (unr 1, hp -1, lnr 3)",
                 "Ada (lvl 1) got 8 fat -> 201", "battle winner 6",
                 "flee: Bea marked for killing", "expirebattleenches Bea (unr 2, hp -1, lnr 3)"]
        with patch.object(details, "starting_roster", return_value=people), \
                patch.object(details, "battle_block", return_value=(lines, 1)):
            a, b = details.analyze(b"", {}, "", 3, targets={})["participants"]
        self.assertEqual(a["fatigue"], {0: 201})
        self.assertEqual(a["death"]["evidence_kind"], "context")
        self.assertEqual(b["death"]["cause"], "retreat_loss")
        self.assertTrue(b["death"]["after"])

    def test_outcome_uses_world_including_dead_gods_and_trimmed_tail(self):
        slot, table = bytearray(173), (0, 173, 1)
        u = dict(uid=1, type_id=873, nation=88, death=None)
        def status(hp, province):
            struct.pack_into("<Hhh", slot, 32, 873, hp, province)
            struct.pack_into("<H", slot, 64, 88)
            return tracking.outcome(u, slot, table, 3)
        self.assertEqual(status(20, 3), "alive")
        self.assertEqual(status(20, 4), "retreated")
        self.assertEqual(status(0, -7), "unknown")
        self.assertEqual(tracking.outcome(u, bytearray(173), table, 3), "lost")
        u["death"] = {"cause":"unknown"}
        self.assertEqual(status(-4, -7), "dead")
        self.assertEqual(status(20, 3), "unknown")
        u["uid"] = 400
        self.assertEqual(status(20, 3), "dead")

    def test_pre_and_post_match_across_provinces_and_omit_absent_units(self):
        slot = bytearray(173)
        struct.pack_into("<IHHH", slot, 28, 0xffffffff, 33, 10, 3)
        struct.pack_into("<H", slot, 64, 88)
        tail = bytearray(commander_io.COM_TAIL)
        struct.pack_into("<5H", tail, commander_io.T_SPELL_SCRIPTS, 1263, 661, 0, 65533, 65535)
        prepared = dict(player_nation=88, enemy_nation=6,
                        tracked={"player":{(188, 0):1, (189, 0):2}, "enemy":{}})
        participant = dict(uid=1, id=0, type_id=33, nation=88, starting=True, name="Mage", death=None, commander=True)
        analysis = dict(participants=[participant, dict(participant, starting=False, name="Summon")],
                        log_matched=False, spells={}, rounds=0, unlinked_casts=0)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(god_records, "ftherlnd_unit_table", return_value=(0, 173, 2)), \
                patch.object(army_writer, "find_com", return_value=(2, 0, 0, "Mage", [], tail)):
            save = Path(folder)
            (save/"ftherlnd").write_bytes(slot*2)
            targets = tracking.before(save, prepared)
            self.assertEqual(targets["player:188:0"]["orders"], [1263, 661])
            self.assertEqual(targets["player:189:0"]["uid"], 2)
            result = tracking.after(save, targets, analysis, 3)
            self.assertFalse(result["log"])
            self.assertEqual(list(result["units"]), ["player:188:0"])
            self.assertEqual(result["units"]["player:188:0"]["name"], "Mage")
            self.assertEqual(result["units"]["player:188:0"]["state"], "alive")
            participant["type_id"] = 42
            self.assertEqual(tracking.after(save, targets, analysis, 3)["units"]["player:188:0"]["state"], "unmatched")
