"""LLDB callbacks for the local arm64 6.40 arena host and offline replay viewer.

Loaded by LLDB as a standalone module. The launcher verifies the executable
digest before starting the isolated game. No live-client attach or edits.
"""
import json
from pathlib import Path
import struct

# File addresses, resolved by LLDB for the launched image. Stop after the
# post-victory simulation, before the next battle resets the log.
FINISHED = 0x10054F8CC
ROLL_OVER = 0x10056B4E4
LAST_INDEX = 0x1033E567C
TABLE = 0x1128D13A8
LAND = 0x10347CCA8
WINNER = 0x10354408C
ROUND = 0x106C34778
TICKS = 0x114B73818
ROW = struct.Struct("<iiBB200s2x")
CAPACITY = 50000


def _sample(frame):
    import lldb
    process = frame.GetThread().GetProcess()
    target = process.GetTarget()

    def read(address, size):
        error = lldb.SBError()
        pos = target.ResolveFileAddress(address).GetLoadAddress(target)
        data = process.ReadMemory(pos, size, error)
        if not error.Success() or len(data) != size:
            raise ValueError("无法完整读取战斗记录表")
        return data

    def number(address):
        return int.from_bytes(read(address, 4), "little", signed=True)

    count = number(LAST_INDEX) + 1
    if not 0 < count <= CAPACITY:
        raise ValueError("战斗记录条数异常")
    return ({"province": number(LAND), "winner": number(WINNER),
             "round": number(ROUND), "ticks": number(TICKS), "count": count},
            read(TABLE, count * ROW.size))


def record(frame, bp, internal_dict):
    # A normal duel stops once. In a very large fight set a one-time marker
    # when the game first discards ten rows; a final count alone is ambiguous.
    try:
        if frame.GetPCAddress().GetFileAddress() == ROLL_OVER:
            Path("combat.overflow").touch()
        else:
            meta, data = _sample(frame)
            if Path("combat.table").exists():
                raise ValueError("重复播放了战斗")
            pending = Path("combat.pending")
            with pending.open("xb") as out:
                out.write(json.dumps(meta).encode("ascii") + b"\n")
                out.write(data)
            pending.replace("combat.table")
    except Exception as exc:
        Path("combat.error").write_text(str(exc), encoding="utf-8")
    return False


def viewer_pid(target):
    pid = target.GetProcess().GetProcessID()
    if not 1 < pid < 2 ** 31:
        raise ValueError("未识别到回放窗口进程")
    Path("viewer.pid").write_text(str(pid), encoding="ascii")


def arm(target):
    for address in (FINISHED, ROLL_OVER):
        point = target.BreakpointCreateBySBAddress(target.ResolveFileAddress(address))
        if point.GetNumLocations() != 1:
            raise ValueError("无法定位本版游戏的战斗记录")
        point.SetScriptCallbackFunction(__name__ + ".record")
        if address == ROLL_OVER:
            point.SetOneShot(True)
