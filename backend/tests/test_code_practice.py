"""Tests for Coding Practice, LeetCode Studio, and Pre-LeetCode Fundamentals."""

from __future__ import annotations

import pytest

from app.services.code_runner_service import run_python_code


@pytest.mark.asyncio
async def test_python_code_runner_function():
    code = """def convert_types(val_str: str, num: int):
    return (int(val_str), str(num), float(val_str), bool(num))
"""
    test_cases = [
        {"input": {"val_str": "42", "num": 10}, "expected": [42, "10", 42.0, True]},
        {"input": {"val_str": "-5", "num": 0}, "expected": [-5, "0", -5.0, False]},
    ]
    res = await run_python_code(code, test_cases)
    assert res["status"] == "Accepted"
    assert res["passed_count"] == 2
    assert res["total_count"] == 2
    assert len(res["results"]) == 2
    assert res["results"][0]["passed"] is True


@pytest.mark.asyncio
async def test_python_code_runner_solution_class():
    code = """class Solution:
    def largestInteger(self, nums: list[int], k: int) -> int:
        from collections import defaultdict
        n = len(nums)
        subarray_count = defaultdict(int)
        for i in range(n - k + 1):
            unique_in_sub = set(nums[i : i + k])
            for val in unique_in_sub:
                subarray_count[val] += 1
        candidates = [x for x, count in subarray_count.items() if count == 1]
        return max(candidates) if candidates else -1
"""
    test_cases = [
        {"input": {"nums": [3, 9, 2, 1, 7], "k": 3}, "expected": 7},
        {"input": {"nums": [0, 0], "k": 1}, "expected": -1},
    ]
    res = await run_python_code(code, test_cases)
    assert res["status"] == "Accepted"
    assert res["passed_count"] == 2


@pytest.mark.asyncio
async def test_python_code_runner_syntax_error():
    code = "def bad_syntax( -- :"
    test_cases = [{"input": {}, "expected": None}]
    res = await run_python_code(code, test_cases)
    assert res["status"] == "Compile Error"
    assert "SyntaxError" in (res.get("error") or "")


@pytest.mark.asyncio
async def test_python_code_runner_timeout_kill():
    code = """def infinite_loop():
    while True:
        pass
"""
    test_cases = [{"input": {}, "expected": None}]
    res = await run_python_code(code, test_cases, timeout_sec=0.5)
    assert res["status"] == "Time Limit Exceeded"
    assert "Time Limit Exceeded" in (res.get("error") or "")
    assert res["passed_count"] == 0


def _pid_alive(pid: int) -> bool:
    import os
    import subprocess

    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.asyncio
async def test_timeout_also_kills_processes_the_code_spawned(tmp_path):
    """proc.kill() alone orphans grandchildren; the whole tree must die."""
    import asyncio

    pid_file = tmp_path / "grandchild.pid"
    code = f"""import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open({str(pid_file)!r}, "w").write(str(child.pid))
time.sleep(60)

def f():
    return 1
"""
    res = await run_python_code(code, [{"input": {}, "expected": 1}], timeout_sec=2.0)
    assert res["status"] == "Time Limit Exceeded"
    pid = int(pid_file.read_text())
    for _ in range(20):
        if not _pid_alive(pid):
            break
        await asyncio.sleep(0.1)
    assert not _pid_alive(pid)


@pytest.mark.asyncio
async def test_runaway_output_is_cut_off_not_buffered():
    code = """def f():
    print("x" * (8 * 1024 * 1024))
    return 1
"""
    res = await run_python_code(code, [{"input": {}, "expected": 1}], timeout_sec=10.0)
    assert res["status"] == "Output Limit Exceeded"


@pytest.mark.asyncio
async def test_runs_are_capped_to_a_few_at_a_time(monkeypatch):
    import asyncio

    import app.services.code_runner_service as runner

    monkeypatch.setattr(runner, "MAX_CONCURRENT_RUNS", 1)
    running = {"now": 0, "peak": 0}

    async def fake_now(*args, **kwargs):
        running["now"] += 1
        running["peak"] = max(running["peak"], running["now"])
        await asyncio.sleep(0.05)
        running["now"] -= 1
        return {}

    monkeypatch.setattr(runner, "_run_worker_now", fake_now)
    runner._run_slots.clear()
    await asyncio.gather(*(run_python_code("", []) for _ in range(4)))
    runner._run_slots.clear()
    assert running["peak"] == 1



