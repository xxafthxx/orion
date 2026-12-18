"""The money book. Actual and simulated amounts live in the same table and are never added together.

Recording an actual cost is refused when it would pass the experiment's approved budget or the month's ceiling.
This book records what happened; nothing in this package can pay, so a refusal here means "do not spend it".
"""
from __future__ import annotations

from . import audit, db, guard
from .settings import cfg

KINDS = {"revenue": 1, "refund": -1, "cost_one_time": -1, "cost_recurring": -1, "infrastructure": -1}
REALITY = ("actual", "simulated")


def record(business: str, kind: str, reality: str, amount_eur: float, memo: str, actor: str,
           experiment_id: int | None = None) -> int:
    guard.check()
    if kind not in KINDS or reality not in REALITY or amount_eur <= 0 or not memo.strip():
        raise ValueError("ledger entry needs a known kind, actual|simulated, a positive amount and a memo")
    if reality == "actual" and KINDS[kind] < 0 and kind != "refund":
        month = db.now()[:7]
        spent_month = db.one("SELECT COALESCE(SUM(amount_eur),0) s FROM ledger WHERE reality='actual' AND kind IN "
                             "('cost_one_time','cost_recurring','infrastructure') AND substr(ts,1,7)=?", month)["s"]
        ceiling = float(cfg("budget.monthly_total_eur", 0))
        why = ""
        if spent_month + amount_eur > ceiling:
            why = f"month ceiling {ceiling:.2f} EUR (spent {spent_month:.2f})"
        if experiment_id is not None:
            exp = db.one("SELECT budget_eur, status FROM experiments WHERE id=?", experiment_id)
            spent = db.one("SELECT COALESCE(SUM(amount_eur),0) s FROM ledger WHERE reality='actual' AND "
                           "experiment_id=? AND kind!='revenue'", experiment_id)["s"]
            if not exp or exp["status"] not in ("approved", "running"):
                why = "the experiment is not approved"
            elif spent + amount_eur > exp["budget_eur"]:
                why = f"experiment budget {exp['budget_eur']:.2f} EUR (spent {spent:.2f})"
        elif kind != "infrastructure":
            why = "an actual cost must belong to an approved experiment"
        if why:
            audit.log(actor, "refused_spend", business, amount_eur=amount_eur, kind=kind, reason=why, memo=memo)
            raise guard.Refused(f"Not recorded and not to be spent: {why}.")
    with db.conn() as c:
        rid = c.execute("INSERT INTO ledger (ts, business, experiment_id, kind, reality, amount_eur, memo, actor) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (db.now(), business, experiment_id, kind, reality, amount_eur, memo, actor)).lastrowid
    audit.log(actor, "ledger", business, id=rid, kind=kind, reality=reality, amount_eur=amount_eur)
    return rid


def summary() -> dict:
    """Per business and in total: revenue, costs by kind, net profit and cash flow, actual and simulated apart."""
    out: dict = {"actual": {}, "simulated": {}}
    for r in db.rows("SELECT business, reality, kind, SUM(amount_eur) s FROM ledger GROUP BY business, reality, kind"):
        b = out[r["reality"]].setdefault(r["business"], {"revenue": 0.0, "refund": 0.0, "cost_one_time": 0.0,
                                                          "cost_recurring": 0.0, "infrastructure": 0.0})
        b[r["kind"]] = round(r["s"], 2)
    for reality in REALITY:
        total = {"revenue": 0.0, "refund": 0.0, "cost_one_time": 0.0, "cost_recurring": 0.0, "infrastructure": 0.0}
        for b in out[reality].values():
            b["gross_revenue"] = b["revenue"]
            b["net_profit"] = round(b["revenue"] - b["refund"] - b["cost_one_time"] - b["cost_recurring"]
                                    - b["infrastructure"], 2)
            for k in total:
                total[k] += b[k]
        total["net_profit"] = round(total["revenue"] - total["refund"] - total["cost_one_time"]
                                    - total["cost_recurring"] - total["infrastructure"], 2)
        out[reality + "_total"] = {k: round(v, 2) for k, v in total.items()}
    out["cash_flow_actual"] = out["actual_total"]["net_profit"]      # money in minus money out, actual only
    month = db.now()[:7]
    out["month"] = {"month": month, "ceiling_eur": cfg("budget.monthly_total_eur", 0),
                    "spent_actual_eur": round(db.one(
                        "SELECT COALESCE(SUM(amount_eur),0) s FROM ledger WHERE reality='actual' AND kind IN "
                        "('cost_one_time','cost_recurring','infrastructure') AND substr(ts,1,7)=?", month)["s"], 2)}
    return out
