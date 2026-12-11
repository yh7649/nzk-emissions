"""Rebuild the facility table (the stacks that point groups go to) from GPPD and OpenStreetMap.

This is how ``gcam_kaist_point_facilities.csv`` was made. It is not part of the build. Power plants
come from the Global Power Plant Database (GPPD v1.3), corrected for 2021 Korea, plus named thermal
plants in OpenStreetMap that GPPD lacks, and the power plants in ``ADDED_POWER_PLANTS`` that
neither lists. Refineries, cement kilns and integrated steelworks are listed by hand below. Each
facility gets its district (시군구), and the KEPCO coal plants named in ``CREA_PLANTS`` get the
medians of the stack parameters CREA (2021) lists for them. The script
writes a candidate under ``data/interim/spatial/``. It never touches the packaged table.
``--check`` (``make facilities-check``) fails if the candidate and the packaged table differ, which
happens when a newer OpenStreetMap extract than the one recorded in
``gcam_kaist_spatial_sources.csv`` is used, or when the curation rules below change. Copy the
candidate over the packaged table only after reviewing the diff.

Reads: GPPD (``gppd``), the OpenStreetMap extract (``osm_korea``) and the 2021 boundaries
(``admdongkor_2021``) under ``data/raw/spatial/`` (fetched by ``sources.py``),
``reference/gcam_kaist_point_facilities.csv`` for the comparison, and, if given with
``--kepco-stacks``, CREA's coal stack table (``kepco_stack_properties.csv``, kept only in the
private nzk-emissions-kepco plug-in because its license is unknown). Without it the coal stack
values are copied from the packaged table rather than rebuilt.
Writes: ``data/interim/spatial/gcam_kaist_point_facilities_candidate.csv``, reviewed and copied
by hand into ``reference/gcam_kaist_point_facilities.csv``, which ``rules.py`` reads.
Decisions: P11 (facility-list), P13 (stack-parameters), P16 (shin-seocheon-crea-stacks), P17
(boryeong-crea-stacks)
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio

from nzk_emissions.config.paths import REFERENCE_DIR, SPATIAL_INTERIM_DIR, SPATIAL_RAW_DIR
from nzk_emissions.spatial.districts import load_boundaries
from nzk_emissions.spatial.rules import FACILITIES_FILENAME, FACILITY_COLUMNS, STACK_PARAMETERS
from nzk_emissions.spatial.sources import load_sources, source_path

CANDIDATE_FILENAME = "gcam_kaist_point_facilities_candidate.csv"
# P11 (facility-list): GPPD's fuel -> this package's power facility type.
GPPD_FUELS = {
    "Coal": "power_coal",
    "Gas": "power_gas",
    "Oil": "power_oil",
    "Biomass": "power_biomass",
}
# GPPD rows that are wrong for 2021 Korea, with the reason.
GPPD_DROPPED = {
    "Bukeju": "GPPD lists coal; Jeju has no coal plant (oil units are the Jeju entry)",
    "Seocheon": "units 1-2 retired 2017; Shin-Seocheon taken from OSM instead",
    "Hwasung KDHC": "coordinates duplicate Pyeongtaek; OSM 동탄열병합 used instead",
    "Asan Baebang CHP": "coordinates fall in Asan Bay, not Baebang; OSM used instead",
    "KOMIPO Incheon": "duplicate of the Incheon entry",
    "Paju": "coordinates are the SK E&S plant; OSM 파주천연가스 and 파주열병합 used instead",
}
# GPPD fuel labels corrected to the plant's 2021 fuel.
GPPD_RETYPED = {"Yeongnam": "power_gas", "Yeongdong": "power_biomass", "Ulsan": "power_oil"}
# Sites that also burn a second fuel get a second row at the same coordinates.
GPPD_SECOND_FUEL = {"Ulsan": "power_gas", "Yeongdong": "power_oil"}

# Name patterns for OpenStreetMap power plants: power plant, power headquarters, combined heat
# and power, combined-cycle. Excluded are nuclear, hydro, pumped storage, solar, tidal, wind,
# fuel cells and staff housing, and plants not operating in 2021. Coal and oil plants are
# recognized by name, and any other plant is taken as gas unless OSM_RETYPED names its fuel.
OSM_POWER = r"발전소|발전본부|열병합|복합화력|Power Plant"
OSM_NOT_THERMAL = r"원자력|수력|양수|태양광|조력|풍력|연료전지|사택|아파트|사원"
OSM_NOT_OPERATING_2021 = r"삼척화력발전소|Anin Power Plant"
OSM_COAL = (
    r"영흥화력|삼척그린파워|당진화력|태안화력|보령화력|신보령|삼천포화력|하동화력|"
    r"북평화력|동해화력|여수화력|호남화력|신서천"
)
OSM_OIL = r"제주화력|남제주화력|내연|디젤|Diesel|울릉도발전소"
# P11 (facility-list): OpenStreetMap plants whose fuel a named source states (a company page, a
# government document, a Global Energy Monitor page or news that names the plant), with the
# source in the note. The name rule had classed them all as gas.
OSM_RETYPED = {
    "osm_way_919268952": (
        "power_coal",
        "Fuel: coal, per etnews 2019-05-29 '포천시 주연료 석탄에서 LNG로 바꿔라' "
        "https://www.etnews.com/20190529000294 (GS포천그린에너지's CHP in 장자일반산업단지, "
        "신북면, burns coal as its main fuel).",
    ),
    "osm_way_474206558": (
        "power_coal",
        "Fuel: coal, per Asia Economy 2025-09-24 'GS Banwol Combined Heat and Power Teams Up "
        "with Doosan Enerbility for Power Plant Modernization' "
        "https://view.asiae.co.kr/en/article/2025092410010709057 (coal-fired CHP in the Banwol "
        "National Industrial Complex, running for over 30 years).",
    ),
    "osm_way_891430016": (
        "power_coal",
        "Fuel: coal, per Asia Economy 2025-07-25 'GS Gumi Combined Heat and Power Kicks Off Coal "
        "Phase-Out with Hydrogen Turbine in Partnership with Doosan Enerbility' "
        "https://view.asiae.co.kr/en/article/2025072513585136702 (the existing coal-fired CHP "
        "in the Gumi industrial complex). OSM tags it oil.",
    ),
    "osm_way_1278459098": (
        "power_coal",
        "Fuel: coal, per Maeil Shinmun 2025-03-27 '환경의 가치와 기업의 투자' "
        "https://www.imaeil.com/page/view/2025031615182974069 (김천에너지서비스 in "
        "김천일반산업단지 burns 95% bituminous coal). OSM names 김천에너지서비스 as the operator.",
    ),
    "osm_way_1278459099": (
        "power_coal",
        "Fuel: coal, per Gyeongbuk Maeil 2023-09-21 '열병합발전소, LNG 보일러로 바꿔라' "
        "https://www.kbmaeil.com/article/202309210372592 (bituminous coal main boiler with small "
        "LNG boilers, 비산동 염색산업단지).",
    ),
    "osm_way_814808456": (
        "power_oil",
        "Fuel: oil, per Global Energy Monitor 'Daesan Complex power station' "
        "https://gem.wiki/Daesan_Complex_power_station (unit CC1, heavy fuel oil, operating "
        "since 1997, at the OSM way's location). Power Technology's profile calls it both "
        "oil-fired and combined-cycle gas. OSM names CGN as the operator.",
    ),
    "osm_way_1278659388": (
        "power_biomass",
        "Fuel: biomass, per Energy Economy News 2016-11-21 '친환경 바이오매스열병합발전 "
        "서대구에너지' https://m.ekn.kr/view.php?key=250777 (domestic biomass, steam and power "
        "for 26 firms in the Daegu industrial complex). OSM names 서대구에너지 as the operator.",
    ),
    "osm_way_1278652799": (
        "power_biomass",
        "Fuel: wood and other solid biomass, per Global Energy Monitor 'Hansol Homedeco Biomass "
        "power station' https://gem.wiki/Hansol_Homedeco_Biomass_power_station (two 4.1 MW "
        "units, 2015 and 2017). GEM names 한솔제지 as the owner and places the plant about 8 km "
        "north of the OSM way. OSM names 한솔홈데코 as the operator.",
    ),
}
# An OpenStreetMap power plant this close to a GPPD plant is the same plant, and is skipped.
DEDUPE_METERS = 1500.0

# Refineries, cement kilns and integrated steelworks. Coordinates are the
# representative point of the named OpenStreetMap element, or of the element
# found by a Nominatim search for the plant name. Four sites are identified by
# location and say so in the note.
NAMED_SITES = (
    ("steel_posco_pohang", "steel_integrated", "POSCO Pohang Works", 36.0159, 129.3865,
     "OSM way 'POSCO 포항제철소' (landuse=industrial)", ""),
    ("steel_posco_gwangyang", "steel_integrated", "POSCO Gwangyang Works", 34.9095, 127.7525,
     "OSM way 'POSCO 광양제철소'", ""),
    ("steel_hyundai_dangjin", "steel_integrated", "Hyundai Steel Dangjin Works", 36.9892, 126.7069,
     "OSM way '현대제철 당진공장'", ""),
    ("refinery_sk_ulsan", "refinery", "SK Energy Ulsan Complex", 35.5000, 129.3555,
     "OSM way 9049161 (unnamed, 3.4 km2 landuse=industrial)",
     "Identity inferred from location: largest industrial polygon in 울산 남구, inside the "
     "Ulsan petrochemical complex."),
    ("refinery_soil_onsan", "refinery", "S-OIL Onsan Refinery", 35.4456, 129.3421,
     "OSM way 'S-oil'", ""),
    ("refinery_gs_yeosu", "refinery", "GS Caltex Yeosu Refinery", 34.8496, 127.7100,
     "OSM node 12772166745 'GS칼텍스 여수공장' (man_made=works) via Nominatim", ""),
    ("refinery_hdo_daesan", "refinery", "HD Hyundai Oilbank Daesan", 37.0065, 126.3989,
     "OSM way '현대오일뱅크'", ""),
    ("refinery_sk_incheon", "refinery", "SK Incheon Petrochem", 37.5109, 126.6555,
     "OSM way 'SK 인천석유화학'", ""),
    ("cement_sampyo_samcheok", "cement", "Sampyo Cement Samcheok", 37.4247, 129.1743,
     "OSM way 469522659 '삼표시멘트 삼척공장'", ""),
    ("cement_sungshin_danyang", "cement", "Sungshin Cement Danyang", 37.0130, 128.3333,
     "OSM way 473398722 '성신양회 단양제1공장'", ""),
    ("cement_hanil_danyang", "cement", "Hanil Cement Danyang", 37.0257, 128.3178,
     "OSM node 4684741079 '한일시멘트 단양공장' via Nominatim", ""),
    ("cement_asia_jecheon", "cement", "Asia Cement Jecheon", 37.2058, 128.3024,
     "OSM way '아세아시멘트 제천공장'", ""),
    ("cement_ssangyong_donghae", "cement", "Ssangyong C&E Donghae", 37.4811, 129.0493,
     "OSM way 545987823 (unnamed industrial beside quarry 545987825)",
     "Identity inferred from location: the only industrial site with an adjoining limestone "
     "quarry in 동해시."),
    ("cement_ssangyong_yeongwol", "cement", "Ssangyong C&E Yeongwol", 37.2297, 128.3240,
     "OSM way 545143138 (unnamed industrial among quarries)",
     "Identity inferred from location; also receives Hanil Hyundai Yeongwol's mass, about 6 km "
     "away."),
    ("cement_halla_okgye", "cement", "Halla Cement Okgye", 37.6178, 129.0568,
     "OSM node 9295645664 bus stop '한라시멘트', 옥계면",
     "No plant polygon in OSM; the stop named after the plant fixes it to about 1 km."),
)  # fmt: skip
# P11 (facility-list): power plants that neither GPPD nor the OpenStreetMap name rule lists, added
# by hand from a named source: id, type, name, latitude, longitude, capacity (MW), where the
# location comes from, the four stack parameters (blank for the type's default), their source,
# and a note.
ADDED_POWER_PLANTS = (
    ("named_goseong_green_power", "power_coal", "Goseong Green Power", 34.9045, 128.1259, 2080,
     "OSM way 1085668265 'Goseong Green (Goseong High) power station' (landuse=industrial) via "
     "Nominatim",
     ("190", "7.5", "363.1", "22.49"),
     "CREA 2021 appendix 2 Table A2, Goseong Hi units 1-2",
     "고성하이화력, 2 x 1,040 MW, units started in 2021. Not in GPPD v1.3, and its OSM way has "
     "no name in the extract. CREA's Table A2 gives 34.902N 128.123E, 0.3 km from the OSM way."),
)  # fmt: skip
# GPPD or OpenStreetMap plant name to the CREA appendix-2 plant name in the KEPCO stack table.
# P16 (shin-seocheon-crea-stacks) links 신서천, and P17 (boryeong-crea-stacks) Boryeong and Shin
# Boryeong, whose rows the plug-in has yet to fill.
CREA_PLANTS = {
    "Boryeong (poryang)": "Boryeong",
    "Shin Boryeong power station": "Shin-Boryeong",
    "신서천발전본부": "Seocheon",
    "Dangjin": "Dangjin",
    "Donghae power station": "Donghae",
    "Hadong": "Hadong",
    "Honam": "Honam",
    "Samcheok Green power station": "Samcheok",
    "Samcheonpo": "Samcheonpo",
    "Taean": "Taean",
    "Yeongheung": "Yeongheung",
    "Yeosu": "Yeosu",
}


# P17 (boryeong-crea-stacks): the plug-in's table leaves Boryeong and Shin Boryeong unmatched, so
# their per-plant medians were transcribed by hand from CREA (2021) Table A2 (height, diameter,
# exit temperature in K, exit velocity). A plant the plug-in matches takes the plug-in's values.
CREA_TRANSCRIBED = {
    "Boryeong": ("150", "8.788", "363.1", "7.31"),
    "Shin-Boryeong": ("150", "7.5", "363.1", "16.75"),
}


def gppd_plants(archive: Path) -> pd.DataFrame:
    """Korean thermal plants from GPPD, with wrong rows dropped and fuels corrected for 2021."""
    with zipfile.ZipFile(archive) as handle:
        gppd = pd.read_csv(handle.open("global_power_plant_database.csv"), low_memory=False)
    gppd = gppd.loc[
        (gppd["country"] == "KOR")
        & gppd["primary_fuel"].isin(GPPD_FUELS)
        & ~gppd["name"].isin(GPPD_DROPPED)
    ]
    rows = []
    for r in gppd.itertuples(index=False):
        types = [GPPD_RETYPED.get(r.name, GPPD_FUELS[r.primary_fuel])]
        if r.name in GPPD_SECOND_FUEL:
            types.append(GPPD_SECOND_FUEL[r.name])
        for n, facility_type in enumerate(types):
            suffix = "" if n == 0 else f"_{facility_type.split('_')[1]}"
            rows.append(
                {
                    "facility_id": f"gppd_{r.gppd_idnr}{suffix}",
                    "facility_type": facility_type,
                    "name": r.name,
                    "latitude": round(r.latitude, 4),
                    "longitude": round(r.longitude, 4),
                    "capacity_mw": r.capacity_mw,
                    "location_source": f"GPPD v1.3 {r.gppd_idnr}",
                    "note": "Second fuel at the same site." if n else "",
                }
            )
    return pd.DataFrame(rows)


def power_type_from_name(name: str) -> str:
    """Facility type of an OpenStreetMap power plant, from its name (gas unless coal or oil)."""
    if re.search(OSM_COAL, name):
        return "power_coal"
    if re.search(OSM_OIL, name):
        return "power_oil"
    return "power_gas"


def osm_power_plants(extract: Path, gppd: pd.DataFrame) -> pd.DataFrame:
    """Named thermal plants in the OpenStreetMap extract that GPPD does not list.

    A plant's fuel comes from ``OSM_RETYPED`` if a named source gives it, else from its name.
    """
    landuse = pyogrio.read_dataframe(f"/vsizip/{extract}/gis_osm_landuse_a_free_1.shp")
    names = landuse["name"].fillna("")
    power = landuse.loc[
        (landuse["fclass"] == "industrial")
        & names.str.contains(OSM_POWER)
        & ~names.str.contains(OSM_NOT_THERMAL)
        & ~names.str.contains(OSM_NOT_OPERATING_2021)
    ]
    # EPSG:5179 is Korea's metric projection, so distances below are in meters.
    points = power.to_crs(5179).geometry.representative_point()
    known = gpd.GeoSeries(
        gpd.points_from_xy(gppd["longitude"], gppd["latitude"]), crs=4326
    ).to_crs(5179)
    rows = []
    for (_, plant), point in zip(power.iterrows(), points):
        if known.distance(point).min() < DEDUPE_METERS:
            continue
        facility_id = f"osm_way_{plant['osm_id']}"
        facility_type = power_type_from_name(plant["name"])
        note = "Fuel classed from the plant name." if facility_type == "power_gas" else ""
        facility_type, note = OSM_RETYPED.get(facility_id, (facility_type, note))
        lonlat = gpd.GeoSeries([point], crs=5179).to_crs(4326).iloc[0]
        rows.append(
            {
                "facility_id": facility_id,
                "facility_type": facility_type,
                "name": plant["name"],
                "latitude": round(lonlat.y, 4),
                "longitude": round(lonlat.x, 4),
                "capacity_mw": np.nan,
                "location_source": f"OSM way {plant['osm_id']}",
                "note": note,
            }
        )
    return pd.DataFrame(rows)


def named_sites() -> pd.DataFrame:
    """The hand-listed refineries, cement kilns and integrated steelworks as table rows."""
    return pd.DataFrame(
        [
            {
                "facility_id": fid,
                "facility_type": ftype,
                "name": name,
                "latitude": lat,
                "longitude": lon,
                "capacity_mw": np.nan,
                "location_source": source,
                "note": note,
            }
            for fid, ftype, name, lat, lon, source, note in NAMED_SITES
        ]
    )


def added_power_plants() -> pd.DataFrame:
    """The hand-added power plants as table rows, with their own stack values."""
    return pd.DataFrame(
        [
            {
                "facility_id": fid,
                "facility_type": ftype,
                "name": name,
                "latitude": lat,
                "longitude": lon,
                "capacity_mw": capacity,
                "location_source": source,
                "note": note,
            }
            for fid, ftype, name, lat, lon, capacity, source, _, _, note in ADDED_POWER_PLANTS
        ]
    )


def _added_stacks(table: pd.DataFrame) -> pd.DataFrame:
    """Fill the hand-added plants' stack values and their source (P13, stack-parameters)."""
    for fid, *_, stack, stack_source, _ in ADDED_POWER_PLANTS:
        index = table.index[table["facility_id"] == fid]
        table.loc[index, list(STACK_PARAMETERS)] = list(stack)
        table.loc[index, "stack_source"] = stack_source
    return table