@pytest.mark.asyncio
async def test_typescript_code_runner():
    from app.services.code_runner_service import run_code

    code = """
function twoSum(nums: number[], target: number): number[] {
    const map = new Map<number, number>();
    for (let i = 0; i < nums.length; i++) {
        const diff = target - nums[i];
        if (map.has(diff)) return [map.get(diff)!, i];
        map.set(nums[i], i);
    }
    return [];
}
"""
    test_cases = [
        {"input": {"nums": [2, 7, 11, 15], "target": 9}, "expected": [0, 1]},
        {"input": {"nums": [3, 2, 4], "target": 6}, "expected": [1, 2]},
    ]
    res = await run_code(code, test_cases, language="typescript")
    assert res["status"] == "Accepted"
    assert res["passed_count"] == 2
    assert res["total_count"] == 2


@pytest.mark.asyncio
async def test_python_runner_does_not_leak_backend_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET_KEY", "must-not-leak")
    monkeypatch.setenv("DATABASE_URL", "must-not-leak-either")
    # A .env in the backend's cwd must not be reachable by a relative path.
    (tmp_path / ".env").write_text("SECRET_KEY=must-not-leak")
    monkeypatch.chdir(tmp_path)

    code = """import os
print(os.environ.get("SECRET_KEY"), os.environ.get("DATABASE_URL"))
print(os.path.exists(".env"))
"""
    res = await run_python_code(code, [])
    assert res["status"] == "Accepted", res
    out = res["results"][0]["stdout"]
    assert "must-not-leak" not in out
    assert out.split() == ["None", "None", "False"]


@pytest.mark.asyncio
async def test_node_runner_does_not_leak_backend_secrets(monkeypatch):
    from app.services.code_runner_service import run_code

    monkeypatch.setenv("SECRET_KEY", "must-not-leak")
    code = "console.log(String(process.env.SECRET_KEY));"
    res = await run_code(code, [], language="javascript")
    assert res["status"] == "Accepted", res
    assert res["results"][0]["stdout"].strip() == "undefined"


@pytest.mark.asyncio
async def test_code_practice_api_endpoints(auth_client):
    # 1. List problems (catalogs seeded automatically)
    resp = await auth_client.get("/api/code/problems")
    assert resp.status_code == 200
    problems = resp.json()
    assert len(problems) >= 10

    # Filter by fundamental
    resp_fund = await auth_client.get("/api/code/problems?kind=fundamental")
    assert resp_fund.status_code == 200
    fund_list = resp_fund.json()
    assert any(p["slug"] == "py-basics-type-casting" for p in fund_list)
    assert any(p["track"] == "track_0_python_basics" for p in fund_list)

    # Filter by problem
    resp_prob = await auth_client.get("/api/code/problems?kind=problem")
    assert resp_prob.status_code == 200
    prob_list = resp_prob.json()
    assert any(p["slug"] == "find-the-largest-almost-missing-integer" for p in prob_list)

    # 2. Get single problem
    resp_get = await auth_client.get("/api/code/problems/find-the-largest-almost-missing-integer")
    assert resp_get.status_code == 200
    detail = resp_get.json()
    assert "Find the Largest Almost Missing Integer" in detail["title"]
    assert len(detail["test_cases"]) >= 2
    assert "python" in detail["starter_codes"]

    # 3. Run code on problem
    run_resp = await auth_client.post(
        "/api/code/problems/find-the-largest-almost-missing-integer/run",
        json={
            "code": detail["solutions"]["python"],
            "language": "python",
        },
    )
    assert run_resp.status_code == 200
    run_data = run_resp.json()
    assert run_data["status"] == "Accepted"
    assert run_data["passed_count"] == run_data["total_count"]

    # 4. Submit code
    submit_resp = await auth_client.post(
        "/api/code/problems/find-the-largest-almost-missing-integer/submit",
        json={
            "code": detail["solutions"]["python"],
            "language": "python",
        },
    )
    assert submit_resp.status_code == 200
    sub_data = submit_resp.json()
    assert sub_data["status"] == "Accepted"
    assert "submission_id" in sub_data

    # 5. List submissions
    subs_resp = await auth_client.get("/api/code/submissions")
    assert subs_resp.status_code == 200
    subs = subs_resp.json()
    assert len(subs) >= 1
    assert subs[0]["status"] == "Accepted"

    # 6. Export to deck
    # Create deck first
    deck_resp = await auth_client.post("/api/decks", json={"name": "Coding Mastery"})
    assert deck_resp.status_code in (200, 201)
    deck_id = deck_resp.json()["id"]

    export_resp = await auth_client.post(
        "/api/code/problems/find-the-largest-almost-missing-integer/export-card",
        json={"deck_id": deck_id},
    )
    assert export_resp.status_code == 200
    assert "note_id" in export_resp.json()

    # 7. Progression Stats
    stats_resp = await auth_client.get("/api/code/stats")
    assert stats_resp.status_code == 200
    stats_data = stats_resp.json()
    assert "totals" in stats_data
    assert stats_data["totals"]["cards"] >= 75
    assert stats_data["totals"]["reviews_logged"] >= 1
    assert "velocity" in stats_data
    assert "heatmap" in stats_data
    assert "categories" in stats_data
    assert len(stats_data["categories"]) >= 18
    assert "difficulty" in stats_data
    assert stats_data["difficulty"]["easy"]["total"] > 0


