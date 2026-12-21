# sec-edgar-mcp-server

Standalone, MIT-licensed Model Context Protocol (MCP) server for querying official US SEC EDGAR endpoints directly over `stdio`. No API keys are required.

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

- Hosted SEC EDGAR APIs (scheduled bulk runs, Slack/n8n alerts, and `onlyNew` deduplication): [vimplement-tools.pages.dev/sec-edgar-api-alternative](https://vimplement-tools.pages.dev/sec-edgar-api-alternative/)
- Guide — Form 4 insider buying & 13F holdings tracker (Python, n8n, MCP): [vimplement-tools.pages.dev/guides/sec-form-4-13f-insider-whale-tracker](https://vimplement-tools.pages.dev/guides/sec-form-4-13f-insider-whale-tracker/)
- Guide — SEC Form D startup funding leads in n8n: [vimplement-tools.pages.dev/guides/sec-form-d-startup-funding-leads-n8n](https://vimplement-tools.pages.dev/guides/sec-form-d-startup-funding-leads-n8n/)
- Done-for-you 48h async pipeline setup ($299 flat): [vimplement-tools.pages.dev/dfy-setup/?preset=sec](https://vimplement-tools.pages.dev/dfy-setup/?preset=sec)
