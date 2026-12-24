"""Private subprocess dispatch. Load only the requested operation."""
import argparse
import contextlib
import json
from pathlib import Path
import sys

from .desktop_jobs import install_worker_cleanup
from .jobs.files import emit, load


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("inspect", "turn-trace", "preview", "run", "worker", "open", "plan", "series", "recapture"))
    parser.add_argument("path", type=Path)
    parser.add_argument("other", nargs="?")
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    if args.action == "inspect":
        from .jobs.inspection import inspect
        with contextlib.redirect_stdout(sys.stderr):
            result = inspect(args.path, args.engine)
        emit(**result)
    elif args.action == "turn-trace":
        from .jobs.turn_trace import run
        install_worker_cleanup()
        with contextlib.redirect_stdout(sys.stderr):
            result = run(args.path, json.load(sys.stdin), args.engine)
        emit(**result)
    elif args.action == "preview":
        from .deployment import preview
        with contextlib.redirect_stdout(sys.stderr):
            result = preview(args.path, json.load(sys.stdin), args.engine)
        emit(**result)
    elif args.action in ("run", "series"):
        from .jobs.batch import run, series
        from .jobs.progress import BatchFailed, brief
        try:
            output = Path(args.other).resolve()
            if args.action == "run":
                run(args.path, output)
            else:
                series(json.loads(load(args.path)), output)
        except BatchFailed:
            sys.exit(1)  # The scheduler sent the diagnostic before stopping.
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            emit(error=brief(exc), message=f"无法启动测试 · {brief(exc)}", failed=True)
            sys.exit(1)
    elif args.action == "plan":
        from .jobs.batch import save_plan
        with contextlib.redirect_stdout(sys.stderr):
            result = save_plan(json.load(sys.stdin), args.path)
        emit(**result)
    elif args.action == "recapture":
        from .jobs.recapture import recapture
        install_worker_cleanup()
        try:
            recapture(Path(args.other).resolve(), json.loads(load(args.path)))
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            emit(error=str(exc))
            sys.exit(1)
    elif args.action == "worker":
        from .jobs.trial import worker
        install_worker_cleanup()
        worker(args.path, int(args.other))
    else:
        from .jobs.viewer import open_save
        open_save(args.path, args.other, args.engine)


if __name__ == "__main__":
    main()
