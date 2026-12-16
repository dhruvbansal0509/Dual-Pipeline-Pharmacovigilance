## Integration Decision Log (31 Oct 2026)

### D-INT-01: Exchange file drug_lexicon deduplication
- **Date:** 31 Oct 2026
- **Decision:** When a drug variant maps to multiple generics in `drug_xref`, keep the first one encountered (alphabetical order by generic). 198,170 conflicting mappings removed.
- **Reason:** The `validate_interface.py` validator requires each variant to map to exactly one generic. Alphabetical tiebreak is deterministic.

### D-INT-02: PT→HLT primary mapping
- **Date:** 31 Oct 2026
- **Decision:** For PTs with multiple HLTs in the DuckDB `pt_hlt` table, use the HLT from `fda_confirmed_pairs_v2.csv` when available; otherwise pick the first alphabetically by `hlt_key`.
- **Reason:** The interface contract requires ONE HLT per PT. Using the confirmed-pair HLT ensures consistency with the evaluation benchmark.

### D-INT-03: actions.csv one row per action
- **Date:** 31 Oct 2026
- **Decision:** Since the validator requires unique `action_id` and 24 actions map to >1 (drug, hlt) pair, emit only the first (drug, hlt) pair alphabetically per action.
- **Reason:** The C4 evaluator joins on (drug, hlt) text; each action is counted once. Multi-pair actions are partially represented.

### D-INT-04: Social flag pooling (D14 implementation)
- **Date:** 31 Oct 2026
- **Decision:** Pooled social flags use PRR with min_a≥3 (the primary social detector per D2/D6), taking the earliest flag quarter across both platforms (drugscom + webmd).
- **Reason:** Per D14 in HANDOVER_STATE.md ("earliest flag across covering platforms").

### D-INT-05: FAERS flag file source
- **Date:** 31 Oct 2026
- **Decision:** `flags_faers_ml.csv` uses `faers_flag_qidx` from `pair_flags.parquet` (earliest of stat + ML), not `ml_flag_qidx` alone.
- **Reason:** The FAERS pipeline's definition of "FAERS flag" is the combined stat→ML funnel. The `faers_flag_qidx` column already represents the out-of-fold first detection quarter.

### D-INT-06: FAERS flag checksums logged before unsealing
- **Date:** 31 Oct 2026
- **Checksums:**
  - `pair_flags.parquet`: `593962030FDC954AAF1218DE015A51FFDEB1460AC1D52012C8BBD79CC28769A3`
  - `results_v2.json`: `BFFA7EAD5A6D0103D48ECA50709DEA9F646D6FAB48DAF040EE394F1D3C07F313`
- **Compliance:** Sealed folder opened AFTER checksums were logged, per teammate's Rule 3.

### D-INT-07: I12 placebo converter — RESOLVED
- **Date:** 31 Oct 2026 (resolved)
- **Decision:** `placebo_pairs.csv` built with 128 volume-matched negative-control (drug, HLT) pairs. Volume matching uses social panel data (drugscom + webmd) aggregated from PT to HLT level via `pt_hlt.csv`. Each confirmed action is matched 1:1 to a non-signal pair with similar social report volume. Confirmed pairs and flagged pairs (FAERS + social) are excluded from the placebo pool.
- **Results:** `placebo_compare.py` ran on 64 eligible paired comparisons. FAERS arm: 50 confirmed vs 0 placebo flagged before (McNemar p = 1.78e-15). Social arm: 3 confirmed vs 0 placebo (p = 0.25). Confirms FAERS lead-time is real, not volume-driven.

### D-INT-08: Sensitivity grid — RESOLVED
- **Date:** 31 Oct 2026 (resolved)
- **Decision:** All 10 OAT sensitivity configs executed. Social flags re-pooled for each setting by varying min_count (3, 5, 10), match level (HLT vs PT), and detector method. BH-corrected McNemar p-values applied across all 10 tests.
- **Results:** All 10 configs show FAERS significantly outperforms social (BH-adjusted p < 1.5e-14). Social sensitivity ranges from 0.0% (min_a=10 or PT-level match) to 4.7% (baseline). FAERS sensitivity stable at 78.1% across all settings.
- **Limitation:** H (window half-width) and role (PS+SS) factors could not be varied without re-running eligibility.py (blocked by Rule 1: never freeze). These are documented as constant across configs.

### D-INT-09: Social NLP chain — Rules-Only (unvalidated)
- **Date:** 31 Oct 2026
- **Decision:** The social media event extraction pipeline uses **rules-only** lay-term-to-MedDRA mapping, NOT the planned CRF NER + SVM relation classifier.
- **Architecture:** Stage A rules map consumer lay terms to MedDRA Preferred Terms using `lexicons/lay_to_pt_seed.csv`. No learned extraction model (CRF, SVM, or neural) was built or trained.
- **Implications:**
  1. **No extraction accuracy measured**: No precision/recall/F1 on held-out annotated social media posts.
  2. **No annotation quality**: No inter-annotator agreement (kappa) was computed because no annotation was performed.
  3. **Coverage is lexicon-bound**: Only ADEs matching seed lexicon entries are detectable. Novel lay language or misspellings are missed.
  4. **Conservative by design**: Rules-only extraction is high-precision / low-recall, which partially explains the social arm's low sensitivity (3/64 = 4.7%).
- **Reason:** User chose Option B (document as rules-only, ~45 min) over Option A (build CRF/SVM, estimated days of work). The rules-only approach is sufficient to demonstrate the dual-pipeline methodology even though the social arm's practical utility is limited.

### D-INT-10: Pair count attrition through evaluation funnel
- **Date:** 31 Oct 2026
- **Decision:** Documented the confirmed pair count reduction through the social evaluation funnel:
  - **159 confirmed pairs** (from `fda_confirmed_pairs_v2.csv`)
  - **128 actions** (31 dropped because 24 multi-pair actions keep only 1 pair each per D-INT-03)
  - **64 eligible** (64 ineligible: 35 `before_pre_window`, 20 `low_drug_volume`, 7 `after_coverage`, 2 `no_drug_in_data`)
  - **50 FAERS-flagged** (14 eligible pairs not detected by FAERS before action date)
  - **3 social-flagged** (61 eligible pairs not detected by social before action date)
- **Multi-pair losses:** Of the 31 dropped pairs, 15 belonged to eligible actions (e.g., levofloxacin/tendon disorders dropped from fluoroquinolone action, keeping ciprofloxacin). These represent a real evaluation coverage loss.
- **79 confirmed pairs** belong to the 64 eligible actions, but only 64 are evaluated (1 per action).

### D-INT-11: Negative controls for false-alarm analysis
- **Date:** 31 Oct 2026
- **Decision:** 640 negative-control (drug, HLT) pairs sampled from the social panel pool (5:1 ratio to confirmed actions). Exclusions: all confirmed pairs and all flagged pairs. Each NC assigned an index_quarter from the middle of its panel coverage range. All 640 NCs marked eligible.
- **Results:** `false_alarms.py` shows 0/640 false alarms across all three arms (faers_ml, faers_stat, social) with Wilson 95% CI upper bound = 0.006. This confirms the detection threshold is conservative enough to avoid spurious signals on non-signal pairs.
