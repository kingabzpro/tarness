# Pi Trading Harness

Research US stocks in a terminal chat. Compare several tickers, see the evidence behind each Buy, Hold or Sell signal, and ask what would change it.

- **Python calculates, the model weighs.** Every figure in a report must match a dated, sourced fact. If it doesn't, the signal is withheld.
- **No market data key needed.** Prices, SEC financials and headlines come from free sources. You do need a model.
- **Missing data stays visible.** Without recent prices, enough history or verifiable financials there is no signal, only "Insufficient data".

This is general research, not personal advice. It doesn't place trades or know what you own.

## Quickstart

You need Python 3.11 or later and [uv](https://docs.astral.sh/uv/). From a clone of this repository:

```sh
uv tool install .
```

Choose a model once. Any [Pydantic AI provider](https://pydantic.dev/docs/ai/models/overview/) works; set its API key first.

```sh
trade model openai:gpt-5.4
trade check-model
```

Try it on two fictional companies, then on real ones:

```sh
trade --sample
trade AAPL
trade NVDA AMD AAPL
trade "How does Ford look over the next year?"
```

If you don't give a holding period, the agent asks for one. The first look at a ticker can take a minute, because the free price service allows one long request every 30 seconds.

See [an example chat](examples/sample-chat.md).

## In the chat

Ask follow-ups in plain language: "make it one year", "what changed since the last report?", "what would make this a Sell?". Esc interrupts.

| Command | What it does |
|---|---|
| `/reports [TICKER or ID]` | List saved reports, or show one as history |
| `/watchlist [NAME [TICKERS… or remove]]` | Research, save or remove a list |
| `/memory` | Show remembered preferences and watchlists |
| `/forget memory`, `/forget reports [TICKER]`, `/forget all` | Delete them |
| `/resume` | Reopen, archive or delete saved conversations |
| `/model`, `/plugins`, `/help` | Pax's own commands |

Outside the chat, `trade -c` reopens the last conversation, and `trade -p "…"` answers once and exits. `trade --help` lists the rest.

## Models

| Tested on 30 December 2026 | Result |
|---|---|
| `claude-agent:claude-sonnet-5-6` (Claude Code sign-in) | Sample and live research: NFLX, NVDA, AMD, AAPL |
| `openai:gpt-5.4-mini` | Sample data only. Works, but often needs a second try at a report |
| A model without tool calling | Refused with an explanation (scripted test) |

Other providers should work but haven't been tried. Run `trade check-model PROVIDER:NAME` first. Some need an extra package:

```sh
uv tool install . --with "pydantic-ai-slim[groq]"
```

**Claude subscription.** The `claude-agent:` provider runs your own signed-in Claude Code, and counts against your plan's limits. This app never sees the sign-in. Install it with `--with "pydantic-ai-slim[claude-agent]"`, run `claude auth login`, then `trade model claude-agent:claude-sonnet-5-6`. That is for your own use: [Anthropic doesn't allow developers](https://code.claude.com/docs/en/legal-and-compliance) to route other people's requests through subscriptions, so use an API key if you build a service on this.

## How a signal is checked

1. Python collects prices, SEC financials, filings and headlines, validates them and calculates the metrics.
2. The model writes a structured report that cites a fact for every figure.
3. Python compares each figure and date with the cited facts. Errors go back to the model. After three failures the signal is withheld.
4. Chat text is checked line by line before it appears, and unsupported lines are replaced with a note.

The check proves that a number is in the evidence, not that the reasoning is sound. In chat text it confirms the number belongs to that ticker, but can't always tell which metric it was meant to be. Read the sources.

The model's thinking is hidden because it isn't checked. `/set display.thinking true` shows it.

## Data and privacy

[Data sources](docs/data-sources.md) lists every source, its limits and its terms.

Reports, memory and conversations stay in `~/.trading-harness` (or `TRADE_HOME`). Your questions and the evidence go to the model provider you choose; tickers and company names go to the data sources. Keys are read from the environment and are never put in prompts, memory or reports by this app.

The agent has no shell or file tools. Pax itself lets *you* run a command by starting a line with `!`; its output joins the conversation. Plugins you add run with your permissions.

## Extend it

- **Plugins.** Use `/plugins add`, or drop a file into `~/.trading-harness/pax/plugins`. [`export_report.py`](examples/plugins/export_report.py) is a working sample.
- **More SEC tools.** Run `uv tool install "edgartools[ai]"` and set `EDGAR_IDENTITY="Your Name you@example.com"`. EdgarTools requires the contact, and this app sends it only to the SEC.
- **Your own MCP client.** `trade mcp` serves the data tools over stdio.

The clean install was tested on Windows 11 with Python 3.12, and the offline tests with 3.11 and 3.13. macOS and Linux run in CI but haven't been tried by hand.

## Develop

```sh
uv sync
uv run pytest            # offline, about 20 seconds
uv run pytest -m live    # calls the real data sources
uv run ruff check
```

[MIT license](LICENSE)
