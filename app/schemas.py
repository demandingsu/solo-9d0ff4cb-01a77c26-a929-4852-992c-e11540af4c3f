"""API 请求/响应模型与录入校验。"""
from __future__ import annotations

from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

LineNo = Annotated[int, Field(ge=1, description="答卷行号，从 1 开始")]

# /docs 中的默认示例：一道题有两条独立证法路径，结论点只需任一路径成立。
# 两条路径核心都可用第 2 行作证，但同一行最多用一次 -> 最优方案有两份，
# 两个路径核心点只在部分最高分方案中得分，会被标记复核。
DOCS_EXAMPLE = {
    "points": [
        {"label": "设定与辅助线", "score": 2, "lines": [1]},
        {"label": "全等路径核心", "score": 3, "lines": [2], "prereq_groups": [[1]]},
        {"label": "相似路径核心", "score": 3, "lines": [2], "prereq_groups": [[1]]},
        {"label": "结论", "score": 2, "lines": [4], "prereq_groups": [[2], [3]]},
    ]
}


class PointIn(BaseModel):
    """单个评分点的录入。"""

    model_config = ConfigDict(extra="forbid")

    label: Optional[str] = Field(
        default=None, max_length=32, description="显示名称，缺省自动命名为 P1..P12"
    )
    score: float = Field(gt=0, le=1000, description="分值，可含小数，如 1.5")
    lines: list[LineNo] = Field(
        min_length=1, description="可作证该点的答卷行号列表（1-based）"
    )
    prereq_groups: list[list[int]] = Field(
        default_factory=list,
        description=(
            "前置组合（可空，表示无前置要求）：至少一组内的点全部得分，本点才可给分。"
            "组内用 1-based 序号引用排在前面的点，如 [[1],[2,3]] 表示"
            "“第1点得分”或“第2、3点都得分”"
        ),
    )


class GradeRequest(BaseModel):
    """过程分核定请求：最多 12 个评分点。"""

    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [DOCS_EXAMPLE]}
    )

    points: list[PointIn] = Field(
        min_length=1, max_length=12, description="评分点列表，最多 12 个"
    )

    @model_validator(mode="after")
    def _check_points(self) -> "GradeRequest":
        labels: list[str] = []
        for i, p in enumerate(self.points, start=1):
            for g in p.prereq_groups:
                if not g:
                    raise ValueError(f"第 {i} 点：前置组合不能为空组")
                if len(set(g)) != len(g):
                    raise ValueError(f"第 {i} 点：前置组合内序号重复")
                for j in g:
                    if not 1 <= j < i:
                        raise ValueError(
                            f"第 {i} 点：前置只能引用排在前面的点"
                            f"（可用 1..{i - 1}），收到 {j}"
                        )
            labels.append(p.label or f"P{i}")
        if len(set(labels)) != len(labels):
            raise ValueError("label 重复，请保证每个评分点名称唯一")
        return self


class AwardRow(BaseModel):
    """给分表中的一行。"""

    point: int = Field(description="评分点 1-based 序号")
    label: str = Field(description="显示名称")
    score: float = Field(description="该点满分值")
    awarded: bool = Field(description="选定方案中是否给分")
    evidence_line: Optional[int] = Field(
        description="选定方案中作证的答卷行号；未给分为 null"
    )
    needs_review: bool = Field(
        description="该点只在部分最高分方案中得分，建议老师复核"
    )


class GradeResponse(BaseModel):
    max_score: float = Field(description="最高总分")
    optimal_plan_count: int = Field(
        description="达到最高分的方案数（按得分点集合计，不区分证据行选法）"
    )
    table: list[AwardRow] = Field(description="一份最优给分表（注明证据行）")
    review_points: list[str] = Field(description="需老师复核的评分点名称列表")
