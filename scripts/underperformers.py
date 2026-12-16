"""'Underperformers vs. Current Ranking' tab: big-name teams that are not covering, split by whether
they are actually playing badly or are good teams priced even higher by the market.

Two ratings per team, same model and same games (D-I vs D-I games that have a DraftKings closing line):
  Results rating  margins (capped at 30), as in "my line"
  Market rating   the closing spreads themselves: what the lines assume each team is worth
Market premium = market rating - results rating, in points per game.

Teams listed: Power conferences (ACC, Big Ten, Big 12, SEC, Big East) plus any AP-ranked team, that have
covered under 50% or average 2+ points worse than the line.

Groups (fixed rules):
  Good, overpriced          results rank <= 50 and premium >= 4
  Good, fairly priced       results rank <= 50 and premium < 4   (losing ATS record most likely luck)
  Underperforming           results rank > 50 and premium >= 2.5 (priced on reputation)
  Mediocre, fairly priced   everything else

Usage: python scripts/underperformers.py   (reads data/teams.csv, writes data/underperformers.csv)
Run after build_sheet.py --csv data. Exits 1 if a sanity check fails (file left as it was).
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_sheet as b  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "data/underperformers.csv"
POWER = ["Atlantic Coast", "Big Ten", "Big 12", "Southeastern", "Big East"]
D = "–"


def fit(A, y, k, lam=2.0):
    P = np.eye(k + 1) * lam
    P[k, k] = 0
    s = np.linalg.solve(A.T @ A + P, A.T @ y)
    r = s[:k] - s[:k].mean()
    return r, s[k]


def market_and_results(G, L, d1):
    """Market-implied and results ratings from all final D-I vs D-I games with a closing line.
    Returns (table indexed by team id: mkt, res, prem, res_rank, mkt_rank, n_lined), info dict."""
    g = G.merge(L, on="game_id", how="left") if "spread_close" not in G.columns else G
    f = g[(g.status == "STATUS_FINAL") & g.home_id.isin(d1) & g.away_id.isin(d1) & g.spread_close.notna()]
    ids = sorted(d1)
    idx = {t: i for i, t in enumerate(ids)}
    k, n = len(ids), len(f)
    A = np.zeros((n, k + 1))
    A[np.arange(n), f.home_id.map(idx)] = 1
    A[np.arange(n), f.away_id.map(idx)] = -1
    A[:, k] = (~f.neutral).astype(float)
    mkt, hca_m = fit(A, -f.spread_close.values.astype(float), k)
    res, hca_r = fit(A, (f.home_score - f.away_score).clip(-30, 30).values.astype(float), k)
    fitted = A @ np.append(mkt, hca_m)
    mae = float(np.mean(np.abs(fitted + f.spread_close.values)))
    tab = pd.DataFrame({"mkt": mkt, "res": res}, index=ids)
    tab["prem"] = tab.mkt - tab.res
    tab["res_rank"] = tab.res.rank(ascending=False, method="min").astype(int)
    tab["mkt_rank"] = tab.mkt.rank(ascending=False, method="min").astype(int)
    tab["n_lined"] = pd.concat([f.home_id, f.away_id]).value_counts().reindex(ids).fillna(0).astype(int)
    return tab, {"n": n, "hca_m": hca_m, "hca_r": hca_r, "mae": mae}


def main():
    G, _ = b.load_games()
    L = b.load_lines()
    d1 = set(b.d1_teams(G).team_id)
    tab, info = market_and_results(G, L, d1)
    n, hca_m, hca_r, mae = info["n"], info["hca_m"], info["hca_r"], info["mae"]
    ids = list(tab.index)
    mkt, res = tab.mkt.values, tab.res.values

    # sanity checks: the market fit should reproduce the closing lines closely, and home court be sane
    problems = []
    if n < 500:
        problems.append(f"only {n} games with closing lines")
    if not (1.5 <= hca_m <= 8 and 1.5 <= hca_r <= 8):
        problems.append(f"home court out of range (market {hca_m:.1f}, results {hca_r:.1f})")
    if mae > 4:
        problems.append(f"market ratings miss the closing lines by {mae:.1f} pts on average")

    t = pd.read_csv(REPO / "data/teams.csv", dtype=str, keep_default_na=False)
    if len(t) != 365:
        problems.append(f"teams.csv has {len(t)} rows")
    if problems:
        print("SANITY CHECK FAILED:", "; ".join(problems))
        sys.exit(1)

    t["tid"] = t["ESPN team page"].str.extract(r"/id/(\d+)")[0].astype(int)
    m = pd.Series(mkt, index=ids)
    r = pd.Series(res, index=ids)
    t["mkt"] = t.tid.map(m)
    t["res"] = t.tid.map(r)
    t["Results rank"] = t.res.rank(ascending=False, method="min").astype(int)
    t["Market rank"] = t.mkt.rank(ascending=False, method="min").astype(int)
    t["Market premium (pts)"] = (t.mkt - t.res).round(1)
    ats = t.ATS.str.split(D, expand=True).replace("", "0").astype(int)
    games = ats[0] + ats[1]
    t["Cover %"] = (100 * ats[0] / games.where(games > 0)).round(0).astype("Int64")
    avg = pd.to_numeric(t["Avg vs line"], errors="coerce")
    big = t.Conference.isin(POWER) | (t.AP != "")
    under = (games > 0) & ((t["Cover %"] < 50) | (avg <= -2))
    u = t[big & under].copy()

    def group(x):
        if x["Results rank"] <= 50:
            return "Good, overpriced" if x["Market premium (pts)"] >= 4 else "Good, fairly priced (likely luck)"
        return "Underperforming (priced on reputation)" if x["Market premium (pts)"] >= 2.5 else "Mediocre, fairly priced"

    u["Group"] = u.apply(group, axis=1)
    order = {"Good, overpriced": 0, "Good, fairly priced (likely luck)": 1,
             "Underperforming (priced on reputation)": 2, "Mediocre, fairly priced": 3}
    u = u.assign(_o=u.Group.map(order)).sort_values(["_o", "Market premium (pts)"], ascending=[True, False])
    cols = ["Team", "Group", "Conference", "AP", "Record", "ATS", "Cover %", "Avg vs line", "ATS streak",
            "Results rank", "Market rank", "Market premium (pts)", "Next game", "Next date"]
    u[cols].to_csv(OUT.with_suffix(".tmp"), index=False)
    OUT.with_suffix(".tmp").replace(OUT)
    print(f"{len(u)} teams; {n} games; market ratings fit closing lines within {mae:.2f} pts on average; "
          f"home court market {hca_m:.1f}, results {hca_r:.1f}")
    print(u.Group.value_counts().to_string())


if __name__ == "__main__":
    main()