@pytest.mark.asyncio
async def test_tdd_student_unit_tests_typescript():
    from app.services.code_runner_service import run_code

    code = """
function clamp(val: number, min: number, max: number): number {
    return Math.max(min, Math.min(val, max));
}
"""
    test_code = """
test('clamps below range', () => {
    assertEquals(clamp(-5, 0, 10), 0);
});

test('clamps above range', () => {
    assertEquals(clamp(15, 0, 10), 10);
});

test('within range unchanged', () => {
    assertTrue(clamp(5, 0, 10) === 5);
});
"""
    res = await run_code(code, [], language="typescript", test_code=test_code)
    assert res["status"] == "Accepted"
    assert res["student_passed_count"] == 3
    assert res["student_total_count"] == 3
    assert len(res["student_tests"]) == 3
    assert all(t["passed"] for t in res["student_tests"])


@pytest.mark.asyncio
async def test_tdd_student_unit_tests_failing_assertion():
    from app.services.code_runner_service import run_code

    code = """
function clamp(val: number, min: number, max: number): number {
    return val; // buggy: does not clamp!
}
"""
    test_code = """
test('clamps below range', () => {
    assertEquals(0, clamp(-5, 0, 10));
});
"""
    res = await run_code(code, [], language="typescript", test_code=test_code)
    assert res["status"] == "Wrong Answer"
    assert res["student_passed_count"] == 0
    assert res["student_total_count"] == 1
    assert res["student_tests"][0]["passed"] is False
    assert "Expected 0, but got -5" in res["student_tests"][0]["error"]


PERCENTAGE = """
export function percentage(points: number, total: number): number {
  return (points * 100) / total;
}
"""


@pytest.mark.asyncio
async def test_student_tests_written_as_a_module_with_imports_run():
    """A course test file imports the toolkit and the solution; both are
    already in scope in the harness, and an import inside its try block used
    to be a syntax error that failed every test file as a Compile Error."""
    from app.services.code_runner_service import run_code

    test_code = """import { checkExpect, test } from "@ubccpsc/210-toolkit";
import {
  percentage,
} from "../src/index";
import type { Foo } from "./types";
import { strictEqual } from "node:assert";

test(
\t"percentage returns 50 at midpoint",
\tcheckExpect(() => percentage(10, 20), 50),
);
test("node imports are hoisted, not dropped", () => {
  strictEqual(percentage(1, 8), 12.5);
});
test("a failing check reports its own line", checkExpect(() => percentage(1, 4), 30));
"""
    res = await run_code(PERCENTAGE, [], language="typescript", test_code=test_code)
    assert res["status"] != "Compile Error", res.get("error")
    by_name = {t["test_name"]: t for t in res["student_tests"]}
    assert by_name["percentage returns 50 at midpoint"]["passed"] is True
    assert by_name["node imports are hoisted, not dropped"]["passed"] is True
    assert by_name["a failing check reports its own line"]["passed"] is False
    assert res["student_passed_count"] == 2
    assert res["student_total_count"] == 3


