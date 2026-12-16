# Handover: social-text side of the pharmacovigilance study

The social side is finished and is handed to the FAERS-side lead. Its author is no longer working on the project, so this package is written to be self-sufficient: nothing here needs a reply from anyone.

## Read in this order

1. `HANDOVER_STATE.md`: what is done, what was decided and why, what is open, and the commands for every remaining step.
2. `PROJECT_CONTEXT.md`: how the study works and 13 numbered points where the two sides must fit together.
3. `RULES_AND_DECISIONS.md`: rules R1-R6 fixed before any result (keep them) and decisions for you to settle and record.
4. `interface_contracts.md`: exact columns of every file; check each file with `validate_interface.py`.

## Folder map

| Path | What it is |
|---|---|
| `pv_scrapers/` | All project code, tests and docs, with the frozen eligibility config and its lock inside |
| `social_outputs/` | Panels and coverage counts from the real run (counts only, no review text) |
| `social_flags_SEALED/` | Provisional social flags. **Open last**: read its `READ_ME.md` first |
| `W6_power_table_D3.md` | Smallest detectable effect by number of eligible pairs |
| `optional/` | Protocol for the optional labelling study (not started) |
| `SHA256SUMS.txt` | A checksum for every file in this package |

A separate file, `structured_shareable.csv` (review-derived records with the free-text columns removed), accompanies this package. Its SHA-256 is given by the sender. It is needed from step 4 on: save it as `pv_scrapers/structured.csv`. If it never arrives, steps 4, 5 and the eligibility run cannot be done, and only the provisional sealed flags exist.

## First five minutes

1. **Check nothing changed in transit.** In this folder: Linux or macOS `sha256sum -c SHA256SUMS.txt`; Windows PowerShell `Get-FileHash <file> -Algorithm SHA256` and compare by eye with the line in `SHA256SUMS.txt`.
2. **Install.** Python 3.12 or newer. In `pv_scrapers/`: `python -m pip install -r requirements.txt` (on Windows use `py` if `python` is not recognised).
3. **Check the install.** In `pv_scrapers/`: `python check_install.py` should end with `RESULT: PASS (0 failures)`. `python demo_e2e.py` should end with `ALL 9 CHECKS PASSED`.
4. **Run the tests (optional).** `python -m pytest -q tests` gives 297 passed and 1 skipped (the skipped test needs an internal runbook that is not shipped). Run the C-lane folders from inside their own folder (for example `cd C4` then `python -m pytest -q`).

## Three things never to do

- Never run `python eligibility.py freeze`. The config is already frozen; the tool refuses, and any edit to the config makes `eligibility.py run` refuse.
- Never open `social_flags_SEALED/` before your own FAERS first-flag files exist and their SHA-256 is logged.
- Never tune a threshold after seeing output. The social rule is fixed.
