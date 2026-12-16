"""Tests for compare_measures.py.  Invented tables only; offline.

Row numbers in the report are file line numbers (header = line 1).
"""
import csv
import subprocess
import sys
from pathlib import Path

import pytest

import compare_measures as C
import reference_measures as R

HYPER = (0.2, 0.1, 2.0, 4.0, 1 / 3)
HYPER_ARG = "0.2,0.1,2.0,4.0,0.3333333333333333"
HERE = Path(__file__).parent

# invented 2x2 cells and (n, E) pairs; 12 data rows -> file lines 2..13
CELLS = [(10, 90, 20, 880), (5, 0, 2, 100), (3, 47, 30, 920), (40, 160, 100, 9700),
         (0, 12, 7, 300), (1, 9, 4, 600), (25, 75, 60, 840), (8, 2, 3, 400),
         (15, 285, 30, 1670), (2, 18, 9, 700), (60, 40, 90, 1810), (7, 93, 70, 4830)]
NE = [(10, 2.0), (3, 1.5), (50, 10.0), (1, 0.5), (0, 1.0), (5, 5.0),
      (12, 4.0), (2, 0.4), (30, 9.0), (4, 3.0), (9, 1.2), (6, 6.5)]
HEADER = ["drug", "pt", "a", "b", "c", "d", "n", "E", "prr", "chi2", "ror",
          "ror_lcl", "ror_ucl", "ic", "ic025", "ebgm", "eb05", "eb95"]


def good_rows():
    rows = []
    for i, ((a, b, c, d), (n, e)) in enumerate(zip(CELLS, NE)):
        rv, lcl, ucl = R.ror(a, b, c, d)
        icv, ic025 = R.ic(a, b, c, d)
        eb = R.ebgm_posterior(n, e, HYPER)
        rows.append([f"drug{i}", f"pt{i}", a, b, c, d, n, e,
                     R.prr(a, b, c, d), R.chi2(a, b, c, d), rv, lcl, ucl, icv, ic025,
                     eb["ebgm"], eb["eb05"], eb["eb95"]])
    return rows


def write_table(path, rows, header=HEADER):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def col(name):
    return HEADER.index(name)


def line(i):  # data row index -> file line number
    return i + 2


ALL_ARGS = ["--cells", "a,b,c,d", "--prr", "prr", "--chi2", "chi2", "--ror", "ror",
            "--ror-lcl", "ror_lcl", "--ror-ucl", "ror_ucl", "--ic", "ic", "--ic025", "ic025",
            "--ebgm", "ebgm", "--eb05", "eb05", "--eb95", "eb95",
            "--n", "n", "--e", "E", "--hyper", HYPER_ARG]


def run(table, *extra, capsys):
    code = C.main([table, *ALL_ARGS, *extra])
    out = capsys.readouterr()
    return code, out.out, out.err


def field(out, measure, key):
    """value of key=... on the 'measure=<m> ...' line"""
    for ln in out.splitlines():
        if ln.startswith(f"measure={measure} "):
            return dict(p.split("=", 1) for p in ln.split()[1:])[key]
    raise AssertionError(f"no report line for {measure}")


def mismatch_rows(out, measure):
    lines = out.splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith(f"measure={measure} "))
    return eval(lines[i + 1].split("=", 1)[1])  # list literal of ints we printed


# ------------------------------------------------------------------ clean table
def test_clean_table_exit_0_and_all_rows_compared(tmp_path, capsys):
    table = write_table(tmp_path / "t.csv", good_rows())
    code, out, _ = run(table, capsys=capsys)
    assert code == 0
    assert "rows_in_table=12" in out
    for m in ("prr", "chi2", "ror", "ror_lcl", "ror_ucl", "ic", "ic025", "ebgm", "eb05", "eb95"):
        assert field(out, m, "rows_compared") == "12"
        assert field(out, m, "rows_outside_tolerance") == "0"
        assert field(out, m, "unparseable") == "0"
        assert mismatch_rows(out, m) == []


