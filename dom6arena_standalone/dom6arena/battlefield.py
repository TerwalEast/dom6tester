"""Local conditions in source turns, battle replays and generated arenas."""
from __future__ import annotations

import struct

from . import desktop_map, gamedata, savecrc, scenario, trn_parse

# Signed scales follow the game's left-to-right order. The keys name the
# positive poles. Dominion is relative to the selected sides, not the attacker:
# positive = player, negative = enemy, zero = no candles. Missing = untouched.
# A source view has no chosen sides yet, so it carries a positive strength
# and an absolute dominion_nation. Keep that id for third-party dominion.
SCALES = ("turmoil", "sloth", "cold", "death", "misfortune", "drain")
NO_DOMINION = 0xffff


def validate(settings):
    if not isinstance(settings, dict) or settings.keys() - {"dominion", "dominion_nation", "pd", "poptype", *SCALES}:
        raise ValueError("交战省份的设置无效")
    for key, value in settings.items():
        if key == "pd":
            if type(value) is not int or not 0 <= value <= 125:
                raise ValueError("省防等级须为 0–125 的整数")
            continue
        if key == "poptype":
            if type(value) is not int or not 1 <= value <= 249:
                raise ValueError("人口类型编号须为 1–249 的整数")
            continue
        if key == "dominion_nation":
            strength = settings.get("dominion")
            if (type(value) is not int or value < 5 or value not in gamedata.nations()
                    or type(strength) is not int or strength <= 0):
                raise ValueError("指定国家的神域需要有效的国家和正数强度")
            continue
        limit = 10 if key == "dominion" else 5
        if type(value) is not int or not -limit <= value <= limit:
            raise ValueError("神域强度须为 0–10，天平每侧须为 0–5")
    return settings


# After the province id and two XOR-79 strings (current and original names,
# different for capitals), land, fort and dominion owners at +34/36/38 are u16.
# +43 is the completed fort type, +44 is province defence. Scales start at
# +45, the local population type is a u16 at +51, and candles are at +53.
def _records(raw, province, spans, replay=None):
    key = struct.pack("<I", province)
    start, end = (0, len(raw)) if replay is None else (replay + 60, replay + 64)
    while (pos := raw.find(key, start, end)) >= 0:
        start = pos + 1
        if any(a <= pos < b for a, b in spans):
            continue
        first = raw.find(b"O", pos + 4, pos + 100)
        if first <= pos + 4:
            continue
        last = raw.find(b"O", first + 1, first + 97)
        if last <= first + 1:
            continue
        name = raw[first + 1:last]
        body = last + 1
        if raw[body + 54:body + 56] != b"\x63\x01":
            continue
        yield body, raw[pos + 4:first], name


def _valid_conditions(raw, body):
    return raw[body + 53] <= 10 and all(abs(v) <= 5 for v in struct.unpack_from("6b", raw, body + 45))


def _land(raw, province, defender, *, replay=None, original=None):
    spans = trn_parse.vcr_ranges(raw) if replay is None else ()
    found = []
    for body, _, name in _records(raw, province, spans, replay):
        owner = struct.unpack_from("<H", raw, body + 34)[0]
        if original is None:
            if owner != defender:
                continue
        elif name != original or owner not in (defender, 0):
            continue
        if not _valid_conditions(raw, body):
            continue
        found.append((body, name))
    if len(found) != 1:
        raise ValueError(f"无法唯一定位交战省份 {province} 的神域和天平记录")
    return found[0]


def _defence(raw, body):
    # Fog can zero both ownership and population data. An explicit zero
    # from a known land record, on the other hand, is meaningful.
    values = {}
    poptype = struct.unpack_from("<H", raw, body + 51)[0]
    if 1 <= poptype <= 249:
        values["poptype"] = poptype
    if raw[body + 44] <= 125 and (values or any(raw[body + 34:body + 38])):
        values["pd"] = raw[body + 44]
    return values


def _check_defence(raw, body, settings):
    recorded = _defence(raw, body)
    if any(k in settings and recorded.get(k) != settings[k] for k in ("pd", "poptype")):
        raise ValueError("交战省份的省防或人口类型与指定值不符")


