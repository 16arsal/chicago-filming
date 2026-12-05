# chicago-filming

A skill for Claude Code and Codex that looks up film and TV shoots planned on Chicago streets. It reads the City of Chicago's public [filming permits dataset](https://data.cityofchicago.org/d/c2az-nhru).

Ask either assistant something like "Is anything filming on my block this weekend?" or "Any movie shoots near Wrigley Field next week?". The skill searches the permits and answers with the project names, dates, blocks and parking or closure notes as filed.

<img src="docs/sample-answer.png" width="640" alt="Sample answer for Dec 7–13, 2026: seven Chicago filming permits with their dates, titles as filed, best guesses about each production, and addresses">

## What it does

- Shows the filed title alongside a labeled best guess about the production or activity, with the clue behind it. Each displayed permit or application number links to a table of its city records on the Chicago Data Portal.
- Searches by date, street, house block, or distance from a point. Wrigley Field has a built-in shortcut.
- Understands relative dates such as "this weekend" or "next week", always in Chicago time.
- Shows issued permits and pending applications in one table, with `(pending)` beside the dates of each application awaiting approval. The city often issues a permit on the day work starts, so pending applications are an early sign of what's coming.
- Handles common street spellings, including "MLK Dr", "LaSalle", "Saint Louis Ave", "Lower Wacker" and "Lake Shore Dr", and suggests corrections for misspelled streets.
- Never requests applicants' names or contact details, which the city dataset also holds.

## Install

The skill needs Python 3.9 or later with time-zone data and internet access to the Chicago Data Portal. It uses the Python standard library.

For Claude Code, run:

```bash
git clone https://github.com/16arsal/chicago-filming.git ~/.claude/skills/chicago-filming
```

Then ask: `/chicago-filming What's filming on my block this weekend?`

For Codex, run:

```bash
git clone https://github.com/16arsal/chicago-filming.git ~/.codex/skills/chicago-filming
```

Then ask: `$chicago-filming What's filming near Wrigley Field this weekend?`

If you already have the repo locally, you can link that checkout into either skills directory. For Claude apps that support custom skill uploads, zip the skill folder and upload it.

## Run the script yourself

The script prints JSON.

```bash
python3 scripts/lookup.py --when this-weekend
python3 scripts/lookup.py --street "N Clark St" --start 2026-12-01 --end 2026-12-31
python3 scripts/lookup.py --street "3700 block of N Clark St" --when next-week
python3 scripts/lookup.py --wrigley --radius 1
python3 scripts/lookup.py --near 41.8827,-87.6233 --label "Millennium Park"
```

| Option | Meaning |
| --- | --- |
| `--when` | `today`, `tomorrow`, `this-weekend`, `this-week`, `next-week` or `next-7-days` |
| `--start`, `--end` | Chicago dates as `YYYY-MM-DD`, inclusive. With no dates, the window is the next seven days. |
| `--street` | One street, optionally with a house number or "N block of" |
| `--near LAT,LON` | A point inside Chicago, with `--radius` in miles (default 0.5, maximum 5) |
| `--wrigley` | Shortcut for a point at Wrigley Field |
| `--limit` | Most permits listed per group (default 25, `0` for all) |
| `--today` | Print today's Chicago date and exit |

Exit code 2 means the arguments were wrong. Exit code 1 means the city's data couldn't be reached.

## Tests

The tests run offline:

```bash
python3 -m unittest discover tests
```

## Data

Permit data comes from the City of Chicago Data Portal and is subject to the city's [terms of use](https://www.chicago.gov/city/en/narr/foia/data_disclaimer.html). This project isn't affiliated with or endorsed by the City of Chicago. A missing permit doesn't mean no filming: filings can arrive late, and permits can change.

## License

The code is released under the [MIT License](LICENSE). The license doesn't cover the city's data.
