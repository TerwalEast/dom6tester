"""Stable, source-local choices shared by the web preview and the arena writer."""
import hashlib
import json


def fingerprint(identities):
    # A report can contain several indistinguishable units with no source uid.
    # Number them in reconstruction order, never in the UI's display order.
    return hashlib.sha256(json.dumps(identities).encode()).hexdigest()


def selected(pick, identities):
    selection = pick.get("selection")
    if selection is None:
        return range(len(identities))
    if not isinstance(selection, dict) or selection.get("key") != fingerprint(identities):
        raise ValueError(f"省 {pick['province']} 的名单已变化，请重新筛选参战单位")
    ids = selection.get("ids")
    if (not isinstance(ids, list) or not ids
            or any(type(i) is not int or not 0 <= i < len(identities) for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError(f"省 {pick['province']} 的参战名单无效，请至少选择一个单位")
    return sorted(ids)


def with_mounts(specs, uids):
    """Mounts are inseparable from their rider, even if stored before it."""
    return [s for s in specs if (s["master"] if s["master"] > 0 else s["src_uid"]) in uids]


def tracking_refs(pick, identities):
    """A star labels a source row. It must never select it for deployment."""
    if not pick or not pick.get("_track"):
        return {}
    marked = selected(dict(pick, selection=pick["_track"]), identities)
    return {i: (pick["province"], i) for i in marked}
