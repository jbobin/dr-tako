"""The `agentlab` command: run agents in Docker Sandboxes under your approvals."""
import argparse
import importlib.util
import json
import os
import subprocess
import sys

from agentlab import __version__
from agentlab import configure
from agentlab import desktop
from agentlab import doctor
from agentlab import lab
from agentlab import paths
from agentlab import session
from agentlab import settings
from agentlab import wizard

def parser():
    top = argparse.ArgumentParser(prog="agentlab", description=__doc__)
    top.add_argument("--version", action="version", version=f"agentlab {__version__}")
    commands = top.add_subparsers(dest="command", metavar="command")

    def command(group, name, help):
        return group.add_parser(name, help=help, description=help)

    run = command(commands, "run", "Start an agent, Grafana and the approvals view")
    run.add_argument("agent", nargs="?", choices=settings.AGENTS, default=session.DEFAULT_AGENT,
                     help=f"default: {session.DEFAULT_AGENT}")
    run.add_argument("--model", choices=session.MODELS, help="where the model runs (default: lab.json)")
    run.add_argument("--network", choices=list(session.NETWORKS), help="only what the model needs, or all the kit's hosts")
    folder = run.add_mutually_exclusive_group()
    folder.add_argument("--ro", action="store_true", help="share the current folder read only (default: read and write)")
    folder.add_argument("--clone", action="store_true",
                        help="the agent works on a private clone of this Git repository; commits come back at `stop`")
    folder.add_argument("--no-folder", action="store_true", help="do not share the current folder")
    run.add_argument("--no-terminals", action="store_true", help="do not open the agent window")
    run.add_argument("--no-browser", action="store_true", help="do not open Grafana")
    run.add_argument("--no-notify", action="store_true", help="no desktop notification when a request waits")

    stop = command(commands, "stop", "Stop the session (this folder's, if several run) and write its log")
    stop.add_argument("--all", action="store_true", help="stop every session")
    stop.add_argument("--remove", action="store_true",
                      help="also delete their sandboxes and the work inside them; with --all, every sandbox of the lab")
    stop.add_argument("--session", help=argparse.SUPPRESS)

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

    command(commands, "status", "Show waiting requests and recent calls")
    command(commands, "halt", "Refuse every tool call and cancel waiting requests")
    command(commands, "resume", "Allow tool calls again")
    command(commands, "tools", "List what a server in lab.json offers").add_argument("server")

    boxes = command(commands, "sandboxes", "List or delete the lab's sandboxes")
    verbs = boxes.add_subparsers(dest="action", metavar="action", required=True)
    command(verbs, "ls", "List them and say which settings use each")
    command(verbs, "rm", "Delete some, with the work inside them").add_argument("names", nargs="+", metavar="name")
    command(verbs, "prune", "Delete the ones no session and no settings use any more").add_argument(
        "--yes", action="store_true", help="do not ask")
    command(commands, "uninstall", "Remove the lab's sandboxes, volumes and sbx providers").add_argument(
        "--yes", action="store_true", help="do not ask")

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

def dispatch(args):
    paths.prepare(settings.PATH)
    settings.upgrade()
    name = args.command
    if name is None:
        from agentlab import tui
        tui.run()
    elif name == "sandboxes":
        if args.action == "ls":
            session.list_sandboxes()
        elif args.action == "prune":
            session.prune(args.yes)
        else:
            session.remove_named(args.names)
    elif name == "uninstall":
        session.uninstall(args.yes)
    elif name == "setup":
        wizard.choose_model()
    elif name == "doctor":
        if not doctor.run():
            sys.exit(1)
    elif name == "project":
        project_settings(os.getcwd())
    elif name == "run":
        if (paths.HOME / "choose-model").exists() and sys.stdin.isatty():
            wizard.choose_model()
        manifest = session.start(args.agent, terminals=not args.no_terminals, browser=not args.no_browser,
                      model=args.model, network=args.network, project=os.getcwd(),
                      share=None if args.no_folder else "clone" if args.clone else "ro" if args.ro else "rw")
        session.approvals_here(manifest, notify=not args.no_notify)
    elif name == "stop":
        session.stop(remove=args.remove, everything=args.all, folder=os.path.realpath(os.getcwd()),
                     session_id=args.session)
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
    elif args.action == "chat":
        configure.chat("claude" if args.claude else "local", os.path.realpath(os.getcwd()) if args.project else None)
    elif args.action == "ask":
        configure.ask(args.request, "claude" if args.claude else "local")
    else:
        configure.apply()

def screen_available():
    """The TUI needs a terminal, and Textual, which is an optional dependency."""
    if not all(getattr(stream, "isatty", lambda: False)() for stream in (sys.stdin, sys.stdout)):
        return False
    if importlib.util.find_spec("textual"):
        return True
    print("For the full-screen interface: pip install 'agentlab[tui]' (from the source folder: pip install '.[tui]')\n")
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
