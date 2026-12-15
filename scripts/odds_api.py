"""Pull DraftKings spreads/totals and recent final scores from The Odds API (free Starter plan).

The API key is never in this code: the cloud environment's network proxy adds the x-api-key
header to requests for api.the-odds-api.com.

The Odds API's terms forbid redistributing their raw data as downloadable files, and this repo is
public, so everything this script writes goes to private/ (git-ignored) and is used only in the
private email.

Cost: each call below costs 2 credits (2 markets / 1 region-equivalent; scores with daysFrom = 2).
Usage: python scripts/odds_api.py        -> private/odds_matched.json, private/scores_matched.json
"""
import difflib, json, re, sys, time
from pathlib import Path

import pandas as pd
import requests

REPO = Path(__file__).resolve().parents[1]
PRIV = REPO / "private"
API = "https://api.the-odds-api.com/v4/sports/basketball_ncaab"
SCHED = REPO / "cache/mbb_schedule_2027.parquet"

# names The Odds API writes differently from ESPN (school part only; mascots are compared too)
ALIAS = {
    "iupui": "iu indianapolis", "tenn-martin": "ut martin", "arkansas-little rock": "little rock",
    "loyola (chi)": "loyola chicago", "loyola (md)": "loyola maryland", "miss valley state": "mississippi valley state",
    "maryland-eastern shore": "maryland eastern shore", "n colorado": "northern colorado",
    "csu northridge": "cal state northridge", "ut-arlington": "ut arlington", "cal baptist": "california baptist",
    "st. thomas (mn)": "st. thomas-minnesota", "sam houston state": "sam houston", "mt. st. mary's": "mount st. mary's",
    "american": "american university", "seattle": "seattle u", "san josé state": "san jose state",
}


def norm(name: str) -> str:
    n = name.lower().replace("’", "'")
    n = re.sub(r"\bst$", "state", n)
    n = re.sub(r"\bst\b(?! \.)(?=\s+[a-z]+$)", "state", n)  # "Alcorn St Braves" -> "alcorn state braves"
    for k, v in ALIAS.items():
        if n.startswith(k + " "):
            n = v + n[len(k):]
    return re.sub(r"[^a-z0-9 ]", "", n)


def sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def call(path: str, params: dict):
    for i in range(4):
        r = requests.get(f"{API}/{path}", params=params, timeout=60, headers={"Accept-Encoding": "gzip"})
        if r.status_code == 200:
            return r.json(), {k: v for k, v in r.headers.items() if k.lower().startswith("x-requests")}
        if r.status_code in (401, 403, 429):
            raise RuntimeError(f"Odds API refused ({r.status_code}): {r.text[:200]}")
        time.sleep(5 * (i + 1))
    raise RuntimeError(f"Odds API failed: {path}")


def match(events, sched):
    """Attach each Odds API event to one ESPN game: tip within 4 hours and both names agree."""
    s = sched.copy()
    s["t"] = pd.to_datetime(s.date, utc=True)
    out, unmatched = [], []
    for e in events:
        t = pd.Timestamp(e["commence_time"])
        cand = s[(s.t - t).abs() <= pd.Timedelta(hours=4)]
        best = None
        for _, g in cand.iterrows():
            straight = min(sim(e["home_team"], g.home_display_name), sim(e["away_team"], g.away_display_name))
            swapped = min(sim(e["home_team"], g.away_display_name), sim(e["away_team"], g.home_display_name))
            sc, sw = max((straight, False), (swapped, True))
            if best is None or sc > best[0]:
                best = (sc, sw, g)
        if best and best[0] >= 0.6:
            out.append((e, best[2], best[1], round(best[0], 2)))
        else:
            unmatched.append(f'{e["away_team"]} @ {e["home_team"]} {e["commence_time"]}')
    return out, unmatched


def main():
    PRIV.mkdir(exist_ok=True)
    if "--offline" in sys.argv:          # re-run the matching on the last saved pulls (costs nothing)
        odds = json.loads((PRIV / "odds_raw.json").read_text())
        scores = json.loads((PRIV / "scores_raw.json").read_text())
        h2 = {}
    else:
        odds, h1 = call("odds/", {"bookmakers": "draftkings", "markets": "spreads,totals",
                                  "oddsFormat": "american", "dateFormat": "iso"})
        scores, h2 = call("scores/", {"daysFrom": 2, "dateFormat": "iso"})
        (PRIV / "odds_raw.json").write_text(json.dumps(odds))
        (PRIV / "scores_raw.json").write_text(json.dumps(scores))
    process(odds, scores, h2)


def process(odds, scores, h2):
    sched = pd.read_parquet(SCHED)

    rows = []
    m, um_o = match(odds, sched)
    for e, g, swapped, score in m:
        sp = tot = None
        for b in e["bookmakers"]:
            for mk in b["markets"]:
                if mk["key"] == "spreads":
                    pts = {o["name"]: o["point"] for o in mk["outcomes"]}
                    sp = pts.get(e["home_team"])
                if mk["key"] == "totals":
                    tot = mk["outcomes"][0]["point"]
        if sp is not None and swapped:
            sp = -sp                       # express from ESPN's home team's view
        rows.append({"game_id": int(g.game_id), "home": g.home_location, "away": g.away_location,
                     "dk_spread_home": sp, "dk_total": tot, "commence_time": e["commence_time"],
                     "match_score": score})
    (PRIV / "odds_matched.json").write_text(json.dumps(rows, indent=1))

    srows = []
    m2, um_s = match([e for e in scores if e.get("completed")], sched)
    for e, g, swapped, score in m2:
        sc = {x["name"]: int(x["score"]) for x in (e.get("scores") or [])}
        hs, as_ = sc.get(e["home_team"]), sc.get(e["away_team"])
        if swapped:
            hs, as_ = as_, hs
        srows.append({"game_id": int(g.game_id), "home": g.home_location, "away": g.away_location,
                      "home_score": hs, "away_score": as_, "commence_time": e["commence_time"], "match_score": score})
    (PRIV / "scores_matched.json").write_text(json.dumps(srows, indent=1))

    summary = {"pulled_at_utc": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M"),
               "odds_events": len(odds), "odds_matched": len(rows), "odds_unmatched": um_o,
               "scores_completed": sum(1 for e in scores if e.get("completed")), "scores_matched": len(srows),
               "scores_unmatched": um_s,
               "credits_remaining": h2.get("x-requests-remaining") or h2.get("X-Requests-Remaining")}
    (PRIV / "odds_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({"odds_events": len(odds), "odds_matched": len(rows), "odds_unmatched": um_o,
                      "scores_completed": sum(1 for e in scores if e.get("completed")),
                      "scores_matched": len(srows), "scores_unmatched": um_s,
                      "credits_remaining": h2.get("x-requests-remaining") or h2.get("X-Requests-Remaining")}))


if __name__ == "__main__":
    main()
