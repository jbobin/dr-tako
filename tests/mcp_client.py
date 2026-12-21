"""Run inside a sandbox: speak MCP to sbx's gateway, answering its pings. argv: JSON list of [method, params]."""
import json
import os
import sys
import threading
import time
import urllib.request
URL, session = os.environ["MCP_GATEWAY_URL"], {}
def headers():
    return {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **session}
def send(body):
    return urllib.request.urlopen(urllib.request.Request(URL, json.dumps(body).encode(), headers()), timeout=120)
def events(stream):
    for line in stream:
        line = line.decode().strip()
        if line.startswith(("data:", "{")):
            message = json.loads(line.removeprefix("data:"))
            if message.get("method") == "ping":
                send({"jsonrpc": "2.0", "id": message["id"], "result": {}}).close()
            yield message
def listen():
    try:
        with urllib.request.urlopen(urllib.request.Request(URL, headers=headers()), timeout=300) as stream:
            for _ in events(stream):
                pass
    except OSError:
        pass
def post(method, params=None, ident=None):
    body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {}),
            **({"id": ident} if ident else {})}
    with send(body) as answer:
        if answer.headers.get("Mcp-Session-Id"):
            session["Mcp-Session-Id"] = answer.headers["Mcp-Session-Id"]
        if ident:
            for message in events(answer):
                if message.get("id") == ident and "method" not in message:
                    return message
    return None
post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}, 1)
post("notifications/initialized")
threading.Thread(target=listen, daemon=True).start()
for number, (method, params) in enumerate(json.loads(sys.argv[1]), 2):
    start = time.time()
    answer = post(method, params, number)
    if method == "tools/list":
        answer = [tool["name"] for tool in answer["result"]["tools"]]
    print(json.dumps({"seconds": round(time.time() - start, 1), "answer": answer}), flush=True)
