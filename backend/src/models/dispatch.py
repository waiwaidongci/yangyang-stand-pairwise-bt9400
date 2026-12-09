"""PostgreSQL access for renumber maps, dispatch versions and repair orders."""
from uuid import uuid4

from psycopg.types.json import Jsonb


VERSION_COLUMNS = (
    "id, run_id, dataset_id, capacity, version_no, lineage_key, status, "
    "renumber_map_id, gate, plan, created_by, created_at, prepared_at, "
    "activated_at, activated_by"
)
ORDER_COLUMNS = (
    "id, version_id, run_id, position, stand_id, canonical_key, section, "
    "rehearsal_hours, priority_probability, status, material_ready_at, "
    "signed_at, signed_by, sign_note, created_at"
)


def insert_renumber_map(conn, name, mappings, actor_id):
    return conn.execute(
        "INSERT INTO stand_renumber_maps(id, name, mappings, created_by) "
        "VALUES (%s, %s, %s, %s) RETURNING id, name, mappings, created_by, created_at",
        (uuid4(), name, Jsonb(mappings), actor_id),
    ).fetchone()


def list_renumber_maps(conn, limit, offset):
    return conn.execute(
        "SELECT id, name, mappings, created_at FROM stand_renumber_maps "
        "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def retrieve_renumber_map(conn, map_id):
    return conn.execute(
        "SELECT id, name, mappings, created_by, created_at FROM stand_renumber_maps WHERE id=%s",
        (map_id,),
    ).fetchone()


def get_version_by_run_capacity(conn, run_id, capacity):
    return conn.execute(
        f"SELECT {VERSION_COLUMNS} FROM dispatch_versions WHERE run_id=%s AND capacity=%s",
        (run_id, capacity),
    ).fetchone()


def next_version_no(conn, lineage_key):
    row = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) + 1 AS next_no "
        "FROM dispatch_versions WHERE lineage_key=%s",
        (lineage_key,),
    ).fetchone()
    return int(row["next_no"])


def insert_version(conn, *, run_id, dataset_id, capacity, version_no, lineage_key,
                    renumber_map_id, gate, plan, created_by):
    return conn.execute(
        f"INSERT INTO dispatch_versions("
        f"id, run_id, dataset_id, capacity, version_no, lineage_key, status, "
        f"renumber_map_id, gate, plan, created_by) "
        f"VALUES (%s,%s,%s,%s,%s,%s,'open',%s,%s,%s,%s) RETURNING {VERSION_COLUMNS}",
        (uuid4(), run_id, dataset_id, capacity, version_no, lineage_key,
         renumber_map_id, Jsonb(gate), Jsonb(plan), created_by),
    ).fetchone()


def retrieve_version(conn, version_id, lock=False):
    statement = f"SELECT {VERSION_COLUMNS} FROM dispatch_versions WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (version_id,)).fetchone()


def list_versions(conn, run_id=None, lineage_key=None, limit=50, offset=0):
    where = []
    args = []
    if run_id is not None:
        where.append("run_id=%s")
        args.append(run_id)
    if lineage_key is not None:
        where.append("lineage_key=%s")
        args.append(lineage_key)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    return conn.execute(
        f"SELECT {VERSION_COLUMNS}, "
        "(SELECT count(*) FROM repair_orders o WHERE o.version_id=v.id) AS order_count, "
        "(SELECT count(*) FROM repair_orders o WHERE o.version_id=v.id AND o.status='signed') AS signed_count "
        f"FROM dispatch_versions v {clause} "
        "ORDER BY lineage_key, version_no DESC, created_at DESC LIMIT %s OFFSET %s",
        (*args, limit, offset),
    ).fetchall()


def insert_orders(conn, version_id, run_id, orders):
    if not orders:
        return []
    records = [
        (uuid4(), version_id, run_id, order["position"], order["stand_id"],
         order["canonical_key"], order["section"], order["rehearsal_hours"],
         order["priority_probability"], order["status"])
        for order in orders
    ]
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO repair_orders("
            "id, version_id, run_id, position, stand_id, canonical_key, section, "
            "rehearsal_hours, priority_probability, status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            records,
        )
    return list_orders(conn, version_id)


