"""FastAPI 入口：证明题过程分核定服务。"""
from __future__ import annotations

from decimal import Decimal

from fastapi import FastAPI

from .schemas import AwardRow, GradeRequest, GradeResponse
from .solver import Point
from .staging import StagedGrader

# 进程级暂存器：按候选行集合复用组合判定，重启后无状态（不做持久化）。
grader = StagedGrader()

app = FastAPI(
    title="证明题过程分核定",
    version="1.0.0",
    description=(
        "一道证明题有多条解法、同一行答卷可能支撑多个评分点时的过程分核定。\n\n"
        "- 录入最多 12 个评分点：分值、可用答卷行号、可选前置组合（只引用前面的点）\n"
        "- 每个得分点选一行作证，同一行最多用一次，每点只计一次\n"
        "- 有前置要求的点，须至少一组前置点全部得分\n"
        "- 返回最高总分与一份注明证据行的给分表；"
        "只在部分最高分方案中得分的点会标记 `needs_review` 供老师复核"
    ),
)


@app.get("/health", summary="健康检查")
def health() -> dict:
    return {"status": "ok"}


@app.get("/", summary="服务信息")
def root() -> dict:
    return {
        "service": "证明题过程分核定",
        "docs": "/docs",
        "grade_endpoint": "POST /api/grade",
    }


@app.post("/api/grade", response_model=GradeResponse, summary="核定过程分")
def grade(req: GradeRequest) -> GradeResponse:
    # 转为求解器内部表示：前置序号 1-based -> 0-based，行号去重排序
    points = [
        Point(
            score=Decimal(str(p.score)),
            lines=tuple(sorted(set(p.lines))),
            prereq_groups=tuple(
                tuple(sorted(set(j - 1 for j in g))) for g in p.prereq_groups
            ),
        )
        for p in req.points
    ]
    result = grader.grade(points)

    labels = [p.label or f"P{i}" for i, p in enumerate(req.points, start=1)]
    review_set = set(result.review_points)
    table = [
        AwardRow(
            point=i + 1,
            label=labels[i],
            score=req.points[i].score,
            awarded=i in result.chosen_subset,
            evidence_line=result.assignment.get(i),
            needs_review=i in review_set,
        )
        for i in range(len(points))
    ]
    return GradeResponse(
        max_score=float(result.max_score),
        optimal_plan_count=len(result.optimal_subsets),
        table=table,
        review_points=[labels[i] for i in result.review_points],
    )
