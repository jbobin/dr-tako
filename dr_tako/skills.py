"""A folder of your skills, copied into a sandbox each time it starts. Only what was copied is ever replaced or
removed. The agent can read all of it."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from dr_tako import lab
from dr_tako import paths
from dr_tako import sandboxes

# Where each agent looks, under the sandbox user's home, from its documentation.
DESTINATIONS = {"claude": ".claude/skills", "codex": ".agents/skills", "opencode": ".agents/skills"}
MARK = "SKILL.md"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MAX_FILES, MAX_BYTES = 500, 20_000_000

def refuse_lab_data(path):
    """The lab's data folder holds secrets."""
    data = paths.HOME.resolve()
    if path == data or data in path.parents or path in data.parents:
        raise ValueError(f"Skills may not come from {path}: it overlaps the lab's data folder.")

def folders(folder):
    """(name, resolved path) of each skill in `folder`, and what was left out."""
    top = Path(folder).expanduser()
    if not top.is_absolute() or not top.is_dir():
        raise ValueError(f"The skills folder is not an existing absolute directory: {folder}")
    if (top / MARK).exists():
        raise ValueError(f"{folder} is one skill: give the folder that holds it.")
    refuse_lab_data(top.resolve())
    found, skipped = [], []
    for entry in sorted(top.iterdir()):
        if entry.name.startswith("."):
            continue
        if NAME.fullmatch(entry.name) and entry.is_dir() and (entry / MARK).is_file():
            path = entry.resolve()  # a link to a skill kept elsewhere is followed
            refuse_lab_data(path)
            found.append((entry.name, path))
        else:
            skipped.append(f"{entry.name} (not a folder with a {MARK}, or an unusual name)")
    return found, skipped

def names(folder):
    """For display: never fails."""
    try:
        return [name for name, _ in folders(folder)[0]]
    except (OSError, ValueError):
        return []

def described(path):
    """Whether SKILL.md starts with the name and description that Codex requires."""
    with open(path, "rb") as stream:
        head = stream.read(8000).decode("utf-8", "replace").replace("\r\n", "\n")
    block = head[4:].split("\n---", 1)[0].split("\n") if head.startswith("---\n") else []
    return all(any(line.startswith(f"{key}:") for line in block) for key in ("name", "description"))

def read(folder, agent):
    """What would be copied: ({skill: [(relative path, source, mode)]}, notes). Hidden files are left out; a link inside
    a skill is refused, as it could bring in other files of yours."""
    found, notes = folders(folder)
    notes = [f"Skipped {note}." for note in notes]
    skills, count, size = {}, 0, 0
    for name, top in found:
        files = skills[name] = []
        for where, inner, listed in os.walk(top):
            inner[:] = sorted(entry for entry in inner if not entry.startswith("."))
            for entry in [*inner, *sorted(entry for entry in listed if not entry.startswith("."))]:
                path = Path(where) / entry
                info = os.lstat(path)
                if stat.S_ISDIR(info.st_mode):
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"Skill {name}: {path.relative_to(top)} is a link or a special file. Put the file "
                                     "itself in the skill.")
                count, size = count + 1, size + info.st_size
                if count > MAX_FILES or size > MAX_BYTES:
                    raise ValueError(f"{folder} holds more than {MAX_FILES} files or {MAX_BYTES // 10**6} MB of skills.")
                files.append((path.relative_to(top), path, 0o755 if info.st_mode & stat.S_IXUSR else 0o644))
        if agent == "codex" and not described(top / MARK):
            notes.append(f"Codex needs `name` and `description` at the top of {name}/{MARK}.")
    return skills, notes

def stage(skills, where):
    """A copy readable by the sandbox's user, whatever the modes of yours."""
    for name, files in skills.items():
        for relative, source, mode in files:
            target = where / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream, open(target, "wb") as copy:
                shutil.copyfileobj(stream, copy)
            target.chmod(mode)
    for folder, _, _ in os.walk(where):
        os.chmod(folder, 0o755)

def record_path(sandbox):
    return paths.RUN / "loaded" / f"{sandbox}.json"

def load(sandbox, agent, skills, created):
    """Make the sandbox's copies those of `skills`, as `read` gave them. `created`: the sandbox is new, so an old record
    of one with this name says nothing. Returns (names copied, notes)."""
    record = record_path(sandbox)
    previous = [] if created or not record.exists() else json.loads(record.read_text(encoding="utf-8"))
    if not skills and not previous:
        return [], []

    def inside(*command, check=True):
        done = sandboxes.cli("sbx", "exec", sandbox, *command, capture=True, check=False, timeout=300)
        if check and done.returncode:
            raise ValueError(f"Skills could not be copied into {sandbox}: {(done.stderr or done.stdout).strip()[-300:]}")
        return done

    inside("true")  # starting it prints: not an answer
    home = inside("printenv", "HOME").stdout.strip()
    owner = f"{inside('id', '-u').stdout.strip()}:{inside('id', '-g').stdout.strip()}"
    destination = f"{home}/{DESTINATIONS[agent]}"
    for name in previous:
        if NAME.fullmatch(name):
            inside("rm", "-rf", "--", f"{destination}/{name}")
    notes, chosen = [], {}
    for name, files in skills.items():
        if inside("test", "-e", f"{destination}/{name}", check=False).returncode == 0:
            notes.append(f"Not copied: the sandbox already has a skill called {name}.")
        else:
            chosen[name] = files
    record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths.write_atomic(record, json.dumps(sorted(chosen)) + "\n")  # first: a copy cut short is removed next time
    if chosen:
        inside("mkdir", "-p", destination)
        paths.RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=paths.RUN) as temporary:
            stage(chosen, Path(temporary))
            for name in sorted(chosen):
                try:
                    sandboxes.cli("sbx", "cp", str(Path(temporary) / name), f"{sandbox}:{destination}/", capture=True,
                                  timeout=300)
                except subprocess.CalledProcessError as error:
                    raise ValueError(f"Skill {name} could not be copied: {error.stderr.strip()[-300:]}") from None
                # sbx cp keeps your user number, which would leave the sandbox's user unable to change them.
                inside("sudo", "chown", "-R", owner, f"{destination}/{name}")
    lab.runtime_event("skills_loaded", {"session": sandbox, "skills": sorted(chosen)})
    return sorted(chosen), notes
