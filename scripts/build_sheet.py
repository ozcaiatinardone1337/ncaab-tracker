"""Build the 2026-27 D-I men's basketball tracking workbook.

Data: sportsdataverse ESPN schedule (mbb_schedule_2027.parquet, CC BY 4.0) and the DraftKings
open/close lines in hoopR-mbb-raw's ESPN game summaries (fetched by ncaab_spots/src/fetch_espn_odds.py).

Usage: python build_sheet.py  ->  out/NCAAB_2026-27_Team_Tracker.xlsx and out/snapshot.json
A previous snapshot.json, if present, drives the "Changed since last update" column.
"""
import gzip, json, sys
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SCHED = Path("/home/user/ncaab_spots/data/raw/schedules/mbb_schedule_2027.parquet")
ODDS = Path("/home/user/ncaab_spots/data/raw/espn_odds/2027.jsonl.gz")
OUT = HERE / "out"
COACHES = HERE / "coaches.csv"   # optional: team_id, coach, school_w, school_l, career_w, career_l
INJURY_URL = "https://www.rotowire.com/cbasketball/injury-report.php"
ESPN_TEAM = "https://www.espn.com/mens-college-basketball/team/_/id/{}"
HCA = None  # estimated from data


# ---------------------------------------------------------------- load
def load_games() -> pd.DataFrame:
    d = pd.read_parquet(SCHED)
    g = pd.DataFrame({
        "game_id": d.game_id.astype(int),
        "date": pd.to_datetime(d.game_date).dt.date,
        "status": d.status_type_name,
        "neutral": d.neutral_site.astype(bool),
        # ESPN flags any same-conference matchup, including early-season neutral-site events
        # (e.g. Players Era). Those don't count in the standings, so drop Nov-Dec games with an event name.
        "conf_game": (d.conference_competition.fillna(False).astype(bool)
                      & ~(d.notes_headline.fillna("").str.strip().ne("") & pd.to_datetime(d.game_date).dt.month.isin([11, 12]))),
        "season_type": d.season_type,
        "home_id": d.home_id.astype(int), "away_id": d.away_id.astype(int),
        "home": d.home_location, "away": d.away_location,
        "home_conf": d.home_conference_id, "away_conf": d.away_conference_id,
        "home_score": pd.to_numeric(d.home_score, errors="coerce"),
        "away_score": pd.to_numeric(d.away_score, errors="coerce"),
        "home_rank": d.home_current_rank.where(d.home_current_rank <= 25),
        "away_rank": d.away_current_rank.where(d.away_current_rank <= 25),
        "tip_utc": d.date,
    })
    conf_names = (d[d.conference_competition.fillna(False)].dropna(subset=["groups_name"])
                  .groupby("home_conference_id").groups_name.agg(lambda s: s.mode().iat[0]))
    conf_names = conf_names.rename(index=lambda i: i).replace({"Metro Conference": "Metro Atlantic Athletic (MAAC)"})
    conf_names = conf_names.str.replace(r" Conference$", "", regex=True)
    return g, conf_names


def load_lines() -> pd.DataFrame:
    rows = []
    with gzip.open(ODDS, "rt") as f:
        for r in map(json.loads, f):
            pc = [p for p in (r.get("pickcenter") or []) if p.get("provider", {}).get("name") == "DraftKings"]
            if not pc:
                continue
            p = pc[0]
            def num(x):
                try:
                    return float(str(x).lstrip("ou").replace("PK", "0"))
                except (TypeError, ValueError):
                    return np.nan
            ps, tot = p.get("pointSpread") or {}, p.get("total") or {}
            close_sp = num(ps.get("home", {}).get("close", {}).get("line"))
            if np.isnan(close_sp):
                close_sp = num(p.get("spread"))
            rows.append({
                "game_id": int(r["game_id"]),
                "spread_close": close_sp,                       # home team's view, negative = home favored
                "spread_open": num(ps.get("home", {}).get("open", {}).get("line")),
                "total_close": num(tot.get("over", {}).get("close", {}).get("line")) if tot else num(p.get("overUnder")),
                "total_open": num(tot.get("over", {}).get("open", {}).get("line")) if tot else np.nan,
                "espn_spread": num(p.get("spread")),
            })
    L = pd.DataFrame(rows)
    # Sanity: ESPN's top-level spread and the close line should agree; keep games where they do or one is missing
    bad = (L.espn_spread.notna() & L.spread_close.notna() & ((L.espn_spread - L.spread_close).abs() > 0.01))
    if bad.any():
        print(f"warning: {bad.sum()} games where ESPN spread != DraftKings close; using close", file=sys.stderr)
    return L


