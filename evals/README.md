# `evals/` — CPA-Agent Three-Layer Evaluation Suite

Independent evaluation domain implementing the architecture in [`docs/architecture/evals-architecture.md`](../docs/architecture/evals-architecture.md).

## Quickstart

```bash
cd evals
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 1. List suites & cases
.venv/bin/cpa-eval list

# 2. Run Suite A (agent-cloud OS + L2 memory/Wiki) & Suite B (career + mounted intel-pipeline MCP)
.venv/bin/cpa-eval run --suite all --k 2

# 3. Run via native UK AISI Inspect AI & open trace viewer
.venv/bin/inspect eval runners/inspect_tasks.py@cpa_suite_b_career_rubric --model mockllm/model
.venv/bin/inspect view
```

## Live Model + Heterogeneous Judge Mode

Copy [`.env.example`](.env.example) to `.env` and fill:
- `EVAL_TARGET_BASE_URL` / `EVAL_TARGET_API_KEY` / `EVAL_TARGET_MODEL`
- `EVAL_JUDGE_BASE_URL` / `EVAL_JUDGE_API_KEY` / `EVAL_JUDGE_MODEL` (enforced to differ from `EVAL_TARGET_MODEL`)
- Optional `LANGFUSE_*` for online trace flywheel.
