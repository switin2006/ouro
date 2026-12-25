# Proofs and reviews

## What a proof is

A test that **fails with the old code and passes with the new code**. Ouro runs it itself both times, so the result doesn't rest on what the model says.

```
╭────────────────────────── 🧪 Proven ──────────────────────────╮
│ ✗ before the change  AssertionError: assert 12 == 0           │
│ ✓ after the change   1 passed in 0.05s                        │
│                                                               │
│ Strength: the test noticed 3 of 4 mistakes made on purpose    │
│   not noticed: shop.py line 3: `or` instead of `and`          │
╰───────────────────────────────────────────────────────────────╯
```

- **Bug fixes:** the test fails because of the bug.
- **New features:** the test fails because the feature isn't there yet. For those, a test that can't even import the new function counts as failing.
- **When it applies:** in every request, the first change to existing code is held back once until there is a failing test. If the change is neither a fix nor a feature, or it can't be tested, the model sends it again and it goes through. Text, HTML and CSS files and tests are never held back.
- **What isn't accepted:** a test that passes before the change, a command that ran no tests, and commands with pipes, which hide whether a test failed.
- **If the test changes after it failed,** Ouro runs the new test with the old code in a temporary copy. It has to fail there too, so a test can be made stronger but not weaker.

## How strong is the test?

A test can pass and still check very little. So after a proof, Ouro makes up to 8 small mistakes in the new lines, one at a time, such as `>` instead of `>=`, and runs the test each time. A good test fails.

- It happens in a **temporary copy** of the project. Your files are never touched.
- Ouro sees what the test missed and can add a case for it. Not every miss is a gap: some mistakes make no difference to the result.
- It works for Python code, and takes at most about 30 seconds after the first runs. Ignored and hidden files aren't in the copy, so a test that needs them gets no strength result; the card says why.
- Set `OURO_STRENGTH=off` to skip it.

**One approval covers all runs,** because the command is the same: twice in your project and up to 11 times in the copy. That matters if a test does something outside the project, such as writing to a database.

## Share it

`/proof` saves the last proof as `ouro-proof.md`: the request, both results, the strength check, the change and the test. Paste it into a pull request or send the file. `/proof docs/fix.md` picks another name.

## What a proof doesn't show

That the test covers everything you asked for, or that nothing else broke. Read the test, and run your full test suite. Changes made by shell commands aren't in the report.

Set `OURO_DISABLED_TOOLS=prove_fix` to turn proofs off. The published benchmark results were made before they existed, and the benchmark keeps them off.

## A second opinion

`/review` has a second agent look for mistakes in everything that changed since the last commit, whether you or Ouro changed it. Without git, it looks at what Ouro changed in this session.

```
/review
/review the discount calculation
```

- The reviewer doesn't see the conversation, so it judges the code only. It can read and search, but not change anything or run commands.
- Its answer joins your conversation, so you can say "fix 1 and 3".
- `ouro --review` does it from a script or a git hook and prints the answer.
- The reviewer can be wrong, and it can miss things.
