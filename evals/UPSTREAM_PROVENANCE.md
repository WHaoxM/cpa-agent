# Upstream Provenance & Industry Methodology (`evals/`)

Per repository open-source-first policy (`AGENTS.md`), `evals/` reuses mature open-source evaluation infrastructure and implements verified big-tech evaluation methodologies instead of inventing ad-hoc scoring scripts.

| Component | Upstream Reference | License / Publication | Adaptation Boundary in `evals/` |
|---|---|---|---|
| **Offline Agent Eval Harness** | `UKGovernmentBEIS/inspect_ai` (`Task`, `Sample`, `Solver`, `Scorer`, `inspect eval`) | MIT | Reused directly in `runners/inspect_tasks.py` for standardized trial execution, logging, and viewer support |
| **Agent Eval Structure & Reliability** | Anthropic Engineering — *Demystifying evals for AI agents* (Jan 2026) & τ-bench (`pass@k`, `pass^k`) | Engineering Guide / Paper | Implemented in `graders/metrics.py` (`pass@k`, `pass^k`), `graders/code_graders.py` (outcome-first + transcript hard constraints), and capability vs regression separation |
| **Rubric Scoring with Negative Penalties** | OpenAI — *HealthBench / MentalHealthBench* (2025–2026) | Paper / Open Benchmark | Exact normalized rubric formula `s_i = sum(p_c * met) / sum(p_c > 0)` with `[-10, +10]` criteria and strict heterogeneous Judge (`EVAL_JUDGE_MODEL != EVAL_TARGET_MODEL`) in `graders/rubric_grader.py` |
| **Personal Agent Memory Benchmarks** | `LongMemEval` / `LongMemEval-V2` / `LoCoMo` / `DolphinBench` | Academic Benchmarks | Adapted into `datasets/l2_memory_wiki.yaml` and `graders/memory_graders.py` testing cross-session knowledge updates, conflict overwrite, and memory-driven tool arguments |
| **Online Trace Flywheel (Optional)** | `langfuse/langfuse` (OpenTelemetry trace ingestion & dataset curation) | MIT | Optional hook configured via `LANGFUSE_*` placeholders; defaults to local JSON transcript reports when unconfigured |
