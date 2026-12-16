# Can Patient-Generated Text Detect Drug Safety Signals Before the FDA’s Reporting System?

DDA III group project proposal and guiding document, v1 | MSc Applied Statistics & Analytics, NMIMS, Semester 3 | Team of 4 | Status: design locked, data gates open

## 0. How to use this document

This is the single source of truth for the project. Tags: **LOCKED** = agreed, change only with a logged reason; **GATED** = depends on a data check in Section 9; **OPEN** = undecided; **UNVERIFIED** = a factual claim not yet confirmed. Section 12 is the decision log.

Rules that bind every section:

1. **Progressive-flow rule.** Every model enters as the answer to a stated limitation of its predecessor.
2. **No tuning on lead time.** Hyperparameters, thresholds and the primary detector are never tuned on lead time against FDA dates.
3. **Disproportionality is not causation.** It measures reporting imbalance only.
4. **Constraints.** CPU-only, zero budget, public data only, no deep learning, no Twitter/X.

## 1. Problem statement

Trials are too small and short to see rare or late harms, so safety knowledge is built after launch from spontaneous reports such as FAERS (Papers 3, 53). These systems are voluntary and heavily underreported: roughly 5–10% of reactions are reported (Paper 47), and a review cited in Paper 36 gives a median under-reporting rate of 94%. FAERS also has no exposure denominator (Papers 15, 17), so counts cannot be read as risks.

Meanwhile patients describe side effects publicly on forums, review sites and Reddit. This text is noisy and demographically biased (Paper 10) but may surface problems earlier and capture effects that reporters do not. Prior evidence on timing is real but narrow and mixed (Section 3.4). No study we have seen tests, across all drugs and against dated FDA actions, whether an independently built patient-text pipeline flags the same safety problems earlier than a FAERS pipeline, while also reporting the false-alarm cost.

## 2. Research question, hypotheses and claims

**Research question.** Can patient-generated text detect drug safety signals earlier than the FDA’s formal reporting system, and at what cost in false alarms?

**Hypotheses (falsifiable).**

- **H1.** The social pipeline flags a non-trivial share of FDA-confirmed drug-event pairs before the FAERS pipeline does. Precedent: Papers 31, 39, 48 positive; Paper 58 mixed.
- **H2.** Early social flags concentrate in patient-perceptible, non-serious events (Paper 31: serious events were 2.5% of atorvastatin pain postings vs 38.2% in FAERS; Paper 25: patient platforms emphasise fatigue, depression, cognitive effects). FAERS leads for serious or lab-detected events (“patient silence”).
- **H3.** Union of the two pipelines raises sensitivity and lowers precision; agreement does the reverse.
- **H4.** XGBoost prioritisation beats random, PRR-only and EBGM-only ranking on Precision@k on held-out time blocks.

**Claim templates (filled by results, not promised).**

1. “The social pipeline flagged X% of FDA-confirmed signals before FAERS did and before FDA action, median lead Y quarters, with Z% precision against FDA-confirmed pairs.”
2. “The combined pipeline flagged X% of confirmed signals Y quarters earlier, with Z% precision.”
3. A live pipeline that reruns the same code each quarter and displays flags on a dashboard.

**If the result is null.** Papers 31 and 58 were mixed and Paper 59 found no AUC gain from adding Twitter. A weak social result is still reportable: the concordance quadrants (Section 6) show where social adds information and where it is blind.

## 3. Literature review structure

**3.1 FAERS and disproportionality foundations.** Measures are broadly concordant once a pair has at least 4 reports (Paper 23). Standard thresholds are N≥3, PRR≥2, χ²≥4 (Paper 57). Signal-detection algorithms reach reasonable accuracy and fall into two performance classes, with approaches handling confounding and masking doing better (Paper 43). Subgroup analyses beat stratified analyses in large databases (Paper 67). PRR and ROR agreed 96.4% (κ≈0.80) in a hospital-EHR study (Paper 16; not FAERS). Limitations of FAERS data mining: data quality, model selection, no denominator (Paper 17; confirm its coverage of Weber/notoriety effects in the full text).

**3.2 ML in pharmacovigilance.** Only 12.3% of 162 reviewed PV studies used ML, versus 87.7% using PRR/ROR (Paper 3). This motivates our prioritisation layer. Paper 12 is weakly relevant (clinical-trial data) and is tracked, not leaned on.

