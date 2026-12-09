"""Business operations for renumber maps and frozen dispatch versions."""
from decimal import Decimal
from uuid import UUID

from psycopg import errors as pg_errors

from src.database import pool
from src.domain import dispatch as dispatch_domain
from src.errors import Problem
from src.models import audit, dispatch as model


def _iso(value):
    return value.isoformat() if value is not None else None


def serialize_order(row) -> dict:
    return {
        "id": str(row["id"]),
        "version_id": str(row["version_id"]),
        "run_id": str(row["run_id"]),
        "position": row["position"],
        "stand_id": row["stand_id"],
        "canonical_key": row["canonical_key"],
        "section": row["section"],
        "next_rehearsal_hours": float(row["rehearsal_hours"]),
        "repair_priority_probability": float(row["priority_probability"]),
        "status": row["status"],
        "material_ready_at": _iso(row["material_ready_at"]),
        "signed_at": _iso(row["signed_at"]),
        "signed_by": str(row["signed_by"]) if row["signed_by"] else None,
        "sign_note": row["sign_note"],
        "created_at": _iso(row["created_at"]),
    }


def serialize_carried(row) -> dict:
    return {
        "id": row["id"],
        "version_id": str(row["version_id"]),
        "order_id": str(row["order_id"]),
        "canonical_key": row["canonical_key"],
        "stand_id": row["stand_id"],
        "signed_stand_id": row["signed_stand_id"],
        "signed_order_id": str(row["order_id"]),
        "signed_version_id": str(row["signed_version_id"]),
        "created_at": _iso(row["created_at"]),
    }


def serialize_version(row, orders=None, carried=None, created: bool | None = None) -> dict:
    orders = [serialize_order(order) for order in (orders or [])]
    carried = [serialize_carried(item) for item in (carried or [])]
    payload = dispatch_domain.version_summary(dict(row), orders, carried)
    # version_summary stringifies datetimes via str(); normalize to ISO strings.
    payload["created_at"] = _iso(row["created_at"])
    payload["prepared_at"] = _iso(row["prepared_at"])
    payload["activated_at"] = _iso(row["activated_at"])
    payload["activated_by"] = str(row["activated_by"]) if row["activated_by"] else None
    payload["renumber_map_id"] = str(row["renumber_map_id"]) if row["renumber_map_id"] else None
    if created is not None:
        payload["created"] = created
    return payload


def version_detail(conn, version_row, created=None) -> dict:
    orders = model.list_orders(conn, version_row["id"])
    carried = model.list_carried(conn, version_row["id"])
    return serialize_version(version_row, orders, carried, created)


def create_map(data, actor_id) -> dict:
    mappings = data.normalized()
    if not mappings:
        raise Problem(422, "invalid_renumber_map", "The renumber mapping must contain old -> new codes.")
    with pool.connection() as conn:
        try:
            row = model.insert_renumber_map(conn, data.name, mappings, actor_id)
        except pg_errors.UniqueViolation:
            raise Problem(409, "renumber_map_name_conflict", "A renumber map with this name already exists.") from None
        audit.record(conn, actor_id, "stand_renumber_map.created", row["id"],
                     {"name": data.name, "pairs": len(mappings)})
        return {
            "id": str(row["id"]), "name": row["name"], "mappings": row["mappings"],
            "created_by": str(row["created_by"]) if row["created_by"] else None,
            "created_at": _iso(row["created_at"]),
        }


def list_maps(limit, offset) -> list[dict]:
    with pool.connection() as conn:
        rows = model.list_renumber_maps(conn, limit, offset)
    return [
        {"id": str(row["id"]), "name": row["name"], "mappings": row["mappings"],
         "created_at": _iso(row["created_at"])}
        for row in rows
    ]


def get_map(map_id: UUID) -> dict:
    with pool.connection() as conn:
        row = model.retrieve_renumber_map(conn, map_id)
    if row is None:
        raise Problem(404, "renumber_map_missing", "Renumber map was not found.")
    return {"id": str(row["id"]), "name": row["name"], "mappings": row["mappings"],
            "created_by": str(row["created_by"]) if row["created_by"] else None,
            "created_at": _iso(row["created_at"])}


def ensure_version(*, run_id, released, plan, capacity, lineage_key, map_id, actor_id) -> dict:
    """Get-or-create the frozen dispatch version for (run, capacity).

    Repeated reads/runs of the same release and capacity return the same
    version and orders, so eight consecutive reruns never duplicate a stand.
    """
    try:
        return _ensure_version_once(
            run_id=run_id, released=released, plan=plan, capacity=capacity,
            lineage_key=lineage_key, map_id=map_id, actor_id=actor_id,
        )
    except pg_errors.UniqueViolation:
        # A concurrent caller won the (run_id, capacity) insert; reuse it.
        with pool.connection() as conn:
            existing = model.get_version_by_run_capacity(conn, run_id, capacity)
            if existing is not None:
                return version_detail(conn, existing, created=False)
        raise


