from __future__ import annotations

import csv
import math

import pytest

from aei_audit.audit import OUTPUT_COLUMNS, month_key, month_label, run_audit
from aei_audit.fetch import RELEASES
from aei_audit.report import CITATIONS, render
from tests.conftest import APR, MAY, SOC, set_task


def _run(files, **kw):
    aei = {k: files[k] for k in ("claude_ai", "1p_api") if k in files}
    onet = {k: files[k] for k in ("task_statements.csv", "occupation_data.csv", "task_ratings.csv")}
    return run_audit([SOC], aei, onet, release="test", **kw)


def _head(files, **kw):
    res = _run(files, **kw).results[SOC]
    return res, res.headline.set_index("Task ID")


def test_automation_share_is_a_over_a_plus_u(fixture_files):
    _, h = _head(fixture_files)
    assert h.loc["1", "automation_share"] == pytest.approx(0.8)
    assert h.loc["2", "automation_share"] == pytest.approx(0.3)
    assert h.loc["1", "lean"] == "automation"
    assert h.loc["2", "lean"] == "augmentation"


def test_unmatched_task_is_kept_not_zeroed(fixture_files):
    res, h = _head(fixture_files)
    assert "3" in h.index
    assert not h.loc["3", "matched"]
    assert math.isnan(h.loc["3", "automation_share"])
    assert h.loc["3", "lean"] == "unmatched"
    assert [r["Task ID"] for r in res.summary["unmatched"]] == ["3"]
    assert res.summary["n_tasks"] == 5


def test_zero_denominator_excluded_from_means(fixture_files):
    res, h = _head(fixture_files)
    assert h.loc["4", "matched"]
    assert math.isnan(h.loc["4", "automation_share"])
    assert h.loc["4", "lean"] == "no_split"
    # Mean over tasks with a share: 1 (0.8), 2 (0.3); 4 (zero denominator) and 5 (incomplete) excluded.
    assert res.summary["mean_auto_share"] == pytest.approx(round((0.8 + 0.3) / 2, 3))


def test_partial_bucket_sets_low_count_flag(fixture_files):
    _, h = _head(fixture_files)
    assert h.loc["5", "low_count_flag"]
    assert not h.loc["1", "low_count_flag"]


def _report(files, **kw):
    return render(_run(files, **kw), RELEASES["2026_10"], {}, [])


@pytest.mark.parametrize(("a", "u"), [(66.67, None), (None, 66.67)])
def test_incomplete_task_has_no_share(fixture_files, a, u):
    set_task(fixture_files["claude_ai"], MAY, "5", a, u)
    res, h = _head(fixture_files)
    s = res.summary
    assert h.loc["5", "matched"] and h.loc["5", "incomplete"]
    assert math.isnan(h.loc["5", "automation_share"])  # not 0, not 1, no estimate
    assert h.loc["5", "lean"] == "incomplete"
    assert s["n_matched"] == 4 and s["n_incomplete"] == 1 and s["n_with_share"] == 2
    assert s["mean_auto_share"] == pytest.approx(0.55)
    assert s["n_automation_leaning"] == 1 and s["n_augmentation_leaning"] == 1
    assert "5" not in {r["Task ID"] for r in s["top_automation"] + s["top_augmentation"]}
    assert [(r["Task ID"], r["A"], r["U"]) for r in s["incomplete"]] == [("5", a, u)]
    report = _report(fixture_files)
    assert "incomplete, not in the means" in report and "66.67%" in report
    assert "55.0% (2 tasks)" in report


@pytest.mark.parametrize(("a", "u", "share"), [(95.0, None, 1.0), (100.0, None, 1.0), (None, 95.0, 0.0)])
def test_one_bucket_at_95_or_more_keeps_its_share(fixture_files, a, u, share):
    set_task(fixture_files["claude_ai"], MAY, "5", a, u)
    res, h = _head(fixture_files)
    assert not h.loc["5", "incomplete"]
    assert h.loc["5", "automation_share"] == share
    assert res.summary["n_incomplete"] == 0 and res.summary["n_with_share"] == 3
    assert res.summary["mean_auto_share"] == pytest.approx(round((0.8 + 0.3 + share) / 3, 3))


