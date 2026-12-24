"""Province-local filters, preview and deployment without any game files."""
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena.arena import army_writer, commander_io, god_records
from dom6arena.jobs import trial
from dom6arena import deployment, gamedata, moddata, roster


def commander(name, squad, spell=0):
    tail = bytearray(commander_io.COM_TAIL)
    struct.pack_into("<H", tail, commander_io.T_SPELL_SCRIPTS, spell)
    return {"name": name, "tail": tail, "slots": [squad] + [0xffffffff] * 4}


class RosterTests(unittest.TestCase):
    def test_map_orders_only_from_current_saved_commander(self):
        com = commander("Kel", 12)
        # The default .trn fallback must not inherit an old strategic order.
        raw = commander_io.com_record(3, "Kel", 17, [], com["tail"])
        start = bytearray(raw)
        start[-commander_io.COM_TAIL + commander_io.T_ORDER] = 32
        for orders in (None, b"no matching commander"):
            fallback = commander_io.source_com(orders, bytes(start), 17)
            self.assertIsNotNone(fallback)
            self.assertIsNone(deployment.turn_order(fallback, 203))
        self.assertEqual(deployment.turn_order(commander_io.source_com(raw, bytes(start), 17), 203),
                         {"code": 0})
        self.assertEqual(deployment.turn_order(commander_io.source_com(bytes(start), raw, 17), 203),
                         {"code": 32})
        self.assertIsNone(deployment.turn_order(None, 203))

    @patch.object(deployment.trn_parse, "province_max", return_value=450)
    def test_only_movement_uses_the_shared_order_argument_as_destination(self, limit):
        com = dict(commander("Kel", 12), from_orders=True)
        for code, value, destination in [(1, 203, 203), (46, 261, 261), (2, 109, 109),
                                         (2, 222, None), (2, 0, None), (1, -1, None), (46, 451, None),
                                         (4, 203, None), (11, 187, None), (3, 203, None), (32, 12, None),
                                         (255, 222, None)]:
            with self.subTest(code=code, value=value):
                com["tail"][commander_io.T_ORDER] = code
                struct.pack_into("<i", com["tail"], commander_io.T_PROV, value)
                result = deployment.turn_order(com, 222)
                self.assertEqual(result["code"], code)
                self.assertEqual(result.get("destination"), destination)

    def test_clear_only_known_blank_personal_orders(self):
        cases = [([-1]*5, 0), ([-1]*5, 5), ([0]+[-1]*4, 0), ([-1]*4+[1264], 0)]
        cases.extend(([action]*5, 0) for action in range(-6, -1))
        rows = []
        for i, (orders, stance) in enumerate(cases):
            com = commander("Mage", 40+i)
            struct.pack_into("<5h", com["tail"], 112, *orders)
            com["tail"][140] = 17  # move order is independent
            com["tail"][174] = stance
            self.assertTrue(commander_io.com_tail_ok(com["tail"]))
            rows.append((322, com, None))
        rows.extend([(441, None, 40), (322, None, None)])
        ids = [(kind, i) for i, (kind, _, _) in enumerate(rows)]
        ids[-1] = (322, None)  # report without a personal record
        units = deployment.describe(rows, ids)["units"]
        self.assertEqual([u["id"] for u in units if u.get("idle")], [0])
        self.assertTrue(units[0]["formed"])
        self.assertEqual(units[1]["stance"], 5)
        self.assertEqual(units[2]["orders"][0], 0)
        self.assertEqual(units[3]["script"], [1264])
        self.assertNotIn("orders", units[-1])

    def test_circle_membership_includes_troops_and_local_master_corrections(self):
        kinds = [538, 3161, 3164, 3220, 3162, 3163, 3221, 3222, 3228, 1367, 3869, 464, 1368]
        roles = ["comslave"]*4 + ["commaster"]*5 + ["chorusslave"]*2 + ["chorusmaster"]*2
        rows = [(k, None, None) for k in kinds]
        troops = deployment.describe(rows, [(k, n) for n, k in enumerate(kinds)])["units"]
        self.assertEqual([u["roles"] for u in troops], [{role: ["trait"]} for role in roles])
        self.assertEqual(deployment.circle_roles(441, [], None), {})
        self.assertEqual(deployment.circle_roles(1367, [285, 285], None),
                         {"chorusslave": ["trait", "script"]})

    def test_six_script_roles_and_duplicate_entry_sources(self):
        for master, slave, circle in [(1263,1264,"com"), (1381,1382,"sabbath"), (284,285,"chorus")]:
            self.assertEqual(deployment.circle_roles(322, [master, master], None), {circle+"master":["script"]})
            self.assertEqual(deployment.circle_roles(322, [slave], None), {circle+"slave":["script"]})
        com = commander("Initiate", 42)
        tail = com["tail"]
        struct.pack_into("<5H", tail, 0, 96, 224, 367, 368, 398)
        struct.pack_into("<5h", tail, 112, 1264, 1264, -1, -1, -1)
        self.assertEqual(deployment.circle_roles(441, [], deployment.loadout(tail, {})), {})
        tail[134] = 1
        unit = deployment.describe([(538, com, None)], [(538, 2)])["units"][0]
        self.assertEqual(unit["roles"], {"comslave":["trait","item","script"], "commaster":["item"],
                                         "sabbathslave":["item"], "sabbathmaster":["item"]})
        kit = deployment.loadout(tail, {398:"Unrelated mod item"})
        self.assertNotIn("sabbathslave", deployment.circle_roles(441, [], kit))

    def test_mod_inherits_and_adds_entrance_roles_without_changing_source(self):
        self.addCleanup(moddata.reset)
        with tempfile.TemporaryDirectory() as root:
            mod = Path(root) / "roles.dm"
            mod.write_text('#newmonster 19995\n#copystats 1368\n#sabbathslave\n#end\n'
                           '#selectmonster 441\n#sabbathmaster\n#end\n')
            moddata.apply([mod.name], {mod.name:[mod]})
            self.assertEqual(gamedata.units()[19995].circle_traits, {"chorusmaster", "sabbathslave"})
            self.assertEqual(gamedata.units()[1368].circle_traits, {"chorusmaster"})
            self.assertEqual(deployment.circle_roles(441, [], None), {"sabbathmaster":["trait"]})
            moddata.reset()
            self.assertEqual(deployment.circle_roles(441, [], None), {})

    def test_personal_equipment_and_all_gem_slots(self):
        tail = commander("Pearl", 42, spell=951)["tail"]
        struct.pack_into("<4H", tail, 0, 22, 0, 65535, 318)
        struct.pack_into("<H", tail, 44, 318)
        tail[130:140] = bytes([0, 1, 0, 0, 3, 0, 0, 2, 0, 1])
        tail[140:152] = bytes([77, 1, 2, 3, 4, 5, 6, 7, 8, 9, 99, 88])
        original = bytes(tail)
        kit = deployment.loadout(tail, {})
        self.assertEqual(kit["items"], [
            dict(id=22, name="Greatsword of Sharpness", type="2-h wpn", count=1),
            dict(id=318, name="Burning Pearl", type="misc", count=2)])
        self.assertEqual(kit["paths"], {"A":1, "S":3, "G":2, "H":1})
        self.assertEqual(kit["gems"], dict(zip("FAWESDNGB", range(1, 10))))
        self.assertEqual(tail, original)

    def test_mod_item_and_missing_reference(self):
        with tempfile.TemporaryDirectory() as root:
            mod = Path(root) / "items.dm"
            mod.write_text('#selectitem 318\n#name "Ice Pearl"\n#end\n'
                           '#newitem 1321\n#name "New Relic"\n#end\n')
            names = moddata.parse([mod]).items
        tail = commander("Smith", 10)["tail"]
        struct.pack_into("<3H", tail, 0, 318, 1321, 1322)
        items = deployment.loadout(tail, names)["items"]
        self.assertEqual([i["name"] for i in items], ["Ice Pearl", "New Relic", "物品 #1322"])
        self.assertTrue(all(not i["type"] for i in items))
        com = commander("Smith", 10)
        com["tail"] = tail
        result = deployment.describe([(322, com, None)], [(322, 1)], item_names=names)
        self.assertEqual(result["itemNotes"], {})

    def test_gear_and_unknown_loadout_are_distinct(self):
        rows = [(322, commander("King", 40), None), (322, None, None), (441, None, 40)]
        result = deployment.describe(rows, [(322, 9), (322, None), (441, 12)])
        mage, unknown, troop = result["units"]
        self.assertEqual(mage["loadout"], dict(items=[], paths={}, gems={}))
        self.assertTrue(unknown["commander"])
        self.assertNotIn("loadout", unknown)
        self.assertNotIn("loadout", troop)
        self.assertIn("Coral Glaive", result["standard"][441])

    def test_identity_guards_and_original_order(self):
        identities = [(208, 15), (208, 18), (208, None)]
        key = roster.fingerprint(identities)
        pick = {"province": 222, "selection": {"key": key, "ids": [2, 0]}}
        self.assertEqual(list(roster.selected({}, identities)), [0, 1, 2])
        self.assertEqual(roster.selected(pick, identities), [0, 2])
        with self.assertRaises(ValueError):
            roster.selected(pick, identities[::-1])
        for ids in ([], [-1], [3], [1, 1], [True], ["1"]):
            pick["selection"]["ids"] = ids
            with self.assertRaises(ValueError):
                roster.selected(pick, identities)

    @patch.object(deployment, "unit_name", side_effect=str)
    def test_formation_depends_on_members_not_spell_orders(self, _):
        rows = [(1, commander("Leader", 40), None), (2, None, 40),
                (1, commander("Mage", 41, spell=77), None), (2, None, 0xffffffff)]
        identities = [(kind, i + 90) for i, (kind, _, _) in enumerate(rows)]
        units = deployment.describe(rows, identities)["units"]
        self.assertEqual([u["formed"] for u in units], [True, True, False, False])
        self.assertEqual((units[1]["leader"], units[1]["slot"]), (0, 1))
        self.assertEqual([units[i]["spells"] for i in (0, 2)], [0, 1])
        self.assertEqual(deployment.placements(rows, 0, 222, True)["held"], 2)
        chosen = deployment.placements(rows[1:], 0, 222, False)
        self.assertEqual((chosen["held"], chosen["unplaced"]), (0, 2))
        self.assertEqual([mark["name"] for mark in chosen["marks"]], ["Mage"])

    def test_filtered_map_keeps_source_ids_for_same_name_and_overlapping_positions(self):
        first, second = commander("Twins", 42, 1263), commander("Twins", 56, 1264)
        rows = [(322, first, None), (441, None, 42), (441, None, 56),
                (322, second, None), (441, None, 56), (441, None, 56)]
        ids = [(kind, i+90) for i, (kind, _, _) in enumerate(rows)]
        units = deployment.describe(rows, ids)["units"]
        marks = deployment.placements(rows, 0, 188, True, chosen=[0, 1, 3, 4, 5])["marks"]
        self.assertEqual([(m["leader"], m["ids"]) for m in marks],
                         [(0, [0]), (0, [1]), (3, [3]), (3, [4, 5])])
        self.assertEqual(units[marks[-1]["leader"]]["script"], [1264])
        self.assertEqual([units[i]["uid"] for i in marks[-1]["ids"]], [94, 95])
        self.assertEqual(deployment.placements(rows, 0, 188, False, chosen=[4, 5])["unplaced"], 2)

    def test_rider_and_mount_are_one_choice(self):
        specs = [{"src_uid": 15, "master": 42}, {"src_uid": 17, "master": -1},
                 {"src_uid": 42, "master": -2}]
        self.assertEqual(roster.with_mounts(specs, {42}), [specs[0], specs[2]])
        self.assertEqual(roster.with_mounts(specs, {17}), [specs[1]])

    def test_auto_deploy_moves_all_riders_mounts_and_passengers(self):
        # An elephant carries several units without squad numbers. Linked units
        # can precede their rider in the table. A reserve rider must stay put.
        raw = bytearray(5000)
        links = {1: 6, 2: 4, 3: 4, 5: 4, 6: 4, 8: 7, 10: 9}
        for uid in range(1, 11):
            pos = (uid - 1) * 173
            struct.pack_into("<I", raw, pos + 28, 30 if uid == 4 else trial.EMPTY)
            struct.pack_into("<HH", raw, pos + 36, 4, 4)
            struct.pack_into("<H", raw, pos + 64, 88)
            struct.pack_into("<i", raw, pos + 81, links.get(uid, -2))

        def find_com(data, base, stride, count, uid):
            if uid == 9:
                return uid, 0, 2000, "", [30], b""

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(god_records, "ftherlnd_unit_table", return_value=(0, 173, 10)), \
                patch.object(army_writer, "find_com", side_effect=find_com):
            save = Path(folder)
            world = save / "ftherlnd"
            world.write_bytes(raw)
            moved, leaders, held = trial.deploy(save, 88, 4, 3, None)
            self.assertEqual((moved, leaders, held), ({1, 2, 3, 4, 5, 6, 9, 10}, 1, 2))
            deployed = world.read_bytes()
            for uid in range(1, 11):
                self.assertEqual(struct.unpack_from("<HH", deployed, (uid - 1) * 173 + 36),
                                 (3 if uid in moved else 4, 4))

    def test_manual_reinforcements_do_not_enable_other_unassigned_units(self):
        # One default squad, a manually chosen mage and rider with its mount,
        # an unchosen standalone commander, a loose troop, and a placeholder.
        squads = {1: [30], 3: [], 6: [], 8: []}
        raw = bytearray(5000)
        for uid in range(1, 9):
            pos = (uid - 1) * 173
            struct.pack_into("<I", raw, pos + 28, 30 if uid == 2 else 0xffffffff)
            struct.pack_into("<H", raw, pos + 36, 4)
            struct.pack_into("<H", raw, pos + 64, 88)
            struct.pack_into("<i", raw, pos + 81, 4 if uid == 5 else -1)

        def find_com(data, base, stride, count, uid):
            if uid in squads:
                return uid, 0, 1800 + 250 * uid, "", squads[uid], b""

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(god_records, "ftherlnd_unit_table", return_value=(0, 173, 8)), \
                patch.object(army_writer, "find_com", side_effect=find_com):
            save = Path(folder)
            world = save / "ftherlnd"
            world.write_bytes(raw)
            self.assertEqual(trial.deploy(save, 88, 4, 3, 8), ({1, 2}, 1, 6))
            world.write_bytes(raw)
            self.assertEqual(trial.deploy(save, 88, 4, 3, None, pretender=8),
                             ({1, 2, 8}, 2, 5))
            world.write_bytes(raw)
            moved = trial.deploy(save, 88, 4, 3, 8, {3, 4})
            self.assertEqual(moved, ({1, 2, 3, 4, 5}, 2, 3))
            world.write_bytes(raw)
            with self.assertRaises(ValueError):
                trial.deploy(save, 88, 4, 3, 8, {8})
            self.assertEqual(world.read_bytes(), raw)
            # Without a formed reinforcement a lone soldier cannot initiate a
            # battle. An unaccompanied commander can lead the attack instead.
            squads[1] = []
            with self.assertRaisesRegex(ValueError, "指挥官"):
                trial.deploy(save, 88, 4, 3, 8, {7})
            self.assertEqual(trial.deploy(save, 88, 4, 3, 8, {3, 7}), ({3, 7}, 1, 6))

    def test_unaccompanied_pretender_is_active_but_idle_mage_stays(self):
        rows = [(873, commander("God", 7), None), (208, commander("Mage", 8), None)]
        marks = deployment.placements(rows, 0, 4, True, {0})["marks"]
        self.assertEqual([m["held"] for m in marks], [False, True])

    def test_reserve_is_outside_both_armies_without_filters(self):
        for terrain in ("plains", "sea"):
            req = dict(terrain=terrain, attacker="enemy", turn_name="a.trn")
            for key, nation, path in (("player", 88, "a.trn"), ("enemy", 6, "b.trn")):
                req[key] = dict(nation=nation, research={}, picks=[
                    dict(nation=nation, kind="own", trn=path)])
            config = trial.arena_parameters(req, "Trial", Path("Source"), [])
            self.assertEqual(config["enemy"]["trn"], "b.trn")
            sides = [config[key] for key in ("player", "enemy")]
            for side in sides:
                self.assertNotIn(side["reserve_province"], [s["target_province"] for s in sides])
                if terrain == "plains":
                    self.assertEqual(side["reserve_province"], side["start_province"])

    def test_god_squads_keep_original_slots_and_only_selected_members(self):
        raw = bytearray(3 * 173)
        slots = commander_io.restore_god_squads(raw, 0, 173,
            {"squads": [7], "slots": [0xffffffff, 7] + [0xffffffff] * 3},
            {7: [10, 11, 12]}, {10: 1, 12: 2}, {2}, 100)
        self.assertEqual(slots, [0xffffffff, 101] + [0xffffffff] * 3)
        self.assertEqual(struct.unpack_from("<I", raw, 28)[0], 101)
        self.assertEqual(struct.unpack_from("<I", raw, 173 + 28)[0], 0)

    def test_unicode_names_do_not_truncate_commander_chain(self):
        stride, count = 173, 3
        data = bytearray(count * stride)
        for uid, name in enumerate(("Alice", "Olav Trätälja", "Bob"), 1):
            stored = name.encode().decode("latin1")
            data.extend(commander_io.com_record(uid, stored, uid, [], bytes(commander_io.COM_TAIL)))
        data.extend(bytes(32))
        self.assertEqual(army_writer.find_com(data, 0, stride, count, 3)[0], 3)
        freed = army_writer.scrub_commanders(data, 0, stride, count, {2, 3}, {1})
        self.assertEqual([slot[0] for slot in freed], [2, 3])
