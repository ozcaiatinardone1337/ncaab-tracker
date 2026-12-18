"""The data half of the morning run. Claude writes and sends the email afterwards (see DAILY_RUN.md).

Steps, stopping at the first failure:
  1. fetch_data.py   schedule + DraftKings closing lines (free sources). If the schedule does not have
                     yesterday's games yet, wait and retry (up to WAIT_MIN minutes in total).
  2. odds_api.py     this morning's DraftKings lines + recent scores (The Odds API, 4 credits).
                     A failure here is not fatal: the email goes out without them and says so.
  3. build_sheet.py  build the workbook and data/teams.csv (then underperformers.py: data/underperformers.csv)
  4. verify_sheet.py independent recomputation of every column; must PASS or nothing is published
  5. save the snapshot, write data/status.json, commit and push to GitHub (the sheet pulls from there)
  6. facts.py        everything the email may say, into private/facts.json; also logs tonight's leans
                     to state/leans.csv (pushed afterwards) and grades yesterday's

Usage: python scripts/run_daily.py [YYYY-MM-DD] [--no-push] [--offline-odds]   (--offline-odds: reuse the last saved pull, for tests)
Last line printed is a JSON summary; exit code 0 = data published, 1 = stopped (see "error").
"""
import json, subprocess, sys, time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
PY = sys.executable
WAIT_MIN = 40
summary = {"steps": {}}


def run(name, args, fatal=True):
    r = subprocess.run([PY, *args], cwd=REPO, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    summary["steps"][name] = {"ok": r.returncode == 0, "tail": out.splitlines()[-3:] if out else []}
    if r.returncode != 0 and fatal:
        summary["error"] = f"{name} failed"
        finish(1)
    return r.returncode == 0, r.stdout


def finish(code):
    print(json.dumps(summary, indent=1))
    sys.exit(code)


def git(*a):
    return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    run_date = date.fromisoformat(args[0]) if args else datetime.now(ZoneInfo("America/New_York")).date()
    recap_date = run_date - timedelta(days=1)
    summary["run_date"] = str(run_date)

    deadline = time.time() + WAIT_MIN * 60
    while True:
        ok, out = run("fetch_data", ["scripts/fetch_data.py"])
        info = json.loads(out.strip().splitlines()[-1])
        summary["data"] = info
        if info["latest_final_date"] >= str(recap_date) or time.time() > deadline:
            break
        time.sleep(300)
    summary["espn_has_last_night"] = info["latest_final_date"] >= str(recap_date)

    ok, out = run("odds_api", ["scripts/odds_api.py"] + (["--offline"] if "--offline-odds" in sys.argv else []), fatal=False)
    summary["odds_api_ok"] = ok

    run("build", ["scripts/build_sheet.py", str(run_date)])
    run("csv", ["scripts/build_sheet.py", str(run_date), "--csv", "data"])
    run("verify", ["scripts/verify_sheet.py", str(run_date)])
    run("underperformers", ["scripts/underperformers.py"], fatal=False)   # extra tab; never blocks the email
    run("snapshot", ["scripts/build_sheet.py", str(run_date), "--save-snapshot"])
    (REPO / "data/status.json").write_text(json.dumps({
        "built_at_et": datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M"),
        "games_through": info["latest_final_date"], "verify": "PASS"}, indent=1))
    (REPO / "out/NCAAB_2026-27_Team_Tracker.xlsx").replace(REPO / "data/NCAAB_2026-27_Team_Tracker.xlsx") \
        if (REPO / "out/NCAAB_2026-27_Team_Tracker.xlsx").exists() else None

    if "--no-push" not in sys.argv:
        git("add", "data", "state")
        if git("diff", "--cached", "--quiet").returncode != 0:
            c = git("commit", "-m", f"Daily update {run_date}: games through {info['latest_final_date']}")
            if c.returncode != 0:
                summary["error"] = "git commit failed: " + c.stderr[-300:]
                finish(1)
        for i in range(4):
            p = git("push", "origin", "HEAD:claude/tracker-data")
            if p.returncode == 0:
                break
            time.sleep(2 ** (i + 1) * 2)
        else:
            summary["error"] = "git push failed: " + p.stderr[-300:]
            finish(1)
        summary["pushed_commit"] = git("rev-parse", "--short", "HEAD").stdout.strip()

    run("facts", ["scripts/facts.py", str(run_date)])
    summary["facts"] = json.loads((REPO / "private/facts.json").read_text())["meta"]
    # Save tonight's lean list (state/leans.csv, no odds in it) so tomorrow's email can grade it.
    # A failure here only loses that grading; it never blocks the email.
    if "--no-push" not in sys.argv:
        git("add", "state/leans.csv")
        if git("diff", "--cached", "--quiet").returncode != 0:
            git("commit", "-m", f"Lean log {run_date}")
            for i in range(4):
                if git("push", "origin", "HEAD:claude/tracker-data").returncode == 0:
                    break
                time.sleep(2 ** (i + 1) * 2)
            else:
                summary["warning"] = "lean log not pushed; tomorrow's email will not grade tonight's leans"
    finish(0)


if __name__ == "__main__":
    main()