def kepco_coal_stacks(path: Path) -> pd.DataFrame:
    """Per-plant medians of the matched KEPCO coal stacks (CREA 2021 appendix 2)."""
    stacks = pd.read_csv(path)
    stacks = stacks.loc[stacks["match_status"] == "matched"]
    return stacks.groupby("plant_name")[
        ["stack_height_m", "stack_diameter_m", "exit_gas_temperature_c", "exit_gas_velocity_m_s"]
    ].median()


def build_candidate(raw_dir: Path, kepco_stacks: Path | None) -> pd.DataFrame:
    """The facility table as the curation rules above make it today.

    Without ``kepco_stacks`` the coal stack values come from the packaged facility table.
    """
    sources = load_sources()
    gppd = gppd_plants(source_path(sources, "gppd", raw_dir))
    osm = osm_power_plants(source_path(sources, "osm_korea", raw_dir), gppd)
    table = pd.concat([gppd, osm, added_power_plants(), named_sites()], ignore_index=True)

    boundaries = load_boundaries(source_path(sources, "admdongkor_2021", raw_dir))
    points = gpd.GeoDataFrame(
        table, geometry=gpd.points_from_xy(table["longitude"], table["latitude"]), crs=4326
    ).to_crs(5179)
    # Coastal plants on reclaimed land can sit just outside a district polygon.
    joined = gpd.sjoin_nearest(
        points, boundaries[["province", "district", "geometry"]].to_crs(5179), max_distance=5000
    )
    joined = joined.loc[~joined.index.duplicated()]
    table["province"] = joined["province"].reindex(table.index).to_numpy()
    table["district"] = joined["district"].reindex(table.index).to_numpy()
    if table["province"].isna().any():
        missing = table.loc[table["province"].isna(), "facility_id"].tolist()
        raise ValueError(f"facilities more than 5 km from any district: {missing}")

    # P13 (stack-parameters): KEPCO coal plants get the median of the stacks CREA lists for them
    # (exit temperature converted from degrees C to K). Every other facility is left blank here
    # and takes its facility type's default when the build reads it (rules.facility_stacks).
    for column in (*STACK_PARAMETERS, "stack_source"):
        table[column] = ""
    if kepco_stacks is None:
        packaged = pd.read_csv(
            REFERENCE_DIR / FACILITIES_FILENAME, dtype=str, keep_default_na=False
        )
        packaged = packaged.set_index("facility_id")
        for index, row in table.iterrows():
            if row["facility_type"] == "power_coal" and row["facility_id"] in packaged.index:
                for column in (*STACK_PARAMETERS, "stack_source"):
                    table.loc[index, column] = packaged.at[row["facility_id"], column]
        return _finish(_added_stacks(table))
    crea = kepco_coal_stacks(kepco_stacks)
    for index, row in table.iterrows():
        plant = CREA_PLANTS.get(row["name"])
        if row["facility_type"] != "power_coal":
            continue
        if plant not in crea.index and plant in CREA_TRANSCRIBED:
            table.loc[index, list(STACK_PARAMETERS)] = list(CREA_TRANSCRIBED[plant])
            table.loc[index, "stack_source"] = _transcribed_source(plant)
            continue
        if plant not in crea.index:
            continue
        stack = crea.loc[plant]
        table.loc[index, list(STACK_PARAMETERS)] = [
            f"{stack.stack_height_m:g}",
            f"{stack.stack_diameter_m:g}",
            f"{stack.exit_gas_temperature_c + 273.15:.1f}",
            f"{stack.exit_gas_velocity_m_s:.2f}",
        ]
        table.loc[index, "stack_source"] = (
            f"CREA 2021 appendix 2 median of {plant} stacks (table in nzk-emissions-kepco)"
        )
    return _finish(_added_stacks(table))


