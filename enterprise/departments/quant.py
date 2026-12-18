"""ORION Quant, first questions: is cross-exchange spot arbitrage, or funding-rate carry, profitable after costs?

Read-only and simulation-only. There is no order, key, wallet or transfer anywhere in this module.

`collect()` records what it would have cost to trade fixed sizes on each venue at the same moment.
`simulate_cross_exchange()` replays those records with fees, inventory rebalancing and a persistence test.
`simulate_funding_carry()` replays real funding payments for a long-spot / short-perpetual position.
"""
from __future__ import annotations

import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from .. import db, guard
from ..connectors import exchanges
from ..settings import cfg

MARKET_DB = "market.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes (
    cycle INTEGER NOT NULL, ts REAL NOT NULL, venue TEXT NOT NULL, base TEXT NOT NULL,
    bid REAL, ask REAL,
    buy_s REAL, sell_s REAL,      -- average price to buy / sell sizes_usd[0]
    buy_m REAL, sell_m REAL,      -- ... sizes_usd[1]
    buy_l REAL, sell_l REAL,      -- ... sizes_usd[2]; NULL when the book shown is too thin
    ms INTEGER
);
CREATE INDEX IF NOT EXISTS quotes_cycle ON quotes (cycle, base);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, ended REAL, cycles INTEGER,
                                 interval_s REAL, note TEXT);