# ---------------------------------------------------------------- team-game rows
def team_rows(g: pd.DataFrame) -> pd.DataFrame:
    h = g.assign(team_id=g.home_id, opp_id=g.away_id, team=g.home, opp=g.away, team_conf=g.home_conf,
                 site=np.where(g.neutral, "N", "H"), pts=g.home_score, opp_pts=g.away_score,
                 rank=g.home_rank, opp_rank=g.away_rank, spread=g.spread_close, spread_open=g.spread_open)
    a = g.assign(team_id=g.away_id, opp_id=g.home_id, team=g.away, opp=g.home, team_conf=g.away_conf,
                 site=np.where(g.neutral, "N", "A"), pts=g.away_score, opp_pts=g.home_score,
                 rank=g.away_rank, opp_rank=g.home_rank, spread=-g.spread_close, spread_open=-g.spread_open)
    t = pd.concat([h, a], ignore_index=True)
    t["margin"] = t.pts - t.opp_pts
    t["vs_line"] = t.margin + t.spread
    t["total_pts"] = t.pts + t.opp_pts
    return t.sort_values(["team_id", "date", "game_id"]).reset_index(drop=True)


def d1_teams(g: pd.DataFrame) -> pd.DataFrame:
    live = g[g.status.isin(["STATUS_FINAL", "STATUS_SCHEDULED"])]
    rows = pd.concat([live[["home_id", "home", "home_conf"]].set_axis(["team_id", "team", "conf"], axis=1),
                      live[["away_id", "away", "away_conf"]].set_axis(["team_id", "team", "conf"], axis=1)])
    agg = rows.groupby("team_id").agg(team=("team", "first"), conf=("conf", "first"), games=("team", "size"))
    return agg[agg.conf.notna() & (agg.games >= 20)].reset_index()


# ---------------------------------------------------------------- rating
def ratings(fin: pd.DataFrame, d1: set) -> tuple[pd.Series, float]:
    """Least-squares margin rating, D-I vs D-I games: margin = r_home - r_away + hca*(not neutral).
    Light ridge (lambda=2 games' worth) keeps early-season ratings from running wild. Mean rating = 0."""
    x = fin[fin.home_id.isin(d1) & fin.away_id.isin(d1)]
    ids = sorted(d1)
    idx = {t: i for i, t in enumerate(ids)}
    n, k = len(x), len(ids)
    A = np.zeros((n, k + 1))
    A[np.arange(n), x.home_id.map(idx)] = 1
    A[np.arange(n), x.away_id.map(idx)] = -1
    A[:, k] = (~x.neutral).astype(float)
    y = (x.home_score - x.away_score).clip(-30, 30).values   # cap blowouts at 30
    lam = 2.0
    P = np.eye(k + 1) * lam
    P[k, k] = 0
    sol = np.linalg.solve(A.T @ A + P, A.T @ y)
    r = pd.Series(sol[:k], index=ids)
    return r - r.mean(), float(sol[k])


# ---------------------------------------------------------------- per-team metrics
def rec(w, l):
    return f"{int(w)}-{int(l)}"


def streak(results: list[str]) -> str:
    if not results:
        return ""
    last, n = results[-1], 0
    for r in reversed(results):
        if r != last:
            break
        n += 1
    return f"{last}{n}"


