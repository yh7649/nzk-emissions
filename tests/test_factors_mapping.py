"""The grouping rules send GCAM-KAIST technologies and CAPSS rows to the right groups."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CAPSS_2021_SPLICES, CAPSS_POLLUTANTS
from nzk_emissions.config.paths import CAPSS_RAW_DIR, DEFAULT_CAPSS_PATH
from nzk_emissions.factors.expected import (
    groups_missing_from_expected,
    load_expected,
)
from nzk_emissions.factors.mapping import (
    CAPSS_DESCRIPTORS,
    _read_capss,
    assign_capss,
    capss_group_mass,
    expand_gcam_rules,
    load_capss,
    map_capss,
    read_gcam_emissions,
    splice_capss,
)
from nzk_emissions.factors.tables import (
    GCAM_RULE_COLUMNS,
    EFGroupError,
    load_ef_tables,
)

TECHNOLOGY_COLUMNS = ["sector_type", "sector", "subsector", "technology"]


def _technologies(*rows: tuple[str, str, str]) -> pd.DataFrame:
    return pd.DataFrame([("supplysector", *row) for row in rows], columns=TECHNOLOGY_COLUMNS)


def test_packaged_gcam_rules_send_representative_paths_to_expected_groups() -> None:
    rules = load_ef_tables().gcam_rules
    technologies = _technologies(
        ("resid heating modern_d7", "gas", "gas"),
        ("Rice", "Rice_Korea", "Rice_Korea_RFD_lo"),
        ("trn_pass_road_LDV_4W", "Car", "BEV"),
        ("trn_pass_road_LDV_4W", "Car", "Liquids"),
        ("elec_coal (conv pul)", "coal (conv pul)", "coal (conv pul) (seawater)"),
        ("electricity", "coal", "coal (conv pul)"),
        ("process heat cement", "coal", "coal"),
        ("process heat cement", "hydrogen", "hydrogen"),
        ("cement", "cement", "cement CCS"),
        ("H2 central production", "electricity", "electrolysis"),
        ("water_td_irr_Korea_W", "Korea", "Korea"),
        ("urban processes", "fire_exting", "fire_exting"),
    )
    technology_map, unmatched = expand_gcam_rules(technologies, rules)
    assert unmatched.empty
    got = {
        (row.sector, row.technology, row.process): (row.group_id, row.role)
        for row in technology_map.itertuples(index=False)
    }
    assert got[("resid heating modern_d7", "gas", "combustion")] == ("bld_resid_gas", "activity")
    assert got[("Rice", "Rice_Korea_RFD_lo", "fertilizer")] == ("agr_fertilizer", "activity")
    assert got[("Rice", "Rice_Korea_RFD_lo", "residue_burning")] == ("agr_burn_rice", "activity")
    assert got[("trn_pass_road_LDV_4W", "BEV", "exhaust")] == ("none_on_site", "none")
    assert got[("trn_pass_road_LDV_4W", "BEV", "nonexhaust")] == ("trn_nonexhaust_ldv", "activity")
    assert got[("trn_pass_road_LDV_4W", "Liquids", "fuel_retail")] == (
        "ene_fuel_retail",
        "activity",
    )
    assert got[("elec_coal (conv pul)", "coal (conv pul) (seawater)", "combustion")] == (
        "pwr_coal",
        "activity",
    )
    assert got[("electricity", "coal (conv pul)", "combustion")] == ("pwr_coal", "booked")
    assert got[("process heat cement", "coal", "combustion")] == ("ind_cement_kiln", "activity")
    assert got[("process heat cement", "hydrogen", "combustion")] == (
        "ind_cement_kiln",
        "activity",
    )
    assert got[("cement", "cement CCS", "process")] == ("ind_cement_process", "activity")
    assert got[("H2 central production", "electrolysis", "none")] == ("none_on_site", "none")
    assert got[("water_td_irr_Korea_W", "Korea", "none")] == ("market_transfer", "none")
    assert got[("urban processes", "fire_exting", "none")] == ("excluded_fgas", "none")


def test_packaged_gcam_rules_book_district_heat_and_its_buyers() -> None:
    """G14 (district-heat-boilers-booked) and G15 (district-heat-buyers-no-on-site-emissions).

    The four heat-only boilers are booked to the groups that hold CAPSS's district-heating plants,
    biomass to waste incineration. A technology that only buys district heat has no on-site
    emissions. A CNG medium truck joins the road natural-gas group with CNG buses (G12
    (one-group-for-cng-buses-and-trucks)).
    """
    buyers = [
        ("other industrial energy use", "district heat", "district heat"),
        ("process heat paper", "heat", "heat"),
        ("process heat food processing", "heat", "heat"),
        ("chemical energy use", "heat", "heat"),
        ("alumina", "heat", "heat"),
        ("mining energy use", "stationary", "heat"),
        ("comm heating", "district heat", "district heat"),
        ("comm others", "district heat", "district heat"),
        ("resid heating modern_d1", "district heat", "district heat"),
        ("resid others modern_d10", "district heat", "district heat"),
    ]
    boilers = [
        ("district heat", fuel, fuel) for fuel in ("biomass", "coal", "gas", "refined liquids")
    ]
    truck = [("trn_freight_road", "Medium truck", "NG")]
    technology_map, unmatched = expand_gcam_rules(
        _technologies(*boilers, *buyers, *truck), load_ef_tables().gcam_rules
    )
    assert unmatched.empty
    got = {
        (row.sector, row.subsector, row.process): (row.group_id, row.role)
        for row in technology_map.itertuples(index=False)
    }
    assert got[("district heat", "biomass", "combustion")] == ("wst_incineration", "booked")
    assert got[("district heat", "coal", "combustion")] == ("pwr_coal", "booked")
    assert got[("district heat", "gas", "combustion")] == ("pwr_gas", "booked")
    assert got[("district heat", "refined liquids", "combustion")] == ("pwr_oil", "booked")
    for sector, subsector, _ in buyers:
        assert got[(sector, subsector, "none")] == ("none_on_site", "none")
    assert got[("trn_freight_road", "Medium truck", "exhaust")] == ("trn_road_ng", "activity")
    assert got[("trn_freight_road", "Medium truck", "nonexhaust")] == (
        "trn_nonexhaust_truck",
        "activity",
    )


def test_packaged_capss_rules_send_examples_to_expected_groups() -> None:
    rules = load_ef_tables().capss_rules
    rows = pd.DataFrame(
        [
            ("제조업 연소", "공정로", "시멘트 생산", "유연탄"),
            ("생산공정", "기타 제조업", "시멘트(탄소제거공정)", "-"),
            ("제조업 연소", "연소시설", "1,2,3종(보일러)", "기타"),
            ("도로이동오염원", "승합차", "소형", "경유"),
            ("도로이동오염원", "버스", "시내버스", "CNG"),
            ("에너지산업 연소", "지역난방시설", "가스터빈", "LNG"),
            ("생물성 연소", "농업잔재물 소각", "두류", "-"),
            ("농업", "분뇨관리", "기타 가금류", "-"),
        ],
        columns=["capss_level1", "capss_level2", "capss_level3", "capss_fuel"],
    )
    for pollutant in CAPSS_POLLUTANTS:
        rows[pollutant] = 1.0
    mapped, unmatched = map_capss(rows, rules)
    assert unmatched.empty
    got = dict(zip(zip(mapped["capss_level2"], mapped["capss_level3"]), mapped["group_id"]))
    assert got == {
        ("공정로", "시멘트 생산"): "ind_cement_kiln",
        ("기타 제조업", "시멘트(탄소제거공정)"): "ind_cement_process",
        (
            "연소시설",
            "1,2,3종(보일러)",
        ): "ind_comb_coal|ind_comb_gas|ind_comb_oil|ind_comb_biomass",
        ("승합차", "소형"): "trn_bus_liquids",
        ("버스", "시내버스"): "trn_road_ng",
        ("지역난방시설", "가스터빈"): "pwr_gas",
        ("농업잔재물 소각", "두류"): "agr_burn_pulses",
        ("분뇨관리", "기타 가금류"): "agr_poultry",
    }


def _rules(*rows: tuple[str, ...]) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=list(GCAM_RULE_COLUMNS))


def test_first_rule_per_process_wins_and_none_cannot_mix() -> None:
    rules = _rules(
        ("a", "road", ".*", "BEV", "exhaust", "none_on_site", "none", "", "", ""),
        ("b", "road", ".*", ".*", "exhaust", "car", "activity", "input", "fuel", ""),
        ("c", "road", ".*", ".*", "nonexhaust", "dust", "activity", "output", "road", ""),
    )
    technology_map, unmatched = expand_gcam_rules(_technologies(("road", "Car", "BEV")), rules)
    assert unmatched.empty
    assert dict(zip(technology_map["process"], technology_map["rule_id"])) == {
        "exhaust": "a",
        "nonexhaust": "c",
    }

    clash = _rules(
        ("a", "road", ".*", ".*", "none", "none_on_site", "none", "", "", ""),
        ("b", "road", ".*", ".*", "exhaust", "car", "activity", "input", "fuel", ""),
    )
    with pytest.raises(EFGroupError, match="no-emissions rule and an emitting rule"):
        expand_gcam_rules(_technologies(("road", "Car", "Liquids")), clash)


def test_prorata_rows_follow_same_category_fuel_shares() -> None:
    mapped = pd.DataFrame(
        [
            ("제조업 연소", "연소시설", "보일러", "유연탄", "r1", "coal", "direct"),
            ("제조업 연소", "연소시설", "보일러", "LNG", "r2", "gas", "direct"),
            ("제조업 연소", "연소시설", "보일러", "기타", "r3", "coal|gas", "prorata"),
        ],
        columns=[
            "capss_level1",
            "capss_level2",
            "capss_level3",
            "capss_fuel",
            "rule_id",
            "group_id",
            "assignment",
        ],
    )
    for pollutant in CAPSS_POLLUTANTS:
        mapped[pollutant] = 0.0
    mapped["NOx"] = [30.0, 10.0, 8.0]
    mapped["SOx"] = [0.0, 0.0, 5.0]  # no fuel carries SOx directly anywhere in capss_level1

    assigned, leftover = assign_capss(mapped)
    by_group = assigned.groupby("group_id")["NOx"].sum()
    assert by_group["coal"] == pytest.approx(36.0)
    assert by_group["gas"] == pytest.approx(12.0)
    assert leftover.to_dict("records") == [
        {
            "capss_level1": "제조업 연소",
            "capss_level2": "연소시설",
            "capss_level3": "보일러",
            "capss_fuel": "기타",
            "pollutant": "SOx",
            "kg": 5.0,
        }
    ]


CAPSS_ROW = ["서울특별시", "종로구", "비산업 연소", "주거용시설", "기타", "LNG", "LNG"]


def test_an_extract_with_the_old_column_names_asks_for_a_new_one(tmp_path: Path) -> None:
    old = tmp_path / "old.csv"
    old.write_text("scenario,year,native_pollutant,native_emissions\nref,2021,NOx,1.0\n")
    with pytest.raises(ValueError, match="make gcam-emissions"):
        read_gcam_emissions(old)
    new = tmp_path / "new.csv"
    new.write_text("scenario,year,gcam_pollutant,gcam_emissions\nref,2021,NOx,1.0\n")
    assert list(read_gcam_emissions(new)["gcam_pollutant"]) == ["NOx"]


def test_load_capss_reads_workbook_and_csv_layouts(tmp_path: Path) -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0]
    workbook = pd.DataFrame(
        [
            ["2021년 행정구역 배출량", *[None] * 15],
            [
                "시도",
                "시군구",
                "배출원대분류",
                "배출원중분류",
                "배출원소분류",
                "연료대분류",
                "연료소분류",
                "2021년 배출량 (kg/yr)",
                *[None] * 8,
            ],
            [*[None] * 7, "CO", "NOx", "SOx", "TSP", "PM-10", "PM-2.5", "VOC", "NH3", "BC"],
            [*CAPSS_ROW, *values],
        ]
    )
    xlsx = tmp_path / "capss.xlsx"
    workbook.to_excel(xlsx, header=False, index=False)
    csv = tmp_path / "capss.csv"
    pd.DataFrame(
        [[*CAPSS_ROW, *[f"{v:,.0f}" for v in values]]],
        columns=[
            "시도",
            "시군구",
            "배출원대분류",
            "배출원중분류",
            "배출원소분류",
            "연료대분류",
            "연료소분류",
            "일산화탄소(CO)",
            "질소산화물(NOx)",
            "황산화물(SOx)",
            "총 부유입자(TSP)",
            "미세먼지(PM-10)",
            "초미세먼지(PM-2_5)",
            "휘발성유기화합물(VOC)",
            "암모니아(NH3)",
            "블랙카본(BC)",
        ],
    ).to_csv(csv, index=False, encoding="utf-8-sig")

    for path in (xlsx, csv):
        frame = load_capss(path)
        assert len(frame) == 1
        assert frame.loc[0, "capss_level2"] == "주거용시설"
        assert frame.loc[0, "PM2.5"] == pytest.approx(6.0)
        assert frame.loc[0, "BC"] == pytest.approx(9.0)

    bad = workbook.copy()
    bad.iloc[2, 12] = "OC"
    bad.to_excel(xlsx, header=False, index=False)
    with pytest.raises(EFGroupError, match="layout changed"):
        load_capss(xlsx)


def test_packaged_ship_classes_split_between_the_two_ship_groups() -> None:
    # C23 (fishing-and-leisure-boats-on-domestic-fuel): fishing and leisure boats follow domestic marine fuel only.
    tables = load_ef_tables()
    rows = pd.DataFrame(
        [("비도로이동오염원", "선박", capss_level3, fuel) for capss_level3, fuel in
         (("어선", "경유"), ("레저", "휘발유"), ("화물", "중유 등"), ("여객", "B-C유"),
          ("해상 선박운송", "-"))],
        columns=["capss_level1", "capss_level2", "capss_level3", "capss_fuel"],
    )  # fmt: skip
    for pollutant in CAPSS_POLLUTANTS:
        rows[pollutant] = 1.0
    mapped, unmatched = map_capss(rows, tables.capss_rules)
    assert unmatched.empty
    assert dict(zip(mapped["capss_level3"], mapped["group_id"])) == {
        "어선": "trn_shipping_fishing_leisure",
        "레저": "trn_shipping_fishing_leisure",
        "화물": "trn_shipping",
        "여객": "trn_shipping",
        "해상 선박운송": "trn_shipping",
    }
    technologies = _technologies(
        ("trn_freight", "Domestic Ship", "Liquids"),
        ("trn_freight", "Domestic Ship", "Hybrid Liquids"),
        ("trn_shipping_intl", "International Ship", "Hybrid Liquids"),
    )
    technology_map, unmatched = expand_gcam_rules(technologies, tables.gcam_rules)
    assert unmatched.empty
    groups = technology_map.groupby("subsector")["group_id"].agg(lambda g: sorted(set(g)))
    assert groups["Domestic Ship"] == ["trn_shipping", "trn_shipping_fishing_leisure"]
    assert groups["International Ship"] == ["trn_shipping"]
    # The expected factor table lists both ship groups since C23's split was copied in.
    assert groups_missing_from_expected(load_expected(), tables.groups) == []


def test_capss_group_mass_reports_the_mass_no_group_takes() -> None:
    zero = dict.fromkeys(CAPSS_POLLUTANTS, 0.0)
    category = {"province": "도", "district": "가군", "capss_fuel_detail": "-"}
    capss = pd.DataFrame(
        [
            {
                **category,
                "capss_level1": "생산공정",
                "capss_level2": "석유제품산업",
                "capss_level3": "석유제품가공",
                "capss_fuel": "-",
                **zero,
                "NOx": 5.0,
            },
            {
                **category,
                "capss_level1": "없는 부문",
                "capss_level2": "-",
                "capss_level3": "-",
                "capss_fuel": "-",
                **zero,
                "NOx": 2.0,
            },
        ]
    )
    mass, unassigned = capss_group_mass(capss, load_ef_tables().capss_rules)
    assert mass.set_index("group_id").at["ene_refining", "NOx"] == 5.0
    assert unassigned[["capss_level1", "pollutant", "kg", "reason"]].values.tolist() == [
        ["없는 부문", "NOx", 2.0, "no_rule"]
    ]


# ------------------------------------------------------------------ C29, the 2021 refinery splice

REFINERY = ("생산공정", "석유제품산업")


def _capss_rows(
    *rows: tuple[str, str, dict[str, float]], missing: tuple[str, ...] = ()
) -> pd.DataFrame:
    """CAPSS rows of (district, level 3, {pollutant: kg}), NaN in the ``missing`` pollutants."""
    records = []
    for district, level3, values in rows:
        record = dict(
            zip(CAPSS_DESCRIPTORS, ("울산광역시", district, *REFINERY, level3, "-", "")),
        )
        for pollutant in CAPSS_POLLUTANTS:
            record[pollutant] = np.nan if pollutant in missing else values.get(pollutant, 0.0)
        records.append(record)
    return pd.DataFrame(records, columns=[*CAPSS_DESCRIPTORS, *CAPSS_POLLUTANTS])


def test_splice_replaces_the_refinery_process_category_district_by_district() -> None:
    sru, processing, storage = "석유제품가공-유황회수시설", "석유제품가공", "석유제품 저장 및 취급"
    old = _capss_rows(
        ("남구", sru, {"SOx": 100.0, "CO": 7.0}),
        ("울주군", sru, {"SOx": 50.0}),
        ("남구", processing, {"NH3": 20.0, "VOCs": 20.0, "SOx": 6.0}),
        ("남구", storage, {"VOCs": 30.0}),
    )
    combustion = old.iloc[[0]].assign(capss_level1="에너지산업 연소", capss_level2="석유정제시설")
    old = pd.concat([old, combustion], ignore_index=True)
    later = _capss_rows(
        ("남구", sru, {"SOx": 1.0, "CO": 99.0}),
        ("서산시", sru, {"SOx": 2.0}),
        ("남구", processing, {"NH3": 0.5, "VOCs": 0.0, "SOx": 12.0}),
        ("남구", storage, {"VOCs": 14.0}),
    )
    spliced = splice_capss(old, later)
    refinery = spliced.loc[spliced["capss_level1"] == REFINERY[0]]
    by = refinery.groupby(["district", "capss_level3"])[list(CAPSS_POLLUTANTS)].sum()
    # Every pollutant of every row in the category comes from the later edition.
    assert by.loc[("남구", sru), "SOx"] == 1.0
    assert by.loc[("남구", sru), "CO"] == 99.0
    assert ("울주군", sru) not in by.index
    assert by.loc[("서산시", sru), "SOx"] == 2.0
    assert by.loc[("남구", processing), "NH3"] == 0.5
    assert by.loc[("남구", processing), "SOx"] == 12.0
    assert by.loc[("남구", storage), "VOCs"] == 14.0
    # A row outside the category stays as published.
    other = spliced.loc[spliced["capss_level1"] == "에너지산업 연소"]
    assert other["SOx"].tolist() == [100.0] and other["CO"].tolist() == [7.0]
    assert list(spliced.columns) == list(old.columns)


def test_splice_keeps_an_unreported_pollutant_unreported() -> None:
    sru = "석유제품가공-유황회수시설"
    old = _capss_rows(("남구", sru, {"SOx": 100.0}), missing=("NH3", "BC"))
    later = _capss_rows(("남구", sru, {"SOx": 1.0}), ("남구", "석유제품가공", {"NH3": 3.0}))
    spliced = splice_capss(old, later)
    assert spliced["SOx"].sum() == 1.0
    assert spliced["NH3"].isna().all() and spliced["BC"].isna().all()
    assert (spliced["CO"] == 0.0).all()
    elsewhere = later.assign(capss_level2="화학제품산업")
    with pytest.raises(EFGroupError, match="no 생산공정 / 석유제품산업 rows"):
        splice_capss(old, elsewhere)


def test_load_capss_splices_the_2021_edition_from_2022_in_the_same_folder(tmp_path: Path) -> None:
    sru, processing = "석유제품가공-유황회수시설", "석유제품가공"
    for year, sox, nh3 in ((2021, "48,940", "22,183"), (2022, "910", "144")):
        rows = [
            ["울산광역시", "남구", *REFINERY, sru, "-", "", "0", "0", sox, *["0"] * 6],
            [
                "울산광역시",
                "남구",
                *REFINERY,
                processing,
                "-",
                "",
                "0",
                "0",
                "6",
                *["0"] * 4,
                nh3,
                "0",
            ],
        ]
        pd.DataFrame(rows, columns=[*CAPSS_DESCRIPTORS, *CAPSS_POLLUTANTS]).rename(
            columns={"PM2.5": "PM25", "VOCs": "VOC"}
        ).to_csv(tmp_path / f"capss_{year}_sigungu_source_fuel.csv", index=False)
    spliced = load_capss(tmp_path / "capss_2021_sigungu_source_fuel.csv")
    assert spliced["SOx"].sum() == 916.0  # 2022's sulfur recovery and processing
    assert spliced["NH3"].sum() == 144.0
    assert _read_capss(tmp_path / "capss_2021_sigungu_source_fuel.csv")["SOx"].sum() == 48946.0
    # Only the 2021 edition is spliced.
    assert load_capss(tmp_path / "capss_2022_sigungu_source_fuel.csv")["SOx"].sum() == 916.0
    (tmp_path / "capss_2022_sigungu_source_fuel.csv").unlink()
    with pytest.raises(FileNotFoundError, match="make inputs"):
        load_capss(tmp_path / "capss_2021_sigungu_source_fuel.csv")


LATER_CAPSS = CAPSS_RAW_DIR / "capss_2022_sigungu_source_fuel.xlsx"


@pytest.mark.skipif(
    not (DEFAULT_CAPSS_PATH.exists() and LATER_CAPSS.exists()),
    reason="needs CAPSS 2021 and 2022 in NZK_EMISSIONS_HOME (make inputs)",
)
def test_capss_2021_carries_the_2022_refinery_rows() -> None:
    spliced, later = load_capss(), _read_capss(LATER_CAPSS)
    published = _read_capss(DEFAULT_CAPSS_PATH)
    levels = ["capss_level1", "capss_level2"]
    pollutants = list(CAPSS_POLLUTANTS)

    def category_rows(frame: pd.DataFrame, category: tuple[str, str]) -> pd.DataFrame:
        rows = frame.loc[(frame[levels] == list(category)).all(axis=1)]
        return rows.groupby(["district", "capss_level3"])[pollutants].sum()

    outside = pd.Series(True, index=published.index)
    for category in CAPSS_2021_SPLICES:
        pd.testing.assert_frame_equal(
            category_rows(spliced, category), category_rows(later, category)
        )
        outside &= ~(published[levels] == list(category)).all(axis=1)
    # Every other category is CAPSS 2021 as published.
    rest = spliced.loc[~spliced[levels].apply(tuple, axis=1).isin(CAPSS_2021_SPLICES)]
    pd.testing.assert_series_equal(
        rest[pollutants].sum(), published.loc[outside, pollutants].sum(), rtol=1e-12
    )
    assert spliced["SOx"].sum() == pytest.approx(
        published["SOx"].sum() - (48.94e6 + 6.43e6) + (0.91e6 + 12.30e6), rel=1e-3
    )
