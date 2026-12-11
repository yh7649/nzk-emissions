# gcam_db: GCAM-KAIST's own non-CO2 emissions, read from its scenario databases

## What this step does

This step reads GCAM-KAIST's Korean non-CO2 emissions as its own model run computes them (from
CEDS), per technology, species and year. The non-CO2 file build needs them to decide, for every
value it does not overwrite, whether to keep GCAM-KAIST's value or set it to zero, and the factor
step compares against them. They are read from GCAM-KAIST's BaseX scenario databases with one
XQuery. This is the only place the package queries a GCAM database itself. APHIAM reads the
scenarios for everything else.

## Reads

- GCAM-KAIST's scenario databases by name (`make gcam-emissions SCENARIO_DBS="nz ref"`), from
  the folder `DB_PATH=` that holds them or else registered in BaseX. The calibration scenario
  must be the one named `ref`. They are KAIST's model output and are not in this repository.
- BaseX itself: `basex` on the PATH, or the command in `BASEX=` (for example the jar that ships
  with GCAM).

## Writes

- `data/interim/gcam_emissions_by_sector/gcam_kaist_nonco2_emissions_detail.csv`, with one row
  per scenario, technology, species and year, in GCAM's units and in kg. The non-CO2 build
  (`../cli.py`) and the factor step (`factors/cli.py`) read it. With `--years`, the years are
  appended to the name (`..._detail_2015-2021.csv`), a copy neither reads.
- Beside it, a by-sector summary, the species not in mass units (CO2_FUG, in MTC) and a
  metadata file, for people.

## How the files fit together

1. `queries/nonco2_emissions_by_sector.xq` is the XQuery. It returns every Non-CO2 emission in
   South Korea, with its sector, subsector, technology, species, year, value and unit.
2. `basex.py` runs an XQuery file through the BaseX command line, on the databases in a given
   folder (through a temporary link when its path has a space) or those registered.
3. `nonco2_by_sector.py` is `make gcam-emissions`. It runs the query once per database, adds the
   CAPSS pollutant name and the mass in kg, and writes the tables.

## Decisions

None. This folder reads GCAM-KAIST's values as they are and implements no model decision.

## Start reading at

`nonco2_by_sector.py`, function `build_nonco2_by_sector_tables`. This one short function goes
from query to tables. The XQuery's header comment says how to register a database in BaseX.
