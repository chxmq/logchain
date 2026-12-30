# LogChain incident benchmark

250 records of real incidents from 110 organizations (counted by name), each
with a text for the documented root cause and a log. IDs run from `incident_001`
to `incident_250`.

## What a record holds

| File | Contents |
|---|---|
| `ground_truth.json` | The documented root cause, category, severity and source URL; `logs_available` is true for the 50 records with real logs |
| `metadata.json` | Organization, date (110 records have one), category, severity |
| `postmortem.md` | A short summary of the public report (median 65 words), not the report itself. It states the root cause, so never show it to a system under test |
| `logs.txt` | The log a system reads: a real published excerpt for 50 records, a gated synthetic log for 200 |
| `logs_leaky.txt` | 200 records: the first synthetic log, whose writer was allowed to state the cause. Kept to measure leakage. **Do not evaluate on it** |

## Where the records come from

- **The 200 synthetic-log records.** Their telemetry is not public. 185 of them
  link to a report in the public list
  [danluu/post-mortems](https://github.com/danluu/post-mortems), and for 130 of
  these (125 of them among `incident_061` to `incident_200`) at least half of the
  root-cause text is the list's own short description, word for word
  (`tools/corpus_checks.py` counts both). `sources/raw/` holds the entries we
  collected from that list and from SRE Weekly; they are third-party text, kept
  as the record of where we looked.
- **The 50 real-log records** (`incident_002`, `003`, `011`, `012`, `201` to `235`
  and `240` to `250`). Their reports publish log lines. Most come from searches
  of the Wikimedia incident archive, the GitLab infrastructure tracker, the
  articles linked in SRE Weekly, and two public lists of postmortems.

## How the logs were written

| Logs | Writer | Was it told to hide the cause? |
|---|---|---|
| `logs_leaky.txt` | Llama 3.2 3B, temperature 0.7, from the cause and the summary (`tools/generate_leaky.py` holds both prompts) | No |
| `logs.txt` of the 200 synthetic records | Qwen2.5-Coder 32B, temperature 0.7, from the cause, the category and the first 600 characters of the summary (`tools/regenerate_symptom_logs.py`) | Yes, and `tools/check_log_leakage.py` accepted the log only if it states at most 35% of the cause's content words and none of eight diagnosis phrases |
| `logs.txt` of the 50 real-log records | The incident itself | Not applicable; the gate does not apply |

`tools/check_log_leakage.py` runs in CI and fails when a synthetic `logs.txt`
breaks a rule.

## Known flaws

Listed record by record in [`corpus_notes.json`](corpus_notes.json); no record
was changed or removed after the final scoring.
`tools/corpus_checks.py` repeats the main result without the flawed records
(`results/corpus_checks/`), and it holds.

- 38 outages have more than one record (81 records in all), so the 250 records
  cover 207 outages.
- 23 synthetic-log records give a cause text that names no cause, and 18 cause
  texts stop inside a sentence.
- Five records are not outages of an online service, and one record
  (`incident_049`) names the wrong organization.
- One leaky and one gated log carry dates that do not exist (29 February of a
  year that has none).
- Three real excerpts differ from their public page. In `incident_012` every line
  lost its wiki links and the mark after the time (`:` or `AM`), and 12 lines of the
  page's timeline are left out, three of them close to the cause. In `002` and
  `003` one line each differs. `tools/check_real_excerpts.py` compares the
  excerpts with their pages line by line, ignoring spaces and punctuation (49 of the
  50 could be read).

## Categories

Infrastructure 80, Database 55, Software 44, Network 28, Security 17,
Configuration 9, Memory 9, CI-CD 4, Cloud 4.

## Commands

```bash
python manage.py stats      # counts, categories, organizations
python manage.py validate   # every record has its files and fields
python manage.py collect    # how the candidate links were gathered (needs: python manage.py setup)
```

License: see [`LICENSE`](LICENSE).
