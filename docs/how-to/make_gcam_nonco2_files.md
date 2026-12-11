Interim text, to be rewritten by the project owner.

# Make the CAPSS-based non-CO2 input files and check them in a GCAM run

[`../gcam_nonco2.md`](../gcam_nonco2.md) explains what the files are and why.

## You need

- GCAM-KAIST's scenario databases (BaseX), with the calibration scenario named `ref`. They are
  KAIST's and do not ship with this repository.
- BaseX: `basex` on the PATH, or the jar that ships with GCAM.
- APHIAM's GCAM reader (`make install-standalone`) if you build from the scenarios.
- For the `kepco` variant, the KEPCO plug-in.

## Build the files

1. Fetch every CAPSS edition and check its checksum:

   ```bash
   make capss-editions
   ```

2. Read GCAM-KAIST's own Korean emissions from the databases. `DB_PATH` is the folder that
   holds them (one subfolder per database, `nz/` and `ref/`). Without it, BaseX looks in its
   own database folder, where a database is registered by linking or copying its folder
   (`basex -c LIST` lists what is there).

   ```bash
   make gcam-emissions DB_PATH=<folder> SCENARIO_DBS="nz ref"
   ```

   Add `BASEX="java -cp /path/to/BaseX.jar org.basex.BaseX"` when `basex` is not on the PATH.
   This writes `data/interim/gcam_emissions_by_sector/`, which the next step and
   `make ef-groups` read.

3. Build the files from the scenarios, or from an APHIAM activity folder that includes 2005 and
   2010:

   ```bash
   make gcam-nonco2 SCENARIOS=scenarios        # or ACTIVITY=<folder>
   make gcam-nonco2 SCENARIOS=scenarios POWER_FACTORS=kepco
   ```

   APHIAM's reader takes BaseX from the PATH, or from `APHIAM_BASEX`, and needs the
   scenario folder at a path without spaces (a link or an APFS copy, `cp -cR`, will do).

Or build them from a gcamdata build instead of the databases and the activity folder. Run
gcamdata's driver in a gcam-kaist9 checkout with `write_outputs = TRUE` and `write_xml = TRUE`,
then point at its `outputs/` folder and the checkout (step 2 is then not needed):

```bash
make gcam-nonco2 GCAMDATA_OUT=<checkout>/input/gcamdata/outputs GCAM_KAIST=<checkout>
make gcam-nonco2 GCAMDATA_OUT=... GCAM_KAIST=... SCENARIOS=scenarios   # adds the years after 2021
```

The tables read and the checkout's commit are recorded in
`data/interim/gcam_nonco2_gcamdata/manifest.json`.

The files land in `results/gcam_nonco2/`: `korea_nonco2_capss.xml`, the optional
`korea_nonco2_capss_pm.xml` (PM10 and PM2.5), and tables for checking them.
`gcam_kaist_nonco2_checks.csv` compares the written totals with CAPSS per year and pollutant.
These are the `capss_only` names. The `kepco` build adds `_kepco` before the first dot of every
file name.

## Hand the files to GCAM-KAIST

GCAM-KAIST builds its inputs with its data system (gcamdata), which computes the entries itself
from tables this package writes. gcamdata never calls nzk-emissions. Build gcamdata with
`gcam.KOREA_NONCO2_CAPSS = "none"`, tag the release, check out the tag with no uncommitted
changes, and write the tables from that build:

```bash
make gcamdata-tables GCAMDATA_OUT=<checkout>/input/gcamdata/outputs GCAM_KAIST=<checkout>
```

The command refuses anywhere but at the release tag (N26 (export-only-at-a-release-tag)), and
refuses a gcamdata build made with CAPSS loaded. The tables hold the calibration years only and
come from the `capss_only` build only (N28 (gcamdata-tables-calibration-years-only),
N29 (gcamdata-tables-capss-only)). Copy the four `KOR_nonco2_capss_*.csv` files from
`results/gcam_nonco2/` together into GCAM-KAIST's `input/gcamdata/inst/extdata/emissions/` and
open a pull request there. [`../gcamdata_tables.md`](../gcamdata_tables.md) describes each file
and gcamdata's check. To rebuild them after GCAM-KAIST's energy data change, follow the README's
section "Refreshing the gcamdata CSVs" or, step by step,
[`refresh_gcamdata_tables.md`](refresh_gcamdata_tables.md).

## Load them in GCAM

Copy one variant's pair into GCAM's `input/Korea/` and add them to the configuration after
every global non-CO2 file (`all_energy_emissions.xml`, `all_aglu_emissions*.xml`,
`emission_factor_controls.xml`, `ssp*_emissions_factors*.xml`, ...):

```xml
<Value name = "nonco2_korea_capss">../input/Korea/korea_nonco2_capss.xml</Value>
<Value name = "nonco2_korea_capss_pm">../input/Korea/korea_nonco2_capss_pm.xml</Value>
```

Never load files of both variants. Then run GCAM.

## Check the run

```bash
make gcam-nonco2-check RUN=<output database folder> CONFIG=<configuration.xml> \
    RUN_WITHOUT_FILES=<the same scenario run without the files>
```

The tables go to `results/diagnostics/gcam_nonco2_check/`. `summary.json` counts the problems,
and zero means every written calibration-year mass came back and the files loaded in the right
order. The command exits 1 when something needs a look and 2 when nothing could be compared. By hand, check that
GCAM's log has no "could not find input name" for South Korea.

The check reads the variant from the file names. Versions up to 0.6.0 used the opposite names.
`kepco` files had the plain names and `capss_only` files ended in `_capss_only`. Rename such
files to today's names before you check a run that loads them.

## Release a version

Add one row per variant to `src/nzk_emissions/reference/gcam_kaist_nonco2_versions.csv`, with
the next version, the date, the two body checksums from the build's metadata
(`version.core_sha256`, `version.extension_sha256`) and what changed. Build both variants again,
and the headers now name the version.
