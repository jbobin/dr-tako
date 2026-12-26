"""The files of a repository shared read and write that Git acts on by itself: its configuration and hooks. An agent
can change them, and your next `git status` may then run a program of its choice. They are noted at the start and
compared at the stop, by reading them: running `git` there is what must not happen first.

After the session these files may be the agent's, so links are not followed and only ordinary files are read."""
import hashlib
import os
from pathlib import Path
import re
import stat

NOTICE = "Git files changed"
MAX_BYTES, MAX_ENTRIES, MAX_REPOSITORIES = 1_000_000, 200, 50

def _hash(data):
    return hashlib.sha256(data).hexdigest()[:16]

def _read(path):
    """Up to MAX_BYTES of an ordinary file, or None."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            return stream.read(MAX_BYTES) if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) else None
    except OSError:
        return None

def _state(path):
    """What is at `path`, as text that changes when it does; None for nothing."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return "link " + os.readlink(path)
    except OSError:
        return None
    if stat.S_ISDIR(info.st_mode):
        return "folder"
    return f"{info.st_size} {info.st_mode & 0o111 != 0} {_hash(_read(path) or b'')}"

def _entries(folder):
    try:
        return sorted(entry.name for entry in os.scandir(folder))[:MAX_ENTRIES]
    except OSError:
        return []

def _config_lines(path):
    return [line.strip() for line in (_read(path) or b"").decode("utf-8", "replace").splitlines() if line.strip()]

def _repositories(folder):
    """The shared folder itself, and the repositories directly inside it."""
    inner = [folder / name for name in _entries(folder)]
    return [folder, *(path for path in inner if not path.is_symlink() and os.path.lexists(path / ".git"))][:MAX_REPOSITORIES]

def _hook_folders(repository, lines):
    """.git/hooks, and the folder that `core.hooksPath` names if an agent could write there."""
    yield repository / ".git" / "hooks"
    for line in lines:
        found = re.fullmatch(r"hookspath\s*=\s*\"?([^\"]+?)\"?", line, re.IGNORECASE)
        if found:
            path = Path(os.path.normpath(repository / found.group(1)))
            if path != repository and path.is_relative_to(repository):
                yield path
                if path.name == "_":  # husky: its scripts call the ones beside this folder
                    yield path.parent

def look(folder):
    """{"files": {path: state}, "lines": [hash of each configuration line]} for one shared folder."""
    folder, files, seen = Path(folder), {}, []
    def note(path):
        state = _state(path)
        if state:
            files[str(path.relative_to(folder))] = state
        return state
    for repository in _repositories(folder):
        # A link, or a file naming another place: what it points to is not looked at, only that it changed.
        if note(repository / ".git") != "folder":
            continue
        lines = []
        for name in ("config", "config.worktree"):
            note(repository / ".git" / name)
            lines += _config_lines(repository / ".git" / name)
        note(repository / ".git" / "info" / "attributes")
        seen += [_hash(line.encode()) for line in lines]
        for hooks in _hook_folders(repository, lines):
            if note(hooks) == "folder":
                for name in _entries(hooks):
                    if not name.endswith(".sample"):  # Git ignores these
                        note(hooks / name)
    return {"files": files, "lines": sorted(set(seen))}

def shared(entries):
    """The folders among "path:access" entries that an agent can write to."""
    return [entry.rsplit(":", 1)[0] for entry in entries if entry.endswith(":rw")]

def changes(folder, before):
    """(paths added, changed or removed since `before`, configuration lines that were not there)."""
    now = look(folder)
    paths = sorted(path for path in {**before["files"], **now["files"]}
                   if before["files"].get(path) != now["files"].get(path))
    known, added = set(before["lines"]), []
    for path in paths:
        if path.endswith((".git/config", ".git/config.worktree")):
            added += [line for line in _config_lines(Path(folder) / path) if _hash(line.encode()) not in known]
    return paths, added
