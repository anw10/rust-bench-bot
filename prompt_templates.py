"""
prompt_templates.py — Structured prompt assembly for each pipeline mode.

Detects the benchmarking framework (criterion vs #[bench]) and generates
matching code. Uses the full existing bench files as reference patterns
and the cargo doc API index so the LLM knows exactly what functions/types
are available.
"""

from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from context_builder import CrateContext


SYSTEM_PROMPT_CRITERION = """\
You are an expert Rust developer specializing in writing performance benchmarks.
You write correct, idiomatic, compilable Rust benchmark code using criterion.
Rules you always follow:
- Ensure all types are fully qualified or imported
- Generate benchmarks that compile with `cargo bench`
- Output ONLY a single ```rust code block, no explanations outside the block
"""

SYSTEM_PROMPT_BENCH_ATTR = """\
You are an expert Rust developer specializing in performance benchmarking with Rust's built-in #[bench] attribute.
You write correct, idiomatic, compilable Rust benchmark code.
Rules you always follow:
- Set b.bytes for byte-throughput benchmarks
- Use b.iter(inner) pattern where inner is the #[inline(never)] function
- NEVER call functions that don't exist — only use names listed in <crate_api>
- Output ONLY a single ```rust code block, no explanations outside the block
"""

SYSTEM_PROMPT_TEST = """\
You are an expert Rust developer writing rigorous integration tests.
You write correct, idiomatic, compilable Rust test code.
Rules you always follow:
- You are writing tests for the `tests/` directory. You act as an external user and can ONLY use the crate's public API.
- Use standard `#[test]` macros.
- Output ONLY a single ```rust code block, no explanations outside the block
"""


