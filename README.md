# Dual-Pipeline Pharmacovigilance (FAERS + Patient Reviews)

An end-to-end, CPU-only pharmacovigilance engine comparing **FDA FAERS** spontaneous reports (2004Q1–2026Q2; 20.69M distinct cases) against **Drugs.com** patient reviews (214,929 distinct reviews) across 159 dated FDA regulatory actions and OMOP negative controls.

## Repository Structure
- `Code/Scripts/` — Core L1–L7 & Mode 2 pipeline scripts (as-of deduplication, PRR/ROR, BCPNN, EBGM, Poisson LRT + BH-FDR, L4 as-of feature enrichment, R7 walk-forward ML, L6 tier consolidation, L7 evaluation, quarterly runner).
- `Code/Norm/` — Drug aliases, lay-term-to-MedDRA PT mappings, ADReCS ontology crosswalk.
- `Code/labels/` — Negative control benchmark tables.
- `Code/FAERSml/` & `Code/FAERSresults/` — Trained XGBoost JSON models, H12 metrics, method-combination evaluation JSONs, pair-level breakdown, and Mode 2 logs.
- `Social/` — Social listening handover package (`pv_scrapers/`, frozen eligibility config, C1–C5 evaluation/McNemar/placebo modules, unit tests, and social flag outputs).
- `Handoffs/` — Proposal v1 and Master Remediation Handoff 2.

## Note on Excluded Large Datasets
Raw FAERS ASCII dumps (`Code/FAERSdata/`), staged Parquet panels, the `faers.duckdb` analytical database, and academic PDFs (`Papers/`) are excluded to keep the repository lightweight. Download URLs for FAERS releases are listed in `Code/FAERSdb/FaersFilesWebUrls.txt`.
