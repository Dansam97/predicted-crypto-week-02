#!/usr/bin/env python3
"""Meridian Crypto Trend: live bot for the predicted-crypto-week-02 race.

How this configuration was chosen
---------------------------------
Eight strategy families were backtested head to head on thirty days of
hourly Kraken closes (BTC, ETH, SOL, XRP, ADA, LINK): fast and slow EMA
trend, Donchian breakout, z-score and RSI mean reversion, MACD,
cross-sectional momentum, volatility-targeted trend, and a trend /
Donchian blend. Every candidate was scored the way the race scores --
annualized MPPM with gamma 10 over UTC daily splits, in 38 rolling
seven-day windows, paying 4bp on traded notional. Mean reversion and
cross-sectional momentum lost in both halves of the sample. EMA trend
won: median window MPPM +0.71, 95% of windows ahead of cash, median
seven-day return +1.6%, worst window drawdown about 1.1%, and the
ranking survived doubling the assumed fee to 10bp.

The live rules
--------------
* Universe: BTC, ETH and SOL perpetuals on predicted.gg, both sides.
* Signal: the gap between 6h and 24h EMAs of hourly closes, scaled
  linearly and saturated once the gap reaches 1%. Each symbol targets
  signal times 10% of equity, so gross exposure caps at 30% and
  liquidation is a non-event at this size.
* Governor: the score splits on UTC days, so the risk limits do too.
  A UTC day that reaches -0.30% (brake) or +0.50% (profit lock) is
  flattened and sat out until the next UTC day. With gamma 10 the
  daily left tail dominates the score; truncating it was the largest
  single MPPM improvement in the backtest.
* Band: trade only when target and current weight differ by more
  than 3% of equity. That keeps turnover, fees and funding churn low
  while still producing far more than the ten fills the race asks for.
* Fill floor: a $300 BTC round trip after twelve orderless hours.
* Terminal flatten at 2027-01-04T21:36Z, eighteen minutes before the
  deadline lock, driven by API position quantities so it still runs
  when the price feed is down.

Plumbing: Kraken's public hourly OHLC is the price source (spot as a
proxy for the perp mark). predicted.gg is called through curl with a
browser user agent because the API resets plain urllib connections.
Standard library only. The API key arrives via the CT_API_KEY
environment variable and is never written to disk by this program.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_ROOT = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# base asset -> (Kraken pair for prices, predicted.gg perp symbol)
MARKETS = {
    "BTC": ("XBTUSD", "BTC-PERP.HYPERLIQUID"),
    "ETH": ("ETHUSD", "ETH-PERP.HYPERLIQUID"),
    "SOL": ("SOLUSD", "SOL-PERP.HYPERLIQUID"),
}

WEIGHT_CAP = 0.10        # target weight ceiling per symbol, fraction of equity
REBALANCE_BAND = 0.03    # ignore target drift smaller than this, fraction of equity
DAY_BRAKE = -0.0030      # flatten and sit out at -0.30% on the UTC day
DAY_LOCK = 0.0050        # ... or at +0.50%
EMA_FAST_H = 6
EMA_SLOW_H = 24
SATURATION_GAP = 0.01    # EMA gap that maps to a full-strength signal
MICRO_NOTIONAL = 300.0   # fill-floor round trip size, USD
MICRO_IDLE_SEC = 12 * 3600
FLATTEN_AT = datetime(2027, 1, 4, 21, 36, tzinfo=timezone.utc)
RACE_END = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc)
QTY_FLOOR = 0.01         # the API rejects quantities below two decimals


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(message: str) -> None:
    print(f"[{stamp()}] {message}", flush=True)


def api_call(path: str, payload: dict | None = None) -> dict:
    """One predicted.gg request via curl; raises on transport or API error."""
    command = [
        "curl", "-s", "-m", "30",
        "-A", BROWSER_UA,
        "-H", f"Authorization: Bearer {os.environ['CT_API_KEY']}",
        "-H", "Content-Type: application/json",
    ]
    if payload is not None:
        command += ["-X", "POST", "-d", json.dumps(payload)]
    command.append(API_ROOT + path)
    completed = subprocess.run(command, capture_output=True, text=True, timeout=45)
    try:
        document = json.loads(completed.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"{path}: non-JSON reply ({len(completed.stdout)} bytes)")
    if isinstance(document, dict) and document.get("error"):
        raise RuntimeError(f"{path}: {str(document['error'])[:300]}")
    return document


def hourly_closes(kraken_pair: str) -> list[float]:
    """Recent hourly closes from Kraken, oldest first, current bar dropped."""
    url = f"https://api.kraken.com/0/public/OHLC?pair={kraken_pair}&interval=60"
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(request, timeout=30) as response:
        document = json.load(response)
    series = next(v for k, v in document["result"].items() if k != "last")
    return [float(row[4]) for row in series[:-1]]


def ema(values: list[float], span_hours: int) -> float:
    smoothing = 2.0 / (span_hours + 1)
    average = values[0]
    for value in values[1:]:
        average += smoothing * (value - average)
    return average


def trend_signal(closes: list[float]) -> float:
    """EMA gap as a signal in [-1, 1], saturated at SATURATION_GAP."""
    fast = ema(closes, EMA_FAST_H)
    slow = ema(closes, EMA_SLOW_H)
    gap = (fast - slow) / slow
    return max(-1.0, min(1.0, gap / SATURATION_GAP))


class BotState:
    """Persistent counters so restarts keep order tags monotonic."""

    def __init__(self, path: Path) -> None:
        self.path = path
        saved = {}
        if path.exists():
            try:
                saved = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                saved = {}
        self.seq = int(saved.get("seq", 0))
        self.orders = int(saved.get("orders", 0))
        self.last_order_at = float(saved.get("last_order_at", 0.0))
        self.day = saved.get("day", "")
        self.day_start_equity = float(saved.get("day_start_equity", 0.0))
        self.halted_day = saved.get("halted_day", "")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "seq": self.seq,
            "orders": self.orders,
            "last_order_at": self.last_order_at,
            "day": self.day,
            "day_start_equity": self.day_start_equity,
            "halted_day": self.halted_day,
            "heartbeat": stamp(),
        }))


def account_snapshot() -> tuple[float, dict[str, float]]:
    """Equity and open perp quantities keyed by predicted.gg symbol."""
    account = api_call("/v1/account")
    equity = float(account.get("equity") or account.get("balance") or 0.0)
    positions: dict[str, float] = {}
    # The API wraps list replies in "items" (verified live 29 Dec: the
    # earlier "positions" key read as empty forever, blinding the
    # governor, the band check and the terminal flatten).
    for row in api_call("/v1/positions").get("items", []):
        quantity = float(row.get("qty") or row.get("quantity") or 0.0)
        if quantity:
            positions[row["symbol"]] = quantity
    return equity, positions


def place_order(state: BotState, commit8: str, symbol: str, side: str,
                notional: float | None = None, quantity: float | None = None) -> None:
    state.seq = max(state.seq + 1, int(time.time()))
    # asset_class and time_in_force are required fields, and sizes must
    # travel as strings: the numeric, field-missing shape used before
    # 29 Dec was rejected silently (reply carried no order at all) while
    # this function still counted the order as sent.
    payload: dict = {
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
        "client_order_id": f"mf1.{commit8}.{state.seq}",
    }
    if quantity is not None:
        payload["qty"] = f"{abs(quantity):.2f}"
    else:
        payload["notional"] = f"{abs(notional or 0.0):.2f}"
    reply = api_call("/v1/orders", payload)
    order = reply.get("order", reply) if isinstance(reply, dict) else {}
    if not (order.get("id") or order.get("status")
            or order.get("client_order_id")):
        raise RuntimeError(
            f"order {payload['client_order_id']} {side} {symbol} not "
            f"recorded by API; reply keys={sorted(reply) if isinstance(reply, dict) else type(reply).__name__}")
    state.orders += 1
    state.last_order_at = time.time()
    size = payload.get("qty", payload.get("notional"))
    log(f"order {payload['client_order_id']} {side} {symbol} "
        f"size={size} status={order.get('status')} "
        f"filled_qty={order.get('filled_qty')}")


def flatten(state: BotState, commit8: str, positions: dict[str, float],
            prices: dict[str, float] | None = None) -> None:
    for symbol, quantity in positions.items():
        side = "sell" if quantity > 0 else "buy"
        if abs(quantity) < QTY_FLOOR:
            # Sub-0.01 dust (e.g. the -0.00384 BTC left when a 0.01-qty
            # micro sell overshot a 0.00616 fill) cannot be closed by
            # quantity without overshooting again, but a notional order
            # sized at the position's market value closes it cleanly.
            price = (prices or {}).get(symbol, 0.0)
            value = abs(quantity) * price
            if value >= 50.0:
                log(f"dust reconcile {symbol} qty={quantity} value=${value:.2f}")
                place_order(state, commit8, symbol, side, notional=value)
            continue
        place_order(state, commit8, symbol, side, quantity=quantity)


def micro_round_trip(state: BotState, commit8: str) -> None:
    """Fill-floor: one small BTC round trip, tagged like every order."""
    symbol = MARKETS["BTC"][1]
    log("fill-floor micro round-trip")
    place_order(state, commit8, symbol, "buy", notional=MICRO_NOTIONAL)
    time.sleep(6)
    # Sell the same notional back: closing by quantity rounds to two
    # decimals and overshoots a sub-0.01 BTC fill into a fresh short.
    place_order(state, commit8, symbol, "sell", notional=MICRO_NOTIONAL)


def run_cycle(state: BotState, commit8: str) -> None:
    now = datetime.now(timezone.utc)
    equity, positions = account_snapshot()
    today = now.date().isoformat()
    if state.day != today:
        state.day = today
        state.day_start_equity = equity
    day_return = (equity / state.day_start_equity - 1.0) if state.day_start_equity else 0.0
    halted = state.halted_day == today

    targets: dict[str, float] = {}
    prices: dict[str, float] = {}
    for base, (pair, symbol) in MARKETS.items():
        closes = hourly_closes(pair)
        prices[symbol] = closes[-1]
        targets[base] = trend_signal(closes) * WEIGHT_CAP

    log(f"equity {equity:.2f} day_ret {day_return:+.3%} halted={halted} "
        f"pos={positions} targets="
        f"{ {b: round(w * 100, 2) for b, w in targets.items()} }% "
        f"orders={state.orders}")

    if now >= FLATTEN_AT:
        # Terminal flatten reads quantities from the API snapshot taken
        # above, never from the price feed, so a feed outage in the
        # final minutes cannot strand an open position.
        if positions:
            log("terminal flatten")
            flatten(state, commit8, positions, prices)
        state.save()
        return

    if not halted and (day_return <= DAY_BRAKE or day_return >= DAY_LOCK):
        log(f"day governor: {day_return:+.3%} -- flatten, sit out {today}")
        flatten(state, commit8, positions, prices)
        state.halted_day = today
        state.save()
        return
    if halted:
        state.save()
        return

    # Reconcile sub-0.01 dust first so a leftover overshoot cannot sit
    # inside the rebalance band forever, invisible to the strategy.
    dust = {s: q for s, q in positions.items() if abs(q) < QTY_FLOOR}
    if dust:
        flatten(state, commit8, dust, prices)

    for base, (_, symbol) in MARKETS.items():
        current_weight = positions.get(symbol, 0.0) * prices[symbol] / equity
        drift = targets[base] - current_weight
        if abs(drift) <= REBALANCE_BAND:
            continue
        place_order(state, commit8, symbol,
                    "buy" if drift > 0 else "sell",
                    notional=abs(drift) * equity)

    if time.time() - state.last_order_at >= MICRO_IDLE_SEC:
        micro_round_trip(state, commit8)
    state.save()


def main() -> int:
    commit8 = os.environ["RACE_COMMIT8"]
    state = BotState(Path(os.environ.get(
        "BOT_STATE_FILE",
        str(Path(__file__).resolve().parent / "bot_state.json"))))
    poll_seconds = int(os.environ.get("POLL_SEC", "300"))
    log(f"Meridian Crypto Trend up, commit8={commit8}, poll={poll_seconds}s")
    while datetime.now(timezone.utc) < RACE_END:
        try:
            run_cycle(state, commit8)
        except Exception as error:  # keep the loop alive; guard restarts us if blind
            log(f"cycle error: {error}")
        time.sleep(poll_seconds)
    log("race window over; exiting")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