def _read(raw, body, player=None, enemy=None):
    nation = struct.unpack_from("<H", raw, body + 38)[0]
    strength = raw[body + 53]
    values = dict(zip(SCALES, struct.unpack_from("6b", raw, body + 45)),
                  dominion=-strength if nation == enemy else strength)
    if strength and nation not in (player, enemy):
        values["dominion_nation"] = nation
    values.update(_defence(raw, body))
    return validate(values)


def _source(raw, body):
    # An unseen province is zero-filled, unlike a known province with no
    # candles (0xffff). Never convert fog of war to seven explicit zeroes.
    if not _valid_conditions(raw, body) or not any(raw[body + 34:body + 40]):
        return None
    try:
        return _read(raw, body)
    except ValueError:
        return None


def _terrain_offset(raw, body, anchor):
    # Two u64 masks (live, original) immediately precede the province's
    # file-space x/y. Variable-length lists separate them from the scales.
    # Match both the coordinates and the original terrain, never scan for
    # the requested terrain itself (plains is often just zero).
    if anchor is None:
        return None
    start = body + 98
    while (xy := raw.find(anchor.coordinates, start, body + 512)) >= 0:
        original = struct.unpack_from("<Q", raw, xy - 8)[0]
        if not (original ^ anchor.mask) & scenario.BATTLE_TERRAIN:
            return xy - 16
        start = xy + 1
    return None


def _terrain_mask(raw, body, anchor):
    offset = _terrain_offset(raw, body, anchor)
    if offset is not None:
        return struct.unpack_from("<Q", raw, offset)[0]
    return None


def _terrain(raw, body, anchor):
    mask = _terrain_mask(raw, body, anchor)
    return None if mask is None else desktop_map.terrain_key(mask)


def _land_name(encoded):
    text = bytes(value ^ 79 for value in encoded)
    try:
        return text.decode("utf-8")
    except UnicodeDecodeError:
        return text.decode("latin1")


def current_land(raw, province, spans, anchor=None, *, locations=None):
    """Read the observer's live record, optionally indexing its geographic data."""
    fallback = None
    for body, name, original in _records(raw, province, spans):
        decoded = _land_name(name)
        owner = struct.unpack_from("<H", raw, body + 34)[0]
        offset = _terrain_offset(raw, body, anchor)
        if anchor is not None and anchor.mask & desktop_map.CAVE_WALL:
            # A header-shaped sequence elsewhere in the turn is not a land
            # record for solid rock. Keep a confirmed wall non-interactive.
            if offset is None:
                continue
            return {"hidden": True, "owner": None, "field": None, "terrain": None}
        mask = struct.unpack_from("<Q", raw, offset)[0] if offset is not None else None
        hidden = mask is not None and bool(mask & desktop_map.UNKNOWN)
        valid = decoded.isprintable() and "\ufffd" not in decoded
        known_owner = owner in (0, 65535) or owner in gamedata.nations()
        if (locations is not None and valid and (hidden or known_owner) and offset is not None
                and not (mask | anchor.mask) & desktop_map.CAVE_WALL):
            # The first 12 words are site slots. The low three victory bits
            # and a separate claimant follow variable-length province data.
            # Neither field identifies who currently controls the province.
            old = _land_name(original)
            points = raw[offset - 8] & 7
            claimant = (struct.unpack_from("<H", raw, offset + 183)[0]
                        if points and offset + 185 <= len(raw) else None)
            locations[province] = (decoded, old, struct.unpack_from("<12H", raw, body), points, claimant)
        if hidden:
            # An explicit fog record can retain hints such as Sea. A name
            # that failed to decode must not restore the original terrain.
            concealed = {"hidden": True, "owner": None, "field": None, "terrain": None}
            if valid:
                return concealed
            # A string terminator can also resemble the header for #79.
            fallback = concealed
            continue
        if valid and known_owner:
            record = {"name": decoded, "owner": owner if owner not in (0, 65535) else None,
                      "field": _source(raw, body), "terrain": None}
            if mask is not None:
                record.update(terrain=desktop_map.terrain_key(mask), terrain_bits=hex(mask))
                # The population word is in tens. Zero is also used when the
                # observer has no local population information.
                residents, = struct.unpack_from("<H", raw, offset - 12)
                if 0 < residents <= 32767:
                    record["population"] = residents * 10
                # Only the observer's live province record can place a fort.
                # Do not infer one from PD, a capital name or a battle replay.
                fort = raw[body + 43]
                if fort in desktop_map.FORTS and not (mask | anchor.mask) & desktop_map.CAVE_WALL:
                    frame, label = desktop_map.FORTS[fort]
                    holder, = struct.unpack_from("<H", raw, body + 36)
                    record["fort"] = dict(id=fort, frame=frame, name=label,
                                          owner=holder if holder and holder in gamedata.nations() else None)
            if mask is not None or anchor is None:
                return record
            if fallback is None:
                fallback = record
    return fallback


