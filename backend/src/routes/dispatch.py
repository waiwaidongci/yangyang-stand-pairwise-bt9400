"""Official renumber maps and dispatch-version / repair-order workflow."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from src.enums import Role
from src.schemas.dispatch import DispatchVersionCreate, PrepareInput, RenumberMapInput, SignInput
from src.security import current_user, require_any
from src.services import dispatch as dispatch_service

router = APIRouter(tags=["Dispatch versions and repair orders"])

DISPATCH_WRITERS = require_any(Role.ANALYST, Role.REVIEWER)


@router.post("/stand-renumber-maps", status_code=201)
def create_renumber_map(data: RenumberMapInput, user=Depends(DISPATCH_WRITERS)):
    return dispatch_service.create_map(data, user["id"])


@router.get("/stand-renumber-maps")
def list_renumber_maps(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return dispatch_service.list_maps(limit, offset)


@router.get("/stand-renumber-maps/{map_id}")
def get_renumber_map(map_id: UUID, _user=Depends(current_user)):
    return dispatch_service.get_map(map_id)


@router.post("/runs/{run_id}/dispatch-versions")
def create_dispatch_version(
    run_id: UUID,
    data: DispatchVersionCreate,
    user=Depends(DISPATCH_WRITERS),
):
    # Reuse the approved release + frozen plan through the same path as the
    # shift capacity endpoint, then persist an idempotent dispatch version.
    from src.services import exports

    released = exports.publication(run_id)
    plan = exports.handoff.plan(released["artifact"]["records"], data.capacity)
    version = dispatch_service.ensure_version(
        run_id=run_id, released=released, plan=plan, capacity=data.capacity,
        lineage_key=data.lineage_key, map_id=data.renumber_map_id, actor_id=user["id"],
    )
    status_code = 201 if version.get("created") else 200
    return JSONResponse(status_code=status_code, content=version)


@router.get("/runs/{run_id}/dispatch-versions")
def list_run_dispatch_versions(
    run_id: UUID,
    _user=Depends(current_user),
):
    return dispatch_service.list_versions(run_id=run_id, limit=100, offset=0)


@router.get("/dispatch-versions")
def list_dispatch_versions(
    run_id: UUID | None = None,
    lineage_key: str | None = Query(default=None, min_length=1, max_length=80),
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return dispatch_service.list_versions(
        run_id=run_id, lineage_key=lineage_key, limit=limit, offset=offset,
    )


@router.get("/dispatch/current")
def current_dispatch_version(
    lineage_key: Annotated[str, Query(min_length=1, max_length=80)] = "default",
    _user=Depends(current_user),
):
    """Read back the explicitly selected dispatch version; null while undecided."""
    return dispatch_service.current(lineage_key)


@router.get("/dispatch-versions/{version_id}")
def get_dispatch_version(version_id: UUID, _user=Depends(current_user)):
    return dispatch_service.get_version(version_id)


@router.post("/dispatch-versions/{version_id}/prepare")
def prepare_dispatch_version(
    version_id: UUID,
    data: PrepareInput | None = None,
    user=Depends(DISPATCH_WRITERS),
):
    order_ids = data.order_ids if data is not None else None
    return dispatch_service.prepare(version_id, order_ids, user["id"])


@router.post("/dispatch-versions/{version_id}/orders/{order_id}/sign")
def sign_repair_order(
    version_id: UUID,
    order_id: UUID,
    data: SignInput | None = None,
    user=Depends(DISPATCH_WRITERS),
):
    note = data.note if data is not None else None
    return dispatch_service.sign_order(version_id, order_id, note, user["id"])


@router.post("/dispatch-versions/{version_id}/activate")
def activate_dispatch_version(version_id: UUID, user=Depends(DISPATCH_WRITERS)):
    return dispatch_service.activate(version_id, user["id"])
