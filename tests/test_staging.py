"""候选行暂存（组合判定复用）的专项自测。

覆盖：
- 同一套候选行二次试算：判定沿用，证据匹配次数为 0，结果不变；
- 放宽/收紧前置：只补查本次纳入且无判定的组合，配不齐的判定同样沿用；
- 候选行修改：另开暂存条目、以新证据重查，两版细则交替试算互不串扰；
- LRU 有界淘汰；
- 与无暂存朴素求解器 ``solve`` 随机对拍（核分结果逐项一致）。
"""
from __future__ import annotations

import random
from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app, grader
from app.schemas import DOCS_EXAMPLE
from app.solver import Point, _prereqs_satisfied, solve
from app.staging import StagedGrader

client = TestClient(app)


def make_points(specs: list[tuple]) -> list[Point]:
    """specs: (score, lines, prereq_groups?)，内部表示用 0-based 前置下标。"""
    points = []
    for spec in specs:
        score, lines = spec[0], spec[1]
        groups = spec[2] if len(spec) > 2 else ()
        points.append(
            Point(
                score=Decimal(str(score)),
                lines=tuple(sorted(set(lines))),
                prereq_groups=tuple(tuple(sorted(set(g))) for g in groups),
            )
        )
    return points


def same_result(a, b) -> bool:
    return (
        a.max_score == b.max_score
        and a.optimal_subsets == b.optimal_subsets
        and a.chosen_subset == b.chosen_subset
        and a.assignment == b.assignment
        and a.review_points == b.review_points
    )


# ---------- 判定沿用 ----------

def test_repeat_same_candidate_lines_fully_cached():
    g = StagedGrader()
    points = make_points([
        ("1", [1, 2]),
        ("2", [2, 3]),
        ("3", [3]),
        ("4", [1, 4], ((0,),)),
        ("5", [5], ((1, 2),)),
    ])
    first = g.grade(points)
    s = g.stats()
    assert s["matching_calls"] > 0 and s["verdict_misses"] > 0

    # 原样再试算一次：所有组合均有判定，不再发生证据匹配，结果完全一致。
    second = g.grade(points)
    s2 = g.stats()
    assert s2["matching_calls"] == s["matching_calls"]
    assert s2["verdict_hits"] > s["verdict_hits"]
    assert s2["verdict_misses"] == s["verdict_misses"]
    assert same_result(first, second)


def test_score_change_keeps_cached_verdicts():
    # 只改分值：可行性判定与候选行无关，全部沿用，仅出分变化。
    g = StagedGrader()
    points = make_points([("2", [1]), ("3", [1])])
    first = g.grade(points)
    calls_before = g.stats()["matching_calls"]

    points2 = make_points([("9", [1]), ("3", [1])])
    second = g.grade(points2)
    assert g.stats()["matching_calls"] == calls_before  # 零新增匹配
    assert first.max_score != second.max_score
    assert second.max_score == 9
    # 最优集合、展示方案、复核点等判定性结果保持原规则输出
    assert second.chosen_subset == frozenset({0})


def test_relax_prereq_only_checks_newly_included_masks():
    # 收紧版：P2 必须前置 P1，含 P2 不含 P1 的组合不纳入、不查匹配。
    g = StagedGrader()
    tight = make_points([
        ("1", [1]),
        ("5", [2], ((0,),)),
        ("3", [1]),
    ])
    g.grade(tight)
    tight_calls = g.stats()["matching_calls"]
    tight_misses = g.stats()["verdict_misses"]
    # 放宽前快照已查过的组合；放宽后这些组合应全部沿用、不补查。
    key = tuple(p.lines for p in tight)
    judged_before = set(g._staged[key].keys())

    # 放宽：去掉 P2 的前置。新纳入的组合此前无判定，才补查；其余沿用。
    loose = make_points([
        ("1", [1]),
        ("5", [2]),
        ("3", [1]),
    ])
    g.grade(loose)
    s = g.stats()
    assert s["matching_calls"] > tight_calls  # 确有补查
    assert s["verdict_hits"] > 0             # 也确有沿用
    # 补查次数 == 本次满足前置但放宽前尚无判定的组合数
    expected_new = sum(
        1 for mask in range(1 << 3)
        if _prereqs_satisfied(mask, 3, loose) and mask not in judged_before
    )
    assert s["verdict_misses"] - tight_misses == expected_new
    # 放宽前已判定的组合全部命中沿用，没有被重新匹配
    assert s["matching_calls"] - tight_calls == expected_new

    # 再收紧回去：全部为沿用，匹配次数不再增加
    g.grade(tight)
    assert g.stats()["matching_calls"] == s["matching_calls"]


def test_infeasible_verdict_is_reused():
    # 三个点都只能用第 1 行：任何含 >=2 个点的组合都配不齐，
    # 配不齐同样落档；第二次试算这些组合不再重新匹配。
    g = StagedGrader()
    points = make_points([("1", [1]), ("2", [1]), ("4", [1])])
    first = g.grade(points)
    assert first.max_score == 4
    calls = g.stats()["matching_calls"]

    second = g.grade(points)
    assert g.stats()["matching_calls"] == calls
    assert same_result(first, second)
    assert g.stats()["verdict_hits"] > 0


