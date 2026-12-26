"""Minimal MCP client for the gateway's upstream servers: initialize, tools/list, tools/call over stdio.

Upstream servers come from lab.json only: programs run on the host with the user's permissions, or remote servers
reached over HTTP from the host.
Their answers are untrusted data: size limited, never interpreted, server requests refused."""
import http.client
import json
import queue
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

from dr_tako import __version__
from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import settings

SECRETS = paths.SECRETS
MAX_LINE = 1024 * 1024
TIMEOUT = 60

def secrets_for(name, server=None):
    """KEY=VALUE lines from secrets/<name>.env, which only its owner may read. With `server`, its definition: they
    are given only to the address or command they were first used with, noted in secrets/<name>.for."""
    path = SECRETS / f"{name}.env"
    if not path.exists():
        return {}
    if path.stat().st_mode & 0o077:
        raise ValueError(f"{path} must be readable by you only (chmod 600).")
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    found = dict(line.split("=", 1) for line in lines if line and not line.startswith("#") and "=" in line)
    if server and found:
        record, wanted = SECRETS / f"{name}.for", json.dumps(server.get("url") or server.get("command"))
        if not record.exists():
            paths.write_atomic(record, wanted + "\n")
        elif record.read_text(encoding="utf-8").strip() != wanted:
            raise ValueError(f"The key in {path} was used for {record.read_text(encoding='utf-8').strip()}, not for "
                             f"{wanted}. If it should go there too, delete {record}.")
    return found

class Upstream:
    """What the lab asks of any server."""
    def initialize(self):
        self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                    "clientInfo": {"name": "dr-tako-gateway", "version": __version__}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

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

    def answer(self, message):
        """Reply to what the server asks of us: pings only. Sampling, elicitation and the like are not offered."""
        reply = ({"result": {}} if message.get("method") == "ping"
                 else {"error": {"code": -32601, "message": "Not supported"}})
        self._send({"jsonrpc": "2.0", "id": message["id"], **reply})

    @staticmethod
    def result(message):
        if not isinstance(message.get("result"), dict):
            raise ValueError("The server returned an error.")
        return message["result"]

class Server(Upstream):
    """A program on your computer, spoken to over stdio."""
    def __init__(self, name, command, definition=None):
        given = secrets_for(name, definition or {"command": command})
        self.index, self.lines = 0, queue.Queue(16)
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env={**sandboxes.environment(), **given}, cwd=tempfile.gettempdir())
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.initialize()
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
                if time.monotonic() > deadline:  # a server that keeps talking never leaves the queue empty
                    raise queue.Empty
                line = self.lines.get(timeout=max(0.01, deadline - time.monotonic()))
                if not line:
                    raise ValueError("The server stopped or sent an oversized message.")
                message = json.loads(line)
            except queue.Empty:
                raise ValueError("The server did not answer in time.") from None
            if not isinstance(message, dict):
                continue
            if "method" in message:
                if "id" in message:
                    self.answer(message)
            elif message.get("id") == self.index:
                return self.result(message)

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

class Remote(Upstream):
    """A server reached over HTTP ("streamable HTTP"). secrets/<name>.env may hold its MCP_TOKEN."""
    def __init__(self, name, url):
        self.url, self.index, self.session, self.version = url, 0, None, None
        token = secrets_for(name, {"url": url}).get("MCP_TOKEN")
        self.authorization = {"Authorization": f"Bearer {token}"} if token else {}
        # No redirects: the token would follow. Loopback addresses are never sent through a proxy.
        local = urllib.parse.urlsplit(url).scheme == "http"
        self.opener = (sandboxes.local_opener() if local
                       else urllib.request.build_opener(sandboxes.RejectRedirect()))
        self.initialize()

    def _open(self, message=None, method="POST"):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   **self.authorization}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        data = None if message is None else json.dumps(message).encode()
        return self.opener.open(urllib.request.Request(self.url, data=data, headers=headers, method=method),
                                timeout=TIMEOUT)

    def _send(self, message):
        with self._open(message):
            pass

    @staticmethod
    def _pieces(response, deadline):
        """The body as it arrives. read1 returns what there is, so a trickle cannot outlast the deadline."""
        size = 0
        while piece := response.read1(65536):
            size += len(piece)
            if size > 2 * MAX_LINE:
                raise ValueError("The server sent too much.")
            yield piece
            if time.monotonic() > deadline:
                break
        if time.monotonic() > deadline:
            raise ValueError("The server did not answer in time.")

    def _messages(self, response, deadline):
        """The JSON-RPC messages of one answer: a JSON body, or an event stream."""
        if "text/event-stream" not in response.headers.get("Content-Type", ""):
            raw = bytearray()
            for piece in self._pieces(response, deadline):
                raw += piece
                if len(raw) > MAX_LINE:
                    raise ValueError("The server sent an oversized message.")
            yield json.loads(raw)
            return
        data, rest = [], b""
        for piece in self._pieces(response, deadline):
            *lines, rest = (rest + piece).split(b"\n")
            for line in lines:
                text = line.decode("utf-8").rstrip("\r")
                if text.startswith("data:"):
                    data.append(text[5:])
                elif not text and data:
                    yield json.loads("\n".join(data))
                    data = []

    def request(self, method, params):
        self.index += 1
        deadline = time.monotonic() + TIMEOUT
        try:
            with self._open({"jsonrpc": "2.0", "id": self.index, "method": method, "params": params}) as response:
                self.session = response.headers.get("Mcp-Session-Id") or self.session
                for message in self._messages(response, deadline):
                    if not isinstance(message, dict):
                        continue
                    if "method" in message:
                        if "id" in message:
                            self.answer(message)
                    elif message.get("id") == self.index:
                        found = self.result(message)
                        if method == "initialize":
                            self.version = str(found.get("protocolVersion", ""))[:20] or None
                        return found
        except http.client.HTTPException as error:
            raise ValueError(f"The server broke off: {type(error).__name__}.") from None
        raise ValueError("The server closed the stream without an answer.")

    def close(self):
        if self.session:
            try:
                self._open(method="DELETE").close()
            except (OSError, ValueError, http.client.HTTPException):
                pass

class Pool:
    """Servers started on first use and kept for the life of one sandbox's MCP process."""
    def __init__(self, commands):
        self.commands, self.running = commands, {}
        self.locks = {name: threading.Lock() for name in commands}  # one exchange at a time with each server

    def use(self, name, action):
        if name not in self.locks:
            raise ValueError(f"No server {name}.")
        with self.locks[name]:
            try:
                if name not in self.running:
                    server = self.commands[name]
                    self.running[name] = (Remote(name, server["url"]) if "url" in server
                                          else Server(name, settings.resolve_command(server["command"]), server))
                return action(self.running[name])
            except (OSError, ValueError, KeyError) as error:
                if name in self.running:
                    self.running.pop(name).close()
                raise ValueError(f"Server {name} failed: {error}") from None

    def close(self):
        for name, lock in self.locks.items():
            with lock:
                if name in self.running:
                    self.running.pop(name).close()
