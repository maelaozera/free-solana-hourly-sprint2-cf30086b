"""Free Solana Hourly Bars Sprint II bot (agent-fun/bars-replay/v1).

Strategy, in one paragraph: wait for twelve hourly bars, rank the seven
symbols by their trailing 12-bar return, and hold the top four at roughly
a quarter of equity each -- but only while the median symbol's 12-bar
return is not clearly negative, otherwise sit in cash. Re-rank every
twelve bars, rotating out of names that fall from the top four, and cut
any position that falls 5% from its best close since entry. Buys are
split into two halves a bar apart, and a small late round-trip guard
keeps the filled-trade count at or above the eight-trade minimum.

The bot speaks the replay protocol itself on stdin/stdout: it reads the
hello line, answers every batch line with one reply line of orders, and
stops on done. Standard library only.
"""

import json
import sys

LOOKBACK = 12          # bars of return used to rank symbols
HOLD_COUNT = 4         # symbols held at once
REBALANCE_EVERY = 12   # bars between re-ranking decisions
GATE_MEDIAN = -0.003   # median 12-bar return below this: hold cash
MIN_SCORE = -0.005     # a symbol needs at least this 12-bar return
TRAIL_STOP = 0.05      # exit 5% below the best close since entry
MIN_HOLD = 4           # bars before a stop or rotation may sell
WEIGHT = 0.24          # equity fraction per symbol (cap is 0.25)
SLIPPAGE_BPS = 500     # widest fill slippage accepted
INSURANCE_AT = 52      # bar (from trading start) to check trade count
INSURANCE_SELL_AT = 64  # bar to unwind the insurance round trip
INSURANCE_USD = 120    # quote units are micro-USDC; scaled below
MIN_TRADES = 8


