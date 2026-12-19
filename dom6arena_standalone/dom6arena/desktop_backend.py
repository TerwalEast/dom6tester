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
    parser.add_argument("action", choices=("inspect", "preview", "run", "worker", "open", "plan", "series", "recapture"))
    parser.add_argument("path", type=Path)
    parser.add_argument("other", nargs="?")
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    if args.action == "inspect":
        from .jobs.inspection import inspect
        with contextlib.redirect_stdout(sys.stderr):
            result = inspect(args.path, args.engine)
        emit(**result)
    elif args.action == "preview":
        from .deployment import preview
        with contextlib.redirect_stdout(sys.stderr):
            result = preview(args.path, json.load(sys.stdin), args.engine)
        emit(**result)
    elif args.action == "run":
        from .jobs.batch import run
        run(args.path, Path(args.other).resolve())
    elif args.action == "plan":
        from .jobs.batch import save_plan
        with contextlib.redirect_stdout(sys.stderr):
            result = save_plan(json.load(sys.stdin), args.path)
        emit(**result)
    elif args.action == "series":
        from .jobs.batch import series
        series(json.loads(load(args.path)), Path(args.other).resolve())
    elif args.action == "recapture":
        from .jobs.recapture import recapture
        install_worker_cleanup()
        try:
            summary = recapture(Path(args.other).resolve(), json.loads(load(args.path)))
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            emit(error=str(exc))
            sys.exit(1)
        emit(combat=summary)
    elif args.action == "worker":
        from .jobs.trial import worker
        install_worker_cleanup()
        worker(args.path, int(args.other))
    else:
        from .jobs.viewer import open_save
        open_save(args.path, args.other, args.engine)


if __name__ == "__main__":
    main()
