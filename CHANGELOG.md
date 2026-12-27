# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-27

### Added
- Cross-column invariants in the contract, checked after the column repairs.
  `discount_cents <= amount_cents` catches a swap between two `int` columns that
  are individually valid, and the agent repairs it by swapping back.
- Two scenarios for the invariant path: `swap_same_dtype` (repaired) and
  `invariant_break` (escalated, because no swap explains it).
- Handling for a UTF-8 BOM, semicolon/tab/pipe delimiters, CRLF endings,
  padded values, unicode NFD names, upper-case enums, currency prefixes,
  ISO datetimes, and parenthesised header names.
- New refusals: enum typo, negative amount, Excel serial date, duplicate rows,
  ragged row, header-only file.
- `Dockerfile`, `docs/ARCHITECTURE.md`, `make coverage`, issue and pull request
  templates, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CITATION.cff`.

### Changed
- The harness grew from 18 scenarios to 36.
- `unit_multiply`/`unit_divide` collapsed into a single `unit_scale` action.

### Fixed
- `unit_scale` divided where it had to multiply, so a dollars-to-cents repair
  produced values 10,000x too small and verification caught it as a type error.

## [0.1.0] - 2026-12-27

### Added
- First release: contract-first detection, diagnosis, repair and verification for
  drifted CSV loads, with the fail-fast and naive-positional baselines and the
  zero-wrong-table guard in `make verify`.
