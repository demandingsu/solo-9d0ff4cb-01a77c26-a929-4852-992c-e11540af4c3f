"""实测：教研组试调细则时，暂存前后的核分结果与证据匹配次数。

场景（同一份样卷，12 个评分点，制造较多行冲突）：
1. 首轮按 v1 细则（含较严前置）试算；
2. 只改分值再试算；
3. 放宽前置（去掉部分前置要求）再试算；
4. 收紧回 v1；
5. 修改某点候选行后再试算；
6. 两版细则交替试算。

每轮分别用朴素求解器 solve（全量匹配）与 StagedGrader（判定复用）计算，
核对两者核分结果逐项一致，并对比证据匹配次数。
运行：python -I demo/measure.py
"""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.solver as solver_mod
from app.solver import Point, solve
from app.staging import StagedGrader


def P(score: str, lines: list[int], groups: tuple = ()) -> Point:
    return Point(
        score=Decimal(score),
        lines=tuple(sorted(set(lines))),
        prereq_groups=tuple(tuple(sorted(set(g))) for g in groups),
    )


# 12 点、行号池 1..8，制造共享行冲突
def build(relax: bool = False, rescore: bool = False, change_lines: bool = False):
    s = lambda a, b: b if rescore else a  # noqa: E731
    p3_lines = [7, 8] if change_lines else [3, 4]
    return [
        P(s("2", "20"), [1, 2]),
        P(s("3", "30"), [2, 3]),
        P(s("1.5", "15"), p3_lines),
        P(s("4", "40"), [3, 4], () if relax else ((0,),)),
        P(s("2.5", "25"), [4, 5], () if relax else ((1,),)),
        P(s("5", "50"), [5, 6], ((0, 1),)),
        P(s("3", "33"), [6, 7], ((2,),)),
        P(s("2", "22"), [7, 8], ((3,), (4,))),
        P(s("1", "11"), [1, 8]),
        P(s("3.5", "35"), [2, 5], ((5,),)),
        P(s("2", "24"), [3, 6], ((6,),)),
        P(s("4", "44"), [4, 7], ((7,), (8,))),
    ]


def brief(result) -> tuple:
    return (
        float(result.max_score),
        len(result.optimal_subsets),
        sorted(result.chosen_subset),
        dict(result.assignment),
        list(result.review_points),
    )


def plain_solve_with_count(points):
    """朴素求解，并统计本轮实际二分图匹配次数。"""
    calls = 0
    orig = solver_mod._find_assignment

    def counting(idxs, pts):
        nonlocal calls
        calls += 1
        return orig(idxs, pts)

    solver_mod._find_assignment = counting
    try:
        result = solve(points)
    finally:
        solver_mod._find_assignment = orig
    return result, calls


def main() -> None:
    staged = StagedGrader()
    rounds = [
        ("v1 严前置 首次试算", build()),
        ("v1 仅改分值", build(rescore=True)),
        ("放宽前置", build(relax=True)),
        ("收紧回 v1", build()),
        ("改候选行（P3 行集变更）", build(change_lines=True)),
        ("两版交替：放宽前置", build(relax=True)),
        ("两版交替：v1 严前置", build()),
    ]

    print(f"{'轮次':<26}{'朴素匹配':>8}{'暂存匹配':>8}{'命中':>6}{'新查':>6}  结果一致")
    plain_total = 0
    results = {}
    for name, points in rounds:
        plain, plain_round = plain_solve_with_count(points)
        plain_total += plain_round

        before = staged.stats()
        staged_result = staged.grade(points)
        after = staged.stats()
        staged_round = after["matching_calls"] - before["matching_calls"]

        same = brief(plain) == brief(staged_result)
        assert same, f"{name} 结果不一致！"
        print(f"{name:<26}{plain_round:>8}{staged_round:>8}"
              f"{after['verdict_hits'] - before['verdict_hits']:>6}"
              f"{after['verdict_misses'] - before['verdict_misses']:>6}  {same}")
        results[name] = brief(plain)

    st = staged.stats()
    print("-" * 78)
    print(f"{'合计':<26}{plain_total:>8}{st['matching_calls']:>8}"
          f"（暂存集 {st['staged_sets']} 套，淘汰 {st['evictions']} 次）")
    print()
    print("各轮核分结果（最高分 / 最优方案数 / 展示给分点(1-based) / 复核点）：")
    for name, (ms, k, chosen, _assign, review) in results.items():
        print(f"  {name:<26} max={ms:<6} plans={k:<3} "
              f"awarded={[i + 1 for i in chosen]} review={[i + 1 for i in review]}")


if __name__ == "__main__":
    main()
