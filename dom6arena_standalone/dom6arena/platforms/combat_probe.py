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


def _reader(frame):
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

    return read


def _sample(frame):
    read = _reader(frame)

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
            if _trace_ids:
                _finish_trace(frame)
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
    global _trace_ids
    _trace_ids = []
    _payments.clear()
    request = Path("trace.units")
    if request.is_file():
        _trace_ids = sorted(set(json.loads(request.read_text(encoding="ascii"))))
        if not _trace_ids or any(type(uid) is not int or not 0 <= uid < 600000 for uid in _trace_ids):
            raise ValueError("回放单位编号无效")
        for address in (PAY_TEMP, PAY_CARRIED):
            point = target.BreakpointCreateBySBAddress(target.ResolveFileAddress(address))
            if point.GetNumLocations() != 1:
                raise ValueError("无法定位施法宝石扣除点")
            point.SetScriptCallbackFunction(__name__ + ".payment")
    for address in (FINISHED, ROLL_OVER):
        point = target.BreakpointCreateBySBAddress(target.ResolveFileAddress(address))
        if point.GetNumLocations() != 1:
            raise ValueError("无法定位本版游戏的战斗记录")
        point.SetScriptCallbackFunction(__name__ + ".record")
        if address == ROLL_OVER:
            point.SetOneShot(True)

# Optional read-only observations for the isolated, version-checked 6.40
# replay only. No extra breakpoints for the ordinary journal or host.
PAY_TEMP = 0x1006FDD90
PAY_CARRIED = 0x1006FDDA8
COMMANDERS = 0x154619B64
UNITS = 0x120D81E28
_trace_ids = []
_payments = []


def _reg(frame, index):
    value = frame.FindRegister("x" + str(index))
    if not value.IsValid() or value.GetError().Fail():
        raise ValueError("无法读取本次施法记录")
    return value.GetValueAsUnsigned() & 0xffffffff


def payment(frame, bp, internal_dict):
    """Just before each byte store: w10 is the debit, w9 the remainder.

    Blood sacrifices take a separate branch. Never derive a payment from
    spell cost, from the requested amount or from a permission to use gems.
    """
    try:
        count = _reg(frame, 10)
        if count == 0:
            return False
        pc = frame.GetPCAddress().GetFileAddress()
        temporary = pc == PAY_TEMP
        uid, com, path, remaining = (_reg(frame, i) for i in (26, 20, 21, 9))
        if (pc not in (PAY_TEMP, PAY_CARRIED) or not 0 <= path < 8 or uid >= 600000
                or com >= 50000 or count + remaining > 127 or len(_payments) >= 50000):
            raise ValueError("施法扣减记录超出已验证的字段范围")
        read = _reader(frame)
        base = COMMANDERS + com * 272
        owner, = struct.unpack("<I", read(base + 0x24, 4))
        before = read(base + (0x105 if temporary else 0xc9) + path, 1)[0]
        if owner != uid or before != count + remaining:
            raise ValueError("施法者或扣减前后的宝石数量不匹配")
        round_no, = struct.unpack("<i", read(ROUND, 4))
        _payments.append([uid, path, count, remaining, temporary, round_no])
    except Exception as exc:
        Path("combat.error").write_text(str(exc), encoding="utf-8")
    return False


def _finish_trace(frame):
    """Check only replay participants at the end, before strategic retreat."""
    read = _reader(frame)
    escaped, standing, fallen = [], [], []
    province, = struct.unpack("<i", read(LAND, 4))
    # Coalesce nearby IDs to avoid one debugger round trip per soldier.
    pos = 0
    while pos < len(_trace_ids):
        first = _trace_ids[pos]
        end = pos + 1
        while end < len(_trace_ids) and _trace_ids[end] - first < 512:
            end += 1
        buf = read(UNITS + 264 * first + 0x80, 264 * (_trace_ids[end - 1] - first) + 34)
        for uid in _trace_ids[pos:end]:
            kind, hp, where, nation = struct.unpack_from("<Hhh26xH", buf, 264 * (uid - first))
            if where == -9 and hp > 0:
                escaped.append([uid, kind, nation])
            elif where == province and hp > 0:
                standing.append([uid, kind, nation])
            elif kind and hp <= 0:
                fallen.append([uid, kind, nation])
        pos = end
    trace = dict(payments=_payments, escaped=escaped, standing=standing, fallen=fallen)
    Path("trace.json").write_text(json.dumps(trace), encoding="ascii")
