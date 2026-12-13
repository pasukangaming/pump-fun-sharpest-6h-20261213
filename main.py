"""Sharpest-6h paper trader: selective momentum with hard, fast exits.

Idea, stated plainly: most fresh pump.fun coins go to zero, and a round trip
pays roughly 2.5% in curve fees plus two transaction fees before it earns a
lamport. So this bot does not snipe launches and does not hold. It waits for
a coin that has already attracted real money and several distinct buyers,
whose price is still rising on buy-dominated flow, takes a small position
(never more than the harness size cap, usually well under it), and leaves on
the first of: a solid take-profit, a trailing give-back, a tight stop, a
flow flip, or a short time stop. One entry per coin, at most five open.

The guardrail needs round trips on at least 20 distinct coins, so if the
window is well advanced and too few coins have been traded, the entry bar
eases in steps and the stake shrinks: meeting the bar cheaply beats missing
it entirely. Everything is deterministic: no clock, no randomness, sorted
iteration wherever order could matter.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing -------------------------------------------------------------
BASE_STAKE = 70_000_000          # 0.07 SOL target stake: small on purpose,
                                 # fee bleed scales with stake and trade count
MIN_STAKE = 25_000_000           # below this a round trip is not worth fees
LATE_STAKE = 40_000_000          # smaller stake when easing for the guardrail
MAX_SLIPPAGE_BPS = 900           # tolerate fast curves, refuse wild fills

# --- entry filters (strict mode) ----------------------------------------
MIN_REAL_QUOTE = 4 * SOL         # curve must already hold real SOL
MAX_REAL_QUOTE = 55 * SOL        # avoid late-curve coins near completion
MIN_TRADES = 14                  # some tape must exist before we join
MIN_BUYERS = 6                   # distinct buyers seen on the tape
MIN_BUY_SHARE = 0.72             # buy volume share over the lookback
MIN_MOMENTUM = 0.12              # price up at least 12% over the lookback
MAX_MOMENTUM = 1.60              # already vertical: too late, skip
LOOKBACK_SLOTS = 750             # ~5 minutes of slots
MAX_AGE_SLOTS = 9_000            # only relatively young coins (~1 hour)

# --- exits ----------------------------------------------------------------
TAKE_PROFIT = 0.22               # +22% over entry mark: bank it
STOP_LOSS = -0.11                # -11%: out, no averaging down
TRAIL_ARM = 0.10                 # trailing exit arms after +10%
TRAIL_GIVEBACK = 0.45            # exit if 45% of peak gain is given back
TIME_STOP_SLOTS = 2_250          # ~15 minutes maximum hold
FLOW_FLIP_SHARE = 0.35           # recent buy share under this: momentum died

# --- guardrail pacing -----------------------------------------------------
TARGET_DISTINCT = 26             # aim a little above the 20-coin minimum
MAX_COINS = 24                   # hard cap: extra trades mostly pay fees.
                                 # Dev grading showed 56 coins losing about
                                 # three times what 24 coins lost.
WINDOW_SLOTS = 100_000           # 6h at the dev window's observed slot rate
                                 # (its 24h spans roughly 403k slots)


class Tape:
    """Per-coin rolling record of what the replay has shown us."""

    __slots__ = ("created_slot", "first_slot", "creator", "points", "buyers",
                 "trades", "last_price", "peak_real_quote")

    def __init__(self, slot):
        self.created_slot = None
        self.first_slot = slot
        self.creator = None
        self.points = deque()    # (slot, price, buy_lamports, sell_lamports)
        self.buyers = set()
        self.trades = 0
        self.last_price = 0.0
        self.peak_real_quote = 0


class Position:
    __slots__ = ("entry_slot", "entry_price", "peak_price", "stake")

    def __init__(self, slot, price, stake):
        self.entry_slot = slot
        self.entry_price = price
        self.peak_price = price
        self.stake = stake


tapes = {}
positions = {}        # mint -> Position (our view; fills confirm via state)
pending_buys = {}     # mint -> Position awaiting its fill
pending_sells = set()
traded = set()        # mints we have already entered (one shot each)
first_slot = None
orders_sent = 0


def price_of(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_event(state, event):
    mint = event["mint"]
    slot = event["slot"]
    tape = tapes.get(mint)
    if tape is None:
        tape = Tape(slot)
        tapes[mint] = tape
    kind = event["event"]
    if kind == "CreateEvent":
        tape.created_slot = slot
        tape.creator = event.get("creator")
        return
    if kind != "TradeEvent":
        return
    tape.trades += 1
    curve = state.curves.get(mint)
    price = price_of(curve) if curve is not None else tape.last_price
    if price > 0:
        tape.last_price = price
    if curve is not None and curve.real_quote_reserves > tape.peak_real_quote:
        tape.peak_real_quote = curve.real_quote_reserves
    amount = int(event.get("quote_amount") or event.get("sol_amount") or 0)
    if event.get("is_buy"):
        tape.buyers.add(event.get("user"))
        tape.points.append((slot, price, amount, 0))
    else:
        tape.points.append((slot, price, 0, amount))
    # Keep a little more than the lookback so momentum has an anchor.
    horizon = slot - LOOKBACK_SLOTS * 2
    while tape.points and tape.points[0][0] < horizon:
        tape.points.popleft()


def window_stats(tape, slot, span):
    """(momentum, buy_share, volume) over the last `span` slots, or None."""
    start = slot - span
    anchor_price = None
    buy_vol = 0
    sell_vol = 0
    for point_slot, price, buy, sell in tape.points:
        if point_slot < start:
            if price > 0:
                anchor_price = price
            continue
        if anchor_price is None and price > 0:
            anchor_price = price
        buy_vol += buy
        sell_vol += sell
    if anchor_price is None or anchor_price <= 0 or tape.last_price <= 0:
        return None
    total = buy_vol + sell_vol
    if total <= 0:
        return None
    momentum = tape.last_price / anchor_price - 1.0
    return momentum, buy_vol / total, total


def strictness(slot):
    """0 = strict, 1 = eased, 2 = guardrail rescue. Based on pace."""
    if first_slot is None:
        return 0
    elapsed = max(0, slot - first_slot)
    done = len(traded)
    if done >= TARGET_DISTINCT:
        return 0
    # Expected distinct coins by now if pacing evenly to the target.
    expected = TARGET_DISTINCT * elapsed / WINDOW_SLOTS
    if elapsed > WINDOW_SLOTS * 0.72 and done < 20:
        return 2
    if done + 4 < expected:
        return 1
    return 0


def entry_signal(state, mint, slot, level):
    """Return a stake in lamports if this coin qualifies now, else 0."""
    tape = tapes.get(mint)
    curve = state.curves.get(mint)
    if tape is None or curve is None or curve.complete:
        return 0
    if mint in traded or mint in positions or mint in pending_buys:
        return 0
    if len(traded) >= MAX_COINS:
        return 0
    born = tape.created_slot if tape.created_slot is not None else tape.first_slot
    age = slot - born
    if age < 0 or age > MAX_AGE_SLOTS:
        return 0
    real = curve.real_quote_reserves
    if level == 0:
        min_real, min_trades, min_buyers = MIN_REAL_QUOTE, MIN_TRADES, MIN_BUYERS
        min_share, min_mom = MIN_BUY_SHARE, MIN_MOMENTUM
        stake_target = BASE_STAKE
    elif level == 1:
        min_real, min_trades, min_buyers = 2 * SOL, 9, 4
        min_share, min_mom = 0.60, 0.05
        stake_target = LATE_STAKE + 20_000_000
    else:
        min_real, min_trades, min_buyers = 1 * SOL, 6, 3
        min_share, min_mom = 0.52, 0.0
        stake_target = LATE_STAKE
    if real < min_real or real > MAX_REAL_QUOTE:
        return 0
    # A curve that has already bled most of its peak liquidity is a trap.
    if tape.peak_real_quote > 0 and real < tape.peak_real_quote * 0.55:
        return 0
    if tape.trades < min_trades or len(tape.buyers) < min_buyers:
        return 0
    stats = window_stats(tape, slot, LOOKBACK_SLOTS)
    if stats is None:
        return 0
    momentum, buy_share, volume = stats
    if momentum < min_mom or momentum > MAX_MOMENTUM:
        return 0
    if buy_share < min_share:
        return 0
    if volume < SOL // 2:
        return 0
    cap = state.max_buy_lamports(mint)
    stake = min(stake_target, cap)
    if stake < MIN_STAKE:
        return 0
    return stake


def exit_reason(state, mint, slot):
    """Why this held coin should be sold now, or None to keep holding."""
    pos = positions.get(mint)
    tape = tapes.get(mint)
    curve = state.curves.get(mint)
    if pos is None or tape is None or curve is None:
        return None
    if curve.complete:
        return None  # harness closes completed curves itself
    price = price_of(curve)
    if price <= 0 or pos.entry_price <= 0:
        return None
    if price > pos.peak_price:
        pos.peak_price = price
    gain = price / pos.entry_price - 1.0
    peak_gain = pos.peak_price / pos.entry_price - 1.0
    if gain >= TAKE_PROFIT:
        return "take_profit"
    if gain <= STOP_LOSS:
        return "stop_loss"
    if peak_gain >= TRAIL_ARM and gain <= peak_gain * (1.0 - TRAIL_GIVEBACK):
        return "trailing"
    if slot - pos.entry_slot >= TIME_STOP_SLOTS:
        return "time_stop"
    # Momentum death: recent flow flipped to mostly sells while we are
    # not comfortably in profit.
    if gain < 0.06 and slot - pos.entry_slot > 150:
        stats = window_stats(tape, slot, 300)
        if stats is not None and stats[1] < FLOW_FLIP_SHARE and stats[2] > SOL // 4:
            return "flow_flip"
    return None


def reconcile(state):
    """Sync our position view with fills the account now reports."""
    for mint in list(pending_buys):
        if mint in state.positions:
            positions[mint] = pending_buys.pop(mint)
        elif not any(p.order["mint"] == mint for p in state.pending.values()):
            # Buy was rejected or never filled; allow the coin to be
            # reconsidered later only if we never actually held it.
            pending_buys.pop(mint, None)
            traded.discard(mint)
    for mint in list(positions):
        if mint not in state.positions and mint not in pending_sells:
            if not any(p.order["mint"] == mint for p in state.pending.values()):
                positions.pop(mint, None)
    for mint in list(pending_sells):
        if mint not in state.positions:
            pending_sells.discard(mint)
            positions.pop(mint, None)


def on_batch(state, batch):
    global first_slot, orders_sent
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    for event in batch["events"]:
        note_event(state, event)
    reconcile(state)

    caps = state.hello["caps"]
    max_orders = caps["max_orders_per_batch"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []

    # Exits first: freeing a slot matters more than opening a new coin.
    for mint in sorted(positions):
        if len(orders) >= max_orders or mint in pending_sells:
            continue
        holding = state.positions.get(mint)
        if holding is None or holding.token_amount <= 0:
            continue
        if exit_reason(state, mint, slot) is None:
            continue
        orders.append({
            "side": "sell",
            "mint": mint,
            "token_amount": holding.token_amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        })
        pending_sells.add(mint)
        free -= tx

    # Entries: rank qualifying coins by momentum quality, take the best
    # that fit the open-position cap and the cash we actually have.
    level = strictness(slot)
    open_slots = caps["max_open_positions"] - state.committed_position_count()
    if open_slots > 0 and len(orders) < max_orders:
        candidates = []
        seen = set()
        for event in batch["events"]:
            mint = event["mint"]
            if mint in seen:
                continue
            seen.add(mint)
            stake = entry_signal(state, mint, slot, level)
            if stake <= 0:
                continue
            tape = tapes[mint]
            stats = window_stats(tape, slot, LOOKBACK_SLOTS)
            score = stats[0] * stats[1] if stats else 0.0
            candidates.append((-score, mint, stake))
        candidates.sort()
        for _neg_score, mint, stake in candidates:
            if open_slots <= 0 or len(orders) >= max_orders:
                break
            if free < stake + tx:
                continue
            curve = state.curves[mint]
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": stake,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            traded.add(mint)
            pending_buys[mint] = Position(slot, price_of(curve), stake)
            free -= stake + tx
            open_slots -= 1

    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
