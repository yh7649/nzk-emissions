Interim text, to be rewritten by the project owner.

# Refresh or replace an input file

Every downloaded input is recorded by path, URL and SHA-256 in a packaged table, and the fetch
checks each file against its record. Replacing a file therefore means changing its record.

| Input | Its record |
|---|---|
| CAPSS 2021 and 2015, and the OpenStreetMap extract | `src/nzk_emissions/reference/gcam_kaist_input_files.csv` |
| Map layers (boundaries, WorldPop, WorldCover, ship density, EEZ, GPPD, ...) | `src/nzk_emissions/reference/gcam_kaist_spatial_sources.csv` |
| Every CAPSS edition, 1999-2023 | `src/nzk_emissions/reference/capss_editions.csv` |

## Steps

1. **Get the new file** and its checksum: `shasum -a 256 <file>`. Downloads go to `data/raw/`
   under the `path` in the record.
2. **Edit its row**: `sha256`, the URL, and the version or date column. Check the license still
   allows what the table says, and update the README's Licenses section if it changed.
3. **Fetch and check:**

   ```bash
   make validate
   make inputs            # downloads into data/raw/ and checks every checksum
   ```

   For CAPSS and the OpenStreetMap extract, a download with another checksum is deleted, and
   the build stops if the file is required. A map layer with another checksum is kept and
   reported as `checksum differs`. A file already in `data/raw/` is never overwritten, so you
   can try a new file there before recording it. Delete it to fetch the recorded one.

4. **Rebuild what depends on it:**
   - CAPSS 2021: the factors change. Run `make ef-groups`. `make ef-groups-check` fails until
     the reviewed candidate replaces `gcam_kaist_ef_expected.csv`. Log the change as a decision.
   - A map layer: `make surrogates`, then `make all`. Compare `allocation_as_specified.csv`.
   - The OpenStreetMap extract or GPPD: also `make facilities-check`, which lists what changes in
     the facility table. Copy the rebuilt table in after review.
   - A CAPSS edition: `make capss-editions`, then rebuild the non-CO2 files.
5. **A file its source will not serve again unchanged** (a rolling download such as Geofabrik's)
   must be mirrored on the `inputs-v1` release. `make release-inputs` stages it in
   `dist/inputs/`. Upload only with the project owner's agreement, only if the license allows
   redistribution, and delete `dist/` afterwards.
6. **Commit** the table change, and the expected factor table if it moved, saying why.
