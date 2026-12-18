"""Offline item and unit sheets from the same bundled Inspector version."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import struct
import unittest

from dom6arena import armory, inspector, inspector_icons


def read(kind, n):
    return json.loads(inspector.lookup(kind, n))


class ArmoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.armory = inspector.armory()

    def test_user_measured_protection(self):
        king = read("unit", 322)["combat"]
        self.assertEqual(king["protection"]["total"], 12)
        self.assertEqual(king["protection"]["body"], 10)
        self.assertEqual(king["protection"]["headArmor"], 14)
        # Replace the Sea King's crown with the actual Dragon Helmet, not Flame Helmet.
        sea = read("unit", 580)
        dragon = read("relic", 187)
        self.assertEqual(dragon["name"], "Dragon Helmet")
        self.assertEqual(dragon["armors"][0]["head"], 22)
        equipped = armory.sheet(sea["raw"], [], dragon["armors"])["protection"]
        self.assertEqual((equipped["body"], equipped["head"], equipped["total"]), (9, 26, 12))
        self.assertEqual(sea["combat"]["armors"][0]["name"], "Crown")

    def test_weapon_and_shield(self):
        combat = read("unit",441)["combat"]
        self.assertEqual(combat["defense"],
                         dict(base=11, weapons=1, armor=-3, parry=4, mounted=0, total=13))
        self.assertEqual(combat["protection"]["shield"], 15)
        self.assertEqual(combat["protection"]["bodyArmor"], 12)
        self.assertEqual(combat["protection"]["total"], 16)
        glaive, = combat["weapons"]
        self.assertEqual((glaive["hit"],glaive["bonus"],glaive["power"]), (11,20,29))
        self.assertEqual(glaive["onDamage"]["name"], "Weak Poison")

    def test_multiattack_and_ranged(self):
        lion = read("unit",2790)["combat"]
        self.assertEqual([w["name"] for w in lion["weapons"]], ["Bite","Claw","Claw","Sting"])
        self.assertEqual([w["power"] for w in lion["weapons"]], [24,22,22,12])
        self.assertEqual(lion["weapons"][-1]["onDamage"]["name"],"Acid")
        dual = read("unit",56)["combat"]["weapons"]
        self.assertEqual([w["penalty"] for w in dual],[1,1,0])
        self.assertEqual([w["hit"] for w in dual],[10,10,13])
        self.assertEqual(dual[2]["power"],11)
        crossbow = armory.attack(self.armory.weapons[25],{"prec":12, "str":11},3)
        self.assertEqual((crossbow["power"],crossbow["hit"]), (11,14))
        self.assertIsNone(self.armory.weapons[263]["damage"])  # Net has a status argument.
        self.assertEqual(armory.attack(self.armory.weapons[834],{"str":32},0)["bonus"],0)

    def test_local_patch_and_missing_gear(self):
        self.assertEqual([w["id"] for w in read("unit",4135)["combat"]["weapons"]],[830,831])
        self.assertEqual(read("unit",942)["combat"]["missing"],["护甲 #502"])

    def test_trait_index_uses_the_same_units_as_the_detail_sheet(self):
        units = {u["id"]: u for u in read("index", 0)["unit"]}
        for key, expected in (("trampswallow", {994, 995, 996, 997, 2159}),
                              ("stunimmunity", {781, 1271, 2159, 3661})):
            self.assertEqual({n for n, row in units.items() if key in row["fields"]}, expected)
            for n in expected:
                self.assertEqual(read("unit", n)["raw"][key], "1")
        cube = units[2159]["fields"]
        self.assertTrue({"trample", "acidshield", "aciddigest", "mindless", "eyes"} <= set(cube))
        self.assertNotIn("hp", cube)
        self.assertNotIn("mindless", units[1]["fields"])
        self.assertEqual(sum("mindless" in row["fields"] for row in units.values()), 311)
        self.assertEqual(read("unit", 2104)["startingItem"], 508)
        self.assertEqual(read("relic", 508)["name"], "Dragon Pearl")

    def test_recruitment_costs(self):
        units = {u["id"]: u for u in read("index", 0)["unit"]}
        for n, role, gold, resources in ((1, "troop", 9, 8), (3, "troop", 45, 41),
                                         (11, "troop", 10, 1), (441, "commander", 160, 23),
                                         (2178, "commander", 20, 2), (41, "commander", 565, 1)):
            with self.subTest(unit=n):
                cost = units[n]["recruitment"]
                self.assertEqual(cost, read("unit", n)["recruitment"])
                self.assertEqual(cost["prices"][role][0], gold)
                self.assertEqual(cost["resources"], resources)
                self.assertEqual(cost["inferred"], n == 41)
        self.assertEqual(units[3]["recruitment"]["mount"], 14)
        self.assertEqual(units[11]["recruitment"]["prices"]["troop"][1], "fixed")
        self.assertIsNone(self.armory.resource_cost(read("unit", 942)["raw"]))
        for n in (2159, 994, 2790, 4135):
            self.assertNotIn("recruitment", units[n])
            self.assertIsNone(read("unit", n)["recruitment"])

    def test_forging_and_linked_records(self):
        self.assertEqual(read("relic",284)["costs"], {"E":2, "A":2})
        self.assertEqual(read("relic",187)["costs"], {"F":5})
        self.assertEqual(read("relic",529)["costs"], {"E":25, "S":25})
        self.assertEqual(read("relic",258)["costs"], {})
        self.assertIn("pearl",read("relic",318)["description"])
        horned = read("relic",190)
        self.assertEqual((horned["weapons"][0]["id"],horned["armors"][0]["id"]), (334,227))
        with self.assertRaises(ValueError):
            inspector.lookup("relic",0)

    def test_catalogue_coverage(self):
        index = read("index",0)
        self.assertEqual(len(index["relic"]),529)
        for r in index["relic"]:
            item = self.armory.item(r["id"])
            self.assertEqual(item["name"],r["name"])
            for key in ("weapon","armor"):
                self.assertEqual(bool(item[key+"s"]), bool(item["raw"].get(key)))
        with closing(sqlite3.connect(inspector.DATABASE.as_uri()+"?mode=ro",uri=True)) as db:
            for (detail,) in db.execute("SELECT detail FROM book WHERE kind='unit'"):
                r=json.loads(detail)["raw"]
                data=self.armory.unit(r)
                self.assertEqual(len(data["weapons"]),sum(bool(r.get("wpn"+str(i))) for i in range(1,8)))
                if data["missing"]:
                    self.assertEqual(r["id"],"942")
        self.assertTrue(inspector_icons.TARGET.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_game_icon_sources(self):
        game = Path(__file__).resolve().parents[3]/"Dominions6"
        if not (game/"dom6_mac").exists() or not (game/"data/res.trs").exists():
            self.skipTest("Mac game files not installed")
        data = (game/"dom6_mac").read_bytes()
        pack = (game/"data/res.trs").read_bytes()
        icons = inspector_icons.extract(data)
        bundled = json.loads(inspector_icons.MAPPING.read_text().split(" = ",1)[1].strip().rstrip(";"))
        self.assertEqual(bundled.pop("leadership"), inspector_icons.leadership_ranks(data))
        self.assertTrue(icons == bundled, "Icons changed in the installed game")
        self.assertEqual(icons["item"]["Strength required"], -1)
        self.assertEqual(icons["item"]["Mundane Researcher"], -1)
        self.assertEqual(inspector_icons.frame(pack, icons["unit"]["Darkvision"])[:2], (64,64))
        _, _, sacred = inspector_icons.frame(pack, icons["unit"]["Sacred 2"])
        self.assertEqual(set(sacred[3::4]), {0,85,255})
        image = inspector_icons.atlas(pack, icons)
        self.assertEqual(struct.unpack_from(">II", image, 16), (1280,1536))
        self.assertTrue(image == inspector_icons.TARGET.read_bytes(), "Icon atlas is stale")

    def test_magic_path_icons_match_the_game_skill_panel(self):
        folder = Path(__file__).resolve().parents[3]/"Dominions6"/"data"
        if not all((folder/name).exists() for name in ("res.trs","misc.trs")):
            self.skipTest("Game icon packs not installed")
        res, misc = (folder/"res.trs").read_bytes(), (folder/"misc.trs").read_bytes()
        self.assertEqual(inspector_icons.COSTS.read_bytes(), inspector_icons.cost_atlas(misc))
        icons = json.loads(inspector_icons.MAPPING.read_text().split(" = ",1)[1].strip().rstrip(";"))["item"]
        for n, name in enumerate("Fire Air Water Earth Astral Death Nature Glamour Blood Holy".split()):
            with self.subTest(path=name):
                frame = icons["Priest" if name=="Holy" else name+" Magic"]
                self.assertTrue(inspector_icons.frame(misc, 98+n) == inspector_icons.frame(res, frame))

    def test_original_trait_help(self):
        game = Path(__file__).resolve().parents[3]/"Dominions6"/"dom6_mac"
        if not game.exists():
            self.skipTest("Mac game files not installed")
        data = game.read_bytes()
        icons = json.loads(inspector_icons.MAPPING.read_text().split(" = ",1)[1].strip().rstrip(";"))
        extracted = inspector_icons.trait_help(data, icons["unit"])
        bundled = json.loads(inspector_icons.HELP.read_text().split(" = ",1)[1].strip().rstrip(";"))
        self.assertTrue(extracted == bundled, "Rebuild the bundled help with inspector_icons --write")
        self.assertGreaterEqual(len(extracted.keys() & icons["unit"].keys()), 390)
        self.assertIn("swallowed whole", extracted["Swallow on Trample"])
        self.assertIn("short time stun", extracted["Stun Immunity"])
        self.assertIn("Poor amphibians", extracted["Poor Amphibian"])
        self.assertIn("eyes to orient", extracted["Blind"])
        self.assertIn("cannot be removed", extracted["Item cannot be removed"])
        self.assertNotIn("Magic boost:", extracted["Communion Master"])
        self.assertNotIn("Diseased", extracted["Immortality"])
        for name, value in extracted.items():
            self.assertTrue(value and "\ufffd" not in value and "\0" not in value, name)
            self.assertTrue(value.encode() in data, name)

    def test_unsupported_game_layout_rejected(self):
        with self.assertRaises(ValueError):
            inspector_icons.extract(b"unrecognized game layout")
