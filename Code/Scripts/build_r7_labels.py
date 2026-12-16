#!/usr/bin/env python3
"""build_r7_labels.py - R7 Label Builder (Appendix A4 & WI-05 Step 1).

Implements the locked R7 labeling rule for candidate panel rows:
  - Row = (drug_key, pt_key, qidx) with cumulative a >= 3
  - Excludes X: drug keys and excluded administrative PTs
  - Positive (label=1, reason='positive'): FDA action known at cutoff C (action_qidx <= C)
    and observation quarter is strictly before action (qidx < action_qidx), ANY lag.
  - Excluded post-action (label=-1, reason='excluded_post_action'): observation at or after action (qidx >= action_qidx).
  - Negative (label=0, reason='negative'): no FDA action by C, and qidx <= C - H.
  - Excluded buffer (label=-1, reason='excluded_buffer'): no FDA action by C, but qidx in (C - H, C].

Saves label tables with 'reason' column for H in [4, 8, 12] to Code/labels/r7_labels_H{H}.parquet.
Streams directly to Parquet with DuckDB for maximum speed and minimal RAM.
Asserts:
  - No row at or after an action is labeled positive or negative.
  - A pair actioned after C has only negative or excluded rows.
"""
import time
from pathlib import Path
import duckdb


def build_r7_labels_for_H(con, panel_path, actions_path, excl_path, out_parquet, C=8099, H=8, min_a=3):
    print(f"\nBuilding R7 labels for C={C} (2024Q4), H={H} quarters...")
    t0 = time.time()

    query = f"""
    COPY (
        WITH actions AS (
            SELECT 
                drug_key::VARCHAR AS drug_key,
                pt_key::VARCHAR AS pt_key,
                pair_id,
                action_id,
                first_doc_qidx::INT AS action_qidx
            FROM read_csv_auto('{actions_path.as_posix()}')
        ),
        excl AS (
            SELECT pt_key::VARCHAR AS pt_key
            FROM read_csv_auto('{excl_path.as_posix()}')
            WHERE keep_exclude = 'exclude'
        ),
        panel AS (
            SELECT 
                drug_key::VARCHAR AS drug_key,
                pt_key::VARCHAR AS pt_key,
                qidx::INT AS qidx,
                a::INT AS a
            FROM read_parquet('{panel_path.as_posix()}')
            WHERE a >= {min_a}
              AND drug_key NOT LIKE 'X:%'
              AND pt_key NOT IN (SELECT pt_key FROM excl)
              AND qidx <= {C}
        )
        SELECT 
            p.drug_key,
            p.pt_key,
            p.qidx,
            p.a,
            act.pair_id,
            act.action_id,
            act.action_qidx,
            CASE 
                WHEN act.action_qidx IS NOT NULL AND act.action_qidx <= {C} AND p.qidx < act.action_qidx 
                    THEN 1
                WHEN (act.action_qidx IS NULL OR act.action_qidx > {C}) AND p.qidx <= ({C} - {H})
                    THEN 0
                ELSE -1
            END AS label,
            CASE 
                WHEN act.action_qidx IS NOT NULL AND act.action_qidx <= {C} AND p.qidx < act.action_qidx 
                    THEN 'positive'
                WHEN act.action_qidx IS NOT NULL AND act.action_qidx <= {C} AND p.qidx >= act.action_qidx 
                    THEN 'excluded_post_action'
                WHEN (act.action_qidx IS NULL OR act.action_qidx > {C}) AND p.qidx <= ({C} - {H})
                    THEN 'negative'
                ELSE 'excluded_buffer'
            END AS reason
        FROM panel p
        LEFT JOIN actions act ON p.drug_key = act.drug_key AND p.pt_key = act.pt_key
    ) TO '{out_parquet.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD);
    """
    con.execute(query)
    elapsed = time.time() - t0

    # Fast assertions via DuckDB SQL
    post_count = con.execute(f"SELECT COUNT(1) FROM read_parquet('{out_parquet.as_posix()}') WHERE reason = 'excluded_post_action' AND label >= 0").fetchone()[0]
    assert post_count == 0, f"Violation: {post_count} post-action rows labeled >= 0!"

    invalid_pos = con.execute(f"SELECT COUNT(1) FROM read_parquet('{out_parquet.as_posix()}') WHERE label = 1 AND qidx >= action_qidx").fetchone()[0]
    assert invalid_pos == 0, f"Violation: {invalid_pos} positive rows at or after action!"

    invalid_after_c = con.execute(f"SELECT COUNT(1) FROM read_parquet('{out_parquet.as_posix()}') WHERE action_qidx > {C} AND label = 1").fetchone()[0]
    assert invalid_after_c == 0, f"Violation: {invalid_after_c} positive rows for actions after C!"

    summary = con.execute(f"""
        SELECT 
            COUNT(1) as total_rows,
            COUNT(CASE WHEN label = 1 THEN 1 END) as pos_rows,
            COUNT(CASE WHEN label = 0 THEN 1 END) as neg_rows,
            COUNT(CASE WHEN reason = 'excluded_post_action' THEN 1 END) as post_action_rows,
            COUNT(CASE WHEN reason = 'excluded_buffer' THEN 1 END) as buffer_rows
        FROM read_parquet('{out_parquet.as_posix()}')
    """).df().iloc[0]

    print(f"  Exported in {elapsed:.2f}s:")
    print(f"    Total rows:       {summary['total_rows']:,}")
    print(f"    Positives:        {summary['pos_rows']:,}")
    print(f"    Negatives:        {summary['neg_rows']:,}")
    print(f"    Post-action:      {summary['post_action_rows']:,}")
    print(f"    Buffer excluded:  {summary['buffer_rows']:,}")
    print(f"    File size:        {out_parquet.stat().st_size / (1024*1024):.1f} MB")


def main():
    root = Path(__file__).resolve().parents[2]
    code_dir = root / "Code"
    panel_path = code_dir / "FAERSpanel" / "panel_PS_all.parquet"
    actions_path = code_dir / "labels" / "fda_confirmed_pairs_v2.csv"
    excl_path = code_dir / "Norm" / "pt_exclusion_list.csv"
    labels_dir = code_dir / "labels"

    print("=" * 70)
    print("WI-05 Step 1: Building R7 Labels (Appendix A4)")
    print("=" * 70)

    con = duckdb.connect()
    con.execute("PRAGMA memory_limit='8GB'")
    con.execute("PRAGMA threads=4")

    for H in [4, 8, 12]:
        out_parquet = labels_dir / f"r7_labels_H{H}.parquet"
        build_r7_labels_for_H(con, panel_path, actions_path, excl_path, out_parquet, C=8099, H=H, min_a=3)

    print("\n[PASS] All R7 label tables generated and assertions verified.")
    print("=" * 70)


if __name__ == "__main__":
    main()
