"""证明题过程分核定核心求解器。

规则模型：
- 每个评分点需选一行答卷作为证据，同一行最多用一次，每个点最多计一次；
- 有前置组合的点，至少一组前置点全部得分，本点才可给分；
- 前置只能引用排在前面的点（在 API 层校验，求解器假定已满足）。

点数 <= 12，直接枚举全部子集（2^12 = 4096）：
对每个子集校验前置约束，并用二分图匹配判断证据行可否互不冲突地分配；
在可行子集中求最大权和，并收集所有达到最高分的子集，
用于判定"只在部分最高分方案中得分、需老师复核"的点。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

MAX_POINTS = 12


@dataclass(frozen=True)
class Point:
    """评分点（内部表示，下标 0-based）。"""

    score: Decimal                                # 分值（Decimal 精确求和）
    lines: tuple[int, ...]                        # 可作证该点的答卷行号（1-based）
    prereq_groups: tuple[tuple[int, ...], ...] = ()  # 前置组合，元素为 0-based 点下标


@dataclass
class SolveResult:
    max_score: Decimal                     # 最高总分
    optimal_subsets: list[frozenset]       # 所有达到最高分的点集（按点集合计）
    chosen_subset: frozenset               # 选定展示的一份最优方案
    assignment: dict[int, int]             # chosen_subset 的证据行分配：点下标 -> 行号
    review_points: list[int]               # 只在部分最优方案中得分的点下标


def _find_assignment(idxs: list[int], points: list[Point]) -> dict[int, int] | None:
    """二分图匹配（增广路）：为 idxs 中每个点分配互不相同的证据行。

    成功返回 {点下标: 行号}，失败返回 None。
    """
    match_line: dict[int, int] = {}  # 行号 -> 点下标

    def augment(i: int, seen: set[int]) -> bool:
        for ln in points[i].lines:
            if ln in seen:
                continue
            seen.add(ln)
            if ln not in match_line or augment(match_line[ln], seen):
                match_line[ln] = i
                return True
        return False

    for i in idxs:
        if not augment(i, set()):
            return None
    return {i: ln for ln, i in match_line.items()}


def _prereqs_satisfied(mask: int, n: int, points: list[Point]) -> bool:
    """检查 mask 中被选点的前置约束：有前置组合的点须至少一组全部被选。"""
    for i in range(n):
        if not (mask >> i) & 1:
            continue
        groups = points[i].prereq_groups
        if groups and not any(all((mask >> j) & 1 for j in g) for g in groups):
            return False
    return True


def solve(points: list[Point]) -> SolveResult:
    """枚举所有子集，返回最高总分、全部最优方案及复核标记。"""
    n = len(points)
    if not 1 <= n <= MAX_POINTS:
        raise ValueError(f"评分点数量须在 1..{MAX_POINTS} 之间")

    best: Decimal | None = None
    optimal_masks: list[int] = []
    for mask in range(1 << n):
        if not _prereqs_satisfied(mask, n, points):
            continue
        idxs = [i for i in range(n) if (mask >> i) & 1]
        if _find_assignment(idxs, points) is None:
            continue
        total = sum((points[i].score for i in idxs), Decimal(0))
        if best is None or total > best:
            best = total
            optimal_masks = [mask]
        elif total == best:
            optimal_masks.append(mask)

    # 展示方案：并列最高分时优先给分点更多（过程分从宽），再取掩码最小者保证确定性
    chosen_mask = max(optimal_masks, key=lambda m: (bin(m).count("1"), -m))
    chosen = frozenset(i for i in range(n) if (chosen_mask >> i) & 1)
    assignment = _find_assignment(sorted(chosen), points) or {}

    k = len(optimal_masks)
    review = [
        i for i in range(n)
        if 0 < sum(1 for m in optimal_masks if (m >> i) & 1) < k
    ]

    return SolveResult(
        max_score=best if best is not None else Decimal(0),
        optimal_subsets=[
            frozenset(i for i in range(n) if (m >> i) & 1) for m in optimal_masks
        ],
        chosen_subset=chosen,
        assignment=assignment,
        review_points=review,
    )
