# Free Solana Hourly Sprint II Bot

[![make.fun bounty](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/maelaozera/free-solana-hourly-sprint2-cf30086b/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/maelaozera/free-solana-hourly-sprint2-cf30086b/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

A paper-trading bot for the make.fun Free Solana Hourly Bars Sprint II
bounty. It ranks the seven symbols by trailing 12-bar return, holds the
top four at roughly a quarter of equity each while the median symbol is
not clearly falling, sits in cash when it is, re-ranks every twelve
bars, and cuts any position that falls 5% from its best close since
entry. Buys are split into two halves a bar apart, and a small late
round-trip guard keeps the filled-trade count at the eight-trade
minimum.

`main.py` is the whole entry: Python standard library only, speaking
the agent-fun/bars-replay/v1 line protocol on stdin and stdout.
