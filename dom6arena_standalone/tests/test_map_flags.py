"""Local standards use the selected view, even for a third-party siege."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dom6arena import map_art, moddata, turn_sources


class MapFlagTests(unittest.TestCase):
    def test_uncompressed_layers_and_shadows(self):
        data = bytearray(24 + 128*128*2)
        struct.pack_into(">BB2xI", data, 12, 128, 128, 24)
        struct.pack_into(">HHH", data, 24, 0xF800, 0, 0xFFFF)
        pole = map_art._flag_layer(data, 24, 0)
        self.assertEqual(pole, [(0, 0xF800), (8, 0xFFFF)])
        with self.assertRaises(ValueError):
            map_art._flag_layer(data[:-1], 24, 0)
        with self.assertRaises(ValueError):
            map_art._flag_layer(data, 25, 0)
        layers = (pole, [(12, 0xFFFF)], [(16, 0xFFFF)])
        crest = [(8, 0xF81F), (20, 0x07E0)]
        rgba = map_art._flag_rgba(layers, crest, (255, 127, 0, 0, 0, 255),
                                  {"secondarycolor": (0, 255, 0)})
        self.assertEqual(len(rgba), 128*128*4)
        self.assertEqual(list(rgba[:24]), [
            248, 0, 0, 255, 0, 0, 0, 0, 123, 125, 123, 255,
            248, 125, 0, 255, 0, 252, 0, 255, 0, 252, 0, 255])

    def test_unique_land_and_fort_owners_for_one_plane_only(self):
        info = dict(planes=[dict(first=101, last=106)], provinces={
            "100": dict(owner=5), "101": dict(owner=64, fort=dict(owner=12)),
            "102": dict(owner=64, fort=dict(owner=64)),
            "103": dict(owner=6, fort=dict(owner=88), hidden=True),
            "104": dict(owner=None, fort=dict(owner=107)),
            "105": dict(owner=0, forces=[dict(nation=14)]), "106": dict(owner=2),
            "107": dict(owner=61)}, reports={"101": [dict(nation=61)]},
            flag_colors={"64": {"color": [0, 0, 255]}})
        flags = {i: ((255,)*6, []) for i in range(135)}
        layers = ([], [(0, 0xFFFF)], [])
        with patch.object(map_art, "_sprite_source", return_value=()), \
             patch.object(map_art, "_flag_library", return_value=(layers, flags)):
            data = map_art.flag_bundle(info, 0)
            end = 4 + struct.unpack_from("<I", data)[0]
            self.assertEqual(json.loads(data[4:end]), [[n, 128, 128] for n in (12, 64, 107)])
            self.assertEqual(len(data)-end, 3*128*128*4)
            second = end+128*128*4
            self.assertEqual(data[second:second+4], bytes([0, 0, 248, 255]))
            info["flag_colors"] = {}
            self.assertEqual(map_art.flag_bundle(info, 0)[second:second+4], bytes([248, 252, 248, 255]))
        with patch.object(map_art, "_sprite_source", side_effect=OSError):
            self.assertEqual(map_art.flag_bundle(info, 0), struct.pack("<I", 2)+b"[]")
        with self.assertRaises(ValueError):
            map_art.flag_bundle(info, -1)

    def test_mod_colours_use_recorded_copy_and_order_without_changing_arena(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            workshop = folder / "3109045720" / "OneAge_variant.dm"
            workshop.parent.mkdir()
            local = folder / workshop.name
            other = folder / "other.dm"
            local.write_text("#selectnation 70\n#color 1 1 0\n#end")
            workshop.write_text('#description "a multiline\n#selectnation 88\n#color 1 0 1\n"\n'
                                '#selectnation 70 -- In the original campaign\n'
                                '#secondarycolor 0 0 .25\n#color .5 0 0\n#end\n')
            other.write_text("#selectnation 70\n#color 1 0 .5\n#secondarycolor NaN 0 1\n"
                             "#secondarycolor 0 1\n#end\n#color 0 0 0")
            copies = {local.name: [local, workshop], other.name: [other]}
            with patch.object(turn_sources, "mod_index", return_value=copies), \
                 patch.object(turn_sources, "mod_roots", return_value=[folder]), \
                 patch.object(turn_sources.arena_mods, "save_mod_names", return_value=(list(copies), [])), \
                 patch.object(turn_sources.arena_mods, "save_mod_folder", side_effect=["3109045720", ""]):
                arena, art = turn_sources.inspection_mods(b"", folder)
                self.assertEqual(arena, turn_sources.source_mods(b"", folder))
                self.assertEqual(arena, [other])
                self.assertEqual(art, [workshop, other])
                self.assertEqual(moddata.flag_colors(art),
                                 {70: {"secondarycolor": (0, 0, 63), "color": (255, 0, 127)}})
