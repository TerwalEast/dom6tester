"""Offline reference data and links. No network, user saves or engine required."""
from contextlib import closing
import json
import sqlite3
import unittest
import zlib

from dom6arena import inspector, inspector_build, inspector_game, gamedata, recruitment_cost


def entry(kind, number):
    return json.loads(inspector.lookup(kind, number))


class LocalLibrary(unittest.TestCase):
    def test_pack_integrity(self):
        manifest = json.loads((inspector.DATABASE.parent / "source.json").read_text())
        with closing(sqlite3.connect(inspector.DATABASE.as_uri() + "?mode=ro", uri=True)) as base:
            catalogue = json.loads(base.execute("SELECT content FROM catalogue").fetchone()[0])
        self.assertEqual(catalogue["revision"], manifest["revision"])
        self.assertEqual(catalogue["revision"], inspector_build.REVISION)
        with closing(sqlite3.connect(inspector.DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
            files = dict(db.execute("SELECT path,length(content) FROM source"))
            self.assertEqual(len(files), manifest["sources"])
            self.assertEqual(sum(k.endswith(".png") for k in files), manifest["pictures"])
            raw = db.execute("SELECT content FROM source WHERE path='gamedata/BaseU.csv'").fetchone()
            self.assertIn(b"Myrmecoleon", zlib.decompress(raw[0]))
            types = {k: {r["id"]: r for r in catalogue[k]} for k in ("unit", "spell")}
            for kind in types:
                self.assertEqual(len(types[kind]), manifest[kind])
            for kind, key, raw in db.execute("SELECT kind,number,detail FROM book"):
                detail = json.loads(raw)
                self.assertEqual(detail["name"], types[kind][key]["name"])
                if kind == "unit":
                    for frame in detail["frames"]:
                        self.assertIn(f"images/sprites/{key:04}_{frame}.png", files)
                    self.assertTrue(set(detail["summonedBy"]) <= types["spell"].keys())
                else:
                    self.assertTrue(set(detail["summons"]) <= types["unit"].keys())

    def test_unit_and_sprite(self):
        lion = entry("unit", 2790)
        self.assertEqual((lion["name"], lion["hp"]), ("Myrmecoleon", 118))
        self.assertTrue(lion["description"])
        self.assertEqual(lion["paths"], {"F": 1, "E": 1})
        self.assertIn("Claw", lion["gear"])
        pics = [inspector.lookup("sprite", 2790, f) for f in ("1", "2")]
        self.assertTrue(all(data.startswith(b"\x89PNG\r\n\x1a\n") for data in pics))
        self.assertNotEqual(*pics)

    def test_linked_random_and_separate_chance(self):
        king = entry("unit", 322)
        self.assertEqual(king["paths"], {"W": 3})
        self.assertEqual(king["picks"], [
            dict(paths="FWES", chance=100, rolls=1, levels=2),
            dict(paths="FWES", chance=10, rolls=1, levels=1),
        ])
        self.assertAlmostEqual(king["odds"]["W"]["5"], .25 * .975)
        self.assertAlmostEqual(king["odds"]["W"]["6"], .25 * .025)
        self.assertAlmostEqual(king["odds"]["W"]["4"], .75 * .025)
        self.assertNotIn("picks", entry("unit", 104))

    def test_random_index_and_independent_rolls(self):
        units = {u["id"]: u for u in entry("index", 0)["unit"]}
        self.assertEqual(units[479]["paths"], {})
        self.assertEqual(units[479]["picks"], [
            dict(paths="FAWESDNG", chance=100, rolls=3, levels=1)])
        self.assertEqual(units[281]["picks"][0]["paths"], "SDNGB")
        self.assertEqual(len(units[3042]["picks"]), 6)
        self.assertAlmostEqual(entry("unit", 302)["odds"]["W"]["3"], .2**2)
        for u in units.values():
            if u.get("picks"):
                odds = inspector.path_odds(u["paths"], u["picks"])
                self.assertEqual(set(odds), set("".join(p["paths"] for p in u["picks"])))
                for dist in odds.values():
                    self.assertAlmostEqual(sum(dist.values()), 1)
                    self.assertTrue(all(0 < p <= 1 for p in dist.values()))

    def test_packaged_equipment_and_magic_icons(self):
        self.assertEqual(inspector.items()[318], ("Burning Pearl", "misc"))
        for kind, count in (("path", 10), ("gem", 9)):
            for n in range(count):
                self.assertTrue(inspector.lookup(kind, n).startswith(b"\x89PNG"))
            with self.assertRaises(ValueError):
                inspector.lookup(kind, count)
        self.assertTrue(inspector.lookup("item", 318).startswith(b"\x89PNG"))
        with self.assertRaises(ValueError):
            inspector.lookup("item", 9999)
        notes = inspector.item_descriptions()
        self.assertIn("pearl", notes[318].lower())
        self.assertFalse(set(notes) & {508, 509, 510})  # Three distinct Dragon Pearls.

    def test_summons_are_linked_by_id_not_name(self):
        spell = entry("spell", 1000)
        self.assertEqual(spell["paths"], {"W": 3})
        self.assertEqual(spell["summons"], [3732])
        elemental = entry("unit", spell["summons"][0])
        self.assertEqual(elemental["hp"], 81)
        self.assertIn(1000, elemental["summonedBy"])
        self.assertNotEqual(entry("unit", 3730)["hp"], elemental["hp"])
        self.assertEqual(entry("spell", 1014)["summons"], [])

    def test_spells(self):
        self.assertEqual(entry("spell", 785)["paths"], {"G": 1})
        self.assertEqual(entry("spell", 200)["paths"], {"H": 1})
        for n, name in [(661, "Rain"), (1264, "Communion Slave"), (1014, "Howl")]:
            spell = entry("spell", n)
            self.assertEqual(spell["name"], name)
            self.assertTrue(spell["description"])

    def test_reject_bad_inputs_and_missing_images(self):
        for args in [("sprite", -1), ("sprite", 873, "../LICENSE"), ("unit", 100000),
                     ("raw", 1), ("sprite", 1001), ("spell", 88888)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                inspector.lookup(*args)

    def test_installed_game_additions(self):
        s = entry("spell",1474)
        self.assertEqual((s["name"],s["paths"],s["level"]),("Summon Brine Bulls",{"W":3},6))
        self.assertEqual(s["raw"]["gemcost"], "20")
        self.assertEqual(s["summons"],[4135])
        self.assertTrue(s["description"])
        units = {v["id"]:v["name"] for v in entry("index",0)["unit"]}
        for n,name in enumerate(("Brine Bull","Debug Senpai","Debug Kohai"),4135):
            self.assertEqual(units[n],name)
            self.assertEqual(gamedata.units()[n].name,name)
            self.assertEqual(entry("unit",n)["name"],name)
            self.assertTrue(inspector.lookup("sprite",n).startswith(b"\x89PNG"))
        self.assertEqual(gamedata.units()[4135].hp,78)
        self.assertIsNone(recruitment_cost.gold_price(4135,False)[0])
        self.assertEqual(entry("unit",4135)["summonedBy"],[1474])
        self.assertEqual(entry("spell",1001)["raw"]["gemcost"],"8")
        self.assertEqual(entry("spell",1002)["raw"]["gemcost"],"5")

    def test_unknown_layout_is_rejected(self):
        with self.assertRaises(ValueError):
            inspector_game.locate(b"One\0Two\0",8,{0:"One",1:"Two",2:"Three"})
        with self.assertRaises(ValueError):
            inspector_game.sprite_png(b"not a sprite",0)

