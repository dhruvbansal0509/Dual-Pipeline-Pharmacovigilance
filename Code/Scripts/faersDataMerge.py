"""
faersDataMerge.py  (L2 PREP, step 6)

Original: one giant wide CSV (demo x drug x reaction x outcomes) loaded entirely in pandas.
Now: LONG tables inside DuckDB, so nothing is duplicated and counting 'distinct reports' is the natural unit
(the 2x2 cells count reports, never rows).

  rep_drug_norm   rid, drug_seq, role_cod, drug_key, dechal, rechal      (drug_xref applied; combos split)
  rep_pt_norm     rid, pt_key
  rep_drug_onset  rid, drug_seq, start_date, event_date, onset_days (only when both dates are full YYYYMMDD)
  rep_features    one row per effective report version: demographics, strata, outcome flags
"""
from faers_config import connect, require_tables


def main():
    con = connect()
    require_tables(con, "rep_drug", "rep_pt", "rep_demo", "rep_outc", "drug_xref", "pt_xref", "rep_ther")

    con.execute("""
        CREATE OR REPLACE TABLE rep_drug_norm AS
        SELECT DISTINCT d.rid, d.drug_seq, d.role_cod, x.drug_key, d.dechal, d.rechal
        FROM rep_drug d
        JOIN drug_xref x ON x.prod_ai = COALESCE(d.prod_ai,'') AND x.drugname = d.drugname""")
    con.execute("""
        CREATE OR REPLACE TABLE rep_pt_norm AS
        SELECT DISTINCT p.rid, x.pt_key FROM rep_pt p JOIN pt_xref x ON x.pt = p.pt""")
    con.execute("""
        CREATE OR REPLACE TABLE rep_drug_onset AS
        SELECT t.rid, t.drug_seq, t.start_date, d.event_date,
               CASE WHEN t.start_prec='D' AND d.event_prec='D' AND d.event_date >= t.start_date
                    THEN datediff('day', t.start_date, d.event_date) END AS onset_days
        FROM rep_ther t JOIN rep_demo d USING(rid)""")
    con.execute("""
        CREATE OR REPLACE TABLE rep_features AS
        SELECT d.*, o.outc_de, o.outc_lt, o.outc_ho, o.outc_ds, o.outc_ca, o.outc_ri, o.outc_ot,
               o.any_serious, o.serious_core
        FROM rep_demo d JOIN rep_outc o USING(rid)""")

    for t in ("rep_drug_norm", "rep_pt_norm", "rep_drug_onset", "rep_features"):
        print("  %-15s %s rows" % (t, f"{con.execute('select count(*) from ' + t).fetchone()[0]:,}"))
    lost = con.execute("""select count(*) from rep_drug d where not exists
                          (select 1 from drug_xref x where x.prod_ai=COALESCE(d.prod_ai,'') and x.drugname=d.drugname)""").fetchone()[0]
    print("  drug rows without an xref entry (should be 0): %d" % lost)
    con.close()


if __name__ == "__main__":
    main()
