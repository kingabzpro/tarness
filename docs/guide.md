# Guide

## In the chat

Type `/` to see every command. Esc interrupts an answer.

| Command | What it does |
|---|---|
| `/reports [TICKER or ID]` | List saved reports, or show one as history |
| `/watchlist [NAME [TICKERS… or remove]]` | Research, save or remove a list |
| `/memory` | Show remembered preferences and watchlists |
| `/forget memory`, `/forget reports [TICKER]`, `/forget all` | Delete them |
| `/resume` | Reopen, archive or delete saved conversations |
| `/model`, `/login`, `/help` | Change model, sign in, list commands |

Outside the chat, `trade -c` reopens the last conversation, and `trade -p "…"` answers once and exits. `trade --help` lists the rest. `tarness` is the same command under the app's name.

**Upgrading from Pi Trading Harness?** Run `uv tool uninstall pi-trading-harness` before installing Tarness. Your reports, chats and sign-in are kept.

If you don't give a holding period, the agent asks for one. The first look at a ticker can take a minute, because the free price service allows one long request every 30 seconds.

## Models

| Model | Tested on 30 December 2026 |
|---|---|
| `claude-agent:claude-sonnet-5-6` (Claude plan) | Sample and live research: NFLX, NVDA, AMD, AAPL |
| `chatgpt:gpt-6.2-sol` (ChatGPT plan) | Sign-in and setup with a simulated account only. Not yet run on a real plan |
| `openai:gpt-5.4-mini` (API key) | Sample data only. Works, but often needs a second try at a report |
| A model without tool calling | Refused with an explanation (scripted test) |

**ChatGPT plan.** `trade login` uses OpenAI's [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) for open-source apps. Requests count toward your plan, and you can [manage usage](https://chatgpt.com/settings/usage). The sign-in is encrypted with a key in your system's keyring. If there is no keyring, it is saved in a private file and the app says so. `trade logout` removes it.

**Claude plan.** This runs your own signed-in Claude Code (`claude auth login`), and the app never sees the sign-in. It is for your own use: [Anthropic doesn't allow developers](https://code.claude.com/docs/en/legal-and-compliance) to route other people's requests through subscriptions, so use an API key if you build a service on this.

**API key.** Set the key for any [Pydantic AI provider](https://pydantic.dev/docs/ai/models/overview/), such as `ANTHROPIC_API_KEY`, then choose and test a model:

```sh
trade model anthropic:claude-sonnet-5-6
trade check-model
```

Some providers need an extra package:

```sh
uv tool install "git+https://github.com/kingabzpro/tarness" --with "pydantic-ai-slim[groq]"
```

## How a signal is checked

1. Python collects prices, SEC financials, filings and headlines, validates them and calculates the metrics.
2. The model writes a structured report that cites a fact for every figure.
3. Python compares each figure and date with the cited facts. Errors go back to the model. After three failures the signal is withheld.
4. Chat text is checked line by line before it appears, and unsupported lines are replaced with a note.

The check proves that a number is in the evidence, not that the reasoning is sound. In chat text it confirms the number belongs to that ticker, but can't always tell which metric it was meant to be.

The model's thinking is hidden because it isn't checked. `/set display.thinking true` shows it.

## Privacy

Reports, memory and conversations stay in `~/.trading-harness` (or `TRADE_HOME`). Your questions and the evidence go to the model provider you choose; tickers and company names go to the [data sources](data-sources.md). This app never puts keys in prompts, memory or reports.

The agent has no shell or file tools. Pax itself lets *you* run a command by starting a line with `!`; its output joins the conversation. Plugins you add run with your permissions.

## Extend it

- **Plugins.** Use `/plugins add`, or drop a file into `~/.trading-harness/pax/plugins`. [`export_report.py`](../examples/plugins/export_report.py) is a working sample.
- **More SEC tools.** Run `uv tool install "edgartools[ai]"` and set `EDGAR_IDENTITY="Your Name you@example.com"`. EdgarTools requires the contact, and this app sends it only to the SEC.
- **Your own MCP client.** `trade mcp` serves the data tools over stdio.

## Develop

```sh
uv sync
uv run pytest            # offline
uv run pytest -m ui      # a whole session in a real terminal, with a scripted model
uv run pytest -m live    # calls the real data sources
uv run ruff check
```

To run the `ui` session with a real model, set `TRADE_UI_MODEL`, for example to `claude-agent:claude-sonnet-5-6`. It uses your plan.
