"""Reading every CAPSS edition: pollutant columns, level-1 categories, and coverage."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CAPSS_POLLUTANTS
from nzk_emissions.factors.tables import (
    CAPSS_RULE_COLUMNS,
    EFGroupError,
)
from nzk_emissions.gcam_nonco2 import capss_editions as ce

DESCRIPTORS = [
    "시도",
    "시군구",
    "배출원대분류",
    "배출원중분류",
    "배출원소분류",
    "연료대분류",
    "연료소분류",
]


def _workbook(
    path: Path, pollutants: list[str], rows: list[list[object]], *, same_row: bool
) -> Path:
    """A workbook laid out like an edition: a unit note, the 시도 header, pollutant names."""
    width = 7 + len(pollutants)
    note = [None] * width
    note[-1] = "(단위:kg , 비산먼지 미포함)"
    if same_row:  # 1999: the pollutant names share the 시도 row
        header = [[*DESCRIPTORS, *pollutants]]
    else:  # every later edition: the names sit on the row below
        header = [
            [*DESCRIPTORS, "2010년", *[None] * (len(pollutants) - 1)],
            [None] * 7 + pollutants,
        ]
    frame = pd.DataFrame([[None] * width, note, *header, *rows])
    frame.to_excel(path, header=False, index=False)
    return path


def _rows(
    values: dict[str, float], capss_level1: str = "제조업 연소", fuel: str = "유연탄"
) -> list[object]:
    return [
        "서울특별시",
        "종로구",
        capss_level1,
        "공정로",
        "시멘트 생산",
        fuel,
        fuel,
        *values.values(),
    ]


def _rules() -> pd.DataFrame:
    return pd.DataFrame(
        [
            ("kiln", "제조업 연소", "공정로", "시멘트 생산", ".*", "kiln", "direct", ""),
            ("dust", "비산먼지", ".*", ".*", ".*", "dust", "direct", ""),
        ],
        columns=list(CAPSS_RULE_COLUMNS),
    )


def test_an_old_edition_leaves_unreported_pollutants_nan(tmp_path: Path) -> None:
    names = ["CO", "NOx", "SOx", "TSP", "PM10", "VOC", "NH3"]
    path = _workbook(
        tmp_path / "capss_2010_sigungu_source_fuel.xlsx",
        names,
        [_rows(dict.fromkeys(names, 2.0))],
        same_row=False,
    )
    frame, edition = ce.read_edition(path)
    assert edition.year == 2010 and not edition.recalculated
    assert edition.pollutants == ("CO", "NOx", "SOx", "TSP", "PM10", "VOCs", "NH3")
    assert edition.missing_pollutants == ("PM2.5", "BC")
    assert "비산먼지 미포함" in edition.scope_note
    assert frame["PM2.5"].isna().all() and frame["BC"].isna().all()
    assert frame["NOx"].tolist() == [2.0]
    mass = ce.group_mass(frame, edition, _rules()).totals()
    assert mass.loc["kiln", "NOx"] == 2.0
    # Unreported stays unreported after the mapping and the assignment.
    assert np.isnan(mass.loc["kiln", "PM2.5"]) and np.isnan(mass.loc["kiln", "BC"])


def test_the_1999_layout_with_names_on_the_header_row(tmp_path: Path) -> None:
    names = ["CO", "NOx", "SOx", "TSP", "PM10", "VOC", "NH3"]
    path = _workbook(
        tmp_path / "capss_1999_sigungu_source_fuel.xlsx",
        names,
        [_rows(dict(zip(names, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])))],
        same_row=True,
    )
    frame, edition = ce.read_edition(path)
    assert edition.year == 1999
    assert frame.loc[0, ["NOx", "VOCs", "NH3"]].tolist() == [2.0, 6.0, 7.0]


def test_a_recalculated_edition_is_labeled(tmp_path: Path) -> None:
    names = list(CAPSS_POLLUTANTS)
    path = _workbook(
        tmp_path / "capss_2017_sigungu_source_fuel_recalculated.xlsx",
        ["CO", "NOx", "SOx", "TSP", "PM10", "PM-2.5", "VOC", "NH3", "BC"],
        [_rows(dict.fromkeys(names, 1.0))],
        same_row=False,
    )
    _, edition = ce.read_edition(path)
    assert edition.recalculated and edition.pollutants == CAPSS_POLLUTANTS


def test_a_layout_without_core_columns_fails(tmp_path: Path) -> None:
    path = _workbook(
        tmp_path / "capss_2010_sigungu_source_fuel.xlsx",
        ["TSP"],
        [_rows({"TSP": 1.0})],
        same_row=False,
    )
    with pytest.raises(EFGroupError, match="layout changed"):
        ce.read_edition(path)


def _mass(rows: list[tuple[str, str, float]], pollutants: tuple[str, ...]) -> ce.GroupMass:
    by_class = pd.DataFrame(
        [
            {"group_id": g, "capss_level1": capss_level1, **dict.fromkeys(CAPSS_POLLUTANTS, kg)}
            for g, capss_level1, kg in rows
        ]
    )
    for pollutant in CAPSS_POLLUTANTS:
        if pollutant not in pollutants:
            by_class[pollutant] = np.nan
    return ce.GroupMass(by_class, pd.DataFrame(), pd.DataFrame())


def test_coverage_counts_only_source_classes_the_edition_carries() -> None:
    base_edition = _mass(
        [
            ("kiln", "제조업 연소", 90.0),
            ("mixed", "제조업 연소", 30.0),
            ("mixed", "비산먼지", 70.0),
        ],
        CAPSS_POLLUTANTS,
    )
    edition = ce.Edition(
        year=2010,
        path=Path("capss_2010_sigungu_source_fuel.xlsx"),
        recalculated=False,
        pollutants=("CO", "NOx", "SOx", "TSP", "PM10", "VOCs", "NH3"),
        capss_level1_categories=("제조업 연소",),
        scope_note="",
    )
    table = ce.coverage(base_edition, edition).set_index(["group_id", "pollutant"])
    assert table.loc[("kiln", "NOx"), "coverage"] == pytest.approx(1.0)
    assert table.loc[("kiln", "NOx"), "complete"]
    assert table.loc[("mixed", "NOx"), "coverage"] == pytest.approx(0.3)
    assert not table.loc[("mixed", "NOx"), "complete"]
    # A pollutant the edition does not report has no coverage at all.
    assert table.loc[("kiln", "PM2.5"), "coverage"] == 0.0


def test_the_packaged_editions_table_is_consistent() -> None:
    table = ce.load_editions_table()
    assert set(table["inventory_year"]) >= {2005, 2010, 2015, 2021}
    assert table["sha256"].str.fullmatch(r"[0-9a-f]{64}").all()
    assert (
        table["download_url"]
        .str.startswith("https://www.air.go.kr/file/download.do?fileId=")
        .all()
    )
    # The reviewed 2015 and 2021 files are the ones data_provenance.md records.
    by_file = table.set_index("file")["sha256"]
    assert by_file["capss_2021_sigungu_source_fuel.xlsx"].startswith("3d21c269540ca675")
    assert by_file["capss_2015_sigungu_source_fuel.xlsx"].startswith("678c03f43f99e576")


def test_only_the_2021_edition_takes_the_2022_refinery_rows(tmp_path: Path) -> None:
    # C29 (refinery-categories-capss-2022-removes), the one exception to N2: in 2021 the refinery
    # process rows come from the 2022 edition. The other calibration years do not.
    names = ["CO", "NOx", "SOx", "TSP", "PM10", "PM-2.5", "VOC", "NH3", "BC"]

    def refinery(sru_sox: float, nh3: float) -> list[list[object]]:
        place = ["울산광역시", "남구", "생산공정", "석유제품산업"]
        return [
            [*place, "석유제품가공-유황회수시설", "-", "", 0, 0, sru_sox, *[0] * 6],
            [*place, "석유제품가공", "-", "", 0, 0, 6.0, 0, 0, 0, nh3, nh3, 0],
        ]

    for year, sox, nh3 in ((2015, 40.0, 20.0), (2021, 49.0, 22.0), (2022, 1.0, 0.1)):
        _workbook(
            tmp_path / f"capss_{year}_sigungu_source_fuel.xlsx",
            names,
            refinery(sox, nh3),
            same_row=False,
        )
    frame, edition = ce.read_edition(tmp_path / "capss_2021_sigungu_source_fuel.xlsx")
    spliced = ce.splice_base_edition(frame, edition)
    assert spliced["SOx"].sum() == pytest.approx(1.0 + 6.0)
    assert spliced["NH3"].sum() == pytest.approx(0.1)
    assert spliced["VOCs"].sum() == pytest.approx(0.1)
    assert len(spliced) == len(frame)
    frame, edition = ce.read_edition(tmp_path / "capss_2015_sigungu_source_fuel.xlsx")
    assert ce.splice_base_edition(frame, edition) is frame
    (tmp_path / "capss_2022_sigungu_source_fuel.xlsx").unlink()
    frame, edition = ce.read_edition(tmp_path / "capss_2021_sigungu_source_fuel.xlsx")
    with pytest.raises(FileNotFoundError, match="make inputs"):
        ce.splice_base_edition(frame, edition)
