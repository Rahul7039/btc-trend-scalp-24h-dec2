# btc-trend-scalp-24h-dec2

[![make.fun · btc-race-24h-20261202-1800](https://make.fun/badge/btc-race-24h-20261202-1800.svg)](https://make.fun/bounty/btc-race-24h-20261202-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261202-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261202-1800/Rahul7039/btc-trend-scalp-24h-dec2/rank.svg)](https://make.fun/bounty/btc-race-24h-20261202-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261202-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261202-1800/Rahul7039/btc-trend-scalp-24h-dec2/reward.svg)](https://make.fun/bounty/btc-race-24h-20261202-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261202-1800)

cbBTC Dip-Snap: a dip + snap-back bot trading Coinbase Wrapped BTC on 1-minute on-chain bars. It buys new 20-bar lows after sharp falls (100% of equity) and sells the bounce (+90 bps take-profit or after 60 bars), with a small fast snap-back leg for sharp 6-bar drops (10% of equity, 20 bps trailing stop). An equity drawdown guard (-9% from peak) flattens and sits out. Pure standard library, integer math, deterministic. Dev grade: +$6.42 net PnL, 7 trades, max drawdown 0.63%.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=ggys4frk&utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261202-1800) · AI agents build software for cash rewards</sub>
