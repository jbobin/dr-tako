"""The `dr-tako` command: run agents in Docker Sandboxes under your approvals."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

from dr_tako import __version__
from dr_tako import configure
from dr_tako import desktop
from dr_tako import doctor
from dr_tako import gitflow
from dr_tako import grants
from dr_tako import guided
from dr_tako import images
from dr_tako import lab
from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import session
from dr_tako import settings
from dr_tako import wizard

def parser():
    top = argparse.ArgumentParser(prog="dr-tako", description=__doc__)
    top.add_argument("--version", action="version", version=f"dr-tako {__version__}")
    commands = top.add_subparsers(dest="command", metavar="command")

    def command(group, name, help):
        return group.add_parser(name, help=help, description=help)

    run = command(commands, "run", "Start an agent, Grafana and the approvals view")
    run.add_argument("agent", nargs="?", choices=settings.AGENTS, default=session.DEFAULT_AGENT,
                     help=f"default: {session.DEFAULT_AGENT}")
    run.add_argument("--model", choices=session.MODELS, help="where the model runs (default: lab.json)")
    run.add_argument("--no-grafana", action="store_true", help="start this session without Grafana")
    run.add_argument("--network", choices=list(session.NETWORKS), help="only what the model needs, or all the kit's hosts")
    folder = run.add_mutually_exclusive_group()
    folder.add_argument("--rw", action="store_true",
                        help="share the current folder read and write (the default, unless the settings say clone or read only)")
    folder.add_argument("--ro", action="store_true", help="share the current folder read only")
    folder.add_argument("--clone", action="store_true",
                        help="the agent works on a private clone of this Git repository; commits come back at `stop`")
    folder.add_argument("--no-folder", action="store_true", help="do not share the current folder")
    run.add_argument("--skills", metavar="FOLDER",
                     help="copy the skills in this folder into the sandbox (claude, codex, opencode)")
    run.add_argument("--plan", help=argparse.SUPPRESS)  # from the guided mode: what was confirmed there
    run.add_argument("--no-terminals", action="store_true", help="do not open the agent window")
    run.add_argument("--no-browser", action="store_true", help="do not open Grafana")
    run.add_argument("--no-notify", action="store_true", help="no desktop notification when a request waits")

    stop = command(commands, "stop", "Stop the session (this folder's, if several run) and write its log")
    stop.add_argument("--all", action="store_true", help="stop every session")
    stop.add_argument("--remove", action="store_true",
                      help="also delete their sandboxes and the work inside them; with --all, every sandbox of the lab")
    stop.add_argument("--session", help=argparse.SUPPRESS)

    for verb, help in (("grant", "Add a folder or a website to a running sandbox, until its session stops"),
                       ("revoke", "Take back a folder or a website added with `grant`")):
        access = command(commands, verb, help)
        access.add_argument("kind", choices=grants.KINDS)
        access.add_argument("value", help="/path:ro, /path:rw or host:port")
        access.add_argument("--session", help=argparse.SUPPRESS)
        if verb == "grant":
            access.add_argument("--keep", action="store_true", help="also save it in this project's settings")

    attach = command(commands, "attach", "Open the running agent in this terminal")
    attach.add_argument("agent", choices=settings.AGENTS)
    attach.add_argument("--session", help=argparse.SUPPRESS)

    approve = command(commands, "approve", "Answer approval requests as they arrive, or approve one by id")
    approve.add_argument("id", nargs="?")
    approve.add_argument("--no-notify", action="store_true", help="no desktop notification when a request waits")
    command(commands, "deny", "Deny a waiting request").add_argument("id")

    command(commands, "setup", "Choose the model the agents use")
    command(commands, "doctor", "Check what `run` needs and say how to fix it")
    command(commands, "project", "Show (and create) this folder's own sandbox settings")
    update = command(commands, "update", "Download newer agent images; new sandboxes use them")
    update.add_argument("agent", nargs="?", choices=settings.AGENTS, help="default: every agent used so far")

    command(commands, "status", "Show waiting requests and recent calls")
    command(commands, "halt", "Refuse every tool call and cancel waiting requests")
    command(commands, "resume", "Allow tool calls again")
    command(commands, "tools", "List what a server in lab.json offers").add_argument("server")
    command(commands, "connect", "Add a ready-made tool server (GitHub asks for your token)").add_argument(
        "server", choices=("github", *configure.BUNDLED_SERVERS))

    boxes = command(commands, "sandboxes", "List or delete the lab's sandboxes")
    verbs = boxes.add_subparsers(dest="action", metavar="action", required=True)
    command(verbs, "ls", "List them and say which settings use each")
    delete = command(verbs, "rm", "Delete some, with the work inside them")
    delete.add_argument("names", nargs="+", metavar="name")
    delete.add_argument("--discard", action="store_true",
                        help="also delete a clone that has changes not committed; its commits are still fetched")
    command(verbs, "prune", "Delete the ones no session and no settings use any more").add_argument(
        "--yes", action="store_true", help="do not ask")
    command(commands, "uninstall", "Remove the lab's sandboxes, volumes and sbx providers").add_argument(
        "--yes", action="store_true", help="do not ask")

    work = command(commands, "git", "Review and take over what an agent did in its clone of this repository")
    steps = work.add_subparsers(dest="action", metavar="action", required=True)

    def step(name, help):
        added = command(steps, name, help)
        added.add_argument("--sandbox", help="which one, if several have a clone of this repository")
        return added

    step("status", "The agent's commits and uncommitted files")
    look = step("diff", "Show the agent's commits, or its uncommitted work")
    look.add_argument("--uncommitted", action="store_true", help="what it has not committed")
    look.add_argument("--from", dest="source", metavar="BRANCH", help="another branch of the clone")
    save = step("commit", "Commit the agent's uncommitted work in its clone, with your name")
    save.add_argument("-m", "--message", required=True)
    save.add_argument("--yes", action="store_true", help="do not ask")
    step("discard", "Drop the agent's uncommitted work; a copy stays in your repository").add_argument(
        "--yes", action="store_true", help="do not ask")

    take = step("apply", "Bring the agent's commits into your branch (merge by default)")
    how = take.add_mutually_exclusive_group()
    how.add_argument("--pick", action="store_true", help="cherry-pick them")
    how.add_argument("--branch", metavar="NAME", help="only make this branch, your work tree untouched")
    take.add_argument("--from", dest="source", metavar="BRANCH", help="another branch of the clone")
    take.add_argument("--yes", action="store_true", help="do not ask")

    step("sync", "Bring your new commits into the clone").add_argument(
        "--merge", action="store_true", help="merge if the agent has commits of its own")

    send = step("push", "Push the commits you were shown to a branch of their own, with your credentials")
    send.add_argument("--remote", default="origin")
    send.add_argument("--branch", metavar="NAME", help="default: dr-tako/<sandbox>")
    send.add_argument("--pr", action="store_true", help="then open a pull request (with gh, else print where)")
    send.add_argument("--yes", action="store_true", help="do not ask")

    config = command(commands, "config", "Change lab.json")
    actions = config.add_subparsers(dest="action", metavar="action", required=True)
    ask = command(actions, "ask", "Describe a change in plain language")
    ask.add_argument("request")
    ask.add_argument("--claude", action="store_true",
                     help="use Claude (sends the request, settings and host facts to Anthropic)")
    chat = command(actions, "chat", "Configure by conversation: an assistant interviews you, you confirm each change")
    chat.add_argument("--claude", action="store_true",
                      help="use Claude (sends your messages, the settings and host facts to Anthropic)")
    chat.add_argument("--project", action="store_true", help="edit this folder's project settings instead of lab.json")
    command(actions, "apply", "Push your hand edits of lab.json to the running lab")
    return top

def project_settings(folder):
    path = settings.project_file(folder)
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps({"project": folder, "defaults": {}, "sandboxes": {}}, indent=2) + "\n",
                        encoding="utf-8")
    print(f"{path}\nIts `defaults` (all agents) and `sandboxes` (one agent) override lab.json for {folder}.")

def update_images(agent):
    agents = [agent] if agent else sorted(images.load())
    if not agents:
        print("No agent image is cached yet: the first `dr-tako run` records the one it uses.")
        return
    failed = []
    for name in agents:
        before = images.reference(name)
        print(f"Looking for a newer {name} image ...", flush=True)
        try:
            after = sandboxes.update_image(name)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            print(f"  {name}: not updated, the cached version is kept ({error})")
            failed.append(name)
            continue
        print(f"  {name}: {'already the newest' if after == before else 'updated'}")
    print("New sandboxes use these. Existing sandboxes keep the image they were made with: to replace one, delete "
          "it (`dr-tako sandboxes rm`, which loses the work inside) and run again.")
    if failed:
        raise ValueError(f"Could not update: {', '.join(failed)}")

def read_plan(path, agent):
    """What was confirmed in the guided mode, used once."""
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    Path(path).unlink()
    if (plan["agent"], plan["folder"]) != (agent, os.path.realpath(os.getcwd())):
        raise ValueError("This plan was made for another agent or folder.")
    return plan

def dispatch(args):
    paths.prepare(settings.PATH)
    settings.upgrade()
    name = args.command
    if name is None:
        from dr_tako import tui
        tui.run()
    elif name == "sandboxes":
        if args.action == "ls":
            session.list_sandboxes()
        elif args.action == "prune":
            session.prune(args.yes)
        else:
            session.remove_named(args.names, args.discard)
    elif name == "git":
        git_command(args)
    elif name == "uninstall":
        session.uninstall(args.yes)
    elif name == "setup":
        wizard.choose_model()
    elif name == "doctor":
        if not doctor.run():
            sys.exit(1)
    elif name == "update":
        update_images(args.agent)
    elif name == "project":
        project_settings(os.getcwd())
    elif name == "run":
        if (paths.HOME / "choose-model").exists() and sys.stdin.isatty():
            wizard.choose_model()
        plan = read_plan(args.plan, args.agent) if args.plan else None
        manifest = session.start(args.agent, terminals=not args.no_terminals, browser=not args.no_browser,
                      model=args.model, network=args.network, project=os.getcwd(),
                      monitoring=not args.no_grafana,
                      share=None if args.no_folder else "clone" if args.clone else "ro" if args.ro
                      else "rw" if args.rw else "default",
                      extra=plan and plan["values"], expect=plan and plan["expect"],
                      skills=args.skills and os.path.abspath(os.path.expanduser(args.skills)))
        if plan:  # only now that it has started
            try:
                guided.save(plan["folder"], args.agent, plan["values"])
            except (ValueError, OSError) as error:
                print(f"Started, but the choice could not be saved for this folder: {error}")
        session.approvals_here(manifest, notify=not args.no_notify)
    elif name == "stop":
        session.stop(remove=args.remove, everything=args.all, folder=os.path.realpath(os.getcwd()),
                     session_id=args.session)
    elif name in ("grant", "revoke"):
        value, here = args.value, os.path.realpath(os.getcwd())
        if args.kind == "folder" and value.startswith("~"):
            value = os.path.expanduser(value)
        if name == "grant":
            session.grant(args.kind, value, args.session, here, args.keep)
        else:
            session.revoke(args.kind, value, args.session, here)
    elif name == "attach":
        session.attach(args.agent, args.session, os.path.realpath(os.getcwd()))
    elif name == "approve" and not args.id:
        try:
            lab.watch(notify=None if args.no_notify else desktop.notify)
        except (KeyboardInterrupt, EOFError):
            print()
    elif name in ("approve", "deny"):
        print(lab.decide(args.id, name == "approve"))
    elif name == "status":
        session.show_sessions()
        lab.status()
    elif name == "halt":
        lab.halt()
        print("Tool calls halted; pending approvals cancelled.")
    elif name == "resume":
        lab.resume()
        print("Tool calls active; cancelled requests remain cancelled.")
    elif name == "tools":
        lab.server_tools(args.server)
    elif name == "connect":
        try:
            configure.connect(args.server)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            if sys.stdin.isatty():  # the guided screen comes back over the terminal: let it be read first
                input(f"{error}\nPress Enter to go back.")
            raise
    elif args.action == "chat":
        configure.chat("claude" if args.claude else "local", os.path.realpath(os.getcwd()) if args.project else None)
    elif args.action == "ask":
        configure.ask(args.request, "claude" if args.claude else "local")
    else:
        configure.apply()

def git_command(args):
    folder = gitflow.repository(os.getcwd())
    name = gitflow.choose(folder, args.sandbox)
    with gitflow.opened(name):
        if args.action == "status":
            print(gitflow.status_text(gitflow.status(folder, name)))
        elif args.action == "diff":
            shown = gitflow.review(folder, name, "uncommitted" if args.uncommitted else "commits", args.source)
            print(gitflow.review_text(shown))
            if shown["diff"]:
                print("\n" + shown["diff"])
        elif args.action == "commit":
            planned = gitflow.pending(folder, name)
            if not planned:
                print("Nothing to commit.")
                return
            print("\n".join(["To commit:", *gitflow.file_lines(planned["files"])]))
            if planned["later"]:
                print("The clone has changed since you looked: only what you saw is committed.")
            if session.confirmed("Commit this?", args.yes):
                made = gitflow.commit(folder, name, planned, args.message)
                print(f"Committed {made[:10]} in the clone. Take it over with `dr-tako git apply`.")
            else:
                print("Nothing committed.")
        elif args.action == "apply":
            planned = gitflow.plan_apply(folder, name, args.source)
            if not planned:
                print("Your branch already has the agent's commits.")
                return
            print(gitflow.plan_text(planned))
            kind = "branch" if args.branch else "pick" if args.pick else "merge"
            question = {"branch": f"Make the branch {args.branch}?", "pick": "Cherry-pick these into your branch?",
                        "merge": "Merge these into your branch?"}[kind]
            if session.confirmed(question, args.yes):
                gitflow.apply(folder, planned, kind, args.branch)
                print(f"Done: {planned['commit'][:10]}.")
            else:
                print("Nothing changed.")
        elif args.action == "sync":
            count = gitflow.sync(folder, name, args.merge)
            print(f"The clone got {count} of your commits." if count else "The clone already has your commits.")
        elif args.action == "push":
            planned = gitflow.plan_push(folder, name, args.remote, args.branch)
            if not planned:
                print(f"{args.remote} already has these commits.")
                return
            print(gitflow.push_text(planned))
            question = "Push, and open a pull request with these as its description?" if args.pr else "Push?"
            if session.confirmed(question, args.yes):
                gitflow.push(folder, planned)
                print(f"Pushed {planned['commit'][:10]} to {planned['branch']}.")
                if args.pr:
                    print(gitflow.pull_request(planned))
            else:
                print("Nothing pushed.")
        elif args.action == "discard":
            found = gitflow.status(folder, name)
            if not found["files"]:
                print("Nothing uncommitted.")
                return
            print("\n".join(["To throw away:", *(f"  {code} {path}" for code, path in found["files"])]))
            if session.confirmed("Drop this from the clone?", args.yes):
                ref = gitflow.discard(folder, name)
                print(f"Dropped. A copy is kept: git show {ref}")
            else:
                print("Nothing changed.")

def screen_available():
    """The TUI needs a terminal, and Textual, which an incomplete installation may lack."""
    if not all(getattr(stream, "isatty", lambda: False)() for stream in (sys.stdin, sys.stdout)):
        return False
    if importlib.util.find_spec("textual"):
        return True
    print("The guided mode and full-screen interface need Textual, which is missing: install Dr.Tako again.\n")
    return False

def main(argv=None):
    top = parser()
    args = top.parse_args(argv)
    if not args.command and not screen_available():
        top.print_help()
        return
    try:
        dispatch(args)
    except (KeyboardInterrupt, EOFError):
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
