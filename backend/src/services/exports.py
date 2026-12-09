import csv
import io

from src.database import pool
from src.domain import handoff
from src.domain.contract import RESOURCE
from src.enums import Verdict
from src.errors import Problem
from src.models import reviews, runs


def publication(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        review = reviews.retrieve(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "release_not_approved", "Publication requires reviewer approval.")
    return {
        "release_id": run_id,
        "resource": RESOURCE,
        "dataset_id": run["dataset_id"],
        "dataset_sha256": run["report"]["dataset_sha256"],
        "handoff": run["report"]["handoff"],
        "artifact": run["report"]["artifact"],
        "review": review,
    }


def render_csv(release):
    artifact = release["artifact"]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=artifact["columns"])
    writer.writeheader()
    for row in artifact["records"]:
        # Untrusted sample IDs and categories must not become spreadsheet formulas.
        safe = {
            key: "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
            for key, value in row.items()
        }
        writer.writerow(safe)
    return buffer.getvalue()


def allocation(run_id, capacity, lineage_key="default", renumber_map_id=None, actor_id=None):
    released = publication(run_id)
    plan = handoff.plan(released["artifact"]["records"], capacity)
    # Persist (or idempotently reuse) the frozen dispatch version so the
    # capacity readback also returns the dispatch version and its orders.
    from src.services import dispatch as dispatch_service

    dispatch_version = dispatch_service.ensure_version(
        run_id=run_id,
        released=released,
        plan=plan,
        capacity=capacity,
        lineage_key=lineage_key,
        map_id=renumber_map_id,
        actor_id=actor_id,
    )
    return {
        **plan,
        "capacity": capacity,
        "release_id": released["release_id"],
        "dataset_sha256": released["dataset_sha256"],
        "action": released["handoff"]["action"],
        # 回读门槛：冻结在发布里的复核结论（阈值、观测值、是否合格、动作）。
        "gate": released["handoff"],
        # 回读派工版本：按本发布+容量冻结的版本，重复读取/重跑返回同一版本。
        "dispatch_version": dispatch_version,
    }