**3.3 Multi-source signal detection.** Adding other sources improved AUC by 0.04–0.09 and gave 7–22 months lead over labelling dates (Paper 6); literature signals lifted precision from 0.025 to 0.371 (Paper 19). Paper 20 is tracked as a validation-framework reference.

**3.4 Social media precedents (the core table).**

| Paper | Design | Result | Limitation for us |
| --- | --- | --- | --- |
| 31 Duh 2016 | AskaPatient vs FAERS, Granger tests, 2 drugs | Sibutramine cardiac mentions predicted FAERS 11 months later (p<0.001); atorvastatin did not | 2 drugs, 998 and 270 postings |
| 39 Kürzinger 2018 | French forums vs VigiBase, 8 definitions | Up to 38% (12/32) signals earlier; AUC 0.85 | Selected drugs, one language |
| 48 Nikfarjam 2019 | NLP pipeline on Inspire forums | Cutaneous ADRs 7 months ahead of literature; precision 0.90; new hypohidrosis signal (23 patients) | Compared with literature, not FDA dates |
| 58 Pierce 2017 | 10 FDA signals + 6 negative controls vs Facebook/Twitter | 2 pairs warranted follow-up; social first for one, FAERS first for the other | Few pairs; 935,246 posts |
| 59 Li 2020 | FAERS+Twitter combined (Bayesian) | Combined AUC 0.587–0.637 vs FAERS alone 0.612–0.642 | AUC, no lead time |
| 25 Okere 2025 | FAERS vs X vs AskaPatient, 6 drugs, 107,753 reports | Complementary, not redundant; platform explained 75% of variance | Drug-level ρ values not significant (FAERS–X 0.714, p=0.136; X–AskaPatient 0.829, p=0.058, n=6) |

Context: scoping reviews of social-media PV (Papers 10, 50) report similar AE patterns at lower frequencies, plus demographic bias and noise. Method references: report-source classification (Paper 5), CRF with embedding clusters (ADRMine, Paper 44: F=0.821 forum, 0.721 Twitter), CADEC/CADECv2 benchmark with poor cross-domain generalisation (Paper 8), patient-report reviews (Paper 46).

**3.5 Gap and positioning.** Existing work uses few drugs, one comparator, or AUC. We differ on five points: all drugs; two independently built pipelines; dated FDA actions as ground truth; false-alarm accounting (precision, negative controls, placebo baseline); an explainable ML prioritisation layer plus a live mode. We do not claim novelty in the individual methods; the contribution is rigorous application to an under-tested question.

## 4. Data

| Source | Use | Status |
| --- | --- | --- |
| FAERS quarterly ASCII files (2004→) | Detection, ML | Public. Tables DEMO, DRUG, REAC, OUTC, RPSR, INDI, THER; keys primaryid, caseid, caseversion. Public files have no free-text narratives. Size and layout details UNVERIFIED |
| Reddit health subreddits | Social text | Collection on hold. Access route (PRAW, archive dumps such as Arctic Shift) UNVERIFIED; API restricted since 2023 |
| drugs.com, AskaPatient reviews | Social text | Collection on hold. Reviews are drug-indexed. ToS grey area |
| CADEC, CADECv2 | NLP training and evaluation | Public per Paper 8; confirm download |
| FDA Drug Safety Communications, label changes | Labels, action dates | Coverage via openFDA and label version history UNVERIFIED (gate G2) |
| MedDRA, DrugBank/RxNorm, Consumer Health Vocabulary | Term hierarchy, drug and lay-term mapping | Free academic MedDRA access UNVERIFIED (gate G5) |

Privacy: public text only, no usernames stored. Check with the supervisor whether IRB is needed.

## 5. Methodology

**5.1 Shared conventions (LOCKED).** Time grid is calendar quarters. Detection runs at MedDRA PT level in both pipelines. Combination key is **(generic drug, HLT group)** from one shared PT→HLT table; PT results stay as drill-down. A pair is flagged if any member term is flagged. First Flagged Date for the social pipeline is the earliest quarter any member term met the social criteria; for the FAERS pipeline it is the earliest quarter the post-ML FAERS output (Section 5.7) flags the pair. Both use data up to that quarter only.

