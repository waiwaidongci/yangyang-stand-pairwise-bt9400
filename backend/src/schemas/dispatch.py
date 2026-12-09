"""Request/response schemas for renumber maps and dispatch versions."""
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RenumberMapInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    mappings: dict[str, str] = Field(min_length=1, max_length=500)

    def normalized(self) -> dict[str, str]:
        return {old: new for old, new in self.mappings.items() if old and new and old != new}


class DispatchVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capacity: int = Field(default=5, ge=0, le=500)
    lineage_key: str = Field(default="default", min_length=1, max_length=80,
                             pattern=r"^[A-Za-z0-9._-]+$")
    renumber_map_id: UUID | None = None


class PrepareInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_ids: list[UUID] | None = Field(default=None, max_length=500)


class SignInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str | None = Field(default=None, max_length=600)