def build(today: date):
    g, conf_names = load_games()
    L = load_lines()
    g = g.merge(L, on="game_id", how="left")
    fin = g[g.status == "STATUS_FINAL"].copy()
    d1 = d1_teams(g)
    d1set = set(d1.team_id)
    rat, hca = ratings(fin, d1set)
    t = team_rows(g)
    tf = t[t.status == "STATUS_FINAL"]
    upcoming = t[(t.status == "STATUS_SCHEDULED") & (t.date >= today)]

    coaches = pd.read_csv(COACHES).set_index("team_id") if COACHES.exists() else pd.DataFrame()
    out = []
    for _, tm in d1.iterrows():
        tid = tm.team_id
        x = tf[tf.team_id == tid]
        wl = np.where(x.margin > 0, "W", "L").tolist()
        conf = x[x.conf_game]
        ats = x[x.spread.notna()]
        ats_res = np.where(ats.vs_line > 0, "W", np.where(ats.vs_line < 0, "L", "P")).tolist()
        tot = x[x.total_close.notna()]
        ou = np.where(tot.total_pts > tot.total_close, "O", np.where(tot.total_pts < tot.total_close, "U", "P"))
        nx = upcoming[upcoming.team_id == tid].head(1)
        # current AP rank: next game's listing if any, else last game
        rk_src = nx if len(nx) else x.tail(1)
        rank = rk_src["rank"].iat[0] if len(rk_src) else np.nan
        last = x.tail(1)
        row = {
            "team_id": tid, "Team": tm.team, "Conference": conf_names.get(tm.conf, ""),
            "AP": int(rank) if pd.notna(rank) else None,
            "Record": rec((x.margin > 0).sum(), (x.margin < 0).sum()),
            "Conf": rec((conf.margin > 0).sum(), (conf.margin < 0).sum()),
            "Home": rec(((x.site == "H") & (x.margin > 0)).sum(), ((x.site == "H") & (x.margin < 0)).sum()),
            "Away": rec(((x.site == "A") & (x.margin > 0)).sum(), ((x.site == "A") & (x.margin < 0)).sum()),
            "Neutral": rec(((x.site == "N") & (x.margin > 0)).sum(), ((x.site == "N") & (x.margin < 0)).sum()),
            "Streak": streak(wl),
            "Last 10": rec(wl[-10:].count("W"), wl[-10:].count("L")),
            "Avg margin": round(x.margin.mean(), 1) if len(x) else None,
            "Rating": round(rat.get(tid, np.nan), 1),
            "_rating_raw": rat.get(tid, np.nan),
            "ATS": f"{ats_res.count('W')}-{ats_res.count('L')}" + (f"-{ats_res.count('P')}" if ats_res.count('P') else ""),
            "ATS L10": f"{ats_res[-10:].count('W')}-{ats_res[-10:].count('L')}",
            "ATS streak": streak([r for r in ats_res if r != "P"]),
            "Avg vs line": round(ats.vs_line.mean(), 1) if len(ats) else None,
            "O/U": f"{(ou == 'O').sum()}-{(ou == 'U').sum()}" + (f"-{(ou == 'P').sum()}" if (ou == 'P').any() else ""),
        }
        if len(last):
            lr = last.iloc[0]
            res = "W" if lr.margin > 0 else "L"
            row["Last game"] = f"{res} {int(lr.pts)}-{int(lr.opp_pts)} {'vs' if lr.site != 'A' else '@'} {lr.opp} ({lr.date:%b %d})"
            if pd.notna(lr.spread):
                mv = (f"{lr.spread_open:+g} → {lr.spread:+g}" if pd.notna(lr.spread_open) else f"{lr.spread:+g}")
                row["Last line (open → close)"] = mv
        if len(nx):
            n0 = nx.iloc[0]
            prev_date = x.date.iloc[-1] if len(x) else None
            rest = (n0.date - prev_date).days - 1 if prev_date else None
            proj = None
            if n0.opp_id in rat.index and tid in rat.index:
                h = hca if n0.site == "H" else (-hca if n0.site == "A" else 0)
                proj = -(rat[tid] - rat[n0.opp_id] + h)    # spread from this team's view
            row.update({
                "Next game": f"{'vs' if n0.site == 'H' else ('@' if n0.site == 'A' else 'vs (N)')} {n0.opp}",
                "Next date": n0.date, "Rest days": rest,
                "My line": round(proj * 2) / 2 if proj is not None else None,
                "Spot flags": ", ".join(spot_flags(tid, n0, x, t, rat, proj)),
            })
        c = coaches.loc[tid] if tid in coaches.index else None
        row.update({
            "Coach": c["coach"] if c is not None else "",
            "Coach at school": rec(c.school_w, c.school_l) if c is not None and pd.notna(c.school_w) else "",
            "Coach career": rec(c.career_w, c.career_l) if c is not None and pd.notna(c.career_w) else "",
            "Injury report": INJURY_URL, "ESPN team page": ESPN_TEAM.format(tid),
        })
        out.append(row)
    T = pd.DataFrame(out)
    T["Rating rank"] = T._rating_raw.rank(ascending=False, method="min").astype("Int64")   # rank on unrounded rating
    up = upcoming_games(g, rat, hca, d1set, today, conf_names)
    return T, up, hca, fin.date.max(), len(d1)


