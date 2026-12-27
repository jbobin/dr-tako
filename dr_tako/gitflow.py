"""The git work around a clone: review, commit, apply, discard, sync and push. You drive each step from your computer;
the agent gets nothing new.

The clone is the agent's, so whatever comes out of it is untrusted. It is reviewed on your computer, from fetched
objects, and what is applied or pushed is the commit that was shown, by its id."""
import contextlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse

from dr_tako import lab
from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import session
from dr_tako import settings

SOURCE = "/run/sandbox/source"  # your repository, read only, as the sandbox sees it
# Files whose content some program may run later, without being asked. In lower case, as macOS ignores it.
RUNS_CODE = ("makefile", "gnumakefile", "justfile", ".justfile", "taskfile.yml", "taskfile.yaml", "rakefile",
             "cmakelists.txt", "package.json", ".envrc", ".gitattributes", ".gitmodules", ".lfsconfig", "setup.py",
             "conftest.py", "noxfile.py", "tox.ini", "pyproject.toml", "build.rs", "build.gradle", "build.gradle.kts",
             "dockerfile", "containerfile", "compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml",
             ".pre-commit-config.yaml", ".gitlab-ci.yml")
RUNS_CODE_FOLDERS = (".github", ".githooks", ".husky", "hooks", ".vscode", ".devcontainer")
# What a coding agent on your computer obeys, or starts programs from.
STEERS = ("claude.md", "claude.local.md", "agents.md", "agents.override.md", "gemini.md", ".cursorrules", ".mcp.json",
          "opencode.json", "opencode.jsonc")
STEERS_FOLDERS = (".claude", ".codex", ".cursor", ".agents", ".opencode", ".gemini")
# A snapshot of the clone's work tree as a commit on top of HEAD, without touching its branch or index.
SNAPSHOT = """set -e
cd "$1"
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
export GIT_INDEX_FILE="$d/index"
git read-tree HEAD
git add -A
c=$(git -c user.name=dr-tako -c user.email=dr-tako@localhost -c commit.gpgsign=false \
    commit-tree "$(git write-tree)" -p HEAD -m 'dr-tako snapshot')
git update-ref refs/dr-tako/snapshot "$c"
"""

def safe(text, keep="\n\t"):
    """Text from the clone, so that nothing in it acts on the terminal or reorders what is read."""
    return "".join(c if c in keep or c.isprintable() else repr(c)[1:-1] for c in str(text))

# --- running git ------------------------------------------------------------

def run(command, env=None, timeout=300):
    return subprocess.run(command, env=sandboxes.environment() if env is None else env, capture_output=True,
                          text=True, errors="replace", timeout=timeout)

def checked(done, what):
    if done.returncode:
        raise ValueError(f"{what}: {safe((done.stderr or done.stdout).strip()[-800:])}")
    return done.stdout

def git(repository, *args, check=True, hooks=False, env=None):
    """git on your computer. Hooks are off: a tracked hooks folder may hold what the agent wrote."""
    quiet = [] if hooks else ["-c", "core.hooksPath=/dev/null"]
    done = run([sandboxes.executable("git"), "-C", repository, *quiet, "-c", "submodule.recurse=false", *args], env)
    if check:
        checked(done, f"git {args[0]}")
    return done if not check else done.stdout.rstrip("\n")

def inside(name, *command, check=True):
    """A command in the sandbox."""
    try:
        done = sandboxes.cli("sbx", "exec", name, *command, capture=True, check=False, timeout=300)
    except (subprocess.SubprocessError, UnicodeError) as error:
        raise ValueError(f"{name} could not be asked: {error}") from None
    if check:
        checked(done, f"in {name}")
    return done

def clone_git(name, repository, *args, check=True):
    done = inside(name, "git", "-C", repository, *args, check=check)
    return done if not check else done.stdout.rstrip("\n")

# --- which sandbox ----------------------------------------------------------

def repository(folder):
    done = run([sandboxes.executable("git"), "-C", folder, "rev-parse", "--show-toplevel"])
    if done.returncode:
        raise ValueError(f"{folder} is not in a Git repository.")
    return str(Path(done.stdout.rstrip("\n")).resolve())

