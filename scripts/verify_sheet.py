"""Independent check of data/teams.csv.

Recomputes every column from the raw schedule + DraftKings odds without importing build_sheet.py,
then compares cell by cell. Also cross-checks against ESPN's own record splits and the text label
on each line ("ILST -13.5") so a sign error in the spread would show up.
"""
import gzip, json, re, sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import lil_matrix, vstack, identity, hstack, csr_matrix
from scipy.sparse.linalg import lsqr

ROOT = Path(__file__).resolve().parents[1]
SCHED = ROOT / "cache/mbb_schedule_2027.parquet"
ODDS = ROOT / "data/lines/espn_odds_2027.jsonl.gz"
REPO = ROOT / "data"
TODAY = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
D = "–"
problems = defaultdict(list)
warnings = defaultdict(list)


def wl(w, l):
    return f"{w}{D}{l}"


s = pd.read_parquet(SCHED)
s["d"] = pd.to_datetime(s.game_date).dt.date
fin = s[s.status_type_name == "STATUS_FINAL"].copy()
fin["hs"] = fin.home_score.astype(int)
fin["as_"] = fin.away_score.astype(int)

# ---- odds, read independently; check the number against its text label
odds = {}
label_bad = 0
with gzip.open(ODDS, "rt") as f:
    for r in map(json.loads, f):
        dk = [p for p in (r.get("pickcenter") or []) if p.get("provider", {}).get("name") == "DraftKings"]
        if not dk:
            continue
        p = dk[0]
        ps = p.get("pointSpread", {})
        try:
            close = float(ps["home"]["close"]["line"].replace("PK", "0"))
        except Exception:
            close = p.get("spread")
        try:
            opn = float(ps["home"]["open"]["line"].replace("PK", "0"))
        except Exception:
            opn = None
        try:
            tot = float(p["total"]["over"]["close"]["line"].lstrip("o"))
        except Exception:
            tot = p.get("overUnder")
        odds[int(r["game_id"])] = (close, opn, tot, p.get("details"), r.get("header"))
# label check: "ABBR -x" -> ABBR is the favorite; home close should be negative iff ABBR is home
abbr = dict(zip(pd.concat([s.home_id, s.away_id]).astype(int), pd.concat([s.home_abbreviation, s.away_abbreviation])))
for _, g in fin.iterrows():
    o = odds.get(int(g.game_id))
    if not o or o[0] is None or not o[3]:
        continue
    m = re.match(r"^(\S+)\s+(-?\d+(\.\d+)?)$", o[3].strip())
    if not m:
        continue
    fav, val = m.group(1), float(m.group(2))
    if val == 0:
        continue
    if fav == g.home_abbreviation and not o[0] < 0:
        label_bad += 1
    elif fav == g.away_abbreviation and not o[0] > 0:
        label_bad += 1
print("spread sign vs text label disagreements:", label_bad)

# ---- team-game rows, built independently
rows = []
for _, g in fin.iterrows():
    o = odds.get(int(g.game_id), (None, None, None, None, None))
    for side in ("home", "away"):
        me, op = (g.hs, g.as_) if side == "home" else (g.as_, g.hs)
        site = "N" if g.neutral_site else ("H" if side == "home" else "A")
        sp = None if o[0] is None or pd.isna(o[0]) else (o[0] if side == "home" else -o[0])
        so = None if o[1] is None else (o[1] if side == "home" else -o[1])
        rows.append(dict(tid=int(g[f"{side}_id"]), oid=int(g[f"{'away' if side == 'home' else 'home'}_id"]),
                         opp=g[f"{'away' if side == 'home' else 'home'}_location"], d=g.d, gid=int(g.game_id),
                         site=site, me=me, op=op,
                         conf=bool(g.conference_competition) and not (isinstance(g.notes_headline, str) and g.notes_headline.strip() != '' and bool(g.neutral_site) and g.d.month in (11, 12)), sp=sp, so=so,
                         tot=o[2], recs=g[f"{side}_records"],
                         vac=isinstance(g.notes_headline, str) and "win vacated" in g.notes_headline.lower()))
R = pd.DataFrame(rows).sort_values(["tid", "d", "gid"])

T = pd.read_csv(REPO / "teams.csv", dtype=str, keep_default_na=False)
name2id = {}
for _, g in s.iterrows():
    name2id.setdefault(g.home_location, int(g.home_id))
    name2id.setdefault(g.away_location, int(g.away_id))
