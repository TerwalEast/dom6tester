"""Path syntax for archive data is independent of the machine reading it."""
from pathlib import PureWindowsPath
import re

_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$)", re.I)


def filename(value):
    if (not isinstance(value, str) or not value or value.endswith((" ", "."))
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', value)
            or _RESERVED.fullmatch(value.partition(".")[0].rstrip())):
        raise ValueError(f"无效的文件名 {value!r}")
    return value


def basename(value):
    # Old manifests include absolute paths in the source hash table. They
    # are labels only. Never open anything at these historic locations.
    return filename(PureWindowsPath(value).name)


def digest_names(digests):
    result = {}
    for original, digest in digests.items():
        name = basename(original)
        if name in result:
            raise ValueError(f"存档快照文件名重复 {name}")
        result[name] = digest
    return result


def mod_name(value):
    parts = value.replace("\\", "/").split("/")
    if len(parts) > 2 or not parts[-1].lower().endswith(".dm"):
        raise ValueError("Mod 文件名无效")
    return "/".join(filename(part) for part in parts)

