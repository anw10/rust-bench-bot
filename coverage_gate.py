"""
coverage_gate.py — coverage-first gating for test generation.

Implements the lightweight Phase 5 subset:
1) run cargo llvm-cov for tests
2) if test coverage is not good, run cargo llvm-cov for benches
3) if both are not good, signal that test generation should run

Also reports uncovered public API function names for tests/benches.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from context_builder import ContextBuilder


@dataclass
class CoverageRunResult:
    ok: bool
    mode: str
    percent: float = 0.0
    lines_covered: int = 0
    lines_total: int = 0
    api_covered: int = 0
    api_total: int = 0
    api_percent: float = 0.0
    covered_functions: set[str] | None = None
    gaps: list[str] | None = None
    error: str = ""


@dataclass
class CoverageGateDecision:
    ok: bool
    test_coverage_good: bool
    bench_coverage_good: bool | None
    should_generate_tests: bool
    reason: str
    test_result: CoverageRunResult | None = None
    bench_result: CoverageRunResult | None = None


def run_coverage_gate(
    crate_path: Path,
    min_test_coverage: float = 70.0,
    min_bench_coverage: float = 50.0,
    verbose: bool = False,
    use_oscar_test_glob: bool = False,
    oscar_test_glob: str = "integ_*",
) -> CoverageGateDecision:
    """Run coverage gate in the order requested by user logic."""
    crate_path = Path(crate_path)

    if shutil.which("cargo") is None:
        return CoverageGateDecision(
            ok=False,
            test_coverage_good=False,
            bench_coverage_good=None,
            should_generate_tests=False,
            reason="cargo not found in PATH",
        )

    if not _llvm_cov_available(crate_path):
        return CoverageGateDecision(
            ok=False,
            test_coverage_good=False,
            bench_coverage_good=None,
            should_generate_tests=False,
            reason="cargo-llvm-cov unavailable",
        )

    # Build public API surface from cargo doc context
    builder = ContextBuilder(crate_path, verbose=verbose)
    ctx = builder.build_batch([])
    public_api = {
        e["name"]
        for e in ctx.api_index
        if isinstance(e.get("signature"), str) and "fn " in e["signature"]
    }

    # 1) test coverage
    # By default, measure coverage from existing tests in repo (--tests).
    # Oscar-style glob mode (--test <glob>) is opt-in.
    test_res = _run_llvm_cov(
        crate_path,
        mode="tests",
        use_test_glob=use_oscar_test_glob,
        test_glob=oscar_test_glob,
    )
    if test_res.ok:
        test_res.gaps = sorted(public_api - (test_res.covered_functions or set()))
        _annotate_api_coverage(test_res, public_api)
    test_good = test_res.ok and test_res.percent >= min_test_coverage

    # 2) benchmark coverage (always compute so report has both summaries)
    bench_res = _run_llvm_cov(crate_path, mode="benches")
    if bench_res.ok:
        bench_res.gaps = sorted(public_api - (bench_res.covered_functions or set()))
        _annotate_api_coverage(bench_res, public_api)
    bench_good = bench_res.ok and bench_res.percent >= min_bench_coverage

    # 3) generate tests only if both are not good
    should_generate = (not test_good) and (not bench_good)

    if test_good and bench_good:
        reason = (
            f"test coverage good ({test_res.percent:.1f}%), "
            f"bench coverage good ({bench_res.percent:.1f}%)"
        )
    elif test_good and not bench_good:
        reason = (
            f"test coverage good ({test_res.percent:.1f}%), "
            f"bench coverage low ({bench_res.percent:.1f}%)"
        )
    elif (not test_good) and bench_good:
        if not test_res.ok:
            reason = f"test coverage unavailable ({test_res.error}), bench coverage good ({bench_res.percent:.1f}%)"
        else:
            reason = (
                f"test coverage low ({test_res.percent:.1f}%), "
                f"bench coverage good ({bench_res.percent:.1f}%)"
            )
    else:
        reason = (
            f"test coverage low ({test_res.percent:.1f}%), "
            f"bench coverage low ({bench_res.percent:.1f}%)"
        )

    return CoverageGateDecision(
        ok=True,
        test_coverage_good=test_good,
        bench_coverage_good=bench_good,
        should_generate_tests=should_generate,
        reason=reason,
        test_result=test_res,
        bench_result=bench_res,
    )


def _llvm_cov_available(crate_path: Path) -> bool:
    try:
        res = subprocess.run(
            ["cargo", "llvm-cov", "--help"],
            cwd=crate_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return res.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def _run_llvm_cov(
    crate_path: Path,
    mode: str,
    use_test_glob: bool = False,
    test_glob: str = "integ_*",
) -> CoverageRunResult:
    """Run cargo llvm-cov with mode-specific targeting."""
    common_flags = [
        "--json",
        "--ignore-run-fail",
        "--no-cfg-coverage",
        "--no-cfg-coverage-nightly",
        "--all-features",
    ]

    if mode == "tests":
        if use_test_glob:
            # Oscar-style: only integration tests matching this target name glob
            cmd = ["cargo", "llvm-cov", "--test", test_glob, *common_flags]
        else:
            # Default: all existing integration/unit tests currently in repo
            cmd = ["cargo", "llvm-cov", "--tests", *common_flags]
        return _run_llvm_cov_cmd(crate_path, mode, cmd)

    if mode == "benches":
        cmd = ["cargo", "llvm-cov", "--benches", *common_flags]
        return _run_llvm_cov_cmd(crate_path, mode, cmd)

    return CoverageRunResult(
        ok=False,
        mode=mode,
        error=f"unknown coverage mode: {mode}",
    )


def _run_llvm_cov_cmd(crate_path: Path, mode: str, cmd: list[str]) -> CoverageRunResult:
    try:
        res = subprocess.run(
            cmd,
            cwd=crate_path,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        return CoverageRunResult(
            ok=False,
            mode=mode,
            error="cargo llvm-cov timed out (>300s)",
        )
    except FileNotFoundError:
        return CoverageRunResult(ok=False, mode=mode, error="cargo not found")

    if res.returncode != 0:
        err = (res.stderr or res.stdout or "cargo llvm-cov failed")[:500]
        return CoverageRunResult(ok=False, mode=mode, error=err)

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return CoverageRunResult(
            ok=False,
            mode=mode,
            error="could not parse llvm-cov JSON",
        )

    lines_covered, lines_total, percent = _extract_line_summary(data)
    covered_fns = _extract_covered_functions(data)

    return CoverageRunResult(
        ok=True,
        mode=mode,
        percent=percent,
        lines_covered=lines_covered,
        lines_total=lines_total,
        covered_functions=covered_fns,
        gaps=[],
        error="",
    )


def _extract_line_summary(data: dict) -> tuple[int, int, float]:
    lines_covered = 0
    lines_total = 0
    percent = 0.0
    for item in data.get("data", []):
        totals = item.get("totals", {})
        lines = totals.get("lines", {})
        lines_covered += int(lines.get("covered", 0) or 0)
        lines_total += int(lines.get("count", 0) or 0)
    if lines_total > 0:
        percent = (lines_covered / lines_total) * 100.0
    return lines_covered, lines_total, percent


def _extract_covered_functions(data: dict) -> set[str]:
    covered: set[str] = set()
    for item in data.get("data", []):
        for fn in item.get("functions", []):
            count = fn.get("count", 0)
            name = fn.get("name", "")
            if not name or count <= 0:
                continue
            simple = name.split("::")[-1]
            simple = simple.split("$")[0]
            simple = re.sub(r"<.*>", "", simple).strip()
            if simple:
                covered.add(simple)
    return covered


def _annotate_api_coverage(result: CoverageRunResult, public_api: set[str]) -> None:
    """Populate API coverage metrics on a run result."""
    covered = result.covered_functions or set()
    total = len(public_api)
    hit = len(public_api & covered)
    pct = (hit / total * 100.0) if total > 0 else 0.0

    result.api_total = total
    result.api_covered = hit
    result.api_percent = pct
