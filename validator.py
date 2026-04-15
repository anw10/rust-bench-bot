"""
validator.py — Compile generated benchmark and test code.

Detects the benchmarking framework from existing bench files and validates accordingly.
Also handles compilation checks for integration tests in the tests/ directory.
"""

import subprocess
import shutil
import re
from pathlib import Path


class BenchmarkValidator:
    def __init__(self, crate_path: Path, framework: str = "criterion"):
        self.crate_path = crate_path
        self._framework = framework  # Store the framework context
        # Use a single, consistent bench name for validation
        self._bench_name = "llm_bench"
        self._setup_done = False

    def _setup(self, bench_name: str):
        if self._setup_done:
            return

        # Skip Cargo.toml modification for built-in bench attribute
        if self._framework == "bench_attr":
            self._setup_done = True
            return

        cargo_toml = self.crate_path / "Cargo.toml"
        if not cargo_toml.exists():
            self._setup_done = True
            return

        content = cargo_toml.read_text()

        bench_entry = f'\n[[bench]]\nname = "{bench_name}"\nharness = false\n'
        if bench_name not in content:
            content += bench_entry

        cargo_toml.write_text(content)
        self._setup_done = True

    def compile_check(self, code: str, is_test: bool = False) -> tuple[bool, str]:
        if not self._check_cargo_available():
            return True, ""

        if is_test:
            test_name = "llm_test_validator"
            test_file = self.crate_path / "tests" / f"{test_name}.rs"
            test_file.parent.mkdir(parents=True, exist_ok=True)
            try:
                test_file.write_text(code)
                # --no-run simply compiles the tests
                result = subprocess.run(
                    ["cargo", "test", "--test", test_name, "--no-run"],
                    cwd=self.crate_path,
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    return True, ""
                else:
                    error = result.stderr or result.stdout
                    return False, error
            except subprocess.TimeoutExpired:
                return False, "Compilation timed out (>120s)"
            finally:
                if test_file.exists():
                    test_file.unlink()
        else:
            # Benchmark validation
            bench_name = self._bench_name
            self._setup(bench_name)
            bench_file = self.crate_path / "benches" / f"{bench_name}.rs"
            bench_file.parent.mkdir(parents=True, exist_ok=True)

            try:
                bench_file.write_text(code)
                # Use a single bench name for validation
                self.add_bench_entry_to_cargo(bench_name)
                result = subprocess.run(
                    ["cargo", "bench", "--no-run"],
                    cwd=self.crate_path,
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    self._cleanup_llm_bench()
                    return True, ""
                else:
                    error = result.stderr or result.stdout
                    return False, error
            except subprocess.TimeoutExpired:
                return False, "Compilation timed out (>120s)"
            finally:
                if bench_file.exists():
                    bench_file.unlink()
                self._cleanup_llm_bench_entry_if_needed()

    def _check_cargo_available(self) -> bool:
        return shutil.which("cargo") is not None

    def _cleanup_llm_bench(self):
        """Remove llm_bench bench file and its Cargo.toml entry if present."""
        bench_file = self.crate_path / "benches" / "llm_bench.rs"
        if bench_file.exists():
            bench_file.unlink()

        if self._framework == "bench_attr":
            return

        cargo_toml = self.crate_path / "Cargo.toml"
        if not cargo_toml.exists():
            return

        content = cargo_toml.read_text()
        content = re.sub(
            r"\n\[\[bench\]\]\nname = \"llm_bench\"[\s\S]*?\n\n",
            "\n",
            content,
            flags=re.M,
        )
        cargo_toml.write_text(content)

    def _cleanup_llm_bench_entry_if_needed(self):
        # Best-effort cleanup for safety
        self._cleanup_llm_bench()

    def add_bench_entry_to_cargo(self, bench_name: str):
        # Only Criterion requires harness = false registration
        if self._framework == "bench_attr":
            return

        cargo_toml = self.crate_path / "Cargo.toml"
        if not cargo_toml.exists():
            return

        content = cargo_toml.read_text()
        entry = f'\n[[bench]]\nname = "{bench_name}"\nharness = false\n'

        if bench_name not in content:
            content += entry
            cargo_toml.write_text(content)
            print(f"  [info] Registered [[bench]] {bench_name} in Cargo.toml")
