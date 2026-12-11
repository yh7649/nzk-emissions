"""Where the package finds its tables and where it writes.

Two roots matter here. The reference tables ship inside the package, so installing it is
enough to run it. Every generated file goes under a workspace root the caller controls. Set
``NZK_EMISSIONS_HOME`` to put the outputs somewhere other than the current working directory.

Reads: the environment variable ``NZK_EMISSIONS_HOME``.
Writes: nothing (it only names the folders, and each step creates the ones it writes).
Decisions: none
"""

from __future__ import annotations

from importlib.resources import files
import os
from pathlib import Path

# The packaged, read-only reference tables (src/nzk_emissions/reference/), found through the
# import system, so an installed package and an editable checkout give the same folder.
REFERENCE_DIR = Path(str(files("nzk_emissions") / "reference"))


def _workspace_root() -> Path:
    """``NZK_EMISSIONS_HOME`` if set, else the folder the command is run from."""
    configured = os.environ.get("NZK_EMISSIONS_HOME")
    return Path(configured).expanduser().resolve() if configured else Path.cwd().resolve()


WORKSPACE_ROOT = _workspace_root()

# The workspace: downloads, intermediate tables, results and the model inputs. All of it is
# disposable: a run fetches or remakes every file, so none of it is kept in Git.
DATA_DIR = WORKSPACE_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
INTERIM_DIR = DATA_DIR / "interim"
RESULTS_DIR = WORKSPACE_ROOT / "results"
RESULTS_DIAGNOSTICS_DIR = RESULTS_DIR / "diagnostics"
MODEL_INPUTS_DIR = WORKSPACE_ROOT / "model_inputs"
# GCAM scenarios dropped in for the standalone build (`nzk-emissions build --scenarios`), and
# the activity folder APHIAM's reader writes from them.
SCENARIOS_DIR = WORKSPACE_ROOT / "scenarios"
SCENARIO_ACTIVITY_DIR = INTERIM_DIR / "scenario_activity"
SCENARIO_ACTIVITY_CACHE_DIR = INTERIM_DIR / "scenario_activity_cache"

# CAPSS, the Korean national inventory, as downloaded. CAPSS 2021 by district, category and fuel
# is the edition every factor is calibrated on.
CAPSS_RAW_DIR = RAW_DIR / "capss"
DEFAULT_CAPSS_PATH = CAPSS_RAW_DIR / "capss_2021_sigungu_source_fuel.xlsx"

# Spatial allocation: downloaded surrogate datasets, gridded weights, and the emissions bundle.
SPATIAL_RAW_DIR = RAW_DIR / "spatial"
SPATIAL_INTERIM_DIR = INTERIM_DIR / "spatial"
BUNDLE_DIR = MODEL_INPUTS_DIR / "emissions_bundle"
