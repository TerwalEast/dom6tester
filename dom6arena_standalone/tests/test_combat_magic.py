"""Matching the engine's two independently recorded views of spellcasting."""
import unittest
from unittest.mock import patch

from dom6arena.combat_analysis import _damage_type, _events
from dom6arena.combat_magic import analyze_magic


def cast(uid, name):
    return [uid, -1, 1, 0, "Mage casts " + name]


def prepare(uid, name):
    return [uid, -1, 2, 0, "Mage prepares to cast " + name]


def line(name):
    return f"castspell: cnr15 spl42 ({name}) vis1 x22 y3"


def unit(uid, name, side=6):
    return dict(uid=uid, name=name, nation=side, starting=side is not None, death=None)


def report(rows, host=(), roster=(), **kwargs):
    events, *_ = _events(rows)
    return analyze_magic(rows, events, roster, host, kwargs.get("reused", []),
                         kwargs.get("truncated", False)), events


PEOPLE = [unit(0, "A"), unit(4, "B"), unit(9, "B")]
ENTRY = [cast(4, "Communion Slave"), cast(0, "Sabbath Master"), cast(0, "Test")]
HOST = ["Saving checksum 12 (600) (batround 5, ticks 1500)",
        line("Communion Slave"), line("Sabbath Master"), line("Test"),
        "drain communion 1 mbrs, 30 -> 15 fat (A, comlevel 1)",
        "A (lvl 2) got 3 fat -> 19",
        "expirebattleenches unrelated",
        " B (lvl 1) got 5 fat -> 102"]


