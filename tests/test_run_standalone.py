"""Run on its own, the build reads GCAM through APHIAM's reader and gets APHIAM's activity.

Everything after the import (factors, spatial allocation, bundles) reads only the imported activity
table, so an identical table means identical factors and bundles.
"""

from __future__ import annotations

from importlib import metadata
import json
from pathlib import Path
import subprocess
import sys
import tomllib
from urllib.parse import unquote, urlparse

import pytest

from nzk_emissions.config.constants import ACTIVITY_YEARS
from nzk_emissions.run import cli as run
from nzk_emissions.run.activity import ACTIVITY_FILENAME, ActivityError, import_activity

ROOT = Path(__file__).resolve().parents[1]

GCAM_XML = """\
<scenario name="KAIST_9_REF" date="2026-08-07T10:00:00">
  <model-version>ver_9.1_rgcam-v9.1</model-version>
  <world>
    <region name="South Korea">
      <demographics>
        <populationMiniCAM year="2015"><total-population unit="thous">51000</total-population></populationMiniCAM>
        <populationMiniCAM year="2021"><total-population unit="thous">51830</total-population></populationMiniCAM>
      </demographics>
      <supplysector name="elec_coal (conv pul)">
        <subsector name="coal (conv pul)">
          <technology name="coal (conv pul) (seawater)" year="2021">
            <input-energy name="regional coal">
              <demand-physical unit="EJ" vintage="2015">1.5</demand-physical>
              <demand-physical unit="EJ" vintage="2021">1.2</demand-physical>
            </input-energy>
            <output-primary name="elec_coal (conv pul)">
              <physical-output unit="EJ" vintage="2015">0.55</physical-output>
              <physical-output unit="EJ" vintage="2021">0.46</physical-output>
            </output-primary>
          </technology>
        </subsector>
      </supplysector>
    </region>
  </world>
</scenario>
"""


@pytest.fixture
def scenarios(tmp_path: Path) -> Path:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "ref.xml").write_text(GCAM_XML, encoding="utf-8")
    return folder


def test_scenarios_give_the_activity_aphiam_would_hand_over(
    scenarios: Path, tmp_path: Path
) -> None:
    gcam = pytest.importorskip("aphiam.gcam.scenarios")
    standalone = run.activity_from_scenarios(
        scenarios, output_dir=tmp_path / "standalone", cache_dir=tmp_path / "cache_a"
    )
    # What APHIAM's run does for Korea: its region config's GCAM region, asked for the same
    # years (the scenario has 2015 and 2021, and the reader lists the rest as missing).
    gcam.build_activity(
        tmp_path / "aphiam",
        scenarios_dir=scenarios,
        region="South Korea",
        years=list(ACTIVITY_YEARS),
        cache_dir=tmp_path / "cache_b",
    )
    assert (standalone / "ref.csv").read_bytes() == (tmp_path / "aphiam" / "ref.csv").read_bytes()
    manifests = [
        {
            k: v
            for k, v in json.loads((d / "manifest.json").read_text()).items()
            if k != "created_at_utc"
        }
        for d in (standalone, tmp_path / "aphiam")
    ]
    assert manifests[0] == manifests[1]
    assert manifests[0]["schema"] == "aphiam/gcam-activity/1"

    imported_a = import_activity(standalone, output_dir=tmp_path / "import_a")
    imported_b = import_activity(tmp_path / "aphiam", output_dir=tmp_path / "import_b")
    assert imported_a["rows"] == imported_b["rows"] > 0
    table_a = (tmp_path / "import_a" / ACTIVITY_FILENAME).read_bytes()
    assert table_a == (tmp_path / "import_b" / ACTIVITY_FILENAME).read_bytes()


def test_the_build_takes_exactly_one_source(tmp_path: Path) -> None:
    with pytest.raises(ActivityError, match="exactly one"):
        run.build()
    with pytest.raises(ActivityError, match="exactly one"):
        run.build(tmp_path, scenarios_dir=tmp_path)


def test_without_the_extra_scenarios_say_how_to_install_it(
    scenarios: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "aphiam.gcam.scenarios", None)
    with pytest.raises(ActivityError, match="standalone extra"):
        run.activity_from_scenarios(scenarios)


def pinned_reader() -> str:
    """The standalone extra's requirement for APHIAM, as pyproject.toml pins it."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return next(
        spec
        for spec in project["optional-dependencies"]["standalone"]
        if spec.startswith("aphiam")
    )


def installed_reader_commit() -> str | None:
    """The APHIAM commit installed here, from pip's record or the editable checkout's git."""
    direct = metadata.distribution("aphiam").read_text("direct_url.json")
    info = json.loads(direct) if direct else {}
    commit = info.get("vcs_info", {}).get("commit_id")
    if commit or not info.get("dir_info", {}).get("editable"):
        return commit
    checkout = Path(unquote(urlparse(info.get("url", "")).path))
    result = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or None


def test_the_installed_reader_is_the_pinned_one() -> None:
    """The parity test above compares this package's call with the installed reader, so it
    passes on any APHIAM. Only the pin makes a scenario give APHIAM's activity. A skip here
    fails under ``make test STRICT=1``."""
    spec = pinned_reader()
    pin = spec.rsplit("@", 1)[1]
    try:
        installed = installed_reader_commit()
    except metadata.PackageNotFoundError:
        pytest.skip(
            "APHIAM's reader (the standalone extra) is not installed; make install-standalone"
        )
    if installed is None:
        pytest.skip("cannot tell which APHIAM commit is installed (no pip or git record)")
    if installed != pin:
        pytest.skip(
            f"APHIAM {installed[:7]} is installed but the standalone extra pins {pin[:7]}, so "
            "--scenarios and the non-CO2 file build read GCAM with an unpinned reader. Fix the venv "
            "with make install-standalone in the main checkout (it reinstalls the pin), or "
            f'.venv/bin/pip install --no-deps --force-reinstall "{spec}"'
        )