def _transcribed_source(plant: str) -> str:
    """The stack source of a plant whose CREA medians were transcribed here (P17)."""
    return (
        f"CREA 2021 appendix 2 Table A2 median of {plant} stacks, transcribed by hand (not yet "
        "in the nzk-emissions-kepco table)"
    )


def _finish(table: pd.DataFrame) -> pd.DataFrame:
    """Format capacity, sort, and keep the packaged table's columns."""
    table["capacity_mw"] = table["capacity_mw"].map(lambda v: "" if pd.isna(v) else f"{v:g}")
    table = table.sort_values(["facility_type", "province", "district", "facility_id"])
    return table[list(FACILITY_COLUMNS)].reset_index(drop=True)


def differences(candidate: pd.DataFrame, packaged: pd.DataFrame) -> list[str]:
    """Every facility and field where the candidate and the packaged table disagree."""
    left = candidate.astype(str).set_index("facility_id")
    right = packaged.astype(str).set_index("facility_id")
    notes = [f"only in candidate: {i}" for i in sorted(set(left.index) - set(right.index))]
    notes += [f"only in packaged table: {i}" for i in sorted(set(right.index) - set(left.index))]
    for facility_id in sorted(set(left.index) & set(right.index)):
        for column in left.columns:
            a, b = left.at[facility_id, column], right.at[facility_id, column]
            if a != b:
                notes.append(f"{facility_id}.{column}: candidate {a!r} != packaged {b!r}")
    return notes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--kepco-stacks",
        type=Path,
        default=None,
        help=(
            "CREA's coal stack table from nzk-emissions-kepco; without it the coal stack values "
            "are copied from the packaged facility table"
        ),
    )
    parser.add_argument("--raw-dir", type=Path, default=SPATIAL_RAW_DIR)
    parser.add_argument("--output-dir", type=Path, default=SPATIAL_INTERIM_DIR)
    parser.add_argument("--check", action="store_true", help="fail if the packaged table differs")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    candidate = build_candidate(args.raw_dir, args.kepco_stacks)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    out = args.output_dir / CANDIDATE_FILENAME
    candidate.to_csv(out, index=False)
    packaged = pd.read_csv(REFERENCE_DIR / FACILITIES_FILENAME, dtype=str, keep_default_na=False)
    notes = differences(candidate.fillna(""), packaged)
    print(f"{len(candidate)} facilities written to {out}")
    if args.kepco_stacks is None:
        print("coal stacks copied from the packaged table, not rebuilt (no --kepco-stacks)")
    if notes:
        print("\n".join(notes[:50]))
        if args.check:
            sys.exit(f"{len(notes)} differences from the packaged {FACILITIES_FILENAME}")
    else:
        print(f"candidate matches the packaged {FACILITIES_FILENAME}")


if __name__ == "__main__":
    main()
