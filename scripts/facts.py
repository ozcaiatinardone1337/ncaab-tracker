"""Compute every fact the morning email is allowed to use, into private/facts.json.

The email's prose is written from this file only, and scripts/check_email.py refuses an email
containing a number that is not in it. So: every number in the email is computed here, by code.

Sources: the freshly built data/teams.csv (verified), the ESPN schedule, the DraftKings closing lines
archive, and The Odds API pulls in private/ (this morning's DraftKings lines; recent final scores).

Usage: python scripts/facts.py YYYY-MM-DD   (the run date, Eastern time; recap covers the day before)
"""
import json, re, sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_sheet as B  # noqa: E402
import underperformers as U  # noqa: E402

REPO = B.REPO
PRIV = REPO / "private"
ET = ZoneInfo("America/New_York")
D = "–"



# The owner lives in Massachusetts, where betting on games of in-state colleges is not allowed, so list
# rows with one of these teams (either side) are shown as "can't bet" and do not take a top-3 spot.
# The signal is still logged and graded in state/leans.csv as usual.
MA_SCHOOLS = {"Boston College", "Boston University", "Harvard", "Holy Cross", "Massachusetts", "Merrimack",
              "Northeastern", "Stonehill", "UMass Lowell"}

def wl(w, l):
    return f"{int(w)}{D}{int(l)}"


def num(x, nd=1):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return None
    x = float(x)
    return int(x) if x == int(x) else round(x, nd)


def signed(x):
    """Spread as shown to a bettor: -7.5, +3, PK."""
    if x is None:
        return None
    return "PK" if x == 0 else f"{x:+g}"


def ap(x):
    return None if pd.isna(x) else int(x)


def name(team, rank):
    return f"No. {ap(rank)} {team}" if ap(rank) else team


def load_json(p, default):
    return json.loads(p.read_text()) if p.exists() else default


