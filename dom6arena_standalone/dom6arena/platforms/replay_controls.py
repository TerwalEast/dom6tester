"""Main-thread controls for the private macOS replay viewer, loaded by LLDB."""
from pathlib import Path
import os
import re
import time


# Local AppKit queue only. Never address the frontmost app or post system keys.
KEYS = ((36, r"\r"), (9, "v"), (17, "t"))
EVENT = '''@import AppKit;
NSApplication *app = [NSApplication sharedApplication];
NSWindow *w = [app mainWindow] ?: [app keyWindow];
if (!w) {
    for (NSWindow *candidate in [app windows]) {
        if (candidate.isVisible && candidate.canBecomeKeyWindow) { w = candidate; break; }
    }
}
if (w) {
    for (int k = 10; k <= 11; ++k) {
        NSEvent *key = [NSEvent keyEventWithType:(NSEventType)k
            location:NSMakePoint(0,0) modifierFlags:%d timestamp:[NSProcessInfo processInfo].systemUptime
            windowNumber:w.windowNumber context:nil characters:@"%s" charactersIgnoringModifiers:@"%s"
            isARepeat:NO keyCode:%d];
        [app postEvent:key atStart:NO];
    }
}
(int)w.windowNumber'''


def ready(step, log, nation, seed):
    """Advance on actual game transitions, regardless of loading time or FPS."""
    if step == 0:
        return b"modechange: mode 5, oldmode 4" in log
    if step == 1:
        view = re.search(rb"^Viewmessages player (\d+) game ", log, re.M)
        if view and int(view[1]) != nation:
            raise ValueError("游戏打开了其他国家的回合")
        return bool(view)
    battle = re.search(rb"^Playvcr lnr\d+ def\d+ att\d+ incstle\d+ seed(\d+)\s", log, re.M)
    if not battle:
        return False
    if int(battle[1]) != seed:
        raise ValueError("实际播放的战报与目标场次不同，请手动播放")
    return b"modechange: mode 1, oldmode 4" in log[battle.end():]


def post_event(frame, code, char, plain=None, shift=False):
    import lldb
    options = lldb.SBExpressionOptions()
    options.SetLanguage(lldb.eLanguageTypeObjC_plus_plus)
    options.SetIgnoreBreakpoints(True)
    options.SetTimeoutInMicroSeconds(8000000)
    result = frame.EvaluateExpression(EVENT % (1 << 17 if shift else 0, char, plain or char, code), options)
    if not result.GetError().Success():
        raise ValueError("无法控制本次回放窗口，请在详情中手动播放")
    return result.GetValueAsSigned() > 0


def post_key(frame, step):
    return post_event(frame, *KEYS[step])


# AppKit virtual keycodes on the ANSI keyboard. Only octal character literals
# are embedded in each event. Never interpolate user text as an expression.
_PLAIN = "asdfhgzxcv bqweryt123465=97-80]ou[ip lj'k;\\,/nm. "
_CODES = {c: i for i, c in enumerate(_PLAIN) if c != " "}
_CODES.update({" ": 49, chr(96): 50})
_SHIFTED = dict(zip("!@#$%^&*()_+{}|:\"<>?~", "1234567890-=[]\\;',./" + chr(96)))


def key_info(value):
    char = chr(value)
    plain = _SHIFTED.get(char, char.lower())
    return _CODES[plain], "\\%03o" % value, "\\%03o" % ord(plain), plain != char


def prompt(log, nation):
    # Only the prompt in the selected, single-view copy. No retries.
    prompts = re.findall(rb"^enterpassword (\d+) ", log, re.M)
    return len(prompts) == 1 and int(prompts[0]) == nation


# The Mac 6.40 message list's V command opens a replay by ID. This is the
# viewer selection argument, before it searches the current turn for a VCR.
# Leave the actual battle RNG, save, game data and login flow untouched.
VIEW_BY_SEED = 0x1004F023C


def select_report(frame, bp, internal_dict):
    if _step != 2:
        return False
    bp.GetBreakpoint().SetEnabled(False)
    try:
        player = frame.FindRegister("x0")
        choice = frame.FindRegister("x2")
        if (not player.IsValid() or player.GetValueAsUnsigned() != _nation or
                not choice.IsValid() or not choice.GetValueAsUnsigned()):
            raise ValueError("回放菜单的视角或选项无效，请使用手动播放")
        if choice.GetValueAsUnsigned() != _seed:
            if not choice.SetValueFromCString(str(_seed)) or choice.GetValueAsUnsigned() != _seed:
                raise ValueError("无法选中目标战报，请使用手动播放")
    except Exception as exc:
        Path("replay.error").write_text(str(exc), encoding="utf-8")
    return False


def draw(frame, bp, internal_dict):
    global _step, _next_key
    try:
        log = Path("log.txt")
        if not log.exists():
            return False
        data = log.read_bytes()
        if not ready(_step, data, _nation, _seed):
            if _step == 1 and _input and prompt(data, _nation):
                now = time.monotonic()
                if not _next_key:
                    _next_key = now + .25
                elif now >= _next_key:
                    key = KEYS[0] if _input[0] == 13 else key_info(_input[0])
                    if post_event(frame, *key):
                        _input.pop(0)
                        _next_key = now + .06
            return False
        if _step == 1:
            _input.clear()
        if not post_key(frame, _step):
            return False
        _step += 1
        Path("replay." + str(_step)).touch()
        if _step == len(KEYS):
            bp.GetBreakpoint().SetEnabled(False)
    except Exception as exc:
        _input.clear()
        bp.GetBreakpoint().SetEnabled(False)
        Path("replay.error").write_text(str(exc), encoding="utf-8")
    return False


def arm(target, nation, seed, input_fd=None):
    global _step, _nation, _seed, _input, _next_key
    _step, _nation, _seed = 0, nation, seed
    _input, _next_key = bytearray(), 0
    if input_fd is not None:
        with os.fdopen(input_fd, "rb") as stream:
            _input = bytearray(stream.read(65))
        if not 0 < len(_input) <= 64 or any(not 32 <= n <= 126 for n in _input):
            raise ValueError("无法自动输入，请在游戏窗口输入")
        _input.append(13)
    if Path("trace.units").is_file():
        point = target.BreakpointCreateBySBAddress(target.ResolveFileAddress(VIEW_BY_SEED))
        if point.GetNumLocations() != 1:
            raise ValueError("无法定位当前版本的回放菜单")
        point.SetScriptCallbackFunction(__name__ + ".select_report")
    point = target.BreakpointCreateByName("CGLFlushDrawable")
    point.SetScriptCallbackFunction(__name__ + ".draw")
