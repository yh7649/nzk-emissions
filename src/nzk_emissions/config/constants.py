"""The model's constants that more than one step uses: years, pollutants, units and the grid.

A constant that only one module uses stays in that module, with a comment saying what it is.
Changing a value here changes every step that imports it.

Reads: nothing.
Writes: nothing.
Decisions: S2 (base-year-2021), S3 (capss-2021-match-not-a-test), N3
(years-before-capss-keep-gcam), P1 (grid-format-and-boundaries), K10 (kepco-as-plugin), N11
(power-2021-capss-by-default), C29 (refinery-categories-capss-2022-removes), C22
(ships-and-flights-on-international-fuel), F2 (past-source-years-scale-with-population)
"""

from __future__ import annotations

# --------------------------------------------------------------------------------- power factors

# K10 (kepco-as-plugin) and N11 (power-2021-capss-by-default): which emission factors power
# uses, in every output (the emissions bundle, the factor table and the non-CO2 files for
# GCAM-KAIST).
#   "capss_only" (default): factors calibrated to CAPSS 2021, like every other sector.
#   "kepco": the KEPCO emission factors, from the optional nzk-emissions-kepco plug-in.
# Change it here, or for one run with --power-factors kepco (make POWER_FACTORS=kepco).
# Installing the plug-in does not change it.
POWER_FACTORS = "capss_only"

# ------------------------------------------------------------------------------ region and years

# The GCAM region this package models.
GCAM_REGION = "South Korea"

# S2 (base-year-2021): every factor is calibrated on this year, GCAM-KAIST's last calibration
# year, by dividing CAPSS 2021 emissions by the scenario's 2021 activity.
BASE_YEAR = 2021

# S3 (capss-2021-match-not-a-test): 2021 matches CAPSS by construction, so the 2021 factors are
# tested on GCAM's previous calibration year instead, against CAPSS 2015.
OUT_OF_SAMPLE_YEAR = 2015

# GCAM-KAIST's calibration years, the years the non-CO2 input files write from CAPSS.
# N3 (years-before-capss-keep-gcam): CAPSS starts in 1999, so GCAM's 1975 and 1990 are not
# listed and keep GCAM-KAIST's own values.
CALIBRATION_YEARS = (2005, 2010, 2015, 2021)

# Every GCAM period after the last calibration year, to 2100, GCAM-KAIST's last period
# (F2 (past-source-years-scale-with-population)). Read-in coefficients and read-in overrides are
# constants from 2021, so the non-CO2 files write them to every one of these periods. The
# bundle takes its years from the activity instead (spatial/bundle.py: build_bundle).
FUTURE_MODEL_YEARS = tuple(range(2025, 2101, 5))

# The years a standalone build (--scenarios) asks APHIAM's GCAM reader for: the out-of-sample
# year, the base year and every later period. The reader keeps the years a scenario has and
# lists the rest as missing, so a scenario that ends in 2050 gives activity to 2050. APHIAM's
# own runs ask for the years in its Korea region config.
ACTIVITY_YEARS = (OUT_OF_SAMPLE_YEAR, BASE_YEAR, *FUTURE_MODEL_YEARS)

# C29 (refinery-categories-capss-2022-removes): CAPSS 2021's refinery process category is
# replaced by this later edition's rows, district by district and for all nine pollutants, for
# every reader of the 2021 edition (the factor build, the bundle's district shares and the
# non-CO2 files). NAIR's 2022 report credits the category's drop to new emission factors for
# sulfur recovery, product processing and storage VOC. Each entry is a (level 1, level 2)
# category. Every other row of the 2021 edition stays as published, and the earlier
# calibration years keep their own editions.
CAPSS_SPLICE_EDITION = 2022
CAPSS_2021_SPLICES = (("생산공정", "석유제품산업"),)

# CAPSS's pseudo-province (and pseudo-district) for the open sea, beyond the water assigned to a
# coastal district. C22 (ships-and-flights-on-international-fuel): the ships' mass CAPSS books
# here is held at 2021 in the bundle, so the factor step needs the name as well as ``spatial/``.
OPEN_SEA_PROVINCE = "바다"

# The scenario label (the scenario file's name) the factor build (``make ef-groups``) and the
# non-CO2 files calibrate on unless told otherwise. The bundle calibrates every scenario itself.
DEFAULT_CALIBRATION_SCENARIO = "ref"

# ------------------------------------------------------------------------------------ pollutants

# The nine species CAPSS publishes, in its column order: the factor table's pollutants. TSP, PM10
# and PM2.5 are nested size classes (PM2.5 is part of PM10, which is part of TSP), and BC is
# part of PM2.5.
CAPSS_POLLUTANTS = ("CO", "NOx", "SOx", "TSP", "PM10", "PM2.5", "VOCs", "NH3", "BC")

# The same pollutants in snake_case, for column names that carry a pollutant and a unit
# (``pm25_kg``, ``nox_share``). The stored pollutant values keep CAPSS's names above.
POLLUTANT_COLUMN = {p: p.lower().replace(".", "") for p in CAPSS_POLLUTANTS}

# The pollutants InMAP takes, and the field name each has in the emissions bundle's files: the
# bundle writes these 5 of the 9 CAPSS species (not CO, TSP, PM10 or BC).
INMAP_FIELDS = {"VOCs": "VOC", "NOx": "NOx", "NH3": "NH3", "SOx": "SOx", "PM2.5": "PM2_5"}
INMAP_POLLUTANTS = list(INMAP_FIELDS)

# ------------------------------------------------------------------------------------------ units

# Megawatt-hours in an exajoule (GCAM reports energy in EJ, and KEPCO's power factors are per MWh).
MWH_PER_EJ = 1e18 / 3.6e9

# Kilograms in a teragram (GCAM reports emissions in Tg).
KG_PER_TG = 1e9

# ----------------------------------------------------------------------------- the emissions grid

# P1 (grid-format-and-boundaries): the emissions grid, 124-132 E and 32-39 N in 0.01-degree
# cells. 0.01 degrees is finer than Global InMAP's smallest nest (2.5/64 x 2/64 degrees, about
# 3.5 km over Korea), so InMAP, not this grid, sets the effective resolution. The box covers
# mainland Korea, Jeju, Ulleung and Dokdo, and about 78% of the Korean EEZ's area.
EMISSIONS_GRID_WEST = 124.0
EMISSIONS_GRID_NORTH = 39.0
EMISSIONS_GRID_DX = 0.01
EMISSIONS_GRID_NX = 800
EMISSIONS_GRID_NY = 700

# The working grid the surrogates are built on: each emissions-grid cell split into 5 x 5 pixels,
# so district boundaries and small map features cut cells more precisely.
FINE_FACTOR = 5
