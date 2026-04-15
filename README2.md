# llm-bench — Rust Benchmark Generation Pipeline

Automatically generate and enhance `criterion` benchmarks for Rust crates
using a local LLM via [Ollama](https://ollama.ai).

Based on techniques from **RUG** (Georgia Tech, 2025) and **LLMDFA** (NeurIPS 2024):

- Bottom-up type context construction (RUG §IV-A)
- LLM → compile → retry loop with error feedback (RUG §V-B)
- Structured decomposed prompts to reduce hallucination (LLMDFA §3)

---

## Architecture

```mermaid
  flowchart LR;
      100_crates --> Manual_Bench_Check --> LLM_AUTO_Enhance_+_Generate_Benches --> LLM_bench_fix_feedback --> LLM_AUTO_Enhance_+_Generate_Benches;
      LLM_AUTO_Enhance_+_Generate_Benches --> Final_LLM_Benches;

```

---

## Setup

```bash
# 1. Install Ollama
curl -fsSL https://ollama.ai/install.sh | sh   # Linux/macOS
# Or download from https://ollama.ai for Windows

# 2. Pull a model (pick one)
ollama pull deepseek-coder-v2:16b    # best quality, needs ~10GB VRAM
ollama pull qwen2.5-coder:14b        # strong Rust, ~9GB VRAM
ollama pull codellama:13b            # reliable fallback, ~8GB VRAM
ollama pull codellama:7b             # fast, lower quality, ~5GB VRAM

# 3. Start Ollama (if not running as a service)
ollama serve

# 4. Clone this repo + install Python deps (none required beyond stdlib)
git clone <this_repo>
cd rug_bench
```

---

## Quickstart

### Single function

```bash
# Generate a new benchmark
python pipeline.py \
  --crate-path /path/to/my_crate \
  --target-fn "encoder::encode" \
  --model deepseek-coder-v2:16b

# Enhance an existing benchmark
python pipeline.py \
  --crate-path /path/to/my_crate \
  --target-fn "parser::parse" \
  --mode enhance

# Dry run — see what context + prompt would be sent
python pipeline.py \
  --crate-path /path/to/my_crate \
  --target-fn "compress::lz4" \
  --dry-run
```

### Batch mode (multiple crates/functions)

```bash
# Edit targets.example.json with your crates and functions
cp targets.example.json my_targets.json
# ... edit my_targets.json ...

python batch.py --config my_targets.json --model deepseek-coder-v2:16b
```

## Architecture

```
pipeline.py          ← entry point, orchestrates the flow
├── context_builder.py   ← extracts signals from crate (source, docs, README, benches)
├── ollama_client.py     ← HTTP wrapper for Ollama's /api/generate endpoint
├── prompt_templates.py  ← structured prompts for generate / enhance / fix modes
└── validator.py         ← cargo bench --no-run + smoke test loop
```

### Pipeline flow

```
Crate path + target fn
        │
        ▼
  ContextBuilder
  ├── parse Cargo.toml
  ├── extract README perf claims
  ├── find function in source (sig + body + doc comment)
  ├── resolve type context (bottom-up, like RUG)
  ├── parse rustdoc examples / complexity hints / panics
  └── find existing bench (→ enhance mode)
        │
        ▼
  PromptTemplates
  ├── generate()  — Case A: new bench from scratch
  ├── enhance()   — Case B: two-step analyze-then-add
  └── fix()       — retry: feed compiler error back
        │
        ▼
  OllamaClient.generate()
        │
        ▼
  BenchmarkValidator
  ├── compile_check() — cargo bench --no-run
  └── smoke_test()    — cargo bench -- --test
        │
        ▼
  Write to benches/<fn>_bench.rs
```

---

## How mode detection works

`--mode auto` (default):

- If `benches/` contains a file mentioning the target function → **enhance**
- Otherwise → **generate**

---

## Getting rustdoc JSON (optional but recommended)

If you have Rust nightly installed, the pipeline automatically generates
richer doc context:

```bash
rustup install nightly
# Then run pipeline normally — it detects nightly automatically
```

Without nightly, doc comments are extracted directly from source (`///` comments),
which works well for most crates.

---

## Adding to Cargo.toml manually

If you don't have `cargo` in PATH during generation, add criterion yourself:

```toml
[dev-dependencies]
criterion = { version = "0.5", features = ["html_reports"] }

[[bench]]
name = "my_bench"
harness = false
```

---

## Limitations and next steps

Current limitations:

- Type context resolution is regex-based (not full semantic analysis like RUG)
  → For complex trait hierarchies, you may need to manually add type hints to the prompt
- No fuzzing integration yet (planned: feed bench inputs to cargo-fuzz)
- No coverage measurement (planned: llvm-cov integration)

Good next steps to build on this:

1. **Integrate `syn`-based AST parsing** (via a small Rust helper binary) for
   accurate type dependency graphs — the regex approach misses some cases
2. **Add fuzzing harness transformer** (RUG §IV-B): auto-convert generated benches
   to `bolero` fuzz targets
3. **Coverage feedback loop**: run `cargo llvm-cov` after generation, re-prompt
   for uncovered branches
4. **Cache type resolutions**: same type appearing in multiple functions should
   only be resolved once (RUG's token-saving strategy, §V-D)

---

## Autonomous mode (`auto.py`)

Run across an entire crate without specifying individual functions:

```bash
# Full autonomous run — discovers, plans, confirms, then executes
python auto.py --crate-path ./my_crate

# Skip confirmation prompt
python auto.py --crate-path ./my_crate --yes

# Only generate new benches (skip enhancement of existing ones)
python auto.py --crate-path ./my_crate --only generate

# Only enhance existing thin benches
python auto.py --crate-path ./my_crate --only enhance

# Dry run — see the work plan without calling the LLM
python auto.py --crate-path ./my_crate --dry-run

# Limit to first 5 functions (good for testing)
python auto.py --crate-path ./my_crate --limit 5

# Skip specific functions
python auto.py --crate-path ./my_crate --skip-fn new --skip-fn clone
```

### How it classifies functions

`discovery.py` scans `src/` and `benches/` and assigns each public function one of:

| Action     | Condition                                                                                           |
| ---------- | --------------------------------------------------------------------------------------------------- |
| `generate` | Function appears in `src/` but no bench file mentions it                                            |
| `enhance`  | Bench exists but is thin: missing `black_box`, <3 input variants, no `BenchmarkId`, no `Throughput` |
| `skip`     | Bench looks complete — nothing to do                                                                |

Functions named `new`, `default`, `clone`, `fmt`, `from`, `into` and other trait
boilerplate are always skipped.

### Output

- New benches → `benches/<module_fn>_bench.rs`
- Enhanced benches → appended to the existing file (with dated separator comment)
- Run report → `bench_report.json` in the crate root