def spot_flags(tid, n0, past, t, rat, proj):
    """Spot flags for the NEXT game, using our study's definitions (all pre-game information)."""
    f = []
    dates = past.date.tolist()
    if dates:
        rest = (n0.date - dates[-1]).days - 1
        if rest == 1:
            f.append("Short rest")
        if rest >= 6:
            f.append("Layoff 7+ days")
        if len(dates) >= 2 and (n0.date - dates[-2]).days <= 4:
            f.append("3 in 5 days")
        if n0.site == "A" and past.site.tail(2).tolist() == ["A", "A"]:
            f.append("3rd straight road game")
        lr = past.iloc[-1]
        if lr.margin >= 15 and pd.notna(lr.vs_line) and lr.vs_line >= 7:
            f.append("Letdown (blowout)")
        if lr.margin > 0 and pd.notna(lr.spread) and lr.spread >= 7:
            f.append("Letdown (upset win)")
        if lr.margin <= -15:
            f.append("Bounce-back")
    # trap game: projected favorite by 7+ (my line, since the real line isn't out yet) vs unranked,
    # with a ranked opponent in the previous or following game within 5 days
    if proj is not None and proj <= -7 and pd.isna(n0.opp_rank) and n0.season_type == 2:
        prev_big = len(past) and pd.notna(past.opp_rank.iloc[-1]) and (n0.date - past.date.iloc[-1]).days <= 5
        fut = t[(t.team_id == tid) & (t.date > n0.date) & (t.status == "STATUS_SCHEDULED")].head(1)
        next_big = len(fut) and pd.notna(fut.opp_rank.iat[0]) and (fut.date.iat[0] - n0.date).days <= 5
        if prev_big or next_big:
            f.append("Trap game (est.)")
    if n0.site == "H" and proj is not None and proj >= 3:
        f.append("Home underdog (est.)")
    if n0.site == "H" and proj is not None and proj <= -15:
        f.append("Big home fav (est.)")
    return f


def upcoming_games(g, rat, hca, d1set, today, conf_names, days=3):
    u = g[(g.status == "STATUS_SCHEDULED") & (g.date >= today) & (g.date < today + pd.Timedelta(days=days))]
    u = u[u.home_id.isin(d1set) | u.away_id.isin(d1set)].copy()
    def myline(r):
        if r.home_id in rat.index and r.away_id in rat.index:
            return round(-(rat[r.home_id] - rat[r.away_id] + (0 if r.neutral else hca)) * 2) / 2
        return None
    u["My line (home)"] = u.apply(myline, axis=1)
    tip = pd.to_datetime(u.tip_utc, utc=True).dt.tz_convert("America/New_York")
    u["_tip"] = tip
    u = u.sort_values("_tip")
    tip = u["_tip"]
    return pd.DataFrame({
        "Date": u.date, "Tip (ET)": tip.dt.strftime("%I:%M %p").str.lstrip("0"),
        "Away": u.away, "Away AP": u.away_rank.astype("Int64"),
        "Home": u.home, "Home AP": u.home_rank.astype("Int64"),
        "Neutral": np.where(u.neutral, "Yes", ""),
        "Conference game": np.where(u.conf_game, "Yes", ""),
        "My line (home)": u["My line (home)"],
    })


# ---------------------------------------------------------------- changes
def changes(T: pd.DataFrame, snap_path: Path) -> pd.Series:
    if not snap_path.exists():
        return pd.Series("First build: baseline", index=T.index)
    old = json.loads(snap_path.read_text())
    out = []
    for _, r in T.iterrows():
        o = old.get(str(r.team_id))
        if not o:
            out.append("")
            continue
        c = []
        if o["AP"] != r.AP:
            c.append(f"AP {o['AP'] or 'NR'} → {r.AP or 'NR'}")
        if o["Record"] != r.Record:
            c.append(f"{o['Record']} → {r.Record}")
        if o["Streak"][:1] != (r.Streak or "")[:1] and o["Streak"]:
            c.append(f"streak flipped to {r.Streak}")
        if o.get("Rating") is not None and abs(o["Rating"] - r.Rating) >= 2:
            c.append(f"rating {o['Rating']:+.1f} → {r.Rating:+.1f}")
        out.append("; ".join(c))
    return pd.Series(out, index=T.index)


# ---------------------------------------------------------------- workbook
COLS = ["Team", "Conference", "AP", "Record", "Conf", "Home", "Away", "Neutral", "Streak", "Last 10",
        "Avg margin", "Rating", "Rating rank", "ATS", "ATS L10", "ATS streak", "Avg vs line", "O/U",
        "Last game", "Last line (open → close)", "Next game", "Next date", "Rest days", "My line", "Spot flags",
        "Coach", "Coach at school", "Coach career", "Injury report", "ESPN team page", "Changed since last update"]

