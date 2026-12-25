"""The bibliography server, against recorded answers: nothing is fetched."""
import json
import unittest
from unittest.mock import patch

import test_lab  # noqa: F401  first: it puts the source folder on sys.path
from dr_tako.servers import bibliography

FEED = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry>
<id>http://arxiv.org/abs/1706.03762v7</id><title>Attention Is
 All You Need</title><published>2017-06-12T00:00:00Z</published><summary>Transformers.</summary>
<author><name>A. Vaswani</name></author></entry></feed>"""

class Bibliography(unittest.TestCase):
    def ask(self, name, arguments, answer):
        asked = []
        with patch.object(bibliography, "fetch", lambda url, headers=None: asked.append(url) or answer):
            return bibliography.call(name, arguments), asked

    def test_arxiv(self):
        text, asked = self.ask("arxiv_search", {"query": "attention & more"}, FEED)
        self.assertEqual(json.loads(text)[0]["title"], "Attention Is All You Need")
        self.assertEqual(json.loads(text)[0]["id"], "1706.03762v7")
        self.assertTrue(asked[0].startswith("https://export.arxiv.org/api/query?search_query=all%3Aattention+AND+all%3Amore"))
        with self.assertRaises(ValueError):
            bibliography.entries("<!DOCTYPE x [<!ENTITY a 'b'>]><feed/>")

    def test_bibtex_and_citations_go_to_their_own_hosts_only(self):
        _, asked = self.ask("bibtex", {"doi": "https://doi.org/10.1038/nature14539"}, "@article{x}")
        self.assertEqual(asked, ["https://api.crossref.org/works/10.1038/nature14539/transform/application/x-bibtex"])
        found = {"data": [{"citedPaper": {"title": "T", "year": 2000, "externalIds": {"DOI": "10.1/a"}}}]}
        text, asked = self.ask("references", {"id": "arXiv:1706.03762"}, json.dumps(found))
        self.assertIn("/paper/ARXIV:1706.03762/references?", asked[0])
        self.assertEqual(json.loads(text)[0]["doi"], "10.1/a")
        for wrong in ("../../etc", "10.1/a b", ""):
            with self.assertRaises(ValueError):
                self.ask("bibtex", {"doi": wrong}, "")
