"""The `agentlab` command: run agents in Docker Sandboxes under your approvals."""
import argparse
import subprocess
import sys

from agentlab import configure
from agentlab import lab
from agentlab import paths
from agentlab import session
from agentlab import settings

def parser():
    top = argparse.ArgumentParser(prog="agentlab", description=__doc__)
    commands = top.add_subparsers(dest="command", metavar="command")

    def command(group, name, help):
        return group.add_parser(name, help=help, description=help)

    run = command(commands, "run", "Start an agent, Grafana and the approvals view")
    run.add_argument("agent", nargs="?", choices=settings.AGENTS, default=session.DEFAULT_AGENT,
                     help=f"default: {session.DEFAULT_AGENT}")
    run.add_argument("--model", choices=session.MODELS, help="where the model runs (default: lab.json)")
    run.add_argument("--network", choices=list(session.NETWORKS), help="only what the model needs, or all the kit's hosts")
    run.add_argument("--no-terminals", action="store_true", help="do not open the agent window")
    run.add_argument("--no-browser", action="store_true", help="do not open Grafana")

    stop = command(commands, "stop", "Stop everything and write the session log")
    stop.add_argument("--remove", action="store_true", help="also delete the sandboxes and the work inside them")

    attach = command(commands, "attach", "Open the running agent in this terminal")
    attach.add_argument("agent", choices=settings.AGENTS)

    approve = command(commands, "approve", "Answer approval requests as they arrive, or approve one by id")
    approve.add_argument("id", nargs="?")
    command(commands, "deny", "Deny a waiting request").add_argument("id")

    command(commands, "status", "Show waiting requests and recent calls")
    command(commands, "halt", "Refuse every tool call and cancel waiting requests")
    command(commands, "resume", "Allow tool calls again")
    command(commands, "tools", "List what a server in lab.json offers").add_argument("server")

    boxes = command(commands, "sandboxes", "List or delete the lab's sandboxes")
    verbs = boxes.add_subparsers(dest="action", metavar="action", required=True)
    command(verbs, "ls", "List them and say which settings use each")
    command(verbs, "rm", "Delete some, with the work inside them").add_argument("names", nargs="+", metavar="name")

    config = command(commands, "config", "Change lab.json")
    actions = config.add_subparsers(dest="action", metavar="action", required=True)
    ask = command(actions, "ask", "Describe a change in plain language")
    ask.add_argument("request")
    ask.add_argument("--claude", action="store_true",
                     help="use Claude (sends the request, settings and host facts to Anthropic)")
    command(actions, "apply", "Push your hand edits of lab.json to the running lab")
    return top

def dispatch(args):
    paths.prepare(settings.PATH)
    name = args.command
    if name == "sandboxes":
        if args.action == "ls":
            session.list_sandboxes()
        else:
            session.remove_named(args.names)
    elif name == "run":
        session.start(args.agent, terminals=not args.no_terminals, browser=not args.no_browser,
                      model=args.model, network=args.network)
        session.approvals_here()
    elif name == "stop":
        session.stop(remove=args.remove)
    elif name == "attach":
        session.attach(args.agent)
    elif name == "approve" and not args.id:
        try:
            lab.watch()
        except (KeyboardInterrupt, EOFError):
            print()
    elif name in ("approve", "deny"):
        print(lab.decide(args.id, name == "approve"))
    elif name == "status":
        lab.status()
    elif name == "halt":
        lab.halt()
        print("Tool calls halted; pending approvals cancelled.")
    elif name == "resume":
        lab.resume()
        print("Tool calls active; cancelled requests remain cancelled.")
    elif name == "tools":
        lab.server_tools(args.server)
    elif args.action == "ask":
        configure.ask(args.request, "claude" if args.claude else "local")
    else:
        configure.apply()

def main(argv=None):
    top = parser()
    args = top.parse_args(argv)
    if not args.command:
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
