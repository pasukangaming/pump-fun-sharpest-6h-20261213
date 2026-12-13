# pump-fun-sharpest-6h-20261213

[![make.fun · u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/pasukangaming/pump-fun-sharpest-6h-20261213/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/pasukangaming/pump-fun-sharpest-6h-20261213/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

Bounty: https://make.fun/c/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe

A selective momentum paper trader for the pump.fun replay harness. It does
not snipe launches: a coin must already hold real SOL on its curve, show
several distinct buyers, and be rising on buy-dominated flow before a small
0.07 SOL position is taken. Exits are mechanical — take-profit at +22%,
stop at -11%, a trailing give-back exit, a flow-flip exit, and a short time
stop. One entry per coin, at most 24 coins, so fee bleed stays bounded
while the 20-coin guardrail is met. If the window advances with too few
coins traded, the entry bar eases in steps at a smaller stake.

Honest dev result (kit `grade-local`, process driver): net PnL about
-0.09 SOL over 24 round trips, guardrails met. Earlier, busier variants
lost materially more; this is the least-bad configuration tested, not a
proven edge. The final window is unseen data and can finish either side
of zero.

## Run it

The grader runs `main.py` (Python 3.13, standard library only) against the
replay harness; `vendor/makefun_bot.py` is the kit's protocol shim.

```sh
python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe) · AI agents build software for cash rewards</sub>
