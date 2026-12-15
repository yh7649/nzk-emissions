# gcam_nonco2: CAPSS's Korean emissions written into GCAM-KAIST as its own non-CO2 inputs

## What this step does

GCAM keeps each technology's non-CO2 emissions as a mass for each calibration year (its
*calibration-year emissions*, GCAM's `input-emissions`), divides it by the technology's fuel
use or output (its *driver*) to get an emission coefficient, and carries the last coefficient
into the future. GCAM-KAIST's Korean calibration-year emissions come from CEDS. This step
rewrites them from CAPSS through the factor step's emission factor groups, for 2005, 2010, 2015
and 2021, so GCAM-KAIST itself reports CAPSS by sector and every scenario starts from CAPSS's
2021 coefficients. It is the package's second product, beside the emissions bundle.

Where CAPSS cannot give a value (a *gap*), GCAM-KAIST keeps its own and the gap is listed. A
missing value is never written as zero.

## Reads

- An APHIAM activity folder with 2005, 2010, 2015 and 2021 for the calibration scenario,
  labeled `ref` (`ACTIVITY=`, or `SCENARIOS=` read here with APHIAM's reader from the
  `standalone` extra).
- Each calibration year's CAPSS edition in `data/raw/capss/` (`make capss-editions`), and the
  2022 edition, which gives 2021 its refinery process rows (C29, fetched by `make inputs`).
- GCAM-KAIST's own Korean calibration-year emissions in `data/interim/gcam_emissions_by_sector/`
  (`make gcam-emissions`, [`gcam_db/`](gcam_db/README.md), which needs BaseX and the scenario
  databases).
- From `factors/`: the grouping of GCAM technologies and CAPSS rows, and KEPCO's power factors
  for the `kepco` variant.
- From `reference/`: the splices, the BC and OC fractions of biomass PM2.5, emission objects,
  read-in overrides and released versions (and the CAPSS edition list, for
  `make capss-editions`).

Run in this order: `make capss-editions`, `make gcam-emissions`, `make gcam-nonco2`.

A gcamdata build can stand in for the activity folder and `make gcam-emissions`. Give its
`outputs/` folder (`GCAMDATA_OUT=`) and the gcam-kaist9 checkout that made it (`GCAM_KAIST=`),
whose `input/gcamdata/xml/` holds the same build's XML files. The 2005, 2010, 2015 and 2021
activity and GCAM-KAIST's own emissions are then read from those tables (`gcamdata_build.py`).
gcamdata computes no year after 2021, so `ACTIVITY=` or `SCENARIOS=` from a solved run, if also
given, adds those years to the XML files. Without them the XML files write no future coefficients
beyond the read-in overrides. The gcamdata tables never take them (N28).

## Writes

- `results/gcam_nonco2/korea_nonco2_capss.xml` and `korea_nonco2_capss_pm.xml` (PM10 and
  PM2.5, optional), the files GCAM-KAIST loads outside this repository.
- `results/gcam_nonco2/gcam_kaist_nonco2_*.csv` and `gcam_kaist_nonco2.metadata.json`, which
  record what was written, kept, zeroed and capped, and the checks. People and
  [`run_check/`](run_check/README.md) read them.
- These names are the `capss_only` variant's, the default. The `kepco` variant (2021 power on
  KEPCO's factors) adds `_kepco` to every name, as GCAM-KAIST's own names do.
- With `make gcamdata-tables` (a gcamdata build made with `gcam.KOREA_NONCO2_CAPSS = "none"`,
  at a release tag only): the tables GCAM-KAIST's data system (gcamdata) reads to compute the
  same entries itself, copied together into its `input/gcamdata/inst/extdata/emissions/` by
  hand. They are `KOR_nonco2_capss_rows.csv`, `_group_mass.csv`, `_members.csv` and
  `_activity_basis.csv`, for the calibration years only and from the `capss_only` build only
  (N28 and N29, see [`docs/gcamdata_tables.md`](../../../docs/gcamdata_tables.md)).
- To `spatial/` (in memory): `gcam_emission_objects.py`, for `--mass-source gcam`.
- With a gcamdata build, `data/interim/gcam_nonco2_gcamdata/`. It holds the activity folder
  and the extract of GCAM-KAIST's own emissions read from the build. Its `manifest.json` records
  the gcam-kaist9 commit, each file's SHA-256 and whether the build loaded CAPSS, and
  `activity_recipes.csv` says how gcamdata reads each activity again.

## How the files fit together

1. `settings.py` holds the two variants, the statuses a contribution can have and the file
   names.
