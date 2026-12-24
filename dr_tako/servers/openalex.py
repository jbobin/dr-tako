#!/usr/bin/env python3
"""Gateway server: search scholarly works in OpenAlex. Reads OPENALEX_API_KEY from the data folder's secrets/openalex.env."""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.openalex.org"

def tool(name, description, argument):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "additionalProperties": False, "required": [argument],
        "properties": {argument: {"type": "string"}}}}

# Said in each description: models otherwise try to fetch the API from a sandbox that cannot reach it.
ONLY_WAY = " You have no internet access: use this tool to reach OpenAlex, never fetch api.openalex.org."

TOOLS = [tool("search_works", "Search papers by keywords; returns the 10 best matches." + ONLY_WAY, "query"),
         tool("get_work", "Get one paper, with its abstract, by OpenAlex ID (W...) or DOI." + ONLY_WAY, "id")]

class SameHost(urllib.request.HTTPRedirectHandler):
    """The key is sent in a header, so never follow a redirect to another host."""
    def redirect_request(self, request, fp, code, message, headers, new_url):
        if not new_url.startswith(API + "/"):
            return None
        return super().redirect_request(request, fp, code, message, headers, new_url)

def fetch(path):
    key = os.environ.get("OPENALEX_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    opener = urllib.request.build_opener(SameHost)
    try:
        with opener.open(urllib.request.Request(API + path, headers=headers), timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise ValueError(f"OpenAlex answered {error.code}.") from None

def summary(work):
    return {"id": str(work.get("id", "")).rsplit("/", 1)[-1], "title": work.get("title"),
            "year": work.get("publication_year"), "doi": work.get("doi"), "cited_by": work.get("cited_by_count"),
            "authors": [a["author"]["display_name"] for a in work.get("authorships", [])[:8]]}

def abstract(work):
    """OpenAlex stores abstracts as word -> positions."""
    words = {position: word for word, positions in (work.get("abstract_inverted_index") or {}).items()
             for position in positions}
    return " ".join(words[position] for position in sorted(words))

def call(name, arguments):
    if name == "search_works":
        query = str(arguments.get("query", "")).strip()
        if not query:
            raise ValueError("Give a query.")
        found = fetch("/works?" + urllib.parse.urlencode({"search": query[:500], "per_page": 10}))
        return json.dumps([summary(work) for work in found["results"]], ensure_ascii=False)
    if name == "get_work":
        wanted = str(arguments.get("id", "")).strip()
        doi = re.fullmatch(r"(?:https://doi\.org/|doi:)?(10\.\d{4,9}/\S+)", wanted)
        if re.fullmatch(r"W\d+", wanted):
            path = wanted
        elif doi:
            path = "doi:" + urllib.parse.quote(doi.group(1), safe="/")
        else:
            raise ValueError("Give an OpenAlex ID such as W2741809807, or a DOI.")
        work = fetch("/works/" + path)
        return json.dumps({**summary(work), "abstract": abstract(work)}, ensure_ascii=False)
    raise ValueError("Unknown tool.")

def main():
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "openalex", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        else:
            try:
                text, failed = call(params.get("name"), params.get("arguments", {})), False
            except (OSError, ValueError, KeyError) as error:
                text, failed = str(error), True
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)

if __name__ == "__main__":
    main()
