#!/usr/bin/env python3
"""ai-visibility — a zero-dependency GEO / AI-search readiness checker.

Usage:
    python ai_visibility.py <url-or-file> [--json] [-o report.json]
    python ai_visibility.py page.html
    python ai_visibility.py https://example.com/guide

AI answers (AI Overviews, ChatGPT, Perplexity, ...) cite pages that hand
them quotable material: a short answer up front, facts with numbers,
clear question headings, lists, tables, an FAQ, and visible author/date
signals. This script measures exactly that — deterministically, from the
page's own HTML. It never claims the page *is* cited anywhere; it scores
how citable the page is.

Scoring: 11 checks, 0-100. 90+ Citation-ready, 70-89 Strong,
50-69 Needs work, 0-49 Invisible to AI.

URL mode additionally fetches /robots.txt and /llms.txt and reports
whether the major AI crawlers (GPTBot, CCBot, ClaudeBot, PerplexityBot,
Google-Extended) are allowed in — informational only, not scored, so a
local file and its live URL score the same.

Only Python's standard library is used — nothing to install.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

UA = "ai-visibility/1.0 (+https://github.com/mohammad-abbasi-sh/agent-seo-skills)"

AI_CRAWLERS = ["GPTBot", "CCBot", "ClaudeBot", "PerplexityBot", "Google-Extended"]

DATE_RE = re.compile(
    r"\b(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01])\b"
    r"|\b(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+\d{1,2},\s+(?:19|20)\d{2}\b",
    re.IGNORECASE,
)
# A number that reads as a fact: digits with a unit, %, year, or money.
STAT_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:%|percent|minutes?|hours?|days?|weeks?|months?|"
    r"years?|kg|g|mg|cm|mm|m|km|liters?|litres?|cups?|tablespoons?|"
    r"teaspoons?|dollars?|euros?|pounds?|degrees?|°C|°F|x|times)\b"
    r"|\b\d+(?:[.,]\d+)?%\b",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")
QUESTION_WORDS = ("what", "why", "how", "when", "where", "which", "who",
                  "can", "should", "is", "are", "does", "do")
PRONOUN_START = ("it", "this", "that", "they", "he", "she", "we", "these",
                  "those", "there", "here")
SKIP_TAGS = {"script", "style", "nav", "footer", "aside", "noscript"}


def words(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ0-9'’-]+", text)


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    return [p.strip() for p in parts if len(words(p)) >= 3]


def content_words(text: str) -> set[str]:
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for",
            "with", "how", "what", "why", "when", "is", "are", "your",
            "you", "at", "by", "from", "best", "guide", "complete"}
    return {w.lower() for w in words(text) if len(w) > 2 and w.lower() not in stop}


class PageParser(HTMLParser):
    """Extracts the citable material out of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self.meta: dict[str, str] = {}
        self.h1: list[str] = []
        self.h2: list[str] = []
        self.h3: list[str] = []
        self._heading: str | None = None
        self._heading_buf = ""
        self.paragraphs: list[str] = []
        self._in_p = False
        self._p_buf = ""
        self.lists = 0
        self.list_items = 0
        self._in_li = False
        self._li_buf = ""
        self.tables = 0
        self.json_ld_blocks = 0
        self.ld_types: list[str] = []
        self._in_ld = False
        self._ld_buf = ""
        self.author = ""
        self.date_text = ""
        self.links: list[str] = []
        self._skip = 0
        self._in_main_text = True
        self.body_text_parts: list[str] = []

    # -- helpers ---------------------------------------------------------
    def _flush_heading(self) -> None:
        text = re.sub(r"\s+", " ", self._heading_buf).strip()
        if not text:
            return
        if self._heading == "h1":
            self.h1.append(text)
        elif self._heading == "h2":
            self.h2.append(text)
        elif self._heading == "h3":
            self.h3.append(text)
        self._heading_buf = ""

    def _flush_p(self) -> None:
        text = re.sub(r"\s+", " ", self._p_buf).strip()
        if text:
            self.paragraphs.append(text)
        self._p_buf = ""

    # -- parser hooks ----------------------------------------------------
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in_ld, self._ld_buf = True, ""
        elif tag in SKIP_TAGS:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key:
                self.meta[key] = a.get("content", "")
        elif tag in ("h1", "h2", "h3"):
            self._heading, self._heading_buf = tag, ""
        elif tag == "p":
            self._in_p, self._p_buf = True, ""
        elif tag in ("ul", "ol"):
            self.lists += 1
        elif tag == "li":
            self._in_li, self._li_buf = True, ""
        elif tag == "table":
            self.tables += 1
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "time" and a.get("datetime"):
            self.date_text = a["datetime"]

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self._skip:
            # ld+json scripts were never counted in _skip
            if not (tag == "script" and self._in_ld):
                self._skip -= 1
        if tag == "title":
            self._in_title = False
        elif tag in ("h1", "h2", "h3"):
            self._flush_heading()
            self._heading = None
        elif tag == "p":
            self._flush_p()
            self._in_p = False
        elif tag == "li":
            if len(words(self._li_buf)) >= 2:
                self.list_items += 1
            self._in_li = False
        elif tag == "script" and self._in_ld:
            self._in_ld = False
            self.json_ld_blocks += 1
            try:
                data = json.loads(self._ld_buf)
            except json.JSONDecodeError:
                data = None
            for obj in data if isinstance(data, list) else [data]:
                if isinstance(obj, dict) and obj.get("@type"):
                    self.ld_types.append(str(obj["@type"]))

    def handle_data(self, data):
        if self._in_ld:
            self._ld_buf += data
            return
        if self._skip:
            return
        if self._in_title:
            self.title += data
        elif self._heading is not None:
            self._heading_buf += data
        elif self._in_p:
            self._p_buf += data
        elif self._in_li:
            self._li_buf += data
        if self._in_title or self._heading is not None or self._in_p or self._in_li:
            self.body_text_parts.append(data)

    def close(self):
        super().close()
        if self._heading is not None:
            self._flush_heading()
        if self._in_p:
            self._flush_p()

    # -- derived facts ---------------------------------------------------
    @property
    def body_text(self) -> str:
        return " ".join(self.paragraphs)

    @property
    def all_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.body_text_parts)).strip()


