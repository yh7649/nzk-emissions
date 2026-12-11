Interim text, to be rewritten by the project owner.

# Add a pollutant

The model's pollutants are CAPSS's nine species, in `CAPSS_POLLUTANTS`
(`src/nzk_emissions/config/constants.py`). There are two different jobs.

## Write one more of the nine into the InMAP files

The bundle writes the five species InMAP takes. To write another one, if APHIAM's InMAP setup
can use it, add it to `INMAP_FIELDS` in `config/constants.py`, with the field name it gets in
the grid and stack files (at most ten characters, for the shapefile). Rebuild with `make all`
and check `diagnostics/mass_conservation_check.csv`. The manifest's field list changes, which is
a change to the interface, so agree it with APHIAM first.

## Add a species CAPSS starts to publish

Pollutant names are listed in a few places because each source spells them differently. Add the
new species to each, in CAPSS's column order:

1. `config/constants.py`: `CAPSS_POLLUTANTS`, and `INMAP_FIELDS` if InMAP takes it.
2. `factors/mapping.py`: `CAPSS_HEADER_TOKENS` (CAPSS's header spelling). `load_capss` reads the
   seven descriptor columns and then one column per pollutant (`frame.columns[7:16]` today).
   Widen that slice.
3. `factors/mapping.py`: `GCAM_POLLUTANTS`, if GCAM-KAIST also carries it.
4. `gcam_nonco2/capss_editions.py`: `HEADER_POLLUTANTS`, every spelling across editions.
5. `gcam_nonco2/gcam_emission_objects.py`: `SPECIES` (its GCAM name), or `NOT_WRITTEN`.
6. `gcam_nonco2/gcam_db/nonco2_by_sector.py`: `POLLUTANT_ALIASES`, for GCAM's names.

Then:

- `gcam_kaist_ef_expected.csv` needs one row per group for the new species. Run
  `make ef-groups` and copy the candidate from `results/diagnostics/ef_groups/`.
- Rows in `gcam_kaist_ef_overrides.csv` for groups that cannot emit it.
- `make validate`, `make ef-groups-check` and `make test`.

A group with no estimate for the new species stays blank, never zero
(C14 (leave-real-gaps-blank)).
Log the change as a decision in `docs/decisions.csv`.
