"""Pure dispatch-version rules: frozen lists, signed-order pinning, selection.

The model plan (``domain.handoff.plan``) stays a rename-invariant ranking of
the whole batch.  A dispatch version turns that plan into frozen repair
orders for one shift capacity.  Operational state then decides what may move:

* ``signed`` orders are committed repair slips: they are never edited or
  reassigned, and the same physical stand is not listed as a new order in a
  later version of the same lineage; it is carried as a reference.
* ``prepared`` but unsigned orders are only material reservations: they do not
  pin a stand, so a newer version built from new comparison tickets can be the
  candidate that eventually gets selected.
* Selecting a version is an explicit act; until then the lineage has no
  active dispatch version and the choice remains open.
"""
from src.domain.identity import canonical_key, identity_tokens, profile_key


ORDER_STATUSES = ("planned", "prepared", "signed")
VERSION_STATUSES = ("open", "prepared", "active", "superseded")


def reconcile_orders(plan_items: list[dict], signed_orders: list[dict], mappings: dict | None = None):
    """Build new orders for a version, carrying stands already signed off.

    ``plan_items`` are the round-robin plan rows for the capacity.
    ``signed_orders`` are signed orders from earlier versions of the lineage.
    Returns ``(orders, carried)`` where each order gets a dense 1-based
    position in dispatch sequence and ``carried`` references the signed slip.
    """
    blocked = {}
    for signed in signed_orders:
        tokens = identity_tokens(
            signed["stand_id"], signed["section"], signed["rehearsal_hours"], mappings,
        )
        tokens.add(signed.get("canonical_key") or "")
        tokens.add(profile_key(signed["section"], signed["rehearsal_hours"]))
        for token in tokens:
            if token:
                blocked.setdefault(token, signed)

    orders = []
    carried = []
    position = 0
    for item in plan_items:
        tokens = identity_tokens(
            item["id"], item["section"], item["next_rehearsal_hours"], mappings,
        )
        match_token = next((token for token in tokens if token in blocked), None)
        if match_token is not None:
            signed = blocked[match_token]
            carried.append({
                "canonical_key": signed.get("canonical_key")
                or canonical_key(item["id"], item["section"], item["next_rehearsal_hours"], mappings),
                "stand_id": item["id"],
                "section": item["section"],
                "rehearsal_hours": item["next_rehearsal_hours"],
                "signed_order_id": str(signed["id"]),
                "signed_version_id": str(signed["version_id"]),
                "signed_stand_id": signed["stand_id"],
            })
            continue
        position += 1
        orders.append({
            "position": position,
            "stand_id": item["id"],
            "canonical_key": canonical_key(
                item["id"], item["section"], item["next_rehearsal_hours"], mappings,
            ),
            "section": item["section"],
            "rehearsal_hours": item["next_rehearsal_hours"],
            "priority_probability": item["repair_priority_probability"],
            "status": "planned",
        })
    return orders, carried


def apply_prepare(orders: list[dict], order_ids: set[str] | None = None):
    """Mark planned orders as material-prepared; signed orders are untouched."""
    changed = []
    for order in orders:
        if order["status"] == "signed":
            continue
        if order_ids is not None and str(order["id"]) not in order_ids:
            continue
        if order["status"] == "planned":
            order["status"] = "prepared"
            changed.append(order["id"])
    return changed


def can_sign(order: dict) -> bool:
    return order["status"] in ("planned", "prepared")


def version_summary(version: dict, orders: list[dict], carried: list[dict] | None = None) -> dict:
    signed = [order for order in orders if order["status"] == "signed"]
    prepared = [order for order in orders if order["status"] == "prepared"]
    return {
        "id": str(version["id"]),
        "run_id": str(version["run_id"]),
        "dataset_id": str(version["dataset_id"]),
        "version_no": version["version_no"],
        "lineage_key": version["lineage_key"],
        "status": version["status"],
        "capacity": version["capacity"],
        "renumber_map_id": str(version["renumber_map_id"]) if version.get("renumber_map_id") else None,
        "gate": version["gate"],
        "plan": version["plan"],
        "orders": orders,
        "items": orders,
        "carried_signed": carried or [],
        "order_count": len(orders),
        "prepared_count": len(prepared),
        "signed_count": len(signed),
        "carried_count": len(carried or []),
        "slots_used": len(orders) + len(carried or []),
        "created_at": version["created_at"],
        "prepared_at": version.get("prepared_at"),
        "activated_at": version.get("activated_at"),
        "activated_by": str(version["activated_by"]) if version.get("activated_by") else None,
    }
