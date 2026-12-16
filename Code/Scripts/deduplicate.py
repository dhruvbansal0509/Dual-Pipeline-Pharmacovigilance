"""
deduplicate.py  (L2 PREP, step 2)  --  AS-OF DEDUPLICATION (proposal 5.2, LOCKED)

Original behaviour: kept only the final version of each case and DELETED the rest, stamping the case with the
quarter of its LAST version. That makes FAERS signals appear later than they really did.

New behaviour: nothing is deleted. For every case we find which report version is the *current* one in each
quarter: "the latest caseversion received on or before that quarter". Result:

  case_versions   one row per report version (rid = quarter_id|primaryid)
  case_intervals  one row per version that is ever current:  rid, caseid, q_start, q_end
                  version is current for quarters q_start <= t < q_end   (q_end = last quarter + 1 if still current)

A version is 'promoted' only if its (era, caseversion) rank is higher than every version of that case received earlier
(so a re-sent older version can never replace a newer one). Versions superseded inside the same quarter get an
empty interval and drop out.

Legacy AERS case numbers are kept in their own namespace ('L...') unless FAERS_LINK_ERAS=1 (see faers_config.py).

Also prints the numbers that show how much the old method would have shifted case dates (version-shift).
"""
from faers_config import connect, stage_glob, require_tables, qlabel, LINK_ERAS


def main():
    con = connect()
    print("Building case_versions from staged DEMO ...")
    con.execute(f"""
        CREATE OR REPLACE TABLE case_versions AS
        SELECT quarter_id || '|' || primaryid AS rid, primaryid,
               CASE WHEN {1 if LINK_ERAS else 0} = 1 AND era = 'AERS' THEN substr(caseid, 2) ELSE caseid END AS caseid,
               caseid AS caseid_raw,
               COALESCE(TRY_CAST(caseversion AS INTEGER), 0) AS cv,
               (CASE era WHEN 'AERS' THEN 0 ELSE 1 END) * 1000000 + COALESCE(TRY_CAST(caseversion AS INTEGER), 0) AS ord,
               quarter_id, qidx, COALESCE(fda_dt,'') AS fda_dt, era
        FROM read_parquet('{stage_glob("DEMO")}', union_by_name=true)""")
    n_rep, n_case, qmin, qmax = con.execute(
        "select count(*), count(distinct caseid), min(qidx), max(qidx) from case_versions").fetchone()
    print("Reports (versions): %s | unique cases: %s | quarters %s .. %s" % (
        f"{n_rep:,}", f"{n_case:,}", qlabel(qmin), qlabel(qmax)))

    con.execute(f"""
        CREATE OR REPLACE TABLE case_intervals AS
        WITH r AS (
            SELECT *, MAX(ord) OVER (PARTITION BY caseid ORDER BY qidx, ord, fda_dt, primaryid
                                    ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_max
            FROM case_versions),
        p AS (SELECT * FROM r WHERE prev_max IS NULL OR ord > prev_max),
        i AS (SELECT rid, caseid, qidx AS q_start,
                     COALESCE(LEAD(qidx) OVER (PARTITION BY caseid ORDER BY qidx, ord, fda_dt, primaryid),
                              {qmax} + 1) AS q_end
              FROM p)
        SELECT rid, caseid, q_start, q_end FROM i WHERE q_end > q_start""")
    con.execute("CREATE OR REPLACE TABLE meta AS SELECT %d AS qmin, %d AS qmax" % (qmin, qmax))

    n_eff = con.execute("select count(*) from case_intervals").fetchone()[0]
    multi = con.execute("select count(*) from (select caseid from case_versions group by 1 having count(*)>1)").fetchone()[0]
    shifted, mean_shift = con.execute("""
        select count(*) filter (where lastq > firstq), avg(lastq - firstq) filter (where lastq > firstq)
        from (select caseid, min(qidx) firstq, max(qidx) lastq from case_versions group by 1)""").fetchone()
    print("Effective (ever-current) versions: %s" % f"{n_eff:,}")
    print("Cases with >1 version: %s (%.1f%%)" % (f"{multi:,}", 100.0 * multi / max(n_case, 1)))
    print("VERSION-SHIFT: %s cases (%.1f%%) would have been dated later by the old keep-last method "
          "(mean shift %.1f quarters). The as-of method avoids this." % (
              f"{shifted:,}", 100.0 * shifted / max(n_case, 1), mean_shift or 0))
    con.close()


if __name__ == "__main__":
    main()
