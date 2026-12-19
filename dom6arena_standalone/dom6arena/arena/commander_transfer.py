"""Copy commanders into the world and each nation's order file.

Unit offsets are stable until commit. Each source of commanders takes free
slots from one pool. Variable-length name replacements are queued until all
unit and squad references have been mapped.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import struct

from .. import gamedata, trn_parse
from . import army_sources, army_writer, battle_reports, commander_io, god_records


@dataclass
class Side:
    nation: gamedata.Nation
    province: int
    turn: bytes
    orders: bytes | None
    used: list[int]
    specs: list[dict]
    reports: list[dict]
    report_count: int
    extra: list[dict]
    extra_start: int
    god: dict | None
    god_slots: list[int] = field(default_factory=list)
    new_orders: list[tuple] = field(default_factory=list)


@dataclass
class CommanderTransfer:
    raw: bytearray
    save: Path
    base: int
    stride: int
    count: int
    scrubbed: list[tuple[int, int, int]]
    cmdr_counts: dict[int, int]
    player: Side
    enemy: Side
    enemy_god_index: int | None
    reserved: set[int] = field(default_factory=set, init=False)
    arena_uid: dict[int, int] = field(default_factory=dict, init=False)
    com_splices: list[tuple[int, int, bytes]] = field(default_factory=list, init=False)


    # The enemy pretender may lead squads resolved from the same report.
    enemy_report_uid: dict[int, int] = field(default_factory=dict, init=False)
    enemy_stamped: dict[int, list[int]] = field(default_factory=dict, init=False)
    enemy_taken: set[int] = field(default_factory=set, init=False)
    enemy_max_squad: int = field(default=0, init=False)

    def player_orders(self, src_units, src_god_rec, src_god_uid, src_name, expected_cmdrs,
                      player_report_god, p_god):
        if src_units and (self.scrubbed or src_god_rec is not None):
            uid_at = {r['uid']: r for r in src_units}
            # STRICT per-id mapping: source uid -> the arena slot that received
            # exactly that source unit's type (self.player.used was written from src_comp,
            # i.e. src_units in order).  A mismatch here would hand a commander
            # record to the wrong unit ("equip copied wrong"), so it is fatal
            # rather than silently positional.
            # src_comp is src_units' types in order, possibly followed by
            # battle-report / extra units; the first len(src_units) slots are
            # therefore exactly the copied province units.
            arena_slots = self.player.used[1:1 + len(src_units)]
            if len(arena_slots) != len(src_units):
                raise ValueError(
                    f'strict army mapping mismatch: {len(src_units)} source '
                    f'units but {len(arena_slots)} arena slots')
            for r, off in zip(src_units, arena_slots):
                slot_type = struct.unpack_from('<H', self.raw, off + 32)[0]
                if slot_type != r['type']:
                    raise ValueError(
                        f'strict army mapping mismatch: source uid {r["uid"]} '
                        f'type {r["type"]} landed on an arena slot holding type '
                        f'{slot_type}')
                self.arena_uid[r['uid']] = (off - self.base) // self.stride + 1
            # The validated god uid (its name record points at a unit that is
            # actually present in the copied provinces); fall back to the raw
            # name-record uid only when that lookup had nothing.
            god_uid = src_god_uid
            if god_uid is None:
                god_slot = god_records.god_slots(self.player.turn, src_name).get('name_record')
                god_uid = (struct.unpack_from('<I', self.player.turn,
                                              god_slot + len(god_records.enc(src_name)) + 1)[0]
                           if god_slot is not None else None)
            # Squad membership: the orders file is the current state and wins over
            # the .trn, which is the turn-start snapshot (Bananas: the .trn has
            # -1 for every Bakemono-Sho that the .2h has already put in a squad).
            # Keep unassigned soldiers outside the copied squads.
            h2_squad = army_sources.order_squads(self.player.orders)
            stamped: dict[int, list[int]] = {}
            for r in src_units:
                sq = h2_squad.get(r['uid'])
                if sq is None:                 # not in the orders file: use .trn
                    sq = struct.unpack_from('<I', self.player.turn, r['pos'] + 32)[0]
                if sq != 0xFFFFFFFF:
                    stamped.setdefault(sq, []).append(r['uid'])
            max_squad = 0
            for k in range(self.count):
                v = struct.unpack_from('<I', self.raw, self.base + k * self.stride + 28)[0]
                if v != 0xFFFFFFFF:
                    max_squad = max(max_squad, v)
            taken: set[int] = set()   # arena uids already assigned to a squad
            h2_commanders: list[tuple[int, str, int, list[int], bytes]] = []
            # Every live source commander must receive a record.  Slots scrubbed
            # from replaced arena commanders are used first; scrub_commanders
            # extends the chain when the preserved Debug grants leave too few.

            def _try_assign_squad(sq_id: int, cmdr_prov: int) -> tuple[int, list[int]]:
                """Preserve the source formation, excluding unselected and already led units."""
                members = [m for m in stamped.get(sq_id, [])
                           if m in self.arena_uid
                           and self.arena_uid[m] not in taken
                           and uid_at[m]['province'] == cmdr_prov]
                if not members:
                    return 0, []
                # The .2h squad is copied as it is, mixed unit types included:
                # Hanif's squad 1337346 is 49 Bakemono-Sho + 1 O-bakemono, and
                # keeping only the majority type silently dropped the O-bakemono
                # from the formation.
                nonlocal max_squad
                max_squad += 1
                chosen_auids = []
                for u in members:
                    a = self.arena_uid[u]
                    taken.add(a)
                    chosen_auids.append(a)
                    struct.pack_into('<I', self.raw, self.base + (a - 1) * self.stride + 28,
                                     max_squad)
                return max_squad, chosen_auids

            # The god occupies a dedicated slot, so it never enters cmdr_queue.
            if src_god_rec is not None and player_report_god is None:
                leader = commander_io.source_com(self.player.orders, self.player.turn, src_god_rec['uid'])
                if leader and leader['squads']:
                    self.player.god_slots = commander_io.restore_god_squads(self.raw, self.base, self.stride, leader,
                                                            stamped, self.arena_uid, taken, max_squad)
                    max_squad += sum(sid != 0xFFFFFFFF for sid in self.player.god_slots)

            # --- Phase 1: collect and sort commanders by priority ---
            cmdr_queue: list[tuple[int, dict, dict, list[int], int]] = []
            # (priority, r, com, valid_slots, cmdr_prov)
            for r in src_units:
                if r['uid'] == god_uid or r['uid'] not in self.arena_uid:
                    continue
                # Commander identity = has a com record (NOT master field —
                # master==-2 means "rider", a unit that rides a mount).  The
                # orders file proves the commander is alive (see the matching
                # note above); the .trn alone only proves the name was mentioned.
                com = commander_io.source_com(self.player.orders, self.player.turn, r['uid'])
                if com is None:
                    continue
                valid = [s for s in com['squads'] if s in stamped]
                stale = [s for s in com['squads'] if s not in stamped]
                if valid:
                    pri = 0
                elif stale:
                    pri = 1
                else:
                    pri = 2
                cmdr_queue.append((pri, r, com, valid, r['province']))
            cmdr_queue.sort(key=lambda x: (x[0], -len(x[3])))

            # --- Phase 2: process each commander in priority order ---
            plans: list[dict] = []
            for _, r, com, valid_slots, cmdr_prov in cmdr_queue:
                if not self.scrubbed:
                    raise RuntimeError(
                        f'ran out of freed com slots before transplanting '
                        f'commander uid {r["uid"]} (type {r["type"]}); '
                        f'{len(h2_commanders)} of {expected_cmdrs} done')
                comid, c_start, c_uidpos = self.scrubbed.pop(0)
                auid = self.arena_uid[r['uid']]
                cmdr_type = r['type']
                groups: list[tuple[int, list[int], int | None]] = []
                # --- Part A: consume valid_slots (most certain) ---
                for sq in valid_slots:
                    sid, assigned = _try_assign_squad(sq, cmdr_prov)
                    if assigned:
                        groups.append((sid, assigned, sq))

                tail = bytearray(com['tail'])
                if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                    struct.pack_into('<I', tail, commander_io.T_PROV, self.player.province)
                if struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]:
                    struct.pack_into('<I', tail, commander_io.T_UIDREF,
                                     self.arena_uid.get(struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0], 0))
                # a commander's own unit record carries the no-squad marker
                struct.pack_into('<I', self.raw, self.base + (auid - 1) * self.stride + 28,
                                 0xFFFFFFFF)
                plans.append({'comid': comid, 'start': c_start, 'uidpos': c_uidpos,
                              'auid': auid, 'com': com, 'prov': cmdr_prov,
                              'type': cmdr_type, 'groups': groups,
                              'tail': bytes(tail)})
                commander_io.claim_com(self.reserved, auid, r['uid'])
                if self.cmdr_counts.get(r['type'], 0) > 0:
                    self.cmdr_counts[r['type']] -= 1

            # The world and both orders files must use the same final squad ids.
            for plan in plans:
                slots = commander_io.squad_slots(plan['groups'], plan['com']['slots'])
                self.com_splices.append(
                    (plan['start'], plan['uidpos'] + commander_io.COM_BODY,
                     commander_io.com_record(plan['comid'], plan['com']['name'], plan['auid'],
                                 slots, plan['tail'], keep_layout=True)))
                h2_commanders.append((plan['comid'], plan['com']['name'],
                                      plan['auid'], slots, plan['tail']))
                n_members = sum(len(a) for _, a, _ in plan['groups'])
                n_squads = sum(1 for s in slots if s != 0xFFFFFFFF)
                unit_name = gamedata.units().get(plan['type'])
                print(f'  commander "{plan["com"]["name"]}" '
                      f'({unit_name.name if unit_name else plan["type"]}) kept as '
                      f'com {plan["comid"]}: {n_squads} squad(s), {n_members} '
                      f'units, name + orders copied')

            # The client draws squad attachment and battle scripts from the
            # orders file, so the arena .2h gets the same records: the source
            # god's record plus one per transplanted commander.
            if self.player.orders is not None and len(h2_commanders) != expected_cmdrs:
                raise RuntimeError(
                    f'commander copy incomplete: {len(h2_commanders)} of '
                    f'{expected_cmdrs} source records transplanted')
            if self.player.orders and (h2_commanders or self.player.god is not None):
                # Priority for the god's own com record: the battle report's VCR
                # record (battle-time equipment, gems, paths and script), else the
                # .2h, else the .trn.
                god_com = (self.player.god
                           or (commander_io.trn_commander(self.player.orders, god_uid) if god_uid else None))
                if god_com is None and god_uid:
                    # The .2h only lists commanders with orders; a sleeping
                    # pretender has no record there at all.  Without the fallback
                    # the arena .2h got an all-zero tail, and the client draws the
                    # pretender's paths, items, gems and battle script from it --
                    # the copy showed a blank god.  The .trn record carries them.
                    god_com = commander_io.trn_commander(self.player.turn, god_uid)
                gt = bytearray(god_com['tail']) if god_com else bytearray(commander_io.COM_TAIL)
                if struct.unpack_from('<I', gt, commander_io.T_PROV)[0]:
                    struct.pack_into('<I', gt, commander_io.T_PROV, self.player.province)
                if struct.unpack_from('<I', gt, commander_io.T_UIDREF)[0]:
                    struct.pack_into('<I', gt, commander_io.T_UIDREF,
                                     self.arena_uid.get(struct.unpack_from('<I', gt, commander_io.T_UIDREF)[0], 0))
                commander_io.write_arena_h2(
                    self.save / (self.player.nation.file_name_base + '.2h'),
                    src_name, (p_god - self.base) // self.stride + 1, bytes(gt),
                    h2_commanders)


    def enemy_reports(self, enemy_cfg):
        # Battle-report commanders on the enemy side carry their full com record
        # in the player's own .trn: name, squads, battle orders and equipment.
        # Transplant those records as well; simply re-arming a blank com slot
        # would leave the copied commander without its source items.
        if self.enemy.reports and (self.scrubbed or self.enemy.god):
            slots_by_index = {i: off
                              for i, off in enumerate(self.enemy.used[1:1 + len(self.enemy.specs)])}
            uid_at = {r['uid']: r for r in self.enemy.reports}
            for r in self.enemy.reports:
                idx = r['comp_index']
                if idx == self.enemy_god_index:
                    continue
                if self.enemy_god_index is not None and idx > self.enemy_god_index:
                    idx -= 1
                off = slots_by_index.get(idx)
                if off is None:
                    raise ValueError(
                        f'battle-report unit uid {r["uid"]} maps outside the '
                        f'enemy army (composition index {r["comp_index"]})')
                slot_type = struct.unpack_from('<H', self.raw, off + 32)[0]
                if slot_type != r['type']:
                    raise ValueError(
                        f'strict battle-report mapping mismatch: source uid '
                        f'{r["uid"]} type {r["type"]} landed on arena slot '
                        f'holding type {slot_type}')
                self.enemy_report_uid[r['uid']] = (off - self.base) // self.stride + 1

            # Build the squad membership table.  Each unit's "real" squad id
            # lives in the VCR snapshot block of the battle report (fsterlnd
            # format: uid at +0, squad at +28).  The player's own .trn only
            # carries units it can see, so many copied enemy units have no
            # .trn record at all (pos is None); their squad id must come
            # from the VCR block instead.  Build that lookup table first.
            vcr_sq: dict[int, int] = {}
            for pick in battle_reports.battle_picks(enemy_cfg.get('picks')):
                snaps = battle_reports.selected_snapshots(self.enemy.turn, pick)
                for uid, info in snaps.items():
                    if info['squad'] != 0xFFFFFFFF:
                        vcr_sq[uid] = info['squad']

            for r in self.enemy.reports:
                sq = r.get('report_squad')
                if sq is None and r['pos'] is not None:
                    sq = struct.unpack_from('<I', r.get('_report_raw', self.enemy.turn), r['pos'] + 32)[0]
                if sq is None and r.get('uid') in vcr_sq:
                    sq = vcr_sq[r['uid']]
                if sq is not None and sq != 0xFFFFFFFF:
                    self.enemy_stamped.setdefault(sq, []).append(r['uid'])
            self.enemy_max_squad = 0
            for k in range(self.count):
                v = struct.unpack_from('<I', self.raw, self.base + k * self.stride + 28)[0]
                if v != 0xFFFFFFFF:
                    self.enemy_max_squad = max(self.enemy_max_squad, v)
            copied = 0
            skipped = 0
            for r in self.enemy.reports:
                auid = self.enemy_report_uid.get(r['uid'])
                if auid is None:
                    continue
                com = r.get('com') or commander_io.checked_trn_com(r.get('_report_raw', self.enemy.turn), r['uid'])
                if com is None:
                    continue
                com_tail = com.get('tail') or b''
                if len(com_tail) != 181:
                    skipped += 1
                    print(f'  NOTE: battle-report commander uid {r["uid"]} '
                          f'(type {r["type"]}) has a {len(com_tail)}-byte com '
                          f'tail (expected 181); name and equipment not copied')
                    continue
                # Plan the squads first; a com leading no unit would attach
                # equipment to an empty leader, which the host rejects with
                # "bad equip".
                plan: list[tuple[int, list[int]]] = []
                for sq in com['squads']:
                    members = [u for u in self.enemy_stamped.get(sq, [])
                               if u in self.enemy_report_uid and self.enemy_report_uid[u] not in self.enemy_taken]
                    if not members:
                        continue
                    plan.append((sq, members))
                    for u in members:
                        self.enemy_taken.add(self.enemy_report_uid[u])
                n_members = sum(len(members) for _, members in plan)
                if not self.scrubbed:
                    raise RuntimeError(
                        f'ran out of freed com slots before enemy commander '
                        f'uid {r["uid"]} (type {r["type"]})')
                comid, c_start, c_uidpos = self.scrubbed.pop(0)
                new_squads: list[int] = []
                for source_sq, chosen in plan:
                    self.enemy_max_squad += 1
                    new_squads.append(self.enemy_max_squad)
                    for u in chosen:
                        a = self.enemy_report_uid[u]
                        struct.pack_into('<I', self.raw, self.base + (a - 1) * self.stride + 28,
                                         self.enemy_max_squad)
                tail = bytearray(com_tail)
                if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                    struct.pack_into('<I', tail, commander_io.T_PROV, self.enemy.province)
                if struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]:
                    struct.pack_into('<I', tail, commander_io.T_UIDREF,
                                     self.enemy_report_uid.get(struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0], 0))
                struct.pack_into('<I', self.raw, self.base + (auid - 1) * self.stride + 28,
                                 0xFFFFFFFF)
                slots = commander_io.squad_slots(
                    [(sid, members, source_sq)
                     for sid, (source_sq, members) in zip(new_squads, plan)],
                    com['slots'])
                self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                    commander_io.com_record(comid, com['name'], auid,
                                                slots, bytes(tail),
                                                keep_layout=True)))
                self.enemy.new_orders.append((comid, com['name'], auid, slots,
                                       bytes(tail)))
                commander_io.claim_com(self.reserved, auid, r['uid'])
                copied += 1
                unit = gamedata.units().get(r['type'])
                print(f'  enemy commander "{com["name"]}" '
                      f'({unit.name if unit else r["type"]}) kept as com {comid}: '
                      f'{len(new_squads)} squad(s), {n_members} units, '
                      f'name + orders + equipment copied')
            if skipped:
                print(f'  skipped {skipped} battle-report commander(s) that lead '
                      f'no unit or carry a malformed com record')
            if copied + skipped != self.enemy.report_count:
                raise RuntimeError(
                    f'enemy commander copy incomplete: {copied} copied + '
                    f'{skipped} skipped of {self.enemy.report_count} source records')


    def enemy_orders(self):
        # Own-province commanders on the enemy side: the .trn unit table carries
        # the unit, but only the enemy's own .2h/.trn com record has its squads,
        # equipment, carried gems and battle script.  Transplant that record the
        # same way the battle-report block above does, and remove the commander
        # from the blank-record list so it is not written twice.
        if self.scrubbed and self.enemy.extra:
            slots_by_index = {i: off
                              for i, off in enumerate(self.enemy.used[1:1 + len(self.enemy.specs)])}
            target_by_src: dict[int, int] = {}
            spec_by_src: dict[int, dict] = {}
            for i, spec in enumerate(self.enemy.specs):
                uid = spec.get('src_uid')
                off = slots_by_index.get(i)
                if uid and off is not None:
                    target_by_src[uid] = (off - self.base) // self.stride + 1
                    spec_by_src[uid] = spec
            src_squad: dict[int, int] = {}
            for record in trn_parse.current_unit_records(self.enemy.turn):
                if record['uid'] in target_by_src:
                    src_squad[record['uid']] = struct.unpack_from(
                        '<I', self.enemy.turn, record['pos'] + 32)[0]
            self.enemy_max_squad = 0
            for k in range(self.count):
                v = struct.unpack_from('<I', self.raw, self.base + k * self.stride + 28)[0]
                if v != 0xFFFFFFFF:
                    self.enemy_max_squad = max(self.enemy_max_squad, v)
            handled = {r['uid'] for r in self.enemy.reports}
            keep_cmdrs: list[dict] = []
            copied_visible = 0
            for cmdr in self.enemy.extra:
                idx = cmdr['index']
                if self.enemy_god_index is not None:
                    if idx == self.enemy_god_index:
                        keep_cmdrs.append(cmdr)
                        continue
                    if idx > self.enemy_god_index:
                        idx -= 1
                if idx < 0 or idx >= len(self.enemy.specs):
                    keep_cmdrs.append(cmdr)
                    continue
                uid = self.enemy.specs[idx].get('src_uid')
                off = slots_by_index.get(idx)
                if not uid or uid in handled or off is None:
                    keep_cmdrs.append(cmdr)
                    continue
                com = commander_io.source_com(self.enemy.orders, self.enemy.turn, uid)
                if com is None:
                    keep_cmdrs.append(cmdr)
                    continue
                plan: list[tuple[int, list[int]]] = []
                for sq in com['squads']:
                    members = [u for u, spec in spec_by_src.items()
                               if spec.get('master', -1) <= 0
                               and src_squad.get(u) == sq]
                    if members:
                        plan.append((sq, members))
                if not self.scrubbed:
                    keep_cmdrs.append(cmdr)
                    continue
                comid, c_start, c_uidpos = self.scrubbed.pop(0)
                auid = (off - self.base) // self.stride + 1
                new_squads: list[int] = []
                for source_sq, members in plan:
                    self.enemy_max_squad += 1
                    new_squads.append(self.enemy_max_squad)
                    for u in members:
                        a = target_by_src[u]
                        struct.pack_into('<I', self.raw, self.base + (a - 1) * self.stride + 28,
                                         self.enemy_max_squad)
                tail = bytearray(com['tail'])
                if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                    struct.pack_into('<I', tail, commander_io.T_PROV, self.enemy.province)
                ref = struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]
                if ref:
                    struct.pack_into('<I', tail, commander_io.T_UIDREF,
                                     target_by_src.get(ref, 0))
                struct.pack_into('<I', self.raw, self.base + (auid - 1) * self.stride + 28,
                                 0xFFFFFFFF)
                slots = commander_io.squad_slots(
                    [(sid, members, source_sq)
                     for sid, (source_sq, members)
                     in zip(new_squads, plan)], com['slots'])
                self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                    commander_io.com_record(comid, com['name'], auid,
                                                slots, bytes(tail),
                                                keep_layout=True)))
                self.enemy.new_orders.append((comid, com['name'], auid, slots,
                                       bytes(tail)))
                commander_io.claim_com(self.reserved, auid, uid)
                copied_visible += 1
                unit = gamedata.units().get(cmdr['id'])
                print(f'  enemy province commander "{com["name"]}" '
                      f'({unit.name if unit else cmdr["id"]}) as com {comid}: '
                      f'{len(new_squads)} squad(s), name + orders + equipment copied')
            self.enemy.extra = keep_cmdrs
            if copied_visible:
                print(f'  copied {copied_visible} enemy province commander '
                      f'record(s) with equipment and squads')


    def scouts(self):
        # Scouted commanders may have no source com record to copy. Give
        # each one a fresh record whose tail carries the requested final magic
        # paths (or the Inspector default when magic_paths is omitted).  The
        # client reads the commander list from the orders file, so the record is
        # also appended to that side's .2h; without it the host drops the new
        # commander from the .trn it writes and the unit never shows in game.
        for side, commanders, start, used, province in (
                ('player', self.player.extra, self.player.extra_start, self.player.used,
                 self.player.province),
                ('enemy', self.enemy.extra, self.enemy.extra_start, self.enemy.used,
                 self.enemy.province)):
            for spec in commanders:
                comp_index = spec.get('base', start) + spec['index']
                slot_index = comp_index
                if side == 'enemy' and self.enemy_god_index is not None:
                    if comp_index == self.enemy_god_index:
                        raise ValueError(
                            f'enemy extra unit id {spec["id"]} maps to the '
                            'enemy pretender slot')
                    if comp_index > self.enemy_god_index:
                        slot_index -= 1
                if slot_index >= len(used) - 1:
                    raise ValueError(
                        f'{side} extra unit {spec["label"]} maps outside its '
                        'arena army')
                off = used[1 + slot_index]
                typ = struct.unpack_from('<H', self.raw, off + 32)[0]
                if typ != spec['id']:
                    raise ValueError(
                        f'{side} extra unit {spec["label"]} mapping mismatch: '
                        f'expected type {spec["id"]}, found {typ}')
                if not self.scrubbed:
                    raise RuntimeError(
                        f'ran out of freed com slots before {side} extra '
                        f'commander {spec["label"]}')
                comid, c_start, c_uidpos = self.scrubbed.pop(0)
                auid = (off - self.base) // self.stride + 1
                tail = bytearray(commander_io.COM_TAIL)
                struct.pack_into('<I', tail, commander_io.T_PROV, province)
                tail[commander_io.T_PATHS:commander_io.T_PATHS + 10] = bytes(spec['paths'])
                struct.pack_into('<I', self.raw, off + 28, 0xFFFFFFFF)
                self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                    commander_io.com_record(comid, spec['name'], auid, [],
                                                bytes(tail))))
                (self.player if side == "player" else self.enemy).new_orders.append((comid, spec['name'], auid, [],
                                       bytes(tail)))
                commander_io.claim_com(self.reserved, auid, spec['label'])
                print(f'  {side} extra commander "{spec["name"]}" '
                      f'(id {spec["id"]}) as com {comid}: '
                      f'paths {army_sources.path_text(spec["paths"])}')


    def enemy_pretender(self, enemy_god_paths):
        if self.enemy.god is not None:
            # The enemy god came from a battle report: its com record holds the
            # battle-time equipment, carried gems, magic paths, script and the
            # squads it led.  Keep the arena's forged god identity (name and unit
            # id) and take the whole tail plus the source formation, exactly like
            # the player's god.
            e_god_uid = (self.enemy.used[0] - self.base) // self.stride + 1
            found = army_writer.find_com(bytes(self.raw), self.base, self.stride, self.count, e_god_uid)
            if found is None:
                raise ValueError(
                    f'battle report pretender: no com record for the enemy god '
                    f'(unit id {e_god_uid})')
            comid, c_start, c_uidpos, name, squads, tail = found
            tail = bytearray(self.enemy.god['tail'])
            if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                struct.pack_into('<I', tail, commander_io.T_PROV, self.enemy.province)
            ref = struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]
            if ref in self.arena_uid:
                struct.pack_into('<I', tail, commander_io.T_UIDREF, self.arena_uid[ref])
            self.enemy.god_slots = commander_io.restore_god_squads(self.raw, self.base, self.stride, self.enemy.god,
                                                   self.enemy_stamped, self.enemy_report_uid, self.enemy_taken, self.enemy_max_squad)
            self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                commander_io.com_record(comid, name, e_god_uid, self.enemy.god_slots,
                                            bytes(tail), keep_layout=True)))
            print(f'  enemy pretender com record copied from source ("{name}")')
        elif enemy_god_paths is not None:
            # The enemy god keeps its forged com record; rewrite the ten path
            # bytes in its tail, in ftherlnd and in the enemy orders file.
            e_god_uid = (self.enemy.used[0] - self.base) // self.stride + 1
            found = army_writer.find_com(bytes(self.raw), self.base, self.stride, self.count, e_god_uid)
            if found is None:
                raise ValueError(
                    f'enemy.pretender magic_paths: no com record for the '
                    f'enemy god (unit id {e_god_uid})')
            comid, c_start, c_uidpos, name, squads, tail = found
            tail = bytearray(tail)
            tail[commander_io.T_PATHS:commander_io.T_PATHS + 10] = bytes(enemy_god_paths)
            self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                commander_io.com_record(comid, name, e_god_uid,
                                            squads, bytes(tail))))
            commander_io.h2_set_god_paths(
                self.save / f'{self.enemy.nation.file_name_base}.2h', enemy_god_paths,
                e_god_uid)
            print(f'  enemy pretender magic paths: '
                  f'{army_sources.path_text(enemy_god_paths)}')


    def player_reports(self, player_report_start, player_report_entries):
        # Battle-report commanders on the player side carry their com record
        # (name, magic paths, equipment, carried gems and battle script) in the
        # player's own .trn.  Mirror the enemy transplant above so a province
        # read from a battle report keeps its commanders armed.
        if self.player.reports and (self.scrubbed or self.player.god):
            report_start = player_report_start
            slots_by_index = {i: off
                              for i, off in enumerate(self.player.used[1:1 + len(self.player.specs)])}
            report_uid: dict[int, int] = {}
            for r in self.player.reports:
                idx = report_start + r['report_index']
                off = slots_by_index.get(idx)
                if off is None:
                    raise ValueError(
                        f'battle-report unit uid {r["uid"]} maps outside the '
                        f'player army (composition index {idx})')
                slot_type = struct.unpack_from('<H', self.raw, off + 32)[0]
                if slot_type != r['type']:
                    raise ValueError(
                        f'strict battle-report mapping mismatch: source uid '
                        f'{r["uid"]} type {r["type"]} landed on arena slot '
                        f'holding type {slot_type}')
                report_uid[r['uid']] = (off - self.base) // self.stride + 1

            vcr_sq: dict[int, int] = {}
            for entry in player_report_entries:
                snaps = battle_reports.selected_snapshots(self.player.turn, entry)
                for uid, info in snaps.items():
                    if info['squad'] != 0xFFFFFFFF:
                        vcr_sq[uid] = info['squad']

            stamped: dict[int, list[int]] = {}
            for r in self.player.reports:
                sq = r.get('report_squad')
                if sq is None and r['pos'] is not None:
                    sq = struct.unpack_from('<I', r.get('_report_raw', self.player.turn), r['pos'] + 32)[0]
                if sq is None and r.get('uid') in vcr_sq:
                    sq = vcr_sq[r['uid']]
                if sq is not None and sq != 0xFFFFFFFF:
                    stamped.setdefault(sq, []).append(r['uid'])
            max_squad = 0
            for k in range(self.count):
                v = struct.unpack_from('<I', self.raw, self.base + k * self.stride + 28)[0]
                if v != 0xFFFFFFFF:
                    max_squad = max(max_squad, v)
            taken: set[int] = set()
            copied = 0
            skipped = 0
            for r in self.player.reports:
                auid = report_uid.get(r['uid'])
                if auid is None:
                    continue
                com = r.get('com') or commander_io.checked_trn_com(r.get('_report_raw', self.player.turn), r['uid'])
                if com is None:
                    continue
                com_tail = com.get('tail') or b''
                if len(com_tail) != 181:
                    # A malformed com body would splice garbage into the orders
                    # file; the host then aborts with "bad equip".
                    skipped += 1
                    print(f'  NOTE: battle-report commander uid {r["uid"]} '
                          f'(type {r["type"]}) has a {len(com_tail)}-byte com '
                          f'tail (expected 181); name and equipment not copied')
                    continue
                # Plan the squads this commander leads WITHOUT touching state yet.
                # A com that leads no unit would attach equipment to an empty
                # leader -- exactly what the host rejects as "bad equip".
                plan: list[tuple[int, list[int]]] = []
                for sq in com['squads']:
                    members = [u for u in stamped.get(sq, [])
                               if u in report_uid and report_uid[u] not in taken]
                    if not members:
                        continue
                    plan.append((sq, members))
                    for u in members:
                        taken.add(report_uid[u])
                n_members = sum(len(members) for _, members in plan)
                if not self.scrubbed:
                    raise RuntimeError(
                        f'ran out of freed com slots before player commander '
                        f'uid {r["uid"]} (type {r["type"]})')
                comid, c_start, c_uidpos = self.scrubbed.pop(0)
                new_squads: list[int] = []
                for source_sq, chosen in plan:
                    max_squad += 1
                    new_squads.append(max_squad)
                    for u in chosen:
                        a = report_uid[u]
                        struct.pack_into('<I', self.raw, self.base + (a - 1) * self.stride + 28,
                                         max_squad)
                tail = bytearray(com_tail)
                if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                    struct.pack_into('<I', tail, commander_io.T_PROV, self.player.province)
                if struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]:
                    struct.pack_into(
                        '<I', tail, commander_io.T_UIDREF,
                        report_uid.get(struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0],
                                       0))
                struct.pack_into('<I', self.raw, self.base + (auid - 1) * self.stride + 28,
                                 0xFFFFFFFF)
                slots = commander_io.squad_slots(
                    [(sid, members, source_sq)
                     for sid, (source_sq, members) in zip(new_squads, plan)],
                    com['slots'])
                self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                    commander_io.com_record(comid, com['name'], auid,
                                                slots, bytes(tail),
                                                keep_layout=True)))
                commander_io.claim_com(self.reserved, auid, r['uid'])
                self.player.new_orders.append(
                    (comid, com['name'], auid, slots, bytes(tail)))
                copied += 1
                unit = gamedata.units().get(r['type'])
                print(f'  player commander "{com["name"]}" '
                      f'({unit.name if unit else r["type"]}) kept as com {comid}: '
                      f'{len(new_squads)} squad(s), {n_members} units, '
                      f'name + orders + equipment copied')
            if skipped:
                print(f'  skipped {skipped} battle-report commander(s) that lead '
                      f'no unit or carry a malformed com record')
            if copied + skipped != self.player.report_count:
                raise RuntimeError(
                    f'player commander copy incomplete: {copied} copied + '
                    f'{skipped} skipped of {self.player.report_count} '
                    f'source records')

            if self.player.god is not None:
                self.player.god_slots = commander_io.restore_god_squads(self.raw, self.base, self.stride, self.player.god,
                                                        stamped, report_uid, taken, max_squad)


    def player_pretender(self, src_god_uid, src_name):
        # Player pretender: its com record is the source save's own, so
        # take that tail (items, gems, scripts bytes, magic paths) instead of
        # the forged arena loadout.  Only the arena-local references are
        # rewritten.  The orders file is preferred, like every other commander
        # tail: it is the newest state (the .trn copy is a turn older).  The
        # source god may stand outside the copied provinces -- its unit record
        # is then not part of the army -- so its unit id falls back to the
        # one behind the pretender name record.
        src_god = src_god_uid
        if src_god is None:
            god_slot = god_records.god_slots(self.player.turn, src_name).get('name_record')
            if god_slot is not None:
                src_god = struct.unpack_from(
                    '<I', self.player.turn, god_slot + len(god_records.enc(src_name)) + 1)[0]
        src_com = (self.player.god
                   or (commander_io.source_com(self.player.orders, self.player.turn, src_god)
                       if src_god is not None else None))
        p_god_uid = (self.player.used[0] - self.base) // self.stride + 1
        found = army_writer.find_com(bytes(self.raw), self.base, self.stride, self.count, p_god_uid)
        if src_com is not None and found is not None:
            comid, c_start, c_uidpos, name, squads, tail = found
            tail = bytearray(src_com['tail'])
            if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                struct.pack_into('<I', tail, commander_io.T_PROV, self.player.province)
            ref = struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]
            if ref in self.arena_uid:
                # A god tail may carry data where a commander tail holds a
                # unit reference, so only a reference we actually copied is
                # remapped; everything else stays byte-identical.
                struct.pack_into('<I', tail, commander_io.T_UIDREF, self.arena_uid[ref])
            # The design holds the authoritative god name; trn_commander's
            # fallback can pick up bytes in front of a lowercase name.
            self.com_splices.append((c_start, c_uidpos + commander_io.COM_BODY,
                                commander_io.com_record(comid, src_name, p_god_uid,
                                            self.player.god_slots, bytes(tail), keep_layout=True)))
            print(f'  player pretender com record copied from '
                  f'{"the battle report" if self.player.god is not None else "source save"} '
                  f'("{src_name}")')


    def commit(self):
        for side, nation in (('player', self.player.nation), ('enemy', self.enemy.nation)):
            records = (self.player if side == "player" else self.enemy).new_orders
            god_tail = None
            if side == 'enemy' and self.enemy.god is not None:
                # Same battle-report tail as the ftherlnd record; the client
                # reads the god's equipment, gems, paths and script here.
                tail = bytearray(self.enemy.god['tail'])
                if struct.unpack_from('<I', tail, commander_io.T_PROV)[0]:
                    struct.pack_into('<I', tail, commander_io.T_PROV, self.enemy.province)
                ref = struct.unpack_from('<I', tail, commander_io.T_UIDREF)[0]
                if ref in self.arena_uid:
                    struct.pack_into('<I', tail, commander_io.T_UIDREF, self.arena_uid[ref])
                god_tail = bytes(tail)
            god_slots = self.enemy.god_slots if side == 'enemy' else self.player.god_slots
            if records or god_tail is not None or god_slots:
                god_unit = ((self.player.used[0] if side == 'player' else self.enemy.used[0]) - self.base) \
                    // self.stride + 1
                commander_io.h2_add_commanders(
                    self.save / f'{nation.file_name_base}.2h', records, god_unit,
                    god_tail=god_tail, god_slots=god_slots)

        # Re-arm commander units.  In the source save these units carried com
        # records; without one the host treats them as plain units, so hand them
        # the com slots that were just freed.  Gods keep their original com.
        for off in self.player.used[1:] + self.enemy.used[1:]:
            if not self.scrubbed or not self.cmdr_counts:
                break
            uid = (off - self.base) // self.stride + 1
            if uid in self.reserved:
                continue
            typ = struct.unpack_from('<H', self.raw, off + 32)[0]
            if self.cmdr_counts.get(typ, 0) > 0:
                comid, _c_start, cpos = self.scrubbed.pop(0)
                struct.pack_into('<I', self.raw, cpos, uid)
                _tail = bytearray(self.raw[cpos + 24:cpos + 205])
                commander_io.sanitize_items(_tail, f're-armed com {comid}')
                self.raw[cpos + 24:cpos + 205] = _tail
                self.cmdr_counts[typ] -= 1
                print(f'  com {comid} re-armed for unit {uid} '
                      f'({gamedata.units().get(typ).name if typ in gamedata.units() else typ})')

        # The transplanted com records replace their scrubbed slots wholesale;
        # the name length differs, so this is a splice and must happen after
        # every offset-based edit above (unit table entries sit before the com
        # table and are not affected).
        for start, end, record in sorted(self.com_splices, reverse=True):
            self.raw[start:end] = record