def test_every_matched_task_incomplete(fixture_files):
    for task_id in ("1", "2", "4", "5"):
        set_task(fixture_files["claude_ai"], MAY, task_id, 66.67, None)
    res, _ = _head(fixture_files)
    s = res.summary
    assert s["n_matched"] == 4 and s["n_incomplete"] == 4 and s["n_with_share"] == 0
    assert s["mean_auto_share"] is None and s["importance_weighted_auto_share"] is None
    assert s["mean_drift"] is None and s["n_drift"] == 0
    assert s["top_automation"] == [] and s["top_augmentation"] == []
    assert "n/a (0 tasks)" in _report(fixture_files)


def test_incomplete_task_excluded_from_drift(fixture_files):
    set_task(fixture_files["claude_ai"], APR, "1", 70, None)
    res, h = _head(fixture_files)
    assert math.isnan(h.loc["1", "drift_apr_to_may"])
    assert h.loc["1", "apr_incomplete"]
    assert res.summary["mean_drift"] == pytest.approx(0.0) and res.summary["n_drift"] == 1


def test_incomplete_api_task_excluded_from_api_mean(fixture_files):
    set_task(fixture_files["1p_api"], MAY, "1", 85, None)
    res, h = _head(fixture_files)
    s = res.summary
    assert math.isnan(h.loc["1", "api_share"]) and h.loc["1", "api_incomplete"]
    assert s["n_api_matched"] == 3 and s["n_api_incomplete"] == 1 and s["n_api_with_share"] == 2
    assert s["mean_api_share"] == pytest.approx((0.9 + 0.99) / 2)
    assert [(r["Task ID"], r["A"], r["U"]) for r in s["api_incomplete"]] == [("1", 85.0, None)]
    assert "94.5% (2 tasks)" in _report(fixture_files)


def test_report_cites_the_audited_release(fixture_files):
    run = _run(fixture_files)
    october = render(run, RELEASES["2026_10"], {}, [])
    june = render(run, RELEASES["2026_06_26"], {}, [])
    assert "@misc{aei-release-2026-10-v1.0," in october and "(release-2026-10, v1.0)" in october
    assert "Cadences" not in october and "aeiv6" not in october
    assert "@online{anthropic2026aeiv6," in june and "aei-release-2026-10" not in june
    assert set(CITATIONS) == set(RELEASES)


def test_row_without_split_is_not_called_missing(fixture_files):
    set_task(fixture_files["claude_ai"], MAY, "2", None, None)  # leaves only the usage-share row
    res, h = _head(fixture_files)
    s = res.summary
    assert not h.loc["2", "matched"] and h.loc["2", "row_published"]
    assert not h.loc["3", "matched"] and not h.loc["3", "row_published"]
    assert math.isnan(h.loc["2", "automation_share"]) and h.loc["2", "lean"] == "unmatched"
    assert s["n_matched"] == 3 and s["n_unmatched_with_row"] == 1
    assert s["mean_auto_share"] == pytest.approx(0.8)
    assert {r["Task ID"]: r["row_published"] for r in s["unmatched"]} == {"2": True, "3": False}
    report = _report(fixture_files)
    lines = {line.split(" | ")[0]: line for line in report.splitlines() if line.startswith("| ")}
    assert "row published without a split" in lines["| 2"]
    assert "no published row" in lines["| 3"]
    assert "no published cell" not in report and "without a published cell" not in report


def test_row_with_only_other_metrics_counts_as_published(fixture_files):
    set_task(fixture_files["claude_ai"], MAY, "2", None, None)
    path = fixture_files["claude_ai"]
    text = path.read_text()
    old = "2026-05-01,2026-06-01,GLOBAL,global,onet,0,pct,0.5,node 2,2"
    assert text.count(old) == 1
    path.write_text(text.replace(old, old.replace(",pct,", ",collaboration_directive_pct,")))
    _, h = _head(fixture_files)
    assert h.loc["2", "row_published"] and not h.loc["2", "matched"]


