Interim text, to be rewritten by the project owner.

# The gcamdata tables: what nzk-emissions ships to GCAM-KAIST's data system

GCAM-KAIST builds its input XML with its data system, gcamdata, an R package that reads CSV
tables. The CAPSS non-CO2 entries for South Korea reach GCAM-KAIST that way. nzk-emissions
writes four tables, a person copies them together into GCAM-KAIST's
`input/gcamdata/inst/extdata/emissions/`, and an R chunk in gcamdata turns them into the
entries of `korea_nonco2_capss.xml` and the K111 table. nzk-emissions ships the outcome of each
rule and CAPSS's emissions per group. R does the arithmetic with gcamdata's own activity, so the
entries follow GCAM-KAIST when its data change. This document is the interface between the two,
as [`bundle.md`](bundle.md) is the interface with APHIAM
(N27 (gcamdata-tables-interface-doc)). To rebuild the tables after GCAM-KAIST's energy data
change, follow the README's section "Refreshing the gcamdata CSVs" or, step by step,
[`how-to/refresh_gcamdata_tables.md`](how-to/refresh_gcamdata_tables.md). The code is
[`gcamdata_csv.py`](../src/nzk_emissions/gcam_nonco2/README.md), and the shape it defines
(`SHAPE` and `GCAMDATA_TABLES`) is the one this page describes.

## 1. The four files

| File | One row per |
|---|---|
| `KOR_nonco2_capss_rows.csv` | emission object, species and calibration year the CAPSS files set, with its outcome |
| `KOR_nonco2_capss_group_mass.csv` | emission factor group, CAPSS pollutant and calibration year |
| `KOR_nonco2_capss_members.csv` | GCAM-KAIST technology and process the rules name |
| `KOR_nonco2_capss_activity_basis.csv` | factor of the recipe of an activity member's flow in a calibration year |

All four come from one run of the `capss_only` build on one gcamdata build, and they go into
GCAM-KAIST together. They hold the calibration years only, 2005, 2010, 2015 and 2021
(N28 (gcamdata-tables-calibration-years-only)). GCAM carries the 2021 factors forward, and
pollution-control settings in gcamdata's R code will decide how future years change, in a later
pull request. There is no KEPCO file (N29 (gcamdata-tables-capss-only)). A later GCAM-KAIST pull
request can add one R file that loads the KEPCO plug-in's power values.

The gcamdata build the tables are read from must be made with `gcam.KOREA_NONCO2_CAPSS = "none"`,
so that the activity and GCAM-KAIST's own values are not already CAPSS's. The exporter checks
this and stops unless the build's `outputs/K111.nonghg_capss_keys.csv` has no data rows. A build
of a gcam-kaist9 commit with no CAPSS layer at all (GCAM-KAIST's master before the CAPSS pull
request merges) gives the same activity and values, so it is accepted too: its gcamdata never
names `gcam.KOREA_NONCO2_CAPSS`, and the build has no list of CAPSS keys.

## 2. The header

Each file starts with gcamdata's header, one physical line per label, then the column names:

```
# File: KOR_nonco2_capss_rows.csv
# Title: ...
# Units: ...
# Description: ...
# Source: nzk-emissions v1.0.0; shape 1; decisions N3, N4, ... . Written by ...
# Column types: ccccicccccllnc
# ----------
supplysector,subsector,stub.technology,...
```

gcamdata reads File, Title and Units from their own line, so none of them wraps. File equals
the file's name. Column types has one readr letter per column (`c` text, `i` whole number, `n`
number, `l` TRUE or FALSE). No cell holds `#`, a line break or `NA`, and a blank cell is empty.

### The Source token

The Source line starts with a token:

```
^nzk-emissions v([0-9]+[.][0-9]+[.][0-9]+); shape ([0-9]+); decisions ([A-Z][0-9]+(, [A-Z][0-9]+)*)[.] 
```

It names the nzk-emissions version, the shape number and the decisions the file carries.
gcamdata does not read the token. It is provenance for people, and nzk-emissions' writer checks
every Source line against it before it writes. The shape number changes whenever what R reads or
accepts changes: a file's columns, column types, key, the codes R accepts or units. Narrowing
the writer's lists to what R already accepts does not change it. The rest of the line records what the
file was made from:

- the nzk-emissions version and commit, and whether the checkout was clean,
- each CAPSS edition used, with its SHA-256,
- the gcamdata build the calibration years came from: the gcam-kaist9 commit, whether it was
  clean, that it was made with `gcam.KOREA_NONCO2_CAPSS` none or that the commit has no CAPSS
  layer, and each gcamdata table read,
  with its SHA-256.

