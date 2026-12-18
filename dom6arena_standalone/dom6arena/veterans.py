"""Personal state in Dom6 641, relative to the unit ID (not the .trn prefix).

Only persistent conditions are portable. Do not transplant a whole troop slot,
live combat effects, nation/squad links, items or Hall of Fame references.
"""
import struct

from .inspector import additions

# Persistent subset of Inspector gamedata/afflictions.csv. Ignore the unknown
# bit 11, cleared on diseased commanders at battle start by the game.
CONDITIONS = {0: "疾病", 1: "诅咒", 3: "瘟疫", 12: "失明", 18: "跛足",
              19: "独眼", 20: "虚弱", 21: "怯战", 22: "失语", 23: "胸伤",
              24: "残废", 25: "痴愚", 26: "不愈之伤", 30: "断臂", 31: "断首",
              32: "萎缩", 33: "食肉癖", 37: "失智", 39: "腐化气息"}
MASK = sum(1 << bit for bit in CONDITIONS)
HERO_OFFSET = 122
DEFAULTS = dict(xp=True, health=True, hero=True)


def options(value):
    if not isinstance(value, dict) or any(k not in DEFAULTS or type(v) is not bool
                                         for k, v in value.items()):
        raise ValueError("无效的单位状态选项")
    return {**DEFAULTS, **value}


def read(raw, off):
    bits, = struct.unpack_from("<Q", raw, off + 4)
    hp, xp = struct.unpack_from("<H4xH", raw, off + 34)
    return dict(hp=hp, xp=xp, conditions=bits & MASK,
                loss=raw[off + 75] if bits & 1 else 0)


def ability(tail):
    code, strength = struct.unpack_from("<HH", tail, HERO_OFFSET)
    return (code, strength) if code and strength else (0, 0)


def describe(state, com):
    if state is None:
        return None
    code, strength = ability(com["tail"]) if com else (0, 0)
    return dict(xp=state["xp"], hp=state["hp"], loss=state["loss"],
                wounds=[name for bit, name in CONDITIONS.items() if state["conditions"] & (1 << bit)],
                hero=dict(code=code, strength=strength,
                          name=additions().get("heroes", {}).get(str(code), f"#{code}"))
                if code else None)


def prepare(state, switches, hero):
    """A disabled category clears the borrowed slot. Unknown HP stays engine-owned."""
    known = state or {}
    return dict(xp=known.get("xp", 0) if switches["xp"] else 0,
                hp=known.get("hp") if switches["health"] else None,
                conditions=known.get("conditions", 0) if switches["health"] else 0,
                loss=known.get("loss", 0) if switches["health"] else 0,
                hero=hero if state and switches["hero"] else (0, 0))


def apply(buf, off, state, tail=None):
    flags, = struct.unpack_from("<Q", buf, off + 4)
    struct.pack_into("<Q", buf, off + 4, (flags & ~MASK) | state["conditions"])
    struct.pack_into("<H", buf, off + 40, state["xp"])
    buf[off + 75] = state["loss"]
    if state["hp"]:
        struct.pack_into("<H", buf, off + 34, state["hp"])
    if tail is not None:
        struct.pack_into("<HH", buf, tail + HERO_OFFSET, *state["hero"])

