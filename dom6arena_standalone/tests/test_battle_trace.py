"""Battle-local evidence, isolated LLDB callbacks and independent launch diagnostics."""
import json
from pathlib import Path
from types import SimpleNamespace
import struct
import subprocess
import unittest
from unittest.mock import Mock, patch

from dom6arena import battle_trace, battle_costs
from dom6arena.arena import commander_io
from dom6arena.jobs import turn_trace
from dom6arena.platforms import combat_capture, combat_probe as probe


def person(uid, death=None):
    return dict(uid=uid, name="Mage", nation=6, type_id=43, commander=True, starting=True, death=death)


def caster(nation, fire):
    tail = bytearray(commander_io.COM_TAIL)
    tail[commander_io.T_GEMS] = fire
    return battle_costs.Unit(nation, 43, 3, 10, "Mage", bytes(tail))


class Evidence(unittest.TestCase):
    def test_same_name_rout_escape_later_loss_and_battle_death(self):
        lines = ["morale check Mage (unr 1, hp 6, lnr 3)",
                 "expirebattleenches Mage (unr 2, hp 4, lnr -9)",
                 "broken unit: Mage (unr 2, hp 4, lnr -9), canret 1",
                 "broken unit: Mage (unr 3, hp 7, lnr -9), canret 0",
                 "expirebattleenches Mage (unr 4, hp -9, lnr 3)",
                 "expirebattleenches Mage (unr 99, hp 5, lnr -9)"]
        subjects = [person(1), person(2), person(3, dict(after=True, cause="unknown")),
                    person(4, dict(after=False)), person(5, dict(after=True, cause="retreat_loss")),
                    dict(person(99), starting=False)]
        counts = {"6": [dict(type=43, commander=True, before=5, battle_lost=1, lost=3)]}
        report = battle_trace.archived(lines, subjects, counts)
        self.assertEqual(report["unassigned"], [99])
        self.assertEqual({u["uid"]: u["state"] for u in report["roster"]},
                         {1:"standing", 2:"resolving", 3:"died", 4:"dead", 5:"retreat_loss"})
        self.assertEqual(len(report["exits"]), 3)
        counts["6"][0]["before"] += 1
        self.assertNotIn(1, [u["uid"] for u in battle_trace.archived(lines, subjects, counts)["roster"]])

    def test_per_caster_per_battle_balances_and_temporary_gems(self):
        opening = {11:caster(6, 4), 12:caster(6, 2), 13:caster(88, 5), 14:caster(6, 1)}
        trace = dict(escaped=[[12,43,6], [13,43,6]], standing=[[11,43,6], [14,200,6]],
                     fallen=[[13,43,88]], payments=[
                         [11,0,1,3,False,1], [11,0,1,0,True,2], [11,0,2,1,False,3],
                         [12,0,1,1,False,2], [13,0,5,0,False,7], [14,0,1,0,False,4],
                         [66,0,1,0,False,1]])
        info = battle_trace.observations(opening, trace, [])
        self.assertEqual(info["totals"][6], dict(carried={"F":5}, temporary={"F":1}))
        self.assertEqual(info["totals"][88]["carried"], {"F":5})
        self.assertEqual([e["status"] for e in info["events"]],
                         ["standing"]*3 + ["left", "dead", "unknown"])
        self.assertEqual(info["unmatched"], [66])
        # A second engagement starts with the first engagement's remaining gem.
        second = dict(trace, payments=[[11,0,1,0,False,1]])
        self.assertEqual(battle_trace.observations({11:caster(6,1)}, second, [])["totals"][6]["carried"], {"F":1})
        with self.assertRaisesRegex(ValueError, "余额"):
            battle_trace.observations(opening, second, [])
        trace["payments"][2][3] = 0
        with self.assertRaisesRegex(ValueError, "余额"):
            battle_trace.observations(opening, trace, [])

    def test_playback_must_match_the_selected_encounter(self):
        log = ("Playvcr lnr3 def6 att88 incstle2 seed744 checksums304\n"
               "initbattle END lnr3 (check=451)\nbattle winner 88, afterbatticks 150000\n"
               "- Battle Aftermath (check=-300) -\n")
        battle = dict(province=3, defender=6, attacker=88, seed=744)
        journal = SimpleNamespace(province=3, winner=88)
        turn_trace.check(log, battle, journal)
        for bad in [log*2, log.replace("744","745"), log.replace("winner 88","winner 6"),
                    log.replace("Battle Aftermath","incomplete")]:
            with self.assertRaises(ValueError):
                turn_trace.check(bad, battle, journal)


