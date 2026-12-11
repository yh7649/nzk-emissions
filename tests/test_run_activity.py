from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from nzk_emissions.run.activity import (
    ACTIVITY_COLUMNS,
    ACTIVITY_FILENAME,
    ACTIVITY_SCHEMA,
    ActivityError,
    import_activity,
    load_activity_table,
)


def _folder(tmp_path: Path, labels: tuple[str, ...], **manifest: object) -> Path:
    folder = tmp_path / "activity"
    folder.mkdir()
    for label in labels:
        pd.DataFrame(
            [
                [label, "supplysector", "elec_gas (CC)", "gas (CC)", "gas (CC)"]
                + ["input", "wholesale gas", "EJ", 2021, 1.0],
                [label, "demographics", "population", "population", "population"]
                + ["output", "population", "thous", 2021, 51830.0],
            ],
            columns=ACTIVITY_COLUMNS,
        ).to_csv(folder / f"{label}.csv", index=False)
    body = {
        "schema": ACTIVITY_SCHEMA,
        "producer": {"package": "aphiam", "commit": "a" * 40},
        "gcam_region": "South Korea",
        "years": [2021],
        "scenarios": [
            {"label": label, "table": f"{label}.csv", "rows": 2, "source_sha256": {}}
            for label in labels
        ],
    } | manifest
    (folder / "manifest.json").write_text(json.dumps(body))
    return folder


def test_import_joins_the_scenarios_and_keeps_provenance(tmp_path: Path) -> None:
    out = tmp_path / "workspace"
    metadata = import_activity(_folder(tmp_path, ("ref", "nz")), out)
    activity = load_activity_table(out / ACTIVITY_FILENAME)
    assert sorted(activity["scenario"].unique()) == ["nz", "ref"]
    assert metadata["producer"]["commit"] == "a" * 40
    assert [s["label"] for s in metadata["scenarios"]] == ["ref", "nz"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema": "something/else/1"}, "schema"),
        ({"gcam_region": "China"}, "South Korea"),
        ({"scenarios": []}, "no scenarios"),
    ],
)
def test_import_rejects_folders_it_cannot_use(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    with pytest.raises(ActivityError, match=message):
        import_activity(_folder(tmp_path, ("ref",), **change), tmp_path / "out")


def test_import_rejects_a_table_holding_another_scenario(tmp_path: Path) -> None:
    folder = _folder(tmp_path, ("ref",))
    table = pd.read_csv(folder / "ref.csv")
    table.assign(scenario="nz").to_csv(folder / "ref.csv", index=False)
    with pytest.raises(ActivityError, match="not only 'ref'"):
        import_activity(folder, tmp_path / "out")


def test_missing_table_names_the_command_that_makes_it(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="make activity ACTIVITY="):
        load_activity_table(tmp_path / "absent.csv")
