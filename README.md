# sec-edgar-mcp-server

Standalone, MIT-licensed Model Context Protocol (MCP) server for querying official US SEC EDGAR endpoints directly over `stdio`. No API keys are required.

## Instant Hosted Cloud Access (Zero Local Setup)

Skip local `uvx`/Python setup — query SEC Form 4, 8-K, 13F & Form D filings directly over hosted MCP, pay per call in Base USDC with no API key, or run scheduled SEC EDGAR delta alerts with Card/PayPal:

| Access Mode | Pricing & Billing | Direct Live Endpoints |
| --- | --- | --- |
| **Free Preview Remote MCP** | **`$0`** (zero auth, zero install) | [`vimplement-tools.pages.dev/api/mcp`](https://vimplement-tools.pages.dev/api/mcp) — `15` zero-auth tools + `x402_bulk_data_query` |
| **Pure Pay-Per-Call x402 MCP / REST** | **`$0.005–$0.01 / call`** (Base USDC, no API key) | [`vimplement-tools.pages.dev/api/x402/mcp`](https://vimplement-tools.pages.dev/api/x402/mcp) · [`vimplement-tools.pages.dev/x402/`](https://vimplement-tools.pages.dev/x402/) (25 PaidByBots-verified Base USDC endpoints incl. [`/api/x402/sec-insider`](https://vimplement-tools.pages.dev/api/x402/sec-insider), [`/api/x402/sec-8k`](https://vimplement-tools.pages.dev/api/x402/sec-8k), [`/api/x402/sec-13f`](https://vimplement-tools.pages.dev/api/x402/sec-13f), [`/api/x402/sec-form-d`](https://vimplement-tools.pages.dev/api/x402/sec-form-d)) |
| **Managed Bulk API on Apify Store** | **`$3–$4 / 1k`** (`$1–$4/1k` suite, Card/PayPal live) | [SEC Form 4 Insider Trading](https://apify.com/vimplement/sec-form-4-insider-trading-api) · [SEC Form 13F Hedge Fund Holdings](https://apify.com/vimplement/sec-form-13f-hedge-fund-holdings-api) · [SEC Form 8-K Material Events](https://apify.com/vimplement/sec-form-8k-material-events-api) · [SEC Form D Startup Funding](https://apify.com/vimplement/sec-form-d-startup-funding-leads-api) |

## Tools

| Tool | Parameters | Defaults | Official Source |
| --- | --- | --- | --- |
| `search_form_4_insider_trades` | `query`, `transaction_code`, `days_back`, `limit` | `""`, `""`, `14`, `10` | SEC EDGAR EFTS (`4`) + Form 4 XML |
| `search_form_13f_holdings` | `manager`, `ticker_or_issuer`, `limit` | `"Berkshire Hathaway"`, `""`, `15` | SEC EDGAR EFTS (`13F-HR`), submissions JSON, and 13F `infoTable` XML |
| `search_form_8k_events` | `query`, `item_code`, `days_back`, `limit` | `""`, `""`, `30`, `10` | SEC EDGAR EFTS (`8-K`) |
| `search_form_d_fundings` | `query`, `state`, `days_back`, `exclude_pooled_funds`, `limit` | `""`, `""`, `30`, `true`, `10` | SEC EDGAR EFTS (`D`) + `primary_doc.xml` |

All tools are read-only, return compact JSON, and clamp `limit` to `1..50`.

- `search_form_4_insider_trades` parses non-derivative transactions from Form 4 XML, including ticker, insider name and title, transaction code (such as `P` for purchase or `S` for sale), shares, price, USD value, shares owned after, Rule 10b5-1 plan detection, filing date, and EDGAR URL.
- `search_form_13f_holdings` resolves a manager name or CIK, locates the latest `13F-HR` (or full-restatement `13F-HR/A`), aggregates duplicate sub-manager rows by CUSIP/type/put-call, and returns USD values, shares, `PUT`/`CALL`, and portfolio weights sorted by value descending. Filings before 2023-01-03 are scaled from thousands to USD per SEC Release 34-95148. If `ticker_or_issuer` is a ticker symbol that does not match an issuer name or CUSIP directly, the server resolves it via SEC `company_tickers.json`.
- `search_form_8k_events` avoids the EFTS `items=` parameter due to Akamai cache collisions; when `item_code` is provided (for example `1.05` or `5.02`), it queries `"Item X.XX"` and filters `_source.items` client-side.
- `search_form_d_fundings` parses `primary_doc.xml` for issuer details, industry group, state, USD sold and target offering amounts, Rule 506 exemptions, executives, phone number, filing date, and EDGAR URL. Pooled investment funds are excluded by default.

Requests are paced at 0.16 seconds between calls (about 6.25 req/s) to remain below the SEC EDGAR fair-access limit of 10 req/s.

## Local `stdio` vs Hosted Remote MCP, x402, Apify & Automation Packages

Use this free MIT server for interactive SEC EDGAR lookups (`<=50` records per call) in Claude or Cursor. When you need unattended cron schedules, stateful `onlyNew` deduplication across filings, bulk CSV/JSON exports, or Slack/Teams/n8n webhook alerts without managing SEC fair-access pacing or state:

| Option | Pricing | What You Get |
| --- | --- | --- |
| **Local `stdio` MCP (this repo)** | `$0` (MIT, zero keys) | Interactive Form 4, 13F, 8-K & Form D lookups inside Claude Desktop, Cursor, or Claude Code (manual session, `<=50` records/call) |
| **Zero-Auth Instant Remote MCP & x402 (Base USDC)** | `$0` MCP preview · `$0.005–$0.01/call` Base USDC (`eip155:8453`, zero API key) | **15 live hosted tools** (Healthy on Glama & Official MCP Registry `v1.24.0`) at [vimplement-tools.pages.dev/api/mcp](https://vimplement-tools.pages.dev/api/mcp) ([Quickstart](https://vimplement-tools.pages.dev/mcp-server/)) · **15 x402 endpoints** (OpenAPI 3.0.3): [`/api/x402/sec-insider`](https://vimplement-tools.pages.dev/api/x402/sec-insider) (`$0.01`), [`/api/x402/sec-8k`](https://vimplement-tools.pages.dev/api/x402/sec-8k) (`$0.01`), [`/api/x402/sec-13f`](https://vimplement-tools.pages.dev/api/x402/sec-13f) (`$0.01`), [`/api/x402/sec-form-d`](https://vimplement-tools.pages.dev/api/x402/sec-form-d) (`$0.01`) · [x402 Docs](https://vimplement-tools.pages.dev/x402/) · [OpenAPI 3.0.3](https://vimplement-tools.pages.dev/api/x402/openapi.json) · [`/.well-known/x402`](https://vimplement-tools.pages.dev/.well-known/x402) |
| **Hosted Apify PPE Actors** | `$3–$4 / 1,000` (Gold `-40%` · `$0.00005` start · `$5/mo` free credit, `$0` idle) | [SEC Form 4 Insider Trading (`$3.50/1k`, Gold `$2.10`)](https://apify.com/vimplement/sec-form-4-insider-trading-api) · [SEC Form 13F Hedge Fund Holdings (`$3/1k`, Gold `$1.80`)](https://apify.com/vimplement/sec-form-13f-hedge-fund-holdings-api) · [SEC Form 8-K Material Events (`$3/1k`, Gold `$1.80`)](https://apify.com/vimplement/sec-form-8k-material-events-api) · [SEC Form D Startup Funding (`$4/1k`, Gold `$2.40`)](https://apify.com/vimplement/sec-form-d-startup-funding-leads-api) — cron schedules, `onlyNew` dedup & bulk CSV/JSON |
| **Live Browser Checkers, Guides & n8n** | `$0` (no signup / MIT JSON) | Checkers: [Form 4](https://vimplement-tools.pages.dev/sec-insider-trades/) · [13F](https://vimplement-tools.pages.dev/sec-13f-holdings/) · [8-K](https://vimplement-tools.pages.dev/sec-8k-events/) · [Form D](https://vimplement-tools.pages.dev/sec-form-d-lookup/) · Guides: [Form 4 & 13F Whale Tracker](https://vimplement-tools.pages.dev/guides/sec-form-4-13f-insider-whale-tracker/) · [8-K Item 1.05 Cyber Webhook](https://vimplement-tools.pages.dev/guides/sec-form-8k-item-1-05-cyber-alert-webhook/) · [n8n Workflows #10, #15, #16 & #19](https://vimplement-tools.pages.dev/n8n-templates/) |
| **Done-For-You 48-Hour Automation Packages** | `$499–$1,499` fixed (`$299` single-pipeline starter, `$0` retainer) | [Done-For-You 48-Hour n8n / Slack / CRM Automation Packages](https://vimplement-tools.pages.dev/automation-packages/) · [SEC EDGAR quick setup (`$299`) into Slack, Teams, HubSpot, Sheets, or n8n](https://vimplement-tools.pages.dev/dfy-setup/?preset=sec) |

### Zero-Auth Instant Remote MCP (`15` Live Tools) & x402 Base USDC Pay-Per-Call

Skip local `uvx`/Python installs by connecting directly to our hosted **15-tool Streamable HTTP Remote MCP** (Healthy on Glama & Official MCP Registry `v1.24.0`, zero API key required — see [MCP Server Quickstart](https://vimplement-tools.pages.dev/mcp-server/)):

```bash
claude mcp add --transport http vimplement-live https://vimplement-tools.pages.dev/api/mcp
```

Cursor / Claude Desktop `mcp.json`: `{"mcpServers": {"vimplement-live": {"url": "https://vimplement-tools.pages.dev/api/mcp"}}}`

For direct pay-per-call bulk JSON on Base Mainnet USDC (`eip155:8453`, **15 endpoints**, `$0.005–$0.01/call`, zero accounts or API keys): [`/api/x402/sec-insider`](https://vimplement-tools.pages.dev/api/x402/sec-insider) (`$0.01`, up to 75 filings), [`/api/x402/sec-8k`](https://vimplement-tools.pages.dev/api/x402/sec-8k) (`$0.01`, up to 75 filings), [`/api/x402/sec-13f`](https://vimplement-tools.pages.dev/api/x402/sec-13f) (`$0.01`, up to 100 holdings), and [`/api/x402/sec-form-d`](https://vimplement-tools.pages.dev/api/x402/sec-form-d) (`$0.01`, up to 15 filings) — see [x402 Docs](https://vimplement-tools.pages.dev/x402/), [OpenAPI 3.0.3 Spec](https://vimplement-tools.pages.dev/api/x402/openapi.json), and [`/.well-known/x402`](https://vimplement-tools.pages.dev/.well-known/x402).

## Installation

Run directly with `uvx`:

```bash
uvx --from git+https://github.com/bergvictor/sec-edgar-mcp-server sec-edgar-mcp
```

Or install with `pip` inside a virtual environment (Python 3.10+):

```bash
python -m venv .venv
.venv/bin/pip install git+https://github.com/bergvictor/sec-edgar-mcp-server.git
```

Or run with Docker:

```bash
docker run -i --rm ghcr.io/bergvictor/sec-edgar-mcp-server:0.1.0
```

## Client Configuration

### Claude Desktop

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "sec-edgar-mcp": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/bergvictor/sec-edgar-mcp-server", "sec-edgar-mcp"],
      "env": {
        "SEC_USER_AGENT": "YourAppName you@example.com"
      }
    }
  }
}
```

### Cursor

Add the same `mcpServers` entry to `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global).

### Claude Code

```bash
claude mcp add sec-edgar-mcp -- uvx --from git+https://github.com/bergvictor/sec-edgar-mcp-server sec-edgar-mcp
```

## Environment Variables

| Variable | Purpose |
| --- | --- |
| `SEC_USER_AGENT` | Optional contact `User-Agent` header sent to SEC EDGAR in `AppName contact@domain.com` format (defaults to `sec-edgar-mcp-server victor.berg@vimplement.com`). |

## Example Prompts

- `Show recent Form 4 open-market purchases (code P) for NVDA over the last 30 days.`
- `List the top 10 holdings in Berkshire Hathaway's latest 13F filing.`
- `Find SEC Form 8-K Item 1.05 filings from the last 60 days.`
- `Search non-fund Form D filings in CA from the past 14 days.`

## Development

```bash
git clone https://github.com/bergvictor/sec-edgar-mcp-server.git
cd sec-edgar-mcp-server
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -v
```

## License

[MIT](LICENSE)

## Related Tools & Guides

- SEC EDGAR API pricing comparison vs `$49–$299/mo` incumbents: [vimplement-tools.pages.dev/sec-edgar-api-alternative](https://vimplement-tools.pages.dev/sec-edgar-api-alternative/)
- Guide — SEC Form D startup funding leads in n8n: [vimplement-tools.pages.dev/guides/sec-form-d-startup-funding-leads-n8n](https://vimplement-tools.pages.dev/guides/sec-form-d-startup-funding-leads-n8n/)
- Done-For-You 48-Hour n8n / Slack / CRM Automation Packages (`$499–$1,499`): [vimplement-tools.pages.dev/automation-packages](https://vimplement-tools.pages.dev/automation-packages/)
- Zero-Auth 15-tool Remote MCP Quickstart & 22-tool hosted MCP toolkit (`v1.24.0` on Official MCP Registry & Glama): [vimplement-tools.pages.dev/mcp-server](https://vimplement-tools.pages.dev/mcp-server/) · [github.com/bergvictor/vimplement-mcp-toolkit](https://github.com/bergvictor/vimplement-mcp-toolkit)