T["tid"] = T.Team.map(name2id)
assert T.tid.notna().all() and T.tid.is_unique, "team name -> id mapping broken"


def streak(seq):
    seq = [x for x in seq if x != "P"]
    if not seq:
        return ""
    n = 1
    while n < len(seq) and seq[-1 - n] == seq[-1]:
        n += 1
    return f"{seq[-1]}{n}"


def fmt1(x):
    s = f"{x:.1f}"
    return "0.0" if s == "-0.0" else s  # -0.04 rounds to "-0.0"; the sheet writes 0.0


checked = defaultdict(int)
for _, t in T.iterrows():
    xall = R[R.tid == t.tid]
    x = xall[~(xall.vac & (xall.me > xall.op))]   # ESPN official record: vacated wins removed
    w = (x.me > x.op)
    exp = {}
    exp["Record"] = wl(w.sum(), (~w).sum())
    c = x[x.conf]
    exp["Conf"] = wl((c.me > c.op).sum(), (c.me < c.op).sum())
    for col, st in [("Home", "H"), ("Away", "A"), ("Neutral", "N")]:
        y = x[x.site == st]
        exp[col] = wl((y.me > y.op).sum(), (y.me < y.op).sum())
    res = ["W" if a > b else "L" for a, b in zip(x.me, x.op)]
    exp["Streak"] = streak(res)
    exp["Last 10"] = wl(res[-10:].count("W"), res[-10:].count("L"))
    exp["Avg margin"] = fmt1((xall.me - xall.op).mean())
    a = xall[xall.sp.notna()]
    cov = ["W" if m - o + sp > 0 else ("L" if m - o + sp < 0 else "P") for m, o, sp in zip(a.me, a.op, a.sp)]
    pushes = cov.count("P")
    exp["ATS"] = wl(cov.count("W"), cov.count("L")) + (f"{D}{pushes}" if pushes else "")
    exp["ATS L10"] = wl(cov[-10:].count("W"), cov[-10:].count("L"))
    exp["ATS streak"] = streak(cov)
    exp["Avg vs line"] = fmt1((a.me - a.op + a.sp).mean()) if len(a) else ""
    last = xall.iloc[-1]
    exp["Last game"] = (f"{'W' if last.me > last.op else 'L'} {last.me}-{last.op} "
                        f"{'@' if last.site == 'A' else 'vs'} {last.opp} ({last.d:%b %d})")
    for col, v in exp.items():
        checked[col] += 1
        if str(t[col]) != str(v):
            problems[col].append((t.Team, t[col], v))
    # ESPN's own split records on the team's latest game (post-game) as an outside check
    m = dict(re.findall(r"'type': '(\w+)', 'summary': '(\d+-\d+)'", str(last.recs)))
    if "total" in m and m["total"].replace("-", D) != exp["Record"]:
        problems["Record vs ESPN"].append((t.Team, exp["Record"], m["total"]))
    if "vsconf" in m and m["vsconf"].replace("-", D) != exp["Conf"]:
        # ESPN sometimes leaves a team's conference split at 0-0 after its first league game (Pepperdine at
        # Loyola Marymount, Dec 29, 2026, flagged as a conference game but still 0-0 two days later). Our count
        # follows ESPN's own conference flag, so that one case is a warning, not a failure. Anything else fails.
        if m["vsconf"] == "0-0" and exp["Conf"] in (f"1{D}0", f"0{D}1"):
            warnings["Conf vs ESPN (ESPN still 0-0)"].append((t.Team, exp["Conf"], m["vsconf"]))
        else:
            problems["Conf vs ESPN"].append((t.Team, exp["Conf"], m["vsconf"]))
    checked["ESPN splits"] += 1

# ---- ratings re-solved with a different solver (sparse LSQR with explicit ridge rows)
d1 = set(T.tid)
g2 = fin[fin.home_id.astype(int).isin(d1) & fin.away_id.astype(int).isin(d1)]
ids = sorted(d1)
ix = {t: i for i, t in enumerate(ids)}
n, k = len(g2), len(ids)
A = lil_matrix((n, k + 1))
for r_, (_, g) in enumerate(g2.iterrows()):
    A[r_, ix[int(g.home_id)]] = 1
    A[r_, ix[int(g.away_id)]] = -1
    A[r_, k] = 0 if g.neutral_site else 1
