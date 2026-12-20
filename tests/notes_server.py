#!/usr/bin/env python3
"""Example gateway server: read and write text notes in one folder. Usage: notes_server.py FOLDER"""
import json
from pathlib import Path
import re
import sys

def tool(name, description, *arguments):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "additionalProperties": False, "required": list(arguments),
        "properties": {argument: {"type": "string"} for argument in arguments}}}

TOOLS = [tool("read_note", "Read a note.", "name"), tool("write_note", "Create or replace a note.", "name", "text")]

def call(folder, name, arguments):
    note = arguments.get("name")
    if not isinstance(note, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", note):
        raise ValueError("Note names use letters, digits, _ and -.")
    path = folder / f"{note}.txt"
    if path.is_symlink():
        raise ValueError("Links are not followed.")
    if name == "read_note":
        return path.read_text(encoding="utf-8")
    if name == "write_note":
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(str(arguments.get("text", ""))[:100_000], encoding="utf-8")
        return "saved"
    raise ValueError("Unknown tool.")

def main():
    folder = Path(sys.argv[1])
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "notes", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        else:
            try:
                text, failed = call(folder, params.get("name"), params.get("arguments", {})), False
            except (OSError, ValueError) as error:
                text, failed = str(error), True
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)

if __name__ == "__main__":
    main()