def known_clones():
    """(sandbox, agent, repository) for every sandbox that has a clone. Asks `sbx` nothing."""
    made = session.origins()
    found = []
    for name in session.known_sandboxes():
        folder = session.clone_of(name, made.get(name))
        if folder:
            found.append((name, made[name]["agent"], str(Path(folder).resolve())))
    return found

def choose(folder, name=None):
    """The sandbox with a clone of this repository: `name`, or the only one."""
    found = {n: agent for n, agent, clone in known_clones() if clone == folder}
    if name:
        if name not in found:
            raise ValueError(f"{name} has no clone of {folder}.")
        return name
    if not found:
        raise ValueError(f"No sandbox has a clone of {folder}. Make one with `dr-tako run --clone`.")
    if len(found) > 1:
        listed = "".join(f"\n  {n}  ({agent})" for n, agent in found.items())
        raise ValueError(f"Several sandboxes have a clone of this repository: name one with --sandbox.{listed}")
    return next(iter(found))

@contextlib.contextmanager
def opened(name):
    """The sandbox running, so that it can be asked and fetched from. One that was not is stopped again."""
    with session.lab_lock():
        state = sandboxes.states().get(name)
        if state is None:
            raise ValueError(f"{name} no longer exists.")
        if state != "running":
            inside(name, "true")
    try:
        yield
    finally:
        if state != "running":
            with session.lab_lock():
                if name not in session.sandbox_names(session.sessions()):
                    sandboxes.cli("sbx", "stop", name, check=False, capture=True, timeout=180)

# --- looking ----------------------------------------------------------------

def fetch(folder, name):
    """The clone's branches, its HEAD, and the branch it is on (None if detached)."""
    session.fetch_branches(folder, name)
    git(folder, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", f"sandbox-{name}",
        f"+HEAD:refs/dr-tako/{name}/head")
    head = git(folder, "rev-parse", f"refs/dr-tako/{name}/head")
    branch = clone_git(name, folder, "symbolic-ref", "-q", "--short", "HEAD", check=False).stdout.strip()
    return head, branch or None

def snapshot(folder, name):
    """A commit of the clone's work tree on top of its HEAD, fetched to your repository. Returns its id."""
    inside(name, "sh", "-c", SNAPSHOT, "sh", folder)
    ref = f"refs/dr-tako/{name}/snapshot"
    git(folder, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", f"sandbox-{name}",
        f"+refs/dr-tako/snapshot:{ref}")
    return git(folder, "rev-parse", ref)

def tree(folder, commit):
    return git(folder, "rev-parse", f"{commit}^{{tree}}")

def contains(folder, commit, within="HEAD"):
    return git(folder, "merge-base", "--is-ancestor", commit, within, check=False).returncode == 0

def commits(folder, *span):
    """(id, subject) of the commits in `span`, newest first."""
    listed = git(folder, "log", "--format=%H %s", *span, "--")
    return [(line[:40], safe(line[41:], "")) for line in listed.split("\n") if line]

def reason(path, old, new):
    """Why a changed file deserves a look, or None. `old` and `new` are Git's modes."""
    *folders, name = path.lower().split("/")
    if new == "160000":
        return "submodule"
    if new == "120000":
        return "symbolic link"
    if name in STEERS or any(part in STEERS_FOLDERS for part in folders):
        return "instructs or starts an agent"
    if new == "100755":
        return "is a program" if old == new else "made executable"
    if name in RUNS_CODE or name.endswith(".mk") or any(part in RUNS_CODE_FOLDERS for part in folders):
        return "may run code"
    return None

def changes(folder, base, commit):
    """(letter, path, why it deserves a look or None) for each file that differs."""
    fields = git(folder, "diff", "--raw", "-z", "--no-renames", base, commit, "--").split("\0")
    found = []
    for header, path in zip(fields[::2], fields[1::2]):
        old, new, _, _, letter = header.lstrip(":").split()
        found.append((letter, safe(path, ""), reason(path, old, new)))
    return found

def diff_text(folder, base, commit):
    return safe(git(folder, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--submodule=short",
                    base, commit, "--"))

