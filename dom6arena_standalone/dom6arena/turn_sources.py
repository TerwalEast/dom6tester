"""Resolve selected turn data identically for preview, staging and inspection."""
import hashlib

from .arena import arena_mods
from . import config, research, savecrc
from .platform_paths import mod_roots


def mod_index(root, engine=None):
    index = {}
    for folder in (*mod_roots(root, engine), config.RESOURCES_DIR / "mods"):
        if folder.is_dir():
            for path in sorted(folder.glob("*/*.dm")) + sorted(folder.glob("*.dm")):
                index.setdefault(path.name, []).append(path)
    return index


def source_mods(raw, root, engine=None):
    index = mod_index(root, engine)
    names, unknown = arena_mods.save_mod_names(raw, index)
    missing = [name for name in unknown if not arena_mods.arena_managed_mod(name)]
    if missing:
        raise ValueError("找不到存档所需 Mod：" + ", ".join(missing))
    return [index[name][0] for name in names if not arena_mods.arena_managed_mod(name)]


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


def paired_orders(path, raw):
    paired = path.with_suffix(".2h")
    if paired.is_symlink() or not paired.is_file():
        return None, False
    orders = paired.read_bytes()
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
