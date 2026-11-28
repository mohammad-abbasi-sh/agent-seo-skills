#!/usr/bin/env python3
"""Tests for ai_visibility.py — run from the skill directory:

    python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import ai_visibility as av

HERE = os.path.dirname(__file__)
EXAMPLES = os.path.join(HERE, "..", "scripts", "examples")
GOOD = os.path.join(EXAMPLES, "good-page.html")
THIN = os.path.join(EXAMPLES, "thin-page.html")


def parse_file(path):
    with open(path, encoding="utf-8") as f:
        html = f.read()
    page = av.PageParser()
    page.feed(html)
    page.close()
    return page


def check(report, name):
    return next(c for c in report["checks"] if c["name"] == name)


class TestFixtures(unittest.TestCase):
    def test_good_page_is_citation_ready(self):
        report = av.analyze(parse_file(GOOD), GOOD)
        self.assertEqual(report["score"], 100)
        self.assertEqual(report["grade"], "Citation-ready")
        self.assertEqual(report["word_count"], 609)
        self.assertEqual(report["fixes"], [])
        for c in report["checks"]:
            self.assertEqual(c["status"], "pass", c["name"])

    def test_thin_page_is_invisible(self):
        report = av.analyze(parse_file(THIN), THIN)
        self.assertEqual(report["score"], 7)
        self.assertEqual(report["grade"], "Invisible to AI")
        self.assertEqual(report["word_count"], 195)
        self.assertEqual(check(report, "answer-first")["status"], "partial")
        for name in ("direct-definition", "facts-and-figures",
                     "quotable-sentences", "heading-structure",
                     "lists-and-tables", "faq-qa", "eeat-signals",
                     "structured-data", "readability", "depth"):
            self.assertEqual(check(report, name)["status"], "fail", name)

    def test_good_page_facts(self):
        report = av.analyze(parse_file(GOOD), GOOD)
        self.assertIn("10 quantified facts", check(report, "facts-and-figures")["detail"])
        self.assertIn("FAQPage JSON-LD", check(report, "faq-qa")["detail"])
        self.assertIn("Article, FAQPage", check(report, "structured-data")["detail"])

    def test_scores_sum_to_total(self):
        for path in (GOOD, THIN):
            report = av.analyze(parse_file(path), path)
            self.assertEqual(report["score"], sum(c["score"] for c in report["checks"]))
            self.assertEqual(sum(c["weight"] for c in report["checks"]), 100)


class TestQuotable(unittest.TestCase):
    def test_good_sentence(self):
        self.assertTrue(av.quotable(
            "A sharp knife is safer than a dull one because it cuts cleanly."))

    def test_too_short(self):
        self.assertFalse(av.quotable("Sharpen the knife carefully."))

    def test_too_long(self):
        self.assertFalse(av.quotable(
            "Sharpening is the process of grinding a fresh edge onto a dull "
            "blade by removing a thin layer of steel over many careful "
            "strokes across the stone until the edge feels sharp again."))

    def test_pronoun_start_not_quotable(self):
        self.assertFalse(av.quotable(
            "It takes about ten minutes to sharpen a kitchen knife at home."))


class TestRobotsParsing(unittest.TestCase):
    ROBOTS = """User-agent: GPTBot
Disallow: /

User-agent: *
Disallow: /admin/
"""

    def test_blocked_crawler(self):
        result = av.parse_robots_for_crawlers(self.ROBOTS)
        self.assertEqual(result["GPTBot"], "disallowed")
        self.assertEqual(result["CCBot"], "allowed")  # '*' group, only /admin/
        self.assertEqual(result["PerplexityBot"], "allowed")

    def test_empty_robots(self):
        result = av.parse_robots_for_crawlers("")
        self.assertTrue(all(v == "unspecified" for v in result.values()))

    def test_allow_all(self):
        result = av.parse_robots_for_crawlers("User-agent: *\nDisallow:\n")
        self.assertEqual(result["ClaudeBot"], "allowed")


class TestCli(unittest.TestCase):
    def test_missing_file_exits_2(self):
        self.assertEqual(av.main(["no-such-file.html"]), 2)

    def test_json_output_shape(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(av.main([GOOD, "--json"]), 0)
        report = json.loads(buf.getvalue())
        self.assertEqual(report["score"], 100)
        self.assertEqual(len(report["checks"]), 11)
        self.assertIsNone(report["crawler_access"])  # local file: no network

    def test_url_mode_same_score_and_crawler_info(self):
        handler = partial(SimpleHTTPRequestHandler, directory=EXAMPLES)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(
                    av.main([f"http://127.0.0.1:{port}/good-page.html", "--json"]), 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["score"], 100)  # same as the local file
            self.assertEqual(report["crawler_access"]["robots_txt"], "missing")
            self.assertEqual(report["crawler_access"]["llms_txt"], "missing")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
