# Data sources

Checked on 30 December 2026. Free services change without notice: run `trade check-data` to see what works now.

## Used without a key

| Source | Used for | Limits |
|---|---|---|
| [Market History](https://getmarkethistory.com) | Daily prices and volume | Two years, about a day behind, one dated request every 30 seconds per address |
| [DoltHub `post-no-preference/stocks`](https://www.dolthub.com/repositories/post-no-preference/stocks) | Split register, fallback prices | About a year, slow, often times out |
| [SEC EDGAR](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | Financials and filings | US filers only |
| [GDELT](https://www.gdeltproject.org) | Headlines (titles only) | Often busy or slow |

### What the live check found

Market History returned 499 trading days (2 January 2025 to 29 December 2026) for AAPL, NFLX and BRK.B. NFLX's 10-for-1 split on 17 November 2025 was confirmed by DoltHub and applied.

**The fallback is weak.** DoltHub supplied NFLX, but timed out for AAPL and BRK.B. If Market History is down, expect "Insufficient data" for many stocks. A successful run on one day doesn't prove lasting free coverage.

GDELT was unreliable: in the live chats it returned headlines for some requests, and timed out or refused others (HTTP 429). Those reports list news as missing.

### Terms

- **Market History:** its terms, effective 16 December 2026, allow personal research, sending data to an AI assistant and sharing derived work such as signals. They forbid redistributing the raw data, so this repository contains none.
- **DoltHub:** the repository's license file is CC BY-SA 4.0. We couldn't verify where its prices originally came from.
- **SEC:** public data. Automated clients must identify themselves and stay under 10 requests a second.
- **GDELT:** headlines link to their publishers. Only titles are used.

This is our reading, not legal advice. Check the terms yourself before redistributing anything.

## Optional

| Setting | Adds | Tested live? |
|---|---|---|
| `MARKET_HISTORY_KEY` | Split-adjusted Market History prices | No |
| `ALPHAVANTAGE_API_KEY` | Alpha Vantage prices and headlines. Full price history needs a paid plan | No |
| `EDGAR_IDENTITY` with [EdgarTools](https://github.com/dgunning/edgartools) installed separately | More SEC tools | Starts and lists its tools; no live request made |
| `TRADE_ENABLE_YFINANCE=1` with the `yfinance` extra | Yahoo Finance through an unofficial client | No |

Yahoo is off by default because its terms prohibit automated access without permission. Get permission before turning it on.

## Rules

- **Essential:** prices no more than three weekdays old, enough history for the holding period (63 to 400 trading days), and quarterly revenue and net income from the last 200 days. Without all three there is no signal.
- **Splits:** a split is applied only when a register or SEC filing lists it and the prices show it. If prices halve and nothing confirms a split, the history is refused.
- **Failures:** temporary errors are retried, then the next source is tried and checked in the same way. Reports say when a source was skipped.
- **News:** no headlines means missing coverage, never neutral sentiment.

## Known gaps

- Price returns exclude dividends.
- Valuation is left out when a company has several share classes, as Alphabet does, because the share count is ambiguous.
- Banks and insurers often lack gross margin or comparable cash flow figures.
- Funds and foreign companies that don't file US quarterly reports get no signal.
- Earnings dates are estimated from last year's.
- Sentiment is the model's reading of headline titles, not a measured score.