def parse_robots_for_crawlers(robots_txt: str) -> dict[str, str]:
    """Return {crawler: 'allowed'|'disallowed'|'unspecified'} per AI crawler.

    A crawler is disallowed if any group naming it (or '*') has a
    `Disallow: /` (or a bare `Disallow:`-less root rule); a group with no
    Disallow lines, or only narrower paths, counts as allowed.
    """
    groups: list[tuple[list[str], list[str]]] = []
    current_agents: list[str] = []
    current_disallows: list[str] = []
    in_group = False
    for raw in robots_txt.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if in_group and current_agents:
                groups.append((current_agents, current_disallows))
            if not in_group:
                in_group = True
            current_agents = [value]
            current_disallows = []
        elif key == "disallow" and in_group:
            current_disallows.append(value)
    if in_group and current_agents:
        groups.append((current_agents, current_disallows))

    result: dict[str, str] = {}
    for crawler in AI_CRAWLERS:
        status = "unspecified"
        for agents, disallows in groups:
            if any(a == "*" or a.lower() == crawler.lower() for a in agents):
                # Only a root block matters here: "Disallow: /" keeps the
                # crawler off the whole site; anything narrower (or an
                # empty Disallow:) leaves it able to read pages.
                status = "disallowed" if "/" in disallows else "allowed"
                break
        result[crawler] = status
    return result


def fetch_url(url: str, timeout: int = 15) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace"), resp.geturl()


def check_crawler_access(base_url: str, timeout: int = 15) -> dict:
    """Informational (unscored): robots.txt + llms.txt for a URL target."""
    info: dict = {"robots_txt": "missing", "llms_txt": "missing",
                  "crawlers": {c: "unspecified" for c in AI_CRAWLERS}}
    parsed = urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    try:
        robots, _ = fetch_url(urljoin(origin, "/robots.txt"), timeout)
        info["robots_txt"] = "present"
        info["crawlers"] = parse_robots_for_crawlers(robots)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError):
        pass
    try:
        fetch_url(urljoin(origin, "/llms.txt"), timeout)
        info["llms_txt"] = "present"
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError):
        pass
    return info


def quotable(sentence: str) -> bool:
    """A sentence an AI answer could lift verbatim: 12-30 words,
    self-contained (no leading pronoun), ends with a period."""
    n = len(words(sentence))
    if not (12 <= n <= 30):
        return False
    first = words(sentence)[0].lower() if words(sentence) else ""
    if first in PRONOUN_START:
        return False
    return sentence.rstrip().endswith(".")


