"""过程分核定服务的自测：API 级（TestClient）+ 求解器级。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import DOCS_EXAMPLE

client = TestClient(app)


def grade(payload: dict):
    return client.post("/api/grade", json=payload)


def ok(payload: dict) -> dict:
    r = grade(payload)
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 基础功能 ----------

def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_independent_points_all_scored():
    data = ok({"points": [
        {"score": 2, "lines": [1]},
        {"score": 3, "lines": [2]},
        {"score": 1.5, "lines": [3]},
    ]})
    assert data["max_score"] == 6.5
    assert data["optimal_plan_count"] == 1
    assert all(row["awarded"] for row in data["table"])
    assert [row["evidence_line"] for row in data["table"]] == [1, 2, 3]
    assert data["review_points"] == []


def test_same_line_conflict_picks_higher_score():
    # 同一行最多用一次：两点都只能用第 1 行，只能给分高的
    data = ok({"points": [
        {"score": 2, "lines": [1]},
        {"score": 3, "lines": [1]},
    ]})
    assert data["max_score"] == 3
    assert data["optimal_plan_count"] == 1
    awarded = {row["point"]: row["awarded"] for row in data["table"]}
    assert awarded == {1: False, 2: True}
    assert data["review_points"] == []


def test_matching_forces_distinct_lines():
    # P2 只能用第 1 行，P1 被挤到第 2 行，两点都给分
    data = ok({"points": [
        {"score": 2, "lines": [1, 2]},
        {"score": 2, "lines": [1]},
    ]})
    assert data["max_score"] == 4
    lines = {row["point"]: row["evidence_line"] for row in data["table"]}
    assert lines == {1: 2, 2: 1}


def test_three_points_one_line_only_best_single():
    data = ok({"points": [
        {"score": 1, "lines": [1]},
        {"score": 2, "lines": [1]},
        {"score": 4, "lines": [1]},
    ]})
    assert data["max_score"] == 4
    assert sum(row["awarded"] for row in data["table"]) == 1


# ---------- 复核标记 ----------

def test_tie_flags_both_points_for_review():
    # 两份并列最优方案 {P1} / {P2}，两点都只在部分方案中得分
    data = ok({"points": [
        {"score": 2, "lines": [1]},
        {"score": 2, "lines": [1]},
    ]})
    assert data["max_score"] == 2
    assert data["optimal_plan_count"] == 2
    assert data["review_points"] == ["P1", "P2"]
    assert all(row["needs_review"] for row in data["table"])
    # 展示的给分表是确定性的（取掩码最小者：给 P1）
    assert [row["awarded"] for row in data["table"]] == [True, False]


def test_point_in_all_optimal_plans_not_flagged():
    # P3 需要 P1 或 P2 之一；P1/P2 争同一行 -> 两份最优，P3 两份都在，不标复核
    data = ok({"points": [
        {"score": 1, "lines": [1]},
        {"score": 1, "lines": [1]},
        {"score": 10, "lines": [2], "prereq_groups": [[1], [2]]},
    ]})
    assert data["max_score"] == 11
    assert data["optimal_plan_count"] == 2
    assert data["review_points"] == ["P1", "P2"]
    assert data["table"][2]["needs_review"] is False


# ---------- 前置组合 ----------

def test_prereq_must_be_satisfied():
    # P2 前置 P1；P3 与 P1 争第 1 行 -> 最优 {P1, P2}
    data = ok({"points": [
        {"score": 1, "lines": [1]},
        {"score": 5, "lines": [2], "prereq_groups": [[1]]},
        {"score": 3, "lines": [1]},
    ]})
    assert data["max_score"] == 6
    awarded = {row["point"]: row["awarded"] for row in data["table"]}
    assert awarded == {1: True, 2: True, 3: False}


def test_prereq_or_groups_any_one_suffices():
    data = ok({"points": [
        {"score": 1, "lines": [1]},
        {"score": 1, "lines": [2]},
        {"score": 10, "lines": [3], "prereq_groups": [[1], [2]]},
    ]})
    assert data["max_score"] == 12
    assert all(row["awarded"] for row in data["table"])


def test_prereq_and_within_group():
    # 组内是"且"：P3 需要 P1、P2 同时得分
    data = ok({"points": [
        {"score": 1, "lines": [1]},
        {"score": 1, "lines": [2]},
        {"score": 10, "lines": [3], "prereq_groups": [[1, 2]]},
    ]})
    assert data["max_score"] == 12
    # P2 不可用（行被占用且独占）时 P3 不能给分
    data2 = ok({"points": [
        {"score": 1, "lines": [1]},
        {"score": 1, "lines": [1]},
        {"score": 10, "lines": [3], "prereq_groups": [[1, 2]]},
    ]})
    assert data2["max_score"] == 1
    assert data2["table"][2]["awarded"] is False


def test_prereq_never_satisfiable_point_never_scored():
    # P2 与前置 P1 争同一行 -> P2 永远无法给分
    data = ok({"points": [
        {"score": 2, "lines": [1]},
        {"score": 5, "lines": [1], "prereq_groups": [[1]]},
    ]})
    assert data["max_score"] == 2
    assert data["table"][1]["awarded"] is False
    assert data["review_points"] == []


def test_docs_example_two_solution_paths():
    data = ok(DOCS_EXAMPLE)
    assert data["max_score"] == 7
    assert data["optimal_plan_count"] == 2
    assert data["review_points"] == ["全等路径核心", "相似路径核心"]
    by_label = {row["label"]: row for row in data["table"]}
    assert by_label["设定与辅助线"]["awarded"] is True
    assert by_label["结论"]["awarded"] is True
    assert by_label["全等路径核心"]["needs_review"] is True
    assert by_label["相似路径核心"]["needs_review"] is True


# ---------- 录入校验 ----------

def test_twelve_points_accepted_thirteen_rejected():
    payload = {"points": [{"score": 1, "lines": [i + 1]} for i in range(12)]}
    assert grade(payload).status_code == 200
    payload["points"].append({"score": 1, "lines": [13]})
    assert grade(payload).status_code == 422


def test_empty_points_rejected():
    assert grade({"points": []}).status_code == 422


def test_prereq_must_reference_earlier_points():
    base = [{"score": 1, "lines": [1]}, {"score": 1, "lines": [2]}]
    for bad_group in ([[2]], [[3]], [[0]], [[-1]]):
        pts = [dict(base[0]), {**base[1], "prereq_groups": bad_group}]
        assert grade({"points": pts}).status_code == 422, bad_group
    # 第 1 点不能有任何前置
    assert grade({"points": [{"score": 1, "lines": [1],
                              "prereq_groups": [[1]]}]}).status_code == 422


def test_empty_prereq_group_rejected():
    assert grade({"points": [
        {"score": 1, "lines": [1]},
        {"score": 1, "lines": [2], "prereq_groups": [[]]},
    ]}).status_code == 422


def test_invalid_score_and_line_rejected():
    assert grade({"points": [{"score": 0, "lines": [1]}]}).status_code == 422
    assert grade({"points": [{"score": -1, "lines": [1]}]}).status_code == 422
    assert grade({"points": [{"score": 1, "lines": [0]}]}).status_code == 422
    assert grade({"points": [{"score": 1, "lines": []}]}).status_code == 422


def test_duplicate_labels_rejected():
    assert grade({"points": [
        {"label": "A", "score": 1, "lines": [1]},
        {"label": "A", "score": 1, "lines": [2]},
    ]}).status_code == 422


def test_unknown_field_rejected():
    assert grade({"points": [{"score": 1, "lines": [1], "foo": 1}],
                  "bar": 2}).status_code == 422
