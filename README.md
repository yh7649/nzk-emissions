# nzk-emissions

> **GCAM-KAIST's energy data changed?** If GCAM-KAIST's gcamdata stops or warns about the CAPSS
> tables, or its energy balance changed, rebuild the tables it reads by following
> [Refreshing the gcamdata CSVs](#refreshing-the-gcamdata-csvs) below. It needs this
> repository and a gcam-kaist9 checkout, and no GCAM run.

nzk-emissions is South Korea's emissions data package for APHIAM, a region-neutral framework (not
yet public) that turns energy scenarios into air quality and health impacts. It gives Korea's air
pollutant emissions for every model year of a GCAM-KAIST scenario, from 2021 to the scenario's
last, spatially allocated over a map of Korea for the [InMAP](https://inmap.run) air quality model.
For APHIAM's main runs it takes the emissions GCAM-KAIST itself reports per technology, holds
fishing and leisure boats and open-sea ships at 2021, and places them on the map
(S5 (gcam-emissions-for-main-runs)). They are CAPSS-based when GCAM-KAIST loads this package's
non-CO2 input files. As a check, the package also multiplies the scenario's
activity (how much fuel each technology burns, how much each plant produces) by Korean emission
factors calibrated to the national inventory, CAPSS 2021. Those masses fill any pollutant
GCAM-KAIST does not report.

## What it makes

| Product | Who uses it | Command | Where it lands |
|---|---|---|---|
| **The InMAP emissions bundle**: per scenario and year, one ground-level grid (0.01°) and one file of elevated stacks, for NOx, SOx, NH3, VOCs and primary PM2.5 | APHIAM, which runs InMAP and the health step on it | `nzk-emissions build --activity <folder> --mass-source gcam` for the main runs, `make all` for the check | `model_inputs/emissions_bundle/` |
| **The CAPSS-based non-CO2 input files for GCAM-KAIST**: XML files that replace GCAM-KAIST's own Korean air pollutant emissions with CAPSS's in 2005, 2010, 2015 and 2021 | The GCAM-KAIST team, who load them into the model | `make gcam-nonco2` | `results/gcam_nonco2/` |

## How it fits

```text
GCAM-KAIST scenarios (ref, nz, ...)
   │  APHIAM reads them with its GCAM reader (or: nzk-emissions build --scenarios)
   ▼
activity folder  (one table per scenario; schema aphiam/gcam-activity/1)
   │  nzk-emissions build
   ▼
run/      import the activity; fetch CAPSS and the map layers
factors/  sort technologies into emission factor groups; factor = CAPSS 2021 / 2021 activity;
          national mass = factor × activity, per group, pollutant, scenario and year
          (APHIAM's main runs take GCAM-KAIST's own masses instead, with these as the check
          and for any pollutant GCAM-KAIST does not report)
spatial/  split each group's mass over Korea's 250 districts, then onto grid cells or stacks
   ▼
emissions bundle  (schema aphiam/emissions-bundle/2)
   │  APHIAM runs InMAP, then the health impact assessment
   ▼
PM2.5 concentrations and health impacts (in APHIAM)

Separately, for GCAM-KAIST itself:
CAPSS editions 2005, 2010, 2015, 2021 + the factors/ groups + GCAM-KAIST's own emissions
   │  make gcam-nonco2  (gcam_nonco2/)
   ▼
korea_nonco2_capss.xml (+ korea_nonco2_capss_pm.xml), loaded by GCAM-KAIST, and
KOR_nonco2_capss_*.csv tables from which GCAM-KAIST's data system computes the same entries
```

APHIAM's Korea configuration installs a tagged release of this package and calls
`nzk-emissions build --activity <folder> --output-dir <folder> --power-factors capss_only`, with
`--mass-source gcam` for the main runs (S5 (gcam-emissions-for-main-runs)). The
bundle follows APHIAM's schema `aphiam/emissions-bundle/2`, the interface between the two
([`docs/bundle.md`](docs/bundle.md)).

## Quick start: a first build

The build needs the activity of GCAM-KAIST scenarios. That is either an activity folder APHIAM
writes or the scenarios themselves, read with APHIAM's reader. Neither APHIAM nor GCAM-KAIST's
scenarios are public yet, so without them you can run only the steps that need no activity.
`make install`, `make test` (the tests that need workspace data or APHIAM's reader skip), `make validate` (the
packaged tables agree with each other), `make inputs` (fetch CAPSS and the open map layers),
`make surrogates` (the map weights), `make facilities-check` (rebuild the facility table) and
`make capss-editions` (every CAPSS edition and its diagnostics).

You need Python 3.11 or newer, about 2 GB of disk for downloads and 5 GB of memory.

1. Install:

   ```bash
   git clone https://github.com/yh7649/nzk-emissions.git
   cd nzk-emissions
   make install                  # creates .venv with the package and its test tools
   ```

2. Get the activity of the scenarios you want. Either take an activity folder APHIAM wrote
   (`make activity` in APHIAM), or put the GCAM scenarios themselves in `scenarios/`, one XML
   file or BaseX database folder per scenario, and install APHIAM's reader with
   `make install-standalone`. GCAM-KAIST's scenarios are KAIST's model output and do not ship
   with this repository.

3. Build:

   ```bash
   make all ACTIVITY=../APHIAM/results/runs/aphiam/korea/activity
   # or
   make all SCENARIOS=scenarios
   ```

   The first run downloads the inputs (CAPSS and the open map layers) and checks each against its
   recorded SHA-256. Then it builds the map weights, which later builds reuse.

   `make all` builds with this package's own masses, the check. APHIAM's main runs take
   GCAM-KAIST's own masses (S5 (gcam-emissions-for-main-runs)) with
   `nzk-emissions build --activity <folder> --mass-source gcam`, which needs GCAM's emissions
   tables (`<label>.emissions.csv`) in the activity folder.

4. Look at the result. Each scenario gets a folder named after its file (`scenarios/ref.xml`
   gives `ref`), with one folder per year: `model_inputs/emissions_bundle/ref/2050/` holds
   `grid/emissions.nc`, `points/emissions.shp` and `emissions_summary.csv`, the national total
   of every group and pollutant. `model_inputs/emissions_bundle/manifest.json` lists every
   scenario-year and how it was built.

Every generated file goes under the workspace root, which is the folder you run from or the one
`NZK_EMISSIONS_HOME` names. `make help` lists every command.

## Refreshing the gcamdata CSVs

GCAM-KAIST's data system, gcamdata, reads four CSV tables this package writes,
`KOR_nonco2_capss_rows.csv`, `_group_mass.csv`, `_members.csv` and `_activity_basis.csv`
([`docs/gcamdata_tables.md`](docs/gcamdata_tables.md)). They hold the calibration years 2005,
2010, 2015 and 2021, all made from one gcamdata build. When GCAM-KAIST's energy or land data
change, gcamdata's check of them (K111 and K299) stops or warns. Then the tables need refreshing.

1. In gcam-kaist9, set `gcam.KOREA_NONCO2_CAPSS <- "none"` in `input/gcamdata/R/constants_kr.R`
   and build gcamdata. A commit with no CAPSS layer, such as GCAM-KAIST's master before the CAPSS
   pull request merges, needs no setting. In R, from `input/gcamdata/`:

   ```r
   devtools::load_all()
   driver(write_outputs = TRUE, write_xml = TRUE)
   ```

   The activity does not depend on CAPSS, and a `"none"` build gives GCAM-KAIST's own
   emissions instead of earlier CAPSS values. A build that stopped in K111 or K299 has already
   deleted its `outputs/` and `xml/`, so it leaves nothing to read.

2. Run nzk-emissions on that build, from a clean clone at its latest release tag, after
   `make install` and `make capss-editions`:

   ```bash
   make gcamdata-tables GCAMDATA_OUT=<gcam-kaist9>/input/gcamdata/outputs GCAM_KAIST=<gcam-kaist9>
   ```

   It refuses a build made with CAPSS loaded (one whose
   `outputs/K111.nonghg_capss_keys.csv` has data rows), and writes the four tables to
   `results/gcam_nonco2/`.

3. Copy every CAPSS CSV from that one run into gcam-kaist9 together, never one alone:

   ```bash
   cp results/gcam_nonco2/KOR_nonco2_capss_*.csv <gcam-kaist9>/input/gcamdata/inst/extdata/emissions/
   ```

4. Set `gcam.KOREA_NONCO2_CAPSS` back to `"capss_only"` and rebuild gcamdata. K111 and K299
   should now pass with no warning. That needs a K111 that keeps the last forest fire row of a
   repeated key, as gcamdata's XML conversion does. An older K111 warns on 4 forest fire rows.

[`docs/how-to/refresh_gcamdata_tables.md`](docs/how-to/refresh_gcamdata_tables.md) gives every
step from a fresh clone, what to check and how to open the pull request.

## Layout

| Path | What is in it |
|---|---|
| [`src/nzk_emissions/`](src/nzk_emissions/README.md) | The package, one folder per step |
| [`src/nzk_emissions/run/`](src/nzk_emissions/run/README.md) | `nzk-emissions build`: imports the activity, fetches inputs, runs the steps |
| [`src/nzk_emissions/factors/`](src/nzk_emissions/factors/README.md) | The emission factor of every GCAM-KAIST technology, and the national mass it gives |
| [`src/nzk_emissions/spatial/`](src/nzk_emissions/spatial/README.md) | Allocates national mass to the grid and to stacks, and writes the emissions bundle |
| [`src/nzk_emissions/gcam_nonco2/`](src/nzk_emissions/gcam_nonco2/README.md) | The CAPSS-based non-CO2 input files for GCAM-KAIST, and the check of a GCAM run |
| [`src/nzk_emissions/config/`](src/nzk_emissions/config/README.md) | Where files go, and the constants every step shares |
| [`src/nzk_emissions/reference/`](src/nzk_emissions/reference/README.md) | The packaged tables: grouping rules, expected factors, spatial rules, input checksums |
| [`docs/`](docs/README.md) | Explanations, how-to guides, the decision log and the glossary |
| `tests/` | `make test`: one file per module tested, named `test_<step>_<module>.py` |

## Where to read next

[`docs/README.md`](docs/README.md) lists every document in reading order. For the method, read
[`docs/factors.md`](docs/factors.md) and then [`docs/spatial.md`](docs/spatial.md). For the
output, read [`docs/bundle.md`](docs/bundle.md). [`docs/glossary.md`](docs/glossary.md) defines
the unfamiliar words.

## Status and limitations

- **Decisions.** Every modeling choice is one row of [`docs/decisions.csv`](docs/decisions.csv):
  110 decided, 3 open and 3 withdrawn. Claude made 50 of the decided picks, wholly or in part,
  on the project owner's delegation, and their notes say so until he reviews them. Code cites a
  decision as its ID and short name, for example K1 (power-kepco-factors).
- **Most factors stay at their 2021 values.** The main runs take GCAM-KAIST's own emissions
  (S5 (gcam-emissions-for-main-runs)). Once GCAM-KAIST's pollution-control menu (its pull
  request #20) merges and a run loads its files, their factors after 2021 follow the curve each run
  picks, except for the ships held at 2021 (C22, C23). Until then GCAM's GDP controls cut only the
  coefficients they are attached to, and the rest stay at 2021, so the main runs err high for
  combustion, whose factors fell from 2015 to 2021 (`docs/factors.md` §5). This package's own
  masses, the check, keep every factor at its 2021 value unless you pass emission factor
  multipliers (F1 (constant-factors-from-2021)), and err high in the same way.
- **The 2021 district pattern stays constant in every future year**
  (P3 (constant-district-shares)). A coal plant that closes in a scenario keeps its district's
  share of the remaining coal power.
- **Power uses factors calibrated to CAPSS 2021 by default** (`POWER_FACTORS` in
  `config/constants.py`). The KEPCO emission factors come from an optional plug-in,
  [nzk-emissions-kepco](https://github.com/yh7649/nzk-emissions-kepco). A run uses them only with
  `--power-factors kepco` (K10 (kepco-as-plugin), and see
  [`docs/how-to/use_or_skip_kepco_factors.md`](docs/how-to/use_or_skip_kepco_factors.md)). In the
  main runs (S5 (gcam-emissions-for-main-runs)), power's mass of a pollutant GCAM-KAIST reports
  comes from GCAM-KAIST, so the flag changes only how that mass is split over power's groups and
  the pollutants this package fills.
- **Bundle version 2.** This release writes `aphiam/emissions-bundle/2`
  ([`docs/bundle.md`](docs/bundle.md) §3). APHIAM 1.0.0 reads it, and its Korea configuration
  pins nzk-emissions v1.0.1.
- **Not public:** GCAM-KAIST's scenarios (KAIST's) and the research code behind the design. Korea is
  the only region the rules describe.

Open work is in [`docs/roadmap.md`](docs/roadmap.md).

## Related repositories

| Repository | What it is | Access |
|---|---|---|
| [APHIAM](https://github.com/yh7649/APHIAM) | The region-neutral framework: reads GCAM scenarios, runs InMAP and the health step on this package's bundle | Public |
| [nzk-emissions-kepco](https://github.com/yh7649/nzk-emissions-kepco) | Optional plug-in with the KEPCO emission factors for power plants (K10 (kepco-as-plugin)) | Public |
| A separate research repository | The analyses behind the design choices: inventory comparisons, factor cross-checks | Private |

## Licenses

The code and the project's own documentation are under the MIT license ([`LICENSE`](LICENSE)).
The MIT license does not cover third-party data. These packaged reference tables
(`src/nzk_emissions/reference/`) carry values taken or derived from third-party sources, which keep
their own terms:

| Table | Third-party content | Source | License or attribution |
|---|---|---|---|
| `gcam_kaist_point_facilities.csv` | Power-plant locations and capacities (52 rows) | WRI Global Power Plant Database v1.3.0 (Global Energy Observatory, Google, KTH, University of Groningen and WRI, 2021) | CC BY 4.0 |
| `gcam_kaist_point_facilities.csv` | Facility locations (56 rows) | OpenStreetMap, via Geofabrik (one row, Goseong Green Power, via a Nominatim search) | ODbL 1.0, © OpenStreetMap contributors |
| `gcam_kaist_point_facilities.csv` (stack values of 13 coal plants) and `gcam_kaist_stack_defaults.csv` (the `power_coal` row) | Medians of coal-plant stack parameters. CREA's table itself is not redistributed | CREA (2021), South Korea health impact report, appendix 2, Table A2 | License unknown. Only derived medians, cited |
| `gcam_kaist_stack_defaults.csv` (the `power_gas` row) | Stack height, diameter, exit temperature and velocity of the planned Yongin LNG plant | Greenpeace East Asia (2026), 허가된 오염의 대가, 보이지 않는 청구서, Appendix 2.2, Table 11 | © 2026 Greenpeace East Asia, all rights reserved. Four numbers, cited |
| `gcam_kaist_stack_defaults.csv` (the `steel_integrated` row) | Stack parameters of Hyundai Steel Dangjin | Park et al. (2023), Elementa 11: 00105, supplement Table S3 | CC BY 4.0 |
| `gcam_kaist_stack_defaults.csv` (the `cement`, `refinery`, `power_oil` and `power_biomass` rows) | Default stack parameters by source category (SCC) | US EPA 2016v1 emissions modeling platform, `pstk_13nov2018_v1.txt` | US government work, public domain |
| `gcam_kaist_ef_expected.csv` and the worked example in `docs/factors.md` | Values calibrated on or derived from CAPSS 2021 | CAPSS 2021, National Air Emission Inventory and Research Center (NAIR, 국가미세먼지정보센터), air.go.kr. CAPSS 2023 is also on data.go.kr (dataset 15063218) | A state agency's published work (Copyright Act Art. 24-2(1)), cited. Downloaded from NAIR, not redistributed. Only derived values are packaged. The page carries no KOGL mark, and NAIR's copyright policy (https://www.air.go.kr/contents/view.do?contentsId=24&menuId=76, checked 2026-12-09) asks users to consult NAIR before using unmarked material. Not yet done. CAPSS 2023 on data.go.kr: no restriction on use (이용허락범위 제한 없음) |
| `gcam_kaist_ef_expected.csv` (`gcam_base_year_activity`, and for the `gcam_gap_fill` rows also `group_ief` and `modeled_base_year_kg`) and the worked example in `docs/factors.md` | GCAM-KAIST's 2021 activity per group, and its own 2021 emissions behind the gap-fill factors | GCAM-KAIST (KAIST) | license to be confirmed |
| `gcam_kaist_nonco2_pm25_fractions.csv` | BC fractions of PM2.5 for biomass combustion (3.3%, 28% and 28%) | EMEP/EEA air pollutant emission inventory guidebook 2023, chapters 1.A.1, 1.A.2 and 1.A.4 (EEA Report 06/2023) | CC BY, per the EEA legal notice, with the EEA acknowledged as the source |
| `gcam_kaist_nonco2_pm25_fractions.csv` | OC fraction of PM2.5 for wood-fired boilers (35.11%) | US EPA SPECIATE 5.4, profile 91114 | US government work, public domain |
| `gcam_kaist_road_class_weights.csv` (motorway, trunk and secondary rows) | Average daily traffic (52,888, 13,071 and 5,910 vehicles a day, stored rounded) and the shares of cars, trucks and buses on those three road types | MOLIT, Road Traffic Volume Statistical Yearbook (도로 교통량 통계연보), 2025 survey, via index.go.kr indicator 1212 (일 평균 도로교통량), table 121202, https://www.index.go.kr/unify/idx-info.do?idxCd=1212 | Published facts, cited (copyright covers expression, not facts: Copyright Act Art. 2(1)). A ministry's own published work is free to use (Art. 24-2) |

`gcam_kaist_point_facilities.csv` mixes licenses by row. The rows taken from OpenStreetMap are
under ODbL 1.0 (© OpenStreetMap contributors) and the GPPD rows under CC BY 4.0. Its
`location_source` column says which is which. `gcam_kaist_ef_multipliers.csv` ships empty.
`capss_editions.csv`, `gcam_kaist_input_files.csv` and `gcam_kaist_spatial_sources.csv` record
sources (titles, links, checksums) and hold none of their data. KEPCO's plant emission factors
are not in this repository. The nzk-emissions-kepco plug-in carries them, with their terms.

The open map layers the build downloads are not packaged. Their licenses and citations are in
`gcam_kaist_spatial_sources.csv` and [`docs/data_provenance.md`](docs/data_provenance.md):
admdongkor (CC BY 4.0, and KOGL Type 1 from Statistics Korea SGIS), WorldPop (CC BY 4.0), ESA
WorldCover (CC BY 4.0), World Bank and IMF Global Shipping Traffic Density (CC BY 4.0), Marine
Regions (CC BY 4.0), GPPD (CC BY 4.0), OpenStreetMap (ODbL 1.0) and Natural Earth (public
domain). The emissions bundle is built from them, so credit these sources and CAPSS when you
publish it.
