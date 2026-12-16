#!/usr/bin/env python3
"""compute_l4_asof.py - Generates temporal, clinical, and subgroup enrichment features strictly as of t.

Fulfills WI-04 of the Remediation Work Order (M10-M14):
1. drug_age_q: t minus first quarter drug appears in FAERS
2. drug_age_censored: 1 if first seen in 2004Q1 or 2004Q2 (marketed pre-2004)
3. vol_ratio_first8q: volume in first 8q vs next 4q (only if drug_age_q >= 12, else NaN)
4. velocity_4q: a_t - a_{t-4}
5. acceleration_4q: (a_t - a_{t-4}) - (a_{t-4} - a_{t-8})
6. serious_pct, death_pct, hosp_pct: cumulative outcomes as of t
7. onset_median_days, onset_n, onset_available: onset latency as of t
8. occp_md_share, occp_ph_share, occp_cn_share, occp_ot_share: reporter mix as of t
9. dechal_pos_share, rechal_pos_share: dechallenge/rechallenge as of t
10. n_strata_flagged, max_stratum_prr, demographic_tag: joined from prr_ror_strata.parquet

Excludes:
- drug_key LIKE 'X:%'
- PTs from Norm/pt_exclusion_list.csv with keep_exclude = 'exclude'
Outputs:
- Code/FAERSdet/enrich_asof.parquet
"""
import time
from pathlib import Path
import duckdb


