"""CSV journal with cumulative statistics."""
import csv
import os
from datetime import date

import config as C

FIELDS = ("date status reason score cpm battle symbol strike type expiry lots qty entry_time entry_ask "
          "entry_source entry_depth exit_source exit_depth sl target capped locked peak_mtm peak_time worst_mtm exit_time exit_bid exit_reason gross_pnl charges net_pnl result mfe_pct mae_pct "
          "cum_pnl equity win_rate drawdown max_drawdown max_drawdown_pct").split()


class Journal:
    def __init__(self, path):
        self.path = path

    def rows(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def has(self, day):
        return any(r["date"] == day.isoformat() for r in self.rows())

    def add(self, row):
        rows = self.rows() + [{k: row.get(k, "") for k in FIELDS}]
        cum = peak = max_dd = max_pct = 0.0
        trades = wins = 0
        for r in rows:
            if r["status"] == "TRADE":
                pnl = float(r["net_pnl"])
                cum += pnl
                trades += 1
                wins += pnl > 0
            peak = max(peak, cum)
            dd = peak - cum
            max_dd = max(max_dd, dd)
            max_pct = max(max_pct, dd / (C.CAPITAL + peak) * 100)
            r.update(cum_pnl=round(cum, 2), equity=round(C.CAPITAL + cum, 2),
                     win_rate=round(wins / trades * 100, 1) if trades else 0.0,
                     drawdown=round(dd, 2), max_drawdown=round(max_dd, 2),
                     max_drawdown_pct=round(max_pct, 2))
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, self.path)
        return rows[-1]

    def equity(self):
        rows = self.rows()
        return float(rows[-1]["equity"]) if rows else C.CAPITAL

    def total_pnl(self):
        rows = self.rows()
        return float(rows[-1]["cum_pnl"]) if rows else 0.0

    def summary(self, since=None):
        rows = self.rows()
        if not rows:
            return "No journal entries yet."
        part = [r for r in rows if not since or date.fromisoformat(r["date"]) >= since]
        t = [float(r["net_pnl"]) for r in part if r["status"] == "TRADE"]
        gain, loss = sum(x for x in t if x > 0), -sum(x for x in t if x < 0)
        pf = f"{gain / loss:.2f}" if loss else "n/a (no losses yet)"
        every = [r for r in rows if r["status"] == "TRADE"]
        last = rows[-1]
        stopped = [float(r["peak_mtm"] or 0) for r in every if r["exit_reason"] == "SL HIT"]
        peaks = f"{len(stopped)}, avg peak MTM ₹{sum(stopped) / len(stopped):,.2f}" if stopped else "0"
        room = (f"Loss limit left: ₹{max(0, C.TOTAL_LOSS_LIMIT + float(last['cum_pnl'])):,.2f}\n"
                if C.TOTAL_LOSS_LIMIT else "")
        return (room + f"Sessions logged: {len(rows)}/{C.STUDY_SESSIONS}\n"
                f"Full SL hits: {peaks}\n"
                f"Period: {len(t)} trades, {sum(x > 0 for x in t)} wins, net ₹{sum(t):,.2f}, PF {pf}\n"
                f"Cumulative: {len(every)} trades, win rate {last['win_rate']}%\n"
                f"Cumulative P&L: ₹{float(last['cum_pnl']):,.2f}\n"
                f"Equity: ₹{float(last['equity']):,.2f}\n"
                f"Current drawdown: ₹{float(last['drawdown']):,.2f}\n"
                f"Max drawdown: ₹{float(last['max_drawdown']):,.2f} ({last['max_drawdown_pct']}%)")
