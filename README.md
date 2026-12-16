# ncaab-tracker

Daily tracker for every Division I men's basketball team, 2026-27 season.

| File | What it is |
|---|---|
| `data/teams.csv` | One row per D-I team (365): records, streaks, ATS, ratings, next game |
| `data/underperformers.csv` | Big-name teams not covering, with results rank vs market rank (sheet tab "Underperformers vs. Current Ranking"; see `scripts/underperformers.py`) |
| `data/NCAAB_2026-27_Team_Tracker.xlsx` | The same data as a formatted Excel workbook, with a "Read me" tab explaining each column |
| `scripts/build_sheet.py` | The script that builds all of the above |

The Google Sheets in the owner's Drive read the CSV files with `IMPORTDATA`, so they update when these files do.

## Columns (teams.csv)
- **AP**: AP Top 25 rank as ESPN lists it. Blank = unranked.
- **Record / Conf / Home / Away / Neutral**: straight-up wins and losses, including games against non-D-I opponents.
- **Rating**: my strength rating, in points better than an average D-I team on a neutral floor, adjusted for opponents. Early-season ratings move a lot.
- **ATS / ATS L10 / ATS streak / Avg vs line**: against the DraftKings closing spread.
- **Last line (open → close)**: last game's spread from this team's view. Negative = favored.
- **My line**: my projected spread for the next game. Not a sportsbook line.
- **Injury report**: a league-wide link. College teams aren't required to publish injury reports.

## Sources
Schedules and scores: sportsdataverse ESPN data (CC BY 4.0). Lines: DraftKings via ESPN game summaries archived by hoopR-mbb-raw (CC BY 4.0).
