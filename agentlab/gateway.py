"""Minimal MCP client for the gateway's upstream servers: initialize, tools/list, tools/call over stdio.

Upstream servers come from lab.json only and run on the host with the user's permissions.
Their answers are untrusted data: size limited, never interpreted, server requests refused."""
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time

from agentlab import sandboxes
from agentlab import settings

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets"
MAX_LINE = 1024 * 1024
TIMEOUT = 60

def secrets_for(name):
    """KEY=VALUE lines from secrets/<name>.env, which only its owner may read."""
    path = SECRETS / f"{name}.env"
    if not path.exists():
        return {}
    if path.stat().st_mode & 0o077:
        raise ValueError(f"{path} must be readable by you only (chmod 600).")
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#") and "=" in line)

class Server:
    def __init__(self, name, command):
        self.index, self.lines = 0, queue.Queue(16)
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env={**sandboxes.environment(), **secrets_for(name)}, cwd=tempfile.gettempdir())
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                        "clientInfo": {"name": "agent-lab-gateway", "version": "0.5.0"}})
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            while True:
                line = self.process.stdout.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    break
                self.lines.put(line)
        except (OSError, ValueError):
            pass
        self.lines.put(b"")

    def _send(self, message):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        self.process.stdin.flush()

    def request(self, method, params):
        self.index += 1
        self._send({"jsonrpc": "2.0", "id": self.index, "method": method, "params": params})
        deadline = time.monotonic() + TIMEOUT
        while True:
            try:
                line = self.lines.get(timeout=max(0.01, deadline - time.monotonic()))
                if not line:
                    raise ValueError("The server stopped or sent an oversized message.")
                message = json.loads(line)
            except queue.Empty:
                raise ValueError("The server did not answer in time.") from None
            if not isinstance(message, dict):
                continue
            if "method" in message:
                if "id" in message:  # sampling, elicitation and the like are not offered
                    self._send({"jsonrpc": "2.0", "id": message["id"],
                                "error": {"code": -32601, "message": "Not supported"}})
            elif message.get("id") == self.index:
                if not isinstance(message.get("result"), dict):
                    raise ValueError("The server returned an error.")
                return message["result"]

    def tools(self):
        found, cursor = [], None
        for _ in range(10):
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            found += [tool for tool in page.get("tools", []) if isinstance(tool, dict) and isinstance(tool.get("name"), str)]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return found[:200]

    def call(self, name, arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except OSError:
                pass

class Pool:
    """Servers started on first use and kept for the life of one sandbox's MCP process."""
    def __init__(self, commands):
        self.commands, self.running = commands, {}
        self.lock = threading.Lock()  # one exchange with a server at a time

    def use(self, name, action):
        with self.lock:
            try:
                if name not in self.running:
                    self.running[name] = Server(name, settings.resolve_command(self.commands[name]["command"]))
                return action(self.running[name])
            except (OSError, ValueError, KeyError) as error:
                if name in self.running:
                    self.running.pop(name).close()
                raise ValueError(f"Server {name} failed: {error}") from None

    def close(self):
        with self.lock:
            while self.running:
                self.running.popitem()[1].close()
