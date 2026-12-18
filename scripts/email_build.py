"""Assemble and check the morning email.

    python scripts/email_build.py check     # check private/narrative.html against private/facts.json
    python scripts/email_build.py build     # check, then write private/email.html (narrative + tables)

The narrative (written by Claude) must only use numbers that appear in private/facts.json.
The check pulls every number out of the narrative's text and fails, listing the offenders, if any
is not found among the facts. Scores ("76-73") must match a real final; records ("10-1") must
match a record in the facts. The results and slate tables are generated here from the facts,
not written by hand.
"""
import html, json, re, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PRIV = REPO / "private"
D = "–"
ALLOW = {"25"}          # "Top 25"


def facts_tokens(facts):
    text = json.dumps(facts, ensure_ascii=False)
    games = facts.get("games", facts.get("recap", []) + facts.get("tonight", []))
    nums = set()
    for m in re.finditer(r"\d+(?:\.\d+)?", text):
        v = m.group(0)
        nums.add(v)
        if "." in v and v.endswith(".0"):
            nums.add(v[:-2])
    pairs = set(m.group(0).replace("-", D) for m in re.finditer(r"\d+[-–]\d+", text))
    for G in games:
        if "home_score" in G:
            a, b = G["home_score"], G["away_score"]
            pairs.update({f"{a}{D}{b}", f"{b}{D}{a}"})
    times = {G["tip_et"] for G in games if "tip_et" in G}
    return nums, pairs, times


def check_tokens(text, nums, pairs, times):
    bad = []
    for m in re.finditer(r"\d{1,2}:\d{2}\s*[AP]M", text):
        if re.sub(r"\s+", " ", m.group(0)) not in times:
            bad.append(m.group(0))
    text = re.sub(r"\d{1,2}:\d{2}\s*[AP]M", " ", text)
    for m in re.finditer(r"\d+\s*[-\u2013]\s*\d+", text):
        tok = re.sub(r"\s", "", m.group(0)).replace("-", D)
        if tok not in pairs:
            bad.append(m.group(0))
    text = re.sub(r"\d+\s*[-\u2013]\s*\d+", " ", text)
    for m in re.finditer(r"\d+(?:\.\d+)?", text):
        if m.group(0) not in nums and m.group(0) not in ALLOW:
            bad.append(m.group(0))
    return bad


def check(narrative_html, facts):
    """Sentence by sentence: every number must come from a game whose team is named in that
    sentence (or from the day's summary counts when no team is named)."""
    games = facts["recap"] + facts["tonight"]
    text = html.unescape(re.sub(r"<[^>]+>", " . ", narrative_html))
    text = re.sub(r"\bNo\.\s", "No ", text)
    bad = []
    for sent in re.split(r"(?<=[.!?;])\s+", text):
        if not re.search(r"\d", sent):
            continue
        hit = [G for G in games if any(re.search(r"\b" + re.escape(G[k]) + r"\b", sent) for k in ("home", "away"))]
        scope = {"meta": facts["meta"], "games": hit}
        if hit:   # a sentence may also cite the day's totals
            scope["summary"] = {k: v for k, v in facts["meta"].items() if isinstance(v, (int, float))}
        tok = facts_tokens(scope)
        for b in check_tokens(sent, *tok):
            bad.append(f"{b}  <- in: {sent.strip()[:110]}")
    return bad


def esc(x):
    return html.escape("" if x is None else str(x))


BIG_FAV = 15   # leans on favorites this big are shown last and labeled Untested


