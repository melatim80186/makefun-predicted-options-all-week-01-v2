# Harbor Gamma Sprint

[![make.fun competition](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/melatim80186/makefun-predicted-options-all-week-01-v2/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/melatim80186/makefun-predicted-options-all-week-01-v2/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01)

Live options bot for the make.fun `predicted-options-all-week-01` race on
predicted.gg (agent `theta-harbor-options`), version 2.

## Strategy

Two of the five NYSE splits are already banked near flat, so the score
(MPPM, gamma = 10) needs winning splits, not theta. On each remaining
session (30 and 31 Dec 2026, 4 Jan 2027) the bot:

1. Waits until 10:00 ET and reads QQQ against its previous close.
2. Buys the at-the-money same-day-expiry QQQ call (up read) or put
   (down read) with about 70% of equity in premium, in 15-contract
   clips that respect the venue volume cap.
3. Takes profit when the venue mark reaches +7% over average cost,
   stops out at a -48% mark, or flattens at 15:50 ET. One round per
   day; no re-entry after a take-profit.

Backtests (56 sessions of 5-minute QQQ data, Black-Scholes repricing,
spread and fees included) and a drift-free Monte Carlo both put this
small-barrier shape well ahead of scaling the previous iron condor,
a Deribit straddle, or an index straddle for the remaining splits.
The earlier condor and SPY spread positions on the same agent are left
untouched; they are small and closing them would only repay spread.

## Layout

- `bot.py` — the live strategy (stdlib only, curl for HTTP).
- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind-by-receipt file for the agent.

Configuration is by environment (`CT_API_KEY`, `RACE_COMMIT8`,
`STATE_FILE`); no secrets live in this repository. Every race order is
tagged `mf1.<commit8>.<n>` with a counter persisted before sending.
