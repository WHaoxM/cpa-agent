"""Read the existing task-specific prompts from domain-owned, UTF-8 assets."""

from hashlib import sha256
from pathlib import Path


_PROMPTS = Path(__file__).resolve().parent / "assets" / "prompts"
_NAMES = (
    "analysis-business", "analysis-output", "analysis-reading-rules",
    "model-boundary", "personal-positioning", "practice-plan", "practice-review",
)


def read_prompt(name, *, final_newline=False):
    if name not in _NAMES:
        raise ValueError("unknown career-intelligence prompt")
    value = (_PROMPTS / (name + ".md")).read_text(encoding="utf-8")
    return value if final_newline else value.removesuffix("\n")


def prompt_asset_hashes():
    # Normalize checkout line endings like Python source text to keep release
    # fingerprints stable between Windows and the pinned Linux build.
    return {name: sha256(read_prompt(name, final_newline=True).encode("utf-8")).hexdigest()
            for name in _NAMES}