class Debugger(unittest.TestCase):
    def test_real_deduction_only_and_matching_owner(self):
        frame = Mock()
        read = {probe.COMMANDERS+0x24:struct.pack("<I", 3), probe.COMMANDERS+0x105:b"\x02",
                probe.COMMANDERS+0xc9:b"\x02", probe.ROUND:struct.pack("<i", 7)}
        regs = {10:1, 9:1, 26:3, 20:0, 21:0}
        with patch.object(probe, "_payments", []) as paid, patch.object(probe, "_reader", return_value=lambda a,n:read[a]), \
                patch.object(probe, "_reg", side_effect=lambda f,i:regs[i]), patch.object(probe, "Path") as file:
            for pc in (probe.PAY_TEMP, probe.PAY_CARRIED):
                frame.GetPCAddress().GetFileAddress.return_value = pc
                self.assertFalse(probe.payment(frame, None, {}))
            regs[10] = 0
            probe.payment(frame, None, {})
            file.assert_not_called()
            regs.update({10:1, 26:4})
            probe.payment(frame, None, {})
            file.assert_called_once_with("combat.error")
            self.assertEqual(paid, [[3,0,1,1,True,7], [3,0,1,1,False,7]])

    def test_probe_distinguishes_exit_fallen_and_in_place(self):
        rows = bytearray(264*3)
        for i, (hp, where) in enumerate([(4,-9), (5,3), (-1,3)]):
            struct.pack_into("<Hhh26xH", rows, 264*i, 43, hp, where, 6)
        def read(address, size):
            if address == probe.LAND:
                return struct.pack("<i", 3)
            self.assertEqual(address, probe.UNITS + 264 + 0x80)
            return rows[:size]
        with patch.object(probe, "_trace_ids", [1,2,3]), patch.object(probe, "_reader", return_value=read), \
                patch.object(probe, "Path") as file:
            probe._finish_trace(None)
            trace = json.loads(file.return_value.write_text.call_args.args[0])
            self.assertEqual([trace[key] for key in ("escaped","standing","fallen")],
                             [[[1,43,6]], [[2,43,6]], [[3,43,6]]])

    def test_diagnose_uses_only_its_own_program_and_cleans_up(self):
        calls = []
        def run(command, **opts):
            calls.append(command)
            if "env" in opts:
                log = Path(opts["env"]["LLDB_DEBUGSERVER_LOG_FILE"])
                log.write_text("MachTask::TaskPortForProcessID task_for_pid(9) failed: err = 0x00000005")
                return subprocess.CompletedProcess(command, 1, "", "no such process")
            return subprocess.CompletedProcess(command, 0, "dom6-probe-ok\n", "")
        with patch.object(combat_capture, "available", return_value=True), \
                patch.object(subprocess, "run", side_effect=run):
            result = combat_capture.diagnose("")
            self.assertEqual(result["stage"], "task_port")
            self.assertEqual(calls[1][0], calls[2][-1])
            self.assertFalse(Path(calls[1][0]).exists())
            self.assertNotIn("task_for_pid(9)", result["message"])

    def test_normal_launch_and_debug_success_are_separate_from_build_check(self):
        ok = subprocess.CompletedProcess([], 0, "dom6-probe-ok\n", "")
        with patch.object(combat_capture, "available", return_value=True), \
                patch.object(subprocess, "run", return_value=ok):
            result = combat_capture.diagnose("")
            self.assertEqual(result["stage"], "passed")
            self.assertFalse(result["ok"])