**Flow.**

```
L1 INGEST   FAERS 2004+ (DuckDB, quarterly)  | Reddit / drugs.com / AskaPatient
L2 PREP     dedup -> drug normalise ->        | report classifier -> CRF -> SciSpaCy+dictionary
            MedDRA join -> demographics ->    | -> SVM relation -> lay->PT map -> VADER severity
            panel (drug x PT x quarter)       |
L3 DETECT   PRR/ROR -> subgroup ->            | PRR_social | IC_social
            BCPNN|EBGM -> LRT+FDR             | distinct users >= 3/5/10
            primary chosen on validation      |
L4 ENRICH   onset timing, seriousness,        |
            trend, WSP [C]                    |
L5 ML       LogReg -> RF -> XGBoost+SHAP || Isolation Forest (FAERS only)
L6 OUTPUT   key (drug, HLT): both pipelines emit the same row format -> combined tiers
L7 COMPARE  FAERS-alone | Social-alone | Union | Agreement vs FDA action dates
MODE 2      quarterly FAERS rerun + continuous social -> live dashboard
```

**5.2 FAERS preprocessing.** Deduplicate by keeping, for each caseid, the latest caseversion received on or before each quarter (as-of dedup, so later case edits do not leak backwards). Count a drug in cell *a* only when role\_cod is primary suspect (PS+SS as a sensitivity run). Normalise drug names with a DrugBank/RxNorm lexicon plus fuzzy matching (rapidfuzz), preferring active-ingredient fields over free-text names. Join MedDRA PT→HLT→SOC. Extract age band, sex, region. Build a **panel**: one row per drug × PT × quarter holding cumulative 2×2 counts as of that quarter (a = target drug with event, b = target drug without, c = other drugs with event, d = other drugs without).

**5.3 FAERS detection chain (progressive).**

| Step | What it does | Limitation that triggers the next step |
| --- | --- | --- |
| PRR / ROR (treated as one step) | PRR=\[a/(a+b)\]/\[c/(c+d)\]; Evans signal PRR≥2, χ²≥4, a≥3. ROR=ad/(bc); signal if lower 95% CI>1 | Pooling dilutes demographic-specific signals; no uncertainty handling for sparse counts |
| Subgroup PRR/ROR | Same analysis within age band, sex, region; output carries a demographic tag (Paper 67) | Small cells give unstable ratios |
| BCPNN and EBGM (compared, not chained) | BCPNN: IC=log2\[aN/((a+b)(a+c))\] with shrinkage, signal IC025>0. EBGM: gamma-mixture shrinkage, signal EBGM05≥2 | Thousands of simultaneous tests, no multiplicity control |
| LRT + FDR | Poisson likelihood-ratio test with Monte Carlo null (Paper 22); Benjamini-Hochberg also applied to PRR/ROR | Still pairwise; cannot see co-medication |

**Primary detector rule (LOCKED).** On the validation block, rank detectors by threshold-free quality (AUPR or Precision@k) and pick one; use its standard threshold for the statistical baseline flag date, which serves as the ablation reference and an ML input, not as the headline FAERS date (Section 5.7). “Earliest of all detectors” is reported only as a labelled secondary operating point with its precision beside it. Omega (drug-interaction shrinkage, Paper 61) is tracked, not built: its rows are drug-pair-event and do not fit the schema.

**5.4 Enrichment features.** Time to onset (Papers 2, 66 motivate it), outcome seriousness (death, life-threatening, hospitalisation), reporter-type mix, reporting-trend slope, years since approval, demographic concentration, dechallenge/rechallenge where present. **WSP \[C\]:** Weibull shape ≠ 1 means a non-uniform time pattern; confirm Paper 29’s convention before coding; gated on onset-date completeness (G4). Caveats: short-latency events are more likely to be reported (Paper 53), and FAERS contains reporters only, so timing describes reporters, not exposed patients. LDA is dropped.

**5.5 ML prioritisation (FAERS only; label design LOCKED).** A row is (drug, PT, quarter *t*) with features computed only from data up to *t*.

