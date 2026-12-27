---
description: How to write tests that notice mistakes. Use it before you write or improve tests, also the test for a proof.
when: write test*, add test*, create test*, improve test*, better test*, more test*, missing test*, test coverage, cover with test*
---
A test is only worth something if it fails when the code is wrong.

1. Read the code under test and one or two existing tests. Use the same framework, folder, naming and helpers.
2. List the behavior before writing: what each branch, condition and early return does, and what the docstring or the callers promise.
3. Cover, where it applies:
   - a normal case with values that can't come out right by accident. Bad: `add(2, 2) == 4`, which `2 * 2` passes too. Good: `add(2, 5) == 7`
   - both sides of every limit: for `if n >= 10`, test 9, 10 and usually 11
   - empty, one and several items; zero and negative numbers; missing or None values
   - every error the code raises on purpose: its type, and its message if callers rely on it
   - order, rounding, upper and lower case, and duplicates, if the code deals with them
   - that inputs aren't changed, if they shouldn't be
4. Compare with exact expected values that you worked out by hand from what the code should do. Don't copy the output of the code, don't repeat its formula in the test, and don't settle for `is not None`, `len(x) > 0` or "doesn't crash".
5. One behavior for each test, with a name that says it: `test_discount_starts_at_ten_items`. Use a table (such as pytest.mark.parametrize) for many inputs of the same kind.
6. Replace only what is slow, random or outside the project: network, clock, random numbers. Never replace the code under test.
7. Run them. Then ask of each condition and calculation: "if this were wrong, which test would fail?" If the answer is none, add one.

If a test shows that the code is wrong, don't bend the test to fit. Tell the user, and fix the code only if that was the task.
