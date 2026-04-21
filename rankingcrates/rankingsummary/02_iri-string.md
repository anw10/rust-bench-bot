# iri-string

Overall
- Reviewed `rankingcrates/iri-string/tests` directly.
- The suite is broad and standards-driven: many RFC 3986/3987/6570 vectors, normalization checks, resolution checks, percent-encoding behavior, and issue-regression tests.
- Assertions are mostly semantic (`assert_eq` against exact expected URI/IRI strings) and cover positive + negative conversions.
- Main gap is workload volume: tests are correctness-focused, not heavy-scale performance workloads.

Scores (1-5)
- assertion_strength: 4
- workload_volume: 2
- edge_coverage: 5
- data_realism: 4
- workflow_completeness: 4
- regression_sensitivity: 4

Overall score
- 3.83 / 5
- Verdict: pass

Why pass
- Strong standards-based fixtures and exact-output assertions make regressions in parsing, resolution, normalization, and encoding likely to be caught.
- If you want to improve further, add a few high-volume stress/property tests for workload depth.