NOTES = [
    ("Column", "What it means"),
    ("AP", "AP Top 25 rank as ESPN lists it for the team's next (or last) game. Blank = unranked."),
    ("Record / Conf / Home / Away / Neutral", "Straight-up wins and losses, including games against non-D-I opponents."),
    ("Streak", "Current win (W) or loss (L) streak."),
    ("Avg margin", "Average points scored minus allowed, all games."),
    ("Rating", "My strength rating: points better than an average D-I team on a neutral floor, adjusted for opponents. Built from D-I vs D-I scores only, blowouts capped at 30. Early in the season it moves a lot."),
    ("ATS / ATS L10 / ATS streak", "Against-the-spread record using DraftKings closing lines (W-L-push). Games without a posted line are skipped."),
    ("Avg vs line", "Average points the team beat (+) or missed (-) the closing spread by. Same measure as the spots study."),
    ("O/U", "Overs-unders-pushes against the DraftKings closing total."),
    ("Last line (open → close)", "Last game's spread from this team's view, DraftKings open and close. Negative = favored."),
    ("My line", "My projected spread for the next game from the ratings (team's view, negative = favored). NOT a sportsbook line. Use it to spot where the market disagrees."),
    ("Rest days", "Full days off before the next game (1 = e.g. Thursday then Saturday)."),
    ("Spot flags", "Situations from the spots study that apply to the next game. Reminder: none of these beat the closing line by enough to bet at -110 on its own. '(est.)' flags use my line because the real line isn't posted yet."),
    ("Coach columns", "Not filled yet: the free data has no coaching records. See the chat for how to fill them."),
    ("Injury report", "Link to a league-wide college basketball injury page. College teams are not required to publish injury reports, so coverage is incomplete, especially outside the major conferences."),
    ("Changed since last update", "What moved since the previous build: rank, record, streak direction, rating swings of 2+ points."),
    ("", ""),
    ("Sources", "Schedules and scores: sportsdataverse ESPN data (CC BY 4.0). Lines: DraftKings via ESPN game summaries archived by hoopR-mbb-raw (CC BY 4.0)."),
]


def write_xlsx(T, up, path, asof, hca, n_d1):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.formatting.rule import CellIsRule, FormulaRule

    wb = Workbook()
    ws = wb.active
    ws.title = "Teams"
    hdr_fill, hdr_font = PatternFill("solid", fgColor="1F3A5F"), Font(bold=True, color="FFFFFF")
    ws.append(COLS)
    for c in ws[1]:
        c.fill, c.font = hdr_fill, hdr_font
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[1].height = 32
    T = T.sort_values("Rating", ascending=False)
    for _, r in T.iterrows():
        ws.append([None if (isinstance(v, float) and np.isnan(v)) else v for v in (r.get(c) for c in COLS)])
    n = ws.max_row
    link_font = Font(color="0563C1", underline="single")
    for col, label in [("Injury report", "Injury report"), ("ESPN team page", "ESPN page")]:
        j = COLS.index(col) + 1
        for i in range(2, n + 1):
            cell = ws.cell(i, j)
            if cell.value:
                cell.value, cell.font = f'=HYPERLINK("{cell.value}","{label}")', link_font
    widths = {"Team": 22, "Conference": 24, "Last game": 34, "Last line (open → close)": 16, "Next game": 26,
              "Spot flags": 34, "Coach": 18, "Changed since last update": 34, "Next date": 11}
    for j, c in enumerate(COLS, 1):
        ws.column_dimensions[get_column_letter(j)].width = widths.get(c, 10)
    for i in range(2, n + 1):
        ws.cell(i, COLS.index("Next date") + 1).number_format = "mmm d"
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLS))}{n}"
    green, red = PatternFill("solid", fgColor="D9F2D9"), PatternFill("solid", fgColor="F8D7D7")
    for col in ["Streak", "ATS streak"]:
        L = get_column_letter(COLS.index(col) + 1)
        rng = f"{L}2:{L}{n}"
        ws.conditional_formatting.add(rng, FormulaRule(formula=[f'LEFT({L}2,1)="W"'], fill=green))
        ws.conditional_formatting.add(rng, FormulaRule(formula=[f'LEFT({L}2,1)="L"'], fill=red))
    for col in ["Avg margin", "Rating", "Avg vs line"]:
        L = get_column_letter(COLS.index(col) + 1)
        ws.conditional_formatting.add(f"{L}2:{L}{n}", CellIsRule(operator="greaterThan", formula=["0"], font=Font(color="1E7B34")))
        ws.conditional_formatting.add(f"{L}2:{L}{n}", CellIsRule(operator="lessThan", formula=["0"], font=Font(color="B42318")))

    ws2 = wb.create_sheet("Next 3 days")
    ws2.append(list(up.columns))
    for c in ws2[1]:
        c.fill, c.font = hdr_fill, hdr_font
    for row in up.itertuples(index=False):
        ws2.append([None if (v is pd.NA or (isinstance(v, float) and np.isnan(v))) else v for v in row])
    for j, w in enumerate([11, 10, 24, 8, 24, 8, 9, 15, 14], 1):
        ws2.column_dimensions[get_column_letter(j)].width = w
    for i in range(2, ws2.max_row + 1):
        ws2.cell(i, 1).number_format = "ddd mmm d"
    ws2.freeze_panes = "A2"
    ws2.auto_filter.ref = f"A1:I{ws2.max_row}"

    ws3 = wb.create_sheet("Read me")
    ws3.append([f"Updated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Games through {asof:%b %d, %Y}. {n_d1} Division I teams. Home-court edge in my ratings: {hca:.1f} pts."])
    ws3["A1"].font = Font(bold=True)
    ws3.append([])
    for a, b in NOTES:
        ws3.append([a, b])
    ws3["A3"].font = ws3["B3"].font = Font(bold=True)
    ws3.column_dimensions["A"].width = 34
    ws3.column_dimensions["B"].width = 120
    for row in ws3.iter_rows(min_row=3):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(path)