| Situation at training cutoff C | Label |
| --- | --- |
| Cumulative reports < 3 at *t* | Not a row |
| *t* is after the pair’s FDA action | Excluded (post-alert reporting surge) |
| FDA action after *t* and on or before C | Positive |
| No action by C and *t* ≤ C − H | Negative |
| No action by C and *t* > C − H | Excluded (outcome unknown) |

A positive is the **first dated FDA documentation** of the pair (Drug Safety Communication, or Warnings/Boxed Warning addition) after launch and after FAERS coverage began. H is a follow-up requirement, run at 4, 8, 12 quarters. Remaining noise: pairs actioned after C stay as negatives, so validation scores are conservative.

**Splits.** Expanding window by calendar quarter: train on early blocks, validate on the next, widen, with a final block untouched. Cut points are set after gate G1. Random k-fold is forbidden (temporal leakage).

**Model chain.** Logistic regression (baseline; limitation: linear boundary) → random forest (non-linear; limitation: no focus on hard cases in a rare-positive setting) → XGBoost + SHAP (boosting plus explanation). Baselines: random, PRR-only, EBGM-only ranking. Imbalance: class weights first, SMOTE optional; report precision-recall, not ROC. Tune on AUPR/Precision@k; set the operating threshold on validation with a precision floor.

**Isolation Forest (must).** Fit on rows up to the cutoff, score later rows, and judge by Precision@k and AUPR against the same labels. Report three tiers (XGBoost only, IF only, both). It stays in the final ranking only if it earns its place on validation.

**5.6 Social pipeline (rule-based detection).** Steps and the limitation each answers: report-source classifier (Paper 5; removes questions, ads, news) → CRF NER (ADRMine-style baseline; needs labels, weak cross-domain) → SciSpaCy NER + DrugBank dictionary + fuzzy matching (pre-trained, no labels) → SVM relation classifier (blamed vs co-mentioned: dependency distance, cue words, negation, timing) → lay-to-PT mapping (Consumer Health Vocabulary; e.g. “brain zaps” → paraesthesia) → VADER severity (supporting metric). Detection: PRR\_social and IC\_social on posts classified as personal ADE reports, same criteria as FAERS (PRR≥2, χ²≥4, count≥3), counting **distinct users**, with minimum-count sensitivity at 3, 5, 10 and a quarterly primary grid. PRR\_social vs IC\_social is chosen on validation AUPR/Precision@k. Expect lower NLP performance on Reddit than on CADEC. NLP training data: **OPEN, Option A** (CADEC plus a hand-labelled Reddit sample, about 100 posts double-labelled, Cohen’s kappa) or **Option B** (CADEC only, report the domain drop). Decide before the report classifier is built. Social media supplies no demographics (Paper 45), so social features are text-derived.

**5.7 Combination.** FAERS pair score = maximum across member terms of the XGBoost probability and IF score. Tiers at (drug, HLT): **1** = social flag + both FAERS paths; **2** = social + one FAERS path, or both paths without social; **3** = one FAERS path alone. Social-only is reported as a separate “surveillance-gap” list.

**FAERS flag and the four result rows (LOCKED).** The output layer refers to what exists after the ML layer is done. **FAERS alone** = the FAERS pipeline output after ML: a pair is flagged in the first quarter its XGBoost probability exceeds the validated precision-floor threshold or its Isolation Forest score is flagged (tiers: XGBoost only, IF only, both; the “both” tier is the stricter operating point). **Social alone** = the social pipeline flag (Section 5.6). **Combined (union)** = either flags, date = the earlier of the two dates. **Combined (agreement)** = both flag, date = the later of the two. The statistical-detector-only FAERS flag (primary detector) is reported as an ablation reference beside the table, not as a fifth headline row. Default, changeable: the FAERS flag counts any ML tier, not only “both”.

**5.8 Mode 2 (live).** Quarterly FAERS rerun and continuous social ingestion with the same code, shown on a dashboard of the standard output table with filters. FAERS cannot refresh faster than its public quarterly release.

## 6. Evaluation design

**Estimands.** Quarterly granularity throughout.