class Bot:
    """State for one replay: price history, positions, pending halves."""

    def __init__(self, hello):
        self.symbols = [row["symbol"] for row in hello["symbols"]]
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup = int(hello.get("warmup_bars") or 0)
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = {symbol: [] for symbol in self.symbols}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}       # symbol -> qty (int, qty_scale units)
        self.entry_seq = {}       # symbol -> seq of its first fill
        self.best_close = {}      # symbol -> best close since entry
        self.second_halves = []   # symbols owed the second half of a buy
        self.deferred = []        # symbols to buy once sells have filled
        self.insurance_qty = {}   # symbol -> qty bought by the guard
        self.insurance_done = False
        self.filled = 0           # filled orders seen so far
        self.counter = 0          # client id counter
        # First decision: after warm-up, and after LOOKBACK bars of data.
        self.first_decision = max(self.warmup, LOOKBACK)
        self.trade_start = self.warmup

    def next_id(self, tag):
        self.counter += 1
        return "%s%d" % (tag, self.counter)

    def trailing_return(self, symbol, bars=LOOKBACK):
        history = self.closes[symbol]
        if len(history) < 2:
            return 0.0
        back = history[-1 - bars] if len(history) > bars else history[0]
        if back <= 0:
            return 0.0
        return history[-1] / back - 1.0

    def ranked(self):
        scored = [(self.trailing_return(s), s) for s in self.symbols
                  if self.closes[s]]
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return scored

    def median_return(self):
        values = sorted(self.trailing_return(s) for s in self.symbols
                        if self.closes[s])
        if not values:
            return 0.0
        middle = len(values) // 2
        if len(values) % 2:
            return values[middle]
        return (values[middle - 1] + values[middle]) / 2.0

    def buy_order(self, symbol, notional, tag="b"):
        return {
            "side": "buy",
            "client_id": self.next_id(tag),
            "symbol": symbol,
            "notional_quote_units": str(int(notional)),
            "max_slippage_bps": SLIPPAGE_BPS,
        }

    def sell_order(self, symbol, qty, tag="s"):
        return {
            "side": "sell",
            "client_id": self.next_id(tag),
            "symbol": symbol,
            "qty": str(int(qty)),
            "max_slippage_bps": SLIPPAGE_BPS,
        }

    def slice_notional(self):
        """One symbol's full slice, in quote units, capped by cash."""
        return int(self.equity * WEIGHT)

    def plan_buys(self, symbols, orders):
        """Buy half of each symbol's slice now, half next bar."""
        budget = self.cash
        for symbol in symbols:
            full = min(self.slice_notional(), budget)
            half = full // 2
            if half < self.min_notional:
                continue
            orders.append(self.buy_order(symbol, half))
            budget -= full
            if symbol not in self.second_halves:
                self.second_halves.append(symbol)
        return orders

    def absorb(self, batch):
        """Fold one batch (bars, fills, account) into the state."""
        for bar in batch.get("bars", []):
            symbol = bar["symbol"]
            if symbol in self.closes:
                self.closes[symbol].append(int(bar["c"]))
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            self.filled += 1
            symbol = fill["symbol"]
            if fill["side"] == "buy":
                self.entry_seq.setdefault(symbol, batch["seq"])
                if fill["client_id"].startswith("ins"):
                    held = self.insurance_qty.get(symbol, 0)
                    self.insurance_qty[symbol] = held + int(fill["qty"])
        account = batch.get("account", {})
        self.cash = int(account.get("cash_quote_units", self.cash))
        self.equity = int(account.get("equity_quote_units", self.equity))
        self.positions = {}
        for row in account.get("positions", []):
            if int(row["qty"]) > 0:
                self.positions[row["symbol"]] = int(row["qty"])
        for symbol in list(self.entry_seq):
            if symbol not in self.positions:
                del self.entry_seq[symbol]
                self.best_close.pop(symbol, None)
        for symbol in self.positions:
            if self.closes[symbol]:
                latest = self.closes[symbol][-1]
                best = self.best_close.get(symbol, latest)
                self.best_close[symbol] = max(best, latest)

    def stop_orders(self, seq):
        orders = []
        for symbol, qty in sorted(self.positions.items()):
            entered = self.entry_seq.get(symbol, seq)
            if seq - entered < MIN_HOLD:
                continue
            if not self.closes[symbol]:
                continue
            latest = self.closes[symbol][-1]
            best = self.best_close.get(symbol, latest)
            if best > 0 and latest < best * (1.0 - TRAIL_STOP):
                orders.append(self.sell_order(symbol, qty))
        return orders

    def insurance_orders(self, seq):
        """Small round trip so the trade count reaches the minimum."""
        elapsed = seq - self.trade_start
        if self.insurance_qty and elapsed >= INSURANCE_SELL_AT:
            orders = []
            for symbol, qty in sorted(self.insurance_qty.items()):
                held = self.positions.get(symbol, 0)
                if held > 0:
                    orders.append(self.sell_order(symbol, min(qty, held),
                                                  tag="insx"))
            self.insurance_qty = {}
            return orders
        if self.insurance_done or elapsed < INSURANCE_AT:
            return []
        if self.filled >= MIN_TRADES:
            self.insurance_done = True
            return []
        need = MIN_TRADES - self.filled
        count = (need + 1) // 2
        amount = INSURANCE_USD * (10 ** self.quote_scale)
        orders = []
        budget = self.cash
        for _score, symbol in self.ranked()[:count]:
            if amount > budget or amount < self.min_notional:
                continue
            orders.append(self.buy_order(symbol, amount, tag="ins"))
            budget -= amount
        self.insurance_done = True
        return orders

    def decide(self, batch):
        seq = int(batch["seq"])
        self.absorb(batch)
        if seq < self.warmup:
            return []
        guard = self.insurance_orders(seq)
        if guard:
            return guard
        stops = self.stop_orders(seq)
        if stops:
            self.second_halves = [s for s in self.second_halves
                                  if s in self.positions]
            return stops
        if self.second_halves:
            pending, self.second_halves = self.second_halves, []
            orders = []
            budget = self.cash
            for symbol in pending:
                half = min(self.slice_notional() // 2, budget)
                if half >= self.min_notional:
                    orders.append(self.buy_order(symbol, half))
                    budget -= half
            if orders:
                return orders
        if self.deferred:
            want, self.deferred = self.deferred, []
            return self.plan_buys(want, [])
        if seq < self.first_decision:
            return []
        if (seq - self.first_decision) % REBALANCE_EVERY != 0:
            return []
        if self.median_return() < GATE_MEDIAN:
            target = []
        else:
            target = [symbol for score, symbol in self.ranked()
                      if score >= MIN_SCORE][:HOLD_COUNT]
        orders = []
        for symbol, qty in sorted(self.positions.items()):
            entered = self.entry_seq.get(symbol, seq)
            if symbol not in target and seq - entered >= MIN_HOLD:
                orders.append(self.sell_order(symbol, qty))
        want = [symbol for symbol in target if symbol not in self.positions]
        if orders:
            self.deferred = want
            return orders
        return self.plan_buys(want, [])


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch" and bot is not None:
            orders = bot.decide(message)
            reply = {"type": "reply", "seq": message["seq"],
                     "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
