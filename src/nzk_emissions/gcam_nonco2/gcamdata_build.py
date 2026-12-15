"""Reads South Korea's calibration-year activity and GCAM-KAIST's own emissions from a gcamdata build.

GCAM-KAIST's data system (gcamdata) builds every input GCAM loads. Its driver writes each table
it makes as a CSV to ``outputs/`` (``write_outputs = TRUE``) and the XML files GCAM loads to
``xml/``. This module reads two things from them: the 2005, 2010, 2015 and 2021 activity of
every Korean technology, and GCAM-KAIST's own Korean emissions (G). The build then needs no
solved GCAM run for the calibration years. The XML files can still take the years after 2021
from a solved run, which gcamdata does not compute. The gcamdata tables never do (N28).

Each activity row also gets its recipe, which says how gcamdata's R reads the same value again from
the level-2 tables the model reads. A recipe is a sum of terms, each a product of lookups, and a
lookup sums one column over the rows of one table that match a filter. An activity that is 0
because a row is missing gets a term 0 recipe naming the rows that would hold it. Rows read in a
way no recipe records (cooling water, the feed sectors of ``an_input.xml``) have none.

Activity by kind. Every table is filtered to South Korea and the calibration years, and a table
that repeats its rows by socioeconomic scenario to ``sce == "CORE"``.

- Power. Each cooling node's output (``L2233.StubTechProd_elec_cool``) and its fuel input, which
  is the output over the node's efficiency. The ``electricity`` pass-through
  (``L2233.StubTechProd_elecPassthru``, its input named in ``L2233.GlobalTechEff_elecPassthru``)
  and hydro (``L2233.StubTechFixOut_hydro``).
- Fuel inputs of industry, buildings, off-road, aluminum and the district-heat boilers, from the
  ``StubTechCalInput`` tables in ``CALIBRATED_INPUTS``.
- Transport (``L254``). Fuel input, and output = input x load factor / coefficient.
- Industry outputs (``OUTPUTS``). Each input is the output times the regional coefficient, or
  else the global one. Refining and gas processing work the same way, with
  ``L222.GlobalTechCoef_en``.
- Livestock output. Crop, forest and pasture output (``L2012``), and crop N fertilizer
  (``L2062`` coefficient x production). A missing coefficient is 0, because gcamdata drops zeros.
- Unmanaged land area (``L2231`` through ``L212.ItemName``), on the Hardwood leaf as GCAM's XML.
- Population (``L101``). Urban and industrial processes, each technology's share of its
  sector's demand (``L231``). Resource production (``L210.RsrcCalProd``).

Five of these tables are not in ``outputs/`` (``L2233.StubTechEff_elec_cool``,
``L222.StubTechProd_refining``, ``L222.StubTechCoef_refining``, ``L222.StubTechProd_gasproc``,
``L202.StubTechProd_an``). They are read from the same build's ``electricity_water.xml``,
``en_transformation.xml`` and ``an_input.xml``.

G comes from the energy technologies' emissions before K111 (``L111.nonghg_tg_R_en_S_F_Yh``, with
SO2 named ``SO2_2`` and iron and steel moved to its technology), ``L232.nonco2_prc``, ``L211``,
``L2112`` and the split ``L212`` tables. Resource production (coal, crude oil and natural gas)
is the exception: its G is the factor gcamdata writes (``L201.nonghg_res``) x the calibrated
production, not L111's mass. gcamdata's L112 replaces a resource factor above its threshold
with the median factor of the top producers, and the XML files carry that factor. Several of
these stop before 2021 (crop residue burning after 2005, forest fires after 2005, grass fires
after 2015). GCAM carries each one's last mass forward by its driver, and so does this module.
It takes that year's mass over its driver, times the later year's driver (crop production, or
land area).
BC_AWB and OC_AWB after the last year of ``L2112.AWBEmissions`` are ``L2112.AWB_BCOC_EmissCoeff``
x crop production. The deforestation tables are not carried. A G value counts as present only
when it is above 0.

Reads: a gcamdata build's ``outputs/`` folder (``--gcamdata-out``, the tables named above) and the
gcam-kaist9 checkout that built it (``--gcam-kaist``), for the same build's
``input/gcamdata/xml/`` files and the checkout's commit (git). With ``--activity`` or
``--scenarios``, also the solved run's activity after 2021 (an APHIAM activity folder).
Writes: ``data/interim/gcam_nonco2_gcamdata/``, read by ``cli.py``. It holds an APHIAM activity
folder (``manifest.json`` and one ``<label>.csv`` per scenario, the manifest recording the
gcam-kaist9 commit, each file's SHA-256, the tables the calibration-year activity came from
(``activity_tables``, for gcamdata's drift check), the number of data rows in K111's list of
CAPSS keys (``capss_key_rows``, 0 in a build made with ``gcam.KOREA_NONCO2_CAPSS = "none"``),
whether the checkout's commit has the CAPSS layer (``capss_layer``), how many K111 tables the
build wrote (``k111_tables``, 0 from a commit without the layer) and the solved run's
scenarios), ``activity_recipes.csv`` (each activity row's recipe) and
``gcam_kaist_nonco2_emissions_detail.csv`` (G, in the columns of the ``make gcam-emissions``
extract).
Decisions: N24 (drift-check-against-gcamdata), since the tables are computed from gcamdata's own
output tables with its commit recorded, and N28 (gcamdata-tables-calibration-years-only).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import BASE_YEAR, CALIBRATION_YEARS, GCAM_REGION, KG_PER_TG
from nzk_emissions.config.paths import INTERIM_DIR
from nzk_emissions.gcam_nonco2.gcam_db.nonco2_by_sector import DETAIL_COLUMNS, POLLUTANT_ALIASES
from nzk_emissions.gcam_nonco2.gcam_emission_objects import SPECIES, NonCO2FilesError
from nzk_emissions.run import provenance
from nzk_emissions.run.activity import ACTIVITY_COLUMNS, ACTIVITY_SCHEMA, read_activity_folder
from nzk_emissions.spatial.sources import sha256

# Where the activity folder and G read from a gcamdata build go.
GCAMDATA_INPUTS_DIR = INTERIM_DIR / "gcam_nonco2_gcamdata"
GCAM_EMISSIONS_FILENAME = "gcam_kaist_nonco2_emissions_detail.csv"
# Where a gcamdata build in a gcam-kaist9 checkout writes its XML files (gcamdata's XML_DIR).
XML_SUBDIR = Path("input") / "gcamdata" / "xml"
# South Korea's GCAM_region_ID, used by the level-1 tables (gcamdata common/GCAM_region_names.csv).
KOREA_REGION_ID = 28
# The socioeconomic scenario whose rows the transport tables calibrate on.
CORE = "CORE"

# Fuel inputs that gcamdata calibrates directly, in EJ.
CALIBRATED_INPUTS = (
    "L232.StubTechCalInput_indenergy",
    "L232.StubTechCalInput_indfeed",
    "L2325.StubTechCalInput_chemical",
    "L2321.StubTechCalInput_cement_heat",
    "L2327.StubTechCalInput_paper_heat",
    "L2328.StubTechCalInput_food_heat",
    "L2324.StubTechCalInput_Off_road",
    "L244.StubTechCalInput_bld",
    "L224.StubTechCalInput_heat",
    "L2326.StubTechCalInput_aluminum",
)
# Outputs: table -> (unit, regional coefficient table, global coefficient table). Each input is
# the output times the regional coefficient, or else the global one.
OUTPUTS = {
    "L2323.StubTechProd_iron_steel": ("Mt", None, "L2323.GlobalTechCoef_iron_steel"),
    "L2321.StubTechProd_cement": (
        "Mt",
        "L2321.StubTechCoef_cement",
        "L2321.GlobalTechCoef_cement",
    ),
    "L2327.StubTechProd_paper": ("Mt", "L2327.StubTechCoef_paper", "L2327.GlobalTechCoef_paper"),
    "L2328.StubTechProd_food": ("Pcal", "L2328.StubTechCoef_food", "L2328.GlobalTechCoef_food"),
    "L2324.StubTechProd_Off_road": ("EJ", "L2324.StubTechCoef_Off_road", None),
    "L2325.StubTechProd_chemical": ("EJ", "L2325.StubTechCoef_chemical", None),
    "L232.StubTechProd_industry": ("EJ", "L232.StubTechCoef_industry", None),
    "L2322.StubTechProd_FertProd": (
        "Mt NH3",
        "L2322.StubTechCoef_Fert",
        "L2322.GlobalTechCoef_Fert",
    ),
    "L2322.StubTechProd_NtoAg": ("Mt N", None, None),
    "L271.StubTechProd_desal": ("km^3", None, "L271.GlobalTechCoef_desal"),
}
# Inputs measured in mass or water volume rather than EJ.
MASS_INPUTS = ("limestone", "scrap", "iron ore")
# G tables keyed by supplysector, subsector and stub.technology, by AgSupplySector,
# AgSupplySubsector and AgProductionTechnology, and by unmanaged land technology.
G_ENERGY_LIKE = ("L232.nonco2_prc", "L211.AnEmissions", "L211.AnNH3Emissions")
G_AGRICULTURE = ("L2112.AGREmissions", "L2112.AWBEmissions")
# The resource production factors (Tg per EJ) gcamdata writes into the XML files, after L112
# replaces outliers. G is this factor x L210.RsrcCalProd, as GCAM computes it.
G_RESOURCE_FACTORS = "L201.nonghg_res"
G_LAND = (
    "L212.FORESTEmissions_FF_noprot",
    "L212.FORESTEmissions_FF_prot",
    "L212.FORESTEmissions_D_noprot",
    "L212.FORESTEmissions_D_prot",
    "L212.GRASSEmissions_noprot",
    "L212.GRASSEmissions_prot",
)
# G tables GCAM carries forward after their last year, and the driver it carries them by.
CARRIED = {
    "L2112.AWBEmissions": "production",
    "L212.FORESTEmissions_FF_noprot": "land",
    "L212.FORESTEmissions_FF_prot": "land",
    "L212.GRASSEmissions_noprot": "land",
    "L212.GRASSEmissions_prot": "land",
}
# Crop residue burning BC and OC after the AWB table's last year: a coefficient per crop output.
AWB_CARBON = ("BC_AWB", "OC_AWB")
AWB_CARBON_COEFFICIENTS = "L2112.AWB_BCOC_EmissCoeff"
KEY = ["sector", "subsector", "technology", "year"]
# The livestock sectors, whose output is L202.StubTechProd_an (gcamdata's
# aglu/A_an_supplysector.csv). an_input.xml also holds the feed sectors' StubTechProd tables.
ANIMAL_SECTORS = ("Beef", "Dairy", "Pork", "Poultry", "SheepGoat")
# What a gcamdata build made with gcam.KOREA_NONCO2_CAPSS = "none" leaves empty: K111's list of
# the Korean keys it replaced with CAPSS values.
CAPSS_KEYS = "K111.nonghg_capss_keys.csv"
# Where write_gcamdata_inputs puts each activity row's recipe.
RECIPES_FILENAME = "activity_recipes.csv"
RECIPE_COLUMNS = [
    "sector",
    "subsector",
    "technology",
    "flow",
    "flow_name",
    "year",
    "term",
    "factor",
    "op",
    "source_table",
    "source_column",
    "source_filter",
]


@dataclass(frozen=True)
class Lookup:
    """One factor of an activity's recipe: the sum of ``column`` over the rows of gcamdata table
    ``table`` whose columns equal ``where``. ``op`` is ``*`` or ``/``, or ``none`` on an activity
    that is 0 by structure, where ``where`` names the rows that would hold it."""

    table: str
    column: str
    where: tuple[tuple[str, str], ...]
    op: str = "*"


# A recipe is a sum of terms, each the product of its lookups. An activity that is 0 by structure
# is one term of one ``none`` lookup, and NO_TABLE is the one for an activity no table holds.
Recipe = tuple[tuple[Lookup, ...], ...]
NO_TABLE: Recipe = ((Lookup("", "", (), "none"),),)


def zero(lookup: Lookup) -> Recipe:
    """The recipe of an activity that is 0 because ``lookup`` has no row or no usable value."""
    return ((Lookup(lookup.table, lookup.column, lookup.where, "none"),),)


def _cell(value: object) -> str:
    """A filter value as gcamdata's R compares it (a whole number without its decimals)."""
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)) and float(value).is_integer():
        return str(int(value))
    return str(value)


