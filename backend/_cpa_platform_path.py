"""Make the canonical in-repository platform visible to backend entrypoints."""

from pathlib import Path
import sys


def ensure_platform_path() -> None:
    packages = Path(__file__).resolve().parent.parent / "packages" / "python"
    if (packages / "cpa_platform" / "__init__.py").is_file():
        location = str(packages)
        if location not in sys.path:
            sys.path.insert(0, location)
