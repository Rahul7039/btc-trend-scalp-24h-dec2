"""cbBTC Dip-Snap — dip + snap-back bot for btc-race-24h-20261202-1800.

Trades Coinbase Wrapped BTC (CBBTC) on 1-minute on-chain bars with $1,000 of
paper money. One position at a time. Two legs (the trend core is OFF on
this window: momentum longs systematically lose on its slow grind down,
-156 bps over 24h with ~5 bps 1-minute volatility):

- DIP (mean reversion): buy a new 20-bar low after a >=80 bps fall, size
  100% of equity; exit on a +90 bps take-profit, a -50 bps stop, or after
  60 bars held. The dip is the profit leg: it buys the sharp falls and
  sells the bounce.
- SNAP (snap-back): buy a sharp 6-bar drop of <= -60 bps, size 10% of
  equity; exit on a +90 bps take-profit, a 20 bps trailing stop, or after
  10 bars held. The snap leg trades small and fast; it also keeps the bot
  from chasing the same fall twice at full size.

An equity drawdown guard (-9% from peak) flattens and sits out 90 bars.
Pure standard library, integer math only, deterministic: a pure function
of the bars it is fed. Speaks agent-fun/bars-replay/v1 through the vendored
kit SDK shim (vendor/makefun_bars.py, byte-identical to the kit).

Dev grade (grade-local, process driver): net PnL +$6.42, 7 trades, max
drawdown 0.63%, 2x-fees +$2.69, deterministic.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
BPS = 10_000

# --- core trend leg (OFF on this window: momentum longs lose here) ---
CORE_ON = False
FAST_N = 25            # fast EMA length (bars)
SLOW_N = 100           # slow EMA length (bars)
MOM_N = 60             # momentum lookback (bars)
MOM_MIN_BPS = 25       # 60-bar momentum must beat +25 bps to enter
RANGE_N = 30           # strength-gate lookback (bars)
RANGE_MIN_BPS = 60     # 30-bar range must beat 60 bps ...
MOM30_MIN_BPS = 50     # ... or 30-bar momentum must beat 50 bps
CORE_SIZE_BPS = 8000   # buy size: 80% of equity
TRAIL_BPS = 150        # trailing stop: 150 bps under the peak close since entry
STOP_BPS = 150         # hard stop: 150 bps under the entry reference close
COOLDOWN = 30          # bars to wait after an exit before a new entry

# --- dip leg (mean reversion) ---
DIP_ON = True
DIP_LOOKBACK = 20      # new-low lookback (bars)
DIP_MIN_BPS = 80       # fall over the lookback that arms the dip
DIP_TP_BPS = 90        # take-profit above the entry reference close
DIP_STOP_BPS = 50      # stop below the entry reference close
DIP_HOLD = 60          # max bars held
DIP_SIZE_BPS = 10000   # buy size: 100% of equity
DIP_COOLDOWN = 10      # bars to wait after a dip exit

# --- snap-back leg ---
SNAP_ON = True
SNAP_N = 6             # sharp-drop lookback (bars)
SNAP_MIN_BPS = 60      # 6-bar drop must be at least -60 bps
SNAP_TP_BPS = 90       # take-profit above the entry reference close
SNAP_TRAIL_BPS = 20    # trailing stop under the peak close since entry
SNAP_HOLD = 10         # max bars held
SNAP_SIZE_BPS = 1000   # buy size: 10% of equity
SNAP_COOLDOWN = 10     # bars to wait after a snap exit

# --- shared guards ---
DD_GUARD_BPS = 900     # equity drawdown guard: -9% from peak
SITOUT = 90            # bars to sit out after the drawdown guard fires
MAX_SLIPPAGE_BPS = 250
MIN_BUY = 1_000_000    # $1 in quote units (micro-USDC)

# EMA alphas in basis points: alpha = 2 / (n + 1), truncated.
FAST_ALPHA_BPS = 2 * BPS // (FAST_N + 1)   # 769
SLOW_ALPHA_BPS = 2 * BPS // (SLOW_N + 1)   # 198


class _Trend:
    """Per-symbol state: closes, EMA pair, position tracking."""

    def __init__(self):
        self.closes = []        # int closes, oldest first
        self.highs = []         # int highs
        self.lows = []          # int lows
        self.ema_fast = None    # int, fixed-point EMA of closes
        self.ema_slow = None
        self.entry_ref = None   # close at entry (int)
        self.entry_seq = None   # seq at entry
        self.entry_leg = None   # "core" | "dip" | "snap"
        self.peak_close = None  # highest close since entry (int)
        self.cooldown_until = -1
        self.sitout_until = -1
        self.peak_equity = 1_000_000_000

    def note_bar(self, close, high, low):
        self.closes.append(close)
        self.highs.append(high)
        self.lows.append(low)
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
        else:
            self.ema_fast = (FAST_ALPHA_BPS * close
                             + (BPS - FAST_ALPHA_BPS) * self.ema_fast) // BPS
            self.ema_slow = (SLOW_ALPHA_BPS * close
                             + (BPS - SLOW_ALPHA_BPS) * self.ema_slow) // BPS

    def momentum_bps(self, n):
        """(close - close n bars ago) in bps of the close n bars ago."""
        if len(self.closes) <= n:
            return None
        old = self.closes[-1 - n]
        now = self.closes[-1]
        if old <= 0:
            return None
        return (now - old) * BPS // old

    def range_bps(self, n):
        """(max high - min low) over the last n bars, in bps of the close."""
        if len(self.closes) < n:
            return None
        hi = max(self.highs[-n:])
        lo = min(self.lows[-n:])
        close = self.closes[-1]
        if close <= 0:
            return None
        return (hi - lo) * BPS // close


_T = _Trend()


def _sell_all(state):
    holding = state.positions.get(SYMBOL)
    if holding is None or holding.qty <= 0:
        return None
    return {"side": "sell", "symbol": SYMBOL, "qty": holding.qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def _buy(state, size_bps):
    notional = state.equity * size_bps // BPS
    if notional > state.cash:
        notional = state.cash
    room = state.weight_room(SYMBOL)
    if notional > room:
        notional = room
    if notional < MIN_BUY:
        return None
    return {"side": "buy", "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def _enter(state, close, leg, size_bps):
    order = _buy(state, size_bps)
    if order is None:
        return None
    _T.entry_ref = close
    _T.entry_seq = state.seq
    _T.entry_leg = leg
    _T.peak_close = close
    return order


def _exit(state, cooldown):
    order = _sell_all(state)
    _T.entry_ref = None
    _T.entry_seq = None
    _T.entry_leg = None
    _T.peak_close = None
    _T.cooldown_until = state.seq + cooldown
    return order


def on_batch(state, batch):
    if state.warming_up:
        return []
    bar = state.latest.get(SYMBOL)
    if bar is None:
        return []
    close = int(bar["c"])
    high = int(bar["h"])
    low = int(bar["l"])
    _T.note_bar(close, high, low)

    # Equity drawdown guard: flatten and sit out.
    if state.equity > _T.peak_equity:
        _T.peak_equity = state.equity
    if state.equity * BPS < _T.peak_equity * (BPS - DD_GUARD_BPS):
        order = _exit(state, COOLDOWN)
        _T.sitout_until = state.seq + SITOUT
        if order is not None:
            return [order]
        return []
    if state.seq < _T.sitout_until:
        return []

    holding = state.positions.get(SYMBOL)
    if holding is not None and holding.qty > 0:
        # In a position: maintain the peak and check this leg's exits.
        if _T.peak_close is None or close > _T.peak_close:
            _T.peak_close = close
        leg = _T.entry_leg
        held = state.seq - (_T.entry_seq if _T.entry_seq is not None else state.seq)
        if leg == "dip":
            take = _T.entry_ref is not None \
                and close * BPS >= _T.entry_ref * (BPS + DIP_TP_BPS)
            stop = _T.entry_ref is not None \
                and close * BPS <= _T.entry_ref * (BPS - DIP_STOP_BPS)
            if take or stop or held >= DIP_HOLD:
                order = _exit(state, DIP_COOLDOWN)
                if order is not None:
                    return [order]
        elif leg == "snap":
            take = _T.entry_ref is not None \
                and close * BPS >= _T.entry_ref * (BPS + SNAP_TP_BPS)
            trail = _T.peak_close is not None \
                and close * BPS <= _T.peak_close * (BPS - SNAP_TRAIL_BPS)
            if take or trail or held >= SNAP_HOLD:
                order = _exit(state, SNAP_COOLDOWN)
                if order is not None:
                    return [order]
        else:  # core leg
            crossed = _T.ema_fast is not None and _T.ema_slow is not None \
                and _T.ema_fast < _T.ema_slow
            trailed = _T.peak_close is not None \
                and close * BPS <= _T.peak_close * (BPS - TRAIL_BPS)
            stopped = _T.entry_ref is not None \
                and close * BPS <= _T.entry_ref * (BPS - STOP_BPS)
            if crossed or trailed or stopped:
                order = _exit(state, COOLDOWN)
                if order is not None:
                    return [order]
        return []

    # Flat: look for an entry, dip first, then snap, then core.
    if state.seq < _T.cooldown_until:
        return []
    if DIP_ON and len(_T.closes) > DIP_LOOKBACK:
        mom = _T.momentum_bps(DIP_LOOKBACK)
        new_low = close <= min(_T.closes[-DIP_LOOKBACK:])
        if mom is not None and mom <= -DIP_MIN_BPS and new_low:
            order = _enter(state, close, "dip", DIP_SIZE_BPS)
            if order is not None:
                return [order]
    if SNAP_ON and len(_T.closes) > SNAP_N:
        mom6 = _T.momentum_bps(SNAP_N)
        if mom6 is not None and mom6 <= -SNAP_MIN_BPS:
            order = _enter(state, close, "snap", SNAP_SIZE_BPS)
            if order is not None:
                return [order]
    if CORE_ON and len(_T.closes) > max(SLOW_N, MOM_N):
        if _T.ema_fast is not None and _T.ema_slow is not None \
                and _T.ema_fast > _T.ema_slow and close > _T.ema_slow:
            mom = _T.momentum_bps(MOM_N)
            if mom is not None and mom > MOM_MIN_BPS:
                rng = _T.range_bps(RANGE_N)
                mom30 = _T.momentum_bps(RANGE_N)
                strong = (rng is not None and rng > RANGE_MIN_BPS) or \
                    (mom30 is not None and mom30 > MOM30_MIN_BPS)
                if strong:
                    order = _enter(state, close, "core", CORE_SIZE_BPS)
                    if order is not None:
                        return [order]
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
