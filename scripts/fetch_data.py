"""Download the free data the tracker is built from.

1. Schedule + scores: sportsdataverse ESPN schedule, mbb_schedule_2027.parquet (CC BY 4.0)
   -> cache/mbb_schedule_2027.parquet (re-downloaded every run, not committed).
2. DraftKings open/close lines: the ESPN game summaries archived by sportsdataverse/hoopR-mbb-raw
   (CC BY 4.0). For every finished game not yet in data/lines/espn_odds_2027.jsonl.gz we download
   mbb/json/raw/<game_id>.json at the archive's latest commit and keep only the odds-related parts,
   verbatim: pickcenter, header, gameInfo. A game whose file is not there yet is recorded with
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


def fetch_schedule():
    SCHED.parent.mkdir(exist_ok=True)
    r = get(SCHED_URL)
    if r.status_code != 200:
        raise RuntimeError("schedule download failed")
    tmp = SCHED.with_suffix(".tmp")
    tmp.write_bytes(r.content)
    pd.read_parquet(tmp)          # must parse before we replace the old copy
    tmp.replace(SCHED)
    return r.headers.get("Last-Modified", "")


def done_ids():
    if not LINES.exists():
        return set()
    with gzip.open(LINES, "rt") as f:
        return {r["game_id"] for r in map(json.loads, f) if not r.get("missing_file")}


def fetch_lines():
    s = pd.read_parquet(SCHED)
    final = sorted(int(g) for g in s.loc[s.status_type_name == "STATUS_FINAL", "game_id"].unique())
    have = done_ids()
    todo = [g for g in final if g not in have]
    sha = subprocess.run(["git", "ls-remote", "https://github.com/sportsdataverse/hoopR-mbb-raw", "refs/heads/main"],
                         capture_output=True, text=True, check=True).stdout.split()[0]

    def one(g):
        r = get(RAW.format(sha=sha, gid=g))
        rec = {"game_id": g, "season": 2027}
        if r.status_code == 200:
            j = r.json()
            rec.update({k: j.get(k) for k in KEEP})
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
    lm = fetch_schedule()
    s = pd.read_parquet(SCHED)
    fin = s[s.status_type_name == "STATUS_FINAL"]
    sha, n_todo, n_new, n_missing = fetch_lines()
    print(json.dumps({"schedule_last_modified": lm, "finals": int(len(fin)),
                      "latest_final_date": str(pd.to_datetime(fin.game_date).max().date()),
                      "lines_archive_commit": sha[:12], "line_files_tried": n_todo,
                      "line_files_added": n_new, "games_still_missing_line_file": n_missing}))