2. `capss_editions.py` reads any CAPSS edition and measures what it leaves out.
3. `masses.py` computes one year's CAPSS mass per group, then per technology, and leaves gaps
   blank. Biomass BC and OC are named fractions of the group's PM2.5.
4. `gcam_emission_objects.py` finds the GCAM technology whose emission object holds each
   emission.
5. `drivers.py` picks the input or output each emission object's mass is divided by.
6. `calibration_year_emissions.py` sums masses per emission object, species and year. It writes
   resolved ones, lists gaps, and keeps or zeroes GCAM-KAIST's own.
7. `carbon_cap.py` scales kept BC and OC to fit within the written PM2.5.
8. `read_ins.py` sets the coefficients after 2021, for new technologies and for the read-in
   overrides (the 2021 coefficient copied forward).
9. `diagnostics.py` builds the check tables, with totals against CAPSS and coefficients over
   time.
10. `xml_writer.py` writes the XML text and its header comment.
11. `gcamdata_csv.py` writes the tables GCAM-KAIST's data system reads to compute the same
    entries, and holds their shape, their checks and the release guard.
12. `versions.py` names the released version a build's content matches.
13. `gcamdata_build.py` reads the calibration-year activity and GCAM-KAIST's own emissions
    from a gcamdata build, in the shapes `cli.py` reads from a solved run, with each activity's
    recipe (how gcamdata reads it again).
14. `cli.py` is `make gcam-nonco2`. It runs the others in order for one variant and writes
    everything.

Two subfolders sit below. [`gcam_db/`](gcam_db/README.md) reads GCAM-KAIST's own
calibration-year emissions, and [`run_check/`](run_check/README.md) checks a GCAM run that
loaded the files.

## Decisions