def _escape(text: str) -> str:
    return re.sub(r"([\\;=])", r"\\\1", text)


def filter_text(where: tuple[tuple[str, str], ...]) -> str:
    """``column=value`` pairs joined by ``;``, with ``\\``, ``;`` and ``=`` in a name escaped by a
    backslash."""
    return ";".join(f"{_escape(column)}={_escape(value)}" for column, value in where)


def _lookups(table: str, column: str, where: dict[str, object], op: str = "*") -> list[Lookup]:
    """One lookup per row: ``where`` maps each filter column to a Series (one value per row) or
    to one value for every row."""
    series = [v for v in where.values() if isinstance(v, pd.Series)]
    rows = len(series[0])
    values = {k: list(v) if isinstance(v, pd.Series) else [v] * rows for k, v in where.items()}
    return [
        Lookup(table, column, tuple((k, _cell(values[k][i])) for k in where), op)
        for i in range(rows)
    ]


def _stub(frame: pd.DataFrame, names: tuple[str, str, str, str] = KEY) -> dict[str, object]:
    """The filter of a StubTech table's row: South Korea, the frame's sector, subsector,
    technology and year (``names``: their columns in ``frame``)."""
    sector, subsector, technology, year = names
    return {
        "region": GCAM_REGION,
        "supplysector": frame[sector],
        "subsector": frame[subsector],
        "stub.technology": frame[technology],
        "year": frame[year],
    }


STUB_NAMES = ("supplysector", "subsector", "stub.technology", "year")


