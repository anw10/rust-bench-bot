"""
auto.py — Autonomous benchmark generation/enhancement for an entire crate.

Usage:
  python auto.py --crate-path ./my_crate

This is the "just run it" entry point. It:
  1. Discovers all public functions via CrateDiscovery
  2. Shows you a plan and asks for confirmation (or --yes to skip)
  3. Processes each function: generate new benches or enhance existing ones
  4. Writes a run report to bench_report.json
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from discovery import CrateDiscovery, Action, WorkPlan, FunctionRecord
from context_builder import ContextBuilder
from coverage_gate import run_coverage_gate
from llm_clients import OpenAIClient, OllamaClientWrapper
from oscar_test_methods import build_oscar_test_batch_prompt
from prompt_templates import PromptTemplates
from validator import BenchmarkValidator

MAX_CHARS_PER_PROMPT = 1_000_000  # Safe budget for a 400k token window


def parse_args():
    p = argparse.ArgumentParser(
        description="Autonomously generate/enhance benchmarks and tests for an entire Rust crate"
    )
    p.add_argument("--crate-path", required=True, help="Path to the crate root")
    p.add_argument(
        "--model",
        default="qwen3.5:9b",
        help="Ollama model to use (ignored for OpenAI backend)",
    )
    p.add_argument("--ollama-url", default="http://localhost:11434")
    p.add_argument(
        "--llm-backend",
        choices=["ollama", "openai"],
        default="ollama",
        help="LLM backend to use: ollama (local) or openai (OpenAI API)",
    )
    p.add_argument(
        "--openai-model",
        default="gpt-5.4-mini",
        help="OpenAI model to use when backend is openai",
    )
    p.add_argument("--max-retries", type=int, default=3)
    p.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip confirmation prompt and process everything",
    )
    p.add_argument(
        "--only",
        choices=["generate", "enhance", "test", "all"],
        default="all",
        help="Process only benches, only enhancements, only tests, or all",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Process at most N functions (useful for testing)",
    )
    p.add_argument(
        "--skip-fn",
        action="append",
        default=[],
        help="Skip specific function names (can repeat: --skip-fn foo --skip-fn bar)",
    )
    p.add_argument(
        "--report",
        default="bench_report.json",
        help="Where to write the run report",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="Show plan only, no LLM calls"
    )
    p.add_argument(
        "--no-coverage-gate",
        action="store_true",
        help="Skip coverage-first gate (default is enabled)",
    )
    p.add_argument(
        "--min-test-coverage",
        type=float,
        default=70.0,
        help="Minimum test coverage percent to be considered good",
    )
    p.add_argument(
        "--min-bench-coverage",
        type=float,
        default=50.0,
        help="Minimum benchmark coverage percent to be considered good",
    )
    p.add_argument("--verbose", action="store_true")
    return p.parse_args()


def main():
    args = parse_args()
    crate_path = Path(args.crate_path).resolve()

    if not crate_path.exists():
        print(f"[error] Not found: {crate_path}", file=sys.stderr)
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  llm-bench")
    print(f"{'='*60}")
    print(f"  Crate : {crate_path}")
    print(f"  Backend: {args.llm_backend}")
    if args.llm_backend == "ollama":
        print(f"  Model : {args.model}")
    else:
        print(f"  Model : {args.openai_model}")
    print(f"  Mode  : {args.only}")
    print(f"{'='*60}\n")

    coverage_gate = None
    use_oscar_test_methods = False
    if not args.no_coverage_gate:
        print("[0/3] Coverage-first gate...")
        coverage_gate = run_coverage_gate(
            crate_path=crate_path,
            min_test_coverage=args.min_test_coverage,
            min_bench_coverage=args.min_bench_coverage,
            verbose=args.verbose,
            use_oscar_test_glob=False,
            oscar_test_glob="integ_*",
        )
        if coverage_gate.ok:
            if coverage_gate.test_result is not None:
                t = coverage_gate.test_result
                if t.ok:
                    print(
                        f"  [tests] coverage: {t.lines_covered}/{t.lines_total} "
                        f"lines ({t.percent:.1f}%), "
                        f"api={t.api_covered}/{t.api_total} ({t.api_percent:.1f}%), "
                        f"gaps={len(t.gaps or [])}"
                    )
                else:
                    print(f"  [tests] coverage: unavailable ({t.error})")
            if coverage_gate.bench_result is not None:
                b = coverage_gate.bench_result
                if b.ok:
                    print(
                        f"  [benches] coverage: {b.lines_covered}/{b.lines_total} "
                        f"lines ({b.percent:.1f}%), "
                        f"api={b.api_covered}/{b.api_total} ({b.api_percent:.1f}%), "
                        f"gaps={len(b.gaps or [])}"
                    )
                else:
                    print(f"  [benches] coverage: unavailable ({b.error})")

            use_oscar_test_methods = coverage_gate.should_generate_tests
            if use_oscar_test_methods:
                print("  Decision: generate tests (both test+bench coverage are low)")
                if args.verbose:
                    print(f"  [detail] {coverage_gate.reason}")
            else:
                print("  Decision: skip additional test generation from coverage gate")
                if args.verbose:
                    print(f"  [detail] {coverage_gate.reason}")
        else:
            print(f"  [warn] Coverage gate unavailable: {coverage_gate.reason}")

    # ── 1. Discover ────────────────────────────────────────────────
    print("[1/3] Discovering functions...")
    discovery = CrateDiscovery(crate_path, verbose=args.verbose)
    plan = discovery.discover()

    print(f"\n{plan.summary()}\n")

    # ── 2. Filter work queue ───────────────────────────────────────
    work = _build_work_queue(plan, args)

    # Coverage-first policy:
    # only generate tests when both test and bench coverage are not good.
    if coverage_gate and coverage_gate.ok and not coverage_gate.should_generate_tests:
        work = [fn for fn in work if fn.action != Action.TEST_GENERATE]

    if not work:
        print("Nothing to do — all benchmarks and tests look complete.")
        return

    _print_work_table(work)

    if args.dry_run:
        print("\n[dry-run] Stopping here. Remove --dry-run to process.")
        return

    # ── 3. Confirm ─────────────────────────────────────────────────
    if not args.yes:
        print(f"\nReady to process {len(work)} target(s).")
        ans = input("Proceed? [y/N] ").strip().lower()
        if ans != "y":
            print("Aborted.")
            return

    # ── 4. Process ─────────────────────────────────────────────────
    print(f"\n[2/3] Processing...\n")

    if args.llm_backend == "openai":
        client = OpenAIClient()
    else:
        client = OllamaClientWrapper(base_url=args.ollama_url, model=args.model)

    validator = BenchmarkValidator(
        crate_path, framework="criterion"
    )  # Default fallback
    templates = PromptTemplates()
    report = []
    start_time = datetime.now()

    # Split work into Tests vs Benches
    test_work = [fn for fn in work if fn.action == Action.TEST_GENERATE]
    bench_work = [fn for fn in work if fn.action != Action.TEST_GENERATE]

    # Process tests in batches grouped by module/struct
    if test_work:
        # with open("tests.txt", "w") as f:
        #     for fn in test_work:
        #         f.write(repr(fn) + "\n")
        test_results = _process_test_batches(
            test_work,
            crate_path,
            client,
            validator,
            templates,
            args.max_retries,
            args.verbose,
            use_oscar_test_methods,
        )
        report.extend(test_results)

    # Process benchmarks 1-to-1
    for i, fn in enumerate(bench_work, 1):
        print(f"── [Bench {i}/{len(bench_work)}] {fn.module_path}  ({fn.action}) ──")
        result = _process_function(
            fn=fn,
            crate_path=crate_path,
            client=client,
            validator=validator,
            templates=templates,
            max_retries=args.max_retries,
            verbose=args.verbose,
        )
        report.append(result)
        status = "✓" if result["ok"] else "✗"
        print(f"  {status} {result['message']}\n")

    # ── 5. Report ──────────────────────────────────────────────────
    elapsed = (datetime.now() - start_time).total_seconds()
    ok_count = sum(1 for r in report if r["ok"])
    fail_count = len(report) - ok_count

    print(f"\n[3/3] Complete in {elapsed:.0f}s")
    print(f"  Generated/enhanced: {ok_count}")
    print(f"  Failed:             {fail_count}")

    report_path = crate_path / args.report
    with open(report_path, "w") as f:
        json.dump(
            {
                "crate": str(crate_path),
                "backend": args.llm_backend,
                "model": (
                    args.openai_model if args.llm_backend == "openai" else args.model
                ),
                "started": start_time.isoformat(),
                "elapsed_seconds": elapsed,
                "ok": ok_count,
                "failed": fail_count,
                "results": report,
                "coverage_gate": _coverage_gate_to_dict(coverage_gate),
            },
            f,
            indent=2,
        )
    print(f"  Report: {report_path}")

    if fail_count > 0:
        sys.exit(1)


# ── Core processing ────────────────────────────────────────────────────────


def _process_test_batches(
    test_work_queue: list[FunctionRecord],
    crate_path: Path,
    client,
    validator: BenchmarkValidator,
    templates: PromptTemplates,
    max_retries: int,
    verbose: bool,
    use_oscar_test_methods: bool,
) -> list[dict]:
    """Groups test functions by module/struct and processes them in token-safe batches."""
    results = []
    modules = defaultdict(list)

    # Group by parent (e.g., hashbrown::HashMap::insert -> hashbrown::HashMap)
    for fn in test_work_queue:
        mod_name = "::".join(fn.module_path.split("::")[:-1])
        modules[mod_name].append(fn)

    builder = ContextBuilder(crate_path, verbose=verbose)

    for mod_name, fns in modules.items():
        current_batch_paths = []
        current_char_count = 0
        part_number = 1

        for fn in fns:
            # Estimate prompt size impact
            estimated_size = len(fn.signature) + len(fn.doc_comment) + 1000
            # If adding this function blows the budget, process the current batch now
            if (
                current_char_count + estimated_size > MAX_CHARS_PER_PROMPT
                and current_batch_paths
            ):
                res = _run_single_test_batch(
                    mod_name,
                    current_batch_paths,
                    part_number,
                    crate_path,
                    client,
                    builder,
                    validator,
                    templates,
                    max_retries,
                    verbose,
                    use_oscar_test_methods,
                )
                results.append(res)
                current_batch_paths = []
                current_char_count = 0
                part_number += 1

            current_batch_paths.append(fn.module_path)
            current_char_count += estimated_size

        # Process whatever is left in the final batch
        if current_batch_paths:
            # Only append "_partX" to the filename if we actually had to split the module
            suffix = (
                f"_part{part_number}"
                if part_number > 1 or len(current_batch_paths) < len(fns)
                else ""
            )
            res = _run_single_test_batch(
                mod_name,
                current_batch_paths,
                suffix,
                crate_path,
                client,
                builder,
                validator,
                templates,
                max_retries,
                verbose,
                use_oscar_test_methods,
            )
            results.append(res)

    return results


def _run_single_test_batch(
    mod_name: str,
    fn_paths: list[str],
    suffix: str,
    crate_path: Path,
    client,
    builder: ContextBuilder,
    validator: BenchmarkValidator,
    templates: PromptTemplates,
    max_retries: int,
    verbose: bool,
    use_oscar_test_methods: bool,
) -> dict:
    print(f"── [Test Batch] {mod_name} ({len(fn_paths)} fns){suffix} ──")

    try:
        # Build batch context
        ctx = builder.build_batch(fn_paths)
        if use_oscar_test_methods:
            prompt = build_oscar_test_batch_prompt(ctx, crate_path)
        else:
            prompt = templates.generate_test_batch(ctx)

        bench_code = None
        last_error = None
        success = False

        for attempt in range(1, max_retries + 1):
            if attempt == 1:
                if use_oscar_test_methods and hasattr(client, "generate_tests"):
                    raw = client.generate_tests(prompt)
                else:
                    raw = client.generate(prompt)
            else:
                retry_prompt = templates.fix(
                    ctx, bench_code or "", last_error or "", is_test=True
                )
                if use_oscar_test_methods and hasattr(client, "generate_tests"):
                    raw = client.generate_tests(retry_prompt)
                else:
                    raw = client.generate(retry_prompt)

            bench_code = _extract_rust_block(raw) or raw

            ok, error = validator.compile_check(bench_code, is_test=True)
            if ok:
                success = True
                break
            last_error = error
            if verbose:
                print(f"  Attempt {attempt} failed: {error[:200]}")

        slug = mod_name.replace("::", "_")
        out_path = crate_path / "tests" / f"{slug}_test{suffix}.rs"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        failed_dir = crate_path / "generated_test_failures"
        failed_dir.mkdir(parents=True, exist_ok=True)

        if not success:
            failed_path = failed_dir / out_path.name.replace(".rs", "_FAILED.rs")
            failed_path.write_text(bench_code or "// Generation failed\n")
            status_msg = f"Failed to compile after {max_retries} attempts"
            print(f"  ✗ {status_msg}")
            return {
                "fn": mod_name,
                "action": Action.TEST_GENERATE,
                "ok": False,
                "message": status_msg,
                "output": str(failed_path),
            }

        out_path.write_text(bench_code)
        print(f"  ✓ Generated {out_path.name}\n")
        return {
            "fn": mod_name,
            "action": Action.TEST_GENERATE,
            "ok": True,
            "message": f"Generated {out_path.name}",
            "output": str(out_path),
        }

    except Exception as e:
        print(f"  ✗ Error: {e}")
        return {
            "fn": mod_name,
            "action": Action.TEST_GENERATE,
            "ok": False,
            "message": str(e),
            "output": None,
        }


def _process_function(
    fn: FunctionRecord,
    crate_path: Path,
    client,
    validator: BenchmarkValidator,
    templates: PromptTemplates,
    max_retries: int,
    verbose: bool,
) -> dict:
    """Processes single 1-to-1 benchmarks."""
    try:
        builder = ContextBuilder(crate_path, verbose=verbose)
        ctx = builder.build(fn.module_path)

        if fn.action == Action.ENHANCE and fn.bench_file:
            ctx.existing_bench = fn.bench_file.read_text(
                encoding="utf-8", errors="ignore"
            )

        if fn.action == Action.ENHANCE and ctx.existing_bench:
            prompt = templates.enhance(ctx)
        else:
            prompt = templates.generate(ctx)

        bench_code = None
        last_error = None
        success = False

        for attempt in range(1, max_retries + 1):
            if attempt == 1:
                raw = client.generate(prompt)
            else:
                retry_prompt = templates.fix(
                    ctx, bench_code or "", last_error or "", is_test=False
                )
                raw = client.generate(retry_prompt)

            bench_code = _extract_rust_block(raw) or raw
            validator._framework = (
                ctx.framework
            )  # Update validator framework dynamically
            ok, error = validator.compile_check(bench_code, is_test=False)
            if ok:
                success = True
                break
            last_error = error
            if verbose:
                print(f"  Attempt {attempt} failed: {error[:200]}")

        if not success:
            out_path = _output_path(crate_path, fn, suffix="_FAILED")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(bench_code or "// Generation failed\n")
            return {
                "fn": fn.module_path,
                "action": fn.action,
                "ok": False,
                "message": f"Failed after {max_retries} attempts",
                "output": str(out_path),
            }

        if fn.action == Action.ENHANCE and fn.bench_file:
            _append_to_bench(fn.bench_file, bench_code)
            out_path = fn.bench_file
            message = f"Enhanced {fn.bench_file.name}"
        else:
            out_path = _output_path(crate_path, fn)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(bench_code)
            validator.add_bench_entry_to_cargo(out_path.stem)
            message = f"Generated {out_path.name}"

        return {
            "fn": fn.module_path,
            "action": fn.action,
            "ok": True,
            "message": message,
            "output": str(out_path),
        }

    except Exception as e:
        return {
            "fn": fn.module_path,
            "action": fn.action,
            "ok": False,
            "message": f"Error: {e}",
            "output": None,
        }


def _append_to_bench(bench_file: Path, new_code: str):
    existing = bench_file.read_text(encoding="utf-8", errors="ignore")
    new_fns = re.findall(r"fn\s+(bench_[a-zA-Z0-9_]+)", new_code)
    existing_fns = re.findall(r"fn\s+(bench_[a-zA-Z0-9_]+)", existing)
    truly_new = [f for f in new_fns if f not in existing_fns]

    if not truly_new:
        return

    separator = f"\n\n// === LLM-bench enhancements ({datetime.now().strftime('%Y-%m-%d')}) ===\n"
    bench_file.write_text(existing + separator + new_code)
    _update_criterion_group(bench_file, truly_new)


def _update_criterion_group(bench_file: Path, new_fn_names: list[str]):
    content = bench_file.read_text()
    m = re.search(r"criterion_group!\s*\(\s*(\w+)\s*,([^)]+)\)", content)
    if not m:
        return
    group_name = m.group(1)
    existing_fns = [f.strip() for f in m.group(2).split(",")]
    all_fns = existing_fns + [f for f in new_fn_names if f not in existing_fns]
    new_macro = f"criterion_group!({group_name}, {', '.join(all_fns)})"
    content = content[: m.start()] + new_macro + content[m.end() :]
    bench_file.write_text(content)


def _build_work_queue(plan: WorkPlan, args) -> list[FunctionRecord]:
    work = []
    skip_set = set(args.skip_fn)
    for fn in plan.records:
        if fn.fn_name in skip_set:
            continue
        if args.only == "generate" and fn.action != Action.GENERATE:
            continue
        if args.only == "enhance" and fn.action != Action.ENHANCE:
            continue
        if args.only == "test" and fn.action != Action.TEST_GENERATE:
            continue
        if fn.action == Action.SKIP:
            continue
        work.append(fn)
    if args.limit:
        work = work[: args.limit]
    return work


def _print_work_table(work: list[FunctionRecord]):
    print(f"{'Function':<45} {'Action':<15} {'Note'}")
    print("-" * 80)
    for fn in work:
        reasons = fn.bench_quality.get("reasons_to_enhance", [])
        note = (
            reasons[0]
            if reasons
            else ("new" if fn.action in (Action.GENERATE, Action.TEST_GENERATE) else "")
        )
        print(f"  {fn.module_path:<43} {fn.action.value:<15} {note}")


def _output_path(crate_path: Path, fn: FunctionRecord, suffix: str = "") -> Path:
    slug = fn.module_path.replace("::", "_")
    return crate_path / "benches" / f"{slug}_bench{suffix}.rs"


def _extract_rust_block(text: str) -> str | None:
    m = re.search(r"```rust\s*(.*?)```", text, re.DOTALL)
    return m.group(1).strip() if m else None


def _coverage_gate_to_dict(gate):
    if gate is None:
        return None
    out = {
        "ok": gate.ok,
        "test_coverage_good": gate.test_coverage_good,
        "bench_coverage_good": gate.bench_coverage_good,
        "should_generate_tests": gate.should_generate_tests,
        "reason": gate.reason,
    }
    if gate.test_result is not None:
        out["test"] = {
            "ok": gate.test_result.ok,
            "percent": gate.test_result.percent,
            "lines_covered": gate.test_result.lines_covered,
            "lines_total": gate.test_result.lines_total,
            "api_covered": gate.test_result.api_covered,
            "api_total": gate.test_result.api_total,
            "api_percent": gate.test_result.api_percent,
            "gap_count": len(gate.test_result.gaps or []),
            "gaps": gate.test_result.gaps or [],
            "error": gate.test_result.error,
        }
    if gate.bench_result is not None:
        out["bench"] = {
            "ok": gate.bench_result.ok,
            "percent": gate.bench_result.percent,
            "lines_covered": gate.bench_result.lines_covered,
            "lines_total": gate.bench_result.lines_total,
            "api_covered": gate.bench_result.api_covered,
            "api_total": gate.bench_result.api_total,
            "api_percent": gate.bench_result.api_percent,
            "gap_count": len(gate.bench_result.gaps or []),
            "gaps": gate.bench_result.gaps or [],
            "error": gate.bench_result.error,
        }
    return out


if __name__ == "__main__":
    main()
