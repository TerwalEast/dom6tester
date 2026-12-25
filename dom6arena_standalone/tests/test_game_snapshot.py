"""Offline checks for opt-in updates, portable rendering and the legacy fallback."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from dom6arena import (desktop_web, game_snapshot, gamedata, inspector, inspector_game, map_art,
                       snapshot_build as builder, snapshot_catalogue as books)


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name)/"portable 数据 #1.sqlite3"
        self.addCleanup(builder.clear_caches)
        location = patch.object(game_snapshot, "FILE", self.file)
        location.start()
        self.addCleanup(location.stop)
        builder.clear_caches()

    @staticmethod
    def put(db, **extras):
        meta = dict(counts={"units":1, "items":1, "spells":1, "sprites":1}, revision="offline",
                    fallback_units=[], missing_units=[], item_max=550)
        builder.asset(db,"manifest",json.dumps(meta).encode())
        for name, value in extras.items():
            builder.document(db,name,value)
        return meta

    def write(self, **extras):
        with closing(sqlite3.connect(self.file)) as db, db:
            db.executescript(builder.SCHEMA)
            db.execute(f"PRAGMA user_version={game_snapshot.FORMAT}")
            return self.put(db,**extras)

    def test_default_start_never_builds_and_only_mode_never_starts_server(self):
        with patch.object(builder, "refresh") as refresh, \
             patch.object(desktop_web, "DesktopServer") as server, redirect_stdout(io.StringIO()):
            desktop_web.main(["--no-browser"])
            refresh.assert_not_called()
            server.assert_called_once()
            server.reset_mock()
            refresh.return_value = self.write()
            desktop_web.main(["--update-game-data","only","--engine","local"])
            refresh.assert_called_once()
            self.assertEqual(refresh.call_args.args, ("local",))
            server.assert_not_called()
            desktop_web.main(["--update-game-data","--no-browser"])
            server.assert_called_once()
            refresh.side_effect = ValueError("bad layout")
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as failed:
                desktop_web.main(["--update-game-data"])
            self.assertNotEqual(failed.exception.code,0)
            self.assertIn("bad layout",err.getvalue())
            server.assert_called_once()

    def test_broken_or_missing_snapshot_keeps_bundled_lookup_and_simple_map(self):
        for bad in (None,b"broken database"):
            if bad:
                self.file.write_bytes(bad)
            builder.clear_caches()
            self.assertFalse(game_snapshot.manifest())
            self.assertIsNone(game_snapshot.terrain())
            self.assertIsNone(game_snapshot.web_asset("codex-help.js"))
            self.assertFalse(list(game_snapshot.standing({3})))
            self.assertEqual(json.loads(inspector.lookup("unit",4135))["name"],"Brine Bull")
            self.assertEqual(inspector.items()[318], ("Burning Pearl","misc"))
            self.assertEqual(self.file.exists(), bool(bad))

    def test_staging_failure_and_bad_validation_preserve_previous_bytes(self):
        previous = b"existing data"
        self.file.write_bytes(previous)
        def stage(db, *args):
            self.assertEqual(self.file.read_bytes(), previous)
            return self.put(db)
        with patch.object(builder,"engine_file",return_value=Path("test-engine")):
            for failure in ("read","validate"):
                with patch.object(builder,"build",side_effect=OSError("read") if failure=="read" else stage), \
                     patch.object(builder,"validate",side_effect=ValueError("validate")), \
                     self.assertRaisesRegex((OSError,ValueError), failure):
                    builder.refresh("test",report=lambda _:None)
                self.assertEqual(self.file.read_bytes(), previous)
                self.assertEqual(list(self.file.parent.iterdir()),[self.file])
            self.assertFalse(game_snapshot.manifest())
            with patch.object(builder,"build",side_effect=stage), patch.object(builder,"validate"):
                info = builder.refresh("test",report=lambda _:None)
            self.assertEqual(game_snapshot.manifest(),info)
            self.assertEqual(list(self.file.parent.iterdir()),[self.file])

    def test_single_pose_supports_cropped_codex_and_uncropped_map_without_engine(self):
        self.write(flags=[[[],[[0,0xffff]],[]],{5:[[255]*6,[]]}])
        raw = bytes(4) + bytes([7,9,33,255]) + bytes(4)
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("INSERT INTO sprites VALUES (17,3,1,?)", (zlib.compress(raw),))
            db.execute("INSERT INTO sprites VALUES (18,3,1,?)", (b"broken",))
            db.executemany("INSERT INTO poses VALUES (?,?,?,?)",
                           [(5,"1",17,90),(6,"1",18,100),(7,"1",17,100),(5,"2",17,90)])
            builder.asset(db, "terrain", b"ready")
            builder.asset(db, "map-thrones.png", b"seats")
            builder.document(db,"codex-icons.js",{"item":{"Fire Magic":401}})
        info = dict(planes=[dict(first=50,last=60)], provinces={
            "50":dict(army=dict(types=[(5,2),(6,3)]),owner=5),
            "52":dict(army=dict(types=[(7,10)]),hidden=True)})
        with patch.object(map_art,"engine_file",side_effect=AssertionError), \
             patch.object(map_art,"manifest",side_effect=AssertionError):
            png = inspector.lookup("sprite",5)
            self.assertEqual(struct.unpack_from(">II",png,16),(1,1))
            self.assertEqual(png,inspector.lookup("sprite",5,"2"))
            with self.assertRaises(ValueError):
                inspector.lookup("sprite",5,"rider_1")
            data = map_art.army_bundle(info,0)
            end = 4+struct.unpack_from("<I",data)[0]
            self.assertEqual(json.loads(data[4:end]),[[5,3,1,90]])
            self.assertEqual(data[end:],raw)
            self.assertIn(b"[5,128,128]",map_art.flag_bundle(info,0))
            self.assertEqual(game_snapshot.terrain(),b"ready")
            self.assertEqual(game_snapshot.web_asset("map-thrones.png"),b"seats")
            self.assertIn(b"Fire Magic",game_snapshot.web_asset("codex-icons.js"))
            self.assertIsNone(game_snapshot.web_asset("terrain"))

    def test_same_id_update_reaches_battle_data_and_preserves_mods(self):
        self.write(additions=dict(snapshot=True, unit={"1":dict(name="Logrian Slinger",
                            raw=dict(hp="177",basecost="42",rcost="9",F="4"))}))
        self.assertEqual(gamedata.units()[1].hp,177)
        self.assertEqual(gamedata.units()[1].gold,42)
        self.assertEqual(gamedata.units()[1].paths[0],4)
        self.assertIn(14130,gamedata.units())


class ConversionTests(unittest.TestCase):
    def test_labels_cannot_cross_directories_or_borrow_unrelated_neighbour_text(self):
        data = (b"\0:Blacksteel Sword\0A simple sword.\0:Pillar of Truths\0The item.\0:era1 Abysia"
                b"\0:Minister of Magic\0A minister.\0:mon59\0The longbowmen of Man.\0:ab Dragon mastery"
                b"\0:Well of Misery\0The spell.\0:Storm\0:Sunlight\0The sunny sky."
                b"\0getspldscr: bad splnr\0")
        text = books.descriptions(data)
        self.assertEqual(text["item"]["Pillar of Truths"],"The item.")
        self.assertNotIn("Pillar of Truths",text["spell"])
        self.assertNotIn("Storm",text["spell"])
        self.assertEqual(text["unit"]["mon59"],"The longbowmen of Man.")
        self.assertFalse(any(books.descriptions(data[:90]).values()))
        # A linker can keep all six section anchors but separate the text.
        self.assertFalse(any(books.verified_texts(data).values()))

    def test_raw_item_frame_is_checked_cropped_and_indexed_by_group(self):
        data = (b"TCSF"+struct.pack(">HH",1,3)+bytes(4)
                + struct.pack(">BB2xI4x",3,1,28)+b"\xff"*4+struct.pack(">3H",0,0xf800,0))
        directory = inspector_game.sprite_groups(data)
        expected = inspector_game.rgba_png(1,1,b"\xff\0\0\xff")
        self.assertEqual(builder.item_png(data,directory,0),expected)
        for broken, index in ((data[:-1],0),(data,1),(data,1000)):
            with self.assertRaises(ValueError):
                builder.item_png(broken,directory,index)

    def test_an_updated_item_loses_removed_abilities_and_old_requirements(self):
        raw = books.item(dict(id=318,name="Burning Pearl",path1=3,pathlevel1=2,
                 path2=-1,pathlevel2=0,construction_level=5,weapon=0,armor=0,slot=8,
                 attrs=[(198,7),(1057,3),(278,88)],flags_hex="0x2",
                 itemspell="",battle_spell="Rain",battle_trigger="start"),
                 dict(weapon="5",secondarypath="A",secondarylevel="2",str="4",
                      restricted1="32",restricted2="5",autocombatspell="Howl"))
        self.assertEqual((raw["mainpath"],raw["mainlevel"],raw["constlevel"]),("E","2","5"))
        self.assertEqual((raw["fireres"],raw["att"],raw["luck"]),("7","3","1"))
        self.assertEqual((raw["restricted1"],raw["startbattlespell"]),("88","Rain"))
        for k in ("weapon","secondarypath","secondarylevel","str","restricted2","autocombatspell"):
            self.assertNotIn(k,raw)

    def test_fixed_paths_random_rolls_and_summons_follow_updated_tables(self):
        raw = {"D":"3","nbr3":"10","mask3":"256","link3":"1","rand3":"20"}
        books.update_magic(raw, [(0,2),(3712,200),(3712,10),(3712,10)])
        self.assertEqual(raw["F"],"2")
        self.assertNotIn("D",raw)
        self.assertEqual(inspector.random_picks(raw),[
            dict(paths="FWES",chance=100,rolls=1,levels=2),
            dict(paths="FWES",chance=10,rolls=2,levels=1)])
        unit = dict(summonedBy=[],summoned=False)
        row = dict(id=1901,name="New Spell",school=2,researchlevel=7,path1=4,path2=-1,
                   pathlevel1=3,pathlevel2=0,precision=2,gemcost=4,fatiguecost=0,
                   effects_count=2,next_spell=0,effect_number=1,ritual=1,raw_argument=4510,
                   range_base=0,range_per_level=0,area_base=0,area_per_level=0,area_battlefield_pct=None,
                   attrs=[(278,61)],mask_raw="0x11",mask2_raw="0x0")
        record = books.spell_record(row,{}, {},{"1":"Summon"},{4510:unit},{"61":"MA Marignon"})
        self.assertEqual((record["paths"],record["nations"],record["summons"]),({"S":3},[61],[4510]))
        self.assertEqual(unit,dict(summonedBy=[1901],summoned=True))
        self.assertEqual(record["raw"]["gemcost"],"4")

    def test_intrinsic_resistances_and_equipment_size_follow_the_template(self):
        raw = {"coldres":"25", "ressize":"8"}
        data = dict(flags_hex=hex((1<<7)|(1<<18)|(1<<10)|(1<<5)), size=9,
                    attrs=[(198,50),(201,-5),(200,5)])
        books.unit_bonuses(raw, data)
        self.assertEqual(raw,dict(heat="3",fireres="60",coldres="-5",shockres="15",
                                  poisonres="30",ressize="9"))
        books.unit_bonuses(raw,dict(data,attrs=[(265,4)],flags_hex="0x0"))
        self.assertEqual(raw,{"ressize":"4"})

    def test_incomplete_tga_or_unsupported_table_is_not_published(self):
        img = struct.pack("<BBB9xHHBB",0,0,10,3,1,24,0)+b"\x82\x10\x20\x30"
        builder.validate_texture(img,"sample")
        for broken in (img[:-1],img[:-4]+b"\x83\x10\x20\x30"):
            with self.assertRaises(ValueError):
                builder.validate_texture(broken,"sample")
        with self.assertRaises(ValueError):
            books.read_tables(bytes(2048))

    def test_when_present_all_snapshot_sections_are_readable(self):
        if not game_snapshot.FILE.is_file():
            # Portable source checkouts also run all conversion tests.
            return
        meta = game_snapshot.manifest()
        self.assertTrue(meta)
        builder.validate(game_snapshot.FILE,meta)
        self.assertEqual(len(game_snapshot.document("records")["items"])-1,len(inspector.items()))
        self.assertIn("41",game_snapshot.document("magic"))
        for name in game_snapshot.IMAGES:
            if name == "map-sites.png" and not meta["counts"].get("site_markers"):
                self.assertTrue((desktop_web.STATIC / name).read_bytes().startswith(b"\x89PNG"))
                continue
            self.assertTrue(game_snapshot.web_asset(name).startswith(b"\x89PNG"))
        self.assertTrue(game_snapshot.web_asset("codex-help.js").startswith(b"const CodexHelp = "))
        self.assertIsNone(game_snapshot.web_asset("manifest"))
        for kind in ("sprite","item","path","gem"):
            self.assertTrue(inspector.lookup(kind,1).startswith(b"\x89PNG"))
        if meta["counts"].get("sites"):
            self.assertEqual(len(game_snapshot.document("sites")), meta["counts"]["sites"])
            self.assertTrue(inspector.lookup("sitepic",1).startswith(b"\x89PNG"))
            self.assertEqual(json.loads(inspector.lookup("site",1))["id"], 1)
