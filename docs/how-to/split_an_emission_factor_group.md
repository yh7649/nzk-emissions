Interim text, to be rewritten by the project owner.

# Split an emission factor group in two

Use this when one group holds sources whose factors differ and whose mix a scenario changes.
The worked example is the ship split of C23 (fishing-and-leisure-boats-on-domestic-fuel), in
which fishing and leisure boats left `trn_shipping` for a new group,
`trn_shipping_fishing_leisure`. Every step below edits a table in `src/nzk_emissions/reference/`,
and no code changes.

1. **Log the decision.** Add a row to `docs/decisions.csv` with the next ID in its topic, a
   short name, one sentence, status `open` or `decided`, and the folder and code it touches.
   Add it to the Decisions table of that folder's README.

2. **Add the group** to `gcam_kaist_ef_groups.csv`: a new `group_id`, its `process`,
   `activity_unit` and `factor_method` (`capss_2021_calibrated` if CAPSS has its own rows).

3. **Send GCAM technologies to it** in `gcam_kaist_ef_group_gcam_rules.csv`. Rules are regular
   expressions on sector, subsector and technology. The first match per technology and process
   wins, so put the narrower rule where it matches first. If both groups use the same
   technology (both ship groups burn Domestic Ship fuel), give the new rule its own `process`
   (`fishing_leisure`), so the technology carries both.

4. **Send CAPSS rows to it** in `gcam_kaist_ef_group_capss_rules.csv` (category levels 1-3 and
   fuel as regular expressions, and the first match wins). Put the narrower rule first, as the
   `(어선|레저)` row sits above the catch-all ship row.

5. **Allocate it** with one row in `gcam_kaist_spatial_rules.csv`: grid or point, its district
   basis (`capss` for its own CAPSS districts) and its surrogate.

6. **Optional rows.** `gcam_kaist_ef_overrides.csv` takes rows for species it cannot emit, and
   `gcam_kaist_nonco2_edition_splices.csv` takes them if older CAPSS editions do not separate the
   two groups. Each splice row needs a `method`. `pool` gives the two groups one factor, their
   pooled mass over their pooled activity (cars and RVs before 2007). Use it only when the two
   groups share no technology, or the shared activity counts twice. `not_estimated` keeps the
   old class's mass on `into_group_id` over its own activity, and the new group is not estimated
   in those editions (CAPSS has one ship class before 2014, and both ship groups take Domestic
   Ship fuel).

7. **Check and rebuild:**

   ```bash
   make validate          # the tables agree with each other
   make ef-groups         # writes the candidate expected table and diagnostics
   make ef-groups-check   # fails: the new group and the old one changed
   ```

   Read `results/diagnostics/ef_groups/` (the group summary and the 2021 consistency with
   CAPSS). The national 2021 totals should not move. When the new factors are right, copy
   `results/diagnostics/ef_groups/gcam_kaist_ef_expected.csv` over the packaged one.

8. **Commit** the tables, the expected factor table and the decision together, and say why in
   the message, with the decision's ID and short name. Run `make format lint test` first.
