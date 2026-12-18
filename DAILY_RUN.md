# Daily run: update the tracker and send the morning email

You are running unattended at about 7:15am Eastern, in a fresh cloud session. Nobody is watching.
The owner reads the email at 7:30am. Follow these steps exactly. Accuracy beats everything else:
never guess, never fill a gap from memory, never invent a number.

The recipient address is in the scheduled task's message, not in this public file.

## 1. Set up (about 1 minute)

```bash
cd <the ncaab-tracker checkout>
git fetch origin claude/tracker-data && git checkout -B claude/tracker-data origin/claude/tracker-data
python3 -m pip install -q -r requirements.txt
```

## 2. Run the data pipeline

```bash
python3 scripts/run_daily.py > private_run.json; echo "exit $?"
```

(`private_run.json` is just this run's log; do not commit it.)

It fetches the data, pulls this morning's DraftKings lines from The Odds API, rebuilds the sheet data,
verifies every column independently, pushes to GitHub (the Google Sheet refreshes itself from there
within the hour), and writes `private/facts.json`. If yesterday's games are not in the free data yet,
it waits up to 40 minutes. That is expected; do not interrupt it.

**If it exits 1**: do not try to fix the data, and do not push anything by hand. Send a short email
(step 5) with subject `NCAAB Morning Report: data problem, <weekday Mon D>` saying which step failed,
quoting the `error` and that step's `tail` from the JSON, and that the sheet was left as it was. Stop.

## 3. Write the narrative: `private/narrative.html`

Read `private/facts.json`. It is the ONLY source you may use. Every number you write must be in it,
for a team you name in the same sentence (step 4 enforces this). Do not use your own knowledge of
teams, players, injuries, coaches or news: it may be wrong or out of date.

Use simple HTML: `<h2>`, `<h3>`, `<p>`, `<b>`, `<ul><li>`. No tables (they are added for you), no
images, no CSS beyond inline `style` if needed. Write for a bettor in plain English, short sentences.

A "Weak leans tonight" table is added automatically after your narrative. It lists, per team, the signals
pointing to it (`tonight[].signals_by_team`: cold = covering 30% or less, premium = market premium gap 6+).
Rows are sorted by premium gap; a team with both signals is labeled "Both". Do not call "Both" stronger: in testing,
games where both agreed did no better than premium alone. You may mention the largest premium gaps in one or two
sentences under Tonight (name the team and the gap), but never call them picks or plays. Rows where the team is favored by
15 or more are labeled "Untested" (almost no history at that size). If you mention one, say it is untested and not
ideal for this model; never list it among the largest premium gaps.

A boxed "How yesterday's weak leans did" table is also added automatically, above the full results
(`lean_results`, graded at the DraftKings close; `lean_record` is the running record by signal). Do not repeat
it game by game. You may give the record in one sentence, but never call the leans picks, and never draw a
conclusion from a few weeks of results.

Sections, in this order:

1. **Top line** (1 short paragraph). Date, number of games last night and tonight, and a link to the
   sheet: `<a href="{meta.sheet_link}">Team tracker sheet</a>`. If `meta.espn_has_recap_date` is false,
   or `meta.recap_results_not_available` is not empty, or the Odds API step failed (meta.odds_api is empty),
   say so plainly here.
2. **Last night** (`<h2>Last night</h2>`, 2 to 4 short paragraphs). The results that mattered most:
   ranked teams, upsets (biggest underdog first, using `favorite_by`), losses by ranked teams, the
   biggest covers, notable streaks from `home_now`/`away_now`. Then one sentence on the day against the
   number: `meta.favorites_covered`, `meta.underdogs_covered`, `meta.overs`, `meta.unders`.
   If there were no games, say so in one sentence.
3. **Tonight** (`<h2>Tonight</h2>`). Pick the games worth attention, at most 10, in tip order:
   games with a ranked team, and games whose `notes` list is not empty (use the notes; they already
   contain the right numbers). For each: a `<h3>` line like `No. 25 Utah State vs Tulsa, 7:00 PM`
   then 1 to 3 sentences: the DraftKings spread and total if present (`dk_line_home` is from the HOME
   team's view: -6.5 means the home team is favored by 6.5), my line if it differs, and the notes.
   Say "at" for road games and "vs" for neutral sites (`neutral`). If no DraftKings line is posted,
   say so; do not quote my line as if it were a sportsbook line.
   If there are no games tonight, say so in one sentence.
4. **Reminder** (one line, every day, in small grey text): "Trends and situations are information,
   not picks. In our study, none of these situations beat the closing line by enough to bet on its own."

Style rules:
- Never tell the reader to bet, never use "lock", "hammer", "free money" or similar.
- Records are written with an en dash as in the facts (10–1). ATS = against the spread.
- Small samples: if you cite an ATS record of fewer than 10 games, say it is a small sample.
- Name teams the way the facts do (the `home`/`away` field), so the checker can match them.
- Keep the whole narrative under about 600 words; the tables carry the rest.

## 4. Check and assemble

```bash
python3 scripts/email_build.py build
```

If it prints `CHECK FAILED`, each line names a number and the sentence it is in. Fix that sentence
using facts.json (or delete it) and run again. After 3 failed attempts, delete every flagged sentence
and run once more. Never send an email that has not passed this check.

## 5. Send

Use the Gmail connector's send_message tool:
- `to`: the address in the scheduled task's message
- `subject`: `Good Morning Sir – <weekday Mon D>` (from `meta.today_text`, e.g. `Good Morning Sir – Tuesday, Dec 15`)
- `htmlBody`: the full contents of `private/email.html`

During the test week (the scheduled task's message says so), prefix the subject with `TEST: `.

## 6. Finish

Reply with a 3-line summary: games recapped, games previewed, Odds API credits remaining
(`meta.odds_api.credits_remaining`), and whether the sheet data was pushed. Do not commit anything
in `private/`. Do not change any script unless the run failed and the owner asked for a fix.

## Data sources and rules

- Schedules/scores: sportsdataverse ESPN data (CC BY 4.0). Closing lines: hoopR-mbb-raw (CC BY 4.0).
- This morning's lines and recent scores: The Odds API, free Starter plan (500 credits/month; a run
  uses 4). Their terms forbid redistributing raw odds as files, and this repo is public: Odds API
  data stays in `private/` (git-ignored) and goes only into the private email.
- The API key is added by the cloud environment's network proxy; never print, store or ask for it.
