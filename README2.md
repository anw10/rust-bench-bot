# llm-bench

Generate Rust benchmarks and integration tests with an LLM.

Entry point: `auto.py`

---

## What it does

- Discovers public API functions from `cargo doc` output
- Generates or enhances benchmarks
- Generates integration tests in batches
- Validates generated code with Cargo
- Optionally runs a coverage-first gate (tests first, then benches)

---

## Basic usage

```bash
python auto.py --crate-path /path/to/crate
```

This uses defaults:
- backend: `ollama`
- mode: `all`
- retries: `3`

---

## Common commands

### 1) Dry run (plan only)

```bash
python auto.py --crate-path /path/to/crate --dry-run
```

### 2) Run everything (tests + benches)

```bash
python auto.py --crate-path /path/to/crate --only all
```

### 3) Only generate integration tests

```bash
python auto.py --crate-path /path/to/crate --only test
```

### 4) Only generate missing benchmarks

```bash
python auto.py --crate-path /path/to/crate --only generate
```

### 5) Only enhance existing thin benchmarks

```bash
python auto.py --crate-path /path/to/crate --only enhance
```

### 6) Skip confirmation prompt

```bash
python auto.py --crate-path /path/to/crate --yes
```

### 7) Limit work for quick tests

```bash
python auto.py --crate-path /path/to/crate --limit 5
```

### 8) Skip specific function names

```bash
python auto.py --crate-path /path/to/crate --skip-fn new --skip-fn clone
```

---

## Backend selection

### Ollama (default)

```bash
python auto.py --crate-path /path/to/crate --llm-backend ollama --model qwen3.5:9b
```

### OpenAI

```bash
export OPENAI_API_KEY="your_key"
python auto.py --crate-path /path/to/crate --llm-backend openai --openai-model gpt-5.4-mini
```

---

## Coverage gate flags

Coverage gate runs first by default.

- test coverage is checked first
- if test coverage is low, bench coverage is checked
- test generation is triggered only when both are low

Tune thresholds:

```bash
python auto.py \
  --crate-path /path/to/crate \
  --min-test-coverage 70 \
  --min-bench-coverage 50
```

Disable gate:

```bash
python auto.py --crate-path /path/to/crate --no-coverage-gate
```

---

## Output files

- Generated benchmarks: `benches/*_bench.rs`
- Generated tests: `tests/*_test.rs`
- Failed generated tests: `generated_test_failures/*_FAILED.rs`
- Run report: `<crate>/bench_report.json` (or custom via `--report`)

---

## Full example

```bash
python auto.py \
  --crate-path benchmarks/getrandom-0.3.2 \
  --only all \
  --llm-backend openai \
  --openai-model gpt-5.4-mini \
  --yes
```
