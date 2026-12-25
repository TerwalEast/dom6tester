"""Resolve selected turn data identically for preview, staging and inspection."""
import hashlib

from .arena import arena_mods
from . import config, lineage, research, savecrc
from .platform_paths import mod_roots


def mod_index(root, engine=None):
    index = {}
    for folder in (*mod_roots(root, engine), config.RESOURCES_DIR / "mods"):
        if folder.is_dir():
            for path in sorted(folder.glob("*/*.dm")) + sorted(folder.glob("*.dm")):
                index.setdefault(path.name, []).append(path)
    return index


def _recorded_mods(raw, root, engine):
    index = mod_index(root, engine)
    names, unknown = arena_mods.save_mod_names(raw, index)
    missing = [name for name in unknown if not arena_mods.arena_managed_mod(name)]
    if missing:
        raise ValueError("找不到存档所需 Mod：" + ", ".join(missing))
    return {name: index[name] for name in names}


def _arena_sources(mods):
    return [paths[0] for name, paths in mods.items() if not arena_mods.arena_managed_mod(name)]


def source_mods(raw, root, engine=None):
    return _arena_sources(_recorded_mods(raw, root, engine))


def inspection_mods(raw, root, engine=None):
    """The displayed flags follow the original mod order, including OneAge.

    Match the recorded folder against installed copies only. Never use a path
    from a turn file to open a file. Keep the arena's mod choices unchanged.
    """
    mods = _recorded_mods(raw, root, engine)
    roots = {*mod_roots(root, engine), config.RESOURCES_DIR / "mods"}
    art = []
    for name, paths in mods.items():
        try:
            folder = arena_mods.save_mod_folder(raw, name)
        except ValueError:
            art.append(paths[0])
        else:
            art.append(next((p for p in paths if ("" if p.parent in roots else p.parent.name) == folder),
                            paths[0]))
    return _arena_sources(mods), art


def selected_turns(turn, raw, picks):
    if savecrc.fix(raw) != raw:
        raise ValueError(f"{turn.name} 文件校验失败，请重新获取回合文件")
    wanted = {turn.name}
    wanted.update(p.get("trn", turn.name) for p in picks)
    views = {}
    for path, data, nation in research.matching_turns(turn, raw):
        if path.name in wanted:
            views[path.name] = (path, data, nation, hashlib.sha256(data).hexdigest())
            if len(views) == len(wanted):
                break
    if views.keys() != wanted:
        raise ValueError("部队来源缺失或不属于同一局同一回合，请刷新存档")
    for pick in picks:
        path, _, nation, digest = views[pick.get("trn", turn.name)]
        if pick.get("turn_hash", digest) != digest or (pick["kind"] == "own" and pick["nation"] != nation):
            raise ValueError(f"{path.name} 已变更，请重新选择部队")
    return views


def previous_arena_orders(raw, orders):
    """The host leaves the submitted .2h in place when advancing a game."""
    return (len(orders) >= 38 and orders[:6] == raw[:6] and orders[10:14] == raw[10:14]
            and orders[18:22] == bytes(4) and orders[22:30] == raw[22:30]
            and 0 < int.from_bytes(orders[14:18], "little") < int.from_bytes(raw[14:18], "little")
            and savecrc.fix(orders) == orders)


def paired_orders(path, raw):
    paired = path.with_suffix(".2h")
    if paired.is_symlink() or not paired.is_file():
        return None, False
    orders = paired.read_bytes()
    if (orders[14:18] != raw[14:18] and lineage.TRIAL.fullmatch(path.parent.name)
            and (path.parent.parent.parent / "plan.json").is_file() and previous_arena_orders(raw, orders)):
        # No orders have been entered for this side in the new turn.
        return None, False
    if (orders[14:18] != raw[14:18] or orders[22:30] != raw[22:30]
            or orders[:6] != raw[:6] or orders[10:14] != raw[10:14] or savecrc.fix(orders) != orders):
        return None, True
    return orders, False


def checked_orders(path, raw, picks):
    """Bind a confirmed roster to exactly the commands used for that national view."""
    orders, stale = paired_orders(path, raw)
    digest = hashlib.sha256(orders).hexdigest() if orders else None
    for pick in picks:
        if (pick["kind"] == "own" and pick["nation"] == research.file_nation(raw)
                and pick.get("trn", path.name) == path.name
                and pick.get("order_hash", digest) != digest):
            raise ValueError(f"{path.with_suffix('.2h').name} 已变化，请先刷新 .2h")
    return orders, stale, digest
