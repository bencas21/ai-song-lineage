Run the pipeline on $ARGUMENTS randomly selected songs from the curated test pool below. Run from the `backend/` directory with the venv activated.

## Song pool

| # | Title | Artist | Year | Primary element type | Difficulty |
|---|---|---|---|---|---|
| 1 | Good Times | Chic | 1979 | direct_sample | easy |
| 2 | Funky Drummer | James Brown | 1970 | direct_sample | easy |
| 3 | Amen Brother | The Winstons | 1969 | direct_sample (amen break) | easy |
| 4 | Gold Digger | Kanye West | 2005 | direct_sample (Ray Charles) | easy |
| 5 | 99 Problems | Jay-Z | 2003 | direct_sample | easy |
| 6 | Stan | Eminem | 2000 | direct_sample (Dido) | easy |
| 7 | It Was a Good Day | Ice Cube | 1993 | direct_sample (Isley Brothers) | easy |
| 8 | Redbone | Childish Gambino | 2016 | direct_sample (Parliament) | easy |
| 9 | Harder Better Faster Stronger | Daft Punk | 2001 | direct_sample (Edwin Birdsong) | easy |
| 10 | Fight the Power | Public Enemy | 1989 | direct_sample (James Brown) | easy |
| 11 | Show Me the Way | Peter Frampton | 1976 | instrument_use (talk box) | medium |
| 12 | I Want to Be Your Man | Zapp & Roger | 1980 | instrument_use (talk box/vocoder) | medium |
| 13 | Trans-Europe Express | Kraftwerk | 1977 | instrument_use (vocoder + sequencer) | medium |
| 14 | Are You That Somebody | Aaliyah | 1998 | production (Timbaland baby sample) | medium |
| 15 | Work It | Missy Elliott | 2002 | production (reversed vocals technique) | medium |
| 16 | Hotline Bling | Drake | 2015 | direct_sample (Timmy Thomas) | medium |
| 17 | Ms. Jackson | Outkast | 2001 | technique_descent | medium |
| 18 | Nuthin' But a G Thang | Dr. Dre | 1992 | direct_sample (Leon Haywood) | medium |
| 19 | B.O.B. | Outkast | 2000 | sample + production | medium |
| 20 | Empire State of Mind | Jay-Z & Alicia Keys | 2009 | direct_sample | medium |
| 21 | HUMBLE. | Kendrick Lamar | 2017 | technique_descent (Mike WiLL Beat) | hard |
| 22 | SICKO MODE | Travis Scott | 2018 | sample + multi-producer | hard |
| 23 | Bad Guy | Billie Eilish | 2019 | production technique | hard |
| 24 | Nights | Frank Ocean | 2016 | technique_descent (beat switch) | hard |
| 25 | All of the Lights | Kanye West | 2010 | arrangement + orchestration | hard |

## Selection rules

Pick exactly $ARGUMENTS songs from the pool. Aim for a spread across difficulty:
- If $ARGUMENTS ≤ 3: pick mostly easy
- If $ARGUMENTS = 4–6: ~half easy, ~half medium, 1 hard
- If $ARGUMENTS ≥ 7: proportional mix — roughly 40% easy, 40% medium, 20% hard

Do not pick songs already in the seed DB: Heartless (Kanye West), Believe (Cher), Planet Rock (Afrika Bambaataa), Bad and Boujee (Migos).

## Running

Run songs **one at a time** (sequential). Launch each as a background Bash process (`run_in_background: true`), wait for its completion notification, read its output, then start the next one. Do NOT launch multiple songs simultaneously — parallel Gemini Researcher calls cause server disconnects that silently drop elements.

```
python scripts/run_pipeline.py "TITLE" "ARTIST" --year YEAR --max-elements 3
```

As each background process completes, read its output file immediately and record: submission_id, status (applied / awaiting_human / failed), each element's verdict (approve / needs_review / reject), and total cost.

If a song returns "Decomposer returned no elements", note it as UNKNOWN and move on — do not retry.

## Report

After all runs complete, output:

### Results table

| Song | Artist | Status | Verdicts | Cost |
|---|---|---|---|---|
| ... | ... | applied/awaiting_human/failed | approve×N, needs_review×N, reject×N | $X.XX |

### Summary

- **Total cost:** $X.XX
- **Auto-applied:** N/M elements (X%)
- **Needs review:** N/M elements (X%)  
- **Rejected:** N/M elements (X%)
- **Failed (Decomposer unknown / API error):** N songs

### Patterns

List any systematic issues you noticed (e.g., "direct_sample chains consistently approved; technique_descent chains consistently fail sourcing; 3 dead Perfect Circuit links").

This is the phase 8 approval rate measurement. The target is 60%+ auto-apply rate.
