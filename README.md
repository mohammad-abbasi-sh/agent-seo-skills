# agent-seo-skills

[🇮🇷 توضیحات فارسی](README-fa.md)

**Give your AI agent SEO hands.** A growing pack of [Agent Skills](https://agentskills.io) + an MCP server that turn Claude Code, Claude Desktop, Cursor, Codex and other agents into an SEO operator — local-first, zero API keys, zero dependencies (Python standard library only).

Most SEO-for-agents tools need paid API keys or OAuth connections. This pack works on any public URL, offline-friendly, with deterministic scripts your agent runs and reads — no invented metrics, ever.

## What's inside (v0.4)

| Piece | What it does |
|---|---|
| `skills/site-audit` | Agent Skill: audit any page (title, meta, H1, canonical, robots, OG, JSON-LD, images/alt, links, word count) → 0–100 score + prioritized fixes |
| `skills/striking-distance` | Agent Skill: analyze a Search Console CSV export — striking-distance queries (positions 8–20), CTR opportunities vs position peers, keyword cannibalization |
| `skills/schema-forge` | Agent Skill: generate and validate schema.org JSON-LD (LocalBusiness, Article, FAQPage, Product) — required/recommended field checks the way Google does, plus value checks (dates, URLs, prices, ratings) |
| `skills/ai-visibility` | Agent Skill: score a page's readiness to be cited by AI search — answer-first structure, facts with numbers, quotable sentences, question headings, lists/tables, FAQ, author/date signals, JSON-LD → 0–100 + prioritized fixes; URL mode also reports AI-crawler access via robots.txt / llms.txt |
| `mcp-server/` | Zero-dependency MCP server exposing the same audit engine as an `audit_url` tool to any MCP client |

On the roadmap (one new skill per week): `persian-keyword-tools` (Hazm-powered keyword normalization/clustering).

## Use it in Claude Code

Copy the skill into your skills folder:

```bash
git clone https://github.com/mohammad-abbasi-sh/agent-seo-skills
cp -r agent-seo-skills/skills/site-audit ~/.claude/skills/
```

Then just ask Claude: **"Audit https://example.com for SEO"** — the skill loads, runs the audit script, and reports the score with prioritized fixes.

## Use it as an MCP server (Claude Desktop / Claude Code / Cursor)

```bash
claude mcp add agent-seo -- python3 /path/to/agent-seo-skills/mcp-server/seo_mcp_server.py
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "agent-seo": {
      "command": "python3",
      "args": ["/path/to/agent-seo-skills/mcp-server/seo_mcp_server.py"]
    }
  }
}
```

Then ask: **"Use audit_url on https://example.com"**.

## Run it yourself (no agent)

```bash
python3 skills/site-audit/scripts/seo_audit.py https://example.com --json
python3 skills/striking-distance/scripts/gsc_analyze.py <gsc-export.csv>
python3 skills/schema-forge/scripts/schema_forge.py generate --type FAQPage --spec skills/schema-forge/scripts/examples/faq.json
python3 skills/ai-visibility/scripts/ai_visibility.py https://example.com/guide
python3 skills/ai-visibility/scripts/ai_visibility.py skills/ai-visibility/scripts/examples/good-page.html
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Hermetic end-to-end test: serves a fixture page locally, performs the MCP handshake, calls `audit_url`, and validates the report.

Each skill ships its own test suite, run from the skill's directory — e.g. `python3 -m unittest discover -s skills/schema-forge/tests -v` (24 tests: generation, validation rules, HTML extraction, CLI round-trips) and `python3 -m unittest discover -s skills/ai-visibility/tests -v` (14 tests: fixture scores, quotable-sentence rules, robots.txt parsing, CLI + URL-mode round-trip).

## Principles

- **Deterministic tools, honest output.** The scripts measure; the agent interprets. No fabricated traffic, volume, or backlink numbers.
- **Local-first.** No API keys, no accounts, no telemetry.
- **Built in public, one skill per week** by [Mohammad Abbasi](https://github.com/mohammad-abbasi-sh) — SEO Manager & Product Manager, working at the SEO × AI edge.

## License

MIT