class MagicTests(unittest.TestCase):
    def test_interleaved_prepare_and_changed_spell_belong_to_the_right_units(self):
        rows = [prepare(0, "Ward"), prepare(1, "Ward"), cast(1, "Ward"),
                cast(0, "Ice"), prepare(0, "Ice"), [0, -1, 1, 0, "Mage spellcasting was interrupted"],
                prepare(0, "Fire"), prepare(0, "Water"), cast(2, "Fire"),
                [1, -1, 1, 0, "Mage spellcasting was interrupted"], [-1, 0, 3, 0, "communion backlash for A"]]
        result, events = report(rows)
        self.assertEqual([a["result"] for a in result["attempts"]],
                         ["changed", "completed", "interrupted", "replaced", "pending", "unmatched"])
        self.assertEqual(result["attempts"][0]["actual"], "Ice")
        self.assertEqual([e.get("prepared") for e in events], [1, 0, None])
        self.assertEqual(result["backlash"], [{"i": 10, "uid": 0}])
        self.assertFalse(result["matched"])

    def test_master_row_is_additional_and_namesakes_require_full_sequence(self):
        result, events = report(ENTRY, HOST, PEOPLE)
        self.assertEqual((events[-1]["host_line"], events[-1]["turn"]), (4, 5))
        d, = result["drains"]
        self.assertEqual((d["line"], d["i"], d["count"]), (5, 2, 1))
        self.assertEqual([(f["uid"], f["gain"], f["line"], f["method"]) for f in d["shares"]],
                         [(0, 3, 6, "name"), (4, 5, 8, "order")])
        self.assertFalse(result["incomplete"] or result["unresolved"] or result["unread"])
        # A different order cannot safely separate the two Bs.
        conflict = HOST[:5]+[HOST[7], HOST[5]]
        result, _ = report(ENTRY, conflict, PEOPLE)
        self.assertIsNone(result["drains"][0]["shares"][0]["uid"])
        self.assertEqual(result["unresolved"], 1)

    def test_explicit_roster_and_passive_participation(self):
        host = HOST + ["castspell: aoe 3", "communion member(?) 0", "communion member(?) 9"]
        result, _ = report(ENTRY, host, PEOPLE)
        slave = result["drains"][0]["shares"][1]
        self.assertEqual((slave["uid"], slave["method"]), (9, "list"))
        result, _ = report(ENTRY[2:], HOST[3:], [PEOPLE[0], PEOPLE[2]])
        self.assertEqual(result["drains"][0]["shares"][1]["uid"], 9)

    def test_never_zip_streams_after_a_gap_or_change(self):
        for host, flags in [(HOST[2:], {}), (HOST, {"truncated": True}),
                            ([line("Other")]+HOST[2:], {})]:
            result, _ = report(ENTRY, host, PEOPLE, **flags)
            self.assertFalse(result["matched"])
            self.assertFalse(result["drains"])
        result, _ = report(ENTRY, HOST, PEOPLE, reused=[0])
        self.assertEqual(result["skipped"], 1)
        result, _ = report(ENTRY, HOST[:-1], PEOPLE)
        self.assertEqual(result["incomplete"], 1)
        self.assertEqual(len(result["drains"][0]["shares"]), 1)

    @patch("dom6arena.combat_magic._summoned_type", return_value="Wolf")
    def test_optional_summon_sides_require_exclusive_later_appearance(self, _lookup):
        rows = [cast(0, "Howl"), [5, 2, 3, 0, "Wolf missed Guard"]]
        roster = [unit(0, "Mage"), unit(2, "Mage", 88), unit(5, "Wolf", None)]
        host = [line("Howl")]
        result, _ = report(rows, host, roster)
        self.assertEqual(result["summons"], [dict(spell="Howl", kind="Wolf", first=0, nation=6, ids=[5])])
        for trial, logs, people in [(rows[::-1], host, roster), (rows, host, roster+[unit(3, "Wolf")]),
                                    (rows+[cast(2, "Howl")], host*2, roster), (rows, [], roster)]:
            self.assertFalse(report(trial, logs, people)[0]["summons"])

    @patch("dom6arena.combat_analysis._weapon_types", return_value={"Spear": "穿刺"})
    def test_only_infer_missing_types_and_never_assume_a_spell_is_a_weapon(self, _lookup):
        event = dict(kind="weapon", name="Spear")
        self.assertEqual(_damage_type({**event, "explicit_type": "斩击"}), "斩击")
        self.assertEqual(_damage_type({**event, "element": "cold"}), "寒冷")
        self.assertEqual(_damage_type(dict(kind="spell", name="Spear")), "未注明")
        self.assertEqual(_damage_type(event), "穿刺")
        self.assertTrue(event["type_estimate"])

    def test_ward_and_interleaving_do_not_hide_area_checks(self):
        def resistance(a,b,outcome,flag=0):
            return [a,b,4,flag,"Penetration roll 11+1 vs magic resistance roll 8+4 = Giant "+outcome]
        rows=[cast(0,"Word"),cast(8,"Other"),[0,3,4,0,"Protective Force reduced damage by 20"],
              resistance(0,3,"resisted the effect"),resistance(0,4,"failed to resist"),
              resistance(0,4,"reduced the effect"),resistance(0,4,"failed to resist",1),
              prepare(0,"Another"),resistance(0,3,"failed to resist")]
        _,events=report(rows)
        self.assertEqual([(x["target"],x["result"]) for x in events[0]["resists"]],
                         [(3,"resist"),(4,"fail"),(4,"reduce")])
        self.assertNotIn("resists",events[1])

    def test_scripts_are_ordered_and_late_repeats_do_not_count(self):
        roster=[dict(unit(0,"Mage"),script=[42,-3,44,43,-1])]
        rows=[cast(0,n) for n in ("Fire","Ice","Ice","Water")]
        host=[line(name).replace("spl42","spl"+str(i)) for name,i in
              (("Fire",42),("Ice",43),("Ice",43),("Water",44))]
        data,events=report(rows,host,roster)
        self.assertEqual([(o["slot"],o.get("hit")) for o in data["scripts"][0]["orders"]],
                         [(1,0),(3,None),(4,1)])
        self.assertFalse(report(rows,host,roster,truncated=True)[0]["scripts"])
        self.assertFalse(report(rows,host[:-1],roster)[0]["scripts"])

    def test_slave_entry_and_shot_coordinates(self):
        roster=[dict(unit(0,"A"),script=[42]*5)]
        result,events=report([cast(0,"Communion Slave")],[line("Communion Slave"),
            "castspell: aoe 1, prec 1, hit 23,3","castspell: aoe 1, prec 1, hit 22,3"],roster)
        self.assertEqual(events[0]["aim"],[22,3])
        self.assertEqual(events[0]["impacts"],[[23,3,2],[22,3,3]])
        self.assertEqual(result["scripts"][0]["orders"][0]["repeat"],5)
