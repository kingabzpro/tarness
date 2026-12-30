---
name: risk-review
description: Find what could break the case for a stock, including market, earnings, financial and evidence risks.
---
Give two to four risks that matter for this holding period, most important first. Tie each one to cited evidence.

- **Market.** Beta near 1 moves with the market. Higher beta means a market fall would hit harder.
- **Price.** Use volatility and the deepest fall of the past year to show what holding this has felt like.
- **Earnings.** Does the estimated earnings window fall inside the holding period? Say it is an estimate. Use the average
  size of past moves.
- **Business.** Shrinking margins, cash flow below profit, rising debt, or a serious 8-K such as an impairment,
  a cybersecurity incident or unreliable past financials.
- **Evidence.** Old financials, missing news or a missing valuation make the conclusion weaker. Lower the confidence.

Then test the signal: state the strongest case against it in `conflicting_evidence`. If that case is stronger
than yours, change the signal. If it is weaker, keep the signal and let the confidence show how close it is.
For `what_would_change`, name things the user could observe: a margin direction in the next report, a close below an
average, a filing. Avoid vague items such as "market conditions".