def record_of(name):
    """What was last shown of this clone: {"commits": id, "snapshot": id}."""
    try:
        return session.read_json(paths.RUN / "reviewed" / f"{name}.json") or {}
    except (OSError, ValueError):
        return {}

def remember(name, **shown):
    session.write_json(paths.RUN / "reviewed" / f"{name}.json", {**record_of(name), **shown})

def shown_as(branch):
    """The key under which the commits shown are recorded: another branch is not what a plain `apply` takes."""
    return f"commits of {branch}" if branch else "commits"

def forget(name):
    """After work was thrown away: nothing shown before may bring it back."""
    session.write_json(paths.RUN / "reviewed" / f"{name}.json", {})

def review(folder, name, part="commits", branch=None):
    """What to read before deciding. `part`: "commits" (not yet in your branch), "uncommitted", or "all" (both).
    Call it inside `opened`."""
    head, current = fetch(folder, name)
    if branch:
        head = git(folder, "rev-parse", "--verify", "--end-of-options", f"refs/sandboxes/{name}/{branch}^{{commit}}")
    work = None if part == "commits" else snapshot(folder, name)
    tip = work or head
    base = head if part == "uncommitted" else git(folder, "merge-base", "HEAD", tip)
    found = changes(folder, base, tip)
    dirty = bool(work) and tree(folder, work) != tree(folder, head)
    shown = {"name": name, "branch": branch or current, "head": head, "snapshot": work, "dirty": dirty, "base": base,
             "commits": [] if part == "uncommitted" else commits(folder, f"HEAD..{head}"),
             "files": found, "diff": diff_text(folder, base, tip)}
    if part == "commits":
        remember(name, **{shown_as(branch): head})
    elif part == "uncommitted":
        remember(name, snapshot=work)
    return shown

def status(folder, name):
    head, current = fetch(folder, name)
    lines = clone_git(name, folder, "status", "--porcelain=v1", "-z", "--untracked-files=normal").split("\0")
    files, renamed = [], False
    for line in lines:
        if line and not renamed:
            files.append((line[:2], safe(line[3:], "")))
        renamed = not renamed and line[:1] in ("R", "C")  # its old name follows on its own
    others = {}
    for ref, sha in session.clone_refs(folder, name).items():
        branch = ref.removeprefix(f"refs/sandboxes/{name}/")
        count = int(git(folder, "rev-list", "--count", f"HEAD..{sha}"))
        if branch != current and count:
            others[safe(branch, "")] = count
    return {"name": name, "branch": current, "head": head, "commits": commits(folder, f"HEAD..{head}"),
            "files": files, "behind": int(git(folder, "rev-list", "--count", f"{head}..HEAD")), "others": others}

# --- as text, for every interface -------------------------------------------

def file_lines(files):
    return [f"  {letter} {path}" + (f"   <- {why}" if why else "") for letter, path, why in files]

def commit_lines(listed):
    return [f"  {sha[:10]} {subject}" for sha, subject in listed]

def status_text(found):
    lines = [f"Clone in {found['name']}, on {safe(found['branch'] or '(no branch)', '')}"]
    lines += [f"{len(found['commits'])} commit(s) not in your branch:", *commit_lines(found["commits"])]
    lines += [f"{len(found['files'])} uncommitted file(s):", *(f"  {code} {path}" for code, path in found["files"])]
    for branch, count in found["others"].items():
        lines.append(f"Also {count} commit(s) on its branch {branch} (see it with --from {branch}).")
    if found["behind"]:
        lines.append(f"The clone is missing {found['behind']} of your commits: `dr-tako git sync`.")
    return "\n".join(lines)

def review_text(shown):
    lines = []
    if shown["commits"]:
        lines += ["Commits:", *commit_lines(shown["commits"])]
    if not shown["files"]:
        return "\n".join([*lines, "No file differs."])
    lines += ["Files:", *file_lines(shown["files"])]
    if any(why for _, _, why in shown["files"]):
        lines.append("Read the marked files with care: they can run code on your computer later, or steer an agent there.")
    return "\n".join(lines)