# ------------------------------------------------------------- deliberate errors
def dirty_table(tmp_path):
    rows = good_rows()
    rows[2][col("prr")] *= 1.05          # line 4
    rows[7][col("prr")] *= 0.90          # line 9
    rows[4][col("chi2")] += 1.0          # line 6
    rows[1][col("ror_lcl")] *= 2.0       # line 3
    rows[9][col("ic025")] += 0.5         # line 11
    rows[3][col("ebgm")] *= 1.2          # line 5
    rows[6][col("eb05")] *= 0.5          # line 8
    rows[5][col("prr")] = "NA"           # line 7  -> unparseable
    rows[8][col("ror")] = ""             # line 10 -> unparseable
    return write_table(tmp_path / "dirty.csv", rows)


def test_dirty_table_reports_exact_rows_and_exit_1(tmp_path, capsys):
    code, out, _ = run(dirty_table(tmp_path), capsys=capsys)
    assert code == 1
    assert mismatch_rows(out, "prr") == [line(2), line(7)]
    assert field(out, "prr", "rows_outside_tolerance") == "2"
    assert field(out, "prr", "unparseable") == "1"
    assert field(out, "prr", "rows_compared") == "11"          # 12 minus the 'NA' row
    assert mismatch_rows(out, "chi2") == [line(4)]
    assert mismatch_rows(out, "ror_lcl") == [line(1)]
    assert mismatch_rows(out, "ic025") == [line(9)]
    assert mismatch_rows(out, "ebgm") == [line(3)]
    assert mismatch_rows(out, "eb05") == [line(6)]
    # untouched columns stay clean
    for m in ("ror_ucl", "ic", "eb95"):
        assert mismatch_rows(out, m) == []
    assert field(out, "ror", "unparseable") == "1"
    assert "first_unparseable_rows=[10]" in out
    assert "first_unparseable_rows=[7]" in out


def test_max_relative_difference_is_reported(tmp_path, capsys):
    rows = good_rows()
    rows[0][col("prr")] *= 1.10
    rows[3][col("prr")] *= 0.50   # |x-ref|/ref = 0.5 -> the max
    table = write_table(tmp_path / "t.csv", rows)
    code = C.main([table, "--cells", "a,b,c,d", "--prr", "prr"])
    out = capsys.readouterr().out
    assert code == 1
    assert float(field(out, "prr", "max_rel_diff")) == pytest.approx(0.5, abs=1e-3)


def test_tolerance_is_relative_and_adjustable(tmp_path, capsys):
    rows = good_rows()
    rows[0][col("ror")] *= 1 + 5e-4            # inside default rtol 1e-3
    table = write_table(tmp_path / "t.csv", rows)
    base = [table, "--cells", "a,b,c,d", "--ror", "ror"]
    assert C.main(base) == 0
    capsys.readouterr()
    assert C.main(base + ["--rtol", "1e-4"]) == 1
    assert mismatch_rows(capsys.readouterr().out, "ror") == [line(0)]


def test_only_first_10_mismatch_rows_listed_but_all_counted(tmp_path, capsys):
    rows = good_rows() * 3                      # 36 rows
    for r in rows:
        r[col("prr")] *= 2.0                    # every row wrong
    table = write_table(tmp_path / "t.csv", rows)
    code = C.main([table, "--cells", "a,b,c,d", "--prr", "prr"])
    out = capsys.readouterr().out
    assert code == 1
    assert field(out, "prr", "rows_outside_tolerance") == "36"
    assert mismatch_rows(out, "prr") == list(range(2, 12))   # lines 2..11 only


def test_output_never_echoes_cell_values(tmp_path, capsys):
    rows = good_rows()
    rows[3][col("prr")] = 987654.321
    rows[3][col("drug")] = "SECRETDRUG"
    table = write_table(tmp_path / "t.csv", rows)
    code, out, err = run(table, capsys=capsys)
    assert code == 1
    assert "987654" not in out + err and "SECRETDRUG" not in out + err
    allowed = ("rows_in_table", "measure=", "  first_")
    assert all(ln.startswith(allowed) for ln in out.splitlines())