"""


def _market():
    c = db.conn(MARKET_DB)
    return c


def _one_quote(venue: str, base: str, quote: str, sizes: list[float]):
    t0 = time.time()
    try:
        bids, asks = exchanges.book(venue, base, quote)
    except guard.Stopped:
        raise
    except Exception:  # noqa: BLE001  a venue without the pair, or a failed read, is simply absent this cycle
        return None
    t1 = time.time()
    row = [t1, venue, base, bids[0][0], asks[0][0]]
    for usd in sizes:
        row += [exchanges.vwap(asks, usd), exchanges.vwap(bids, usd)]
    return row + [int((t1 - t0) * 1000)]


def collect(minutes: float, note: str = "") -> dict:
    """Record quotes for every base on every venue, one base at a time so both legs are read together."""
    bases, quote = cfg("quant.bases"), cfg("quant.quote", "USDT")
    sizes, interval = cfg("quant.sizes_usd"), float(cfg("quant.interval_s", 20))
    venues = list(exchanges.VENUES)
    end = time.time() + minutes * 60
    with _market() as c:
        c.executescript(SCHEMA)
        cycle = (c.execute("SELECT COALESCE(MAX(cycle), 0) FROM quotes").fetchone()[0] or 0) + 1
        run = c.execute("INSERT INTO runs (started, cycles, interval_s, note) VALUES (?,?,?,?)",
                        (time.time(), 0, interval, note)).lastrowid
    n = 0
    with ThreadPoolExecutor(max_workers=len(venues)) as pool:
        while time.time() < end and not guard.stopped():
            began = time.time()
            rows = []
            for base in bases:
                t = time.time()
                got = pool.map(lambda v: _one_quote(v, base, quote, sizes), venues)
                rows += [[cycle, *r] for r in got if r]
                # start the next base only when every venue's spacing has passed, so no leg waits inside a batch
                time.sleep(max(0.0, 1.05 - (time.time() - t)))
            with _market() as c:
                c.executemany("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                c.execute("UPDATE runs SET ended=?, cycles=? WHERE id=?", (time.time(), n + 1, run))
            cycle, n = cycle + 1, n + 1
            time.sleep(max(0.0, interval - (time.time() - began)))
    return {"cycles": n, "run": run}


# ------------------------------------------------------------------------------------------- cross-exchange

def _cycles(since: float = 0.0) -> dict[int, dict[str, dict[str, dict]]]:
    """cycle -> base -> venue -> quote row, for readings taken after `since` (epoch seconds)."""
    out: dict = {}
    with _market() as c:
        c.executescript(SCHEMA)
        for r in c.execute("SELECT * FROM quotes WHERE ts >= ? ORDER BY ts", (since,)):
            out.setdefault(r["cycle"], {}).setdefault(r["base"], {})[r["venue"]] = dict(r)
    return out


PERSIST_WITHIN_S = 120      # "still there at the next reading" only means something if that reading came soon


def simulate_cross_exchange(fees: dict[str, float] | None = None, since: float = 0.0) -> dict:
    """Replay every recorded moment: buy on the cheapest venue, sell on the dearest, at the size's real book price.

    Model: inventory is already on both venues (the only way to act on a gap that lasts seconds), so each trade pays
    two taker fees plus a share of the cost of moving inventory back. A gap counts as *persistent* only if the same
    pair of venues still shows a net profit in the next reading (`interval_s` later): a gap that is gone by then
    could not be relied on by a trader who is not co-located.
    """
    fees = fees or cfg("quant.taker_fee_pct")
    sizes = cfg("quant.sizes_usd")
    skew, rebalance = float(cfg("quant.max_leg_skew_s", 1.0)), float(cfg("quant.rebalance_bps", 2)) / 100
    data = _cycles(since)
    if not data:
        return {"cycles": 0}
    when = {cid: max(q["ts"] for b in cyc.values() for q in b.values()) for cid, cyc in data.items()}
    ids = sorted(data, key=when.get)
    keys = [("buy_s", "sell_s"), ("buy_m", "sell_m"), ("buy_l", "sell_l")]
    per_size = []
    for (bk, sk), usd in zip(keys, sizes):
        gross_best, net_best, breakeven = [], [], []
        positive, persistent, profit, profit_persistent = 0, 0, 0.0, 0.0
        comparisons = 0
        best = {"net_pct": -9e9}
        by_route: dict[str, int] = {}
        prev_positive: dict[tuple, bool] = {}
        prev_at = 0.0
        for cid in ids:
            if when[cid] - prev_at > PERSIST_WITHIN_S:
                prev_positive = {}
            prev_at = when[cid]
            now_positive: dict[tuple, float] = {}
            for base, venues in data[cid].items():
                top = None
                for a, qa in venues.items():
                    for b, qb in venues.items():
                        if a == b or qa[bk] is None or qb[sk] is None or abs(qa["ts"] - qb["ts"]) > skew:
                            continue
                        gross = (qb[sk] - qa[bk]) / qa[bk] * 100
                        net = gross - fees.get(a, 0.1) - fees.get(b, 0.1) - rebalance
                        if top is None or net > top[0]:
                            top = (net, gross, a, b)
                        if net > 0:
                            now_positive[(base, a, b)] = net
                if top is None:
                    continue
                comparisons += 1
                net, gross, a, b = top
                net_best.append(net)
                gross_best.append(gross)
                breakeven.append(max(0.0, (gross - rebalance) / 2))     # fee per leg at which this trade pays nothing
                if net > best["net_pct"]:
                    best = {"net_pct": round(net, 4), "gross_pct": round(gross, 4), "base": base, "buy": a,
                            "sell": b, "cycle": cid}
            for key, net in now_positive.items():
                positive += 1
                profit += usd * net / 100
                by_route[f"{key[0]} {key[1]}>{key[2]}"] = by_route.get(f"{key[0]} {key[1]}>{key[2]}", 0) + 1
                if prev_positive.get(key):
                    persistent += 1
                    profit_persistent += usd * net / 100
            prev_positive = {k: True for k in now_positive}
        if not net_best:
            continue
        gross_sorted = sorted(gross_best)
        per_size.append({
            "size_usd": usd, "comparisons": comparisons,
            "median_best_gross_pct": round(statistics.median(gross_best), 4),
            "p95_best_gross_pct": round(gross_sorted[int(len(gross_sorted) * 0.95) - 1], 4),
            "max_best_gross_pct": round(gross_sorted[-1], 4),
            "median_best_net_pct": round(statistics.median(net_best), 4),
            "moments_with_net_profit": positive, "of_which_persistent": persistent,
            "sum_net_profit_usd_if_all_taken": round(profit, 2),
            "sum_net_profit_usd_persistent_only": round(profit_persistent, 2),
            "median_breakeven_fee_per_leg_pct": round(statistics.median(breakeven), 4),
            "p95_breakeven_fee_per_leg_pct": round(sorted(breakeven)[int(len(breakeven) * 0.95) - 1], 4),
            "best_single": best,
            "routes_with_profit": dict(sorted(by_route.items(), key=lambda kv: -kv[1])[:8]),
        })
    with _market() as c:
        span = c.execute("SELECT MIN(ts), MAX(ts), COUNT(*) FROM quotes WHERE ts >= ?", (since,)).fetchone()
    venues_seen = sorted({v for cyc in data.values() for b in cyc.values() for v in b})
    return {"cycles": len(ids), "quotes": span[2], "hours": round((span[1] - span[0]) / 3600, 2),
            "from_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(span[0])),
            "to_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(span[1])),
            "venues": venues_seen, "fees_pct": fees, "rebalance_pct": rebalance, "sizes": per_size}


# ------------------------------------------------------------------------------------------- funding carry

def simulate_funding_carry(days: int = 730) -> dict:
    """Long spot, short the perpetual, collect funding: what did that pay on real history, after fees?

    Capital per 1 of notional = 1 (spot bought outright) + margin_fraction (collateral for the short). Positions
    are rolled every `hold_days`, paying four taker fees a round trip (two legs in, two out). Not modelled: the
    spot-perp price gap when entering and leaving, liquidation of the short in a violent rally, exchange failure,
    and the interest the idle collateral could earn. So this is the funding income only: an upper bound.
    """
    f = cfg("quant.funding")
    cap = 1 + float(f["margin_fraction"])
    trip = (2 * float(f["perp_taker_fee_pct"]) + 2 * float(f["spot_taker_fee_pct"])) / 100
    out = {"assumptions": {**f, "capital_per_notional": cap, "round_trip_fee_pct": round(trip * 100, 3)}, "series": []}
    for venue in ("binance", "bybit"):
        for base in f["symbols"]:
            try:
                hist = exchanges.funding_history(venue, base, days)
            except guard.Stopped:
                raise
            except Exception as e:  # noqa: BLE001
                out["series"].append({"venue": venue, "base": base, "error": str(e)[:120]})
                continue
            if len(hist) < 30:
                continue
            span_days = (hist[-1][0] - hist[0][0]) / 86_400_000
            total = sum(r for _, r in hist)
            trips = max(1.0, span_days / float(f["hold_days"]))
            net = total - trips * trip
            # the worst consecutive 30 days of funding, and how often a period paid the other way
            per_day = len(hist) / max(span_days, 1)
            window = max(1, int(per_day * 30))
            rates = [r for _, r in hist]
            run = sum(rates[:window])
            worst = run
            for i in range(window, len(rates)):
                run += rates[i] - rates[i - window]
                worst = min(worst, run)
            by_year: dict[str, float] = {}
            for t, r in hist:
                y = time.strftime("%Y", time.gmtime(t / 1000))
                by_year[y] = by_year.get(y, 0.0) + r
            out["series"].append({
                "venue": venue, "base": base, "periods": len(hist), "days": round(span_days),
                "gross_funding_pct_of_notional": round(total * 100, 2),
                "gross_annual_pct_of_notional": round(total * 100 * 365 / span_days, 2),
                "net_annual_pct_of_capital": round(net / cap * 100 * 365 / span_days, 2),      # rolled every hold_days
                "net_annual_pct_of_capital_if_held_throughout": round((total - trip) / cap * 100 * 365 / span_days, 2),
                "negative_periods_pct": round(100 * sum(1 for r in rates if r < 0) / len(rates), 1),
                "worst_30d_pct_of_notional": round(worst * 100, 2),
                "funding_pct_by_year": {y: round(v * 100, 2) for y, v in sorted(by_year.items())},
            })
    return out