# --- commit and discard -----------------------------------------------------

def audit(action, name, **detail):
    lab.runtime_event(f"git_{action}", {"session": name, **detail})

def pending(folder, name):
    """What `commit` would commit: the snapshot you were shown, if the clone's branch is still where it was then,
    else a new one. Returns None if there is nothing. Call it inside `opened`, like `commit`."""
    head, _ = fetch(folder, name)
    seen, now = record_of(name).get("snapshot"), snapshot(folder, name)
    if not (seen and git(folder, "rev-parse", "-q", "--verify", f"{seen}^", check=False).stdout.strip() == head):
        seen = now
    if tree(folder, seen) == tree(folder, head):
        return None
    return {"head": head, "snapshot": seen, "files": changes(folder, head, seen),
            "later": tree(folder, seen) != tree(folder, now)}

def commit(folder, name, planned, message):
    """Commit that snapshot in the clone. The commit is made here, with your name, and the clone takes it from your
    repository: the sandbox has no say in what it contains."""
    if not message.strip():
        raise ValueError("Give a commit message.")
    head = planned["head"]
    made = git(folder, "commit-tree", tree(folder, planned["snapshot"]), "-p", head, "-m", message)
    ref = f"refs/dr-tako/{name}/commit"
    git(folder, "update-ref", ref, made)
    clone_git(name, folder, "fetch", "--quiet", "--no-tags", SOURCE, ref)
    if clone_git(name, folder, "update-ref", "HEAD", made, head, check=False).returncode:
        raise ValueError("The agent committed in the meantime: nothing was committed. Look again.")
    clone_git(name, folder, "reset", "--quiet")  # the index only: files changed since stay changed
    session.fetch_branches(folder, name)
    if record_of(name).get("commits") == head:
        remember(name, commits=made)
    audit("commit", name, commit=made)
    return made

def keep_copy(folder, name, commit_id):
    """A ref of yours to what is about to be thrown away. Returns its name."""
    ref = f"refs/dr-tako/{name}/discarded/{time.strftime('%Y%m%d-%H%M%S')}-{commit_id[:8]}"
    git(folder, "update-ref", ref, commit_id)
    return ref

def discard(folder, name):
    """Drop the clone's uncommitted work, after keeping a copy of it. Returns the copy's ref, or None."""
    head, _ = fetch(folder, name)
    work = snapshot(folder, name)
    if tree(folder, work) == tree(folder, head):
        return None
    ref = keep_copy(folder, name, work)
    clone_git(name, folder, "reset", "--quiet", "--hard")
    clone_git(name, folder, "clean", "--quiet", "-fd")  # not -x: what Git ignores stays
    forget(name)
    audit("discard", name, kept=ref)
    return ref

# --- apply ------------------------------------------------------------------

def target(folder, name, branch=None):
    """The commit to apply or push: the one you were last shown, unless your branch already has it, else the clone's.
    Returns (commit, how many newer ones the clone has)."""
    head, _ = fetch(folder, name)
    if branch:
        head = git(folder, "rev-parse", "--verify", "--end-of-options", f"refs/sandboxes/{name}/{branch}^{{commit}}")
    seen = record_of(name).get(shown_as(branch))
    if not seen or git(folder, "cat-file", "-e", f"{seen}^{{commit}}", check=False).returncode or contains(folder, seen):
        return head, 0
    return seen, int(git(folder, "rev-list", "--count", f"{seen}..{head}"))

def plan_apply(folder, name, branch=None, commit_id=None):
    """What `apply` would bring into your branch, or None if it has everything. Call it inside `opened`."""
    sha, newer = (commit_id, 0) if commit_id else target(folder, name, branch)
    listed = commits(folder, f"HEAD..{sha}")
    if not listed:
        return None
    uncommitted = bool(clone_git(name, folder, "status", "--porcelain").strip())
    base = git(folder, "merge-base", "HEAD", sha)
    return {"name": name, "commit": sha, "onto": git(folder, "rev-parse", "HEAD"), "commits": listed,
            "files": changes(folder, base, sha), "newer": newer, "uncommitted": uncommitted}