def analyze(page: PageParser, source: str, crawler_info: dict | None = None) -> dict:
    checks: list[dict] = []

    def add(name: str, weight: int, status: str, detail: str) -> None:
        earned = weight if status == "pass" else (weight // 2 if status == "partial" else 0)
        checks.append({"name": name, "weight": weight, "status": status,
                       "score": earned, "detail": detail})

    text = page.body_text
    all_words = words(text)
    word_count = len(all_words)
    sents = sentences(text)
    topic = content_words(page.title or " ".join(page.h1))

    # 1. Answer-first (15)
    first_paras = [p for p in page.paragraphs[:2] if len(words(p)) >= 15]
    if first_paras:
        first = first_paras[0]
        overlap = len(topic & content_words(first))
        if len(words(first)) <= 60 and overlap >= 2:
            add("answer-first", 15, "pass",
                f"first paragraph answers the topic in {len(words(first))} words")
        elif len(words(first)) <= 120 and overlap >= 1:
            add("answer-first", 15, "partial",
                f"first paragraph is {len(words(first))} words — trim it under 60")
        else:
            add("answer-first", 15, "fail",
                "no short answer paragraph at the top of the page")
    else:
        add("answer-first", 15, "fail", "no substantive paragraph near the top")

    # 2. Direct definition (10)
    head_text = " ".join(page.paragraphs[:4])
    head_sents = sentences(head_text)[:6]
    defined = any(re.search(r"\b(is|are|means|refers to|is a|is an)\b", s, re.I)
                  and 8 <= len(words(s)) <= 40 for s in head_sents)
    if defined:
        add("direct-definition", 10, "pass",
            "an early sentence defines the topic in one line")
    elif any(len(words(p)) <= 40 for p in page.paragraphs[:3]):
        add("direct-definition", 10, "partial",
            "a short paragraph sits near the top but does not define the topic")
    else:
        add("direct-definition", 10, "fail",
            "no one-line definition of the topic in the first paragraphs")

    # 3. Facts & figures (10)
    stats = STAT_RE.findall(text)
    if len(stats) >= 5:
        add("facts-and-figures", 10, "pass", f"{len(stats)} quantified facts (numbers with units)")
    elif len(stats) >= 2:
        add("facts-and-figures", 10, "partial", f"only {len(stats)} quantified facts — add numbers with units")
    else:
        add("facts-and-figures", 10, "fail", "no quantified facts — AI answers cite numbers, not adjectives")

    # 4. Quotable sentences (10)
    quotes = [s for s in sents if quotable(s)]
    if len(quotes) >= 5:
        add("quotable-sentences", 10, "pass", f"{len(quotes)} self-contained sentences (12-30 words)")
    elif len(quotes) >= 2:
        add("quotable-sentences", 10, "partial", f"only {len(quotes)} quotable sentences")
    else:
        add("quotable-sentences", 10, "fail", "no quotable sentence — write 12-30 word standalone claims")

    # 5. Heading structure (10)
    h2_questions = sum(1 for h in page.h2
                       if h.strip().lower().startswith(QUESTION_WORDS) or h.strip().endswith("?"))
    h2_ok = len(page.h2) >= 3
    if len(page.h1) == 1 and h2_ok and h2_questions >= 2:
        add("heading-structure", 10, "pass",
            f"1 H1, {len(page.h2)} H2s, {h2_questions} phrased as questions")
    elif len(page.h1) == 1 and h2_ok:
        add("heading-structure", 10, "partial",
            f"1 H1 and {len(page.h2)} H2s, but only {h2_questions} question headings")
    else:
        add("heading-structure", 10, "fail",
            f"{len(page.h1)} H1s, {len(page.h2)} H2s — need 1 H1 and 3+ H2s")

    # 6. Lists & tables (10)
    if page.lists >= 1 and page.list_items >= 3 and page.tables >= 1:
        add("lists-and-tables", 10, "pass",
            f"{page.lists} list(s) with {page.list_items} items and {page.tables} table(s)")
    elif (page.lists >= 1 and page.list_items >= 3) or page.tables >= 1:
        add("lists-and-tables", 10, "partial",
            f"{page.lists} list(s), {page.list_items} items, {page.tables} table(s) — add the missing one")
    else:
        add("lists-and-tables", 10, "fail", "no list or table — AI answers love structured data")

    # 7. FAQ / Q&A (10)
    has_faq_ld = "FAQPage" in page.ld_types
    qa_pairs = 0
    for heading in page.h2 + page.h3:
        if heading.strip().lower().startswith(QUESTION_WORDS) or heading.strip().endswith("?"):
            qa_pairs += 1
    if has_faq_ld or qa_pairs >= 3:
        add("faq-qa", 10, "pass",
            "FAQPage JSON-LD present" if has_faq_ld else f"{qa_pairs} question headings with answers")
    elif qa_pairs >= 1:
        add("faq-qa", 10, "partial", f"only {qa_pairs} question heading(s) — add a real FAQ")
    else:
        add("faq-qa", 10, "fail", "no FAQ or Q&A section")

    # 8. E-E-A-T signals (10): author 5 + date 5
    author = (page.meta.get("author", "") or page.meta.get("article:author", ""))
    byline = re.search(r"\bby\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b", page.all_text)
    has_author = bool(author.strip()) or bool(byline)
    date_meta = (page.meta.get("article:published_time", "")
                 or page.meta.get("article:modified_time", "")
                 or page.meta.get("date", ""))
    has_date = bool(DATE_RE.search(date_meta or "") or DATE_RE.search(page.all_text)
                    or page.date_text)
    if has_author and has_date:
        add("eeat-signals", 10, "pass", "author and publication date both visible")
    elif has_author or has_date:
        add("eeat-signals", 10, "partial",
            "author present, date missing" if has_author else "date present, author missing")
    else:
        add("eeat-signals", 10, "fail", "no author and no date — add a byline and a published date")

    # 9. Structured data (5)
    citable_ld = {"Article", "FAQPage", "HowTo", "NewsArticle", "BlogPosting"}
    if citable_ld & set(page.ld_types):
        add("structured-data", 5, "pass", f"JSON-LD: {', '.join(sorted(set(page.ld_types)))}")
    elif page.json_ld_blocks:
        add("structured-data", 5, "partial", f"JSON-LD present but no Article/FAQPage/HowTo type")
    else:
        add("structured-data", 5, "fail", "no JSON-LD on the page")

    # 10. Readability (5)
    avg_sent = (sum(len(words(s)) for s in sents) / len(sents)) if sents else 0
    avg_para = (word_count / len(page.paragraphs)) if page.paragraphs else 0
    if 0 < avg_sent <= 25 and 0 < avg_para <= 80:
        add("readability", 5, "pass",
            f"avg sentence {avg_sent:.1f} words, avg paragraph {avg_para:.0f} words")
    elif 0 < avg_sent <= 25 or 0 < avg_para <= 80:
        add("readability", 5, "partial",
            f"avg sentence {avg_sent:.1f} words, avg paragraph {avg_para:.0f} words — shorten the long one")
    else:
        add("readability", 5, "fail",
            f"avg sentence {avg_sent:.1f} words, avg paragraph {avg_para:.0f} words — too dense to quote")

    # 11. Depth (5)
    if 600 <= word_count <= 3000:
        add("depth", 5, "pass", f"{word_count} words")
    elif 300 <= word_count < 600 or 3000 < word_count <= 6000:
        add("depth", 5, "partial", f"{word_count} words — aim for 600-3000")
    else:
        add("depth", 5, "fail", f"{word_count} words — too thin to be cited")

    total = sum(c["score"] for c in checks)
    if total >= 90:
        grade = "Citation-ready"
    elif total >= 70:
        grade = "Strong"
    elif total >= 50:
        grade = "Needs work"
    else:
        grade = "Invisible to AI"

    report = {
        "source": source,
        "score": total,
        "grade": grade,
        "word_count": word_count,
        "checks": checks,
        "fixes": [c["detail"] for c in checks if c["status"] != "pass"],
        "crawler_access": crawler_info,
    }
    return report


def render_text(report: dict) -> str:
    lines = [f"AI-visibility check — {report['source']}",
             f"Score: {report['score']}/100 — {report['grade']} "
             f"({report['word_count']} words)",
             ""]
    for c in report["checks"]:
        mark = {"pass": "✓", "partial": "~", "fail": "✗"}[c["status"]]
        lines.append(f"[{mark}] {c['name']:20s} {c['score']:>2}/{c['weight']:<2} {c['detail']}")
    if report.get("crawler_access"):
        info = report["crawler_access"]
        lines.append("")
        lines.append(f"robots.txt: {info['robots_txt']} | llms.txt: {info['llms_txt']}")
        blocked = [c for c, s in info["crawlers"].items() if s == "disallowed"]
        if blocked:
            lines.append("AI crawlers blocked by robots.txt: " + ", ".join(blocked))
        else:
            lines.append("AI crawlers: none blocked by robots.txt")
    if report["fixes"]:
        lines.append("")
        lines.append("Top fixes (in priority order):")
        for i, fix in enumerate(report["fixes"], 1):
            lines.append(f"  {i}. {fix}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Score a page's readiness to be cited by AI search.")
    ap.add_argument("target", help="URL or local HTML file")
    ap.add_argument("--json", action="store_true", help="print JSON report")
    ap.add_argument("-o", "--out", help="write report to file")
    ap.add_argument("--timeout", type=int, default=15)
    args = ap.parse_args(argv)

    target = args.target
    crawler_info = None
    if target.startswith(("http://", "https://")):
        try:
            html, final_url = fetch_url(target, args.timeout)
        except (urllib.error.URLError, urllib.error.HTTPError,
                TimeoutError, ValueError) as e:
            print(f"error: could not fetch {target}: {e}", file=sys.stderr)
            return 2
        crawler_info = check_crawler_access(final_url, args.timeout)
        source = final_url
    else:
        try:
            with open(target, encoding="utf-8") as f:
                html = f.read()
        except OSError as e:
            print(f"error: could not read {target}: {e}", file=sys.stderr)
            return 2
        source = target

    page = PageParser()
    page.feed(html)
    page.close()
    report = analyze(page, source, crawler_info)

    out = json.dumps(report, indent=2, ensure_ascii=False) if args.json \
        else render_text(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(out)
    else:
        print(out, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
