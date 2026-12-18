"""Exercise exported saves and the archive tree without a running game."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena import chronicle, desktop_backup, lineage, savecrc


def turn(game="Bananas", number=38, uid=123, nation=88):
    header = b"\1\2\4DOM" + struct.pack("<4x5I8x", 641, number, 1, uid, nation)
    return savecrc.fix(header + bytes(c ^ 79 for c in game.encode() + b"\0") + bytes(10))


class LineageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "out"
        self.out.mkdir()
        self.saves = Path(temp.name) / "game/savedgames"

    def job(self, serial, raw, folder=None, parent=None):
        job = self.out / f"Arena261215_{serial:08d}"
        game = job.name + "_001"
        (job / "source").mkdir(parents=True)
        (job / "source/nation.trn").write_bytes(raw)
        name = folder.name if folder else "Bananas"
        settings = dict(mode="prebattle", attacker="player", terrain="plains", count=1,
                        player=dict(nation=88, picks=[]), enemy=dict(nation=6, picks=[]), mods=[],
                        turn_name="nation.trn", parent=parent)
        if folder:
            settings["lineage"] = lineage.from_save(folder, raw)
            settings["source_turn"] = int.from_bytes(raw[14:18], "little")
        row = dict(mode="prebattle", game=game, turn=2, attempt=1, player=88, enemy=6)
        (job / "batch_results.json").write_text(json.dumps(dict(settings=settings, battles={name: [row]})))
        save, maps = job / "savedgames" / game, job / "maps" / game
        save.mkdir(parents=True)
        maps.mkdir(parents=True)
        for nation in (88, 6):
            raw = turn(game, 2, serial, nation)
            (save / f"{nation}.trn").write_bytes(raw)
            (save / f"{nation}.2h").write_bytes(savecrc.fix(raw[:18] + bytes(4) + raw[22:]))
        (save / "ftherlnd").write_bytes(turn(game, 2, serial))
        for ext in (".map", ".d6m"):
            (maps / (game + ext)).write_bytes(b"map")
        return job

    def export(self, job, name):
        desktop_backup.copy_prebattle(self.out, job.name + "_001", self.saves, name)
        return self.saves / name

    def tree(self):
        result = chronicle.catalog(self.out)
        self.assertEqual(result["skipped"], 0)
        rows = {item["id"]: item for item in result["entries"]}
        folders = result["folders"]
        for key in rows:
            seen = set()
            while key:
                self.assertNotIn(key, seen)
                seen.add(key)
                key = rows[key]["tree_parent"] if key in rows else folders[key]["parent"]
        return rows, folders

    def test_turns_nations_and_duplicate_game_names(self):
        a = self.job(1, turn())
        b = self.job(2, turn(nation=6))
        c = self.job(3, turn(number=35))
        d = self.job(4, turn(uid=999))
        rows, folders = self.tree()
        self.assertEqual(rows[a.name]["tree_parent"], rows[b.name]["tree_parent"])
        self.assertNotEqual(rows[a.name]["tree_parent"], rows[c.name]["tree_parent"])
        self.assertEqual(rows[a.name]["campaign"], rows[c.name]["campaign"])
        self.assertNotEqual(rows[a.name]["campaign"], rows[d.name]["campaign"])
        self.assertEqual(folders[rows[c.name]["tree_parent"]]["turn"], 35)

    def test_nested_export_and_missing_ancestor(self):
        root = self.job(1, turn())
        backup = self.export(root, "Alpha")
        child = self.job(2, (backup / "88.trn").read_bytes(), backup)
        branch = self.export(child, "Alpha2")
        leaf = self.job(3, (branch / "6.trn").read_bytes(), branch)
        rows, folders = self.tree()
        self.assertEqual(folders[rows[child.name]["campaign"]]["parent"], root.name)
        self.assertEqual(folders[rows[leaf.name]["campaign"]]["parent"], child.name)
        metadata = (branch / lineage.METADATA).read_text()
        self.assertNotIn(str(self.saves), metadata)
        self.assertEqual([n["name"] for n in json.loads(metadata)["lineage"]], ["Bananas", "Alpha", "Alpha2"])
        self.assertFalse((root / "savedgames" / (root.name + "_001") / lineage.METADATA).exists())
        child.rename(self.out / "removed")
        (leaf / "source/nation.trn").unlink()
        rows, folders = self.tree()
        group = folders[rows[leaf.name]["campaign"]]["parent"]
        self.assertEqual(folders[group]["turn"], 2)
        self.assertEqual(folders[folders[group]["parent"]]["name"], "Alpha")

    def test_reusing_a_backup_name_does_not_merge_copies(self):
        job = self.job(1, turn())
        first = self.export(job, "Same")
        before = (first / lineage.METADATA).read_bytes()
        with self.assertRaises(ValueError):
            self.export(job, "Same")
        self.assertEqual((first / lineage.METADATA).read_bytes(), before)
        a = self.job(2, (first / "88.trn").read_bytes(), first)
        first.rename(self.saves / "Renamed")
        second = self.export(job, "Same")
        b = self.job(3, (second / "88.trn").read_bytes(), second)
        c = self.job(4, (second / "88.trn").read_bytes(), self.saves / "Renamed")
        rows, _ = self.tree()
        self.assertNotEqual(rows[a.name]["campaign"], rows[b.name]["campaign"])
        self.assertEqual(rows[a.name]["campaign"], rows[c.name]["campaign"])

    def test_plan_copies_share_a_world_but_have_separate_branches(self):
        plan = self.out / "Plan261215_99ab1234"
        plan.mkdir()
        path = plan / "plan.json"
        path.write_text('{"settings": {"terrain": "plains"}}')
        self.assertIsNone(desktop_backup.prepared_game(self.out, plan.name))
        job = self.job(1, turn(), parent=plan.name)
        manifest = job / "batch_results.json"
        data = json.loads(manifest.read_text())
        data["settings"]["plan_digest"] = chronicle.plan_digest(self.out, plan.name)
        manifest.write_text(json.dumps(data))
        chronicle.write_notes(plan, dict(title="新标题", tags="", notes=""))
        game = desktop_backup.prepared_game(self.out, plan.name)
        self.assertEqual(game, job.name + "_001")
        for name in ("Alpha", "Beta"):
            desktop_backup.copy_prebattle(self.out, game, self.saves, name, plan=plan.name)
        first, second = self.saves / "Alpha", self.saves / "Beta"
        self.assertEqual((first / "ftherlnd").read_bytes(), (second / "ftherlnd").read_bytes())
        self.assertNotEqual((first / lineage.METADATA).read_bytes(), (second / lineage.METADATA).read_bytes())
        (first / "88.trn").write_bytes(b"modified")
        self.assertEqual((second / "88.trn").read_bytes(), (job / "savedgames" / game / "88.trn").read_bytes())
        with self.assertRaisesRegex(ValueError, "同名"):
            desktop_backup.check_destination(self.saves, "Alpha")
        path.write_text('{"settings": {"terrain": "forest"}}')
        self.assertIsNone(desktop_backup.prepared_game(self.out, plan.name))
        with self.assertRaisesRegex(ValueError, "方案不符"):
            desktop_backup.copy_prebattle(self.out, game, self.saves, "Third", plan=plan.name)
        self.assertFalse((self.saves / "Third").exists())

    def test_legacy_backup_requires_matching_turn_identity(self):
        root = self.job(1, turn())
        game = root.name + "_001"
        raw = turn(game, 2, 1)
        old = self.job(2, raw, self.saves / "OldCopy")
        wrong = self.job(3, turn(game, 2, 99), self.saves / "OldCopy")
        rows, folders = self.tree()
        self.assertEqual(folders[rows[old.name]["campaign"]]["parent"], root.name)
        self.assertIsNone(folders[rows[wrong.name]["campaign"]]["parent"])

    def test_stale_or_corrupt_metadata_and_forged_cycle(self):
        backup = self.export(self.job(1, turn()), "Alpha")
        for header in (turn("Other"), turn(uid=998)):
            self.assertEqual(len(lineage.from_save(backup, header)), 1)
        (backup / lineage.METADATA).write_text("{")
        self.assertEqual(len(lineage.from_save(backup, (backup / "6.trn").read_bytes())), 1)
        a = self.job(2, turn(), parent="Arena261215_00000003")
        b = self.job(3, turn(), parent=a.name)
        rows, _ = self.tree()
        self.assertIn(b.name, rows)

    def test_rerun_belongs_to_original_not_unrelated_turn(self):
        parent = self.job(1, turn())
        rerun = self.job(2, turn(), parent=parent.name)
        unrelated = self.job(3, turn(number=37), parent=parent.name)
        rows, folders = self.tree()
        self.assertEqual(rows[rerun.name]["tree_parent"], parent.name)
        self.assertEqual(folders[rows[unrelated.name]["tree_parent"]]["turn"], 37)


if __name__ == "__main__":
    unittest.main()