def plan_text(planned):
    lines = ["Commits:", *commit_lines(planned["commits"]), "Files:", *file_lines(planned["files"])]
    if any(why for _, _, why in planned["files"]):
        lines.append("Read the marked files with care: they can run code on your computer later, or steer an agent there.")
    if planned["newer"]:
        lines.append(f"The agent made {planned['newer']} newer commit(s) you have not seen: they are not included. "
                     "`dr-tako git diff` shows them.")
    if planned["uncommitted"]:
        lines.append("The clone also has uncommitted work, not included: `dr-tako git diff --uncommitted`.")
    return "\n".join(lines)

def check_clean(folder):
    if git(folder, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Your repository has uncommitted changes: commit or stash them first.")
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if git(folder, "rev-parse", "-q", "--verify", marker, check=False).returncode == 0:
            raise ValueError("A merge or cherry-pick is unfinished in your repository: finish it first.")

def apply(folder, planned, how="merge", new_branch=None):
    """`how`: "merge", "pick" (cherry-pick) or "branch" (only make `new_branch`). A conflict leaves your repository as
    it was."""
    sha, name = planned["commit"], planned["name"]
    if how == "branch":
        git(folder, "check-ref-format", "--branch", new_branch)
        git(folder, "branch", "--no-track", "--end-of-options", new_branch, sha)
    else:
        check_clean(folder)
        if git(folder, "rev-parse", "HEAD") != planned["onto"]:
            raise ValueError("Your branch moved since this was shown: look again.")
        if how == "pick" and git(folder, "rev-list", "--merges", f"HEAD..{sha}"):
            raise ValueError("These commits include a merge, which cannot be cherry-picked: merge, or use --branch.")
        command, args = (("merge", ["--no-verify", "--no-edit", sha]) if how == "merge"
                         else ("cherry-pick", [f"HEAD..{sha}"]))
        done = git(folder, command, *args, check=False)
        if done.returncode:
            conflicts = git(folder, "diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
            git(folder, command, "--abort", check=False)
            if how == "pick":  # earlier picks of the range stay otherwise
                git(folder, "reset", "--quiet", "--keep", planned["onto"], check=False)
            why = f"conflicts in {', '.join(safe(c, '') for c in conflicts)}" if conflicts else \
                safe((done.stderr or done.stdout).strip()[-400:])
            raise ValueError(f"Not applied, your repository is as it was: {why}. To sort it out yourself: "
                             f"git {command} {' '.join(args)}")
    audit("apply", name, commit=sha, how=how, branch=new_branch)

# --- keep or throw away, the two answers of the guided mode -----------------

def keep(folder, name, shown):
    """Bring what `review(..., "all")` showed into your branch, committing first what the agent had not. Returns
    whether anything came in."""
    check_clean(folder)  # before anything is committed
    sha = shown["head"]
    if shown["dirty"]:
        sha = commit(folder, name, {"head": sha, "snapshot": shown["snapshot"]}, "Work by the assistant")
    planned = plan_apply(folder, name, commit_id=sha)
    if planned:
        apply(folder, planned)
    return bool(planned)

def throw_away(folder, name):
    """Put the clone back where your branch is, after keeping a copy of all its work. Returns the copy's ref."""
    fetch(folder, name)
    ref = keep_copy(folder, name, snapshot(folder, name))  # its commits are the parents of the snapshot
    clone_git(name, folder, "fetch", "--quiet", "--no-tags", SOURCE, "HEAD")
    clone_git(name, folder, "reset", "--quiet", "--hard", "FETCH_HEAD")
    clone_git(name, folder, "clean", "--quiet", "-fd")
    session.fetch_branches(folder, name)
    forget(name)
    audit("throw_away", name, kept=ref)
    return ref

# --- sync -------------------------------------------------------------------

def sync(folder, name, merge=False):
    """Bring your branch's new commits into the clone. Returns how many came in. A fast-forward unless `merge`."""
    if clone_git(name, folder, "status", "--porcelain").strip():
        raise ValueError("The clone has uncommitted work: `dr-tako git commit` or `discard` it first.")
    mine = git(folder, "rev-parse", "HEAD")
    clone_git(name, folder, "fetch", "--quiet", "--no-tags", SOURCE, "HEAD")
    if clone_git(name, folder, "rev-parse", "FETCH_HEAD") != mine:
        raise ValueError("The sandbox does not see your newest commit. Stop it and try again.")
    count = int(clone_git(name, folder, "rev-list", "--count", "HEAD..FETCH_HEAD"))
    if not count:
        return 0
    if clone_git(name, folder, "merge", "--ff-only", "--quiet", "FETCH_HEAD", check=False).returncode:
        if not merge:
            raise ValueError("The clone and your branch have both moved on: `dr-tako git sync --merge` merges yours "
                             "into the clone.")
        who = [part for key in ("user.name", "user.email")
               for part in ("-c", f"{key}={git(folder, 'config', key, check=False).stdout.strip() or 'dr-tako'}")]
        done = inside(name, "git", "-C", folder, *who, "merge", "--no-edit", "--quiet", "FETCH_HEAD", check=False)
        if done.returncode:
            clone_git(name, folder, "merge", "--abort", check=False)
            raise ValueError("Your commits conflict with the agent's: the clone is as it was. `dr-tako git apply` "
                             "them on your side first, or ask the agent to merge.")
    session.fetch_branches(folder, name)
    audit("sync", name, commit=mine)
    return count

# --- push -------------------------------------------------------------------

def push_text(planned):
    lines = [f"Push to {planned['remote']} ({without_password(planned['url'])}), branch {planned['branch']}:",
             *commit_lines(planned["commits"])]
    if planned["newer"]:
        lines.append(f"{planned['newer']} newer commit(s) you have not seen are not included.")
    return "\n".join(lines)

def yours(command, check=True, extra=None):
    """A command that needs your credentials: your whole environment, and for git your own hooks."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in ("GIT_SSH", "GIT_SSH_COMMAND")}
    done = run(command, env={**env, "GIT_TERMINAL_PROMPT": "0", **(extra or {})}, timeout=600)
    if check:
        checked(done, " ".join(command[:2]))
    return done

def without_password(url):
    return safe(re.sub(r"(?<=//)[^/@]*@", "", url), "")

def plan_push(folder, name, remote="origin", to=None):
    """What `push` would send, or None if the remote has it all. Call it inside `opened`."""
    if remote.startswith(("-", "sandbox-")):
        raise ValueError(f"{remote} is not a remote to push to.")
    url = git(folder, "remote", "get-url", "--push", "--", remote)
    to = to or f"dr-tako/{name}"
    git(folder, "check-ref-format", "--branch", to)
    found = yours(["git", "-C", folder, "ls-remote", "--symref", "--", remote, "HEAD"]).stdout
    default = next((line.split()[1].removeprefix("refs/heads/") for line in found.split("\n")
                    if line.startswith("ref: ")), None)
    if to in (default, "main", "master"):
        raise ValueError(f"{to} is not pushed to from here: push a branch of its own and open a pull request.")
    sha, newer = target(folder, name)
    listed = commits(folder, sha, "--not", f"--remotes={remote}")
    if not listed:
        return None
    return {"name": name, "commit": sha, "commits": listed[:50], "newer": newer, "remote": remote, "url": url,
            "branch": to, "base": default}

def push(folder, planned):
    """Never forced: a branch that has moved on refuses."""
    yours(["git", "-C", folder, "push", "--no-follow-tags", "--", planned["remote"],
           f"{planned['commit']}:refs/heads/{planned['branch']}"])
    audit("push", planned["name"], commit=planned["commit"], branch=planned["branch"],
          remote=without_password(planned["url"]))

def pull_request(planned):
    """Open one with `gh`. Returns what to tell you: its address, or where to open it yourself."""
    title = planned["commits"][0][1] or f"Work from {planned['name']}"
    body = "\n".join(f"- {subject}" for _, subject in reversed(planned["commits"]))
    on_github = re.search(r"(?:^|[@/])github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", planned["url"])
    if not on_github:
        return f"Open a pull request from the branch {planned['branch']} on your Git server."
    owner, repo = on_github.groups()
    branch = urllib.parse.quote(planned["branch"])
    manual = f"Open the pull request at https://github.com/{owner}/{repo}/compare/{branch}?expand=1"
    if not shutil.which("gh"):
        return manual
    done = yours(["gh", "pr", "create", "--repo", f"{owner}/{repo}", "--head", planned["branch"],
                  "--title", title, "--body", body], check=False)
    if done.returncode:
        return f"gh could not open it: {safe(done.stderr.strip()[-300:])}\n{manual}"
    return safe(done.stdout.strip())

# --- a repository of GitHub, onto your computer -----------------------------

def github_address(text):
    """(url, owner, repository) from what you typed or from a remote."""
    name = r"([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?/?"
    found = re.fullmatch(rf"(https://github\.com/|github\.com/|git@github\.com:)?{name}", text.strip(), re.IGNORECASE)
    if not found or found[3] in (".", ".."):
        raise ValueError("Give the address of a GitHub repository, such as https://github.com/owner/project, without "
                         "a password or token in it.")
    start, owner, repo = found.groups()
    start = "git@github.com:" if (start or "").lower().startswith("git@") else "https://github.com/"
    return f"{start}{owner}/{repo}.git", owner, repo

def is_download_of(folder, owner, repo):
    """Is this folder the top of a repository whose origin is that one?"""
    if not os.path.lexists(folder / ".git"):
        return False
    origin = git(str(folder), "config", "--get", "remote.origin.url", check=False).stdout.strip()
    try:
        return [part.lower() for part in github_address(origin)[1:]] == [owner.lower(), repo.lower()]
    except ValueError:
        return False

def download(address, folder):
    """Clone a GitHub repository into exactly this folder, new or empty, with your credentials. Returns (folder, was it
    downloaded): one that already holds this repository is left as it is."""
    url, owner, repo = github_address(address)
    folder = Path(folder or "").expanduser()
    if not folder.is_absolute():
        raise ValueError("Give the full path of the folder to download into.")
    folder = folder.resolve()
    if not folder.parent.is_dir():
        raise ValueError(f"{folder.parent} does not exist: make it first, or choose another folder.")
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"{folder} is not a folder.")
    if folder.is_dir():
        if is_download_of(folder, owner, repo):
            return str(folder), False
        if any(entry.name != ".DS_Store" for entry in folder.iterdir()):  # the macOS Finder leaves that one
            raise ValueError(f"{folder} is not empty. Give a new or empty folder, such as {folder / repo}")
    made = not folder.exists()
    if made:
        folder.mkdir()
    partial = None
    try:
        settings.shared_folder(f"{folder}:rw", settings.load()["servers"])  # refused before anything is downloaded
        partial = Path(tempfile.mkdtemp(prefix=".dr-tako-", dir=folder))
        # Nobody can answer ssh under a full screen: without an askpass program of yours, its questions are refused.
        ask = {"SSH_ASKPASS": os.environ.get("SSH_ASKPASS") or shutil.which("false") or "false",
               "SSH_ASKPASS_REQUIRE": "force"}
        try:
            yours([sandboxes.executable("git"), "-c", "core.hooksPath=/dev/null", "-c", "submodule.recurse=false",
                   "clone", "--quiet", "--no-recurse-submodules", "--", url, str(partial / "clone")], extra=ask)
        except subprocess.TimeoutExpired:
            raise ValueError(f"Downloading {owner}/{repo} took too long. Clone it yourself, then choose its "
                             "folder.") from None
        except ValueError as error:
            raise ValueError(f"{owner}/{repo} could not be downloaded. Check the address, and that your own git can "
                             f"read it. {error}") from None
        if git(str(partial / "clone"), "rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode:
            raise ValueError(f"{owner}/{repo} has no commit yet: there is nothing to work on.")
        # .git last: until then the folder does not pass for a repository
        for entry in sorted((partial / "clone").iterdir(), key=lambda entry: entry.name == ".git"):
            entry.rename(folder / entry.name)
    except BaseException:
        if made:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        if partial:
            shutil.rmtree(partial, ignore_errors=True)
    return str(folder), True
