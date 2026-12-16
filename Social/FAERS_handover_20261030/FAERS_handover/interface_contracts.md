# Interface contracts

Check every file with `python validate_interface.py <kind> <file.csv>` before it enters the pipeline. The tool is the authority; this page explains it. Kinds: `faers_merged`, `drug_lexicon`, `pt_hlt`, `actions`, `flags`. All files are CSV, saved as UTF-8 (any other encoding stops the tool with a `utf-8` decoding error).

| File | Required columns | Notes |
|---|---|---|
| `drug_lexicon.csv` | variant, generic, drug_id | lowercase; a variant maps to ONE generic |
| `pt_hlt.csv` | pt, pt_id, hlt, hlt_id [, is_primary] | ONE HLT per PT (or `is_primary` = 1), and the SAME rule on the FAERS side: the join key is (drug, HLT) |
| `faers_merged.csv` | primaryid, caseid, caseversion, age (1..10 bin), sex (0/1/2), role_cod (0..3), drugname, pt (lowercase), drug_id, pt_id, hlt, and `quarter` (like 2011Q3) or `event_dt` | The toolkit's defaults drop caseversion, event_dt and quarter: the table must differ from them. A header plus 5 rows is enough as a format sample; no case narratives |
| `actions.csv` | action_id, drug, hlt, action_date (ISO, yyyy-mm-dd) [, drug_id, pt, action_type] | No outcome-like columns. See rule 1 below |
| `flags_<arm>.csv` | arm, drug, hlt, first_flag_quarter (like 2011Q3) [, pt, method, min_a, unit, score, tier] | See the notes below |
| `eligibility.csv` | action_id, eligible, reason, ... | Written by `eligibility.py run` from `actions.csv` |

## Rules that are easy to trip over

1. **`actions.csv` column names.** The validator rejects any column whose name contains `flag`, `score`, `prob`, `label`, `social`, `faers` or `lead` (any capitals, anywhere in the name). A harmless name such as `label_change_type` is rejected too: rename it (for example `slc_type`). Reason: the eligibility rule must never see outcomes.
2. **Exact matching.** The join is on (drug, HLT) as text. The main evaluation (`C4/evaluate.py`) compares it exactly after trimming spaces; the `C5` tools also ignore capitalisation, so do not rely on that. Use the lowercase generic names of `drug_lexicon.csv` in `drug`, and the HLT strings exactly as they appear in `pt_hlt.csv` in `hlt`. A spelling difference raises no error: the pair simply never matches.
3. **One HLT per PT**, the same rule on both sides (item 2 of `RULES_AND_DECISIONS.md`).

## Notes on flag files

- `arm` is one of `faers_ml`, `faers_stat`, `social`, `union`, `agreement`.
- One row per (arm, drug, hlt) in a file, holding the FIRST flag quarter only. One file per method / threshold configuration, and one arm per file. `C5/false_alarms.py` wants the file name `flags_<arm>.csv` with the same value in the `arm` column.
- ML flag dates must be out-of-fold dates only (item 1 of `RULES_AND_DECISIONS.md`).
- `C4/evaluate.py` reads `drug`, `hlt` and `first_flag_quarter` only, and no code reads `tier`. So different definitions go in separate files, never in a column: the headline FAERS-alone file (rule R2) uses the first quarter flagged by ANY ML tier; a stricter "both tiers" row is a second file.
- Social flag files written by `C3/detect_social.py` are named `pt_flags__<method>__a<min_a>.csv` (PT level) and, when `--pt-hlt` is given, `flags_social__<method>__a<min_a>.csv` (HLT level, columns arm, drug, hlt, first_flag_quarter, method, min_a, unit). Methods are `prr` and `ic`; min_a is 3, 5 or 10.
