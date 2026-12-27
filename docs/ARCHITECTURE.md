# Architecture

The agent is a pipeline with one rule: nothing leaves it unless the result has
been checked against the same contract that raised the alarm.

```
file ──▶ profile ──▶ detect ──▶ diagnose ──▶ apply ──▶ invariants ──▶ verify ──▶ commit
                        │           │                                  │
                        └─ signals ─┴─ confidence ─────────────────────┴─ refuse
```

## Stages

**profile** (`profile.py`) reads the file once: BOM, delimiter, header cleaning,
per-column dtype, null rate, null *codes*, range, median, date format, duplicate
rows. It makes no decisions.

**detect** (`detect.py`) compares the profile with the contract and emits
signals. A signal is a fact, not a fix: "this column is missing", "this median is
0.01x the contract's", "this row repeats an earlier one".

**diagnose** (`diagnose.py`) turns signals into named actions with a confidence
and the evidence that produced them. Two things matter here:

- a unit scale is applied only when the factor is one of `0.001, 0.01, 100,
  1000` and the observed median matches it within 10%. Anything else escalates.
- a rename is accepted only when the name similarity plus a shared name token
  clears the threshold, and the resulting column still verifies.

**apply** (`agent.py`) performs the actions. Rows that do not fit the header are
counted, never dropped.

**invariants** run *after* the column repairs, because a unit fix changes the
values an invariant compares. The only repair the agent will consider for a
broken invariant is a swap of two columns, and only when swapping satisfies
every invariant and keeps both columns inside their ranges.

**verify** re-checks the result against the contract: row count, all columns
present, types, ranges, null rates, invariants. A failure returns
`rolled_back` with **no rows**: the caller gets a reason, not a table.

## Why the ordering is the design

A repair that is applied before it is verified is a guess with a timestamp. The
ordering above means the only way a wrong table can leave the agent is if the
contract itself is wrong, which is a contract bug and not something the agent can
detect. That is the honest limit of the approach, and it is why the failures list
in the README exists.

## Cost

Everything is in memory and single-process: a 60-row file takes milliseconds, a
million-row file would need streaming, which this does not do. The harness runs
36 scenarios in about two seconds.
