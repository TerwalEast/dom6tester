"""Job files and progress events."""
from __future__ import annotations

import json
from pathlib import Path
import time

from ..portable_paths import digest_names


def portable_settings(settings):
    if other := settings.get("opponent"):
        return dict(settings, opponent=dict(other, hashes=digest_names(other["hashes"])))
    return settings


def manifest(settings, digests, battles, **extra):
    """Persist filenames, not the absolute paths used during source checks."""
    return dict(settings=portable_settings(settings), source_hashes=digest_names(digests),
                battles=battles, **extra)


def dump(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # A concurrent reader (including the archive list) can briefly hold
    # the old file open on Windows. Never expose partially written JSON.
    for delay in (0.02, 0.05, 0.1, 0.2, None):
        try:
            temp.replace(path)
            break
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def load(path):
    return Path(path).read_text(encoding="utf-8")


def emit(**event):
    print(json.dumps(event, ensure_ascii=False), flush=True)
