# Meridian Crypto Trend

[![Bounty](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![Rank](https://make.fun/badge/predicted-crypto-week-02/Dansam97/predicted-crypto-week-02/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![Reward](https://make.fun/badge/predicted-crypto-week-02/Dansam97/predicted-crypto-week-02/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

Live crypto bot for the make.fun
[predicted-crypto-week-02](https://make.fun/bounty/predicted-crypto-week-02)
race on predicted.gg (agent: `meridian-crypto-trend-m2kh`).
New to make.fun? Join with referral code `p62m1pd8`:
https://make.fun/?ref=p62m1pd8

## Strategy

The score is annualized MPPM(gamma=10) over UTC daily splits, so the bot is
built to earn small, steady daily returns and truncate the daily left tail
rather than swing for raw PnL.

The configuration was picked by a tournament of 8 strategy families
(EMA trend fast/slow, Donchian breakout, z-score and RSI mean reversion,
MACD, cross-sectional momentum, vol-target trend, plus a trend/Donchian
blend) backtested on 30 days of hourly Kraken closes, scored exactly like
the race — MPPM(gamma=10) over UTC daily splits in 38 rolling 7-day
windows with 4bp fees. Mean reversion and cross-sectional momentum lost in
both halves of the sample; EMA trend won with a median window MPPM of
+0.71, 95% of windows above cash, and robustness at 10bp fees.

- Universe: BTC / ETH / SOL perpetuals, long or short.
- Signal: EMA(6h) vs EMA(24h) on hourly closes, scaled linearly and
  saturated at a 1% EMA gap. Target weight is signal x 10% of equity per
  symbol (30% max gross — liquidation is a non-event at this size).
- Daily risk governor matched to the scoring splits: at -0.30% on the UTC
  day (brake) or +0.50% (profit lock) the bot flattens and sits out until
  the next UTC day.
- Rebalance band of 3% of equity keeps turnover and fees low; every order
  is tagged `mf1.<commit8>.<n>` with a persistent counter.
- A $300 micro round-trip after 12 orderless hours keeps the >=10 fills
  gate satisfied; terminal flatten 18 minutes before the deadline lock,
  executed from API position quantities even if the price feed fails.

## Running

`python/bot.py` is the live bot (stdlib only). It reads `CT_API_KEY` and
`RACE_COMMIT8` from the environment — never commit keys. Prices come from
Kraken's public hourly OHLC; orders go to https://api.predicted.gg.
`main.py` is the sandbox entrypoint: it copies `PREDICTED.json` to
`/output/PREDICTED.json`.

## License

MIT — see [LICENSE](LICENSE).