def main():
    root = Path(__file__).resolve().parents[2]
    code_dir = root / "Code"
    db_path = code_dir / "FAERSdb" / "faers.duckdb"
    panel_path = code_dir / "FAERSpanel" / "panel_PS_all.parquet"
    strata_path = code_dir / "FAERSdet" / "prr_ror_strata.parquet"
    excl_path = code_dir / "Norm" / "pt_exclusion_list.csv"
    out_path = code_dir / "FAERSdet" / "enrich_asof.parquet"

    print("=" * 70)
    print("WI-04: Computing L4 Multi-Dimensional Features Strictly As-Of t")
    print("=" * 70)

    con = duckdb.connect(str(db_path), read_only=True)
    con.execute("PRAGMA memory_limit='10GB'")
    con.execute("PRAGMA threads=4")

    t0 = time.time()

    # Step 1: Precompute drug first-seen quarter and first 8-quarter volume
    print("Step 1: Calculating drug age and launch volume trajectory...")
    con.execute("""
        CREATE TEMPORARY TABLE drug_first_seen AS
        SELECT 
            rd.drug_key,
            MIN(ci.q_start) AS first_qidx,
            CASE WHEN MIN(ci.q_start) <= 8017 THEN 1 ELSE 0 END AS drug_age_censored
        FROM case_intervals ci
        JOIN rep_drug_norm rd ON ci.rid = rd.rid AND rd.role_cod = 'PS'
        WHERE rd.drug_key NOT LIKE 'X:%'
        GROUP BY rd.drug_key;

        CREATE TEMPORARY TABLE drug_meta AS
        SELECT 
            dfs.drug_key,
            dfs.first_qidx,
            dfs.drug_age_censored,
            COUNT(DISTINCT CASE WHEN ci.q_start < dfs.first_qidx + 8 THEN ci.caseid END) AS vol_first8q,
            COUNT(DISTINCT CASE WHEN ci.q_start >= dfs.first_qidx + 8 AND ci.q_start < dfs.first_qidx + 12 THEN ci.caseid END) AS vol_next4q
        FROM drug_first_seen dfs
        JOIN rep_drug_norm rd ON dfs.drug_key = rd.drug_key AND rd.role_cod = 'PS'
        JOIN case_intervals ci ON rd.rid = ci.rid
        GROUP BY dfs.drug_key, dfs.first_qidx, dfs.drug_age_censored;
    """)

    # Step 2: Precompute quarterly outcomes and onset aggregated by (drug_key, pt_key, q_start)
    print("Step 2: Pre-aggregating clinical outcomes, reporter mix, and onset latency...")
    con.execute("""
        CREATE TEMPORARY TABLE cell_quarterly AS
        SELECT 
            rd.drug_key,
            rp.pt_key,
            ci.q_start,
            COUNT(1) AS n_rep,
            SUM(rf.any_serious) AS n_serious,
            SUM(rf.outc_de) AS n_death,
            SUM(rf.outc_ho) AS n_hosp,
            SUM(CASE WHEN rf.occp_cod = 'MD' THEN 1 ELSE 0 END) AS n_md,
            SUM(CASE WHEN rf.occp_cod = 'PH' THEN 1 ELSE 0 END) AS n_ph,
            SUM(CASE WHEN rf.occp_cod = 'CN' THEN 1 ELSE 0 END) AS n_cn,
            SUM(CASE WHEN rf.occp_cod = 'OT' THEN 1 ELSE 0 END) AS n_ot,
            SUM(CASE WHEN rd.dechal = 'Y' THEN 1 ELSE 0 END) AS n_dechal_pos,
            SUM(CASE WHEN rd.dechal IN ('Y', 'N') THEN 1 ELSE 0 END) AS n_dechal_eval,
            SUM(CASE WHEN rd.rechal = 'Y' THEN 1 ELSE 0 END) AS n_rechal_pos,
            SUM(CASE WHEN rd.rechal IN ('Y', 'N') THEN 1 ELSE 0 END) AS n_rechal_eval
        FROM rep_drug_norm rd
        JOIN rep_pt_norm rp ON rd.rid = rp.rid
        JOIN rep_features rf ON rd.rid = rf.rid
        JOIN case_intervals ci ON rd.rid = ci.rid
        WHERE rd.role_cod = 'PS'
          AND rd.drug_key NOT LIKE 'X:%'
        GROUP BY rd.drug_key, rp.pt_key, ci.q_start;
    """)

    # Step 3: Pre-aggregate onset latency by (drug_key, pt_key)
    print("Step 3: Calculating median onset latency as of t...")
    con.execute("""
        CREATE TEMPORARY TABLE onset_summary AS
        SELECT 
            rd.drug_key,
            rp.pt_key,
            COUNT(rdo.onset_days) AS onset_n,
            MEDIAN(rdo.onset_days) AS onset_median_days
        FROM rep_drug_norm rd
        JOIN rep_pt_norm rp ON rd.rid = rp.rid
        JOIN rep_drug_onset rdo ON rd.rid = rdo.rid AND rd.drug_seq = rdo.drug_seq
        WHERE rd.role_cod = 'PS'
          AND rd.drug_key NOT LIKE 'X:%'
          AND rdo.onset_days >= 0 AND rdo.onset_days <= 730
        GROUP BY rd.drug_key, rp.pt_key;
    """)

    # Step 4: Pre-aggregate stratum flags from prr_ror_strata.parquet
    print("Step 4: Integrating subgroup flags and demographic tags...")
    con.execute(f"""
        CREATE TEMPORARY TABLE strata_summary AS
        SELECT 
            drug_key,
            pt_key,
            qidx,
            COUNT(DISTINCT stratum) AS n_strata_flagged,
            MAX(prr) AS max_stratum_prr,
            FIRST(stratum ORDER BY prr DESC) AS demographic_tag
        FROM read_parquet('{strata_path.as_posix()}')
        WHERE prr_flag = 1
        GROUP BY drug_key, pt_key, qidx;
    """)

    # Step 5: Master Join with panel_PS_all.parquet, applying velocity and cumulative metrics
    print("Step 5: Synthesizing master feature table and exporting to parquet...")
    
    panel_p = panel_path.as_posix().replace("'", "''")
    excl_p = excl_path.as_posix().replace("'", "''")

    master_query = f"""
    COPY (
        WITH base_panel AS (
            SELECT 
                p.drug_key,
                p.pt_key,
                p.qidx,
                p.a,
                LAG(p.a, 4) OVER (PARTITION BY p.drug_key, p.pt_key ORDER BY p.qidx) AS a_lag4,
                LAG(p.a, 8) OVER (PARTITION BY p.drug_key, p.pt_key ORDER BY p.qidx) AS a_lag8
            FROM read_parquet('{panel_p}') p
            WHERE p.drug_key NOT LIKE 'X:%'
              AND p.pt_key NOT IN (SELECT pt_key FROM read_csv_auto('{excl_p}') WHERE keep_exclude = 'exclude')
        ),
        panel_velocity AS (
            SELECT 
                b.drug_key,
                b.pt_key,
                b.qidx,
                b.a,
                b.a - COALESCE(b.a_lag4, 0) AS velocity_4q,
                (b.a - COALESCE(b.a_lag4, 0)) - (COALESCE(b.a_lag4, 0) - COALESCE(b.a_lag8, 0)) AS acceleration_4q
            FROM base_panel b
        ),
        cum_outcomes AS (
            SELECT 
                cq.drug_key,
                cq.pt_key,
                cq.q_start AS qidx,
                SUM(cq.n_serious) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_serious,
                SUM(cq.n_death) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_death,
                SUM(cq.n_hosp) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_hosp,
                SUM(cq.n_md) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_md,
                SUM(cq.n_ph) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_ph,
                SUM(cq.n_cn) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_cn,
                SUM(cq.n_ot) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_ot,
                SUM(cq.n_dechal_pos) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_dechal_pos,
                SUM(cq.n_dechal_eval) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_dechal_eval,
                SUM(cq.n_rechal_pos) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_rechal_pos,
                SUM(cq.n_rechal_eval) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_rechal_eval,
                SUM(cq.n_rep) OVER (PARTITION BY cq.drug_key, cq.pt_key ORDER BY cq.q_start) AS cum_reports
            FROM cell_quarterly cq
        )
        SELECT 
            pv.drug_key,
            pv.pt_key,
            pv.qidx,
            pv.a,
            pv.velocity_4q,
            pv.acceleration_4q,
            
            -- Drug Age & Weber Spike Trajectory
            pv.qidx - dm.first_qidx AS drug_age_q,
            dm.drug_age_censored,
            CASE WHEN (pv.qidx - dm.first_qidx) >= 12 AND dm.vol_next4q > 0 
                 THEN dm.vol_first8q / dm.vol_next4q 
                 ELSE NULL END AS vol_ratio_first8q,

            -- Outcomes (strictly as of t)
            CAST(COALESCE(co.cum_serious, 0) AS DOUBLE) / pv.a AS serious_pct,
            CAST(COALESCE(co.cum_death, 0) AS DOUBLE) / pv.a AS death_pct,
            CAST(COALESCE(co.cum_hosp, 0) AS DOUBLE) / pv.a AS hosp_pct,

            -- Reporter Mix (strictly as of t)
            CAST(COALESCE(co.cum_md, 0) AS DOUBLE) / pv.a AS occp_md_share,
            CAST(COALESCE(co.cum_ph, 0) AS DOUBLE) / pv.a AS occp_ph_share,
            CAST(COALESCE(co.cum_cn, 0) AS DOUBLE) / pv.a AS occp_cn_share,
            CAST(COALESCE(co.cum_ot, 0) AS DOUBLE) / pv.a AS occp_ot_share,

            -- Dechal / Rechal
            CASE WHEN COALESCE(co.cum_dechal_eval, 0) > 0 
                 THEN CAST(co.cum_dechal_pos AS DOUBLE) / co.cum_dechal_eval 
                 ELSE NULL END AS dechal_pos_share,
            CASE WHEN COALESCE(co.cum_rechal_eval, 0) > 0 
                 THEN CAST(co.cum_rechal_pos AS DOUBLE) / co.cum_rechal_eval 
                 ELSE NULL END AS rechal_pos_share,

            -- Onset
            os.onset_median_days,
            COALESCE(os.onset_n, 0) AS onset_n,
            CASE WHEN COALESCE(os.onset_n, 0) >= 3 THEN 1 ELSE 0 END AS onset_available,

            -- Subgroup Disproportionality Integration
            COALESCE(ss.n_strata_flagged, 0) AS n_strata_flagged,
            COALESCE(ss.max_stratum_prr, 0.0) AS max_stratum_prr,
            COALESCE(ss.demographic_tag, 'none') AS demographic_tag

        FROM panel_velocity pv
        LEFT JOIN drug_meta dm ON pv.drug_key = dm.drug_key
        LEFT JOIN cum_outcomes co ON pv.drug_key = co.drug_key AND pv.pt_key = co.pt_key AND pv.qidx = co.qidx
        LEFT JOIN onset_summary os ON pv.drug_key = os.drug_key AND pv.pt_key = os.pt_key
        LEFT JOIN strata_summary ss ON pv.drug_key = ss.drug_key AND pv.pt_key = ss.pt_key AND pv.qidx = ss.qidx
    ) TO '{out_path.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD);
    """

    con.execute(master_query)
    elapsed = time.time() - t0

    # Summary
    con_check = duckdb.connect()
    cnt = con_check.execute(f"SELECT COUNT(1) FROM read_parquet('{out_path.as_posix()}')").fetchone()[0]
    n_pairs = con_check.execute(f"SELECT COUNT(DISTINCT (drug_key, pt_key)) FROM read_parquet('{out_path.as_posix()}')").fetchone()[0]

    print(f"\n[OK] Generated {out_path.relative_to(root)}")
    print(f"  Total enriched rows:  {cnt:,}")
    print(f"  Distinct pairs:       {n_pairs:,}")
    print(f"  Total elapsed time:   {elapsed:.2f} seconds")
    print("=" * 70)


if __name__ == "__main__":
    main()