class PromptTemplates:

    def generate(self, ctx: "CrateContext") -> str:
        if ctx.framework == "bench_attr":
            return self._generate_bench_attr(ctx)
        return self._generate_criterion(ctx)

    def enhance(self, ctx: "CrateContext") -> str:
        if ctx.framework == "bench_attr":
            return self._enhance_bench_attr(ctx)
        return self._enhance_criterion(ctx)

    def fix(
        self, ctx: "CrateContext", broken_code: str, error: str, is_test: bool = False
    ) -> str:
        framework = "integration_test" if is_test else ctx.framework
        return self._fix_common(ctx, broken_code, error, framework)

    # ── #[bench]: Generate ───────────────────────────────────────────

    def _generate_bench_attr(self, ctx: "CrateContext") -> str:
        fn = ctx.target_fn
        sections = []

        # Crate framing
        sections.append(
            f"""\
<crate>
  name: {ctx.crate_name} ({ctx.crate_version})
  description: {ctx.crate_description}
</crate>"""
        )

        # Crate API index — all public functions and types from cargo doc
        if ctx.api_index:
            api_lines = []
            for entry in ctx.api_index:
                api_lines.append(f"  {entry['name']}: {entry['signature']}")
            sections.append(
                f"""\
<crate_api>
  These are ALL the public functions and types in this crate (from cargo doc).
  Use only these names in your benchmarks:
{chr(10).join(api_lines)}
</crate_api>"""
            )

        # Target function details
        sections.append(
            f"""\
<target_function>
  path: {fn.module_path}
  signature: {fn.signature}
  documentation: {fn.doc_comment or "(none)"}
</target_function>"""
        )

        if fn.examples:
            ex_str = "\n\n".join(fn.examples[:3])
            sections.append(
                f"""\
<doc_examples>
  These are from the rustdoc — adapt them as benchmark inputs:
{ex_str}
</doc_examples>"""
            )

        # Full existing bench files as reference patterns
        if ctx.all_bench_files:
            bench_refs = []
            for name, content in ctx.all_bench_files.items():
                bench_refs.append(f"--- {name} ---\n{content}")
            sections.append(
                f"""\
<existing_benchmarks>
  These are the existing benchmark files in this crate.
  Follow their EXACT pattern and structure when writing new benchmarks.
  Pay attention to:
  - How #[inline(never)] inner functions are used
  - How b.bytes is set
  - How b.iter() is called
  - How imports are organized

{chr(10).join(bench_refs)}
</existing_benchmarks>"""
            )

        # Task instruction
        sections.append(
            f"""\
<task>
Write a complete benchmark file using Rust's #[bench] attribute for the function `{fn.module_path}` in the `{ctx.crate_name}` crate.

CRITICAL RULES:
1. File header MUST be exactly:
   ```
   #![feature(test)]
   extern crate test;

   use test::black_box;
   use {ctx.crate_name}::*;
   ```
2. Create 4+ separate #[bench] functions for different input sizes:
   - small:  ~1-10 bytes/elements (baseline)
   - medium: ~100-1000 bytes/elements
   - large:  ~10000-100000 bytes/elements  
   - edge:   0 bytes/empty input
3. Each #[bench] function must:
   - Use `#[inline(never)]` for the inner function being benchmarked
   - Set `b.bytes = N` where N is the number of bytes processed
   - Call `b.iter(inner)` — NOT a closure with a loop inside
4. The inner function should do the actual work and return a result
5. ONLY call functions listed in <crate_api>. Do NOT invent function names.
6. Follow the EXACT same pattern as the existing benchmarks shown above.

Output ONLY the ```rust code block. No prose before or after.
</task>"""
        )

        context_block = "\n\n".join(sections)
        return f"{SYSTEM_PROMPT_BENCH_ATTR}\n\n{context_block}"

    # ── Criterion: Generate ──────────────────────────────────────────

    def _generate_criterion(self, ctx: "CrateContext") -> str:
        fn = ctx.target_fn
        sections = []

        sections.append(
            f"""\
<crate>
  name: {ctx.crate_name} ({ctx.crate_version})
  description: {ctx.crate_description}
</crate>"""
        )

        if ctx.api_index:
            api_lines = []
            for entry in ctx.api_index:
                api_lines.append(f"  {entry['name']}: {entry['signature']}")
            sections.append(
                f"""\
<crate_api>
  These are the public functions and types in this crate from cargo doc:
{chr(10).join(api_lines)}
</crate_api>"""
            )

        if ctx.performance_claims or ctx.workload_hints:
            claims = "\n".join(f"  - {c}" for c in ctx.performance_claims[:5])
            hints = "\n".join(f"  - {h}" for h in ctx.workload_hints[:4])
            sections.append(
                f"""\
<performance_context>
  Claims from README:
{claims}
  Workload hints:
{hints}
</performance_context>"""
            )

        sections.append(
            f"""\
<target_function>
  path: {fn.module_path}
  signature: {fn.signature}
  documentation: {fn.doc_comment or "(none)"}
</target_function>"""
        )

        if fn.examples:
            ex_str = "\n\n".join(fn.examples[:3])
            sections.append(
                f"""\
<doc_examples>
  These are from the rustdoc — adapt them as benchmark inputs:
{ex_str}
</doc_examples>"""
            )

        if ctx.all_bench_files:
            bench_refs = []
            for name, content in ctx.all_bench_files.items():
                bench_refs.append(f"--- {name} ---\n{content}")
            sections.append(
                f"""\
<existing_benchmarks>
  These are the existing benchmark files. Follow their pattern:
{chr(10).join(bench_refs)}
</existing_benchmarks>"""
            )

        sections.append(
            f"""\
<task>
Generate a complete criterion benchmark file for the function `{fn.module_path}` in the `{ctx.crate_name}` crate.

Requirements:
1. File header: use `criterion::{{criterion_group, criterion_main, Criterion, BenchmarkId}}`
2. Create a BenchmarkGroup named "{fn.name}_benchmarks"
3. Include at least FOUR input size variants:
   - small:  ~10 elements / short strings (baseline)
   - medium: ~1_000 elements
   - large:  ~100_000 elements
   - edge:   empty input OR maximum value OR pathological case
5. If the doc examples above show specific input patterns, include those as named variants
6. End with criterion_group! and criterion_main! macros
7. Add `use {ctx.crate_name}::*;` and any other necessary imports at the top

Output ONLY the ```rust code block. No prose before or after.
</task>"""
        )

        context_block = "\n\n".join(sections)
        return f"{SYSTEM_PROMPT_CRITERION}\n\n{context_block}"

    # ── #[bench]: Enhance ────────────────────────────────────────────

    def _enhance_bench_attr(self, ctx: "CrateContext") -> str:
        fn = ctx.target_fn
        sections = []

        sections.append(
            f"""\
<crate>
  name: {ctx.crate_name} ({ctx.crate_version})
</crate>"""
        )

        if ctx.api_index:
            api_lines = []
            for entry in ctx.api_index:
                api_lines.append(f"  {entry['name']}: {entry['signature']}")
            sections.append(
                f"""\
<crate_api>
  These are ALL the public functions and types in this crate (from cargo doc):
{chr(10).join(api_lines)}
</crate_api>"""
            )

        sections.append(
            f"""\
<existing_benchmark>
  This benchmark already exists. Your job is to ENHANCE it, not rewrite it.
{ctx.existing_bench}
</existing_benchmark>"""
        )

        sections.append(
            f"""\
<target_function>
  path: {fn.module_path}
  signature: {fn.signature}
  documentation: {fn.doc_comment or "(none)"}
</target_function>"""
        )

        if fn.examples:
            ex_str = "\n\n".join(fn.examples[:2])
            sections.append(
                f"""\
<doc_examples>
{ex_str}
</doc_examples>"""
            )

        sections.append(
            f"""\
<task>
STEP 1 — Identify gaps in the existing #[bench] benchmark above. Consider:
  a) Input sizes not covered (too few size variants, missing edge cases)
  b) Input patterns mentioned in rustdoc but not benchmarked
  c) Performance claims in README that imply specific workloads not yet tested

STEP 2 — Generate ONLY the additional #[bench] functions that are missing.
  - Do NOT duplicate benchmarks that already exist
  - Do NOT rewrite existing code
  - Output a ```rust block containing ONLY the new #[bench] functions
  - Each new function should be `#[bench] fn bench_*(b: &mut test::Bencher)`
  - Use #[inline(never)] inner functions for stable loops
  - Add a comment at the top: `// === LLM_Bench enhancements ===`
  - The caller will append these to the existing file manually

Output ONLY the ```rust code block.
</task>"""
        )

        context_block = "\n\n".join(sections)
        return f"{SYSTEM_PROMPT_BENCH_ATTR}\n\n{context_block}"

    # ── Criterion: Enhance ───────────────────────────────────────────

    def _enhance_criterion(self, ctx: "CrateContext") -> str:
        fn = ctx.target_fn
        sections = []

        sections.append(
            f"""\
<crate>
  name: {ctx.crate_name} ({ctx.crate_version})
</crate>"""
        )

        sections.append(
            f"""\
<existing_benchmark>
  This benchmark already exists. Your job is to ENHANCE it, not rewrite it.
{ctx.existing_bench}
</existing_benchmark>"""
        )

        sections.append(
            f"""\
<target_function>
  path: {fn.module_path}
  signature: {fn.signature}
</target_function>"""
        )

        if fn.doc_comment:
            sections.append(
                f"""\
<rustdoc>
{fn.doc_comment}
</rustdoc>"""
            )

        if ctx.performance_claims:
            claims = "\n".join(f"  - {c}" for c in ctx.performance_claims[:4])
            sections.append(
                f"""\
<performance_context>
{claims}
</performance_context>"""
            )

        if fn.examples:
            ex_str = "\n\n".join(fn.examples[:2])
            sections.append(
                f"""\
<doc_examples>
{ex_str}
</doc_examples>"""
            )

        sections.append(
            f"""\
<task>
STEP 1 — Identify gaps in the existing benchmark above. Consider:
  a) Input sizes not covered (too few size variants, missing edge cases)
  b) Input patterns mentioned in rustdoc but not benchmarked
  c) Hardcoded values that should be parameterized with BenchmarkId
  d) Missing throughput measurement (Throughput::Elements or Throughput::Bytes)
  e) Performance claims in README that imply specific workloads not yet tested

STEP 2 — Generate ONLY the additional benchmark functions that are missing.
  - Do NOT duplicate benchmarks that already exist
  - Do NOT rewrite the criterion_group!/criterion_main! macros
  - Output a ```rust block containing ONLY the new bench functions and any new imports needed
  - Each new function should be a standalone `fn bench_*(c: &mut Criterion)`
  - Add a comment at the top: `// === llm-bench enhancements ===`
  - The caller will append these to the existing file manually

Output ONLY the ```rust code block.
</task>"""
        )

        context_block = "\n\n".join(sections)
        return f"{SYSTEM_PROMPT_CRITERION}\n\n{context_block}"

    def generate_test_batch(self, ctx: "CrateContext") -> str:
        sections = []

        sections.append(
            f"<crate>\n  name: {ctx.crate_name} ({ctx.crate_version})\n  description: {ctx.crate_description}\n</crate>"
        )

        if ctx.api_index:
            api_lines = [
                f"  {entry['name']}: {entry['signature']}" for entry in ctx.api_index
            ]
            sections.append(
                f"<crate_api>\n  These are the public functions and types in this crate from cargo doc.\n  ONLY use these names in your tests. Do NOT use internal or private APIs.\n{chr(10).join(api_lines)}\n</crate_api>"
            )

        # Surface the entire batch of functions to the LLM
        fn_descriptions = []
        for fn in ctx.batch_fns:
            desc = f"- path: {fn.module_path}\n  signature: {fn.signature}\n  documentation: {fn.doc_comment or '(none)'}"
            if fn.examples:
                desc += f"\n  examples:\n    " + "\n    ".join(fn.examples[:1]).replace(
                    "\n", "\n    "
                )
            fn_descriptions.append(desc)

        sections.append(
            f"<target_api_surface>\n  You must write integration tests covering the following functions:\n\n{chr(10).join(fn_descriptions)}\n</target_api_surface>"
        )

        if ctx.all_test_files:
            test_refs = [
                f"--- {name} ---\n{content}"
                for name, content in ctx.all_test_files.items()
            ]
            sections.append(
                f"<existing_tests>\n  These are the existing integration tests in this crate.\n  Follow their pattern and style:\n{chr(10).join(test_refs)}\n</existing_tests>"
            )

        sections.append(
            f"""\
<task>
Write a single integration test file that tests these APIs together. Make sure the file can compile and run with cargo test.

CRITICAL RULES:
1. Create complex, multi-step `#[test]` functions where the output of one function is passed to another, mimicking real-world usage of this API.
2. Include error handling (if the functions return Result/Option/panic).
3. Import the crate cleanly
4. ONLY call functions listed in <crate_api>. Do not use internal crate structure.

Output ONLY the ```rust code block. No prose before or after.
</task>"""
        )

        context_block = "\n\n".join(sections)
        return f"{SYSTEM_PROMPT_TEST}\n\n{context_block}"

    # ── Fix (shared) ─────────────────────────────────────────────────

    def _fix_common(
        self, ctx: "CrateContext", broken_code: str, error: str, framework: str
    ) -> str:
        # error_trimmed = _trim_compiler_error(error)
        error_trimmed = error

        if framework == "bench_attr":
            framework_note = "This uses Rust's #[bench] attribute (#![feature(test)])."
        elif framework == "integration_test":
            framework_note = (
                "This is an integration test using standard #[test] macros."
            )
        else:
            framework_note = "This uses the criterion framework."

        # If it's a batch context, we list the surface. Otherwise, the single function.
        if ctx.batch_fns:
            fn_paths = ", ".join([f.module_path for f in ctx.batch_fns])
            context_str = f"  Crate: {ctx.crate_name}\n  Target API Surface: {fn_paths}"
        else:
            context_str = f"  Crate: {ctx.crate_name}\n  Function: {ctx.target_fn.module_path}\n  Signature: {ctx.target_fn.signature}"

        return f"""\
        Fix the following Rust code that fails to compile.
        {framework_note}

        <compiler_error>
        {error_trimmed}
        </compiler_error>

        <broken_code>
        ```rust
        {broken_code}
        </broken_code>

        <context>
        {context_str}
        </context>

        Fix ALL compiler errors. Pay special attention to:

        Trait bounds and generic parameters

        Ownership and borrowing

        Output ONLY the corrected ```rust code block.
        """


# ── Helpers ────────────────────────────────────────────────────────────────────


def _trim_compiler_error(error: str, max_lines: int = 40) -> str:
    lines = error.splitlines()
    important = []
    for i, line in enumerate(lines):
        if "error[" in line or "error:" in line or "^" in line:
            important.extend(lines[max(0, i - 1) : min(len(lines), i + 4)])

    result = "\n".join(dict.fromkeys(important))
    if not result:
        result = "\n".join(lines[:max_lines])

    return result[:2000]
