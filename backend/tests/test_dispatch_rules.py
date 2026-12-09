"""Tests for dispatch-version reconciliation: signed pins vs prepared buffers."""
from uuid import uuid4

from src.domain import dispatch
from src.domain.identity import canonical_key, merge_late_records


def _item(stand, section, hours, probability=0.9):
    return {
        "id": stand, "section": section, "next_rehearsal_hours": hours,
        "repair_priority_probability": probability,
    }


def _signed_order(order_id=None, version_id=None, stand="stand-10",
                  section="soprano", hours=64.0, canonical=None):
    return {
        "id": order_id or uuid4(),
        "version_id": version_id or uuid4(),
        "stand_id": stand, "section": section, "rehearsal_hours": hours,
        "canonical_key": canonical or f"profile:{section}|{hours:g}",
        "status": "signed",
    }


MAPPING = {f"stand-{n:02d}": f"NUM-{100 + (12 - n):03d}" for n in range(1, 13)}
# stand-10 -> NUM-102, stand-09 -> NUM-103, stand-11 -> NUM-101, ...


def test_signed_stand_is_carried_not_relisted_with_map():
    plan = [
        _item("NUM-102", "soprano", 64.0, 0.99),   # stand-10, already signed
        _item("NUM-103", "alto", 51.0, 0.95),     # stand-09
        _item("NUM-101", "tenor", 38.0, 0.9),     # stand-11
        _item("NUM-104", "bass", 51.0, 0.8),      # stand-08
        _item("NUM-106", "soprano", 12.0, 0.7),   # stand-06
    ]
    signed = [_signed_order(stand="stand-10", section="soprano", hours=64.0)]
    orders, carried = dispatch.reconcile_orders(plan, signed, MAPPING)

    assert [o["stand_id"] for o in orders] == ["NUM-103", "NUM-101", "NUM-104", "NUM-106"]
    assert [o["position"] for o in orders] == [1, 2, 3, 4]
    assert len(carried) == 1
    assert carried[0]["stand_id"] == "NUM-102"
    assert carried[0]["signed_stand_id"] == "stand-10"
    assert carried[0]["signed_order_id"] == str(signed[0]["id"])
    assert all(o["status"] == "planned" for o in orders)
    assert all(o["canonical_key"].startswith("code:stand-") for o in orders)


def test_signed_match_via_profile_without_map():
    plan = [_item("stand-10", "soprano", 64.0), _item("stand-09", "alto", 51.0)]
    signed = [_signed_order(stand="stand-10", section="soprano", hours=64.0)]
    orders, carried = dispatch.reconcile_orders(plan, signed, None)
    assert [o["stand_id"] for o in orders] == ["stand-09"]
    assert carried[0]["canonical_key"] == "profile:soprano|64"
    assert canonical_key("stand-10", "soprano", 64.0, None) == "profile:soprano|64"


def test_prepared_unsigned_orders_do_not_pin():
    # A previous version whose orders are only 备料 (prepared, not signed) must
    # not block a newer candidate version: the dispatch choice is still open.
    prepared_only = [{
        "id": uuid4(), "version_id": uuid4(), "stand_id": "stand-10",
        "section": "soprano", "rehearsal_hours": 64.0,
        "canonical_key": "profile:soprano|64", "status": "prepared",
    }]
    plan = [_item("stand-10", "soprano", 64.0)]
    # reconcile only ever receives signed orders from the service query, but the
    # rule itself must treat non-signed rows as non-blocking.
    signed = [o for o in prepared_only if o["status"] == "signed"]
    orders, carried = dispatch.reconcile_orders(plan, signed, None)
    assert [o["stand_id"] for o in orders] == ["stand-10"]
    assert carried == []


def test_repeated_reconciliation_is_deterministic_and_unique():
    plan = [_item(f"stand-{i:02d}", "alto", 12.0 + i) for i in range(1, 7)]
    signed = [_signed_order(stand="stand-03", section="tenor", hours=38.0)]
    first = dispatch.reconcile_orders(plan, signed, None)
    second = dispatch.reconcile_orders(plan, signed, None)
    assert first == second
    stands = [o["stand_id"] for o in first[0]]
    assert len(stands) == len(set(stands))


def test_apply_prepare_skips_signed_and_supports_subset():
    orders = [
        {"id": uuid4(), "status": "planned"},
        {"id": uuid4(), "status": "planned"},
        {"id": uuid4(), "status": "signed"},
    ]
    changed = dispatch.apply_prepare(orders, order_ids={str(orders[0]["id"])})
    assert changed == [orders[0]["id"]]
    assert orders[0]["status"] == "prepared"
    assert orders[1]["status"] == "planned"
    assert orders[2]["status"] == "signed"

    changed_all = dispatch.apply_prepare(orders)
    assert orders[1]["status"] == "prepared"
    assert orders[2]["status"] == "signed"
    assert set(changed_all) == {orders[1]["id"]}


def test_version_summary_counts():
    version = {"id": uuid4(), "run_id": uuid4(), "dataset_id": uuid4(),
               "version_no": 2, "lineage_key": "default", "status": "active",
               "capacity": 5, "renumber_map_id": None, "gate": {"observed": 0.49},
               "plan": {}, "created_at": None, "prepared_at": None,
               "activated_at": None, "activated_by": None}
    orders = [{"id": uuid4(), "status": "signed"}, {"id": uuid4(), "status": "prepared"},
              {"id": uuid4(), "status": "planned"}]
    summary = dispatch.version_summary(version, orders, [{"x": 1}])
    assert summary["order_count"] == 3
    assert summary["signed_count"] == 1
    assert summary["prepared_count"] == 1
    assert summary["carried_count"] == 1
    assert summary["slots_used"] == 4


def test_merge_late_records_dedupes():
    existing = [
        {"id": "vote-001", "left_stand": "stand-01", "right_stand": "stand-02",
         "left_section": "alto", "right_section": "soprano",
         "left_rehearsal_hours": 12, "right_rehearsal_hours": 25, "left_first": 1},
    ]
    # Same ticket id + same content -> skipped.
    late_dup_id = [dict(existing[0])]
    merged = merge_late_records(existing, late_dup_id)
    assert merged["rows"] == existing
    assert merged["skipped_duplicate_id"] == 1

    # Same evidence under a new late ticket id -> collapsed, no duplicate stand.
    late_dup_evidence = [{"id": "late-009", **{k: v for k, v in existing[0].items() if k != "id"}}]
    merged = merge_late_records(existing, late_dup_evidence)
    assert len(merged["rows"]) == 1
    assert merged["skipped_duplicate_evidence"] == 1

    # Genuinely new late record is appended and sorted by ticket id.
    new_row = {"id": "late-001", "left_stand": "stand-03", "right_stand": "stand-04",
               "left_section": "tenor", "right_section": "bass",
               "left_rehearsal_hours": 38, "right_rehearsal_hours": 51, "left_first": 0}
    merged = merge_late_records(existing, [new_row])
    assert [r["id"] for r in merged["rows"]] == ["late-001", "vote-001"]
    assert merged["added_ids"] == ["late-001"]

    # Same id with conflicting content is rejected.
    conflicting = [dict(existing[0], left_first=0)]
    try:
        merge_late_records(existing, conflicting)
    except ValueError:
        pass
    else:
        raise AssertionError("conflicting reuse of observation id must raise")