- **E1.** Share of FDA-confirmed pairs flagged before the FDA action, by source.
- **E2.** Among pairs flagged by both, lead = t\_FAERS − t\_social (positive = social earlier), median with bootstrap CI resampling pairs.
- **E3.** Lead to FDA action = t\_FDA − t\_flag. Primary comparison is social vs FAERS, because FDA acts partly on FAERS, so FAERS preceding FDA is close to true by construction.
- **E4.** Cumulative proportion flagged by k quarters before action, with never-flagged pairs kept in the denominator. If competing events such as withdrawal occur, use cumulative-incidence logic, not 1−Kaplan-Meier (Paper 26).

**Results table (rows defined in Section 5.7).**

| Row | % confirmed flagged before FDA | Median lead | Precision | False alarms on negative controls |
| --- | --- | --- | --- | --- |
| FAERS alone |  |  |  |  |
| Social alone |  |  |  |  |
| Combined (union) |  |  |  |  |
| Combined (agreement) |  |  |  |  |

**False-alarm accounting (must).** (1) Precision = share of flagged pairs later FDA-confirmed, reported as a lower bound because “not yet confirmed” is not “false”. (2) **Negative controls**: pairs with no documented association, checked carefully because some published negative-control sets were misclassified (see the OMOP critique cited in Paper 6). (3) **Placebo baseline**: non-signal pairs matched on report volume, each assigned the action date of a matched real signal, then run through the same lead-time calculation; if placebo leads look similar, our lead is an artefact. Control and placebo sets match group sizes, so the “any member term” rule does not inflate sensitivity.

**Concordance quadrants** on confirmed pairs: both flag (concordant), FAERS only (patient silence), social only (surveillance gap), neither.

**Pre-specified sensitivity analyses.** H = 4/8/12; minimum distinct users = 3/5/10; PS vs PS+SS; PT vs HLT matching; each detector as primary. Multiplicity: BH across the pre-specified list.

## 7. Standard output row

Drug | Term | HLT group | First Flagged Date | Signal Strength | Demographic Tag | XGBoost probability | IF score | Tier. Social additions: VADER severity, post-volume trend, platform mix, distinct-user count.

## 8. Scope tiers

- **Must:** FAERS panel, PRR/ROR→BCPNN/EBGM, social NLP pipeline with rule-based detection, shared mapping, FDA labels, comparison and false-alarm checks, Mode 1, Isolation Forest.
- **Should:** subgroup analyses, LRT+FDR, XGBoost+SHAP (full chain), onset and seriousness features, Kaplan-Meier style lead curves, thin Mode 2 dashboard, VADER.
- **Could:** WSP (gated on G4).
- **Tracked, not built:** Omega, LDA, zero-inflated LRT, HDP and general-gamma empirical Bayes, Bayesian survival, empirical-Bayes signal combination (Paper 59 style), Naranjo causality, L-SNIP prioritisation.
- **Rejected:** deep learning/LLM methods, a fused model on both sources, drug-class restriction, FAERS-first social lookup, tuning on lead time, random k-fold.

## 9. Risks and data gates

| Gate | Check | Fallback if it fails |
| --- | --- | --- |
| G1 | Count of usable confirmed pairs | Under roughly 30 positives (judgement): ML claims become exploratory; lead time descriptive |
| G2 | Label-change dates obtainable | Drug Safety Communications only |
| G3 | Social text exists before action dates for enough pairs | Restrict to pairs with sufficient pre-action posts and say so |
| G4 | Onset-date completeness | Drop WSP |
| G5 | MedDRA hierarchy access | Hand-built groups for confirmed pairs, exact-PT joins elsewhere |

Other risks: underreporting, confounding by indication, duplicates, stimulated reporting after FDA alerts (handled by excluding post-action rows), Weber effect, social demographic bias (Paper 10), imperfect lay-term mapping, Reddit API and drugs.com ToS, CPU limits (DuckDB, not pandas), team time (interviews and coursework compete).

## 10. Team and workstreams (PROPOSED, not confirmed)

- **Statistics lead:** detectors, labels, evaluation design, lead-time analysis.
- **Coder:** FAERS pipeline, NLP pipeline, collection, repository, dashboard.
- **Executor:** drug-name and MedDRA mapping tables, FDA label construction, feature matrix, testing and documentation.
- **Creative member:** lay-term vocabulary, labelling-sample organisation, dashboard design and presentation story.

## 11. Timeline and course deliverables

Presentation dates are not yet known; the runway is about 12 part-time weeks (provisional).

