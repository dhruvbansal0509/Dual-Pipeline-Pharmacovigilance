> Reader's note (handover): this protocol was written for the project owner. "You" is the person running the study; "I" is the assistant that wrote it; "my sandbox" means the assistant's test environment. Nothing in it has been started: the labellers are not named and the guidelines v2 hash has not been logged. File names such as `C2/sample_for_labelling.py` refer to `pv_scrapers/C2/`.

# D1 protocol: 100 own-source documents, double-labelled, kappa with an interval

Internal. Label sheets contain raw post text: they stay outside the repository and are never sent to me, the FAERS colleague or anyone else. Everything the tools print is counts only. Planning numbers in section 6 are from my sandbox simulation (Python 3.12.3), not from your data.

## 0. Fixed now, before any document is drawn
| Item | Value |
|---|---|
| Documents | n = 100, drawn once, never re-drawn |
| Pool | the merged raw docs file from pipeline step 2 (UCI "drugscom" = offline file, plus WebMD) |
| Sampler | `C2\sample_for_labelling.py`: platforms in proportion to size, at most 10 docs per drug (ceil(100/10)), redaction of URLs, e-mails and @mentions ON |
| Seed | 7 (the sampler's example value). Chosen now; do not change it after seeing the sample |
| Guidelines | `C2\ANNOTATION_GUIDELINES.md` v2, unchanged from the moment its hash is logged |
| Labellers | A and B label independently; C adjudicates only the rows A and B disagree on. C is a third person |
| Primary agreement number | Q4 (event-level relation), with Q1 and Q2 reported beside it |

## 1. One input I need from you
Who are A, B and C? Independence needs three different people. If only two exist: A and B label, and disagreements are settled by discussion; the write-up then says "no independent adjudicator". Tell me which case applies; nothing else here waits on you.

## 2. Steps (PowerShell, project folder)
1. **Optional pilot, before the freeze of the guidelines.** Ten documents, both labellers, to surface gaps real posts reveal. Any wording change happens now. I recommend it. The sampler has no exclude option, so to keep pilot documents out of the 100 I would add `--exclude` (small change plus tests): say yes and I do it. Skip the pilot and the guidelines freeze at step 3.
2. Run the tests of the bundle first (`py -m pytest -q tests` = 298, `py laptop_check.py` = 27 PASS).
3. **Freeze the guidelines.** `certutil -hashfile C2\ANNOTATION_GUIDELINES.md SHA256`; log the hash and the date. Labellers get exactly this file.
4. **Draw the sample, once:**
```
py C2\sample_for_labelling.py <merged raw_docs jsonl> --n 100 --seed 7 --out-dir <folder OUTSIDE the repo>
```
Keep `sample_manifest.json` (counts and SHA-256 only). A WARNING that fewer than 100 were drawn is a result: do not retry with another seed; paste the warning to me.
5. **Copy `label_sheet.csv` twice** (A and B). Each labels alone, no discussion until both sheets are returned. Check each with `py C2\validate_sheet.py <sheet>` (no `--allow-empty`): it must report no problems. Fix only what the validator names.
6. **Agreement:**
```
py C2\kappa.py --sheets A.csv B.csv --column q1_personal_report
py C2\kappa.py --sheets A.csv B.csv --column q2_adverse_event_blamed
py C2\kappa_events.py A.csv B.csv
py C2\ratings_from_sheets.py A.csv B.csv --column q1_personal_report --out ratings_q1.csv
py C2\bootstrap_ci.py kappa ratings_q1.csv --boot 2000 --seed 11
```
Repeat the last two lines for Q2. (`ratings_from_sheets.py` is new in this bundle; 4 tests.)
7. **Adjudicate:** `py C2\adjudicate.py A.csv B.csv C.csv --out-dir <outside repo> --strict` after C has filled only the disagreed rows. `--strict` fails if anything is still pending.
8. Paste to me the console COUNTS and the kappa lines, not files.

## 3. What gets reported
Q4 kappa with the interval, Q1 and Q2 kappa with intervals, and for each question the observed agreement and the share of `yes` beside the kappa. Kappa alone misleads when one answer dominates. The number of `unclear` is reported as the tool prints it.

## 4. What must NOT happen
No change to the guidelines after step 3. No second draw. No labelling by anyone who has seen the other's sheet. No pass/fail kappa threshold chosen after the numbers are in.

## 5. Effort (assumption, not measured)
About 2 to 4 minutes per document: 3 to 7 hours per labeller. C only handles disagreements.

## 6. How precise can 100 documents be? (planning, simulation, 4000 runs per row)
Two raters, same share p of `yes`, true kappa k:
| p(yes) | true k | middle estimate | 95% of estimates fall between | chance estimate is at least 0.60 |
|---|---|---|---|---|
| 0.5 | 0.6 | 0.60 | 0.44 to 0.76 | 0.50 |
| 0.5 | 0.8 | 0.80 | 0.68 to 0.92 | 1.00 |
| 0.7 | 0.6 | 0.60 | 0.41 to 0.77 | 0.49 |
| 0.7 | 0.8 | 0.80 | 0.66 to 0.92 | 1.00 |
| 0.9 | 0.6 | 0.59 | 0.27 to 0.84 | 0.47 |
| 0.9 | 0.8 | 0.81 | 0.54 to 1.00 | 0.94 |

Reading it: with 100 documents the interval is about plus or minus 0.15 when answers are balanced, and about plus or minus 0.28 when 90% are `yes`. Drug reviews are mostly personal reports, so Q1 will probably be lopsided and its kappa will be imprecise, which is another reason Q4 is primary. The study can report a measured agreement with an interval. It cannot show "kappa is at least 0.6" if the truth is near 0.6: it would pass about half the time.
