# Benchmark results

With `nemotron-3.5-super-vl-120b`, a free model on NVIDIA:

| Test | Solved |
|---|---|
| **SWE-bench Verified Mini**, 8 real Django bugs | **6 of 8** |
| **Aider Polyglot**, 14 hard Python exercises | **11 of 14** |

**Django:** the fixes were checked with the official SWE-bench grader, and took 19 model calls and about 90 seconds each on average, with one try per bug. Fixed: `9296`, `11951`, `12143`, `12155`, `12276`, `12713`. Not fixed: `11848`, `12325`.

**Polyglot:** each exercise was run three times, and the same 11 were solved every time, with 13 model calls on average. As in Aider's own benchmark, Ouro sees which tests failed and gets a second try; without that it solved 2 to 3 of 14. Not solved: `dot-dsl`, `go-counting`, `wordy`.

**How to read this:** these are small sets, and the Django bugs were run only once, so another run could differ by one or two. Both benchmarks are public, so a model may have seen some of the solutions during its training. The 20 held-out Polyglot exercises have not been run yet.

## How attempts are isolated

```mermaid
flowchart LR
    T[Task] --> B
    subgraph B [Sealed container, no internet]
        O[Ouro]
    end
    O <-->|only way out| X[Proxy holds the API key]
    X <--> N[(Model)]
    B -->|patch| G[Fresh container]
    G -->|hidden tests| R([Solved or not])
```

Ouro can't look up a solution, open the test files or see the API key. Only its patch leaves the container, so nothing else it does can influence the grading.

## Raw data

One row per attempt: outcome, model calls, tokens and time.

- [polyglot.csv](polyglot.csv): 14 exercises, 3 runs each, up to 40 model calls per try
- [swebench.csv](swebench.csv): 8 Django issues, one run, up to 60 model calls

Both were run on 20 December 2026 with prompts `v000`. How attempts are isolated and graded, and how to run them yourself: [eval/README.md](../../eval/README.md).
