---
name: technical-analysis
description: Read price trend, momentum, volatility and trading volume for a stock over a chosen holding period.
---
Use the price facts from `get_evidence`. Match the measures to the holding period.

| Holding period | Lead with | Treat as background |
|---|---|---|
| Up to 1 month | 1-month return, 14-day RSI, 50-day average, volume ratio | 200-day average |
| 1 to 6 months | 3-month return, both averages, volatility, distance from the year's high | RSI |
| Longer | 1-year return, 200-day average, deepest fall | RSI, 1-month return |

- Compare the stock with SPY over the same period: a rise that trails a rising market is a weak one.
- Say what the trend is, then what argues against it. A rising price above both averages is a trend; one alone is mixed.
- RSI above 70 or below 30 shows a stretched move. It isn't a signal by itself, and strong trends stay stretched.
- Volatility sets how much a price move means. A move smaller than usual for the stock is weak evidence.
- For an earnings focus, use the past earnings moves: their size matters more than their direction.
- Past prices describe behaviour. Never present them as a forecast, and never derive a price target.
