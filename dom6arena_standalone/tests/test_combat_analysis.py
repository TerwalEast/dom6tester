"""Synthetic regression cases for the paired combat and host logs."""
import unittest

from dom6arena.combat_analysis import analyze


def line(a, b, text, lv=3, flag=0):
    return [a, b, lv, flag, text]


def roll(a, b, value, kind="", flag=1):
    return line(a, b, f"Damage roll 13+14 vs prot roll of 0+10 of Victim = {value} points of {kind}damage", 4, flag)


def death(uid, n, **extra):
    return dict(uid=uid, type="Guard", name="Guard",
                death=dict(dict(line=n, after=False, cause="unknown"), **extra))


def expired(uid, value=-1):
    return f"expirebattleenches Guard (unr {uid}, hp {value}, lnr 3 [-1,-1])"


def report(rows, participants=(), host=(), truncated=False, seed=17):
    journal = dict(rows=rows, format=1, count=len(rows), seed=seed, winner=88, province=3, truncated=truncated)
    detail = dict(log_matched=True, participants=participants)
    prefix = [f"  createvcr to{n} lnr3 (own 6/6) def6 att88 cstlmode2 seed17" for n in (6, 88)]
    return analyze(journal, detail, prefix + list(host))


STRIKE = line(0, 1, "Infantry hit Water Elemental in body with Spear for 8 points of damage ")
KILL = line(4, 2, "Guard hit Guard in head with Spear for 9 points of damage (target was killed)")
DOT = line(-1, 1, "Guard took 8 points of damage from the lingering poison")
FAT = line(-1, 1, "1 points of damage from excessive fatigue")
SPELL = line(0, 1, "King hit Guard with a ranged attack (Stellar Cascades) for 1 points of damage")
CAST = line(0, -1, "X casts Stellar Cascades", 1)


class JournalAnalysisTests(unittest.TestCase):
    def test_resolved_value_overrides_roll_and_zero_is_a_unit(self):
        event, = report([STRIKE, roll(0, 1, 17)])["events"]
        self.assertEqual((event["i"], event["a"], event["b"], event["hp"]), (0, 0, 1, 8))
        self.assertEqual((event["roll_i"], event["roll"]), (1, 17))

    def test_ranged_weapon_is_not_credited_as_a_spell_on_name_alone(self):
        for before in [[], [line(4, -1, "Other casts Stellar Cascades", 1)],
                       [line(0, -1, "X prepares to cast Stellar Cascades", 2)]]:
            self.assertEqual(report(before+[SPELL])["events"][-1]["kind"], "ranged")
        self.assertEqual(report([CAST, SPELL])["events"][-1]["kind"], "spell")

    def test_overflow_damage_and_fatigue_are_different_quantities(self):
        mr = line(0, 1, "Penetration roll 11+9 vs magic resistance roll 10+1 = Guard failed to resist", 4, 1)
        events = report([CAST, FAT, SPELL, mr, roll(0, 1, 22, "fatigue ")])["events"]
        self.assertEqual(sum(e.get("hp", 0) for e in events), 1)
        self.assertEqual(len(events), 2)
        self.assertEqual((events[1]["origin"], events[1]["mr"], events[1]["mr_i"]), (1, "fail", 3))
        self.assertNotIn("fatigue", events[1])
        self.assertEqual(len(report([FAT, STRIKE])["events"]), 2)
        self.assertEqual(len(report([FAT, SPELL, roll(1, 0, 22, "fatigue ")])["events"]), 2)

    def test_no_double_count_for_same_direction_second_weapon(self):
        poison = line(0, 1, "Guard hit Giant in leg with Weak Poison for 7 points of damage")
        events = report([STRIKE, poison, roll(0,1,17), roll(0,1,7,"poison "), DOT])["events"]
        self.assertEqual(sum(e.get("hp", 0) for e in events), 16)
        self.assertEqual(events[1]["poison"], 7)
        self.assertEqual(events[1]["roll_i"], 3)
        self.assertEqual(events[2]["a"], -1)
        self.assertEqual(events[2]["name"], "持续中毒")

    def test_roll_only_sources_and_shield_direction(self):
        shield = line(0, 1, "Guard is hit by fire shield", 4, 1)
        cloud = line(-1, 3, "Guard is affected by a frost cloud", 4)
        events = report([STRIKE, roll(0,1,17), shield, roll(1,0,5,"fire "),
                         cloud, roll(-1,3,11,"cold fatigue ",0)])["events"]
        self.assertEqual(len(events), 3)
        self.assertEqual((events[1]["a"],events[1]["b"],events[1]["name"]),(1,0,"火盾反伤"))
        self.assertEqual((events[2]["origin"],events[2]["name"]), (4, "寒雾"))
        self.assertEqual(sum(e.get("hp", 0) for e in events), 8)

    def test_demonstrated_kill_and_qualified_inference(self):
        data = report([KILL, DOT], [death(2,3),death(1,4)], [expired(2),expired(1,-4)])
        self.assertEqual(data["anchors"], 1)
        dot, melee = data["deaths"]
        self.assertEqual((dot["status"],dot["hit"],dot["hp"]), ("inferred",1,-4))
        self.assertEqual((melee["status"],melee["hit"]), ("confirmed",0))

    def test_inference_requires_order_hp_and_no_subsequent_action(self):
        for rows, hp, truncated in [([DOT,KILL],-1,False), ([KILL,DOT],-8,False),
                                    ([KILL,DOT],-1,True), ([KILL,DOT,line(1,-1,"G casts Heal",1)],0,False),
                                    ([DOT],-1,False)]:
            with self.subTest(rows=rows,hp=hp,truncated=truncated):
                item = report(rows,[death(2,3),death(1,4)], [expired(2),expired(1,hp)],truncated)["deaths"][0]
                self.assertEqual(item["status"], "unknown")
                self.assertNotIn("hit", item)

    def test_counter_needs_corresponding_host_attack(self):
        events = [KILL, line(1, 3, "Guard is hit by fire shield", 4, 1), roll(3,1,7,"fire ")]
        people = [death(2,3),death(1,5), dict(uid=3,name="God",type="God",death=None)]
        for target,status in [("God","inferred"),("Other","unknown")]:
            lines = [expired(2),f"realbatmelee Guard strikes {target} with Spear (reach 1)",expired(1)]
            entry = report(events,people,lines)["deaths"][0]
            self.assertEqual(entry["status"],status)

    def test_reused_ids_and_bad_host_pair(self):
        data=report([KILL], [death(2,3),death(2,4)], [expired(2),expired(2)])
        self.assertEqual(data["reused"],[2])
        self.assertEqual(data["deaths"][0]["status"],"unknown")
        with self.assertRaises(ValueError):
            report([STRIKE],seed=18)
        with self.assertRaises(ValueError):
            report([STRIKE],host=["createvcr to6 lnr3 (own 6/6) def6 att88 cstlmode2 seed17"])

    def test_retreat_and_after_battle(self):
        for cause,status in [("unknown","unknown"),("retreat_loss","confirmed")]:
            d=death(1,4,after=True,cause=cause,evidence_kind="explicit")
            entry=report([KILL,DOT],[death(2,3),d],[expired(2),expired(1)])["deaths"][0]
            self.assertEqual(entry["status"],status)
            self.assertNotIn("hit",entry)

    def test_unknown_summaries_are_visible(self):
        result=report([line(-1,1,"Some new mechanic causes 40 points of damage")])
        self.assertEqual(result["unparsed"],[0])
        self.assertEqual(result["events"],[])


if __name__ == "__main__":
    unittest.main()
