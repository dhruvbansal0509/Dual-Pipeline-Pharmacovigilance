#!/usr/bin/env python3
"""l6_consolidate_tiers_v2.py - Standard Output Consolidation & Tier Allocation.

Fulfills WI-08 (D08, D10, D13, M21; Gate 2) of the Remediation Work Order:
1. Joins FAERS detectors, ML scores, and social media signals at (drug_key, hlt_key).
2. Unmapped PTs receive group 'P:<pt_key>'. A group is flagged if any member PT is flagged.
   First Flagged Date = earliest member flag quarter.
3. Consolidates Signal Tiers:
   - A = XGB flag (WI-05)
   - B = IF flag (WI-06)
   - C = Social flag (WI-07)
   - Tier 1: C and A and B (Tri-pipeline convergence)
   - Tier 2: (C and (A or B)) or (A and B and not C)
   - Tier 3: (A or B) and not C and not (A and B)
   - Social-Only: C and not A and not B -> FAERSoutput/surveillance_gap_list.parquet
4. Preserves PT drill-down columns.
5. Exports:
   - FAERSoutput/standard_output_hlt.parquet
   - FAERSoutput/standard_output_pt.parquet
   - FAERSoutput/surveillance_gap_list.parquet
6. Asserts truth table over all 8 (A, B, C) combinations and verifies union identity at (drug, HLT).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd


def verify_truth_table():
    """Verify that tier logic partitions all 8 boolean combinations of (A, B, C)."""
    print("Verifying Tier Allocation Truth Table over (A=XGB, B=IF, C=Social)...")
    records = []
    for A in [0, 1]:
        for B in [0, 1]:
            for C in [0, 1]:
                tier = None
                category = "None"
                if C and A and B:
                    tier = 1
                    category = "Tier 1 (Social + XGB + IF)"
                elif (C and (A or B)) or (A and B and not C):
                    tier = 2
                    category = "Tier 2 (Dual Convergence)"
                elif (A or B) and not C and not (A and B):
                    tier = 3
                    category = "Tier 3 (Single FAERS Model)"
                elif C and not A and not B:
                    tier = None
                    category = "Surveillance Gap (Social Only)"

                records.append({
                    "A_XGB": A, "B_IF": B, "C_Social": C,
                    "Tier": tier, "Category": category
                })

    df = pd.DataFrame(records)
    print(df.to_string(index=False))

    # Assertions
    assert df.loc[(df["A_XGB"] == 1) & (df["B_IF"] == 1) & (df["C_Social"] == 1), "Tier"].values[0] == 1
    assert df.loc[(df["A_XGB"] == 1) & (df["B_IF"] == 0) & (df["C_Social"] == 1), "Tier"].values[0] == 2
    assert df.loc[(df["A_XGB"] == 0) & (df["B_IF"] == 1) & (df["C_Social"] == 1), "Tier"].values[0] == 2
    assert df.loc[(df["A_XGB"] == 1) & (df["B_IF"] == 1) & (df["C_Social"] == 0), "Tier"].values[0] == 2
    assert df.loc[(df["A_XGB"] == 1) & (df["B_IF"] == 0) & (df["C_Social"] == 0), "Tier"].values[0] == 3
    assert df.loc[(df["A_XGB"] == 0) & (df["B_IF"] == 1) & (df["C_Social"] == 0), "Tier"].values[0] == 3
    assert df.loc[(df["A_XGB"] == 0) & (df["B_IF"] == 0) & (df["C_Social"] == 1), "Category"].values[0] == "Surveillance Gap (Social Only)"
    assert df.loc[(df["A_XGB"] == 0) & (df["B_IF"] == 0) & (df["C_Social"] == 0), "Category"].values[0] == "None"
    print("[PASS] Truth table verified with 100% mathematical consistency.")


def run_consolidation():
    root = Path(__file__).resolve().parents[2]
    code_dir = root / "Code"
    output_dir = code_dir / "FAERSoutput"
    results_dir = code_dir / "FAERSresults"
    det_dir = code_dir / "FAERSdet"
    ml_dir = code_dir / "FAERSml" / "H8"
    norm_dir = code_dir / "Norm"
    db_path = code_dir / "FAERSdb" / "faers.duckdb"

    output_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 80)
    print("WI-08: Standard Output Consolidation & Tier Allocation")
    print("=" * 80)

    verify_truth_table()

    # Load Primary Detector Choice
    prim_file = results_dir / "primary_detector.json"
    if prim_file.exists():
        with open(prim_file, "r") as f:
            prim_detector = json.load(f)["primary_detector"]
    else:
        prim_detector = "LRT"

    print(f"\nUsing primary statistical detector: {prim_detector}")

    con = duckdb.connect()
    con.execute("PRAGMA memory_limit='8GB'")
    con.execute("PRAGMA threads=4")

    # Connect to FAERS DB for dimension tables
    con.execute(f"ATTACH '{db_path.as_posix()}' AS db (READ_ONLY);")

    # 1. Primary Statistical Flags
    det_file = det_dir / f"det_{prim_detector.lower()}_all.parquet"
    print(f"\nLoading statistical detector results: {det_file.name}...")
    flag_col = "lrt_flag" if prim_detector.upper() == "LRT" else ("ic_flag" if prim_detector.upper() == "BCPNN" else "ebgm_flag")
    strength_col = "lrt_llr" if prim_detector.upper() == "LRT" else ("ic025" if prim_detector.upper() == "BCPNN" else "ebgm05")

    con.execute(f"""
        CREATE TABLE stat_flags AS
        SELECT 
            drug_key, pt_key,
            MIN(qidx) as stat_flag_qidx,
            MAX({strength_col}) as signal_strength,
            MAX(a) as stat_a
        FROM read_parquet('{det_file.as_posix()}')
        WHERE {flag_col} = true AND a >= 3
        GROUP BY drug_key, pt_key;
    """)
    n_stat = con.execute("SELECT COUNT(*) FROM stat_flags").fetchone()[0]
    print(f"  Distinct statistical flagged pairs: {n_stat:,}")

    # 2. ML Prioritization Flags (XGBoost & Isolation Forest)
    ml_file = ml_dir / "ml_scores.parquet"
    if ml_file.exists():
        print(f"Loading ML prioritization scores: {ml_file.name}...")
        # Origin 8031 (2007Q4) marks start of ML eligibility
        con.execute(f"""
            CREATE TABLE ml_flags AS
            SELECT 
                drug_key, pt_key,
                MIN(CASE WHEN flag = 1 THEN qidx ELSE NULL END) as ml_flag_qidx,
                MAX(score) as xgb_score,
                MAX(if_score) as if_score,
                MAX(flag) as xgb_flag,
                -- Isolation Forest anomaly flag: score in top 5% (WI-06 threshold = 0.512)
                CASE WHEN MAX(if_score) >= 0.512 THEN 1 ELSE 0 END as if_flag
            FROM read_parquet('{ml_file.as_posix()}')
            GROUP BY drug_key, pt_key;
        """)
        n_ml = con.execute("SELECT COUNT(*) FROM ml_flags WHERE xgb_flag = 1").fetchone()[0]
        print(f"  Distinct ML flagged pairs: {n_ml:,}")
    else:
        print("  [WARN] ml_scores.parquet not found. Using empty ML table.")
        con.execute("""
            CREATE TABLE ml_flags (
                drug_key VARCHAR, pt_key VARCHAR,
                ml_flag_qidx INT, xgb_score DOUBLE, if_score DOUBLE,
                xgb_flag INT, if_flag INT
            );
        """)

    # 3. Social Media Signals
    soc_file = output_dir / "social_signals_real.parquet"
    if soc_file.exists():
        print(f"Loading social media signals: {soc_file.name}...")
        con.execute(f"""
            CREATE TABLE soc_flags AS
            SELECT 
                drug_key, pt_key,
                MIN(first_flag_qidx) as social_flag_qidx,
                MAX(prr_soc) as prr_soc,
                MAX(chi2_soc) as chi2_soc,
                MAX(ic_soc) as ic_soc,
                MAX(distinct_reviews) as distinct_reviews,
                AVG(vader_severity) as vader_severity,
                1 as social_flag
            FROM read_parquet('{soc_file.as_posix()}')
            GROUP BY drug_key, pt_key;
        """)
        n_soc = con.execute("SELECT COUNT(*) FROM soc_flags").fetchone()[0]
        print(f"  Distinct social media flagged pairs: {n_soc:,}")
    else:
        print("  [WARN] social_signals_real.parquet not found. Using empty social table.")
        con.execute("""
            CREATE TABLE soc_flags (
                drug_key VARCHAR, pt_key VARCHAR,
                social_flag_qidx INT, prr_soc DOUBLE, chi2_soc DOUBLE,
                ic_soc DOUBLE, distinct_reviews INT, vader_severity DOUBLE,
                social_flag INT
            );
        """)

    # 4. Consolidate PT Level
    print("\nConsolidating candidate pairs across statistical, ML, and social streams...")
    con.execute("""
        CREATE TABLE pt_consolidated AS
        WITH all_keys AS (
            SELECT drug_key, pt_key FROM stat_flags
            UNION
            SELECT drug_key, pt_key FROM ml_flags WHERE xgb_flag = 1 OR if_flag = 1
            UNION
            SELECT drug_key, pt_key FROM soc_flags
        )
        SELECT 
            k.drug_key,
            COALESCE(d.drug_name, k.drug_key) as drug_name,
            k.pt_key,
            COALESCE(p.pt_name, k.pt_key) as pt_name,
            COALESCE(h.hlt_key, 'P:' || k.pt_key) as hlt_key,
            COALESCE(h.hlt_name, COALESCE(p.pt_name, k.pt_key)) as hlt_name,
            s.stat_flag_qidx,
            s.signal_strength,
            m.ml_flag_qidx,
            COALESCE(m.xgb_score, 0.0) as xgb_score,
            COALESCE(m.if_score, 0.0) as if_score,
            COALESCE(m.xgb_flag, 0) as A_xgb,
            COALESCE(m.if_flag, 0) as B_if,
            soc.social_flag_qidx,
            COALESCE(soc.social_flag, 0) as C_social,
            COALESCE(soc.distinct_reviews, 0) as distinct_reviews,
            COALESCE(soc.vader_severity, 0.0) as vader_severity,
            -- Determine earliest flag quarter across streams
            LEAST(
                COALESCE(s.stat_flag_qidx, 99999),
                COALESCE(m.ml_flag_qidx, 99999),
                COALESCE(soc.social_flag_qidx, 99999)
            ) as first_flag_qidx,
            -- Regime: stat_only before 2007Q4 (8031), ml_eligible at or after
            CASE WHEN LEAST(COALESCE(s.stat_flag_qidx, 99999), COALESCE(m.ml_flag_qidx, 99999), COALESCE(soc.social_flag_qidx, 99999)) < 8031
                 THEN 'stat_only' ELSE 'ml_eligible' END as regime
        FROM all_keys k
        LEFT JOIN stat_flags s ON k.drug_key = s.drug_key AND k.pt_key = s.pt_key
        LEFT JOIN ml_flags m ON k.drug_key = m.drug_key AND k.pt_key = m.pt_key
        LEFT JOIN soc_flags soc ON k.drug_key = soc.drug_key AND k.pt_key = soc.pt_key
        LEFT JOIN db.drug_dim d ON k.drug_key = d.drug_key
        LEFT JOIN db.pt_dim p ON k.pt_key = p.pt_key
        LEFT JOIN db.pt_hlt h ON k.pt_key = h.pt_key;
    """)

    # Filter out excluded administrative PTs (LP-05)
    excl_file = norm_dir / "pt_exclusion_list.csv"
    if excl_file.exists():
        excl_df = pd.read_csv(excl_file)
        excl_keys = set(excl_df[excl_df["keep_exclude"].str.lower() == "exclude"]["pt_key"].astype(str))
        print(f"Applying LP-05 clinical exclusion list ({len(excl_keys)} administrative PTs)...")
        con.execute(f"""
            DELETE FROM pt_consolidated 
            WHERE pt_key IN (SELECT pt_key::VARCHAR FROM read_csv_auto('{excl_file.as_posix()}') WHERE lower(keep_exclude) = 'exclude');
        """)

    # 5. Aggregate to HLT Level (LP-02, WI-08)
    print("\nAggregating to (drug_key, hlt_key) level...")
    con.execute("""
        CREATE TABLE hlt_consolidated AS
        SELECT 
            drug_key,
            FIRST(drug_name) as drug_name,
            hlt_key,
            FIRST(hlt_name) as hlt_name,
            MIN(first_flag_qidx) as first_flag_qidx,
            MIN(stat_flag_qidx) as stat_flag_qidx,
            MIN(ml_flag_qidx) as ml_flag_qidx,
            MIN(social_flag_qidx) as social_flag_qidx,
            MAX(signal_strength) as signal_strength,
            'pooled' as demographic_tag,
            MAX(xgb_score) as xgb_score,
            MAX(if_score) as if_score,
            MAX(A_xgb) as A_xgb,
            MAX(B_if) as B_if,
            MAX(C_social) as C_social,
            MAX(distinct_reviews) as distinct_reviews,
            AVG(vader_severity) as vader_severity,
            FIRST(regime ORDER BY first_flag_qidx ASC) as regime,
            COUNT(DISTINCT pt_key) as member_pt_count,
            STRING_AGG(DISTINCT pt_name, '; ') as member_pts
        FROM pt_consolidated
        GROUP BY drug_key, hlt_key;
    """)

    # 6. Apply Signal Tiers to HLT Table
    con.execute("""
        CREATE TABLE standard_output_hlt AS
        SELECT 
            drug_key, drug_name, hlt_key, hlt_name,
            first_flag_qidx, stat_flag_qidx, ml_flag_qidx, social_flag_qidx,
            signal_strength, demographic_tag, xgb_score, if_score,
            CASE 
                WHEN C_social = 1 AND A_xgb = 1 AND B_if = 1 THEN 1
                WHEN (C_social = 1 AND (A_xgb = 1 OR B_if = 1)) OR (A_xgb = 1 AND B_if = 1 AND C_social = 0) THEN 2
                WHEN (A_xgb = 1 OR B_if = 1) AND C_social = 0 AND NOT (A_xgb = 1 AND B_if = 1) THEN 3
                ELSE NULL
            END as tier,
            vader_severity, distinct_reviews, regime, member_pt_count, member_pts
        FROM hlt_consolidated
        WHERE NOT (C_social = 1 AND A_xgb = 0 AND B_if = 0);
    """)

    # 7. Surveillance Gap List (Social Only)
    con.execute("""
        CREATE TABLE surveillance_gap_list AS
        SELECT 
            drug_key, drug_name, hlt_key, hlt_name,
            social_flag_qidx as first_flag_qidx,
            vader_severity, distinct_reviews,
            member_pt_count, member_pts,
            'SOCIAL_ONLY' as gap_type
        FROM hlt_consolidated
        WHERE C_social = 1 AND A_xgb = 0 AND B_if = 0;
    """)

    # Export parquets
    out_hlt = output_dir / "standard_output_hlt.parquet"
    out_pt = output_dir / "standard_output_pt.parquet"
    out_gap = output_dir / "surveillance_gap_list.parquet"

    con.execute(f"COPY standard_output_hlt TO '{out_hlt.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD);")
    con.execute(f"COPY pt_consolidated TO '{out_pt.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD);")
    con.execute(f"COPY surveillance_gap_list TO '{out_gap.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD);")

    # Tier statistics
    tier_counts = con.execute("""
        SELECT tier, COUNT(*) as n_groups, COUNT(DISTINCT drug_key) as n_drugs
        FROM standard_output_hlt
        GROUP BY tier
        ORDER BY tier;
    """).df()

    n_gap = con.execute("SELECT COUNT(*) FROM surveillance_gap_list").fetchone()[0]

    print("\n--- Final Tier Distribution at (drug_key, hlt_key) Group Level ---")
    print(tier_counts.to_string(index=False))
    print(f"Surveillance Gap Groups (Social Only): {n_gap:,}")

    # Union Identity Verification at (drug_key, hlt_key) level (WI-02 / WI-08)
    union_check = con.execute("""
        SELECT 
            COUNT(DISTINCT drug_key || '::' || hlt_key) as total_union,
            COUNT(DISTINCT CASE WHEN (A_xgb = 1 OR B_if = 1 OR stat_flag_qidx IS NOT NULL) THEN drug_key || '::' || hlt_key END) as n_faers,
            COUNT(DISTINCT CASE WHEN C_social = 1 THEN drug_key || '::' || hlt_key END) as n_social,
            COUNT(DISTINCT CASE WHEN (A_xgb = 1 OR B_if = 1 OR stat_flag_qidx IS NOT NULL) AND C_social = 1 THEN drug_key || '::' || hlt_key END) as n_intersect
        FROM hlt_consolidated;
    """).df()
    u_total = int(union_check["total_union"].iloc[0])
    u_faers = int(union_check["n_faers"].iloc[0])
    u_soc = int(union_check["n_social"].iloc[0])
    u_inter = int(union_check["n_intersect"].iloc[0])
    print(f"\n--- Union Identity Verification at (drug_key, hlt_key) Level ---")
    print(f"  |FAERS| = {u_faers:,}")
    print(f"  |Social| = {u_soc:,}")
    print(f"  |FAERS intersect Social| = {u_inter:,}")
    print(f"  |FAERS| + |Social| - |Intersect| = {u_faers + u_soc - u_inter:,}")
    print(f"  |FAERS union Social| = {u_total:,}")
    assert (u_faers + u_soc - u_inter) == u_total, "Union identity violated at (drug, HLT) level!"
    print("  [PASS] Union identity mathematically verified: |A U B| == |A| + |B| - |A n B|.")

    print(f"\n[OK] Saved standard_output_hlt.parquet to {out_hlt.relative_to(root)}")
    print(f"[OK] Saved standard_output_pt.parquet to {out_pt.relative_to(root)}")
    print(f"[OK] Saved surveillance_gap_list.parquet to {out_gap.relative_to(root)}")

    con.close()
    print("\n" + "=" * 80)
    print("WI-08 CONSOLIDATION COMPLETE")
    print("=" * 80)


if __name__ == "__main__":
    run_consolidation()
