# Stage 1 report: item table and boundary review

- **Codebook:** v0.2 (`docs/codebook.md`, §5, §6, §10.1, §15)
- **Build:** `python -I -X utf8 scripts/stage1_build_items.py` (standard library only, deterministic)
- **Check:** `python -I -X utf8 scripts/check_stage1.py` (25 checks; exit code 1 on failure)
- **Raw file SHA-256:** `f1ead509…729bfd4` (see `data/raw/README.md`)
- **Who did what:** `docs/ai_work_log.md`
- **Status:** awaiting the researcher's check. Item IDs are **not frozen yet**.

## Outputs

| File | Rows | Content |
|---|---|---|
| `data/processed/items.csv` | 1,233 | Items (§6.1). Segment word counts stay empty until Stage 2. |
| `data/processed/references.csv` | 190 | Cross-references with their targets (§6.2) |
| `data/processed/text_blocks.csv` | 34 | Text outside items and references: preface, teacher list, *muqaddimāt*, section texts, *khātima* (§6.4) |
| `data/processed/teachers.csv` | 168 | Al-Kattānī's list of his own teachers (§6.5) |
| `boundary_issues.csv` | 84 | Every place where the plain rule was not applied; none left open |
| `numbering_issues.csv` | 5 | Misprints, one duplicate, summaries |
| `date_expression_counts.csv` | 22 | Frequency of date expressions |
| `item_id_changes.csv` | 1,233 | v0.1 ID → v0.2 ID |
| `items_v0.1.csv` | 1,225 | Frozen copy of the v0.1 table, needed for the line above |
| `review_questions.csv` | 90 | What the researcher is asked to check, with printed page, question and AI decision |
| `editor_notes_check.csv` | 190 | Reference targets against the item numbers in the editor's footnotes |
| `stage1_summary.json` | — | All counts of the last run |

Decisions are read from `data/interim/corrections/` (`stage1_boundaries.csv`, 63 rows; `reference_targets.csv`, 190 rows). To overrule one, edit the row there, note it in `human_check`, and run the build again.

## What changed since v0.1

- **Truncated items repaired.** Five `$$$` lines had been taken for references and cut off the item. The largest loss was al-Suyūṭī (person #575): 221 words recorded, 2,927 now.
- **Eight entries added.** #65, #80, #184, #433, #471, #481, #566 of the person series were hidden inside other items, most of them in the middle of a line after a verse. «299ب» was hidden in the book series. The person series now runs 1–662 and the book series 1–563 without a gap.
- **Nineteen references added** that had been absorbed into the preceding item or belonged to nothing.
- **Every word is accounted for.** Body 253,049 words = items 240,301 + references 2,131 + text blocks 10,617 (section headings, 147 words, counted apart). In the dictionary, 337 words are outside items and references, all of them remarks that open or close a part.

## Items

| `item_kind` | `printed_series` | `section` | n |
|---|---|---|---|
| hafiz_list | none | introduction | 5 |
| entry | book | introduction | 15 (*awāʾil* 1–12, *arbaʿūn* 13–15) |
| entry | person | dictionary | 662 |
| entry | book | dictionary | 551 |

- Words per entry: median 74, 90th percentile 484, maximum 4,538.
- 68 items have `boundary_status = corrected`.
- 11 headings have no colon within the first 120 characters; the first 8 words are used instead (see `notes`).

## References

| Status | n |
|---|---|
| resolved (one target) | 169 |
| multiple (the text names several places) | 20 |
| ambiguous | 1 (R0062 «خليل اللقاني»: two works of his have *Itḥāf* in the title) |

How the targets were found: a search agent (Haiku) looked for all 190 without seeing any earlier result. Its answers were compared with the v0.1 script (where that had an answer that had not been found wrong) or with an earlier reading by the supervisor (Opus). They agreed on 163. The supervisor decided the other 27 on the text; the reasons are in `note_ja`.

**These are AI decisions, not yet checked by the researcher.** The supervisor re-read a random sample of 30 of the undisputed ones and found no error.

**Check against the editor's footnotes** (`editor_notes_check.csv`). The raw file keeps the footnote marks but not the footnotes. The copy of the same edition on turath.io (book 1037) has them, and the editor, Iḥsān ʿAbbās, gives the item number for most references. This is a human source independent of the decisions above, consulted only after they had been made.

| Result | n |
|---|---|
| The note names our target or targets | 163 |
| The note's number differs, but the name, title or page it goes with fits our target (off by one, or a digit wrong) | 17 |
| The note names something else (R0009, R0107, R0120) | 3 |
| The note names only one of our two candidates (R0062) | 1 |
| The note covers only part of the reference (R0173) | 1 |
| No note | 5 |

Whether the 17 are slips in the notes is our reading; the researcher is asked to confirm it.

Measured against the final decisions, name matching by script alone got 89 of 190 completely right, 3 partly right, 7 wrong, and gave no single answer for 91.

## Date expressions (§10.1)

| ID | Expression | Occurrences / items |
|---|---|---|
| E01 | Digit year | 1,450 / 593 |
| E14 | Death cue + year | 625 / 454 |
| E15 | Birth cue + year | 205 / 186 |
| E04 | Year in words | 59 / 42 |
| E02 | Abbreviated year (1–2 digits) | 24 / 22 |
| E03 | Dot inside the digits | 9 / 8 |
| E03b | Three-digit year beginning with 1, then a dot | 4 / 4 |
| E07 | نيف as a word | 22 / 22 (mostly ages and quantities) |
| E08c | After + year in words | 10 / 10 (candidates) |
| E10 | Circa + year | 6 / 6 |

v0.1 missed years followed by a full stop and counted نيف inside other words (تصنيف, حنيفة). It also said that `after` dates do not occur. They do, without the word «سنة», so the `after` rule is needed.

## Open

1. Page markers are read as closing their page. On 179 pages compared with the turath.io copy, which names each page, 178 begin and end with the same words (the other differs in its last words). The printed edition itself has not been compared yet.
2. Whether the printed item numbers are the editor's is not proven (codebook §13). It is likely: the author refers by letter («انظر حرف …»), only the footnotes refer by number, and several of those are off by one, as if the numbering had shifted while the notes were being written. Pages 1:43–46, just before the text, are missing from the turath.io copy and may hold an editor's preface.
3. `name_form_type` and `target_person_id` in `references.csv` are left for Stage 2.
