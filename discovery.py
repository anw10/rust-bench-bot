"""
discovery.py — Discover public API functions from cargo doc HTML output.

Scans target/doc/<crate>/ for fn.*.html and struct.*.html files to find
functions that cargo doc considers part of the public API.

Produces a WorkPlan: an ordered list of (function, action) pairs
ready to feed directly into the pipeline.
"""

import html
import re
import subprocess
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


# ── Classification ─────────────────────────────────────────────────────────


class Action(str, Enum):
    GENERATE = "generate"  # Needs benchmark
    TEST_GENERATE = "test_generate"  # Needs test
    ENHANCE = "enhance"  # Kept for compatibility with auto.py
    SKIP = "skip"  # Already covered by both


@dataclass
class FunctionRecord:
    module_path: str
    fn_name: str
    signature: str
    doc_comment: str
    has_examples: bool
    action: Action = Action.GENERATE
    bench_file: Path | None = None
    bench_quality: dict = field(default_factory=dict)
    test_file: Path | None = None
    test_quality: dict = field(default_factory=dict)


@dataclass
class WorkPlan:
    crate_path: Path
    crate_name: str
    records: list[FunctionRecord]

    def to_generate(self) -> list[FunctionRecord]:
        return [r for r in self.records if r.action == Action.GENERATE]

    def to_test_generate(self) -> list[FunctionRecord]:
        return [r for r in self.records if r.action == Action.TEST_GENERATE]

    def to_skip(self) -> list[FunctionRecord]:
        return [r for r in self.records if r.action == Action.SKIP]

    def summary(self) -> str:
        lines = [
            f"  Crate:          {self.crate_name}",
            f"  Total tasks:    {len(self.records)}",
            f"  Missing Bench:  {len(self.to_generate())}",
            f"  Missing Test:   {len(self.to_test_generate())}",
            f"  Fully Covered:  {len(self.to_skip())}",
        ]
        return "\n".join(lines)


# ── Discovery engine ───────────────────────────────────────────────────────


