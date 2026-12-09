"""Input contract for 合唱团谱架成对修复排程."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-stand-pairwise-bt'
TITLE = '合唱团谱架成对修复排程'
METHOD = 'Bradley–Terry 成对优先级模型'
TEAM = '迴声社区合唱团三人设备养护组'
WORKFLOW = '排练结束后两人同时查看待修谱架，临时决定哪件先送台。不同志愿者的单项打分标准有差异，同件复查常有分歧，按报修时间单排会延误下一场需要的谱架。'
DOWNSTREAM = '把经成对取舍拟合的优先级、待重比谱架和按声部轮转的送修名单交给维修台。'
RESOURCE = 'music-stand-priority-pairs'
SAMPLE_FILE = 'huisheng-stand-comparisons-S12.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    left_stand: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    right_stand: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    left_section: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    right_section: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    left_rehearsal_hours: float = Field(ge=0, le=336)
    right_rehearsal_hours: float = Field(ge=0, le=336)
    left_first: int = Field(ge=0, le=1)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    shrinkage: float = Field(0.12, ge=0.03, le=0.5)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
