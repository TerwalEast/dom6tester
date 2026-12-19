"""Select the host at the process boundary. Optional integrations load on demand."""
import sys

from .base import Capture, Host


def current() -> Host:
    if sys.platform == "win32":
        from .windows import Windows
        return Windows()
    if sys.platform == "darwin":
        from .macos import MacOS
        return MacOS()
    return Host()


def require_capture() -> Capture:
    provider = current().capture()
    if provider is None:
        raise ValueError("当前环境不支持采集详细战斗日志，请关闭采集后重试")
    return provider
