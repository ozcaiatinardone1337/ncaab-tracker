"""Download the free data the tracker is built from.

1. Schedule + scores: sportsdataverse ESPN schedule, mbb_schedule_2027.parquet (CC BY 4.0)
   -> cache/mbb_schedule_2027.parquet (re-downloaded every run, not committed).
   Backup: the same schedule as archived in sportsdataverse/hoopR-mbb-raw (CC BY 4.0), which is
   updated about 6:05am ET. Whichever copy has more finished games is used (the main one on a tie);
   for finished games the two have been identical. The backup lacks the game_date columns, which
   are derived from its UTC start time in Eastern time, as the main file does.
2. DraftKings open/close lines: the ESPN game summaries archived by sportsdataverse/hoopR-mbb-raw
   (CC BY 4.0). For every finished game not yet in data/lines/espn_odds_2027.jsonl.gz we download
   mbb/json/raw/<game_id>.json at the archive's latest commit and keep only the odds-related parts,
   verbatim: pickcenter, header, gameInfo, plus each team's shooting totals from the box score ("box":
   FG, 3P and FT made/attempted). A game whose file is not there yet is recorded with
   "missing_file": true and retried on the next run.

Usage: python scripts/fetch_data.py
Prints a one-line JSON summary as its last line.
"""
import gzip, json, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

REPO = Path(__file__).resolve().parents[1]
SCHED_URL = ("https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
             "espn_mens_college_basketball_schedules/mbb_schedule_2027.parquet")
SCHED = REPO / "cache/mbb_schedule_2027.parquet"
LINES = REPO / "data/lines/espn_odds_2027.jsonl.gz"
BACKUP_URL = "https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-raw/{sha}/mbb/schedules/parquet/mbb_schedule_2027.parquet"
RAW = "https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-raw/{sha}/mbb/json/raw/{gid}.json"
KEEP = ("pickcenter", "header", "gameInfo")


def get(url, tries=4, **kw):
    for i in range(tries):
        try:
            r = requests.get(url, timeout=60, **kw)
            if r.status_code in (200, 404):
                return r
        except requests.RequestException as e:
            err = e
        time.sleep(5 * (i + 1))
    raise RuntimeError(f"download failed: {url}")


def hoopr_sha():
    return subprocess.run(["git", "ls-remote", "https://github.com/sportsdataverse/hoopR-mbb-raw", "refs/heads/main"],
                          capture_output=True, text=True, check=True).stdout.split()[0]


def n_final(d):
    return int((d.status_type_name == "STATUS_FINAL").sum())


def fetch_schedule(sha):
    """Download main and backup schedules; keep the one with more finished games. Returns a note."""
    SCHED.parent.mkdir(exist_ok=True)
    main = backup = None
    lm = ""
    try:
        r = get(SCHED_URL)
        if r.status_code == 200:
            tmp = SCHED.with_suffix(".main.tmp")
            tmp.write_bytes(r.content)
            main = pd.read_parquet(tmp)
            lm = r.headers.get("Last-Modified", "")
    except Exception as e:
        print("main schedule failed:", e, file=sys.stderr)
    try:
        r = get(BACKUP_URL.format(sha=sha))
        if r.status_code == 200:
            tmp = SCHED.with_suffix(".backup.tmp")
            tmp.write_bytes(r.content)
            backup = pd.read_parquet(tmp)
            et = pd.to_datetime(backup["date"], utc=True).dt.tz_convert("America/New_York")
            backup["game_date"] = et.dt.date
            backup["game_date_time"] = et
            backup["game_id"] = backup["game_id"].astype("int32")
    except Exception as e:
        print("backup schedule failed:", e, file=sys.stderr)
    if main is None and backup is None:
        raise RuntimeError("schedule download failed (main and backup)")
    if backup is not None and (main is None or n_final(backup) > n_final(main)):
        backup.to_parquet(SCHED.with_suffix(".tmp"))
        used = "backup (hoopR-mbb-raw)"
    else:
        SCHED.with_suffix(".main.tmp").replace(SCHED.with_suffix(".tmp"))
        used = "main"
    pd.read_parquet(SCHED.with_suffix(".tmp"))      # must parse before we replace the old copy
    SCHED.with_suffix(".tmp").replace(SCHED)
    for t in (".main.tmp", ".backup.tmp"):
        SCHED.with_suffix(t).unlink(missing_ok=True)
    return {"schedule_source": used, "schedule_last_modified": lm,
            "finals_main": None if main is None else n_final(main),
            "finals_backup": None if backup is None else n_final(backup)}


def done_ids():
    """Games already fetched with lines AND team box-score shooting (older records lack 'box': refetch once)."""
    if not LINES.exists():
        return set()
    with gzip.open(LINES, "rt") as f:
        return {r["game_id"] for r in map(json.loads, f) if not r.get("missing_file") and "box" in r}


def team_box(j):
    """Shooting totals per team from the game's box score (empty list if the box score is missing)."""
    out = []
    for t in (j.get("boxscore") or {}).get("teams", []):
        s = {x.get("name"): x.get("displayValue") for x in t.get("statistics", [])}
        try:
            fgm, fga = map(int, s["fieldGoalsMade-fieldGoalsAttempted"].split("-"))
            tpm, tpa = map(int, s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-"))
            ftm, fta = map(int, s["freeThrowsMade-freeThrowsAttempted"].split("-"))
        except (KeyError, ValueError, AttributeError):
            return []
        out.append({"team_id": int(t["team"]["id"]), "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta})
    return out


def fetch_lines(sha):
    s = pd.read_parquet(SCHED)
    final = sorted(int(g) for g in s.loc[s.status_type_name == "STATUS_FINAL", "game_id"].unique())
    have = done_ids()
    todo = [g for g in final if g not in have]

    def one(g):
        r = get(RAW.format(sha=sha, gid=g))
        rec = {"game_id": g, "season": 2027}
        if r.status_code == 200:
            j = r.json()
            rec.update({k: j.get(k) for k in KEEP})
            rec["box"] = team_box(j)
        else:
            rec["missing_file"] = True
        return rec

    with ThreadPoolExecutor(8) as ex:
        recs = list(ex.map(one, todo))
    LINES.parent.mkdir(parents=True, exist_ok=True)
    # rewrite the file keeping one record per game (a found file beats an earlier "missing" record)
    best = {}
    if LINES.exists():
        with gzip.open(LINES, "rt") as f:
            for r in map(json.loads, f):
                if r["game_id"] not in best or not r.get("missing_file"):
                    best[r["game_id"]] = r
    for r in recs:
        if r["game_id"] not in best or not r.get("missing_file"):
            best[r["game_id"]] = r
    tmp = LINES.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as f:
        for g in sorted(best):
            f.write(json.dumps(best[g]) + "\n")
    tmp.replace(LINES)
    missing = sum(1 for r in best.values() if r.get("missing_file"))
    return sha, len(todo), sum(1 for r in recs if not r.get("missing_file")), missing


if __name__ == "__main__":
    sha = hoopr_sha()
    note = fetch_schedule(sha)
    s = pd.read_parquet(SCHED)
    fin = s[s.status_type_name == "STATUS_FINAL"]
    sha, n_todo, n_new, n_missing = fetch_lines(sha)
    print(json.dumps({**note, "finals": int(len(fin)),
                      "latest_final_date": str(pd.to_datetime(fin.game_date).max().date()),
                      "lines_archive_commit": sha[:12], "line_files_tried": n_todo,
                      "line_files_added": n_new, "games_still_missing_line_file": n_missing}))