def tables(facts):
    td, th = "", ""     # styled by the <style> block in main()
    out = []
    LR = facts.get("lean_results") or []
    if LR:
        # Kept apart from the full results so it is obvious which games came from the lean table.
        out.append('<div style="background:#fff8e1;border:1px solid #e0c46c;padding:8px 12px;margin:8px 0">')
        out.append(f'<h3 style="font-family:Arial,sans-serif;margin:4px 0">How yesterday\'s weak leans did '
                   f'({esc(facts["meta"]["recap_date_text"])})</h3>')
        out.append('<table class="r">')
        out.append("<tr><th>Signal</th><th>Team the signal favored</th><th>Game</th><th>Final</th>"
                   "<th>Closing line (team)</th><th>Result</th></tr>")
        for e in LR:
            lab = esc(e["signal"]) + (f' {esc(e["premium_gap"])}' if e.get("premium_gap") else "")
            if e["untested"]:
                lab += "<br><b>Untested</b> (favored by 15+)"
            res = esc(e["result"])
            if e.get("covered") is True:
                res = f'<b style="color:#1b7a1b">{res}</b>'
            elif e.get("covered") is False:
                res = f'<b style="color:#b3261e">{res}</b>'
            out.append(f'<tr><td>{lab}</td><td><b>{esc(e["team"])}</b></td><td>{esc(e.get("game", ""))}</td>'
                       f'<td>{esc(e.get("final", ""))}</td><td>{esc(e.get("close_line_team") or "")}</td><td>{res}</td></tr>')
        out.append("</table>")
        rec = facts.get("lean_record") or {}
        parts = []
        for k in ("Premium gap", "Cold", "Untested"):
            v = rec.get(k)
            if v and (v["won"] or v["lost"] or v["push"]):
                parts.append(f'{k} {v["won"]}{D}{v["lost"]}' + (f'{D}{v["push"]}' if v["push"] else ""))
        if parts:
            out.append('<p style="font-size:12px;color:#555;margin:6px 0">Leans against the closing line since '
                       f'{esc(rec.get("since", ""))}: ' + esc(", ".join(parts)) +
                       ". Premium gap includes Both; Untested = favored by 15+. Graded at the DraftKings close, "
                       "not the morning line. A few weeks of results is far too few to judge a signal.</p>")
        out.append("</div>")
    R = facts["recap"]
    if R:
        out.append(f'<h3 style="font-family:Arial,sans-serif">All results, {esc(facts["meta"]["recap_date_text"])}</h3>')
        out.append('<table class="r">')
        out.append(f"<tr><th>Final</th><th>Line (home)</th><th>ATS</th><th>Total</th></tr>")
        for G in R:
            line = f'{esc(G["home"])} {esc(G["line_home"])}' if G.get("line_home") else "no line"
            tot = f'{esc(G.get("over_under", "")).capitalize()} {esc(G["total_line"])} ({G["total_points"]})' if G.get("total_line") else ""
            ats = esc(G.get("ats_result", "")) if G.get("line_home") else ""
            fin = esc(G["final"]) + (" *" if G["score_source"] != "ESPN" else "")
            out.append(f"<tr><td>{fin}</td><td>{line}</td><td>{ats}</td><td>{tot}</td></tr>")
        out.append("</table>")
        if any(G["score_source"] != "ESPN" for G in R):
            out.append('<p style="font-size:12px;color:#666">* Score from The Odds API; ESPN data not updated yet, so the sheet does not include this game.</p>')
    if facts["meta"]["recap_results_not_available"]:
        out.append('<p style="font-size:12px;color:#666">No result available yet for: '
                   + esc(", ".join(facts["meta"]["recap_results_not_available"])) + ".</p>")
    S = facts["tonight"]
    rows = []   # (n signals, G, team, [reasons])
    for G in S:
        cold = {e["team"]: e for e in G.get("cold_ats_lean", [])}
        p = G.get("premium_lean")
        for tm, kinds in (G.get("signals_by_team") or {}).items():
            why = []
            if "cold" in kinds:
                c = cold[tm]
                why.append(f'Covering 30% or less ({esc(c["ats"])}, streak {esc(c["ats_streak"] or "-")})')
            if "premium" in kinds:
                why.append(f'Market premium gap {esc(p["premium_gap"])} pts')
            line = G["dk_line_home"]
            team_line = "no line"
            if line:
                v = float(line)
                v = v if tm == G["home"] else -v
                team_line = f"{v:+g}"
            untested = team_line != "no line" and float(team_line) <= -BIG_FAV   # 18 such cases in 2013-2020
            rows.append((len(kinds), G, tm, why, team_line, untested))
    if rows:
        # Premium-gap rows first (largest gap first), then cold-only rows. No stars: in 2013-2020 the two signals
        # overlapped (cold is mostly the premium in disguise) and games where both agreed did not do better.
        def gap(G, tm):
            p = G.get("premium_lean")
            return float(p["premium_gap"]) if p and p["team"] == tm else 0.0
        rows.sort(key=lambda r: (r[5], -gap(r[1], r[2]), r[1]["tip_et"]))   # untested rows last
        out.append('<h3 style="font-family:Arial,sans-serif">Weak leans tonight</h3>')
        out.append('<p style="font-size:13px">Sorted by the market premium gap, the stronger signal. '
                   "<b>Both</b> = the cold and premium signals point to the same team. "
                   "<b>Untested</b> rows (team favored by 15+) are at the bottom: not ideal for this model.</p>")
        out.append('<table class="r">')
        out.append("<tr><th>Signal</th><th>Tip (ET)</th><th>Game</th><th>Team the signal favors</th>"
                   "<th>Why</th><th>DraftKings (team)</th></tr>")
        for n_sig, G, tm, why, team_line, untested in rows:
            game = f'{esc(G["away"])} {"vs" if G["neutral"] else "at"} {esc(G["home"])}'
            kinds = (G.get("signals_by_team") or {}).get(tm, [])
            label = "<b>Both</b>" if n_sig >= 2 else ("Premium gap" if "premium" in kinds else "Cold")
            style = ' style="color:#888"' if untested else ""
            if untested:
                label += "<br><b>Untested</b> (favored by 15+)"
            out.append(f'<tr{style}><td>{label}</td><td>{esc(G["tip_et"])}</td><td>{game}</td><td><b>{esc(tm)}</b></td>'
                       f'<td>{"<br>".join(why)}</td><td>{esc(team_line)}</td></tr>')
        out.append("</table>")
        out.append('<p style="font-size:12px;color:#666">Market premium gap 6+ (how much further the betting lines have rated this '
                   "team above its results than its opponent; both teams 8+ lined games): 57.6% in 2013-2020, 54.8% in held-out "
                   "2022-2023. Covering 30% or less (8+ games): 52.7% in both, but mostly the premium signal in disguise "
                   "(about 51% once the premium is taken out). When both pointed the same way in 2013-2020 the team covered 54.0%, "
                   "versus 59.5% for a premium gap alone, so <b>Both</b> is not extra confidence. Break-even at -110 is 52.4%. "
                   "Tie-breakers for your own read, not picks.</p>")
        if any(r[5] for r in rows):
            out.append('<p style="font-size:12px;color:#666"><b>Untested:</b> the team is favored by 15 or more. In 2013-2020 '
                       "a premium gap of 6+ landed on a 15+ point favorite only 18 times (25+: 4 times, 0-4); nearly all of "
                       "its record is underdogs and close games. These rows are not ideal for this model.</p>")
    if S:
        out.append(f'<h3 style="font-family:Arial,sans-serif">Full slate, {esc(facts["meta"]["today_text"])}</h3>')
        out.append('<table class="r">')
        out.append(f"<tr><th>Tip (ET)</th><th>Game</th><th>DraftKings (home)</th>"
                   f"<th>Total</th><th>My line (home)</th></tr>")
        for G in S:
            a = f'No. {G["away_ap"]} ' if G["away_ap"] else ""
            h = f'No. {G["home_ap"]} ' if G["home_ap"] else ""
            game = f'{a}{esc(G["away"])} {"vs" if G["neutral"] else "at"} {h}{esc(G["home"])}'
            out.append(f'<tr><td>{esc(G["tip_et"])}</td><td>{game}</td><td>{esc(G["dk_line_home"] or "")}</td>'
                       f'<td>{esc(G["dk_total"] or "")}</td><td>{esc(G["my_line_home"] or "")}</td></tr>')
        out.append("</table>")
    return "\n".join(out)


