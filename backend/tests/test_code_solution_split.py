from app.services.question_format_service import (
    split_solution_and_reference_tests,
    strip_exhaustive_assignment_comments,
)


def test_strip_exhaustive_assignment_comments_removes_jsdoc_and_instruction_walls():
    raw = '''// The gradeToLetter function is defined below.
// Above the function is its purpose and preconditions.
// Use these exact names and mark each function export.

/**
 * Converts a numeric grade to the corresponding letter grade.
 * @param {number} grade numeric grade value
 * @returns {string} corresponding letter grade
 */
export function gradeToLetter(grade: number): string {
    // TODO: complete the implementation
    const docsUrl = "https://example.com/docs"; // inline url stays intact
    if (grade >= 80) return "A";
    return docsUrl ? "F" : "F";
}
'''
    cleaned = strip_exhaustive_assignment_comments(raw)
    assert "Converts a numeric grade" not in cleaned
    assert "The gradeToLetter function is defined below" not in cleaned
    assert "TODO:" not in cleaned
    assert 'const docsUrl = "https://example.com/docs";' in cleaned
    assert 'if (grade >= 80) return "A";' in cleaned


def test_split_solution_and_reference_tests_separates_files_and_strips_prose():
    raw_back = '''# LA01.1 — Solution

## Approach
- Uses descending thresholds.

## `src/index.ts`
```ts
/**
 * Exhaustive JSDoc repeated from prompt.
 */
export function clamp(value: number, min: number, max: number): number {
    if (value < min) return min;
    if (value > max) return max;
    return value;
}
```

## `test/index.test.ts`
```ts
import { checkExpect, test } from "@ubccpsc/210-toolkit";
import { clamp } from "../src/index";

// --- clamp ---
test("below min", checkExpect(() => clamp(-1, 0, 10), 0));
```
'''
    clean_back, ref_tests = split_solution_and_reference_tests(raw_back, None, is_code=True)
    assert "Approach" not in clean_back
    assert "Exhaustive JSDoc" not in clean_back
    assert "checkExpect" not in clean_back
    assert "export function clamp(" in clean_back
    assert ref_tests is not None
    assert 'test("below min"' in ref_tests
    assert "// --- clamp ---" in ref_tests


def test_split_solution_and_reference_tests_handles_pure_test_task():
    raw_back = '''# LA09.1 — Solution

## `test/reactor.test.ts`
```ts
import { describe, expect, it } from "vitest";

describe("reactor", () => {
    it("is stable", () => expect(true).toBe(true));
});
```
'''
    clean_back, ref_tests = split_solution_and_reference_tests(raw_back, None, is_code=True)
    assert "describe(" not in clean_back
    assert "Ref Tests" in clean_back
    assert ref_tests is not None
    assert 'describe("reactor"' in ref_tests


def test_split_solution_and_reference_tests_leaves_non_code_cards_untouched():
    prose = "Mitochondria generate ATP via oxidative phosphorylation."
    clean_back, ref_tests = split_solution_and_reference_tests(prose, None, is_code=False)
    assert clean_back == prose
    assert ref_tests is None