The SHA-256s are for people. R checks values only.

A file written without `make gcamdata-tables` (from the build function, in a test or a trial)
says "DRAFT, not for a GCAM-KAIST pull request" in its Source line.

### The species sentence

The Description of the rows file ends with a sentence that names the species the files drop and
add:

```
Species dropped as no-op: ([A-Za-z0-9_.]+(, [A-Za-z0-9_.]+)*)[.] New species under N8: ([A-Za-z0-9_.]+(, [A-Za-z0-9_.]+)*)[.]$
```

The first list names the species the files would write only as zeros where GCAM-KAIST has no
value. Such entries change nothing in GCAM, so the files leave them out. The second lists the
species CAPSS adds where GCAM-KAIST has none
(N8 (new-species-write-resolved-part)). A species in the first list is not in the second.
gcamdata does not read the sentence. It is for people, and the writer checks it before it
writes.

## 3. The columns

A blank cell is allowed only in the columns marked "may be blank". The key columns are unique
together.

### `KOR_nonco2_capss_rows.csv`

Column types `ccccicccccllnc`. Key: `supplysector`, `subsector`, `stub.technology`,
`Non.CO2`, `year`. Units: Tg in `basis_gcam_value`, no values in the other columns.

| Column | Type | What it holds |
|---|---|---|
| `supplysector`, `subsector`, `stub.technology` | c | the emission object |
| `Non.CO2` | c | the GCAM species |
| `year` | i | the calibration year |
| `header` | c | the GCAM table the value goes to: `InputEmissions`, `StbTechOutputEmissions`, `OutputEmissions`, `OutputEmissionsAg` or `InputEmissionsUnmgd`, the five GCAM-KAIST's XML chunk accepts |
| `input.name` | c | the input the emissions are driven by, blank on output-driven headers |
| `xml` | c | `korea_nonco2_capss.xml` or `korea_nonco2_capss_pm.xml` (N15 (pm-species-in-separate-file)) |
| `outcome` | c | what R does: `write`, `zero` or `cap` (below) |
| `groups` | c | the contributing groups, joined by `\|`. May be blank, on `zero` and `cap` rows |
| `k111` | l | TRUE on the calibration rows K111 puts in place of L111 |
| `partial` | l | TRUE on the N8 rows written from the part CAPSS resolves |
| `basis_gcam_value` | n | GCAM-KAIST's own value at this key, in Tg, as nzk-emissions read it from gcamdata. Blank where that value is absent or not above 0 |
| `status` | c | each row's status in the build, copied to the output and never read |

The outcomes:

- `write`: sum each listed group's CAPSS emissions over its members on this emission object.
  A group's emissions divide among its activity members in proportion to their activity.
- `zero`: a deliberate 0 (N7 (later-undecided-year-zeroed), N9 (zero-gcam-values-booked-elsewhere)).
- `cap`: scale GCAM-KAIST's own BC or OC so they fit within the written PM2.5
  (N17 (bc-and-oc-within-pm25)).

An emission object, species and year with no row keeps GCAM-KAIST's own value
(N4 (gap-keeps-gcam-value)).

### `KOR_nonco2_capss_group_mass.csv`

Column types `cccincc`. Key: `group_id`, `pollutant`, `year`. Units: Tg.

| Column | Type | What it holds |
|---|---|---|
| `group_id` | c | the emission factor group |
| `pollutant` | c | the CAPSS pollutant: `CO`, `NOx`, `SOx`, `VOCs`, `NH3`, `PM10`, `PM2.5`, `BC` or `OC` |
| `Non.CO2` | c | the GCAM species the emissions go to |
| `year` | i | the calibration year |
| `value` | n | the group's CAPSS emissions. Blank on proxy rows |
| `pool_id` | c | groups with the same `pool_id` in a year share one factor, their summed emissions over their summed activity (N13 (cars-and-rvs-pooled-before-2007)). May be blank |
| `proxy_source_group_id` | c | on proxy rows, the group whose factor in the same pollutant and year this group takes (C10). May be blank |

BC and OC of the biomass groups N23 (biomass-bc-oc-shares-of-pm25) names are its shares of the
group's CAPSS PM2.5. CAPSS itself has no OC. Gaps, pairs a process cannot emit
(C12, C13 (not-emitted-overrides)), groups CAPSS has no estimate for and TSP
(N12 (cement-kiln-on-process-heat)) have no row, because none adds to a sum. A proxy group with
no activity member in the calibration years (the hydrogen and hybrid groups today) has no row
either, since it divides nothing there.

### `KOR_nonco2_capss_members.csv`