class CrateDiscovery:
    def __init__(self, crate_path: Path, verbose: bool = False):
        self.crate_path = Path(crate_path)
        self.verbose = verbose

    def discover(self) -> WorkPlan:
        crate_name = self._get_crate_name()

        self._ensure_docs()
        doc_dir = self._find_doc_dir(crate_name)

        if not doc_dir:
            print(f"  [warn] No doc HTML found for crate '{crate_name}'")
            return WorkPlan(
                crate_path=self.crate_path, crate_name=crate_name, records=[]
            )

        all_fns = self._scan_doc_html(doc_dir, crate_name)
        if self.verbose:
            print(f"  Found {len(all_fns)} public API functions from cargo doc")

        covered_in_benches = self._scan_directory_for_usage("benches")
        covered_in_tests = self._scan_directory_for_usage("tests")

        work_records = []

        for fn_info in all_fns:
            fn_name = fn_info["fn_name"]
            has_bench = fn_name in covered_in_benches
            has_test = fn_name in covered_in_tests

            if has_bench and has_test:
                work_records.append(FunctionRecord(**fn_info, action=Action.SKIP))
            else:
                # If it's missing a bench, queue it for bench generation
                if not has_bench:
                    work_records.append(
                        FunctionRecord(**fn_info, action=Action.GENERATE)
                    )

                # If it's missing a test, queue it for test generation
                if not has_test:
                    work_records.append(
                        FunctionRecord(**fn_info, action=Action.TEST_GENERATE)
                    )

        # Sort so generation tasks appear first
        work_records.sort(
            key=lambda r: {"generate": 0, "test_generate": 1, "enhance": 2, "skip": 3}[
                r.action.value
            ]
        )

        return WorkPlan(
            crate_path=self.crate_path,
            crate_name=crate_name,
            records=work_records,
        )

    # ── cargo doc ────────────────────────────────────────────────

    def _ensure_docs(self):
        doc_index = self.crate_path / "target" / "doc"
        if doc_index.exists():
            return

        if self.verbose:
            print("  Generating docs with cargo doc --no-deps...")

        result = subprocess.run(
            ["cargo", "doc", "--no-deps"],
            cwd=self.crate_path,
            capture_output=True,
            text=True,
            timeout=120,
        )

        if result.returncode != 0:
            print(f"  [warn] cargo doc failed: {result.stderr[:200]}")

    def _find_doc_dir(self, crate_name: str) -> Path | None:
        doc_root = self.crate_path / "target" / "doc"
        if not doc_root.exists():
            return None

        direct = doc_root / crate_name.split("-")[0]
        if direct.exists() and (direct / "index.html").exists():
            return direct

        for d in doc_root.iterdir():
            if d.is_dir() and list(d.glob("fn.*.html")):
                return d

        return None

    # ── File scanning ────────────────────────────────────────────────

    def _scan_directory_for_usage(self, folder_name: str) -> set[str]:
        """Reads all .rs files in the target directory and returns a set of all function names called."""
        target_dir = self.crate_path / folder_name
        covered = set()

        if not target_dir.exists():
            return covered

        for rust_file in target_dir.glob("*.rs"):
            text = rust_file.read_text(encoding="utf-8", errors="ignore")
            # Extract anything that looks like a function call `my_func(`
            fn_calls = re.findall(r"\b([a-z_][a-zA-Z0-9_]*)\s*\(", text)
            covered.update(f for f in fn_calls if len(f) > 3)

        return covered

    # ── HTML parsing ────────────────────────────────────────────────

    def _scan_doc_html(self, doc_dir: Path, crate_name: str) -> list[dict]:
        records = []

        # 1. Scan standalone top-level functions
        for html_file in sorted(doc_dir.glob("fn.*.html")):
            fn_name = html_file.stem.replace("fn.", "", 1)
            content = html_file.read_text(encoding="utf-8", errors="ignore")

            records.append(
                {
                    "module_path": f"{crate_name}::{fn_name}",
                    "fn_name": fn_name,
                    "signature": self._extract_signature(content),
                    "doc_comment": self._extract_docblock(content),
                    "has_examples": len(self._extract_examples(content)) > 0,
                }
            )

        # 2. Scan struct methods
        for html_file in sorted(doc_dir.glob("struct.*.html")):
            struct_name = html_file.stem.replace("struct.", "", 1)
            content = html_file.read_text(encoding="utf-8", errors="ignore")

            sections = re.split(r'<section id="', content)
            for sec in sections:
                if not sec.startswith("method."):
                    continue

                method_name = sec[len("method.") :].split('"', 1)[0]

                records.append(
                    {
                        "module_path": f"{crate_name}::{struct_name}::{method_name}",
                        "fn_name": method_name,
                        "signature": self._extract_signature(sec),
                        "doc_comment": self._extract_docblock(sec),
                        "has_examples": len(self._extract_examples(sec)) > 0,
                    }
                )

        return records

    def _extract_signature(self, content: str) -> str:
        code_matches = re.findall(r"<code[^>]*>(.*?)</code>", content, re.DOTALL)
        h4_matches = re.findall(
            r'<h4[^>]*class="code-header"[^>]*>(.*?)</h4>', content, re.DOTALL
        )

        for m in code_matches + h4_matches:
            text = html.unescape(re.sub(r"<[^>]+>", "", m)).strip()
            text = re.sub(r"\s+", " ", text)
            if re.search(r"(?:pub\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+", text):
                return text

        return "// Signature not found"

    def _extract_docblock(self, content: str) -> str:
        match = re.search(
            r'<div[^>]*class="docblock"[^>]*>(.*?)</div>', content, re.DOTALL
        )
        if not match:
            return ""
        text = html.unescape(re.sub(r"<[^>]+>", "", match.group(1)))
        return re.sub(r"\s+", " ", text).strip()

    def _extract_examples(self, content: str) -> list[str]:
        examples = []
        blocks = re.findall(
            r'<div class="example-wrap">.*?<pre[^>]*>(.*?)</pre>', content, re.DOTALL
        )
        for block in blocks:
            text = html.unescape(re.sub(r"<[^>]+>", "", block)).strip()
            if text:
                examples.append(text)
        return examples

    def _get_crate_name(self) -> str:
        toml = self.crate_path / "Cargo.toml"
        if not toml.exists():
            return self.crate_path.name
        for line in toml.read_text().splitlines():
            line = line.strip()
            if line.startswith("name"):
                return line.split("=")[-1].strip().strip('"').strip("'")
        return self.crate_path.name