@pytest.mark.asyncio
async def test_a_test_with_no_check_fails_instead_of_passing():
    """`test("name"), checkExpect(...)` closes test( before its check, so the
    test has nothing to run. It used to pass silently."""
    from app.services.code_runner_service import run_code

    test_code = """
test("stray paren"), checkExpect(() => percentage(20, 20), 100);
test("well formed", checkExpect(() => percentage(20, 20), 100));
"""
    res = await run_code(PERCENTAGE, [], language="typescript", test_code=test_code)
    by_name = {t["test_name"]: t for t in res["student_tests"]}
    assert by_name["well formed"]["passed"] is True
    assert by_name["stray paren"]["passed"] is False
    assert "has no check to run" in by_name["stray paren"]["error"]


@pytest.mark.asyncio
async def test_tdd_student_unit_tests_python():
    from app.services.code_runner_service import run_code

    code = """
def clamp(val: int, low: int, high: int) -> int:
    return max(low, min(val, high))
"""
    test_code = """
import unittest

class TestClamp(unittest.TestCase):
    def test_lower_bound(self):
        self.assertEqual(clamp(-5, 0, 10), 0)

    def test_upper_bound(self):
        self.assertEqual(clamp(15, 0, 10), 10)
"""
    res = await run_code(code, [], language="python", test_code=test_code)
    assert res["status"] == "Accepted"
    assert res["student_passed_count"] == 2
    assert res["student_total_count"] == 2
    assert len(res["student_tests"]) == 2
    assert all(t["passed"] for t in res["student_tests"])



@pytest.mark.asyncio
async def test_submit_ignores_a_stray_deck_id(auth_client):
    """deck_id used to route into a scheduling branch built on fields that
    don't exist, so any submit carrying one was a 500."""
    deck_id = (await auth_client.post("/api/decks", json={"name": "Code"})).json()["id"]
    detail = (
        await auth_client.get("/api/code/problems/find-the-largest-almost-missing-integer")
    ).json()
    resp = await auth_client.post(
        "/api/code/problems/find-the-largest-almost-missing-integer/submit",
        json={"code": detail["solutions"]["python"], "language": "python", "deck_id": deck_id},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "Accepted"


@pytest.mark.asyncio
async def test_typescript_is_actually_run_on_run_and_submit(auth_client):
    """/run used to return a fake "Accepted" for any non-Python language, and
    /submit ran TypeScript through the Python worker."""
    good = """class Solution {
    twoSum(nums: number[], target: number): number[] {
        const seen = new Map<number, number>();
        for (let i = 0; i < nums.length; i++) {
            const j = seen.get(target - nums[i]);
            if (j !== undefined) return [j, i];
            seen.set(nums[i], i);
        }
        return [];
    }
}
"""
    bad = good.replace("return [j, i];", "return [i, j];")

    run_bad = await auth_client.post(
        "/api/code/problems/two-sum/run", json={"code": bad, "language": "typescript"}
    )
    assert run_bad.status_code == 200, run_bad.text
    assert run_bad.json()["status"] == "Wrong Answer"

    submit_good = await auth_client.post(
        "/api/code/problems/two-sum/submit", json={"code": good, "language": "typescript"}
    )
    assert submit_good.status_code == 200, submit_good.text
    assert submit_good.json()["status"] == "Accepted"


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["run", "submit"])
async def test_unrunnable_languages_are_refused(auth_client, endpoint):
    resp = await auth_client.post(
        f"/api/code/problems/two-sum/{endpoint}", json={"code": "int main() {}", "language": "cpp"}
    )
    assert resp.status_code == 400
    assert "isn't supported" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_code_stats_card_metrics_match_the_users_cards(auth_client):
    """Averages and the 30-day forecast come from SQL now; check they agree
    with what's stored, and that new and far-future cards are left out."""
    import uuid
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Card

    deck_id = (await auth_client.post("/api/decks", json={"name": "Stats"})).json()["id"]
    card_ids = []
    for i in range(4):
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": f"q{i}", "Back": f"a{i}"},
                },
            )
        ).json()
        card_ids.append(note["cards"][0]["id"])

    now = datetime.now(UTC)
    setup = [
        ("review", 10.0, 4.0, now + timedelta(days=3)),
        ("review", 20.0, 6.0, now + timedelta(days=3)),
        ("review", 30.0, 8.0, now + timedelta(days=90)),  # beyond the horizon
        ("new", None, None, now + timedelta(days=3)),  # new cards don't count
    ]

    async with SessionLocal() as db:
        for cid, (state, stab, diff, due) in zip(card_ids, setup, strict=True):
            card = (await db.execute(select(Card).where(Card.id == uuid.UUID(cid)))).scalar_one()
            card.state, card.stability, card.difficulty, card.due = state, stab, diff, due
        await db.commit()

    stats = (await auth_client.get("/api/code/stats")).json()
    assert stats["totals"]["avg_stability_days"] == 20.0
    assert stats["totals"]["avg_difficulty"] == 6.0
    assert sum(stats["forecast"].values()) == 2
    from app.core.timeutil import day_key

    assert stats["forecast"] == {day_key(now + timedelta(days=3), None): 2}


