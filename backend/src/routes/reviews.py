from typing import Annotated
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from src.enums import Role, Verdict
from src.security import current_user, require
from src.services import exports, reviews


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    verdict: Verdict
    note: str = Field(min_length=8, max_length=600)


class ReviewItem(ReviewInput):
    run_id: UUID
    reviewer: str
    created_at: datetime


router = APIRouter(prefix="/runs/{run_id}", tags=["Review and handoff"])


@router.put("/review", response_model=ReviewItem)
def submit_review(run_id: UUID, data: ReviewInput, user=Depends(require(Role.REVIEWER))):
    return reviews.decide(run_id, user["id"], data)


@router.get("/release")
def release(run_id: UUID, _user=Depends(current_user)):
    return exports.publication(run_id)


@router.get("/release.csv", response_class=Response)
def download(run_id: UUID, _user=Depends(current_user)):
    release = exports.publication(run_id)
    return Response(
        exports.render_csv(release), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{release["resource"]}-{run_id}.csv"'},
    )


@router.get("/release/stand-repair-priority")
def handoff_plan(
    run_id: UUID,
    capacity: Annotated[int, Query(ge=0, le=500)],
    lineage_key: Annotated[str, Query(min_length=1, max_length=80)] = "default",
    renumber_map_id: UUID | None = None,
    user=Depends(current_user),
):
    return exports.allocation(
        run_id, capacity,
        lineage_key=lineage_key,
        renumber_map_id=renumber_map_id,
        actor_id=user["id"],
    )
