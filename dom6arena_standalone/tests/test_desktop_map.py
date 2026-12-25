"""Small, synthetic D6M and TCSF fixtures. No game data required."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dom6arena import desktop_map as maps, inspector_game, inspector_icons, map_art
from dom6arena.jobs import inspection


class RecipeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.image = Path(temp.name) / "sample.d6m"
        self.text = self.image.with_suffix(".map")
        self.text.write_text("#hwraparound\n#terrain 1 8\n#neighbourspec 1 3 2\n")
        self.entry = dict(image=self.image, map=self.text, first=153, last=155)
        self.recipe()

    def recipe(self, *, wall=maps.CAVE_WALL, ids=(1, 1, 3, 1, 3, 3), tail=1155):
        # ID 2 is an empty cave wall. Its centre belongs to 1.
        self.image.write_bytes(
            struct.pack("<4IQHiI", 0xDB775, 3, 3, 2, 0, 32768, 63, 3)
            + struct.pack("<HHQ", 0, 0, 0)
            + struct.pack("<HHQ", 1, 0, wall)
            + struct.pack("<HHQ", 1, 1, 1 << 59 | 4096)
            + struct.pack("<6h", 0, -32000, 41, 123, -9, 16)
            + struct.pack("<6HI", *ids, tail))

    def test_layers_use_same_top_down_coordinates_and_global_ids(self):
        plane = maps.Plane.read(self.image, 153, self.text)
        self.assertEqual(plane.at(1, 0), 155)
        self.assertEqual(plane.at(1, 1), 153)
        self.assertIsNone(plane.at(-1, 0))
        self.assertEqual(list(plane.heights), [123, -9, 16, 0, -32000, 41])
        self.assertEqual(plane.wrap, (True, False))
        self.assertEqual(plane.min_distance, 63.5)
        self.assertEqual(plane.connections, [(1, 3, 2)])
        indexed = maps.terrain_anchors(self.image, self.text, 153)
        self.assertEqual(indexed[153].mask, 8)
        self.assertEqual(indexed[154].mask, maps.CAVE_WALL)
        self.assertEqual(indexed[155].mask, 1 << 59 | 4096)
        self.assertEqual(plane.anchors[2][2], indexed[155].mask)

    def test_independent_scout_uses_local_population_and_current_observer_only(self):
        self.text.write_text("#setland 3\n#population 11939\n")
        anchors = maps.terrain_anchors(self.image, self.text, 153)
        report = dict(units=[dict(id=18, count=20)])
        provinces = {"153": dict(owner=61, scout_report=report), "154": dict(hidden=True, scout_report=report),
                     "155": dict(owner=None, scout_report=report, population=12040)}
        locations = {155: ("", "", (0, 1334, 65535), 1, None)}
        raw = bytes(38) + b"TestO" + b"\0\x021\0\0\x02\x01\0" + bytes([8]) + bytes(22) + b"\x03\0"
        inspection.independent_context(raw, provinces, anchors, locations)
        self.assertNotIn("independent", provinces["153"])
        self.assertNotIn("independent", provinces["154"])
        self.assertEqual(provinces["155"]["independent"], dict(
            era=3, strength=8, vp=1, original=hex(1 << 59 | 4096), initial=11930, sites=[1334]))

    def test_surface_and_caves_in_separate_roots_keep_save_priority(self):
        save = self.image.parent
        installed = save / "other" / "maps"
        installed.mkdir(parents=True)
        for folder, name in ((save, "under"), (installed, "under"), (installed, "surface")):
            (folder / (name + ".map")).write_bytes(
                b'-- \xff\n#imagefile "' + name.encode() + b'.d6m"\n')
            (folder / (name + ".d6m")).touch()

        def entry(name, first, last):
            return (bytes(b ^ 79 for b in name + b".d6m\0")
                    + struct.pack("<BII", 3, first, last))

        raw = entry(b"surface", 1, 152) + entry(b"under", 153, 254)
        with patch.object(inspection, "map_roots", return_value=[save, installed]):
            planes = inspection.map_assets(save, raw)
        self.assertEqual([(p["first"], p["last"]) for p in planes], [(1, 152), (153, 254)])
        self.assertEqual(Path(planes[0]["image"]), installed / "surface.d6m")
        self.assertEqual(Path(planes[1]["map"]), save / "under.map")

    def test_only_empty_walls_may_lack_a_matching_pixel(self):
        for kwargs in (dict(wall=4096), dict(ids=(1, 1, 3, 2, 3, 3))):
            self.recipe(**kwargs)
            with self.assertRaisesRegex(ValueError, "锚点"):
                maps.Plane.read(self.image, 153, self.text)
        self.recipe(ids=(1, 1, 3, 4, 3, 3))
        with self.assertRaisesRegex(ValueError, "越界"):
            maps.Plane.read(self.image, 153, self.text)
        self.recipe(tail=0)
        with self.assertRaisesRegex(ValueError, "尾部"):
            maps.Plane.read(self.image, 153, self.text)

    def test_fallback_cannot_pick_or_highlight_unknown_or_solid_rock(self):
        self.recipe(ids=(1, 2, 3, 1, 3, 3))
        plane = maps.Plane.read(self.image, 153, self.text)
        view = {"153": {"hidden": True, "owner": 5},
                "155": {"terrain_bits": hex(maps.UNKNOWN | 4), "terrain": "sea"}}
        self.assertEqual(plane.at(0, 1), 153)
        for x in range(3):
            self.assertIsNone(plane.at(x, 1, view))
        painted = plane.paint(3, 2, (0, 0), 1, view, {153: "#ffffff", 154: "#ffffff"})
        self.assertEqual(painted.split(b"\n", 3)[-1], bytes(maps.rgb(maps.TERRAIN["wall"][2])) * 6)

    def test_binary_header_uses_live_mask_and_never_restores_hidden_ground(self):
        mask = 1 << 62 | 136
        info = {"planes": [self.entry], "provinces": {
            "153": dict(terrain="forest+freshwater", terrain_bits=hex(mask), field={"cold": 2}),
            "155": dict(hidden=True, terrain="forest", field={"cold": 1}),
        }}
        data = maps.plane_payload(info, 0, "abc")
        end = 4 + struct.unpack_from("<I", data)[0]
        header = json.loads(data[4:end])
        self.assertEqual(header["art"], "abc")
        self.assertEqual(header["anchors"], [
            [0, 1, ["forest", "freshwater"], hex(mask), 2],
            [1, 1, ["wall"], hex(maps.CAVE_WALL), 0],
            [1, 0, ["unknown"], hex(maps.UNKNOWN), 0]])
        self.assertEqual(header["connections"], [])
        self.assertEqual(struct.unpack("<6H6h", data[end:]), (1, 3, 3, 1, 1, 3, 123, -9, 16, 0, -32000, 41))
        del info["provinces"]["155"]
        data = maps.plane_payload(info, 0)
        header = json.loads(data[4:4 + struct.unpack_from("<I", data)[0]])
        self.assertEqual(header["connections"], [[1, 3, 2]])
        self.assertEqual(header["anchors"][2][2], ["cave"])
        with self.assertRaisesRegex(ValueError, "位面"):
            maps.plane_payload(info, -1)
        self.entry["last"] = 156
        with self.assertRaisesRegex(ValueError, "省份数"):
            maps.plane_payload(info, 0)

    def test_opt_in_relief_preserves_visible_changes_and_walls_without_editing_visibility(self):
        info = {"planes": [self.entry], "provinces": {
            "153": dict(terrain="forest", terrain_bits=hex(128), field={"cold": 3}),
            "154": dict(hidden=True),
            "155": dict(hidden=True, terrain="forest", field={"cold": 2}),
        }}
        normal = maps.plane_payload(info, 0)
        data = maps.plane_payload(info, 0, relief=True)
        header = json.loads(data[4:4 + struct.unpack_from("<I", data)[0]])
        self.assertEqual(header["anchors"], [
            [0, 1, ["forest"], hex(128), 3],
            [1, 1, ["wall"], hex(maps.CAVE_WALL), 0],
            [1, 0, ["cave"], hex(1 << 59 | 4096), 0]])
        self.assertEqual(header["connections"], [[1, 3, 2]])
        self.assertEqual(maps.plane_payload(info, 0), normal)


class MapArtTests(unittest.TestCase):
    def test_only_strategic_fort_frames_from_the_v4_misc_pack_are_served(self):
        # Eighteen 128x128 frames with a single opaque pixel at a unique offset.
        start = 12 + 18 * 12 + 4
        pack = (b"TCSF" + struct.pack(">HH", 18, 4) + bytes(4)
                + b"".join(struct.pack(">BB6xI", 128, 128, start + 8*i) for i in range(18))
                + b"\xff"*4
                + b"".join(struct.pack(">HHBBH", 0, 1, i, 1, 0xf800) for i in range(18)))
        with self.assertRaises(ValueError):
            inspector_icons.frame(pack, 14)  # status icons still have the original size bound
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "bg_plain.tga").write_bytes(b"TGA")
            for damaged in (False, True):
                data = bytearray(pack)
                if damaged:
                    data[start + 8*15 + 1] = 2  # invalid alpha mode for one frame
                (root / "misc.trs").write_bytes(data)
                with patch.object(map_art, "engine_file"), patch.object(map_art, "current") as host:
                    host.return_value.assets.return_value = root
                    source = map_art.manifest("game")
                self.assertIn("misc.trs", [file[0] for file in source[1]])
                map_art.bundle.cache_clear()
                payload = map_art.bundle(*source)
                end = 4 + struct.unpack_from("<I", payload)[0]
                frames = [14, 16, 17] if damaged else [14, 15, 16, 17]
                self.assertEqual(json.loads(payload[4:end]), {
                    "textures": [["plain", 3]], "sprites": [], "forts": [[i, 128, 128] for i in frames]})
                self.assertEqual(payload[end:end+3], b"TGA")
                pixels = payload[end+3:]
                self.assertEqual(len(pixels), len(frames) * 128 * 128 * 4)
                for index, frame in enumerate(frames):
                    offset = 4 * (128 * 128 * index + frame)
                    self.assertEqual(pixels[offset:offset+4], bytes([255, 0, 0, 255]))

    def test_frame_padding_retained_for_map_only(self):
        pack = (b"TCSF" + struct.pack(">H", 1) + bytes(6)
                + struct.pack(">BB6xI", 4, 3, 28) + b"\xff"*4
                + struct.pack(">HHHHH", 0, 3202, 1, 0xf800, 0xf81f))
        self.assertEqual(inspector_game.sprite_rgba(pack, 0)[:2], (2, 1))
        w, h, data = inspector_game.sprite_rgba(pack, 0, crop=False)
        self.assertEqual((w, h), (4, 3))
        self.assertEqual(data[36:44], bytes([255, 0, 0, 255, 0, 0, 0, 95]))
        self.assertEqual(data[:36], bytes(36))
        self.assertEqual(struct.unpack_from(">II", inspector_game.sprite_png(pack, 0), 16), (2, 1))

    def test_manifest_allows_known_assets_and_ignores_broken_pack(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "bg_plain.tga").write_bytes(b"example")
            (root / "bg_other.tga").write_bytes(b"private")
            (root / "mapstuff.trs").write_bytes(b"TCSF")
            with patch.object(map_art, "engine_file"), patch.object(map_art, "current") as host:
                host.return_value.assets.return_value = root
                source = map_art.manifest("game")
                data = map_art.bundle(*source)
                end = 4 + struct.unpack_from("<I", data)[0]
                self.assertEqual(json.loads(data[4:end]), {"textures": [["plain", 7]], "sprites": []})
                self.assertEqual(data[end:], b"example")
                (root / "bg_plain.tga").write_bytes(b"changed texture")
                self.assertNotEqual(map_art.revision(source), map_art.revision(map_art.manifest("game")))
        with patch.object(map_art, "engine_file", side_effect=ValueError):
            self.assertIsNone(map_art.manifest("missing"))


if __name__ == "__main__":
    unittest.main()