def reported_land(raw, vcr, province, anchor):
    """Use the selected VCR only. Siege and relief battles need not have the
    land owner as the defending nation, or either army as the dominion owner.
    """
    if raw[vcr:vcr + len(trn_parse.VCR_MAGIC)] != trn_parse.VCR_MAGIC:
        return None, None
    for body, _, _ in _records(raw, province, (), replay=vcr):
        return _source(raw, body), _terrain(raw, body, anchor)
    return None, None


def reported_field(raw, vcr, province):
    return reported_land(raw, vcr, province, None)[0]


def _write(buf, body, settings, player, enemy):
    # The preparation host can give a newly claimed province a free point
    # even with #defence 0. Set the real value after hosting. The engine
    # generates these troops separately from the ordinary BCD roster.
    if "pd" in settings:
        buf[body + 44] = settings["pd"]
    if "poptype" in settings:
        struct.pack_into("<H", buf, body + 51, settings["poptype"])
    if "dominion" in settings:
        candles = settings["dominion"]
        nation = player if candles > 0 else enemy if candles < 0 else NO_DOMINION
        struct.pack_into("<H", buf, body + 38, settings.get("dominion_nation", nation))
        buf[body + 53] = abs(candles)
    for index, key in enumerate(SCALES):
        if key in settings:
            struct.pack_into("b", buf, body + 45 + index, settings[key])


def prepare(save, province, defender, player, enemy, settings, *, terrain=None):
    """Patch only the newly generated test world and its two turn views."""
    validate(settings)
    if settings.get("dominion_nation") in (player, enemy):
        raise ValueError("参战国的神域请使用我方或敌方")
    world = save / "ftherlnd"
    buf = bytearray(world.read_bytes())
    try:
        body, original = _land(buf, province, defender)
        _write(buf, body, settings, player, enemy)
        _check_defence(buf, body, settings)
        actual = _read(buf, body, player, enemy)
    except ValueError:
        if settings or terrain:
            raise
        return None  # An unfamiliar layout must not block an unmodified run.
    if terrain and _terrain(buf, body, terrain) != desktop_map.terrain_key(terrain.mask):
        raise ValueError("战前存档的实际地形与所选战场不一致")
    if settings:
        updates = {world: buf}
        for turn in save.glob("*.trn"):
            view = bytearray(turn.read_bytes())
            offset, _ = _land(view, province, defender, original=original)
            _write(view, offset, settings, player, enemy)
            _check_defence(view, offset, settings)
            updates[turn] = savecrc.fix(bytes(view))
        if len(updates) != 3:
            raise ValueError("战前存档缺少双方回合文件")
        for path, data in updates.items():
            path.write_bytes(data)
    return actual


def at_battle(raw, vcr, province, defender, player, enemy, settings, *, terrain=None):
    """Read the opening province snapshot, before end-of-turn scale drift."""
    try:
        body, _ = _land(raw, province, defender, replay=vcr)
        actual = _read(raw, body, player, enemy)
    except ValueError:
        if settings or terrain:
            raise
        return None
    if terrain and _terrain(raw, body, terrain) != desktop_map.terrain_key(terrain.mask):
        raise ValueError("回放中的开战地形与所选战场不一致")
    _check_defence(raw, body, settings)
    if (any(actual.get(k) != v for k, v in settings.items()) or
            ("dominion" in settings and actual.get("dominion_nation") != settings.get("dominion_nation"))):
        raise ValueError("回放中的开战神域或天平与指定值不符")
    return actual
