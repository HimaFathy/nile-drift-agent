# nile-drift-agent

A contract-first repair agent for drifted CSV loads. It profiles an incoming
file against a table contract, names the drift it can explain, repairs only what
it can then verify, and escalates the rest instead of guessing.

The point is the refusal. Most data pipelines either stop on a schema mismatch
or map columns by position and carry on; the second failure is the expensive
one, because a wrong table that loads successfully looks exactly like a right
one. This agent is built so that "reported repaired" and "actually correct" stay
the same thing, and the harness in `evidence/harness.json` measures whether that
holds.

## Results

36 scenarios, 60 rows each, three systems, all run by `make verify`:

| system | correct | wrong (success, bad table) | escalated | failed |
| --- | --- | --- | --- | --- |
| fail-fast (stop on any mismatch) | 4 | 6 | 0 | 26 |
| naive-positional (map by index) | 11 | 25 | 0 | 0 |
| **repair-agent** | **26** | **0** | **10** | **0** |

The column that matters is "wrong": a table reported as repaired that does not
match the truth. The agent's number is zero, and `make verify` exits non-zero if
it ever stops being zero. Read the other two columns together: 26 of the
26 recoverable scenarios are repaired exactly, and all
10 unrecoverable ones are escalated rather than guessed. The raw
"correct" percentage is 72.2% only because a correct refusal is scored as an
escalation, not as a repair.

Per scenario, from `evidence/harness.json`:

| scenario | drift class | expected | repair-agent |
| --- | --- | --- | --- |
| `rename_column` | rename | repair | correct |
| `header_case` | rename | repair | correct |
| `header_whitespace` | rename | repair | correct |
| `reordered_columns` | rename | repair | correct |
| `extra_column` | schema | repair | correct |
| `missing_column` | schema | escalate | escalated |
| `missing_unmatched` | schema | escalate | escalated |
| `int_to_float` | type | repair | correct |
| `thousands_commas` | type | repair | correct |
| `unit_dollars` | unit | repair | correct |
| `unit_miles` | unit_ambiguous | escalate | escalated |
| `null_codes` | nulls | repair | correct |
| `date_format` | date | repair | correct |
| `duplicate_header` | structure | repair | correct |
| `encoding_latin1` | encoding | repair | correct |
| `rename_and_unit` | combo | repair | correct |
| `duplicate_and_nulls` | combo | repair | correct |
| `ragged_row` | structure | escalate | escalated |
| `header_only` | structure | escalate | escalated |
| `bom_utf8` | bom | repair | correct |
| `semicolon_delimiter` | delimiter | repair | correct |
| `tab_delimiter` | delimiter | repair | correct |
| `crlf_endings` | encoding | repair | correct |
| `padded_values` | noise | repair | correct |
| `unicode_nfd` | noise | repair | correct |
| `status_upper` | enum | repair | correct |
| `status_typo` | enum | escalate | escalated |
| `negative_amount` | range | escalate | escalated |
| `currency_prefix` | type | repair | correct |
| `iso_datetime` | date | repair | correct |
| `excel_serial_date` | date_ambiguous | escalate | escalated |
| `duplicate_rows` | structure | escalate | escalated |
| `header_parenthetical` | rename | repair | correct |
| `swap_same_dtype` | invariant | repair | correct |
| `invariant_break` | invariant | escalate | escalated |
| `clean_file` | none | repair | correct |

## How it works

```
file ──▶ profile ──▶ detect ──▶ diagnose ──▶ act ──▶ verify ──▶ commit
                        │            │                    │
                        └── signals ─┴── confidence ──────┴── refusal
```

- `contract.py` - the table contract: column names, dtypes, ranges, null caps,
  patterns, the median a healthy file shows (`typical_median`), and
  **invariants** between columns (`discount_cents <= amount_cents`). An invariant
  is what lets the agent see a swap between two columns that are individually
  valid.
- `profile.py` - one pass over the file: BOM and delimiter detection, header
  cleaning (case, whitespace, punctuation, parentheticals), dtype inference,
  null rate, separately counted null *codes* (`NA`, `-`, `null`), value range,
  median, date format, duplicate-row count.
- `detect.py` - signals only. No repair decisions: missing/extra columns, dtype
  mismatch, null codes, day-first dates, out-of-range values, a distribution
  shift against the contract's typical median, duplicate header row, duplicate
  data rows, non-UTF-8 decoding, a UTF-8 BOM, a non-comma delimiter, a pattern
  break, an ambiguous numeric date, and a time component on a date.
- `diagnose.py` - turns signals into named actions with a confidence and the
  evidence that produced them: `rename`, `cast`, `unit_scale`, `null_normalise`,
  `date_reformat`, `drop_extra`, `drop_duplicate_header`, `redecode`,
  `escalate`, `strip_bom`, `sniff_delimiter`, `lower_text`. A unit scale is
  applied only when the factor is one of `0.001, 0.01, 100, 1000` and the
  observed median matches it within 10%.
- `agent.py` - applies the actions, then verifies the result against the same
  contract: row count, all columns present, types, ranges, null rates, and the
  cross-column invariants. Invariants are checked *after* the column repairs,
  because a unit fix changes the values an invariant compares; checking before
  it would blame the invariant for a scaling problem. The only repair the agent
  will consider for a broken invariant is a swap, and only when swapping
  satisfies every invariant and keeps both columns inside their ranges. Rows that
  do not fit the header are counted, never dropped. If verification fails, or a
  diagnosis is below the confidence floor (0.6), or any row would be lost, the
  result is `escalated` or `rolled_back` and **no rows are returned**. A caller
  either gets a table that passed the contract, or gets nothing and a reason.
