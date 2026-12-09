"""Regression tests for the official-renumber invariance guarantee.

The bug: the holdout group split used lexicographic ordering of the pair
label strings, so renaming stands (same evidence) changed which pairs were
held out and moved the gate statistic.  The canonical first-appearance group
order makes the whole review result invariant to pure renumbering.
"""
import random
import time

import pytest

from src.domain import algorithm, decision, handoff
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows


def _rename(rows, mapping):
    renamed = []
    for row in rows:
        row = dict(row)
        row["left_stand"] = mapping[row["left_stand"]]
        row["right_stand"] = mapping[row["right_stand"]]
        renamed.append(row)
    return renamed


@pytest.fixture(scope="module")
def baseline():
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    return rows, result


def test_baseline_gate_passes_demo_threshold(baseline):
    _, result = baseline
    verdict = decision.handoff(result)
    assert verdict["eligible"] is True
    assert verdict["observed"] <= 0.66
    assert verdict["review_ids"] == ["stand-12"]


def test_disruptive_renumber_keeps_metric_and_conclusion(baseline):
    rows, base = baseline
    names = sorted({r["left_stand"] for r in rows} | {r["right_stand"] for r in rows})
    # New codes sort in the reverse rank order: this ordering moved the old
    # GroupShuffleSplit holdout and swung the metric between ~0.38 and ~0.63.
    mapping = {old: f"NUM-{100 + (12 - int(old.split('-')[1])):03d}" for old in names}
    renamed = _rename(rows, mapping)

    result = algorithm.evaluate(renamed, Parameters())
    assert result["metrics"] == base["metrics"]
    assert decision.handoff(result)["eligible"] == decision.handoff(base)["eligible"]

    inverse = {new: old for old, new in mapping.items()}
    mapped_order = [inverse[record["id"]] for record in result["records"]]
    base_order = [record["id"] for record in base["records"]]
    assert mapped_order == base_order


def test_many_random_renamings_are_exactly_invariant(baseline):
    rows, base = baseline
    names = sorted({r["left_stand"] for r in rows} | {r["right_stand"] for r in rows})
    rng = random.Random(20261209)
    base_plan = handoff.plan(base["records"], 5)
    for _ in range(50):
        codes = [f"Z{rng.randrange(10 ** 6):06d}-{i}" for i in range(len(names))]
        mapping = dict(zip(names, codes))
        result = algorithm.evaluate(_rename(rows, mapping), Parameters())
        assert result["metrics"] == base["metrics"]
        inverse = {new: old for old, new in mapping.items()}
        plan = handoff.plan(result["records"], 5)
        assert [inverse[item["id"]] for item in plan["items"]] == [
            item["id"] for item in base_plan["items"]
        ]
        assert sorted(inverse[x] for x in plan["needs_second_comparison_ids"]) == sorted(
            base_plan["needs_second_comparison_ids"]
        )


def test_input_row_order_does_not_matter(baseline):
    rows, base = baseline
    shuffled = rows[:]
    random.Random(11).shuffle(shuffled)
    result = algorithm.evaluate(shuffled, Parameters())
    assert result["metrics"] == base["metrics"]


def test_eight_consecutive_reruns_are_stable(baseline):
    rows, base = baseline
    for _ in range(8):
        result = algorithm.evaluate(rows, Parameters())
        assert result["metrics"] == base["metrics"]
        assert [r["id"] for r in result["records"]] == [r["id"] for r in base["records"]]


def test_two_hundred_tickets_review_under_two_seconds():
    rows = sample_rows()
    section_of = {f"stand-{i + 1:02d}": ("alto", "soprano", "tenor", "bass")[i % 4] for i in range(12)}
    hours_of = {f"stand-{i + 1:02d}": 12 + 13 * (i % 5) for i in range(12)}
    pairs = [("stand-01", "stand-02"), ("stand-03", "stand-04"), ("stand-05", "stand-06"),
             ("stand-07", "stand-08"), ("stand-09", "stand-10"), ("stand-11", "stand-12"),
             ("stand-02", "stand-05"), ("stand-04", "stand-07"), ("stand-06", "stand-09"),
             ("stand-08", "stand-11")]
    extra = []
    for k in range(20):
        left, right = pairs[k % len(pairs)]
        if k % 2:
            left, right = right, left
        extra.append({
            "id": f"late-{k + 1:03d}", "left_stand": left, "right_stand": right,
            "left_section": section_of[left], "right_section": section_of[right],
            "left_rehearsal_hours": hours_of[left], "right_rehearsal_hours": hours_of[right],
            "left_first": k % 2,
        })
    batch = rows + extra
    assert len(batch) == 200

    algorithm.evaluate(batch, Parameters())  # warm up
    started = time.perf_counter()
    result = algorithm.evaluate(batch, Parameters())
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0, f"200-ticket review took {elapsed:.3f}s"
    stand_ids = [record["id"] for record in result["records"]]
    assert len(stand_ids) == len(set(stand_ids)) == 12


def test_plan_round_robin_covers_four_sections_at_capacity_five(baseline):
    _, result = baseline
    plan = handoff.plan(result["records"], 5)
    assert len(plan["items"]) == 5
    assert len({item["section"] for item in plan["items"][:4]}) == 4
    assert plan["needs_second_comparison_ids"] == ["stand-12"]
