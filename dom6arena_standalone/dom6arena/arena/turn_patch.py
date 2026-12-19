"""Keep pretender designs and orders in sync across a preparation turn."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import gamedata, savecrc
from . import commander_io, god_records, layout


@dataclass
class Designs:
    uid_nation: dict[int, int]
    sources: dict[int, bytes] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)
    designs: dict[int, bytes] = field(default_factory=dict)
    blesses: dict[int, bytes] = field(default_factory=dict)

    def copy(self, nation: int, raw: bytes, record: dict):
        self.sources[nation] = raw
        self.names[nation] = record["god"]
        self.designs[nation] = raw[record["pos"]:record["end"]]
        self.blesses.pop(nation, None)

    def apply(self, buf: bytearray) -> bytearray:
        """Rewrite the blurb, live record and design array.

        Both placeholders can have the same name. Only the original world's
        unit table reliably identifies the owner of each placeholder.
        """
        uid_nation = self.uid_nation
        names = self.names.items()
        swap, patch_design = self.designs, self.blesses
        old = {}   # nation -> (old name, old path vector)
        for arena_nation, god_name in names:
            old_name = god_records.design_for(bytes(buf), arena_nation)['god']
            old[arena_nation] = (old_name, god_records.path_vector(buf, old_name))
        out = buf
        for arena_nation, god_name in names:
            old_name = old[arena_nation][0]
            if not old_name or old_name == god_name:
                continue
            nation_raw = self.sources[arena_nation]
            src_slots = god_records.god_slots(nation_raw, god_name)
            if 'blurb' not in src_slots or 'name_record' not in src_slots:
                # The source save cannot see this nation's pretender
                # commander (an enemy god seen only through scouting): only
                # its design record is visible, so there is no blurb or
                # commander record to copy from it.  The design array swap
                # below brings in the source name, scales and bless; rename
                # the arena god's own commander record to that same name, or
                # the engine never links the design (and its incarnate
                # bless) to the pretender.
                out = god_records.rename_god_in_place(out, arena_nation, old_name,
                                           god_name, uid_nation)
                continue
            out = god_records.copy_pretender(out, nation_raw, old_name, god_name,
                                  nation=arena_nation, uid_nation=uid_nation)
        array_start, array_end, records = god_records.design_array(bytes(out))
        new_array = bytearray()
        for rec in records:
            if rec['nation'] in swap:
                design = god_records.keep_status(swap[rec['nation']],
                                      out[rec['pos']:rec['end']])
            elif rec['nation'] in patch_design:
                design = god_records.with_design(out[rec['pos']:rec['end']],
                                      patch_design[rec['nation']])
            else:
                design = out[rec['pos']:rec['end']]
            new_array += design
        out = bytearray(bytes(out)[:array_start] + new_array
                        + bytes(out)[array_end:])

        # Leftover design blocks still carry the old paths; tell them apart
        # by the nearest new pretender name before the block.  The 9 byte
        # vector is only 9 path levels, so the same bytes occur by chance
        # inside the packed unit table; rewriting them there would garble
        # unit ids, so that range is skipped.
        unit_table = layout.find_unit_table(bytes(out))
        skip_lo, skip_hi = (0, 0) if unit_table is None else (
            unit_table[0], unit_table[0] + unit_table[1] * unit_table[2])
        for arena_nation, god_name in names:
            old_vec = old[arena_nation][1]
            new_vec = god_records.path_vector(self.sources[arena_nation],
                                   god_name)
            # A source save that only has the nation's design record (an AI
            # nation) carries no blurb, so its path vector is unknown; keep
            # the old one instead of zeroing it.  An all-zero old vector is
            # the placeholder's (it has no paths at all) — matching that
            # would hit every zero run in the file, so leave it to the design
            # array swap, which already carries the source's paths.
            if (len(old_vec) != 9 or len(new_vec) != 9 or not any(old_vec)
                    or not any(new_vec) or old_vec == new_vec):
                continue
            pos = 0
            while True:
                off = bytes(out).find(old_vec, pos)
                if off < 0:
                    break
                if skip_lo <= off < skip_hi:
                    pos = off + 1
                    continue
                owner, best = None, -1
                for other_nation, other_name in names:
                    found = bytes(out).rfind(god_records.enc(other_name), 0, off)
                    if found > best:
                        best, owner = found, other_nation
                if owner == arena_nation:
                    out[off:off + 9] = new_vec
                pos = off + 1
        return out


@dataclass
class TurnPatch:
    save: Path
    designs: Designs
    god_types: dict[int, int | None]
    world_scripts: dict[int, bytes]
    turn_scripts: dict[str, dict[int, bytes]]

    @classmethod
    def snapshot(cls, save: Path, designs: Designs, god_types: dict, raw: bytes):
        """Read the final five orders from each newly assigned commander."""
        spell_scripts: dict[int, dict[int, bytes]] = {}
        final_uid_nation = god_records.uid_nation_map(bytes(raw))
        for arena_nation in god_types:
            orders_path = save / (
                gamedata.nations()[arena_nation].file_name_base + '.2h')
            if not orders_path.exists():
                continue
            orders = orders_path.read_bytes()
            scripts: dict[int, bytes] = {}
            for uid, owner in final_uid_nation.items():
                if owner != arena_nation:
                    continue
                com = commander_io.trn_commander(orders, uid)
                if com is not None and commander_io.com_tail_ok(com['tail']):
                    scripts[uid] = com['tail'][
                        commander_io.T_SPELL_SCRIPTS:commander_io.T_SPELL_SCRIPTS_END]
            spell_scripts[arena_nation] = scripts
        world_spell_scripts = {
            uid: script for scripts in spell_scripts.values()
            for uid, script in scripts.items()}
        turn_spell_scripts = {
            gamedata.nations()[nation].file_name_base + '.trn': scripts
            for nation, scripts in spell_scripts.items()}
        return cls(save, designs, god_types, world_spell_scripts, turn_spell_scripts)

    def apply(self) -> None:
        """Restore scripts and blesses before and after hosting the setup turn."""
        save, god_types = self.save, self.god_types
        world = save / 'ftherlnd'
        data = world.read_bytes()
        buf = self.designs.apply(bytearray(data))
        design_changed = bytes(buf) != data
        revived = 0
        for arena_nation in god_types:
            rec = god_records.design_for_or_none(bytes(buf), arena_nation)
            god_name = rec['god'] if rec else ''
            revived += god_records.force_pretender_alive(buf, arena_nation, god_name,
                                             trn=False)
        restored = commander_io.restore_spell_scripts(buf, self.world_scripts)
        if bytes(buf) != data:
            world.write_bytes(bytes(buf))
        if design_changed:
            print(f'  pretender design written into {world.name} '
                  f'(after host)')
        if revived:
            print(f'  kept {revived} pretender(s) alive in {world.name} '
                  f'(replay)')
        if restored:
            print(f'  restored {restored} commander spell script(s) in '
                  f'{world.name}')
        for trn in sorted(save.glob('*.trn')):
            data = trn.read_bytes()
            buf = self.designs.apply(bytearray(data))
            for arena_nation, chosen in god_types.items():
                # The name of each pretender as it now stands in this turn
                # file: the player's was replaced by the source one, the enemy
                # kept the arena's own name because only its bless is copied.
                rec = god_records.design_for_or_none(bytes(buf), arena_nation)
                god_name = rec['god'] if rec else ''
                changed = god_records.retag_trn_god(buf, god_name, chosen,
                                         arena_nation) if chosen else 0
                if changed:
                    print(f'  pretender unit type {chosen} set in {trn.name} '
                          f'({changed} record(s))')
                god_records.force_pretender_alive(buf, arena_nation, god_name, trn=True)
            restored = commander_io.restore_spell_scripts(
                buf, self.turn_scripts.get(trn.name, {}))
            fixed = savecrc.fix(bytes(buf))
            if fixed != data:
                trn.write_bytes(fixed)
                print(f'  pretender design written into {trn.name}')
            if restored:
                print(f'  restored {restored} commander spell script(s) in '
                      f'{trn.name}')
