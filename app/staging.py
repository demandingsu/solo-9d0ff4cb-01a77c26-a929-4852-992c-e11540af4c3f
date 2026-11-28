"""候选行暂存与组合判定复用（/api/grade 提速层）。

教研组用同一份样卷反复试调分值与前置要求时，"某组得分点能否配齐互不冲突的
证据行"只取决于两点：

- 选中了哪些评分点（点组合，用位掩码表示）；
- 每个评分点当前可引用哪些答卷行（候选行集合）。

与分值、前置要求均无关。因此按"候选行集合"做键暂存每套候选行下各组合的
判定（可行连证据分配一起存，不可行同样存判定），试调时直接沿用：

- 首次试算一套候选行：只对满足前置要求的组合做二分图匹配；
- 再次试算同一套候选行（改分值、放宽/收紧前置）：已查过的组合直接取判定，
  放宽前置后仅补查"本次才纳入且尚无判定"的组合；
- 候选行改动：键不同，另开一套暂存条目以新证据重新判定，旧条目按 LRU 淘汰；
- 两套细则交替试算：各自命中各自的暂存条目，出分互不串扰。

暂存是有界的：最多保留 ``max_staged_sets`` 套候选行，每套至多 2^n 条组合判定
（n 为评分点数），即每套暂存量的上限只取决于评分点数量与候选行规模。
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from decimal import Decimal

from .solver import MAX_POINTS, Point, SolveResult, _find_assignment, _prereqs_satisfied

# 服务只暂存有限套候选行；每套至多 2^12 条判定，条目数有界、内存可控。
DEFAULT_MAX_STAGED_SETS = 8

# 暂存字典中区分"尚无判定"与"已判定为配不齐（None）"的哨兵。
_NO_VERDICT = object()
_INFEASIBLE = object()

# 一套候选行的暂存条目：组合掩码 -> 证据分配 dict（可行）或 _INFEASIBLE。
VerdictBook = dict[int, object]
# 暂存键：每个评分点规范化后的候选行元组（长度即评分点数）。
LineSetKey = tuple[tuple[int, ...], ...]


def _line_set_key(points: list[Point]) -> LineSetKey:
    """由各点评分候选行构成暂存键（行号去重排序，与 API 层规范化保持一致）。"""
    return tuple(p.lines for p in points)


class StagedGrader:
    """带候选行暂存的核定器（线程安全，FastAPI 同步端点跑在线程池中）。"""

    def __init__(self, max_staged_sets: int = DEFAULT_MAX_STAGED_SETS) -> None:
        if max_staged_sets < 1:
            raise ValueError("max_staged_sets 须 >= 1")
        self._max_staged_sets = max_staged_sets
        self._staged: OrderedDict[LineSetKey, VerdictBook] = OrderedDict()
        self._lock = threading.RLock()
        # 自测计数器：证据匹配次数、判定命中/新查次数、暂存集淘汰次数。
        self.matching_calls = 0
        self.verdict_hits = 0
        self.verdict_misses = 0
        self.evictions = 0

    # ---------- 暂存管理 ----------

    def _get_book(self, key: LineSetKey) -> VerdictBook:
        """取一套候选行的判定簿；不存在则新建并按 LRU 有界淘汰。"""
        book = self._staged.get(key)
        if book is not None:
            self._staged.move_to_end(key)
            return book
        book = {}
        self._staged[key] = book
        while len(self._staged) > self._max_staged_sets:
            self._staged.popitem(last=False)
            self.evictions += 1
        return book

    def _verdict_for(
        self, book: VerdictBook, mask: int, idxs: list[int], points: list[Point]
    ) -> dict[int, int] | None:
        """取一个组合的配齐判定；无判定时才做二分图匹配并落档（含配不齐）。"""
        cached = book.get(mask, _NO_VERDICT)
        if cached is not _NO_VERDICT:
            self.verdict_hits += 1
            return None if cached is _INFEASIBLE else cached  # type: ignore[return-value]
        self.verdict_misses += 1
        self.matching_calls += 1
        assignment = _find_assignment(idxs, points)
        book[mask] = _INFEASIBLE if assignment is None else assignment
        return assignment

    # ---------- 对外接口 ----------

    def grade(self, points: list[Point]) -> SolveResult:
        """按当次录入核定过程分；候选行不变时复用已暂存的组合判定。"""
        n = len(points)
        if not 1 <= n <= MAX_POINTS:
            raise ValueError(f"评分点数量须在 1..{MAX_POINTS} 之间")

        with self._lock:
            book = self._get_book(_line_set_key(points))

            best: Decimal | None = None
            optimal_masks: list[int] = []
            for mask in range(1 << n):
                # 前置要求随当次细则校验；不满足前置的组合本次不纳入，也不补查。
                if not _prereqs_satisfied(mask, n, points):
                    continue
                idxs = [i for i in range(n) if (mask >> i) & 1]
                assignment = self._verdict_for(book, mask, idxs, points)
                if assignment is None:
                    continue  # 含"新查配不齐"与"沿用配不齐判定"两种情形
                total = sum((points[i].score for i in idxs), Decimal(0))
                if best is None or total > best:
                    best = total
                    optimal_masks = [mask]
                elif total == best:
                    optimal_masks.append(mask)

            # 展示方案选择规则与原求解器完全一致：给分点更多优先，再取掩码最小。
            chosen_mask = max(optimal_masks, key=lambda m: (bin(m).count("1"), -m))
            chosen = frozenset(i for i in range(n) if (chosen_mask >> i) & 1)
            # 展示用证据分配直接沿用该组合已落档的匹配结果，不再重复匹配。
            cached_assignment = book[chosen_mask]
            assert cached_assignment is not _INFEASIBLE
            assignment = dict(cached_assignment)  # type: ignore[arg-type]

            k = len(optimal_masks)
            review = [
                i for i in range(n)
                if 0 < sum(1 for m in optimal_masks if (m >> i) & 1) < k
            ]

            return SolveResult(
                max_score=best if best is not None else Decimal(0),
                optimal_subsets=[
                    frozenset(i for i in range(n) if (m >> i) & 1)
                    for m in optimal_masks
                ],
                chosen_subset=chosen,
                assignment=assignment,
                review_points=review,
            )

    def stats(self) -> dict[str, int]:
        """自测/观测用计数（响应格式不变，不暴露为 API 字段）。"""
        with self._lock:
            return {
                "matching_calls": self.matching_calls,
                "verdict_hits": self.verdict_hits,
                "verdict_misses": self.verdict_misses,
                "evictions": self.evictions,
                "staged_sets": len(self._staged),
            }

    def reset_stats(self) -> None:
        with self._lock:
            self.matching_calls = 0
            self.verdict_hits = 0
            self.verdict_misses = 0
            self.evictions = 0
