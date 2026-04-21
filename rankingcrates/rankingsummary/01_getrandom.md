# getrandom

Overall
- `tests/mod.rs` is strong for stress and boundary behavior: zero-length requests, size sweeps, uninit API checks, huge buffers, and multithreaded calls.
- `tests/sys_rng.rs` is much thinner and relies on weaker semantic checks (`!= 0`, `!= y`).
- Net: good core quality, but uneven depth across files; worth strengthening the SysRng side.

Scores (1-5)
- assertion_strength: 3
- workload_volume: 4
- edge_coverage: 5
- data_realism: 2
- workflow_completeness: 4
- regression_sensitivity: 4

Overall score
- 3.67 / 5
- Verdict: strengthen

Why strengthen
- SysRng tests use low-volume, low-semantic assertions and can miss subtle regressions.
- Most data is synthetic entropy data; stronger invariant checks would improve sensitivity.
