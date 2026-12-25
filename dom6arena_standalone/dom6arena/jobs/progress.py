"""Batch diagnostics shared by the desktop event stream and the local log."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from datetime import datetime
import time

from .files import emit


def record_cancellation(output, job):
    """Only append to an existing log of this job inside the given output."""
    from ..chronicle import ENTRY, checked, folder_for

    if not job.name.startswith("Arena") or not ENTRY.fullmatch(job.name):
        return
    with suppress(OSError, ValueError):
        if folder_for(output, job.name) != job:
            return
        path = checked(job, "batch.log")
        if path.is_file():
            with path.open("a", encoding="utf-8") as stream:
                stamp = datetime.now().isoformat(sep=" ", timespec="milliseconds")
                stream.write(f"{stamp}  已取消，已完成的存档已保留\n")


class BatchFailed(RuntimeError):
    """The cause has already been delivered to the desktop."""


def brief(error):
    """Keep stack traces in the original attempt log, out of the status bar."""
    lines = str(error).strip().splitlines()
    return (lines[-1].strip() if lines else type(error).__name__)[:600]


@contextmanager
def batch_log(job, started):
    """Only the scheduler writes batch.log, even when several engines run."""
    stream = None
    try:
        try:
            stream = (job / "batch.log").open("x", encoding="utf-8")
        except OSError as exc:
            emit(message=f"无法创建 batch.log，请从界面导出日志 · {brief(exc)}")

        def report(message, *, detail="", **event):
            nonlocal stream
            now = datetime.now().isoformat(sep=" ", timespec="milliseconds")
            elapsed = time.monotonic() - started
            line = f"{now}  +{elapsed:7.2f}s  {message}"
            if detail:
                line += " · " + detail
            line = " ".join(line.splitlines())
            if stream is not None:
                try:
                    stream.write(line + "\n")
                    stream.flush()
                except OSError as exc:
                    with suppress(OSError):
                        stream.close()
                    stream = None
                    emit(message=f"写入 batch.log 失败，请从界面导出日志 · {brief(exc)}")
            emit(log=line, message=message, **event)

        try:
            yield report
        except Exception as exc:
            reason = brief(exc)
            report(f"已停止 · {reason}", error=reason, failed=True)
            raise BatchFailed(reason) from exc
    finally:
        if stream is not None:
            with suppress(OSError):
                stream.close()


class TrialProgress:
    """Publish short stage changes without streaming raw engine output."""

    def __init__(self, work):
        self.path = work / "stages.log"
        self.started = time.monotonic()

    def __call__(self, stage):
        line = f"{time.monotonic() - self.started:.2f}s · {stage}"
        print(f"[阶段] {line}", flush=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")


def read_stages(job, number, offset):
    path = job / "work" / f"{job.name}_{number:03d}" / "stages.log"
    try:
        with path.open("rb") as stream:
            stream.seek(offset)
            data = stream.read()
    except FileNotFoundError:
        return offset, []
    # A worker may still be appending the last UTF-8 line. Consume it only
    # when complete, before publish() removes the worker's scratch directory.
    complete = data[:data.rfind(b"\n") + 1]
    return offset + len(complete), complete.decode("utf-8", errors="replace").splitlines()