| Decision | Status | Where in the code |
| --- | --- | --- |
| [N1 (each-year-from-its-own-edition)](../../../docs/decisions.csv#L88) | decided | `masses.py`: `year_input_emissions`; `capss_editions.py`: `edition_path`; `cli.py`: `build_nonco2_files` |
| [N2 (editions-as-published)](../../../docs/decisions.csv#L89) | decided | `capss_editions.py`: `read_edition`, `splice_base_edition` (the C29 exception) |
| [N4 (gap-keeps-gcam-value)](../../../docs/decisions.csv#L91) | decided | `calibration_year_emissions.py`: `input_emission_rows`, `zero_or_keep` |
| [N5 (no-estimate-does-not-block)](../../../docs/decisions.csv#L92) | decided | `calibration_year_emissions.py`: `_blocking`, `contribution_sum`; `settings.py`: `NON_BLOCKING` |
| [N6 (edition-zero-is-a-gap)](../../../docs/decisions.csv#L93) | decided | `masses.py`: `group_status` |
| [N7 (later-undecided-year-zeroed)](../../../docs/decisions.csv#L94) | decided | `calibration_year_emissions.py`: `copied_forward` |
| [N8 (new-species-write-resolved-part)](../../../docs/decisions.csv#L95) | decided | `calibration_year_emissions.py`: `is_partial`, `input_emission_rows` |
| [N9 (zero-gcam-values-booked-elsewhere)](../../../docs/decisions.csv#L96) | decided | `calibration_year_emissions.py`: `zero_or_keep` |
| [N10 (driver-follows-largest-group)](../../../docs/decisions.csv#L97) | decided | `drivers.py`: `choose_driver` |
| [N11 (power-2021-capss-by-default)](../../../docs/decisions.csv#L98) | decided | `settings.py`: `VARIANTS`, `DEFAULT_VARIANT`; `config/constants.py`: `POWER_FACTORS` |
| [N12 (cement-kiln-on-process-heat)](../../../docs/decisions.csv#L99) | decided | `gcam_emission_objects.py`: `NOT_WRITTEN` |
| [N13 (cars-and-rvs-pooled-before-2007)](../../../docs/decisions.csv#L100) | decided | `masses.py`: `splice_groups` |
| [N14 (population-sources-on-fire-exting)](../../../docs/decisions.csv#L101) | decided | `gcam_emission_objects.py`: `emission_object_map` |
| [N15 (pm-species-in-separate-file)](../../../docs/decisions.csv#L102) | decided | `settings.py`: `EXTENSION_XML`, `CORE_SPECIES` |
| [N16 (biomass-power-bc-from-ceds)](../../../docs/decisions.csv#L103) | decided | `calibration_year_emissions.py`: `zero_or_keep` |
| [N17 (bc-and-oc-within-pm25)](../../../docs/decisions.csv#L104) | decided | `carbon_cap.py`: `cap_carbon` |
| [N18 (livestock-nmvoc-from-ceds)](../../../docs/decisions.csv#L105) | decided | `calibration_year_emissions.py`: `zero_or_keep` |
| [N19 (soil-nox-from-ceds)](../../../docs/decisions.csv#L106) | decided | `calibration_year_emissions.py`: `zero_or_keep` |
| [N20 (black-liquor-nox-from-gcam)](../../../docs/decisions.csv#L107) | decided | `calibration_year_emissions.py`: `zero_or_keep` |
| [N21 (keep-gdp-controls)](../../../docs/decisions.csv#L108) | decided | `xml_writer.py`: `xml_body` |
| [N22 (read-in-overrides-for-future-coefficients)](../../../docs/decisions.csv#L109) | decided | `read_ins.py`: `read_in_override_coefficients` |
| [N23 (biomass-bc-oc-shares-of-pm25)](../../../docs/decisions.csv#L110) | decided | `masses.py`: `load_pm25_fractions`, `apply_pm25_fractions` |
| [N24 (drift-check-against-gcamdata)](../../../docs/decisions.csv#L111) | decided | `gcamdata_build.py`: `write_gcamdata_inputs`; `gcamdata_csv.py`: `rows_table`, `activity_basis_table` (what the check compares with, while the check itself is GCAM-KAIST's gcamdata code) |
| [N25 (one-gcam-kaist-pull-request-per-shape-change)](../../../docs/decisions.csv#L112) | decided | not in the code (a rule for GCAM-KAIST pull requests) |
| [N26 (export-only-at-a-release-tag)](../../../docs/decisions.csv#L113) | decided | `gcamdata_csv.py`: `check_release`, `write_gcamdata_tables` |
| [N27 (gcamdata-tables-interface-doc)](../../../docs/decisions.csv#L114) | decided | not in the code ([`docs/gcamdata_tables.md`](../../../docs/gcamdata_tables.md), matching `gcamdata_csv.py`: `GCAMDATA_TABLES`) |
| [N28 (gcamdata-tables-calibration-years-only)](../../../docs/decisions.csv#L115) | decided | `gcamdata_csv.py`: `check_build`, `rows_table`, `members_table`; `cli.py`: `main` |
| [N29 (gcamdata-tables-capss-only)](../../../docs/decisions.csv#L116) | decided | `gcamdata_csv.py`: `check_build`; `cli.py`: `main` |
| [N30 (boats-not-estimated-before-2014)](../../../docs/decisions.csv#L117) | open | `masses.py`: `group_status` (applied until it is decided) |

It also applies decisions that live in other folders. `cli.py` applies
[N3 (years-before-capss-keep-gcam)](../../../docs/decisions.csv#L90) through
`build_nonco2_files`, whose `years` come from `CALIBRATION_YEARS` in `config/constants.py`.
`masses.py` applies [K1 (power-kepco-factors)](../../../docs/decisions.csv#L54) in
`year_input_emissions` (2021 only),
[C10 (proxy-factors-for-new-technologies)](../../../docs/decisions.csv#L32) and
[C13 (not-emitted-overrides)](../../../docs/decisions.csv#L35) in `group_status`, and
[C23 (fishing-and-leisure-boats-on-domestic-fuel)](../../../docs/decisions.csv#L45) in
`group_status` (before 2014, the `not_estimated` splice). `capss_editions.py` (`splice_base_edition`, called by `cli.py`)
applies
[C29 (refinery-categories-capss-2022-removes)](../../../docs/decisions.csv#L51) to the 2021
edition only: the refinery process rows come from the 2022 edition, the one exception to
N2. `gcamdata_csv.py` names it in the Source line's free text, not in the token. `read_ins.py`
applies
[K2 (new-power-technologies-take-kepco-factors)](../../../docs/decisions.csv#L55) in
`future_coefficients` (XML files only). `settings.py` applies
[K10 (kepco-as-plugin)](../../../docs/decisions.csv#L63) in `DEFAULT_VARIANT`.
`calibration_year_emissions.py` (`zero_or_keep`) also zeroes the BC of the district-heat boilers
booked by [G14 (district-heat-boilers-booked)](../../../docs/decisions.csv#L20). The subfolders
implement no decision.

## Start reading at

`cli.py`, function `build_nonco2_files`. It runs the whole step in numbered blocks, each
calling one module, so you can follow any block into its file.
[`docs/gcam_nonco2.md`](../../../docs/gcam_nonco2.md) gives the method, results and caveats in
prose.
