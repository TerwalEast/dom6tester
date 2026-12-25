"""Resolve force selections against staged national turns."""
from __future__ import annotations

from pathlib import Path

from .. import config, research, trn_parse
from ..portable_paths import filename
from ..turn_sources import paired_orders


def explicit_trn(side: dict, folder: Path) -> Path:
    path = folder / filename(side["trn"])
    if path.suffix.lower() != ".trn" or not path.is_file():
        raise ValueError(f"找不到已选回合文件 {path.name}")
    return path


def read_side(side: dict, folder: Path) -> tuple[Path, bytes, bytes | None]:
    path = explicit_trn(side, folder)
    raw = path.read_bytes()
    # The observer and the army's owner can differ on either side.
    orders = None
    if research.file_nation(raw) == side["nation"]:
        orders, _ = paired_orders(path, raw)
    return path, raw, orders


def _resolve_report(folder, side, pick, cache):
    """Validate the report against the exact observer before copying byte offsets."""
    province = pick["province"]
    observer = pick.get("trn") or side["battle_trn"]
    path = explicit_trn({"trn": observer}, folder)
    if path not in cache:
        cache[path] = path.read_bytes()
    raw = cache[path]
    reports = trn_parse.battle_reports(raw, province)
    index = pick.get("seq", 0)
    role = pick.get("copy")
    phase = pick.get("phase", "before")
    if (type(index) is not int or not 0 <= index < len(reports)
            or role not in ("attacker", "defender") or phase not in ("before", "after")):
        raise ValueError(f"{observer} 的省份 {province} 战报选择无效")
    report = reports[index]
    nation = side["nation"]
    if nation != report[role] or pick.get("seed", report["seed"]) != report["seed"]:
        raise ValueError(f"{observer} 的省份 {province} 战报已变化，请重新选择")
    pick.update(attacker=report["attacker"], defender=report["defender"],
                seq=index, timing={nation: phase})
    if observer != side["trn"]:
        pick["_report_raw"] = raw


def apply_side_picks(cfg: dict) -> None:
    """Resolve each selected force against its own staged observer turn."""
    cache = {}
    for key in ("player", "enemy"):
        side = cfg[key]
        folder = config.save_dir(side["save"])
        picks = side["picks"]
        if not picks:
            raise ValueError("双方都需要至少一个部队来源")
        for pick in picks:
            province = pick["province"]
            if type(province) is not int or province <= 0 or pick["nation"] != side["nation"]:
                raise ValueError("参战部队的省份或国家无效")
            kind = pick["kind"]
            if "formation" in pick and (kind != "scout" or pick["nation"] != 0):
                raise ValueError("只有独立势力的侦察报告可以使用军谱编制")
            if kind == "battle":
                _resolve_report(folder, side, pick, cache)
            elif kind in ("own", "scout"):
                pick["copy"] = kind
            else:
                raise ValueError(f"未知的军队来源 {kind}")
        # A private turn may supply own units alongside the map observer's scouting.
        observer = side["battle_trn"]
        if observer != side["trn"] and any(p["kind"] == "scout" for p in picks):
            side["_scout_raw"] = explicit_trn({"trn": observer}, folder).read_bytes()
        side["provinces"] = list(dict.fromkeys(p["province"] for p in picks))
