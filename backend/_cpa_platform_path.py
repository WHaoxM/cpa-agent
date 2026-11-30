"""Make canonical repository packages visible to backend entrypoints."""

from pathlib import Path
import sys


def ensure_platform_path() -> None:
    repo = Path(__file__).resolve().parent.parent
    for root, package in (
        (repo / "packages" / "python", "cpa_platform"),
        (repo / "domains" / "cpa-core", "cpa_core"),
    ):
        if (root / package / "__init__.py").is_file():
            location = str(root)
            if location not in sys.path:
                sys.path.insert(0, location)
