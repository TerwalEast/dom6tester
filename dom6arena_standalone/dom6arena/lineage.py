"""Campaign identities and ancestry for local archives and exported prebattle games."""
from __future__ import annotations

from hashlib import sha256
import json
import re
from uuid import uuid4

METADATA = ".dom6tester.json"
TRIAL = re.compile(r"(Arena[0-9]{6}_[a-z0-9_]{8})_[0-9]{3,}")
TOKEN = re.compile(r"[0-9a-f]{32}")


def _token(data):
    return sha256(data).hexdigest()[:32]


def identity(header):
    """Use the common game field and internal name, excluding turn and nation."""
    end = header.find(b"O", 38, 166)
    if not header.startswith(b"\x01\x02\x04DOM") or end <= 38:
        return None, None
    name = bytes(c ^ 79 for c in header[38:end])
    trial = name.decode("ascii", errors="replace")
    return _token(header[22:26] + name), trial if TRIAL.fullmatch(trial) else None


def header_of(path):
    if path.is_symlink() or not path.is_file():
        return b""
    with path.open("rb") as file:
        return file.read(166)


def _valid(chain, signature, trial):
    if not signature or not isinstance(chain, list) or not chain:
        return False
    ids = set()
    for node in chain:
        if not isinstance(node, dict):
            return False
        if any(not isinstance(node.get(k), str) for k in ("id", "name", "signature")):
            return False
        if not TOKEN.fullmatch(node["id"]) or not TOKEN.fullmatch(node["signature"]) or node["id"] in ids:
            return False
        if not 0 < len(node["name"]) <= 255:
            return False
        if node.get("from_turn") is not None and (type(node["from_turn"]) is not int
                                                 or not 0 <= node["from_turn"] <= 0xffffffff):
            return False
        if node.get("trial") is not None and (
                not isinstance(node["trial"], str) or not TRIAL.fullmatch(node["trial"])):
            return False
        ids.add(node["id"])
    return chain[-1]["signature"] == signature and chain[-1].get("trial") == trial


def campaign(name, header, *, chain=None, fallback=""):
    signature, trial = identity(header)
    # A manifest can outlive its source files. Still display its saved ancestry.
    if not header and isinstance(chain, list) and chain and isinstance(chain[-1], dict):
        signature, trial = chain[-1].get("signature"), chain[-1].get("trial")
    if _valid(chain, signature, trial):
        # Never copy arbitrary extra fields from a save into a manifest.
        return [{k: node.get(k) for k in ("id", "name", "signature", "trial", "from_turn")} for node in chain]
    signature = signature or _token(fallback.encode())
    return [dict(id=_token(signature.encode() + name.encode()), name=name,
                 signature=signature, trial=trial)]


def _metadata(folder):
    meta = folder / METADATA
    try:
        if not meta.is_symlink() and meta.is_file() and meta.stat().st_size <= 1024 * 1024:
            data = json.loads(meta.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") == 1:
                return data
    except (OSError, ValueError, RecursionError):
        pass  # An absent or stale sidecar must never prevent use of a real save.
    return {}


def is_turn_copy(folder, raw):
    data = _metadata(folder)
    return data.get("turn_copy") is True and _valid(data.get("lineage"), *identity(raw))


def _advanced_trial(folder, raw, chain):
    # Hosting a renamed arena can replace the embedded name. The game ID
    # and original .map still identify it, even several turns later.
    if not isinstance(chain, list) or not chain or not isinstance(chain[-1], dict):
        return False
    trial = chain[-1].get("trial")
    if not isinstance(trial, str) or not TRIAL.fullmatch(trial):
        return False
    script = folder / (trial + ".map")
    return (_valid(chain, _token(raw[22:26] + trial.encode("ascii")), trial)
            and not script.is_symlink() and script.is_file())


def is_copy(folder, raw):
    signature, trial = identity(raw)
    if trial or not signature:
        return bool(trial)
    data = _metadata(folder)
    chain = data.get("lineage")
    return ((data.get("turn_copy") is True and _valid(chain, signature, trial))
            or _advanced_trial(folder, raw, chain))


def from_save(folder, raw):
    chain = _metadata(folder).get("lineage")
    signature, trial = identity(raw)
    if signature and not trial and _advanced_trial(folder, raw, chain):
        chain[-1].update(signature=signature, trial=None)
    result = campaign(folder.name, raw, chain=chain, fallback=sha256(raw).hexdigest())
    result[-1]["name"] = folder.name
    return result


def write_backup(staged, trial, origin, *, snapshot_turn=None):
    # Export is staged atomically. The metadata never touches the original game.
    first = staged / snapshot_turn if snapshot_turn else next(staged.glob("*.trn"))
    signature, embedded = identity(header_of(first))
    if not signature or embedded != trial:
        raise ValueError("战前回合文件与测试局编号不符")
    child = dict(id=uuid4().hex, name=staged.name, signature=signature, trial=trial, from_turn=origin["turn"])
    data = {"version": 1, "lineage": [*origin["lineage"], child]}
    if snapshot_turn:
        data["turn_copy"] = True
    with (staged / METADATA).open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def index(entries):
    """Connect saved branches and direct reruns. Keep a forest if archives were moved."""
    folders = {}
    by_id = {item["id"]: item for item in entries}

    def turn_group(campaign_id, number):
        key = f"turn-{campaign_id}-{number}"
        label = f"第 {number} 回合" if number is not None else "回合未知"
        folders.setdefault(key, dict(name=label, parent=campaign_id, turn=number))
        return key

    for item in entries:
        chain = item.pop("lineage")
        item["campaign"] = chain[-1]["id"]
        previous = None
        for node in chain:
            key = node["id"]
            folder = folders.setdefault(key, dict(name=node["name"], parent=None))
            if node["trial"]:
                origin = TRIAL.fullmatch(node["trial"])[1]
                parent = by_id.get(origin)
                if parent and parent.get("export_signature") == node["signature"]:
                    folder["parent"] = origin
            if previous and not folder["parent"]:
                folder["parent"] = turn_group(previous, node.get("from_turn"))
            previous = key

    for item in entries:
        item.pop("export_signature", None)
        parent = by_id.get(item["parent"]) if isinstance(item["parent"], str) else None
        same_turn = parent and parent["campaign"] == item["campaign"] and parent["turn"] == item["turn"]
        item["tree_parent"] = parent["id"] if same_turn or (parent and parent.get("world")) else turn_group(item["campaign"], item["turn"])

    # Ignore a circular link instead of losing access to every record below it.
    parents = {k: f["parent"] for k, f in folders.items()}
    parents.update((e["id"], e["tree_parent"]) for e in entries)
    visited = set()
    for start in parents:
        key, path = start, set()
        while key and key not in visited:
            if key in path:
                if key in by_id:
                    item = by_id[key]
                    item["tree_parent"] = turn_group(item["campaign"], item["turn"])
                    folders[item["campaign"]]["parent"] = None
                else:
                    folder = folders[key]
                    folders[folder["parent"] if "turn" in folder else key]["parent"] = None
                break
            path.add(key)
            key = parents[key]
        visited.update(path)
    return folders
