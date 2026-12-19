# orbitals-ps5-recomp — PS5OrbitalsBuilder package metadata and shared constants.
# SPDX-License-Identifier: GPL-3.0-or-later
"""PS5OrbitalsBuilder package for Orbitals PS5-Port (PPSA99201)."""

from __future__ import annotations

from pathlib import Path

__version__ = "0.2.9"
PORT_SLUG = "orbitals"
DATA_SLUG = "orbitals-ps5"
ENV_PREFIX = "ORBITALS"
TITLE_ID = "PPSA99201"
REMOTE_TITLE_ROOT = f"/data/homebrew/{TITLE_ID}"
REMOTE_DATA_ROOT = "/data/orbitals-ps5"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUILDER_ICON = PROJECT_ROOT / "builder/assets/builder-icon.png"


def bundled_pipeline_seed() -> Path | None:
    for seed in (
        PROJECT_ROOT / "ps5" / "pipeline_seed.tsv",
        PROJECT_ROOT / "third_party/upstream/tools/nxshader/pipeline_seeds/0f8ef52cf4eee37628f366a539d5d6ad.tsv",
    ):
        if seed.is_file():
            return seed
    return None


__all__ = [
    "BUILDER_ICON",
    "DATA_SLUG",
    "ENV_PREFIX",
    "PORT_SLUG",
    "PROJECT_ROOT",
    "REMOTE_DATA_ROOT",
    "REMOTE_TITLE_ROOT",
    "TITLE_ID",
    "__version__",
    "bundled_pipeline_seed",
]