def _ensure_version_once(*, run_id, released, plan, capacity, lineage_key, map_id, actor_id) -> dict:
    with pool.connection() as conn:
        existing = model.get_version_by_run_capacity(conn, run_id, capacity)
        if existing is not None:
            return version_detail(conn, existing, created=False)

        mappings = None
        if map_id is not None:
            map_row = model.retrieve_renumber_map(conn, map_id)
            if map_row is None:
                raise Problem(404, "renumber_map_missing", "Renumber map was not found.")
            mappings = map_row["mappings"]

        signed_orders = model.signed_orders_in_lineage(conn, lineage_key)
        order_rows, carried = dispatch_domain.reconcile_orders(plan["items"], signed_orders, mappings)

        version_no = model.next_version_no(conn, lineage_key)
        plan_snapshot = {key: plan[key] for key in (
            "capacity_unit", "slots_used", "slots_free", "repairs_by_section",
            "awaiting_repair_ids", "needs_second_comparison_ids", "items",
        )}
        version = model.insert_version(
            conn,
            run_id=run_id,
            dataset_id=released["dataset_id"],
            capacity=capacity,
            version_no=version_no,
            lineage_key=lineage_key,
            renumber_map_id=map_id,
            gate=released["handoff"],
            plan=plan_snapshot,
            created_by=actor_id,
        )
        for order in order_rows:
            order["rehearsal_hours"] = Decimal(str(order["rehearsal_hours"]))
        model.insert_orders(conn, version["id"], run_id, order_rows)
        for item in carried:
            item["signed_order_id"] = UUID(item["signed_order_id"])
        model.insert_carried(conn, version["id"], carried)
        audit.record(
            conn, actor_id, "dispatch.version_created", version["id"],
            {"run_id": str(run_id), "lineage_key": lineage_key, "version_no": version_no,
             "capacity": capacity, "orders": len(order_rows), "carried_signed": len(carried)},
        )
        return version_detail(conn, version, created=True)


def list_versions(run_id=None, lineage_key=None, limit=50, offset=0) -> list[dict]:
    with pool.connection() as conn:
        rows = model.list_versions(conn, run_id=run_id, lineage_key=lineage_key,
                                   limit=limit, offset=offset)
    result = []
    for row in rows:
        payload = serialize_version(row, orders=[], carried=[])
        payload["order_count"] = row["order_count"]
        payload["signed_count"] = row["signed_count"]
        payload.pop("orders", None)
        payload.pop("items", None)
        payload.pop("carried_signed", None)
        return_result = payload
        result.append(return_result)
    return result


def get_version(version_id: UUID) -> dict:
    with pool.connection() as conn:
        row = model.retrieve_version(conn, version_id)
        if row is None:
            raise Problem(404, "dispatch_version_missing", "Dispatch version was not found.")
        return version_detail(conn, row)


def prepare(version_id: UUID, order_ids: list[UUID] | None, actor_id) -> dict:
    with pool.connection() as conn:
        version = model.retrieve_version(conn, version_id, lock=True)
        if version is None:
            raise Problem(404, "dispatch_version_missing", "Dispatch version was not found.")
        ids = order_ids or None
        orders = model.mark_prepared(conn, version_id, ids)
        audit.record(conn, actor_id, "dispatch.orders_prepared", version_id,
                     {"requested": [str(value) for value in ids] if ids else "all",
                      "prepared": sum(1 for order in orders if order["status"] == "prepared")})
        refreshed = model.retrieve_version(conn, version_id)
        return version_detail(conn, refreshed)


def sign_order(version_id: UUID, order_id: UUID, note: str | None, actor_id) -> dict:
    with pool.connection() as conn:
        version = model.retrieve_version(conn, version_id)
        if version is None:
            raise Problem(404, "dispatch_version_missing", "Dispatch version was not found.")
        order = model.sign_order(conn, version_id, order_id, actor_id, note)
        if order is None:
            raise Problem(404, "repair_order_missing", "Repair order was not found in this dispatch version.")
        audit.record(conn, actor_id, "repair_order.signed", order_id,
                     {"version_id": str(version_id), "stand_id": order["stand_id"],
                      "idempotent": order["signed_by"] is not None and order["signed_by"] != actor_id})
        return version_detail(conn, version)


def activate(version_id: UUID, actor_id) -> dict:
    with pool.connection() as conn:
        version = model.activate_version(conn, version_id, actor_id)
        if version is None:
            raise Problem(404, "dispatch_version_missing", "Dispatch version was not found.")
        audit.record(conn, actor_id, "dispatch.version_activated", version_id,
                     {"lineage_key": version["lineage_key"], "version_no": version["version_no"]})
        return version_detail(conn, version)


def current(lineage_key: str) -> dict:
    with pool.connection() as conn:
        pointer = model.get_lineage_pointer(conn, lineage_key)
        if pointer is None or pointer["active_version_id"] is None:
            return {"lineage_key": lineage_key, "active": None}
        row = model.retrieve_version(conn, pointer["active_version_id"])
        if row is None or row["status"] != "active":
            return {"lineage_key": lineage_key, "active": None}
        return {"lineage_key": lineage_key, "active": version_detail(conn, row)}
