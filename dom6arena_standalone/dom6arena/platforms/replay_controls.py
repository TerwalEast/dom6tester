"""Main-thread controls for the private macOS replay viewer, loaded by LLDB."""
from pathlib import Path
import re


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
            location:NSMakePoint(0,0) modifierFlags:0 timestamp:[NSProcessInfo processInfo].systemUptime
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
        raise ValueError("首份战报与目标场次不同，请在详情中手动播放")
    return b"modechange: mode 1, oldmode 4" in log[battle.end():]


def post_key(frame, step):
    import lldb
    code, char = KEYS[step]
    options = lldb.SBExpressionOptions()
    options.SetLanguage(lldb.eLanguageTypeObjC_plus_plus)
    options.SetIgnoreBreakpoints(True)
    options.SetTimeoutInMicroSeconds(8000000)
    result = frame.EvaluateExpression(EVENT % (char, char, code), options)
    if not result.GetError().Success():
        raise ValueError("无法控制本次回放窗口，请在详情中手动播放")
    return result.GetValueAsSigned() > 0


def draw(frame, bp, internal_dict):
    global _step
    try:
        log = Path("log.txt")
        if not log.exists() or not ready(_step, log.read_bytes(), _nation, _seed):
            return False
        if not post_key(frame, _step):
            return False
        _step += 1
        Path("replay." + str(_step)).touch()
        if _step == len(KEYS):
            # Stop intercepting draws before fast-forwarding the battle.
            bp.GetBreakpoint().SetEnabled(False)
    except Exception as exc:
        bp.GetBreakpoint().SetEnabled(False)
        Path("replay.error").write_text(str(exc), encoding="utf-8")
    return False


def arm(target, nation, seed):
    global _step, _nation, _seed
    _step, _nation, _seed = 0, nation, seed
    point = target.BreakpointCreateByName("CGLFlushDrawable")
    point.SetScriptCallbackFunction(__name__ + ".draw")
