"""Small, engine-free checks of the boundaries between saves and results."""
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena import archive_manage, arena_maps, chronicle, lineage, plan_editor, plans, savecrc
from dom6arena.jobs.files import dump


def header(name, uid=73):
    raw = b"\1\2\4DOM" + struct.pack("<4x5I8x", 641, 2, 1, uid, 88)
    return savecrc.fix(raw + bytes(c ^ 79 for c in name.encode() + b"\0") + bytes(20))


class PlanLibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.entry = "Plan261225_12345678"
        self.game = "Arena261225_12345678_001"
        self.folder = plans.directory(self.root, self.entry)
        self.save = self.folder / "savedgames" / self.game
        self.save.mkdir(parents=True)
        (self.folder / "maps").mkdir()
        (self.folder / "mods").mkdir()
        (self.save / "ftherlnd").write_bytes(header(self.game))
        (self.save / "player.trn").write_bytes(header(self.game))
        self.orders = self.save / "player.2h"
        self.orders.write_bytes(b"initial")
        self.data = dict(world=dict(game=self.game, format=1, deployment={}),
                         settings=dict(mode="prebattle", player=dict(nation=88), enemy=dict(nation=6)),
                         battles={"Source": []})
        plans.update_world(self.folder, self.data, initial=True)

    def test_edit_fork_and_undo_preserve_old_versions(self):
        freeze = lambda: plans.freeze(self.folder, plans.record(self.folder))
        first = freeze()
        self.assertEqual(first, freeze())
        session = self.folder / ".edit"
        key = plans.pack_world(self.save, session / "before.zip")
        dump(session / "session.json", {"hash": key, "pid": 0})
        self.orders.write_bytes(b"new tactics")
        self.assertFalse(plan_editor.editing(self.folder))
        self.assertEqual(freeze()["number"], 2)
        with self.assertRaisesRegex(ValueError, "已变更"):
            plans.freeze(self.folder, self.data, key)
        for version, expected in [(1, b"initial"), (None, b"new tactics")]:
            entry = plans.branch(self.root, self.entry, {"title": "另一种布阵"}, version)
            folder = plans.directory(self.root, entry)
            self.assertEqual((folder / "savedgames" / self.game / self.orders.name).read_bytes(), expected)
            self.assertEqual(plans.record(folder)["settings"]["parent_revision"], version or 2)
        plan_editor.undo(self.root, self.entry)
        self.assertEqual(self.orders.read_bytes(), b"initial")
        self.assertEqual(first, freeze())
        self.assertEqual(len(plans.versions(self.folder)), 2)

    def test_trim_protection_and_reparenting(self):
        child = plans.branch(self.root, self.entry, {"title": "保留"})
        result = self.game[:-4]
        job = self.root / "results" / result
        (job / "replays").mkdir(parents=True)
        (job / "replays" / "save.zip").write_bytes(b"zip")
        row = dict(player=88, enemy=6, game=self.game, attempt=1)
        data = dict(settings=dict(self.data["settings"], mode="auto", parent=child),
                    battles={"Source": [row]})
        dump(job / "batch_results.json", data)
        trim = dict(mode="trim", entries=[result])
        preview = archive_manage.manage(self.root, trim)
        self.assertEqual(preview["bytes"], 3)
        chronicle.write_notes(job, {"stars": [self.game]})
        with self.assertRaisesRegex(ValueError, "收藏"):
            archive_manage.manage(self.root, dict(trim, confirm=preview["token"]))
        with self.assertRaisesRegex(ValueError, "已改变"):
            archive_manage.manage(self.root, dict(trim, confirm=preview["token"], include_stars=True))
        trim.update(include_stars=True)
        archive_manage.manage(self.root, dict(trim, confirm=archive_manage.manage(self.root, trim)["token"]))
        self.assertFalse((job / "replays").exists())
        delete = dict(mode="delete", entries=[self.entry])
        with self.assertRaisesRegex(ValueError, "收藏"):
            archive_manage.manage(self.root, dict(delete, descendants=True))
        preview = archive_manage.manage(self.root, delete)
        self.assertEqual(preview["moved"], 1)
        archive_manage.manage(self.root, dict(delete, confirm=preview["token"]))
        self.assertFalse(self.folder.exists())
        self.assertTrue((job / "batch_results.json").exists())
        folder = plans.directory(self.root, child)
        self.assertIsNone(plans.record(folder)["settings"]["parent"])
        self.assertTrue(plans.branch(self.root, child, {"title": "继续修改"}))

    def test_shared_map_only_replaces_identical_images(self):
        folder = self.folder / "maps" / self.game
        folder.mkdir()
        for suffix in arena_maps.SUFFIXES:
            (self.root / ("ww21duel" + suffix)).write_bytes(b"base")
        surface = folder / (self.game + ".d6m")
        cave = folder / (self.game + "_plane2.d6m")
        surface.write_bytes(b"base")
        cave.write_bytes(b"mine")
        with patch.object(arena_maps, "ROOT", self.root):
            arena_maps.compact(folder)
            self.assertFalse(surface.exists())
            self.assertEqual(cave.read_bytes(), b"mine")
            arena_maps.expand(folder)
            self.assertEqual(surface.read_bytes(), b"base")
            self.assertEqual(cave.read_bytes(), b"mine")

    def test_advanced_export_skips_backup_without_hiding_a_new_game(self):
        lineage.write_backup(self.save, self.game, dict(turn=18, lineage=[]))
        (self.save / (self.game + ".map")).touch()
        self.assertTrue(lineage.is_copy(self.save, header("Renamed")))
        self.assertFalse(lineage.is_copy(self.save, header("Renamed", uid=74)))
