# Tarness

A trading harness for your terminal. Research and compare US stocks, and see the evidence behind every Buy, Hold or Sell.

![The start screen, with the / menu open](docs/images/start.png)

## Quickstart

Install [uv](https://docs.astral.sh/uv/), then use the subscription you already have.

**ChatGPT** (GPT-6.2 Sol)

```sh
uv tool install "git+https://github.com/kingabzpro/tarness"
trade login
```

**Claude** (Sonnet 5.6, through your signed-in Claude Code)

```sh
uv tool install "git+https://github.com/kingabzpro/tarness" --with "pydantic-ai-slim[claude-agent]"
trade model claude-agent:claude-sonnet-5-6
```

Prefer an API key? [Any Pydantic AI provider works](docs/guide.md#models).

**Then start:**

```sh
trade check-model      # does the model work?
trade --sample         # try two fictional companies
trade NVDA AMD AAPL    # research real stocks
```

## What you get

A report for each stock, with every figure linked to a dated source:

![A Hold report on a fictional company, with numbered sources](docs/images/report.png)

A table to compare them:

![Two fictional companies compared in a table](docs/images/comparison.png)

Then keep asking: "make it one year", "what changed since the last report?", "what would make this a Sell?"

**What the signal means:** Buy says the stock looks more likely to beat the S&P 500 (SPY) over your holding period, Sell says it looks more likely to trail it, and Hold is a toss-up. Confidence shows how strong the lean is.

## Why trust the numbers

- **Python does the maths.** The model weighs the evidence. It doesn't calculate the figures.
- **Every figure is checked** against its source. If a report can't pass, you get no signal.
- **Missing data is shown**, never guessed. You see "Insufficient data" instead.
- **No market data key needed.** The free sources can be slow or unavailable. [See their limits](docs/data-sources.md).

A correct number doesn't make the reasoning right, so read the sources. This is general research, not personal advice, and it can't place trades.

## More

[Guide](docs/guide.md) · [Example chat](examples/sample-chat.md) · [Data sources](docs/data-sources.md) · [Sample plugin](examples/plugins/export_report.py)
