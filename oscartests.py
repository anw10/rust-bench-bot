"""
generate.py — llm test generation (phase 3, 1 llm call per scenario)

builds structured prompts from scenario + api context and asks the llm
to generate integration test code.
"""

import os
from pathlib import Path
from src.analyze import CrateAnalysis, scenario_api_excerpt
from src.scenarios import Scenario
from src.llm_client import LLMClient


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
- Do NOT use unstable features like `#![feature(stdsimd)]` unless explicitly requested.

## Error-prevention rules
- **Reference depth**: when a method returns references (e.g., iterators, entry APIs), pattern-
  matching or comparing adds another `&` layer. If the compiler says "expected `&&T`, found `&T`",
  dereference with `*` or bind with `&var` in the pattern. Always check the return type signature.
- **Import paths**: not all items are re-exported at the crate root. Check the API reference
  for the full module path and use it (e.g., `crate::submodule::Type`).
- **Trait bounds**: if a method requires a trait, make sure your concrete types satisfy it.
  Prefer owned types (`String`) over borrowed (`&str`) when trait bounds are complex.
- **Type annotations**: always annotate bindings with generic types:
  `let x: SomeType<String, i32> = SomeType::new();` — don't rely on inference for complex types.
- **Iteration order**: HashMap/HashSet iteration is non-deterministic. Never assert exact order.
  Use `.contains()`, collect into a sorted `Vec`, or check set membership.
- **In-place mutation + assertion**: if you mutate values in-place (e.g., `*v += 10; *v *= 2`),
  every later assertion must use the FINAL computed value, not the original. LLM arithmetic errors
  are common here. Preferred pattern: use separate containers for each test section, or re-insert
  known values before the assertion block. Do NOT chain multiple in-place mutations and then assert
  on the accumulated result unless you show the arithmetic in a comment.
- **Read the pitfalls section carefully** — it contains crate-specific warnings about tricky APIs.
"""

USER_TEMPLATE = """\
Write an integration test for the `{crate_name}` crate.

## API Reference
{api_summary}

## Test Scenario: {scenario_name}
Category: {category}
Description: {description}
Functions to exercise: {functions}

## Hints
{hints}

## Known Pitfalls
{pitfalls}

## Common mistakes — DO NOT make these

```
// WRONG: asserting exact iteration order on HashMap/HashSet
assert_eq!(map.keys().collect::<Vec<_>>(), vec!["a", "b"]);
// RIGHT: order-independent check
assert!(map.contains_key("a") && map.contains_key("b"));
```

## Requirements
- The test module should be named `tests_integ_{scenario_name}`
- The main test function should be named `test_{scenario_name}`
- Add at least 5 meaningful assertions
- Use realistic data (e.g., city names for networks, descriptive labels, not just "a", "b", "c")
- The test must be a standalone integration test file that uses `{crate_name}` as an external dependency.
  Start with the necessary `use {crate_name}::...` imports.
- If the crate has non-obvious type parameters, use concrete types (e.g., `Graph::<&str, u32>::new()`).
- When testing non-deterministic operations (iteration order, hash maps), use set-based assertions
  instead of exact sequence comparisons.

Output ONLY the Rust code, no markdown fences, no explanations.
"""


def _find_relevant_test_snippets(crate_path: str, functions: list[str],
                                  max_snippets: int = 3,
                                  max_lines_per: int = 40) -> str:
    """find existing integration test snippets that reference scenario functions.

    reads tests/*.rs (excluding our integ_* files), greps for function names,
    and returns the most relevant snippets. lightweight — no AST, just string
    matching. returns empty string if nothing relevant found.
    """
    tests_dir = Path(crate_path) / "tests"
    if not tests_dir.is_dir():
        return ""

    # collect candidate test files (skip our generated ones)
    test_files = [
        f for f in tests_dir.glob("*.rs")
        if not f.name.startswith("integ_")
    ]
    if not test_files:
        return ""

    # lowercase function names for matching (strip Type:: prefixes)
    fn_names = {f.split("::")[-1].lower() for f in functions}

    scored: list[tuple[int, str, str]] = []  # (score, filename, content)
    for tf in test_files:
        try:
            content = tf.read_text()
        except OSError:
            continue
        content_lower = content.lower()
        score = sum(1 for fn in fn_names if fn in content_lower)
        if score > 0:
            scored.append((score, tf.name, content))

    if not scored:
        return ""

    scored.sort(key=lambda x: x[0], reverse=True)

    parts = []
    for _, filename, content in scored[:max_snippets]:
        lines = content.splitlines()
        if len(lines) > max_lines_per:
            lines = lines[:max_lines_per]
            lines.append(f"// ... ({len(content.splitlines()) - max_lines_per} more lines)")
        parts.append(f"// {filename}\n" + "\n".join(lines))

    return "\n\n".join(parts)


def generate_test(llm: LLMClient, scenario: Scenario,
                  analysis: CrateAnalysis,
                  crate_path: str = "") -> str:
    """generate integration test code for a single scenario."""
    system = SYSTEM_PROMPT.replace("{crate_name}", analysis.name)
    excerpt = scenario_api_excerpt(analysis, scenario.functions)

    # try to find existing test examples for style/idiom reference
    examples_section = ""
    if crate_path:
        snippets = _find_relevant_test_snippets(crate_path, scenario.functions)
        if snippets:
            examples_section = f"""
## Existing Test Examples (for import style and data setup patterns only)
These are from the crate's own test suite. Use them to understand correct
import paths and data construction — but write NEW tests targeting the
public API as an external consumer.

```rust
{snippets}
```
"""

    user = USER_TEMPLATE.format(
        crate_name=analysis.name,
        api_summary=excerpt,
        scenario_name=scenario.name,
        category=scenario.category,
        description=scenario.description,
        functions=", ".join(scenario.functions),
        hints=scenario.hints or "(none)",
        pitfalls=scenario.pitfalls or "(none)",
    )
    if examples_section:
        user += examples_section

    return llm.call("generate", system, user)


def extract_rust_code(raw: str) -> str:
    """strip markdown fences if the llm wrapped the code."""
    if "```" in raw:
        blocks = []
        in_block = False
        for line in raw.splitlines():
            if line.strip().startswith("```"):
                if in_block:
                    in_block = False
                else:
                    in_block = True
            elif in_block:
                blocks.append(line)
        if blocks:
            return "\n".join(blocks)
    return raw