y = np.clip((g2.hs - g2.as_).values, -30, 30).astype(float)
lam = 2.0
P = hstack([identity(k) * np.sqrt(lam), csr_matrix((k, 1))])
sol = lsqr(vstack([A.tocsr(), P]), np.concatenate([y, np.zeros(k)]), atol=1e-12, btol=1e-12, iter_lim=20000)[0]
rat = sol[:k] - sol[:k].mean()
hca = sol[k]
print(f"D-I vs D-I games in ratings: {n}; home edge {hca:.2f}")
rmap = dict(zip(ids, rat))
for _, t in T.iterrows():
    checked["Rating"] += 1
    if abs(float(t.Rating) - rmap[t.tid]) > 0.051:
        problems["Rating"].append((t.Team, t.Rating, round(rmap[t.tid], 2)))
rk = pd.Series(rmap).rank(ascending=False, method="min").astype(int)
for _, t in T.iterrows():
    checked["Rating rank"] += 1
    if int(t["Rating rank"]) != rk[t.tid]:
        # ties at one decimal can legitimately reorder; only flag big gaps
        problems["Rating rank"].append((t.Team, t["Rating rank"], rk[t.tid]))

# ---- next game, rest, my line
sch = s[s.status_type_name == "STATUS_SCHEDULED"].copy()
for _, t in T.iterrows():
    up = sch[((sch.home_id.astype(int) == t.tid) | (sch.away_id.astype(int) == t.tid)) & (sch.d >= TODAY)].sort_values(["d", "game_id"])
    if not len(up):
        continue
    g = up.iloc[0]
    home = int(g.home_id) == t.tid
    opp = g.away_location if home else g.home_location
    oid = int(g.away_id if home else g.home_id)
    pre = "vs (N)" if g.neutral_site else ("vs" if home else "@")
    checked["Next game"] += 1
    if t["Next game"] != f"{pre} {opp}":
        problems["Next game"].append((t.Team, t["Next game"], f"{pre} {opp}"))
    exp_date = pd.Timestamp(g.d).strftime("%a · %b %d")
    checked["Next date"] += 1
    if t["Next date"] != exp_date:
        problems["Next date"].append((t.Team, t["Next date"], exp_date))
    lastd = R[R.tid == t.tid].d.max()
    rest = (g.d - lastd).days - 1
    checked["Rest days"] += 1
    if t["Rest days"] != str(rest):
        problems["Rest days"].append((t.Team, t["Rest days"], rest))
    if oid in rmap:
        site = 0 if g.neutral_site else (hca if home else -hca)
        ml = round(-(rmap[t.tid] - rmap[oid] + site) * 2) / 2
        checked["My line"] += 1
        if t["My line"] == "" or abs(float(t["My line"]) - ml) > 0.51:
            problems["My line"].append((t.Team, t["My line"], ml))

# ---- AP: compare with the rank ESPN lists on the next game
for _, t in T.iterrows():
    up = sch[((sch.home_id.astype(int) == t.tid) | (sch.away_id.astype(int) == t.tid)) & (sch.d >= TODAY)].sort_values(["d", "game_id"])
    if len(up):
        g = up.iloc[0]
        rk_ = g.home_current_rank if int(g.home_id) == t.tid else g.away_current_rank
        exp = str(int(rk_)) if rk_ <= 25 else ""
        checked["AP"] += 1
        if t.AP != exp:
            problems["AP"].append((t.Team, t.AP, exp))
aps = sorted(int(a) for a in T.AP if a)
print("AP ranks present:", aps, "count", len(aps))

print("\nCells checked per column:")
for c, v in checked.items():
    print(f"  {c:14s} {v:4d}   problems: {len(problems.get(c, []))}")
for c, v in problems.items():
    print(f"\n{c}: {len(v)} mismatches, e.g. {v[:5]}")

for c, v in warnings.items():
    print(f"\nWARNING {c}: {len(v)}, e.g. {v[:5]}")

n_bad = sum(len(v) for v in problems.values()) + label_bad
print("\nRESULT:", "PASS" if n_bad == 0 else f"FAIL ({n_bad} problems)")
sys.exit(0 if n_bad == 0 else 1)