- `harness.py` - 20 seeded scenarios with their ground truth, the two baselines,
  and the scoring. It is the evidence generator, not a demo.

## Reproduce

```bash
python3 -m pytest -q      # 32 tests
make verify               # rerun all 20 scenarios; fails if success-while-wrong > 0
jq '.systems[] | {system, correct, wrong, escalated, failed}' evidence/harness.json
```

`evidence/harness.json` records the run: timestamp, Python version, git commit,
per-system totals, and every per-scenario verdict with the reason string the
agent gave.

## The failures list

This is part of the deliverable. What the agent does not catch, and why:

1. **A unit change smaller than the contract can see** (`unit_miles`, km -> miles,
   1.609x). The shifted values stay inside the contract's own range, so the only
   trace is a moved median, and 1.609 is not a factor the agent is allowed to
   apply. It escalates. Detecting this needs an external reference: source
   metadata, or a second column that must stay consistent with the first. Calling
   it a repair would have been the silent-corruption failure this project exists
   to avoid, so the scenario is scored as `escalate`, and that expectation was
   changed after the first measurement - the original expectation of `repair` was
   wrong about what the evidence supports.
2. **Missing data** (`missing_column`, `missing_unmatched`). A column that is not
   in the file cannot be reconstructed from the file. It escalates rather than
   filling with a default, because a filled status column is indistinguishable
   from a real one downstream.
3. **Rows and values that need a business decision** (`ragged_row`,
   `duplicate_rows`, `status_typo`, `negative_amount`, `excel_serial_date`).
   A row with fewer fields than the header is a truncated record; two identical
   rows are either a double-submit or two real orders; `pendng` is either a typo
   for `pending` or a new status the warehouse does not know; a negative amount
   is either a refund or a sign error; a five-digit number in a date column is
   either an Excel serial date or an id. Every one of those is escalated, because
   each has a defensible repair and a defensible opposite. Silent data loss is
   worse than a stopped pipeline, and an invented enum value is worse than both. A line with fewer fields than the header is a
   truncated record. Dropping it would silently shrink the table; the agent
   counts it and escalates. `header_only` (no data rows) escalates for the same
   reason: an empty table that "loads" is worse than a stopped pipeline.
4. **Semantic swaps the contract does not relate.** A swap between two `int`
   columns is now caught *when the contract states an invariant between them*:
   `swap_same_dtype` (amount and discount exchange values) is repaired by
   swapping them back, and `invariant_break` (a discount above the total with no
   swap to explain it) is escalated. What remains uncovered is a swap between two
   columns with no invariant: `amount_cents` and, say, `amount_tax_cents` if the
   contract never says `tax <= amount`. The fix is a contract change, not an
   agent change, and the agent cannot invent the relation it was not given.
5. **Date formats other than ISO, ISO datetime and DD/MM/YYYY.** Only those are
   recognised; `MM/DD/YYYY` is ambiguous with `DD/MM/YYYY` and is treated as
   day-first, which is right for this project's data and wrong for a US source.
   Dotted dates (`25.03.2026`) and European decimal separators (`1.234,56`) are
   not handled: the first passes through unformatted, the second parses wrongly,
   and neither is in the harness.
6. **Encodings other than UTF-8 and Latin-1.** Anything else is decoded with
   replacement characters and passes as text.
7. **Whole-file, in-memory, all-or-nothing.** No streaming, no partial repair, no
   per-row quarantine: one unrecoverable row escalates the file. That is the safe
   default for a 60-row import and the wrong one for a multi-gigabyte load.
8. **One contract, no schema evolution.** The contract is fixed in code. A new
   column is dropped as `extra_column`, which is right for noise and wrong for a
   genuine upstream addition; that decision needs a human.
9. **The scenarios are synthetic and single-cause.** 36 hand-built drifts with a
   fixed seed are not a production corpus. The two combination scenarios are the
   only ones where more than one drift is present at once; real drift arrives in
   combinations the harness does not enumerate.

## Scope

Deterministic rules, an explicit confidence floor, and verification against the
same contract that raised the signal. No model in the loop: the number in the
table is reproducible from the committed evidence file, and a reader can trace
every verdict to the rule that produced it.

## Layout

```
src/nile_drift/contract.py    the table contract
src/nile_drift/profile.py     one-pass file profile
src/nile_drift/detect.py      signals
src/nile_drift/diagnose.py    signals -> named actions + confidence
src/nile_drift/agent.py       apply, verify, commit or refuse
src/nile_drift/harness.py     scenarios, baselines, scoring
scripts/run_harness.py        writes evidence/harness.json
tests/                        32 tests, including the zero-wrong-table guard
evidence/harness.json         the run behind every number above
```

## Run it in one command

```bash
docker build -t nile-drift-agent .
docker run --rm nile-drift-agent      # runs the tests and the harness, exits non-zero if a wrong table is ever "repaired"
```

Without Docker: `make test` then `make verify` (needs Python 3.10+ and nothing else).

## More than the README

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) - the stages, why verification
  runs after repair, and where the approach stops working.
- `evidence/harness.json` - the run behind every number in the table above,
  including the timestamp, the Python version and every per-scenario verdict.
- `evidence/coverage.json` - line coverage of `src/` (`make coverage`, 92.9% at
  the time of writing, measured with the standard library, not a coverage
  package).

## Cost and limits of the tool itself

- In memory, single process: a 60-row scenario is milliseconds, and a
  multi-gigabyte file is out of scope (no streaming).
- No parallelism: scenarios run one after another in the harness.
- Peak memory for the full harness is under 100 MB.