def main(run_date: date):
    recap_date = run_date - timedelta(days=1)
    g, conf_names = B.load_games()
    L = B.load_lines()
    g = g.merge(L, on="game_id", how="left")
    fin = g[g.status == "STATUS_FINAL"]
    d1 = B.d1_teams(g)
    d1set = set(d1.team_id)
    rat, hca = B.ratings(fin, d1set)
    # market premium (tested 2026-12-16): market-implied rating minus results rating, from closing lines
    prem_tab, _ = U.market_and_results(g, L, d1set)
    t = B.team_rows(g)
    T = pd.read_csv(REPO / "data/teams.csv", dtype=str, keep_default_na=False)
    T["tid"] = T["ESPN team page"].str.rstrip("/").str.split("/").str[-1].astype(int)
    T = T.set_index("tid")
    odds = {r["game_id"]: r for r in load_json(PRIV / "odds_matched.json", [])}
    scores = {r["game_id"]: r for r in load_json(PRIV / "scores_matched.json", [])}
    odds_summary = load_json(PRIV / "odds_summary.json", {})

    def team_ctx(tid):
        if tid not in T.index:
            return {"d1": False}
        r = T.loc[tid]
        ats = [int(x) for x in r.ATS.split(D)] if r.ATS else [0, 0]
        n = ats[0] + ats[1]
        return {"d1": True, "team": r.Team, "conference": r.Conference, "ap": int(r.AP) if r.AP else None,
                "record": r.Record, "conf_record": r.Conf, "streak": r.Streak, "last10": r["Last 10"],
                "rating": float(r.Rating), "rating_rank": int(r["Rating rank"]),
                "ats": r.ATS, "ats_games": n, "ats_cover_pct": round(100 * ats[0] / n) if n else None,
                "ats_l10": r["ATS L10"], "ats_streak": r["ATS streak"],
                "avg_vs_line": float(r["Avg vs line"]) if r["Avg vs line"] else None,
                "avg_margin": float(r["Avg margin"]) if r["Avg margin"] else None,
                "home": r.Home, "away": r.Away, "neutral": r.Neutral}

    # ------------------------------------------------------------ recap: games on recap_date
    y = g[(g.date == recap_date) & (g.home_id.isin(d1set) | g.away_id.isin(d1set))
          & ~g.status.isin(["STATUS_CANCELED", "STATUS_POSTPONED"])]
    recap, not_available = [], []
    for _, x in y.sort_values("tip_utc").iterrows():
        if x.status == "STATUS_FINAL":
            hs, as_, src = int(x.home_score), int(x.away_score), "ESPN"
        elif x.game_id in scores and scores[x.game_id]["home_score"] is not None:
            s = scores[x.game_id]
            hs, as_, src = s["home_score"], s["away_score"], "Odds API (ESPN not updated yet)"
        else:
            not_available.append(f"{x.away} at {x.home}")
            continue
        sp = x.spread_close if pd.notna(x.get("spread_close")) else None      # home view
        tot = x.total_close if pd.notna(x.get("total_close")) else None
        home_won = hs > as_
        w, l = (x.home, x.away) if home_won else (x.away, x.home)
        wr, lr = (x.home_rank, x.away_rank) if home_won else (x.away_rank, x.home_rank)
        G = {"game_id": int(x.game_id), "away": x.away, "home": x.home, "away_ap": ap(x.away_rank),
             "home_ap": ap(x.home_rank), "neutral": bool(x.neutral), "conference_game": bool(x.conf_game),
             "away_score": as_, "home_score": hs, "score_source": src,
             "winner": w, "loser": l, "final": f"{name(w, wr)} {max(hs, as_)}, {name(l, lr)} {min(hs, as_)}",
             "margin": abs(hs - as_), "line_home": signed(sp), "total_line": num(tot), "total_points": hs + as_}
        notes = []
        if sp is not None:
            fav, dog = (x.home, x.away) if sp < 0 else (x.away, x.home)
            G["favorite"] = None if sp == 0 else fav
            G["favorite_by"] = num(abs(sp))
            vs = (hs - as_) + sp                       # home team's result against the spread
            if vs == 0:
                G["ats_result"] = "push"
            else:
                cov = x.home if vs > 0 else x.away
                G["ats_result"] = f"{cov} covered by {num(abs(vs))}"
                G["covered_by"] = num(abs(vs))
                G["ats_winner"] = cov
            fav_won = (sp < 0 and home_won) or (sp > 0 and not home_won)
            if sp != 0 and not fav_won:
                G["upset"] = True
                notes.append(f"Upset: {dog} won outright as a {num(abs(sp))}-point underdog")
            if abs(vs) >= 15:
                notes.append(f"Big cover: {G['ats_winner']} beat the number by {num(abs(vs))}")
        if tot is not None:
            G["over_under"] = "push" if hs + as_ == tot else ("over" if hs + as_ > tot else "under")
            G["total_diff"] = num(abs(hs + as_ - tot))
        if ap(lr) and (not ap(wr) or ap(wr) > ap(lr)):
            notes.append(f"Ranked loss: No. {ap(lr)} {l} lost to {name(w, wr)}")
        for tid in (x.home_id, x.away_id):
            c = team_ctx(tid)
            if c.get("d1"):
                G[("home" if tid == x.home_id else "away") + "_now"] = {k: c[k] for k in (
                    "record", "streak", "ats", "ats_cover_pct", "ats_streak", "conf_record")}
        if src != "ESPN":
            notes.append("Records and ATS on the sheet do not include this game yet (ESPN data not updated)")
        G["notes"] = notes
        recap.append(G)

    # ------------------------------------------------------------ tonight: games on run_date
    tn = g[(g.date == run_date) & (g.status == "STATUS_SCHEDULED") & (g.home_id.isin(d1set) | g.away_id.isin(d1set))]
    tonight = []
    for _, x in tn.assign(tip=pd.to_datetime(tn.tip_utc, utc=True)).sort_values("tip").iterrows():
        tip = x.tip.tz_convert(ET)
        mine = None
        if x.home_id in rat.index and x.away_id in rat.index:
            mine = round(-(rat[x.home_id] - rat[x.away_id] + (0 if x.neutral else hca)) * 2) / 2
        o = odds.get(int(x.game_id), {})
        dk = o.get("dk_spread_home")
        G = {"game_id": int(x.game_id), "tip_et": tip.strftime("%-I:%M %p"), "away": x.away, "home": x.home,
             "away_ap": ap(x.away_rank), "home_ap": ap(x.home_rank), "neutral": bool(x.neutral),
             "conference_game": bool(x.conf_game),
             "dk_line_home": signed(dk), "dk_total": num(o.get("dk_total")),
             "my_line_home": signed(mine)}
        if dk is not None and mine is not None:
            G["my_line_minus_dk"] = num(mine - dk)
        notes, cold = [], []
        if dk is not None and mine is not None and abs(mine - dk) >= 4:
            side = x.home if mine < dk else x.away
            notes.append(f"My line ({signed(mine)} {x.home}) differs from DraftKings ({signed(dk)}) by "
                         f"{num(abs(mine - dk))} points, leaning {side}")
        for side, tid, oid in (("home", x.home_id, x.away_id), ("away", x.away_id, x.home_id)):
            c = team_ctx(tid)
            past = t[(t.team_id == tid) & (t.status == "STATUS_FINAL")]
            fut = t[(t.team_id == tid) & (t.status == "STATUS_SCHEDULED") & (t.date > run_date)].head(1)
            if c.get("d1"):
                tm = c["team"]
                site_tonight = "N" if x.neutral else ("H" if side == "home" else "A")
                # consecutive true road games, counting tonight
                streak_away = 0
                if site_tonight == "A":
                    streak_away = 1
                    for s_ in reversed(past.site.tolist()):
                        if s_ != "A":
                            break
                        streak_away += 1
                rest = (run_date - past.date.iloc[-1]).days - 1 if len(past) else None
                last = past.iloc[-1] if len(past) else None
                c.update({"rest_days": rest, "consecutive_road_games_incl_tonight": streak_away,
                          "games_last_7_days": int((past.date > run_date - timedelta(days=7)).sum())})
                if last is not None:
                    res = "W" if last.margin > 0 else "L"
                    c["last_game"] = (f"{res} {int(last.pts)}-{int(last.opp_pts)} "
                                      f"{'at' if last.site == 'A' else 'vs'} {last.opp} ({last.date:%b %-d})")
                    if pd.notna(last.spread):
                        c["last_game_line"] = signed(last.spread)
                        c["last_game_vs_line"] = num(last.vs_line)
                if len(fut):
                    f0 = fut.iloc[0]
                    c["next_game_after_tonight"] = (f"{'at' if f0.site == 'A' else 'vs'} "
                                                    f"{name(f0.opp, f0.opp_rank)} ({f0.date:%b %-d})")
                # notes, each a plain fact with its numbers
                if c["ats_games"] >= 8 and c["ats_cover_pct"] is not None and (c["ats_cover_pct"] >= 75 or c["ats_cover_pct"] <= 25):
                    notes.append(f"{tm} is {c['ats']} against the spread ({c['ats_cover_pct']}% covers)")
                if c["ats_streak"] and int(c["ats_streak"][1:]) >= 5:
                    notes.append(f"{tm} has {'covered' if c['ats_streak'][0] == 'W' else 'failed to cover'} "
                                 f"{c['ats_streak'][1:]} straight")
                if c["streak"] and int(c["streak"][1:]) >= 6:
                    notes.append(f"{tm} has {'won' if c['streak'][0] == 'W' else 'lost'} {c['streak'][1:]} straight")
                if streak_away >= 3:
                    notes.append(f"{tm} is playing its {streak_away}{'rd' if streak_away == 3 else 'th'} straight road game")
                if rest == 0:
                    notes.append(f"{tm} played yesterday (back-to-back)")
                if rest is not None and rest >= 7:
                    notes.append(f"{tm} has had {rest} days off")
                if last is not None and pd.notna(last.spread):
                    if last.margin < 0 and last.spread <= -10:
                        notes.append(f"{tm} lost its last game as a {num(-last.spread)}-point favorite")
                    if last.margin > 0 and last.spread >= 7:
                        notes.append(f"{tm} won its last game outright as a {num(last.spread)}-point underdog")
                if len(fut) and pd.notna(fut.opp_rank.iat[0]) and pd.isna(x.home_rank if side == 'away' else x.away_rank) \
                        and (fut.date.iat[0] - run_date).days <= 4:
                    notes.append(f"{tm} faces No. {ap(fut.opp_rank.iat[0])} {fut.opp.iat[0]} next "
                                 f"({fut.date.iat[0]:%b %-d}), a possible look-ahead spot")
                # weak lean (tested 2026-12-15): team has covered 30% or less of 8+ graded games
                w_ = int(c["ats"].split(D)[0]) if c["ats"] else 0
                if c["ats_games"] >= 8 and w_ / c["ats_games"] <= 0.30:
                    team_line = None if dk is None else (dk if side == "home" else -dk)
                    cold.append({"team": tm, "ats": c["ats"], "ats_cover_pct": c["ats_cover_pct"],
                                 "ats_streak": c["ats_streak"], "dk_line_team": signed(team_line),
                                 "opponent_also_cold": None})
            G[side + "_team"] = c
        if len(cold) == 2:
            for e in cold:
                e["opponent_also_cold"] = True
        G["cold_ats_lean"] = cold
        # premium lean: team whose market premium exceeds the opponent's by 6+ (both teams 8+ lined D-I games)
        G["premium_lean"] = None
        if x.home_id in prem_tab.index and x.away_id in prem_tab.index \
                and prem_tab.n_lined[x.home_id] >= 8 and prem_tab.n_lined[x.away_id] >= 8:
            edge = float(prem_tab.prem[x.home_id] - prem_tab.prem[x.away_id])
            if abs(edge) >= 6:
                side = "home" if edge > 0 else "away"
                tm = x.home if side == "home" else x.away
                team_line = None if dk is None else (dk if side == "home" else -dk)
                G["premium_lean"] = {
                    "team": tm, "premium_gap": num(abs(edge)),
                    "team_premium": num(prem_tab.prem[x.home_id if side == "home" else x.away_id]),
                    "opponent_premium": num(prem_tab.prem[x.away_id if side == "home" else x.home_id]),
                    "dk_line_team": signed(team_line),
                    "same_team_also_cold": any(e["team"] == tm for e in cold),
                    "opponent_is_cold": any(e["team"] != tm for e in cold)}
        # signals pointing to each side (for the email's lean table)
        sig = {x.home: [], x.away: []}
        for e in cold:
            sig[e["team"]].append("cold")
        if G["premium_lean"]:
            sig[G["premium_lean"]["team"]].append("premium")
        G["signals_by_team"] = {k: v for k, v in sig.items() if v}
        G["notes"] = notes
        tonight.append(G)

    # ------------------------------------------------------------ lean log: state/leans.csv (public; no odds stored)
    # Every team in the email's lean table, so the next morning's email can show how they did.
    LP = REPO / "state/leans.csv"
    cols = ["date", "game_id", "team", "signal", "premium_gap", "untested", "tier"]
    hist = pd.read_csv(LP, dtype={"date": str, "tier": str}, keep_default_na=False) if LP.exists() else pd.DataFrame(columns=cols)
    if "tier" not in hist:
        hist["tier"] = ""
    new, bet_list = [], []
    for G in tonight:
        for tm, kinds in G["signals_by_team"].items():
            dk = G["dk_line_home"]
            tl = None if not dk else (float(dk) if tm == G["home"] else -float(dk))
            p_ = G["premium_lean"] if G["premium_lean"] and G["premium_lean"]["team"] == tm else None
            # The bet list: premium gap 6+ only (the one signal that held up on held-out seasons), with a line,
            # and not a 15+ point favorite (untested). Full unit for underdogs and spreads within 5 (57%+ in
            # 2013-2020), half unit for 5-15 point favorites (60.2% but only 118 games).
            tier = ""
            if p_ and tl is not None and tl > -15:
                tier = "1 unit" if tl >= -5 else "1/2 unit"
                opp = G["away"] if tm == G["home"] else G["home"]
                ma = [x for x in (tm, opp) if x in MA_SCHOOLS]
                bet_list.append({"team": tm, "team_line": signed(tl), "size": tier, "premium_gap": p_["premium_gap"],
                                 "also_cold": "cold" in kinds, "tip_et": G["tip_et"], "opponent": opp,
                                 "game": f'{G["away"]} {"vs" if G["neutral"] else "at"} {G["home"]}',
                                 "can_bet": not ma, "cant_bet_reason": f"{ma[0]} is a Massachusetts school" if ma else ""})
            new.append({"date": str(run_date), "game_id": G["game_id"], "team": tm,
                        "signal": "Both" if len(kinds) >= 2 else ("Premium gap" if "premium" in kinds else "Cold"),
                        "premium_gap": p_["premium_gap"] if p_ else "", "untested": bool(tl is not None and tl <= -15),
                        "tier": tier})
    bet_list.sort(key=lambda b: (not b["can_bet"], b["size"] != "1 unit", -float(b["premium_gap"])))
    hist = pd.concat([hist[hist.date != str(run_date)], pd.DataFrame(new, columns=cols)], ignore_index=True)
    hist = hist.sort_values(["date", "game_id"], kind="stable")
    LP.parent.mkdir(exist_ok=True)
    hist.to_csv(LP, index=False)

    rec_by_id = {G["game_id"]: G for G in recap}
    gi = g.set_index("game_id")

    def grade(row):
        """Team's result against the DraftKings closing line: (final text, team line, vs line) or None."""
        gid = int(row.game_id)
        R = rec_by_id.get(gid)
        if R is not None:
            hs, as_, line = R["home_score"], R["away_score"], R.get("line_home")
            home, away, final = R["home"], R["away"], R["final"]
            line = float(line) if line else None
        elif gid in gi.index and gi.at[gid, "status"] == "STATUS_FINAL":
            x = gi.loc[gid]
            hs, as_, home, away = int(x.home_score), int(x.away_score), x.home, x.away
            line = float(x.spread_close) if pd.notna(x.get("spread_close")) else None
            final = f"{home} {hs}, {away} {as_}" if hs > as_ else f"{away} {as_}, {home} {hs}"
        else:
            return None
        is_home = row.team == home
        if line is None:
            return {"final": final, "team_line": None, "vs_line": None, "home": home, "away": away}
        tline = line if is_home else -line
        vs = ((hs - as_) if is_home else (as_ - hs)) + tline
        return {"final": final, "team_line": signed(tline), "vs_line": vs, "home": home, "away": away}

    lean_results = []
    tally = {"List": [0, 0, 0], "Premium gap": [0, 0, 0], "Cold": [0, 0, 0], "Untested": [0, 0, 0]}
    for _, row in hist[hist.date < str(run_date)].iterrows():
        r = grade(row)
        untested = str(row.untested) == "True"
        if r is not None and r["vs_line"] is not None:
            k = "Untested" if untested else ("Cold" if row.signal == "Cold" else "Premium gap")
            j = 0 if r["vs_line"] > 0 else (1 if r["vs_line"] < 0 else 2)
            tally[k][j] += 1
            if row.tier:
                tally["List"][j] += 1
        if row.date == str(recap_date):
            e = {"signal": row.signal, "untested": untested, "team": row.team, "tier": row.tier,
                 "premium_gap": None if pd.isna(row.premium_gap) or row.premium_gap == "" else num(float(row.premium_gap))}
            if r is None:
                e["result"] = "result not available yet"
            else:
                e.update({"game": f"{r['away']} at {r['home']}", "final": r["final"], "close_line_team": r["team_line"]})
                v = r["vs_line"]
                e["result"] = ("no closing line" if v is None else "push" if v == 0 else
                               f"covered by {num(abs(v))}" if v > 0 else f"missed by {num(abs(v))}")
                e["covered"] = None if v is None or v == 0 else bool(v > 0)
            lean_results.append(e)
    lean_record = {k: {"won": v[0], "lost": v[1], "push": v[2]} for k, v in tally.items()}
    lean_record["since"] = f"{date.fromisoformat(str(hist.date.min())):%b %-d}" if len(hist) else None
    listed = hist[hist.tier != ""]
    lean_record["list_since"] = f"{date.fromisoformat(str(listed.date.min())):%b %-d}" if len(listed) else None

    latest_final = fin.date.max()
    meta = {
        "run_date_et": str(run_date), "recap_date": str(recap_date), "recap_date_text": f"{recap_date:%A, %b %-d}",
        "today_text": f"{run_date:%A, %b %-d}",
        "espn_data_through": str(latest_final), "espn_has_recap_date": bool(latest_final >= recap_date),
        "recap_games": len(recap), "recap_results_not_available": not_available,
        "tonight_games": len(tonight), "tonight_games_with_dk_line": sum(1 for G in tonight if G["dk_line_home"]),
        "home_court_edge_in_my_ratings": round(hca, 1),
        "cold_ats_lean_games": sum(1 for G in tonight if G["cold_ats_lean"]),
        "premium_lean_games": sum(1 for G in tonight if G["premium_lean"]),
        "both_signals_games": sum(1 for G in tonight if G["premium_lean"] and G["premium_lean"]["same_team_also_cold"]),
        "games_with_2plus_signals_one_side": sum(1 for G in tonight if any(len(v) >= 2 for v in G["signals_by_team"].values())),
        "odds_api": odds_summary,
        "sheet_link": "https://docs.google.com/spreadsheets/d/12TI6YpZ0QIwGPht2ZiZjvkrVfVUv1OyzHHXMWcmv9xw/edit",
    }
    facts = {"meta": meta, "recap": recap, "tonight": tonight, "lean_results": lean_results, "lean_record": lean_record,
             "bet_list": bet_list}
    facts["meta"]["upsets"] = sum(1 for G in recap if G.get("upset"))
    facts["meta"]["recap_games_with_line"] = sum(1 for G in recap if G.get("line_home"))
    covers = [G for G in recap if G.get("covered_by") is not None]
    facts["meta"]["favorites_covered"] = sum(1 for G in covers if G.get("ats_winner") == G.get("favorite"))
    facts["meta"]["underdogs_covered"] = sum(1 for G in covers if G.get("favorite") and G.get("ats_winner") != G.get("favorite"))
    ous = [G.get("over_under") for G in recap if G.get("over_under")]
    facts["meta"]["overs"], facts["meta"]["unders"] = ous.count("over"), ous.count("under")
    PRIV.mkdir(exist_ok=True)
    (PRIV / "facts.json").write_text(json.dumps(facts, indent=1, default=str))
    print(json.dumps({k: v for k, v in meta.items() if k not in ("odds_api", "recap_results_not_available")}))
    if not_available:
        print("results not available yet:", len(not_available))


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else datetime.now(ET).date())