# ------------------------------------------------------ unparseable, not dropped
def test_bad_count_cell_marks_row_unparseable_for_every_table_column(tmp_path, capsys):
    rows = good_rows()
    rows[4][col("b")] = "x"        # line 6
    rows[6][col("c")] = "-3"       # line 8: negative count
    rows[9][col("d")] = "7.5"      # line 11: not an integer
    table = write_table(tmp_path / "t.csv", rows)
    code = C.main([table, "--cells", "a,b,c,d", "--prr", "prr", "--ic", "ic"])
    out = capsys.readouterr().out
    assert code == 1
    for m in ("prr", "ic"):
        assert field(out, m, "unparseable") == "3"
        assert field(out, m, "rows_compared") == "9"
        assert field(out, m, "rows_outside_tolerance") == "0"
    assert "first_unparseable_rows=[6, 8, 11]" in out


def test_integer_valued_float_counts_are_accepted(tmp_path, capsys):
    rows = good_rows()
    for r in rows:
        r[col("a")] = f"{float(r[col('a')])}"
    table = write_table(tmp_path / "t.csv", rows)
    assert C.main([table, "--cells", "a,b,c,d", "--prr", "prr"]) == 0


def test_nan_and_inf_values_are_mismatches_not_unparseable(tmp_path, capsys):
    rows = good_rows()
    rows[0][col("prr")] = "nan"
    rows[1][col("prr")] = "inf"
    table = write_table(tmp_path / "t.csv", rows)
    code = C.main([table, "--cells", "a,b,c,d", "--prr", "prr"])
    out = capsys.readouterr().out
    assert code == 1
    assert mismatch_rows(out, "prr") == [2, 3]
    assert field(out, "prr", "unparseable") == "0"


def test_ebgm_bad_n_or_e_rows_are_unparseable(tmp_path, capsys):
    rows = good_rows()
    rows[2][col("E")] = "0"        # E must be > 0  (line 4)
    rows[5][col("n")] = "oops"     # line 7
    table = write_table(tmp_path / "t.csv", rows)
    code = C.main([table, "--ebgm", "ebgm", "--n", "n", "--e", "E", "--hyper", HYPER_ARG])
    out = capsys.readouterr().out
    assert code == 1
    assert field(out, "ebgm", "unparseable") == "2"
    assert field(out, "ebgm", "rows_compared") == "10"
    assert "first_unparseable_rows=[4, 7]" in out


def test_n_zero_row_is_compared(tmp_path, capsys):
    rows = good_rows()                       # contains n = 0 at index 4
    table = write_table(tmp_path / "t.csv", rows)
    assert C.main([table, "--ebgm", "ebgm", "--eb05", "eb05", "--n", "n", "--e", "E",
                   "--hyper", HYPER_ARG]) == 0
    assert "rows_compared=12" in capsys.readouterr().out


