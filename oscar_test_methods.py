"""
oscar_test_methods.py — Oscar-style integration test prompt builder.

This lifts the core prompt style from oscartests.py and adapts it to the
existing auto.py batch context format.
"""

from __future__ import annotations

from pathlib import Path


SYSTEM_PROMPT = """\
You are an expert Rust developer writing integration tests as an EXTERNAL CONSUMER of a crate.

Your tests live in `tests/`, outside the crate source tree. You can ONLY access the crate's
public API via `use {crate_name}::...`. You have no access to private modules, internal
helpers, `crate::` paths, or `#[cfg(test)]`-gated items. Think of yourself as a downstream
user writing tests against a published crate.

You write tests that:
1. Compile on the first try — correct imports, correct types, no ambiguous method calls.
2. Exercise realistic multi-step workflows, not trivial one-liner tests.
3. Include meaningful assertions that verify semantic correctness.
4. Use fully qualified paths when trait methods are ambiguous.

## Output rules
- Output ONLY the Rust test code. No explanations, no markdown fencing.
- Do NOT use `extern crate` statements.
- Do NOT use `use crate::...` — this is an integration test, not an internal module test.
- Do NOT use unstable features unless explicitly required by the crate itself.
"""


def build_oscar_test_batch_prompt(ctx, crate_path: Path) -> str:
    crate_name = ctx.crate_name
    system = SYSTEM_PROMPT.replace("{crate_name}", crate_name)

    fn_paths = [f.module_path for f in ctx.batch_fns]
    fn_names = [p.split("::")[-1] for p in fn_paths]

    api_summary_lines = []
    for entry in ctx.api_index:
        sig = entry.get("signature", "")
        if "fn " in sig:
            api_summary_lines.append(f"- {entry['name']}: {sig}")
    api_summary = "\n".join(api_summary_lines[:200])

    target_surface_lines = []
    for fn in ctx.batch_fns:
        block = [
            f"- path: {fn.module_path}",
            f"  signature: {fn.signature}",
            f"  docs: {fn.doc_comment or '(none)'}",
        ]
        if fn.examples:
            ex = fn.examples[0].replace("\n", "\\n")
            block.append(f"  example: {ex}")
        target_surface_lines.append("\n".join(block))

    snippets = _find_relevant_test_snippets(
        crate_path=crate_path,
        functions=fn_names,
        max_snippets=3,
        max_lines_per=40,
    )

    examples_section = ""
    if snippets:
        examples_section = f"""
## Existing Test Examples (for import style and setup patterns only)
Use these to understand crate idioms, but write NEW tests.

```rust
{snippets}
```
"""

    user = f"""\
Write an integration test file for the `{crate_name}` crate.

## API Reference
{api_summary}

## Target API Surface (must cover all)
{chr(10).join(target_surface_lines)}

## README Excerpt
{ctx.readme_summary or '(none)'}

## Requirements
- Write one standalone integration test file for `tests/`.
- Use only public API imports like `use {crate_name}::...`.
- Include at least 5 meaningful assertions total.
- Prefer multi-step workflows that chain API calls.
- Handle Result/Option correctly with clear assertions.
- Avoid order-sensitive assertions for hash-based containers.
- Include edge-case checks where applicable.
- Cover each of these functions at least once: {', '.join(fn_names)}

{examples_section}

Output ONLY Rust code, no markdown fences, no explanations.
"""

    return f"{system}\n\n{user}"


def _find_relevant_test_snippets(
    crate_path: Path,
    functions: list[str],
    max_snippets: int = 3,
    max_lines_per: int = 40,
) -> str:
    """Find existing integration-test snippets that reference target functions."""
    tests_dir = Path(crate_path) / "tests"
    if not tests_dir.is_dir():
        return ""

    test_files = [f for f in tests_dir.glob("*.rs") if not f.name.startswith("integ_")]
    if not test_files:
        return ""

    fn_names = {f.split("::")[-1].lower() for f in functions}
    scored: list[tuple[int, str, str]] = []

    for tf in test_files:
        try:
            content = tf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        low = content.lower()
        score = sum(1 for fn in fn_names if fn in low)
        if score > 0:
            scored.append((score, tf.name, content))

    if not scored:
        return ""

    scored.sort(key=lambda x: x[0], reverse=True)
    parts = []
    for _, filename, content in scored[:max_snippets]:
        lines = content.splitlines()
        if len(lines) > max_lines_per:
            remaining = len(lines) - max_lines_per
            lines = lines[:max_lines_per]
            lines.append(f"// ... ({remaining} more lines)")
        parts.append(f"// {filename}\n" + "\n".join(lines))

    return "\n\n".join(parts)
