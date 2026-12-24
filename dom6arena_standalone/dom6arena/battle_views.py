"""Read an archived battle. No live engine or capture support required."""
from functools import lru_cache
import gzip
import json

from . import battle_trace, chronicle, combat_analysis, combat_journal


@lru_cache(maxsize=4)
def read_battle_detail(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


@lru_cache(maxsize=3)
def read_battle_log(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return file.read().split("\n")


def battle_view(directory, game, action, *, unit=None, offset=0):
    trial = game.removeprefix(directory.name + "_")
    if trial == game or not trial.isascii() or not trial.isdecimal():
        raise ValueError("测试场次无效")
    logs = chronicle.checked(directory, "host_logs", f"{game}.log.gz")
    if action == "battle-log":
        return logs
    if action in ("combat-log", "combat-analysis"):
        path = chronicle.checked(directory, "combat_logs", f"{game}.json.gz")
        if not path.is_file():
            raise ValueError("本场没有保存详细战斗日志")
        with gzip.open(path, "rb") as journal:
            # 50,000 rows of up to 200 bytes each, including JSON escapes.
            limit = 64 * 1024 * 1024
            raw = journal.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("详细战斗日志超出格式容量")
        if action == "combat-log":
            return raw
        detail = read_battle_detail(chronicle.checked(directory, "battle_details", f"{game}.json.gz"))
        capture = json.loads(raw)
        detail = {**detail, "participants": [dict(p) for p in detail["participants"]]}
        combat_analysis.restore_scripts(directory, game, capture, detail)
        lines = read_battle_log(logs) if logs.is_file() else ()
        if lines and capture.get("replay"):
            # Keep absolute line numbers for links into the original debug log.
            log = "\n".join(lines)
            block = combat_journal.replay_block(log, capture)
            lines = [""] * log.count("\n", 0, block.offset) + block.text.split("\n")
        return combat_analysis.analyze(capture, detail, lines)
    detail = read_battle_detail(chronicle.checked(directory, "battle_details", f"{game}.json.gz"))
    if action == "battle-detail":
        participants = []
        for row in detail["participants"]:
            metadata = {key: value for key, value in row.items() if key != "events"}
            participants.append({**metadata, "event_count": len(row["events"])})
        result = {**detail, "participants": participants}
        if detail.get("log_matched") and logs.is_file():
            # Limit to the original participant events, even in a log with
            # several engagements. Do not rewrite old archives.
            indices = {line - 1 for unit in detail["participants"] if unit["starting"]
                       for line, _, kind in unit["events"] if kind in ("effect", "retreat", "death")}
            lines = read_battle_log(logs)
            result["departures"] = battle_trace.archived(
                (lines[i] for i in sorted(indices) if 0 <= i < len(lines)), participants, detail["losses"])
        return result

    index, offset = int(unit), int(offset)
    if not 0 <= index < len(detail["participants"]) or offset < 0:
        raise ValueError("日志页码或单位无效")
    timeline = detail["participants"][index]["events"]
    page = timeline[offset:offset + 100]
    raw = read_battle_log(logs) if page else []
    return {"total": len(timeline), "events": [
        {"line": line, "round": round_number, "kind": kind, "text": raw[line - 1].strip()}
        for line, round_number, kind in page
    ]}