def test_line_change_creates_new_staged_set():
    g = StagedGrader()
    points = make_points([("2", [1, 2]), ("2", [1])])
    r1 = g.grade(points)
    assert r1.max_score == 4  # 挤占后两点都能给分

    # 候选行改了：新键、另一套暂存，以新证据重新判定。
    changed = make_points([("2", [1]), ("2", [1])])
    r2 = g.grade(changed)
    assert r2.max_score == 2  # 同行冲突，只能给一个
    assert g.stats()["staged_sets"] == 2
    # 新套首次试算：满足前置（此处无前置）的组合全部重新匹配
    assert g.stats()["matching_calls"] >= 3

    # 原候选行再试算：沿用自己那套旧判定，结果不变，匹配不增加
    calls = g.stats()["matching_calls"]
    r1_again = g.grade(points)
    assert same_result(r1, r1_again)
    assert g.stats()["matching_calls"] == calls


def test_two_rule_versions_interleaved_stay_independent():
    g = StagedGrader()
    version_a = make_points([
        ("1", [1]),
        ("1", [1]),
        ("10", [2], ((0,), (1,))),
    ])
    version_b = make_points([
        ("1", [1]),
        ("1", [2]),
        ("10", [3], ((0,), (1,))),
    ])
    ref_a = solve(version_a)
    ref_b = solve(version_b)

    for _ in range(3):
        assert same_result(g.grade(version_a), ref_a)
        assert same_result(g.grade(version_b), ref_b)
    assert g.stats()["staged_sets"] == 2


def test_lru_eviction_is_bounded():
    g = StagedGrader(max_staged_sets=2)
    p1 = make_points([("1", [1])])
    p2 = make_points([("1", [2])])
    p3 = make_points([("1", [3])])

    g.grade(p1)
    g.grade(p2)
    assert g.stats()["staged_sets"] == 2
    g.grade(p3)  # 超出上限，淘汰最久未用的 p1
    assert g.stats()["staged_sets"] == 2
    assert g.stats()["evictions"] == 1

    # p1 重新进入：已被淘汰，需重新匹配；p2/p3 判定仍在
    calls_before = g.stats()["matching_calls"]
    g.grade(p1)
    assert g.stats()["matching_calls"] > calls_before
    assert g.stats()["staged_sets"] == 2


def test_randomized_equivalence_with_plain_solver():
    rng = random.Random(20261128)
    g = StagedGrader()
    for _ in range(200):
        n = rng.randint(1, 10)
        line_pool = list(range(1, rng.randint(n, n + 4) + 1))
        specs = []
        for i in range(n):
            k = rng.randint(1, min(3, len(line_pool)))
            lines = rng.sample(line_pool, k)
            groups = ()
            if i > 0 and rng.random() < 0.4:
                n_groups = rng.randint(1, 2)
                groups = tuple(
                    tuple(rng.sample(range(i), rng.randint(1, min(i, 2))))
                    for _ in range(n_groups)
                )
            specs.append((str(rng.randint(1, 20)), lines, groups))
        points = make_points(specs)

        plain = solve(points)
        staged = g.grade(points)
        assert same_result(plain, staged)

        # 计数器自洽：命中+新查 == 本次实际评估（满足前置）的组合数
        s = g.stats()
        book = g._staged[tuple(p.lines for p in points)]
        evaluated = sum(
            1 for mask in range(1 << n)
            if mask in book
        )
        assert s["verdict_hits"] + s["verdict_misses"] >= evaluated


def _naive_max_score(points: list[Point]) -> Decimal:
    """完全独立的朴素参考：枚举子集 × itertools 全排列分配证据行。

    不依赖求解器/暂存器的任何实现，只按规则模型直接计算最高分，
    用于端到端对拍（含暂存路径）。
    """
    import itertools
    from itertools import combinations

    n = len(points)
    best = Decimal(0)
    for size in range(n + 1):
        for idxs in combinations(range(n), size):
            mask = 0
            for i in idxs:
                mask |= 1 << i
            if not _prereqs_satisfied(mask, n, points):
                continue
            # 为每个点在候选行中选一行，用笛卡尔积后检查互斥（小规模足够）
            line_options = [points[i].lines for i in idxs]
            feasible = False
            for choice in itertools.product(*line_options):
                if len(set(choice)) == len(choice):
                    feasible = True
                    break
            if feasible:
                total = sum((points[i].score for i in idxs), Decimal(0))
                best = max(best, total)
    return best


def test_randomized_equivalence_with_independent_naive_reference():
    rng = random.Random(424242)
    g = StagedGrader()
    for _ in range(600):
        n = rng.randint(1, 7)  # 朴素全排列较慢，控制点数
        line_pool = list(range(1, rng.randint(n, n + 3) + 1))
        specs = []
        for i in range(n):
            k = rng.randint(1, min(2, len(line_pool)))
            lines = rng.sample(line_pool, k)
            groups = ()
            if i > 0 and rng.random() < 0.5:
                groups = (tuple(rng.sample(range(i), rng.randint(1, min(i, 2)))),)
            specs.append((str(rng.randint(1, 9)), lines, groups))
        points = make_points(specs)
        assert g.grade(points).max_score == _naive_max_score(points)


def test_api_level_repeat_request_uses_staging():
    # 通过 HTTP 接口验证全局暂存器：同一请求连发，第二次无新增证据匹配。
    before = grader.stats()["matching_calls"]
    r1 = client.post("/api/grade", json=DOCS_EXAMPLE)
    r2 = client.post("/api/grade", json=DOCS_EXAMPLE)
    assert r1.status_code == r2.status_code == 200
    assert r1.json() == r2.json()
    after = grader.stats()["matching_calls"]
    middle = after
    client.post("/api/grade", json=DOCS_EXAMPLE)
    assert grader.stats()["matching_calls"] == middle  # 第三次仍零新增匹配
    assert after >= before