def list_orders(conn, version_id):
    return conn.execute(
        f"SELECT {ORDER_COLUMNS} FROM repair_orders WHERE version_id=%s ORDER BY position, id",
        (version_id,),
    ).fetchall()


def list_carried(conn, version_id):
    return conn.execute(
        "SELECT c.id, c.version_id, c.order_id, c.canonical_key, c.stand_id, c.created_at, "
        "o.stand_id AS signed_stand_id, o.version_id AS signed_version_id "
        "FROM dispatch_carried_orders c JOIN repair_orders o ON o.id=c.order_id "
        "WHERE c.version_id=%s ORDER BY c.id",
        (version_id,),
    ).fetchall()


def insert_carried(conn, version_id, carried):
    for item in carried:
        conn.execute(
            "INSERT INTO dispatch_carried_orders(version_id, order_id, canonical_key, stand_id) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (version_id, canonical_key) DO NOTHING",
            (version_id, item["signed_order_id"], item["canonical_key"], item["stand_id"]),
        )


def signed_orders_in_lineage(conn, lineage_key):
    return conn.execute(
        "SELECT o.* FROM repair_orders o "
        "JOIN dispatch_versions v ON v.id=o.version_id "
        "WHERE v.lineage_key=%s AND o.status='signed' ORDER BY o.signed_at, o.position",
        (lineage_key,),
    ).fetchall()


def mark_prepared(conn, version_id, order_ids):
    if order_ids:
        conn.execute(
            "UPDATE repair_orders SET status='prepared', material_ready_at=now() "
            "WHERE version_id=%s AND status='planned' AND id = ANY(%s)",
            (version_id, list(order_ids)),
        )
    else:
        conn.execute(
            "UPDATE repair_orders SET status='prepared', material_ready_at=now() "
            "WHERE version_id=%s AND status='planned'",
            (version_id,),
        )
    conn.execute(
        "UPDATE dispatch_versions SET prepared_at=now(), "
        "status=CASE WHEN status='open' THEN 'prepared' ELSE status END "
        "WHERE id=%s AND prepared_at IS NULL",
        (version_id,),
    )
    return list_orders(conn, version_id)


def sign_order(conn, version_id, order_id, actor_id, note):
    row = conn.execute(
        "UPDATE repair_orders SET status='signed', signed_at=now(), signed_by=%s, sign_note=%s "
        "WHERE id=%s AND version_id=%s AND status <> 'signed' RETURNING " + ORDER_COLUMNS,
        (actor_id, note, order_id, version_id),
    ).fetchone()
    if row is None:
        row = conn.execute(
            f"SELECT {ORDER_COLUMNS} FROM repair_orders WHERE id=%s AND version_id=%s",
            (order_id, version_id),
        ).fetchone()
    return row


def activate_version(conn, version_id, actor_id):
    version = retrieve_version(conn, version_id, lock=True)
    if version is None:
        return None
    conn.execute(
        "UPDATE dispatch_versions SET status='superseded' "
        "WHERE lineage_key=%s AND id <> %s AND status IN ('open','prepared','active')",
        (version["lineage_key"], version_id),
    )
    conn.execute(
        "UPDATE dispatch_versions SET status='active', activated_at=now(), activated_by=%s "
        "WHERE id=%s",
        (actor_id, version_id),
    )
    conn.execute(
        "INSERT INTO dispatch_lineages(lineage_key, active_version_id, updated_at, updated_by) "
        "VALUES (%s, %s, now(), %s) "
        "ON CONFLICT (lineage_key) DO UPDATE SET active_version_id=EXCLUDED.active_version_id, "
        "updated_at=now(), updated_by=EXCLUDED.updated_by",
        (version["lineage_key"], version_id, actor_id),
    )
    return retrieve_version(conn, version_id)


def get_lineage_pointer(conn, lineage_key):
    return conn.execute(
        "SELECT lineage_key, active_version_id, updated_at, updated_by "
        "FROM dispatch_lineages WHERE lineage_key=%s",
        (lineage_key,),
    ).fetchone()
