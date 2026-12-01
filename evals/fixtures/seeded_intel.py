"""Builds a deterministic frozen Gold/Silver/Public Graph snapshot DB for reproducible Suite B trials."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
INTEL_ROOT = REPO_ROOT / "domains" / "intel-pipeline"
INTEL_PYTHON = INTEL_ROOT / ".venv" / "bin" / "python"

_SEED_SCRIPT = r"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType
from pipelines.job_intel_pipeline import JobIntelPipeline
from pipelines.project_radar_pipeline import ProjectRadarPipeline
from pipelines.runtime import IntelRuntime

data_dir = Path(sys.argv[1])
rt = IntelRuntime(IntelConfig(data_dir=data_dir))
now = datetime.now(timezone.utc)

JobIntelPipeline(rt).process_documents([
    RawDocument(
        source_type=SourceType.TENCENT_CAREERS,
        source_name="tencent_careers",
        url="https://careers.tencent.com/eval/1",
        title="AI Agent 大模型应用工程师",
        raw_text="北京 35k-55k 熟练掌握 Python, FastAPI, LLM, RAG, AI Agent, Redis",
        raw_payload={"company": "腾讯", "location": "北京"},
        published_at=now - timedelta(days=2),
    ),
    RawDocument(
        source_type=SourceType.TENCENT_CAREERS,
        source_name="tencent_careers",
        url="https://careers.tencent.com/eval/2",
        title="大模型后端开发工程师",
        raw_text="北京 20k-30k 要求 Python, LLM, Docker, FastAPI, RAG",
        raw_payload={"company": "某AI科技", "location": "北京"},
        published_at=now - timedelta(days=5),
    ),
])

ProjectRadarPipeline(rt).process_documents([
    RawDocument(
        source_type=SourceType.GITHUB_PROJECT,
        source_name="github_projects",
        url="https://github.com/example/langgraph-agent-starter",
        title="example/langgraph-agent-starter",
        raw_text="Beginner tutorial for Python AI Agent with LangGraph and FastAPI",
        raw_payload={
            "full_name": "example/langgraph-agent-starter",
            "description": "Beginner tutorial for Python AI Agent with LangGraph and FastAPI",
            "language": "Python",
            "stars": 1800,
            "topics": ["agent", "langgraph", "fastapi"],
        },
        published_at=now - timedelta(days=3),
    )
])
"""


def build_seeded_intel_snapshot(target_dir: Path) -> Path:
    """Create a deterministic, frozen intel-pipeline SQLite DB inside `target_dir`."""
    target_dir.mkdir(parents=True, exist_ok=True)
    py_exe = str(INTEL_PYTHON) if INTEL_PYTHON.exists() else sys.executable
    subprocess.run(
        [py_exe, "-c", _SEED_SCRIPT, str(target_dir)],
        cwd=str(INTEL_ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    return target_dir
