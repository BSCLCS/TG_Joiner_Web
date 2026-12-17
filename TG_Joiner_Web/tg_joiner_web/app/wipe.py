import os
import secrets
import shutil
from pathlib import Path

CHUNK = 1024 * 1024


def shred_file(path: Path) -> int:
    if path.is_symlink():
        path.unlink()
        return 0
    size = path.stat().st_size
    try:
        with open(path, "r+b", buffering=0) as f:
            for filler in (lambda n: secrets.token_bytes(n), lambda n: b"\x00" * n):
                f.seek(0)
                left = size
                while left > 0:
                    n = min(CHUNK, left)
                    f.write(filler(n))
                    left -= n
                f.flush()
                os.fsync(f.fileno())
            f.truncate(0)
    except OSError:
        pass
    try:
        new = path.with_name(secrets.token_hex(8))
        path.rename(new)
        path = new
    except OSError:
        pass
    path.unlink(missing_ok=True)
    return size


def shred_tree(root: Path) -> dict:
    root = Path(root)
    report = {"files": 0, "bytes": 0, "verified_gone": False}
    if not root.exists():
        report["verified_gone"] = True
        return report
    for dirpath, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
        for name in filenames:
            report["bytes"] += shred_file(Path(dirpath) / name)
            report["files"] += 1
        for d in dirnames:
            p = Path(dirpath) / d
            if p.is_symlink():
                p.unlink()
            else:
                try:
                    p.rmdir()
                except OSError:
                    pass
    shutil.rmtree(root, ignore_errors=True)
    report["verified_gone"] = not root.exists()
    return report


STRAY_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".session", ".csv", "-wal", "-shm", "-journal")
SKIP_DIRS = {".venv", "venv", ".git", "node_modules", "__pycache__", "site-packages"}


def scan_for_values(paths, markers):
    needles = {m.lower().encode() for m in markers if m}
    found, files = set(), 0
    for root in paths:
        for dirpath, _dirs, names in os.walk(root, followlinks=False):
            for n in names:
                fp = Path(dirpath) / n
                if fp.is_symlink():
                    continue
                try:
                    data = fp.read_bytes().lower()
                except OSError:
                    continue
                files += 1
                found.update(x for x in needles if x in data)
    return files, len(found)


def find_stray_files(project_root, exclude):
    out, exclude = [], Path(exclude).resolve()
    for dirpath, dirs, names in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and (Path(dirpath) / d).resolve() != exclude]
        out += [str(Path(dirpath, n).relative_to(project_root)) for n in names if n.lower().endswith(STRAY_SUFFIXES)]
    return out
