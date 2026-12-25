#!/usr/bin/env python3
"""Gateway server: bibliography. Searches arXiv, gives BibTeX (Crossref) and a paper's references and citations
(Semantic Scholar; SEMANTIC_SCHOLAR_API_KEY in secrets/bibliography.env raises its limits)."""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree

ARXIV = "https://export.arxiv.org/api/query"
CROSSREF = "https://api.crossref.org/works/"
SCHOLAR = "https://api.semanticscholar.org/graph/v1/paper/"
MAX_BYTES = 2 * 1024 * 1024
ATOM = "{http://www.w3.org/2005/Atom}"
SMALL_WORDS = {"a", "an", "and", "are", "for", "in", "is", "of", "on", "or", "the", "to", "with", "you", "all"}

def tool(name, description, argument):
    return {"name": name, "description": description + " You have no internet access: use this tool, never fetch "
            "the service yourself.", "inputSchema": {"type": "object", "additionalProperties": False,
            "required": [argument], "properties": {argument: {"type": "string"}}}}

TOOLS = [tool("arxiv_search", "Search arXiv preprints by keywords; returns the 10 best matches.", "query"),
         tool("bibtex", "Get the BibTeX entry of a paper from its DOI.", "doi"),
         tool("references", "List the papers a paper cites, from its DOI or arXiv ID.", "id"),
         tool("citations", "List papers that cite a paper, from its DOI or arXiv ID.", "id")]

class SameHost(urllib.request.HTTPRedirectHandler):
    """A key may travel in a header, and what is asked in the address: never follow to another host."""
    def redirect_request(self, request, fp, code, message, headers, new_url):
        if urllib.parse.urlsplit(new_url)[:2] != urllib.parse.urlsplit(request.full_url)[:2]:
            return None
        return super().redirect_request(request, fp, code, message, headers, new_url)

def fetch(url, headers=None):
    request = urllib.request.Request(url, headers={"User-Agent": "dr-tako", **(headers or {})})
    try:
        with urllib.request.build_opener(SameHost).open(request, timeout=30) as response:
            body = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(f"{urllib.parse.urlsplit(url).hostname} answered {error.code}.") from None
    if len(body) > MAX_BYTES:
        raise ValueError("The answer is too large.")
    return body.decode("utf-8", "replace")

def doi_of(text):
    found = re.fullmatch(r"(?:https://doi\.org/|doi:)?(10\.\d{4,9}/\S+)", text)
    if not found:
        raise ValueError("Give a DOI such as 10.1038/nature14539.")
    return urllib.parse.quote(found.group(1), safe="/")

def paper(text):
    """The Semantic Scholar name of a paper."""
    arxiv = re.fullmatch(r"(?:arxiv:|https://arxiv\.org/abs/)?(\d{4}\.\d{4,5})(?:v\d+)?", text, re.IGNORECASE)
    return f"ARXIV:{arxiv.group(1)}" if arxiv else f"DOI:{doi_of(text)}"

def entries(feed):
    if "<!DOCTYPE" in feed:  # Atom needs none, and one could expand without end
        raise ValueError("arXiv sent an unexpected answer.")
    def text(node, name):
        return " ".join((node.findtext(ATOM + name) or "").split())
    return [{"id": text(e, "id").rsplit("/abs/", 1)[-1], "title": text(e, "title"), "year": text(e, "published")[:4],
             "authors": [text(a, "name") for a in e.findall(ATOM + "author")][:8], "abstract": text(e, "summary")}
            for e in ElementTree.fromstring(feed).findall(ATOM + "entry")]

def call(name, arguments):
    wanted = str(arguments.get({"arxiv_search": "query", "bibtex": "doi"}.get(name, "id"), "")).strip()
    if not wanted:
        raise ValueError("Nothing was asked for.")
    if name == "arxiv_search":
        words = re.findall(r"[^\W_]+(?:-[^\W_]+)*", wanted[:500])
        words = [w for w in words if w.lower() not in SMALL_WORDS] or words or [wanted[:500]]
        # Every word, or arXiv would take any of them.
        query = urllib.parse.urlencode({"search_query": " AND ".join(f"all:{w}" for w in words), "max_results": 10})
        return json.dumps(entries(fetch(f"{ARXIV}?{query}")), ensure_ascii=False)
    if name == "bibtex":
        return fetch(CROSSREF + doi_of(wanted) + "/transform/application/x-bibtex").strip()
    if name in ("references", "citations"):
        key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
        found = json.loads(fetch(f"{SCHOLAR}{paper(wanted)}/{name}?fields=title,year,authors,externalIds&limit=30",
                                 {"x-api-key": key} if key else None))
        one = "citedPaper" if name == "references" else "citingPaper"
        return json.dumps([{"title": p.get("title"), "year": p.get("year"),
                            "doi": (p.get("externalIds") or {}).get("DOI"),
                            "arxiv": (p.get("externalIds") or {}).get("ArXiv"),
                            "authors": [a.get("name") for a in (p.get("authors") or [])[:8]]}
                           for p in (row.get(one) or {} for row in found.get("data") or [])], ensure_ascii=False)
    raise ValueError("Unknown tool.")

def main():
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "bibliography", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        else:
            try:
                text, failed = call(params.get("name"), params.get("arguments", {})), False
            except (OSError, ValueError, KeyError, AttributeError, ElementTree.ParseError) as error:
                text, failed = str(error), True
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)

if __name__ == "__main__":
    main()