# ------------------------------------ end-to-end against the advisor's numbers
def test_checker_accepts_the_advisors_independent_values(tmp_path, capsys):
    """Advisor scipy numbers (rounded as in the brief) fed through the CLI."""
    t1 = write_table(tmp_path / "t1.csv", [
        [10, 90, 20, 880, 4.5, 18.7094, 4.8889, 2.2200, 10.7665],
        [5, 0, 2, 100, 37.7667, "", 442.2, 18.8483, 10374.4619],
        [3, 47, 30, 920, 1.9, "", 1.9574, 0.5765, 6.6467]],
        header=["a", "b", "c", "d", "prr", "chi2", "ror", "ror_lcl", "ror_ucl"])
    code = C.main([t1, "--cells", "a,b,c,d", "--prr", "prr", "--ror", "ror",
                   "--ror-lcl", "ror_lcl", "--ror-ucl", "ror_ucl", "--rtol", "3e-4"])
    assert code == 0, capsys.readouterr().out
    capsys.readouterr()
    t2 = write_table(tmp_path / "t2.csv", [
        [10, 90, 20, 880, 1.5850, 0.5078], [3, 47, 30, 920, 0.7030, -1.3663]],
        header=["a", "b", "c", "d", "ic", "ic025"])
    assert C.main([t2, "--cells", "a,b,c,d", "--ic", "ic", "--ic025", "ic025",
                   "--rtol", "3e-4"]) == 0
    capsys.readouterr()
    eb = [(10, 2.0, 4.56343, 2.53400, 7.58462), (3, 1.5, 1.03979, 0.38827, 3.09836),
          (50, 10.0, 4.92062, 3.87478, 6.17759), (1, 0.5, 0.68299, 0.17750, 3.16214),
          (5, 5.0, 0.75231, 0.37015, 1.43425)]       # (0,1.0) EB05 is too rounded for rtol
    t3 = write_table(tmp_path / "t3.csv", [list(r) for r in eb],
                     header=["n", "E", "ebgm", "eb05", "eb95"])
    assert C.main([t3, "--ebgm", "ebgm", "--eb05", "eb05", "--eb95", "eb95",
                   "--n", "n", "--e", "E", "--hyper", HYPER_ARG, "--rtol", "3e-4"]) == 0


# ----------------------------------------------------------------- usage errors
@pytest.mark.parametrize("argv_extra, fragment", [
    (["--prr", "no_such_col", "--cells", "a,b,c,d"], "no_such_col"),
    (["--cells", "a,b,c,d"], "at least one measure"),
    (["--prr", "prr"], "--cells"),
    (["--prr", "prr", "--cells", "a,b,c"], "--cells needs exactly 4"),
    (["--ebgm", "ebgm", "--n", "n", "--e", "E"], "--hyper"),
    (["--ebgm", "ebgm", "--n", "n", "--e", "E", "--hyper", "1,2,3"], "--hyper"),
    (["--ebgm", "ebgm", "--n", "n", "--e", "E", "--hyper", "0.2,0.1,2,4,1.5"], "p"),
    (["--prr", "prr", "--cells", "a,b,c,d", "--rtol", "-1"], "--rtol"),
])
def test_usage_errors_exit_2(tmp_path, capsys, argv_extra, fragment):
    table = write_table(tmp_path / "t.csv", good_rows())
    code = C.main([table, *argv_extra])
    err = capsys.readouterr().err
    assert code == 2
    assert fragment in err


def test_missing_file_exits_2(tmp_path, capsys):
    assert C.main([str(tmp_path / "nope.csv"), "--cells", "a,b,c,d", "--prr", "prr"]) == 2
    assert "error:" in capsys.readouterr().err


# ------------------------------------------------------------------ real CLI
def _cli(table, *args):
    return subprocess.run([sys.executable, str(HERE / "compare_measures.py"), table, *args],
                          capture_output=True, text=True, cwd=HERE)


def test_cli_exit_codes_via_subprocess(tmp_path):
    clean = write_table(tmp_path / "clean.csv", good_rows())
    ok = _cli(clean, "--cells", "a,b,c,d", "--prr", "prr", "--ic025", "ic025")
    assert ok.returncode == 0 and "rows_compared=12" in ok.stdout
    bad = _cli(dirty_table(tmp_path), "--cells", "a,b,c,d", "--prr", "prr")
    assert bad.returncode == 1 and "first_mismatch_rows=[4, 9]" in bad.stdout
    usage = _cli(clean, "--cells", "a,b,c,d")
    assert usage.returncode == 2


def test_bom_header_is_handled(tmp_path):
    path = tmp_path / "bom.csv"
    rows = good_rows()
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    assert C.main([str(path), "--cells", "a,b,c,d", "--prr", "prr"]) == 0