def test_tied_rank_is_reported(fixture_files):
    res, _ = _head(fixture_files)
    assert res.summary["occupation_level"]["claude_ai"]["n_tied_at_rank"] == 1
    assert "tied" not in _report(fixture_files).split(f"## {SOC}")[1]

    with open(fixture_files["claude_ai"], "a", newline="") as fh:
        for node in ("99-0003.00", "99-0004.00"):
            row = [MAY, "2026-06-01", "GLOBAL", "global", "soc_occupation", 0, "pct", 0.2, f"node {node}", node]
            csv.writer(fh).writerow(row)
    res, _ = _head(fixture_files)
    occ = res.summary["occupation_level"]["claude_ai"]
    assert (occ["usage_rank"], occ["n_tied_at_rank"], occ["n_ranked_occupations"]) == (2, 3, 4)
    assert "rank 2 of 4 occupations (tied: 3 occupations share this rank)" in _report(fixture_files)


def test_importance_weighting(fixture_files):
    res, _ = _head(fixture_files)
    # 1: 0.8*4, 2: 0.3*2  over weights 4+2; task 5 is incomplete and carries no weight
    expected = (0.8 * 4 + 0.3 * 2) / 6
    assert res.summary["importance_weighted_auto_share"] == pytest.approx(round(expected, 3))


def test_frequency_category_mean(fixture_files):
    _, h = _head(fixture_files)
    assert h.loc["1", "freq_cat_mean"] == pytest.approx(4.0)


def test_api_kept_separate(fixture_files):
    res, h = _head(fixture_files)
    assert h.loc["1", "api_share"] == pytest.approx(0.95)
    assert res.summary["n_api_matched"] == 3  # task 3 has API data but no claude_ai row; it is still counted
    assert res.summary["mean_auto_share"] < 0.8  # API values did not leak into the headline
    # Task 3 is unmatched in claude_ai even though the API has it.
    assert not h.loc["3", "matched"]


def test_api_matched_counts_tasks_with_api_share(fixture_files):
    _, h = _head(fixture_files)
    assert h["api_share"].notna().sum() == 3  # tasks 1, 2, 3


def test_drift_against_previous_month(fixture_files):
    res, h = _head(fixture_files)
    assert res.headline.columns[-1] == "drift_apr_to_may"
    assert h.loc["1", "drift_apr_to_may"] == pytest.approx(0.1)
    assert h.loc["2", "drift_apr_to_may"] == pytest.approx(0.0)
    assert res.summary["mean_drift"] == pytest.approx(0.05)


def test_country_and_higher_level_rows_ignored(fixture_files):
    _, h = _head(fixture_files)
    assert h.loc["2", "A"] == 30


def test_occupation_level_split(fixture_files):
    res, _ = _head(fixture_files)
    occ = res.summary["occupation_level"]["claude_ai"]
    assert occ["automation_pct"] == 55.5
    assert occ["automation_share"] == pytest.approx(0.555)
    assert occ["usage_rank"] == 2 and occ["n_ranked_occupations"] == 2
    assert res.summary["occupation_level"]["1p_api"] is None


def test_detail_has_every_source_and_month(fixture_files):
    res, _ = _head(fixture_files)
    assert list(res.detail.columns) == OUTPUT_COLUMNS
    # 5 tasks x 2 sources x 2 months
    assert len(res.detail) == 20


def test_month_selection(fixture_files):
    run = _run(fixture_files, month="2026-04")
    assert run.month == "2026-04-01" and run.compare_month is None
    assert run.results[SOC].summary["mean_drift"] is None
    with pytest.raises(ValueError, match="not in this release"):
        _run(fixture_files, month="2025-01")


def test_without_api(fixture_files):
    files = {k: v for k, v in fixture_files.items() if k != "1p_api"}
    res, h = _head(files)
    assert h["api_share"].isna().all()
    assert res.summary["mean_api_share"] is None


def test_unknown_soc_raises(fixture_files):
    aei = {"claude_ai": fixture_files["claude_ai"]}
    onet = {k: fixture_files[k] for k in ("task_statements.csv", "occupation_data.csv", "task_ratings.csv")}
    with pytest.raises(KeyError):
        run_audit(["11-1111.00"], aei, onet, release="test")


def test_month_helpers():
    assert month_key("2026-05") == MAY
    assert month_key("2026-05-01") == MAY
    assert month_label(MAY) == "may2026"
