"""
context_builder.py — Assembles the full context package for a target function.
"""

import html
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class FunctionInfo:
    name: str
    module_path: str
    signature: str
    doc_comment: str
    examples: list[str]
    complexity_hints: list[str]
    panic_conditions: list[str]


@dataclass
class CrateContext:
    crate_name: str
    crate_version: str
    crate_description: str
    readme_summary: str
    performance_claims: list[str]
    workload_hints: list[str]
    dependencies: list[str]
    target_fn: Optional[FunctionInfo] = None  # Used for 1-to-1 bench generation
    batch_fns: list[FunctionInfo] = field(
        default_factory=list
    )  # Used for batched tests
    existing_bench: Optional[str] = None
    all_bench_files: dict[str, str] = field(default_factory=dict)
    all_test_files: dict[str, str] = field(default_factory=dict)
    api_index: list[dict] = field(default_factory=list)
    framework: str = "criterion"


class ContextBuilder:
    PERF_KEYWORDS = [
        "fast",
        "faster",
        "performance",
        "efficient",
        "optimize",
        "throughput",
        "latency",
    ]
    WORKLOAD_KEYWORDS = [
        "million",
        "billion",
        "thousand",
        "large",
        "batch",
        "stream",
        "bulk",
        "high-volume",
    ]

    def __init__(self, crate_path: Path, verbose: bool = False):
        self.crate_path = crate_path
        self.verbose = verbose
        self._doc_html_cache: dict[str, str] = {}

    def build(self, target_fn_path: str) -> CrateContext:
        """Build the full context package for a single function."""
        ctx = self._build_base()
        ctx.target_fn = self._extract_function_from_docs(target_fn_path)
        ctx.existing_bench = self._find_existing_bench(target_fn_path)
        return ctx

    def build_batch(self, target_fn_paths: list[str]) -> CrateContext:
        """Build context for a list of functions (semantic chunking for tests)."""
        ctx = self._build_base()
        for path in target_fn_paths:
            ctx.batch_fns.append(self._extract_function_from_docs(path))
        return ctx

    def _build_base(self) -> CrateContext:
        """Builds the shared crate-wide context."""
        cargo_meta = self._parse_cargo_toml()
        readme = self._read_readme()
        self._ensure_docs()
        all_bench_files = self._load_all_bench_files()

        return CrateContext(
            crate_name=cargo_meta["name"],
            crate_version=cargo_meta["version"],
            crate_description=cargo_meta.get("description", ""),
            readme_summary=readme[:600] if readme else "",
            performance_claims=self._extract_sentences(readme, self.PERF_KEYWORDS),
            workload_hints=self._extract_sentences(readme, self.WORKLOAD_KEYWORDS),
            dependencies=cargo_meta.get("dependencies", []),
            all_bench_files=all_bench_files,
            all_test_files=self._load_all_test_files(),
            api_index=self._build_api_index(),
            framework=self._detect_framework(all_bench_files),
        )

    # ── Cargo.toml ────────────────────────────────────────────────
    def _parse_cargo_toml(self) -> dict:
        toml_path = self.crate_path / "Cargo.toml"
        if not toml_path.exists():
            return {"name": "unknown", "version": "0.0.0", "dependencies": []}
        try:
            import tomllib

            with open(toml_path, "rb") as f:
                data = tomllib.load(f)
        except (ImportError, Exception):
            data = self._parse_toml_naive(toml_path.read_text())
        pkg = data.get("package", {})
        deps = list(data.get("dependencies", {}).keys()) + list(
            data.get("dev-dependencies", {}).keys()
        )
        return {
            "name": pkg.get("name", "unknown"),
            "version": pkg.get("version", "0.0.0"),
            "description": pkg.get("description", ""),
            "dependencies": deps,
        }

    def _parse_toml_naive(self, text: str) -> dict:
        result = {"package": {}, "dependencies": {}, "dev-dependencies": {}}
        section = None
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("["):
                section = line.strip("[]").strip()
            elif "=" in line and section:
                key, _, val = line.partition("=")
                if section in result:
                    result[section][key.strip()] = val.strip().strip('"')
        return result

    # ── README ────────────────────────────────────────────────────
    def _read_readme(self) -> str:
        for name in ("README.md", "README.rst", "README.txt", "README"):
            p = self.crate_path / name
            if p.exists():
                return p.read_text(encoding="utf-8", errors="ignore")
        return ""

    def _extract_sentences(self, text: str, keywords: list[str]) -> list[str]:
        if not text:
            return []
        sentences = re.split(r"(?<=[.!?])\s+", text)
        results, seen = [], set()
        for s in sentences:
            s = s.strip()
            if (
                20 <= len(s) <= 300
                and any(kw.lower() in s.lower() for kw in keywords)
                and s not in seen
            ):
                results.append(s)
                seen.add(s)
        return results[:8]

    # ── cargo doc ─────────────────────────────────────────────────
    def _ensure_docs(self):
        doc_index = self.crate_path / "target" / "doc"
        if doc_index.exists():
            return
        if self.verbose:
            print("  Generating docs with cargo doc --no-deps...")
        res = subprocess.run(
            ["cargo", "doc", "--no-deps"],
            cwd=self.crate_path,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode != 0:
            print(f"  [warn] cargo doc failed: {res.stderr[:200]}")

    def _find_doc_html(self, fn_path: str) -> Optional[str]:
        parts = fn_path.split("::")
        is_struct_method = len(parts) >= 3 and parts[-2][0].isupper()

        file_name = (
            f"struct.{parts[-2]}.html" if is_struct_method else f"fn.{parts[-1]}.html"
        )
        doc_root = self.crate_path / "target" / "doc"

        if not doc_root.exists():
            return None

        for path in doc_root.rglob(file_name):
            if "target" in path.parts:
                if self._doc_html_cache.get(fn_path) is None:
                    self._doc_html_cache[fn_path] = str(path)
                return str(path)
        return self._doc_html_cache.get(fn_path)

    def _extract_function_from_docs(self, fn_path: str) -> FunctionInfo:
        fn_name = fn_path.split("::")[-1]
        html_path = self._find_doc_html(fn_path)

        if not html_path:
            return FunctionInfo(
                name=fn_name,
                module_path=fn_path,
                signature=f"// Docs missing for {fn_path}",
                doc_comment="",
                examples=[],
                complexity_hints=[],
                panic_conditions=[],
            )

        content = Path(html_path).read_text(encoding="utf-8", errors="ignore")

        # If it's a struct, we need to isolate the specific method section
        if "struct." in html_path:
            sections = re.split(r'<section id="', content)
            for sec in sections:
                if sec.startswith(f"method.{fn_name}"):
                    content = sec
                    break

        signature = self._extract_signature(content)
        doc_comment = self._extract_docblock(content)
        return FunctionInfo(
            name=fn_name,
            module_path=fn_path,
            signature=signature,
            doc_comment=doc_comment,
            examples=self._extract_examples(content),
            complexity_hints=self._parse_complexity(doc_comment),
            panic_conditions=self._extract_panics(content),
        )

    def _extract_signature(self, content: str) -> str:
        matches = re.findall(
            r"<code[^>]*>(.*?)</code>", content, re.DOTALL
        ) + re.findall(
            r'<h4[^>]*class="code-header"[^>]*>(.*?)</h4>', content, re.DOTALL
        )
        for m in matches:
            text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m)).strip())
            if re.search(r"(?:pub\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+", text):
                return text
        return "// Signature not found"

    def _extract_docblock(self, content: str) -> str:
        m = re.search(r'<div[^>]*class="docblock"[^>]*>(.*?)</div>', content, re.DOTALL)
        return (
            re.sub(
                r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
            )
            if m
            else ""
        )

    def _extract_examples(self, content: str) -> list[str]:
        blocks = re.findall(
            r'<div class="example-wrap">.*?<pre[^>]*>(.*?)</pre>', content, re.DOTALL
        )
        return [html.unescape(re.sub(r"<[^>]+>", "", b)).strip() for b in blocks if b]

    def _extract_panics(self, content: str) -> list[str]:
        m = re.search(
            r"<h2[^>]*>.*?Panics.*?</h2>(.*?)(?:<h2|</div></details>)",
            content,
            re.DOTALL | re.IGNORECASE,
        )
        return (
            [
                re.sub(
                    r"\s+",
                    " ",
                    html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip(),
                )
            ]
            if m
            else []
        )

    def _parse_complexity(self, doc: str) -> list[str]:
        hints = re.findall(r"O\([^)]+\)", doc)
        for word in [
            "linear",
            "logarithmic",
            "quadratic",
            "constant time",
            "amortized",
        ]:
            hints.extend(
                m.group(0).strip()
                for m in re.finditer(r"[^.]*" + word + r"[^.]*\.", doc, re.IGNORECASE)
                if m.group(0).strip() not in hints
            )
        return hints

    # ── Existing benchmarks and tests ──────────────────────────────
    def _find_existing_bench(self, fn_path: str) -> Optional[str]:
        bench_dir = self.crate_path / "benches"
        if not bench_dir.exists():
            return None
        fn_name = fn_path.split("::")[-1]
        for f in bench_dir.glob("*.rs"):
            content = f.read_text(encoding="utf-8", errors="ignore")
            if fn_name in content:
                return content
        return None

    def _load_all_bench_files(self) -> dict[str, str]:
        d = self.crate_path / "benches"
        return (
            {
                f.name: f.read_text(encoding="utf-8", errors="ignore")
                for f in d.glob("*.rs")
            }
            if d.exists()
            else {}
        )

    def _load_all_test_files(self) -> dict[str, str]:
        d = self.crate_path / "tests"
        return (
            {
                f.name: f.read_text(encoding="utf-8", errors="ignore")
                for f in d.glob("*.rs")
            }
            if d.exists()
            else {}
        )

    def _detect_framework(self, bench_files: dict[str, str]) -> str:
        return (
            "bench_attr"
            if any("#[bench]" in c for c in bench_files.values())
            else "criterion"
        )

    # ── API index ───────────────────────────────────
    def _build_api_index(self) -> list[dict]:
        doc_root = self.crate_path / "target" / "doc"
        if not doc_root.exists():
            return []
        cargo_meta = self._parse_cargo_toml()
        crate_doc_dir = doc_root / cargo_meta["name"]
        if not crate_doc_dir.exists():
            return []

        index = []
        for html_file in sorted(crate_doc_dir.glob("fn.*.html")) + sorted(
            crate_doc_dir.glob("struct.*.html")
        ):
            name = html_file.stem.split(".", 1)[1]
            content = html_file.read_text(encoding="utf-8", errors="ignore")
            index.append(
                {
                    "name": name,
                    "signature": self._extract_signature(content),
                    "doc": self._extract_docblock(content),
                }
            )
        return index