| Phase | Weeks | Work | Gate |
| --- | --- | --- | --- |
| 0 | 1 | Data checks G1–G5, ethics query, confirm roles, decide NLP data option | Go/no-go on data |
| 1 | 2–4 | FAERS pipeline, panel, detectors; FDA label build in parallel | Social data adequacy check |
| 2 | 4–7 | Social collection and NLP; ML models | Validation results |
| 3 | 7–10 | Comparison, controls, lead-time analysis |  |
| 4 | 10–12 | Mode 2 dashboard, final report |  |

Course mapping: proposal = Sections 1–3, 5 overview; poster = rough methodology and dataset; update presentation = preprocessing done and concrete methods; final = results table and dashboard.

## 12. Decision log

| # | Decision | Why |
| --- | --- | --- |
| 1 | Pharmacovigilance, FAERS plus social, parallel pipelines | Independence makes the comparison meaningful |
| 2 | All drugs, no class restriction | Chosen over SSRI/statin designs |
| 3 | ML on FAERS only; social rule-based | Social-to-FDA label matching is noisy |
| 4 | Omega and LDA dropped | Schema mismatch; extra research branch |
| 5 | Primary detector chosen on validation ranking, “earliest” reported as labelled secondary | Earliest-wins rewards the loosest detector |
| 6 | Expanding-window validation | Scarce positives; clean past-only story |
| 7 | Labelling rule with cutoff C and horizon H | Prevents leakage and false “harmless” labels |
| 8 | Social flags use FAERS criteria, distinct users | Comparability; one user is not many patients |
| 9 | Detect at PT, join at (drug, HLT) | Lay-term mapping noise; enables combined ranks |
| 10 | Four-row results table with FAERS-alone row | Attribution of any gain to social media |
| 11 | Data collection details on hold | User decision |
| 12 | FAERS-alone row and the FAERS flag date refer to post-ML output; Union = earlier date, Agreement = later date | The output layer must reflect the full FAERS pipeline; statistical-only flag kept as an ablation reference |

## 13. Open items

1. Gates G1–G5 (data checks): on hold; the user will start these in a separate chat.
2. NLP training data: Option A or B.
3. Presentation dates.
4. Confirm team roles.
5. Verify every UNVERIFIED claim in Section 4.
6. Check Paper 29’s Weibull convention and Paper 17’s full text.
7. Paper 12 swap and the reference set: parked by the user; leave as is for now.

## 14. Reference key (master file numbers)

2 Liu 2026 inhaled asthma FAERS; 3 Jacoby 2026 scoping review; 5 Liu & Chen 2015; 6 Harpaz 2017 multimodal; 8 Dai 2024 MultiADE; 10 Lopes 2026; 12 Khemani 2025; 15 Alomary 2026; 16 Umer 2026; 17 Sun 2026; 19 Xu & Wang 2014; 20 Harpaz 2013 (KDD); 22 Tan 2026 review; 23 van Puijenbroek 2002; 25 Okere 2025; 26 Stegherr 2021; 29 Sauzet 2013; 31 Duh 2016; 36 Tricco 2017 protocol; 39 Kürzinger 2018; 43 Harpaz 2013 (CPT); 44 Nikfarjam 2015; 45 Shoults 2023; 46 Oyebode & Orji 2023; 47 Desai 2022; 48 Nikfarjam 2019; 50 Golder 2024; 53 Weaver 2008; 57 Lerch 2015; 58 Pierce 2017; 59 Li 2020; 61 Battini 2024; 66 Sun 2025 IDH inhibitors; 67 Seabroke 2016.

**Selected papers tracked from the triage and not cited above:** Paper 1 (Mao 2025, FAERS descriptive analysis with ROR, PRR, BCPNN, MGPS: template for the descriptive reporting analysis and detector set); Paper 7 (Li 2024, methodological review of ML/DL for ADE extraction: background for the classical CRF and SVM steps, DL parts excluded); Paper 11 (Gao 2026, FAERS immunotherapy analysis with demographic subgroups, which its authors label hypothesis-generating); Paper 18 (Haider 2026: Isolation Forest only); Paper 21 (Tan 2025: EBGM covers the two-gamma model, zero-inflated LRT is an extension, HDP and general-gamma are future work).