@pytest.mark.asyncio
async def test_explain_code_selection_endpoint(auth_client, monkeypatch):
    from app.services.grading_service import GradingService

    async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
        return (
            "**→ Found in Docs.** [Spec.md · Section 2]: All grade calculations must pipe percentage directly.\n\n"
            "**→ Documentation Details.** Adheres to the grading specification.\n\n"
            "**→ Key Takeaway.** Pipe percentage directly into grade letter."
        )

    async def fake_verify(self):
        return ["qwen2.5-coder:7b", "qwen2.5-coder:3b"]

    monkeypatch.setattr(GradingService, "_generate", fake_generate)
    monkeypatch.setattr(GradingService, "verify_engine", fake_verify)

    # 1. Without docs attached
    resp = await auth_client.post(
        "/api/code/explain-selection",
        json={
            "selected_code": "return gradeToLetter(percentage(points, total));",
            "full_code": "function gradeFromPoints() { ... }",
            "language": "typescript",
            "mode": "docs",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "Cited Document" in data["explanation"] or "Found in Docs" in data["explanation"]

    # 2. With doc attached to deck
    deck_resp = await auth_client.post("/api/decks", json={"name": "Testing Deck Selection"})
    deck_id = deck_resp.json()["id"]
    files = {"file": ("Spec.md", b"# Grade Spec\nSection 2: All grade calculations must pipe percentage directly.", "text/markdown")}
    upload_resp = await auth_client.post(f"/api/decks/{deck_id}/documents", files=files)
    assert upload_resp.status_code == 201

    resp2 = await auth_client.post(
        "/api/code/explain-selection",
        json={
            "selected_code": "return gradeToLetter(percentage(points, total));",
            "full_code": "function gradeFromPoints() { ... }",
            "language": "typescript",
            "mode": "docs",
            "deck_id": deck_id,
        },
    )
    assert resp2.status_code == 200, resp2.text
    data2 = resp2.json()
    assert "Cited Document" in data2["explanation"] or "Found in Docs" in data2["explanation"]
    assert data2.get("verbatim_passage") is not None
    assert len(data2["doc_matches"]) >= 1
    assert "qwen2.5-coder" in data2["model_used"]
    assert len(data2["available_models"]) >= 1


@pytest.mark.asyncio
async def test_explain_code_selection_empty_validation(auth_client):
    resp = await auth_client.post(
        "/api/code/explain-selection",
        json={"selected_code": "   ", "language": "typescript"},
    )
    assert resp.status_code == 400