class GcamdataBuild:
    """One gcamdata build: its output tables and XML files, each read once and recorded."""

    def __init__(self, out_dir: Path, xml_dir: Path, years: tuple[int, ...] = CALIBRATION_YEARS):
        for folder, what in ((out_dir, "output tables"), (xml_dir, "XML files")):
            if not Path(folder).is_dir():
                raise NonCO2FilesError(
                    f"{folder} is not a folder of a gcamdata build's {what}: run gcamdata's "
                    "driver with write_outputs = TRUE and write_xml = TRUE"
                )
        self.out_dir, self.xml_dir, self.years = Path(out_dir), Path(xml_dir), tuple(years)
        self.files: dict[str, Path] = {}
        # The gcamdata tables read so far, by name, in the order first read (an XML file stands
        # for the tables it holds).
        self.tables_read: list[str] = []
        self._tables: dict[str, pd.DataFrame] = {}

    def _note(self, *names: str) -> None:
        self.tables_read += [n for n in names if n not in self.tables_read]

    def table(self, name: str) -> pd.DataFrame:
        """One output table, whole (every region and year)."""
        if name not in self._tables:
            path = self.out_dir / f"{name}.csv"
            if not path.is_file():
                raise NonCO2FilesError(f"the gcamdata build has no {name} ({path})")
            self.files[path.name] = path
            self._tables[name] = pd.read_csv(path, comment="#")
        self._note(name)
        return self._tables[name]

    def korea(self, name: str) -> pd.DataFrame:
        """One output table's South Korea rows in the calibration years (``CORE`` only)."""
        frame = self.table(name)
        frame = frame.loc[(frame["region"] == GCAM_REGION) & frame["year"].isin(self.years)]
        if "sce" in frame.columns:
            frame = frame.loc[frame["sce"] == CORE]
        return frame.copy()

    def xml_periods(
        self, name: str, stands_for: tuple[str, ...], sectors: tuple[str, ...] = ()
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """South Korea's stub technologies in one XML file: each period's calibrated output, and
        each input's coefficient or efficiency (blank where the file sets neither).

        ``stands_for`` names the gcamdata tables, missing from ``outputs/``, that the file is read
        in place of."""
        path = self.xml_dir / name
        if not path.is_file():
            raise NonCO2FilesError(f"the gcamdata build has no {name} ({path})")
        self.files[name] = path
        self._note(*stands_for)
        periods, inputs = [], []
        for region in ET.parse(path).getroot().iter("region"):
            if region.get("name") != GCAM_REGION:
                continue
            for sector in region:
                if sector.get("name") is None or (sectors and sector.get("name") not in sectors):
                    continue
                for subsector in sector.findall("subsector"):
                    for technology in subsector.findall("stub-technology"):
                        names = (sector.get("name"), subsector.get("name"), technology.get("name"))
                        for period in technology.findall("period"):
                            year = int(period.get("year"))
                            if year not in self.years:
                                continue
                            output = period.findtext("CalDataOutput/calOutputValue")
                            periods.append((*names, year, _number(output)))
                            for item in period.findall("minicam-energy-input"):
                                inputs.append(
                                    (
                                        *names,
                                        year,
                                        item.get("name"),
                                        _number(item.findtext("coefficient")),
                                        _number(item.findtext("efficiency")),
                                    )
                                )
        return (
            pd.DataFrame(periods, columns=[*KEY, "output"]),
            pd.DataFrame(inputs, columns=[*KEY, "input", "coefficient", "efficiency"]),
        )


def _number(text: str | None) -> float:
    return np.nan if text is None else float(text)


def _flows(  # noqa: PLR0913
    sector_type: str | pd.Series,
    sector: pd.Series,
    subsector: pd.Series,
    technology: pd.Series,
    flow: str,
    flow_name: str | pd.Series,
    unit: str | pd.Series,
    year: pd.Series,
    value: pd.Series,
    recipe: list[Recipe | None] | None = None,
) -> pd.DataFrame:
    """Activity rows in the APHIAM activity table's columns (without scenario), with each row's
    recipe: how gcamdata's R reads the same value again (None where no recipe is recorded)."""
    frame = pd.DataFrame(
        {
            "sector_type": sector_type,
            "sector": sector,
            "subsector": subsector,
            "technology": technology,
            "flow": flow,
            "flow_name": flow_name,
            "unit": unit,
            "year": year.astype(int),
            "value": value.astype(float),
        }
    )
    frame["recipe"] = pd.Series(
        list(recipe) if recipe is not None else [None] * len(frame),
        index=frame.index,
        dtype=object,
    )
    return frame


def _one(values: pd.Series, what: str) -> float:
    """The single value a table holds for one year. Anything else stops the read."""
    if len(values) != 1:
        raise NonCO2FilesError(f"expected one value of {what}, found {len(values)}")
    return float(values.iloc[0])


def _power(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Cooling nodes (output and fuel input), the electricity pass-through and hydro."""
    cool = build.korea("L2233.StubTechProd_elec_cool")
    # PV and wind have no cooling options: their rows here repeat the pass-through's below.
    cool = cool.loc[cool["supplysector"] != "electricity"]
    produced = _lookups("L2233.StubTechProd_elec_cool", "calOutputValue", _stub(cool, STUB_NAMES))
    frames = [
        _flows(
            "pass-through-sector",
            cool["supplysector"],
            cool["subsector"],
            cool["stub.technology"],
            "output",
            cool["supplysector"],
            "EJ",
            cool["year"],
            cool["calOutputValue"],
            [((p,),) for p in produced],
        )
    ]
    # L2233.StubTechEff_elec_cool is not in outputs/: the efficiencies come from the XML.
    _, inputs = build.xml_periods("electricity_water.xml", ("L2233.StubTechEff_elec_cool",))
    fuel = cool.rename(columns={"supplysector": "sector", "stub.technology": "technology"}).merge(
        inputs, on=KEY
    )
    fuel = fuel.loc[fuel["efficiency"].notna() | fuel["coefficient"].notna()]
    output = fuel["calOutputValue"]
    by_efficiency = (output / fuel["efficiency"]).where(output != 0, 0.0)
    # One term per cooling node: its output over its efficiency. An input set by a coefficient
    # (cooling water) has no recipe.
    produced = _lookups("L2233.StubTechProd_elec_cool", "calOutputValue", _stub(fuel))
    efficiency = _lookups(
        "L2233.StubTechEff_elec_cool",
        "efficiency",
        {**_stub(fuel), "minicam.energy.input": fuel["input"]},
        op="/",
    )
    recipes = [
        None if np.isnan(e) else ((p, d),) if e != 0 else zero(p)
        for p, d, e in zip(produced, efficiency, fuel["efficiency"])
    ]
    frames.append(
        _flows(
            "pass-through-sector",
            fuel["sector"],
            fuel["subsector"],
            fuel["technology"],
            "input",
            fuel["input"],
            "EJ",
            fuel["year"],
            by_efficiency.where(fuel["efficiency"].notna(), output * fuel["coefficient"]),
            recipes,
        )
    )
    # The electricity pass-through has efficiency 1: its input equals its output.
    passthrough = build.korea("L2233.StubTechProd_elecPassthru")
    efficiency = build.table("L2233.GlobalTechEff_elecPassthru").drop_duplicates(
        ["sector.name", "subsector.name", "technology", "year"]
    )
    passthrough = passthrough.merge(
        efficiency.rename(
            columns={
                "sector.name": "supplysector",
                "subsector.name": "subsector",
                "technology": "stub.technology",
            }
        )[["supplysector", "subsector", "stub.technology", "year", "minicam.energy.input"]],
        on=["supplysector", "subsector", "stub.technology", "year"],
        how="left",
    )
    named = passthrough.loc[passthrough["minicam.energy.input"].notna()]
    hydro = build.korea("L2233.StubTechFixOut_hydro")
    for frame, flow, flow_name, value, table in (
        (
            passthrough,
            "output",
            "electricity",
            "calOutputValue",
            "L2233.StubTechProd_elecPassthru",
        ),
        (
            named,
            "input",
            named["minicam.energy.input"],
            "calOutputValue",
            "L2233.StubTechProd_elecPassthru",
        ),
        (hydro, "output", "electricity", "fixedOutput", "L2233.StubTechFixOut_hydro"),
    ):
        if frame.empty:
            continue
        found = _lookups(table, value, _stub(frame, STUB_NAMES))
        frames.append(
            _flows(
                "supplysector",
                frame["supplysector"],
                frame["subsector"],
                frame["stub.technology"],
                flow,
                flow_name,
                "EJ",
                frame["year"],
                frame[value],
                [((f,),) for f in found],
            )
        )
    return frames


def _calibrated_inputs(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Fuel inputs gcamdata calibrates directly, in EJ."""
    frames = []
    for name in CALIBRATED_INPUTS:
        table = build.korea(name)
        if table.empty:
            continue
        found = _lookups(
            name,
            "calibrated.value",
            {**_stub(table, STUB_NAMES), "minicam.energy.input": table["minicam.energy.input"]},
        )
        frames.append(
            _flows(
                "supplysector",
                table["supplysector"],
                table["subsector"],
                table["stub.technology"],
                "input",
                table["minicam.energy.input"],
                "EJ",
                table["year"],
                table["calibrated.value"],
                [((f,),) for f in found],
            )
        )
    return frames


def _transport_where(frame: pd.DataFrame, *, named_input: bool) -> dict[str, object]:
    """The filter of a transport table's row: its technology and year in South Korea's CORE rows,
    and its input where the table has one."""
    where: dict[str, object] = {
        "region": GCAM_REGION,
        "supplysector": frame["supplysector"],
        "tranSubsector": frame["tranSubsector"],
        "stub.technology": frame["stub.technology"],
        "year": frame["year"],
    }
    if named_input:
        where["minicam.energy.input"] = frame["minicam.energy.input"]
    if "sce" in frame.columns:
        where["sce"] = CORE
    return where


def _transport(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Transport fuel input and output, where output = input x load factor / coefficient."""
    keys = ["region", "supplysector", "tranSubsector", "stub.technology", "year", "sce"]
    inputs = build.korea("L254.StubTranTechCalInput")
    coefficient = build.korea("L254.StubTranTechCoef")
    load = build.korea("L254.StubTranTechLoadFactor")
    joined = inputs.merge(
        coefficient[[*keys, "minicam.energy.input", "coefficient"]],
        on=[*keys, "minicam.energy.input"],
        how="left",
    ).merge(load[[*keys, "loadFactor"]], on=keys, how="left")
    fuel = joined["calibrated.value"]
    # gcamdata leaves x/0 as Inf. A positive input with no coefficient or load factor has no
    # output to compute, so the read stops rather than making one up.
    unusable = (
        joined["coefficient"].isna() | joined["coefficient"].eq(0) | joined["loadFactor"].isna()
    )
    broken = (fuel > 0) & unusable
    if broken.any():
        raise NonCO2FilesError(
            "transport technologies with calibrated input but no coefficient or load factor:\n"
            + joined.loc[broken, keys[1:5]].to_string(index=False)
        )
    output = (fuel * joined["loadFactor"] / joined["coefficient"]).where(fuel > 0, 0.0)
    freight = joined["supplysector"].str.contains("freight|shipping")
    fed = _lookups(
        "L254.StubTranTechCalInput",
        "calibrated.value",
        _transport_where(joined, named_input=True),
    )
    loaded = _lookups(
        "L254.StubTranTechLoadFactor", "loadFactor", _transport_where(joined, named_input=False)
    )
    per = _lookups(
        "L254.StubTranTechCoef",
        "coefficient",
        _transport_where(joined, named_input=True),
        op="/",
    )
    # An output with no usable coefficient or load factor is 0 only while its input is 0.
    driven = [
        zero(f) if bad else ((f, lf, c),) for f, lf, c, bad in zip(fed, loaded, per, unusable)
    ]
    frames = [
        _flows(
            "supplysector",
            joined["supplysector"],
            joined["tranSubsector"],
            joined["stub.technology"],
            "input",
            joined["minicam.energy.input"],
            "EJ",
            joined["year"],
            fuel,
            [((f,),) for f in fed],
        ),
        _flows(
            "supplysector",
            joined["supplysector"],
            joined["tranSubsector"],
            joined["stub.technology"],
            "output",
            joined["supplysector"],
            freight.map({True: "billion ton-km", False: "billion pass-km"}),
            joined["year"],
            output,
            driven,
        ),
    ]
    passthru = build.korea("L254.StubTechCalInput_passthru")
    nonmotor = build.korea("L254.StubTechProd_nonmotor")
    for frame, flow, flow_name, unit, value, table, named_input in (
        (
            passthru,
            "input",
            passthru["minicam.energy.input"],
            "EJ",
            "calibrated.value",
            "L254.StubTechCalInput_passthru",
            True,
        ),
        (
            nonmotor,
            "output",
            nonmotor["supplysector"],
            "billion pass-km",
            "calOutputValue",
            "L254.StubTechProd_nonmotor",
            False,
        ),
    ):
        if frame.empty:
            continue
        found = _lookups(table, value, _transport_where(frame, named_input=named_input))
        frames.append(
            _flows(
                "supplysector",
                frame["supplysector"],
                frame["tranSubsector"],
                frame["stub.technology"],
                flow,
                flow_name,
                unit,
                frame["year"],
                frame[value],
                [((f,),) for f in found],
            )
        )
    return frames


def _input_unit(name: str) -> str:
    if name == "seawater" or name.startswith("water_td"):
        return "km^3"
    return "Mt" if name in MASS_INPUTS else "EJ"


def _coefficient_lookup(row: object) -> Lookup | None:
    """The coefficient a row of ``_outputs_and_inputs`` took, from the table it came from (None
    where that table is not recorded)."""
    table = row.coefficient_table
    if not isinstance(table, str) or not table:
        return None
    if row.coefficient_kind == "global":
        where = (
            ("sector.name", row.sector),
            ("subsector.name", row.subsector),
            ("technology", row.technology),
        )
    else:
        where = (
            ("region", GCAM_REGION),
            ("supplysector", row.sector),
            ("subsector", row.subsector),
            ("stub.technology", row.technology),
        )
    where += (("year", _cell(row.year)), ("minicam.energy.input", row.input))
    return Lookup(table, "coefficient", where)


def _outputs_and_inputs(
    outputs: pd.DataFrame, unit: str, coefficients: pd.DataFrame
) -> list[pd.DataFrame]:
    """Output rows, and one input row per coefficient: output x coefficient.

    ``outputs`` has ``KEY``, ``output`` and ``output_table`` (the StubTechProd table it is read
    from). ``coefficients`` has ``KEY``, ``input``, ``coefficient``, ``coefficient_table`` and
    ``coefficient_kind`` (global or regional), the regional ones after the global ones, so the
    regional one wins.
    """
    coefficients = coefficients.drop_duplicates([*KEY, "input"], keep="last")
    inputs = outputs.merge(coefficients, on=KEY)

    def produced(frame: pd.DataFrame) -> list[Lookup]:
        found = _lookups("", "calOutputValue", _stub(frame))
        return [Lookup(t, f.column, f.where) for t, f in zip(frame["output_table"], found)]

    taken = [_coefficient_lookup(row) for row in inputs.itertuples(index=False)]
    return [
        _flows(
            "supplysector",
            outputs["sector"],
            outputs["subsector"],
            outputs["technology"],
            "output",
            outputs["sector"],
            unit,
            outputs["year"],
            outputs["output"],
            [((p,),) for p in produced(outputs)],
        ),
        _flows(
            "supplysector",
            inputs["sector"],
            inputs["subsector"],
            inputs["technology"],
            "input",
            inputs["input"],
            inputs["input"].map(_input_unit),
            inputs["year"],
            inputs["output"] * inputs["coefficient"],
            [None if c is None else ((p, c),) for p, c in zip(produced(inputs), taken)],
        ),
    ]


STUB = {
    "supplysector": "sector",
    "stub.technology": "technology",
    "minicam.energy.input": "input",
    "calOutputValue": "output",
}
GLOBAL = {
    "sector.name": "sector",
    "subsector.name": "subsector",
    "minicam.energy.input": "input",
}


def _industry_outputs(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Industry, fertilizer and desalination outputs, and their inputs by coefficient."""
    frames = []
    columns = [*KEY, "input", "coefficient"]
    for name, (unit, regional, global_) in OUTPUTS.items():
        outputs = build.korea(name).rename(columns=STUB)[[*KEY, "output"]]
        outputs["output_table"] = name
        parts = []
        if global_:
            parts.append(
                build.table(global_)
                .rename(columns=GLOBAL)[columns]
                .assign(coefficient_table=global_, coefficient_kind="global")
            )
        if regional:
            parts.append(
                build.korea(regional)
                .rename(columns=STUB)[columns]
                .assign(coefficient_table=regional, coefficient_kind="regional")
            )
        coefficients = (
            pd.concat(parts)
            if parts
            else pd.DataFrame(columns=[*columns, "coefficient_table", "coefficient_kind"])
        )
        frames += _outputs_and_inputs(outputs, unit, coefficients)
    return frames


# Refining and gas processing: the StubTechProd table each sector's output is read in place of,
# and the table of the regional coefficients en_transformation.xml holds (refining only).
REFINING_OUTPUTS = {
    "refining": "L222.StubTechProd_refining",
    "gas processing": "L222.StubTechProd_gasproc",
}
REFINING_COEFFICIENTS = {"refining": "L222.StubTechCoef_refining"}


def _refining(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Refining and gas processing: XML output x the regional coefficient, or else the global."""
    periods, inputs = build.xml_periods(
        "en_transformation.xml",
        ("L222.StubTechProd_refining", "L222.StubTechCoef_refining", "L222.StubTechProd_gasproc"),
        tuple(REFINING_OUTPUTS),
    )
    periods = periods.loc[periods["output"].notna()].copy()
    periods["output_table"] = periods["sector"].map(REFINING_OUTPUTS)
    columns = [*KEY, "input", "coefficient"]
    global_ = (
        build.table("L222.GlobalTechCoef_en")
        .rename(columns=GLOBAL)[columns]
        .assign(coefficient_table="L222.GlobalTechCoef_en", coefficient_kind="global")
    )
    regional = inputs.loc[inputs["coefficient"].notna(), columns].assign(
        coefficient_kind="regional"
    )
    regional["coefficient_table"] = regional["sector"].map(REFINING_COEFFICIENTS)
    return _outputs_and_inputs(periods, "EJ", pd.concat([global_, regional]))


def _livestock(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Livestock output (``L202.StubTechProd_an``, from ``an_input.xml``)."""
    periods, _ = build.xml_periods("an_input.xml", ("L202.StubTechProd_an",))
    periods = periods.loc[periods["output"].notna()]
    found = _lookups("L202.StubTechProd_an", "calOutputValue", _stub(periods))
    return [
        _flows(
            "supplysector",
            periods["sector"],
            periods["subsector"],
            periods["technology"],
            "output",
            periods["sector"],
            "Mt",
            periods["year"],
            periods["output"],
            [((f,),) if s in ANIMAL_SECTORS else None for f, s in zip(found, periods["sector"])],
        )
    ]


AG_KEY = ["AgSupplySector", "AgSupplySubsector", "AgProductionTechnology", "year"]


def _ag_where(frame: pd.DataFrame) -> dict[str, object]:
    return {"region": GCAM_REGION, **{k: frame[k] for k in AG_KEY}}


def _agriculture(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Crop, forest and pasture output, crop N fertilizer, and unmanaged land area."""
    frames = []
    for name, unit in (
        ("L2012.AgProduction_ag_irr_mgmt", "Mt"),
        ("L2012.AgProduction_For", "billion m3"),
        ("L2012.AgProduction_Past", "Mt"),
    ):
        table = build.korea(name)
        if table.empty:
            continue
        found = _lookups(name, "calOutputValue", _ag_where(table))
        frames.append(
            _flows(
                "AgSupplySector",
                table["AgSupplySector"],
                table["AgSupplySubsector"],
                table["AgProductionTechnology"],
                "output",
                table["AgSupplySector"],
                unit,
                table["year"],
                table["calOutputValue"],
                [((f,),) for f in found],
            )
        )
    crops = build.korea("L2012.AgProduction_ag_irr_mgmt")
    fertilizer = build.korea("L2062.AgCoef_Fert_ag_irr_mgmt")
    crops = crops.merge(fertilizer[[*AG_KEY, "coefficient"]], on=AG_KEY, how="left")
    if not crops.empty:
        produced = _lookups("L2012.AgProduction_ag_irr_mgmt", "calOutputValue", _ag_where(crops))
        per = _lookups(
            "L2062.AgCoef_Fert_ag_irr_mgmt",
            "coefficient",
            {**_ag_where(crops), "minicam.energy.input": "N fertilizer"},
        )
        # gcamdata drops zero coefficients, so a crop with no row uses no fertilizer.
        frames.append(
            _flows(
                "AgSupplySector",
                crops["AgSupplySector"],
                crops["AgSupplySubsector"],
                crops["AgProductionTechnology"],
                "input",
                "N fertilizer",
                "Mt N",
                crops["year"],
                crops["calOutputValue"] * crops["coefficient"].fillna(0.0),
                [
                    zero(c) if np.isnan(k) else ((p, c),)
                    for p, c, k in zip(produced, per, crops["coefficient"])
                ],
            )
        )
    # Each fire and deforestation technology has a Softwood and a Hardwood item, and GCAM's XML keeps
    # the Hardwood one. The protected leaf has its own allocation table: the unsplit one would
    # count protected land twice. The recipe reads the allocation table directly.
    for items, allocation in (
        ("L212.ItemName", "L2231.LN3_UnmgdAllocation_noprot"),
        ("L212.ItemName_prot", "L2231.LN1_UnmgdAllocation_prot"),
    ):
        named = build.korea(items)
        named = named.loc[~named["itemName"].str.contains("Softwood")]
        land = named.merge(
            build.korea(allocation)[["UnmanagedLandLeaf", "year", "allocation"]],
            left_on=["itemName", "year"],
            right_on=["UnmanagedLandLeaf", "year"],
        )
        if land.empty:
            continue
        found = _lookups(
            allocation,
            "allocation",
            {"region": GCAM_REGION, "UnmanagedLandLeaf": land["itemName"], "year": land["year"]},
        )
        frames.append(
            _flows(
                "AgSupplySector",
                land["AgSupplySector"],
                land["AgSupplySubsector"],
                land["UnmanagedLandTechnology"],
                "input",
                "land-input",
                "thous km2",
                land["year"],
                land["allocation"],
                [((f,),) for f in found],
            )
        )
    return frames


def _population(build: GcamdataBuild) -> list[pd.DataFrame]:
    table = build.table("L101.Pop_thous_R_Yh")
    table = table.loc[
        (table["GCAM_region_ID"] == KOREA_REGION_ID) & table["year"].isin(build.years)
    ]
    name = pd.Series("population", index=table.index)
    found = _lookups(
        "L101.Pop_thous_R_Yh", "value", {"GCAM_region_ID": KOREA_REGION_ID, "year": table["year"]}
    )
    return [
        _flows(
            "demographics",
            name,
            name,
            name,
            "output",
            "population",
            "thous",
            table["year"],
            table["value"],
            [((f,),) for f in found],
        )
    ]


def _processes(build: GcamdataBuild) -> list[pd.DataFrame]:
    """Urban and industrial processes: each technology's share of its sector's demand.

    Urban: the final demand's base service x the technology's calibrated value over the sector's
    sum. Industrial: other industry's output x its coefficient on industrial processes, shared
    the same way. Input and output are the same index (unit NA).
    """
    values = build.korea("L231.RegionalTechCalValue_urb_ind")
    demand = build.korea("L231.FinalDemand_urb")
    coefficient = build.korea("L231.IndCoef")
    industry = build.korea("L232.StubTechProd_industry")
    frames = []
    for year in build.years:
        in_year = values.loc[values["year"] == year]
        urban = demand.loc[demand["year"] == year]
        urban_total = _one(urban["base.service"], "urban base service")
        made = industry.loc[industry["year"] == year]
        used = coefficient.loc[
            (coefficient["year"] == year)
            & (coefficient["minicam.energy.input"] == "industrial processes")
        ]
        industrial_total = _one(made["calOutputValue"], "other industry's output") * _one(
            used["coefficient"], "the industrial processes coefficient"
        )
        # The lookups of each total, the same for every technology of the sector.
        urban_terms = (
            Lookup(
                "L231.FinalDemand_urb",
                "base.service",
                (
                    ("region", GCAM_REGION),
                    ("energy.final.demand", _cell(urban["energy.final.demand"].iloc[0])),
                    ("year", _cell(year)),
                ),
            ),
        )
        used_row = used.iloc[0]
        industrial_terms = (
            _lookups("L232.StubTechProd_industry", "calOutputValue", _stub(made, STUB_NAMES))[0],
            Lookup(
                "L231.IndCoef",
                "coefficient",
                (
                    ("region", GCAM_REGION),
                    ("supplysector", _cell(used_row["supplysector"])),
                    ("subsector", _cell(used_row["subsector"])),
                    ("technology", _cell(used_row["technology"])),
                    ("year", _cell(year)),
                    ("minicam.energy.input", "industrial processes"),
                ),
            ),
        )
        for sector, total, totals in (
            ("urban processes", urban_total, urban_terms),
            ("industrial processes", industrial_total, industrial_terms),
        ):
            part = in_year.loc[in_year["sector.name"] == sector]
            if part.empty:
                continue
            share = part["calibrated.value"] / part["calibrated.value"].sum()
            own = _lookups(
                "L231.RegionalTechCalValue_urb_ind",
                "calibrated.value",
                {
                    "region": GCAM_REGION,
                    "sector.name": part["sector.name"],
                    "subsector.name": part["subsector.name"],
                    "technology": part["technology"],
                    "year": part["year"],
                },
            )
            whole = Lookup(
                "L231.RegionalTechCalValue_urb_ind",
                "calibrated.value",
                (("region", GCAM_REGION), ("sector.name", sector), ("year", _cell(year))),
                "/",
            )
            recipes = [((*totals, o, whole),) for o in own]
            for flow, flow_name in (
                ("input", "misc emissions sources"),
                ("output", part["sector.name"]),
            ):
                frames.append(
                    _flows(
                        "supplysector",
                        part["sector.name"],
                        part["subsector.name"],
                        part["technology"],
                        flow,
                        flow_name,
                        "NA",
                        part["year"],
                        total * share,
                        recipes,
                    )
                )
    return frames


def _resources(build: GcamdataBuild) -> list[pd.DataFrame]:
    table = build.korea("L210.RsrcCalProd")
    found = _lookups(
        "L210.RsrcCalProd",
        "cal.production",
        {
            "region": GCAM_REGION,
            "resource": table["resource"],
            "subresource": table["subresource"],
            "year": table["year"],
        },
    )
    return [
        _flows(
            "resource",
            table["resource"],
            table["subresource"],
            table["subresource"],
            "output",
            table["resource"],
            "EJ",
            table["year"],
            table["cal.production"],
            [((f,),) for f in found],
        )
    ]


def calibration_activity(build: GcamdataBuild) -> pd.DataFrame:
    """Every Korean technology's calibration-year inputs and outputs, as an activity table
    without its scenario column. A key that two tables give stops the read: summing them would
    count the flow twice."""
    frames = [
        *_power(build),
        *_calibrated_inputs(build),
        *_transport(build),
        *_industry_outputs(build),
        *_refining(build),
        *_livestock(build),
        *_agriculture(build),
        *_population(build),
        *_processes(build),
        *_resources(build),
    ]
    activity = pd.concat([f for f in frames if not f.empty], ignore_index=True)
    key = ["sector", "subsector", "technology", "flow", "flow_name", "year"]
    twice = activity.duplicated(key, keep=False)
    if twice.any():
        raise NonCO2FilesError(
            "activity given twice by the gcamdata tables:\n"
            + activity.loc[twice].sort_values(key).to_string(index=False)
        )
    return activity.sort_values(["sector_type", *key], kind="stable").reset_index(drop=True)


def recipe_rows(recipe: Recipe) -> list[dict[str, object]]:
    """A recipe as rows: term and factor numbered from 1, or one row with term 0 and op none
    for an activity that is 0 by structure."""
    if recipe[0][0].op == "none":
        lookup = recipe[0][0]
        return [
            {
                "term": 0,
                "factor": 1,
                "op": "none",
                "source_table": lookup.table,
                "source_column": lookup.column,
                "source_filter": filter_text(lookup.where),
            }
        ]
    return [
        {
            "term": term,
            "factor": factor,
            "op": lookup.op,
            "source_table": lookup.table,
            "source_column": lookup.column,
            "source_filter": filter_text(lookup.where),
        }
        for term, lookups in enumerate(recipe, start=1)
        for factor, lookup in enumerate(lookups, start=1)
    ]


def recipes_table(activity: pd.DataFrame) -> pd.DataFrame:
    """Every activity row's recipe, one row per factor (``RECIPE_COLUMNS``). Rows with no recipe
    are left out."""
    key = ["sector", "subsector", "technology", "flow", "flow_name", "year"]
    rows = [
        {**dict(zip(key, k)), **part}
        for k, recipe in zip(activity[key].itertuples(index=False), activity["recipe"])
        if recipe is not None
        for part in recipe_rows(recipe)
    ]
    return pd.DataFrame(rows, columns=RECIPE_COLUMNS)


def k111_tables(out_dir: Path) -> int:
    """How many K111 tables the build wrote. Every gcam-kaist9 commit with the CAPSS layer writes
    K111's tables (whatever gcam.KOREA_NONCO2_CAPSS is set to), and a commit without it writes
    none, so this tells from the build itself whether it came from a commit with the layer."""
    return sum(1 for _ in Path(out_dir).glob("K111.*.csv"))


def capss_key_rows(out_dir: Path) -> int | None:
    """The data rows of K111's list of the keys it replaced with CAPSS values, or None where the
    build has no such list (a gcamdata build from before K111 wrote it)."""
    path = Path(out_dir) / CAPSS_KEYS
    if not path.is_file():
        return None
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    return max(len(lines) - 1, 0)


def _g_rows(
    table: pd.DataFrame,
    sector_type: str | pd.Series,
    columns: tuple[str, str, str],
    species: str,
    value: str,
) -> pd.DataFrame:
    sector, subsector, technology = columns
    rows = pd.DataFrame(
        {
            "sector_type": sector_type,
            "sector": table[sector],
            "subsector": table[subsector],
            "technology": table[technology],
            "gcam_pollutant": table[species],
            "year": table["year"].astype(int),
            "gcam_emissions": table[value].astype(float),
        }
    )
    # A key a table repeats keeps its last row: gcamdata's XML conversion keeps the last row of a
    # repeated key, so that row is the one GCAM reads. The forest fire tables hold one row per
    # forest land item under one technology, so summing them would overstate GCAM-KAIST's value.
    key = ["sector", "subsector", "technology", "gcam_pollutant", "year"]
    return rows.loc[~rows.duplicated(key, keep="last")]


def _with_driver(rows: pd.DataFrame, driver: pd.DataFrame) -> np.ndarray:
    """Each row's driver in its own year, 0 where the activity has none."""
    return rows[KEY].merge(driver, on=KEY, how="left")["driver"].fillna(0.0).to_numpy()


def _carried(
    build: GcamdataBuild, by_source: dict[str, pd.DataFrame], activity: pd.DataFrame
) -> list[pd.DataFrame]:
    """What GCAM keeps after a G table's last year: that year's mass / driver x the later
    year's driver. For crop residue burning BC and OC, a coefficient x crop production."""
    farm = activity.loc[activity["sector_type"] == "AgSupplySector"]
    drivers = {
        name: rows.groupby(KEY, as_index=False)["value"].sum().rename(columns={"value": "driver"})
        for name, rows in (
            (
                "production",
                farm.loc[(farm["flow"] == "output") & (farm["flow_name"] == farm["sector"])],
            ),
            ("land", farm.loc[farm["flow_name"] == "land-input"]),
        )
    }
    frames = []
    for source, driver_name in CARRIED.items():
        rows = by_source[source]
        if rows.empty:
            continue
        last = rows["year"].max()
        base = rows.loc[rows["year"] == last]
        if source == "L2112.AWBEmissions":
            base = base.loc[~base["gcam_pollutant"].isin(AWB_CARBON)]
        before = _with_driver(base, drivers[driver_name])
        for year in [y for y in build.years if y > last]:
            later = base.assign(year=year)
            after = _with_driver(later, drivers[driver_name])
            # A mass on a zero driver has no coefficient to carry.
            later["gcam_emissions"] = np.where(
                before > 0,
                later["gcam_emissions"].to_numpy() / np.where(before > 0, before, 1.0) * after,
                0.0,
            )
            frames.append(later)
    awb = by_source["L2112.AWBEmissions"]
    last_awb = awb["year"].max() if not awb.empty else max(build.years)
    coefficients = build.korea(AWB_CARBON_COEFFICIENTS)
    coefficients = coefficients.loc[
        (coefficients["year"] > last_awb) & coefficients["Non.CO2"].isin(AWB_CARBON)
    ]
    carbon = _g_rows(
        coefficients,
        "AgSupplySector",
        ("AgSupplySector", "AgSupplySubsector", "AgProductionTechnology"),
        "Non.CO2",
        "emiss.coef",
    )
    carbon["gcam_emissions"] = carbon["gcam_emissions"].to_numpy() * _with_driver(
        carbon, drivers["production"]
    )
    frames.append(carbon)
    return frames


def _resource_values(build: GcamdataBuild, activity: pd.DataFrame) -> pd.DataFrame:
    """Resource production's emissions as GCAM computes them: the factor in the XML files
    (``L201.nonghg_res``, Tg per EJ) x the resource's calibrated production (the activity's
    output, from ``L210.RsrcCalProd``). The resource is GCAM's object, and its subresource is
    the technology."""
    rows = _g_rows(
        build.korea(G_RESOURCE_FACTORS),
        "resource",
        ("resource", "subresource", "technology"),
        "Non.CO2",
        "emiss.coef",
    )
    produced = activity.loc[
        (activity["sector_type"] == "resource") & (activity["flow"] == "output")
    ]
    driver = (
        produced.groupby(KEY, as_index=False)["value"].sum().rename(columns={"value": "driver"})
    )
    rows["gcam_emissions"] = rows["gcam_emissions"].to_numpy() * _with_driver(rows, driver)
    return rows


def gcam_values(build: GcamdataBuild, activity: pd.DataFrame) -> pd.DataFrame:
    """GCAM-KAIST's own Korean emissions (Tg) per technology, species and calibration year.

    Only values above 0 are kept: a G value is present when it is positive.
    """
    level1 = build.table("L111.nonghg_tg_R_en_S_F_Yh")
    # L111's resource production masses are left out: L112 replaces the factors of some of them,
    # so G takes the resources from the factor gcamdata writes (``_resource_values``).
    level1 = level1.loc[
        (level1["GCAM_region_ID"] == KOREA_REGION_ID)
        & level1["year"].isin(build.years)
        & (level1["supplysector"] != "out_resources")
    ].copy()
    level1["Non.CO2"] = level1["Non.CO2"].replace({"SO2": SPECIES["SOx"]})
    # L111 files iron and steel under a fuel subsector, but GCAM's object is the technology's own
    # subsector (BLASTFUR / BLASTFUR).
    steel = level1["supplysector"] == "iron and steel"
    level1.loc[steel, "subsector"] = level1.loc[steel, "stub.technology"]
    by_source = {
        "L111.nonghg_tg_R_en_S_F_Yh": _g_rows(
            level1,
            "supplysector",
            ("supplysector", "subsector", "stub.technology"),
            "Non.CO2",
            "value",
        ),
        G_RESOURCE_FACTORS: _resource_values(build, activity),
    }
    for names, sector_type, columns in (
        (G_ENERGY_LIKE, "supplysector", ("supplysector", "subsector", "stub.technology")),
        (
            G_AGRICULTURE,
            "AgSupplySector",
            ("AgSupplySector", "AgSupplySubsector", "AgProductionTechnology"),
        ),
        (
            G_LAND,
            "AgSupplySector",
            ("AgSupplySector", "AgSupplySubsector", "UnmanagedLandTechnology"),
        ),
    ):
        for name in names:
            by_source[name] = _g_rows(
                build.korea(name), sector_type, columns, "Non.CO2", "input.emissions"
            )
    frames = [*by_source.values(), *_carried(build, by_source, activity)]
    values = pd.concat([f for f in frames if not f.empty], ignore_index=True)
    values = values.loc[values["gcam_emissions"] > 0]
    return values.groupby(
        ["sector_type", "sector", "subsector", "technology", "gcam_pollutant", "year"],
        as_index=False,
    )["gcam_emissions"].sum()


def has_capss_layer(checkout: Path) -> bool | None:
    """Whether the gcam-kaist9 commit checked out has the CAPSS non-CO2 layer: its gcamdata names
    gcam.KOREA_NONCO2_CAPSS. False for a commit from before that layer (GCAM-KAIST's master until
    the CAPSS pull request merges), None where git or the checkout is missing."""
    # The checkout must be a repository root that holds gcamdata, so the path below and the
    # recorded commit are this checkout's and not an enclosing repository's.
    if git_output(checkout, "rev-parse", "--show-prefix") != "":
        return None
    if git_output(checkout, "cat-file", "-e", "HEAD:input/gcamdata/R") is None:
        return None
    try:
        result = subprocess.run(
            ["git", "-C", str(checkout), "grep", "-q", "KOREA_NONCO2_CAPSS", "HEAD", "--"]
            + ["input/gcamdata"],
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    return {0: True, 1: False}.get(result.returncode)


def git_output(checkout: Path, *args: str) -> str | None:
    """A git command's output in ``checkout``, or None where git or the checkout is missing."""
    try:
        result = subprocess.run(
            ["git", "-C", str(checkout), *args], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip()


def _detail(values: pd.DataFrame, labels: list[str]) -> pd.DataFrame:
    """G in the columns of ``make gcam-emissions``' extract, once per scenario label."""
    frames = []
    for label in labels:
        frame = values.copy()
        frame.insert(0, "scenario", label)
        frames.append(frame)
    detail = pd.concat(frames, ignore_index=True)
    detail["region"] = GCAM_REGION
    detail["subsector_type"] = ""
    detail["technology_type"] = ""
    detail["gcam_emissions_unit"] = "Tg"
    detail["pollutant"] = detail["gcam_pollutant"].map(lambda p: POLLUTANT_ALIASES.get(p, p))
    detail["emissions_kg"] = detail["gcam_emissions"] * KG_PER_TG
    detail["mass_comparable"] = True
    return detail[[*DETAIL_COLUMNS, "pollutant", "emissions_kg", "mass_comparable"]]


def write_gcamdata_inputs(
    out_dir: Path,
    gcam_kaist: Path,
    output_dir: Path = GCAMDATA_INPUTS_DIR,
    *,
    later_years: Path | None = None,
    scenario: str = "ref",
    years: tuple[int, ...] = CALIBRATION_YEARS,
) -> tuple[Path, Path]:
    """Write the activity folder and G a gcamdata build gives, and return their paths.

    Every scenario shares the calibration years, so each scenario label gets the same rows:
    the labels of ``later_years`` (an APHIAM activity folder from a solved run, whose years after
    2021 are added), or else ``scenario`` alone.
    """
    build = GcamdataBuild(out_dir, Path(gcam_kaist) / XML_SUBDIR, years)
    activity = calibration_activity(build)
    activity_tables = list(build.tables_read)
    values = gcam_values(build, activity)
    later = pd.DataFrame(columns=ACTIVITY_COLUMNS)
    later_manifest: dict[str, object] = {}
    labels = [scenario]
    if later_years is not None:
        solved, later_manifest = read_activity_folder(Path(later_years))
        labels = [str(s["label"]) for s in later_manifest["scenarios"]]
        later = solved.loc[solved["year"] > BASE_YEAR]
        if scenario not in labels:
            raise NonCO2FilesError(f"scenario {scenario!r} is not in {later_years}")
    output_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for label in labels:
        table = pd.concat(
            [activity.assign(scenario=label), later.loc[later["scenario"] == label]],
            ignore_index=True,
        )[ACTIVITY_COLUMNS]
        table.to_csv(output_dir / f"{label}.csv", index=False)
        entries.append(
            {
                "label": label,
                "kind": "gcamdata" if later_years is None else "gcamdata+solved",
                "table": f"{label}.csv",
                "rows": int(len(table)),
                "years_found": sorted(int(y) for y in table["year"].unique()),
                "years_missing": [],
            }
        )
    gcam_emissions = output_dir / GCAM_EMISSIONS_FILENAME
    _detail(values, labels).to_csv(gcam_emissions, index=False)
    recipes_table(activity).to_csv(output_dir / RECIPES_FILENAME, index=False)
    status = git_output(gcam_kaist, "status", "--porcelain", "--untracked-files=no")
    manifest = {
        "schema": ACTIVITY_SCHEMA,
        "producer": later_manifest.get("producer"),
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "gcam_region": GCAM_REGION,
        "years": sorted({y for e in entries for y in e["years_found"]}),
        "columns": ACTIVITY_COLUMNS,
        "scenarios": entries,
        "gcamdata": {
            "outputs": str(Path(out_dir).resolve()),
            "gcam_kaist": str(Path(gcam_kaist).resolve()),
            "commit": git_output(gcam_kaist, "rev-parse", "HEAD"),
            "uncommitted_changes": None if status is None else bool(status),
            "read_by": provenance.producer(),
            "years": list(build.years),
            "activity_tables": activity_tables,
            "recipes": RECIPES_FILENAME,
            "capss_key_rows": capss_key_rows(out_dir),
            "capss_layer": has_capss_layer(gcam_kaist),
            "k111_tables": k111_tables(out_dir),
            "files_sha256": {name: sha256(path) for name, path in sorted(build.files.items())},
        },
        "later_years": None
        if later_years is None
        else {
            "folder": str(Path(later_years).resolve()),
            "first_year_after": BASE_YEAR,
            "scenarios": [
                {k: s.get(k) for k in ("label", "scenario_name", "scenario_date")}
                for s in later_manifest["scenarios"]
            ],
        },
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return output_dir, gcam_emissions


def activity_reader(manifest: dict) -> str:
    """Who read an activity folder's activity, for the files' header and Source line."""
    producer = manifest.get("producer") or {}
    aphiam = f"APHIAM reader {producer.get('commit') or 'unknown'}"
    gcamdata = manifest.get("gcamdata")
    if not gcamdata:
        return aphiam
    commit = gcamdata.get("commit") or "unknown"
    dirty = " with uncommitted changes" if gcamdata.get("uncommitted_changes") else ""
    text = f"gcamdata outputs of gcam-kaist9 {commit}{dirty}"
    return text + (f", later years by {aphiam}" if manifest.get("later_years") else "")
