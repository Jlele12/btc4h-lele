#!/usr/bin/env python3
"""Long-only RSI + Bollinger mean-reversion scalp bot (cbBTC/USDC, 1-minute bars).

Entry (decided on a bar's close, filled at the next open): Wilder RSI(20)
below 30 and the close below the lower Bollinger band (20 bars, 2.5 population
sigmas of the closes).  Exit: the whole position when RSI is above 70, or the
position is worth 1.5% over its cost basis at the close, or 1% under it.
Buys spend half of cash (impact on a 721k-USDC pool scales with size).
Deterministic: float64 arithmetic only, no clock, no randomness.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
RSI_BARS = 20
RSI_ENTRY_BELOW = 30
RSI_EXIT_ABOVE = 70
BAND_BARS = 20
BAND_SIGMAS = 2.5
ROI = 0.015        # sell when worth >= cost * 1.015
STOP = -0.01       # sell when worth <= cost * 0.99
FRAC = 0.5         # spend half of cash per buy
MAX_SLIPPAGE_BPS = 100

closes = []
gain = None
loss = None
first = []

K = 1.0 / RSI_BARS  # Wilder smoothing factor


def on_batch(state, batch):
    global gain, loss
    for bar in batch["bars"]:
        if bar["symbol"] != SYMBOL:
            continue
        c = float(bar["c"])
        if closes:
            ch = c - closes[-1]
            up = ch if ch > 0 else 0.0
            down = -ch if ch < 0 else 0.0
            if gain is None:
                first.append(ch)
                if len(first) == RSI_BARS:
                    gain = sum(x if x > 0 else 0.0 for x in first) / RSI_BARS
                    loss = sum(-x if x < 0 else 0.0 for x in first) / RSI_BARS
            else:
                gain += K * (up - gain)
                loss += K * (down - loss)
        closes.append(c)

    for f in batch.get("fills", []):
        print("FILL", f, file=sys.stderr)
    if state.warming_up:
        return []
    held = state.positions.get(SYMBOL)

    r = None
    if gain is not None:
        moved = gain + loss
        r = 50.0 if moved == 0 else 100.0 * gain / moved

    lower, _upper = bands(BAND_BARS, BAND_SIGMAS)

    if held is not None:
        value = state.value(SYMBOL, held.qty)
        if (r is not None and r > RSI_EXIT_ABOVE) or value >= held.cost * (1 + ROI) \
                or value <= held.cost * (1 + STOP):
            return [{
                "side": "sell",
                "symbol": SYMBOL,
                "qty": held.qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]
        return []

    if r is None or lower is None:
        return []
    if r < RSI_ENTRY_BELOW and closes[-1] < lower:
        notional = min(int(state.weight_room(SYMBOL) * FRAC), state.cash)
        if notional < 1_000_000:  # fees.min_notional_quote_units (u64 decimal string)
            return []
        return [{
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }]
    return []


def bands(n, k):
    """Lower and upper Bollinger bands of the last n closes, or (None, None)."""
    if len(closes) < n:
        return None, None
    w = sum(closes[-n:]) / n
    var = sum((x - w) ** 2 for x in closes[-n:]) / n
    sd = var ** 0.5
    return w - k * sd, w + k * sd


if __name__ == "__main__":
    makefun_bars.run(on_batch)