def main():
    today = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
    OUT.mkdir(exist_ok=True)
    T, up, hca, asof, n_d1 = build(today)
    snap = OUT / "snapshot.json"
    T["Changed since last update"] = changes(T, snap)
    path = OUT / "NCAAB_2026-27_Team_Tracker.xlsx"
    write_xlsx(T, up, path, asof, hca, n_d1)
    snap.write_text(json.dumps({str(r.team_id): {"AP": r.AP, "Record": r.Record, "Streak": r.Streak or "",
                                                 "Rating": r.Rating} for _, r in T.iterrows()}, default=str))
    print(path, len(T), "teams; games through", asof, "; hca", round(hca, 2), "; upcoming rows", len(up))


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------- CSV for Google Sheets (IMPORTDATA)
RECORD_COLS = ["Record", "Conf", "Home", "Away", "Neutral", "Last 10", "ATS", "ATS L10", "O/U"]


def write_csvs(xlsx_path: Path, out_dir: Path) -> None:
    """Google Sheets turns '9-1' into a date (Sept 1), so W-L columns use an en dash (9–1)."""
    import openpyxl
    T = pd.read_excel(xlsx_path, sheet_name="Teams")
    ws = openpyxl.load_workbook(xlsx_path)["Teams"]
    hdr = [c.value for c in ws[1]]
    for col in ["Injury report", "ESPN team page"]:
        j = hdr.index(col) + 1
        T[col] = [str(ws.cell(i, j).value or "").split('"')[1] if ws.cell(i, j).value else ""
                  for i in range(2, ws.max_row + 1)]
    for c in RECORD_COLS:
        T[c] = T[c].astype(str).str.replace("-", "–", regex=False).replace("nan", "")
    # dates and times as plain text Google won't convert (it shows dates as day numbers)
    nd = pd.to_datetime(T["Next date"])
    T["Next date"] = nd.dt.strftime("%a \u00b7 %b %d").where(nd.notna(), "")
    for c in ["AP", "Rest days", "Rating rank"]:
        T[c] = T[c].astype("Int64")
    T.to_csv(out_dir / "teams.csv", index=False)
    U = pd.read_excel(xlsx_path, sheet_name="Next 3 days")
    U["Date"] = pd.to_datetime(U.Date).dt.strftime("%a \u00b7 %b %d")
    U["Tip (ET)"] = U["Tip (ET)"].astype(str) + " ET"
    for c in ["Away AP", "Home AP"]:
        U[c] = U[c].astype("Int64")
    U.to_csv(out_dir / "next_3_days.csv", index=False)


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[2] == "--csv":
    write_csvs(OUT / "NCAAB_2026-27_Team_Tracker.xlsx", Path(sys.argv[3]))