Column types `cccccccccccccc`. Key: `sector`, `subsector`, `technology`, `process`. Units: none
(no values, activity units are in `activity_unit`).

| Column | Type | What it holds |
|---|---|---|
| `sector_type` | c | `supplysector`, `AgSupplySector`, `pass-through-sector`, `resource`, `renewresource` or `demographics` |
| `sector`, `subsector`, `technology` | c | the GCAM-KAIST technology |
| `process` | c | the process within it whose emissions the group covers |
| `group_id` | c | the emission factor group |
| `role` | c | `activity` (its activity divides the group's emissions), `booked` (counted in another group, N9, G14 (district-heat-boilers-booked)) or `none` (no direct emissions here) |
| `activity_flow` | c | `input` or `output` |
| `activity_flow_name` | c | the input or output whose activity counts |
| `activity_unit` | c | its unit: `EJ`, `Mt`, `Mt N`, `billion pass-km`, `billion ton-km`, `Pcal`, `thous`, `thous km2` or `index` |
| `object_supplysector`, `object_subsector`, `object_technology` | c | the emission object its emissions go to |
| `rule_id` | c | the nzk-emissions membership rule |

`activity_flow`, `activity_flow_name` and `activity_unit` are filled exactly on `role`
`activity` rows. A `none` row's group is `market_transfer`, `none_on_site` or
`excluded_fgas` (G15). Listing every technology the rules name, `none` ones included, lets
gcamdata tell a technology the rules chose to leave out from one they never saw. The rules
see the technologies with a row in the calibration years, so one that first runs later (today
the hydrogen technologies, which have no calibrated output) is not listed.

### `KOR_nonco2_capss_activity_basis.csv`

Column types `ccccinciicccc`. Key: `supplysector`, `subsector`, `technology`,
`activity_flow_name`, `year`, `term`, `factor`. Units: as in the `unit` column.

Each activity nzk-emissions divided by is one key of the first five columns. Its rows give the
value and a recipe that reads the same value again from the build. The recipe is a sum of
terms, and each term is the product of its factors 1, 2 and so on. A factor is the sum of `source_column` over the rows of
`source_table` that match `source_filter`.

| Column | Type | What it holds |
|---|---|---|
| `supplysector`, `subsector`, `technology` | c | the activity member's technology (`supplysector` holds the AgSupplySector name on agricultural rows) |
| `activity_flow_name` | c | its flow, as in the members file |
| `year` | i | the calibration year |
| `value` | n | the activity nzk-emissions divided each group's emissions by, the same on every row of a key |
| `unit` | c | one of the members file's `activity_unit` codes |
| `term` | i | the term, from 1, or 0 on an activity that is 0 by structure |
| `factor` | i | the factor within its term, numbered 1, 2 and so on without gaps |
| `op` | c | `*` or `/` (factor 1 is always `*`), or `none` on term 0 |
| `source_table` | c | the gcamdata table the factor reads. May be blank, on term 0 only |
| `source_column` | c | the column summed. May be blank where `source_table` is |
| `source_filter` | c | `column=value` pairs joined by `;`. A backslash goes before a `\`, `;` or `=` inside a name, and R reads the escapes left to right. May be blank where `source_table` is |

The recipes record the level-2 tables the model reads, never a level-1 table rebuilt and rounded.
The one exception is population, `L101.Pop_thous_R_Yh`. The forms used:

- Power: each cooling technology is its own key with one term, its output
  (`L2233.StubTechProd_elec_cool`) over its efficiency (`L2233.StubTechEff_elec_cool`).
- Fuel inputs gcamdata calibrates directly: one lookup in the `StubTechCalInput` table.
- Industry, refining, fertilizer and desalination inputs: output (`StubTechProd`) times the
  coefficient nzk-emissions used, the regional `StubTechCoef` where there is one, else the
  global one.
- Transport output: fuel input times load factor over coefficient (`L254`, `sce` CORE).
- Crop N fertilizer: production (`L2012`) times the coefficient (`L2062`).
- Unmanaged land: the allocation table (`L2231`) at the leaf GCAM's XML keeps.
- Urban and industrial processes: the sector's demand times the technology's calibrated value
  over the sector's sum (`L231`).

A key that is 0 by structure has one row, term 0, `op` `none` and value 0. Its filter names the
rows that would hold the activity: a missing fertilizer coefficient, a transport output whose
coefficient or load factor cannot be used while its fuel is 0, or a year in which the technology
has no row. An empty `source_table` means no table could hold it. R stops if such a filter ever
matches a nonzero row. Where two members share one activity (crop residue burning and field
dust share a crop's production), the key is written once.

The values are written at full precision (`%.17g`). No (key, term, factor) repeats, and every
value is finite.

## 4. The checks before writing

The writer checks every table against its shape and refuses to write if one breaks it. It
checks the columns and their order, blank cells outside the "may be blank" columns, cells that
do not match their type, `#`, line breaks or `NA` in a cell, codes outside the allowed lists and
duplicate keys. In the activity basis file it checks every recipe rule above. Term 0 comes only
with `op` `none`, value 0 and factor 1. Factor 1 is always `*`, factors are numbered without
gaps, and each key has one value and unit. Filters must parse as R reads them and name a column
once and not the column summed, and the recipes read level-2 tables only. In the group mass
file a group names each `Non.CO2` once a year, `value` is blank exactly on proxy rows and 0 or
more on the others, and a proxy row has no `pool_id`, as R requires. The Source token and the
species sentence must have the form section 2 gives, and no species may be both dropped and new.
Across the four files it checks what R's own checks would stop on:

- every group a row names has an activity member,
- every group with emissions has an activity member,
- every proxy row's source group has a valued row in the same pollutant and year,
- a pool joins two or more groups in one unit,
- every group a row names has an activity member on that row's emission object.

The tests (`tests/test_gcam_nonco2_gcamdata_csv.py`) run the same checks on every file a
small build writes.

## 5. The drift check

gcamdata checks the shipped tables against its own data each time it builds
(N24 (drift-check-against-gcamdata)). It does two different things. The lists below are the
checks on drift. K111 also stops on a group with CAPSS mass and no activity in the build, and on
written BC above the PM2.5 written beside it.

- **It stops on a change in structure.** An energy row (`k111` TRUE) with a `basis_gcam_value`
  whose key L111 no longer has, a Korean technology with calibration-year activity and no row in
  the members file, or an activity recipe that no longer reads: a column gone, a factor that
  matches no row, a missing or infinite value, a division by 0, or a 0-by-structure filter that
  now matches a nonzero row. The tables searched for that activity are the ones nzk-emissions
  read it from, listed in the members file's Description. L242 and L252 are left out, because no
  configuration loads them.
- **It warns and goes on when only values moved.** The activity it computes differs from the
  activity basis file's `value`, or GCAM-KAIST's own value on a `k111` or `cap` row differs from
  `basis_gcam_value` (a blank counts as 0), by more than 1e-6 relative.
- **It also stops when a file is malformed or its parts disagree, and on a few other changes.**
  This list is not complete. K111's and K299's headers give every stop. Among them are a
  repeated key, a proxy without its source's factor or in another unit than its source, pooled
  groups that count the same activity member, two energy rows that land on one L111 key once
  renamed, a cap row whose own BC or OC GCAM carries by an activity the basis file lacks, an
  energy cap row without GCAM-KAIST's own value, and a table of GCAM-KAIST's own values that
  lacks a column. K111 also warns when a group's emissions fall on an entry no row names (they
  are lost) and when a PM2.5 row comes to 0 beside cap rows (they keep GCAM-KAIST's own values).

Some things it does not check. On the other rows `basis_gcam_value` is a record for people, and
gcamdata does not compare it. Members with `role` `booked` or `none` have no existence check. A
row outside L111 on a technology GCAM-KAIST no longer has, unless a check above stops it, becomes
an XML entry GCAM skips (the headers use `nocreate`). A `write` or `zero` row does so with no
message. A `cap` row with a filled `basis_gcam_value` warns first, as moved, because its own
value is then blank and counts as 0.

Every message says how to refresh and points to the README's section "Refreshing the gcamdata
CSVs". Build gcamdata with `gcam.KOREA_NONCO2_CAPSS = "none"`, rerun `make gcamdata-tables` on
that build, copy every table of that one run into GCAM-KAIST together, then set the option back
and rebuild. Every step, from a fresh clone, is in
[`how-to/refresh_gcamdata_tables.md`](how-to/refresh_gcamdata_tables.md).

## 6. Writing them for a pull request

```bash
make gcamdata-tables GCAMDATA_OUT=<checkout>/input/gcamdata/outputs GCAM_KAIST=<checkout>
```

The command refuses unless the checkout is clean and its HEAD is at the tag of the package's
version, `v<version>` (N26 (export-only-at-a-release-tag)), so the version in every token names
a real release. It also refuses a gcamdata build made with CAPSS loaded, a solved run
(`ACTIVITY` or `SCENARIOS`) and the `kepco` variant. The files land in `results/gcam_nonco2/`.

A change to the shape (a new shape number) goes to GCAM-KAIST in one pull request with the new
files and the R change, and gcamdata's tests check the real shipped files
(N25 (one-gcam-kaist-pull-request-per-shape-change)).