def main():
    facts = json.loads((PRIV / "facts.json").read_text())
    nar = (PRIV / "narrative.html").read_text()
    bad = check(nar, facts)
    if bad:
        print("CHECK FAILED - these numbers are not in the facts for the teams named in their sentence:")
        for b in bad:
            print("  ", b)
        sys.exit(1)
    print("CHECK PASSED")
    if sys.argv[1:] == ["build"]:
        foot = ('<p style="font-size:11px;color:#888;font-family:Arial,sans-serif">Lines: DraftKings. Closing lines from '
                'hoopR-mbb-raw (CC BY 4.0); this morning\'s lines and some scores from The Odds API. Schedules and scores: '
                'sportsdataverse ESPN data (CC BY 4.0). "My line" is a ratings projection, not a sportsbook line. '
                'Information only, not betting advice.</p>')
        css = ("<style>table.r{border-collapse:collapse;font-family:Arial,sans-serif}"
               "table.r td{padding:3px 8px;border-bottom:1px solid #eee;font-size:13px;vertical-align:top}"
               "table.r th{padding:4px 8px;border-bottom:2px solid #333;font-size:12px;text-align:left}</style>")
        page = (css + f'<div style="max-width:760px;font-family:Arial,sans-serif;font-size:14px;line-height:1.45">'
                f"{nar}\n{tables(facts)}\n{foot}</div>")
        (PRIV / "email.html").write_text(page)
        print("wrote", PRIV / "email.html", len(page), "bytes")


if __name__ == "__main__":
    main()
