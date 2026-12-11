# The interpreter: PYTHON_INTERPRETER when given, else this checkout's .venv, else the main
# checkout's .venv (a git worktree has none of its own and shares it).
GIT_COMMON_DIR := $(shell git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
ifeq ($(origin PYTHON_INTERPRETER),undefined)
PYTHON_INTERPRETER := $(firstword $(wildcard $(CURDIR)/.venv/bin/python \
	$(if $(GIT_COMMON_DIR),$(dir $(GIT_COMMON_DIR)).venv/bin/python)))
endif
ifeq ($(strip $(PYTHON_INTERPRETER)),)
PYTHON_INTERPRETER = $(error No .venv here or in the main checkout: run `make install` there, or set PYTHON_INTERPRETER=<python>)
endif
# Run this checkout's code, not the checkout the shared venv's editable install points at.
export PYTHONPATH := $(CURDIR)/src$(if $(PYTHONPATH),:$(PYTHONPATH))
export NZK_EMISSIONS_HOME ?= $(CURDIR)

# ACTIVITY=<folder>  an APHIAM activity folder (manifest.json, schema aphiam/gcam-activity/1),
#                    for `make all` and `make activity`. APHIAM's `make activity` writes one
# SCENARIOS=<folder> instead of ACTIVITY: GCAM scenarios (XML files or BaseX folders), read with
#                    APHIAM's reader (`make install-standalone`). Example:
#                    `make all SCENARIOS=scenarios`
# GCAMDATA_OUT=<folder> GCAM_KAIST=<folder>  for `make gcam-nonco2`: a gcamdata build's outputs/
#                    folder and the gcam-kaist9 checkout that made it (its input/gcamdata/xml/):
#                    the calibration-year activity and GCAM-KAIST's own emissions come from them.
#                    ACTIVITY or SCENARIOS, if also set, give the XML files the years after 2021.
#                    Also for `make gcamdata-tables`, from a build made with
#                    gcam.KOREA_NONCO2_CAPSS = "none" (calibration years only, capss_only)
# Optional overrides:
#   BASEX="java -cp /path/to/BaseX.jar org.basex.BaseX"  BaseX for `make gcam-emissions`
#   DB_PATH=<folder>             the folder holding the BaseX databases for `make gcam-emissions`
#                                (default: the databases registered in BaseX)
#   INPUTS_URL=<url or folder>   where `make inputs` fetches the mirrored input files
#   EF_MULTIPLIERS=<path>        emission factor multipliers (docs/how-to/change_future_emission_factors.md)
#   OUTPUT_DIR=<folder>          where `make all` writes the bundle (default: model_inputs/emissions_bundle)
#   GCAM_DIR=<path to gcam-v9>   for `make gcam-nonco2-check`
#   POWER_FACTORS=capss_only|kepco  power's emission factors for every target that builds or
#                                checks outputs (all, bundle, trend-sensitivity, stack-sensitivity, ef-groups,
#                                gcam-nonco2, gcam-nonco2-check). capss_only: calibrated to CAPSS
#                                2021 like every other sector. kepco: KEPCO's, from the
#                                nzk-emissions-kepco plug-in (its non-CO2 files end in _kepco).
#                                Default: POWER_FACTORS in src/nzk_emissions/config/constants.py,
#                                now capss_only. ef-groups-check and gcamdata-tables always use
#                                capss_only
#   STRICT=1                     `make test` and `make check` fail on any skipped test
#                                (tests/conftest.py): before a release or non-CO2 files, run
#                                `make check STRICT=1 NZK_EMISSIONS_HOME=<workspace with data>`
ifdef BASEX
export NZK_EMISSIONS_BASEX := $(BASEX)
endif
ifdef INPUTS_URL
export NZK_EMISSIONS_INPUTS_URL := $(INPUTS_URL)
endif
ifneq ($(filter 1 yes true,$(STRICT)),)
export NZK_EMISSIONS_STRICT_TESTS := 1
endif
SCENARIO_DBS ?= nz ref
# The standalone extra's APHIAM requirement, as pyproject.toml pins it.
APHIAM_PIN = $(shell sed -n 's/^ *"\(aphiam @ [^"]*\)".*/\1/p' pyproject.toml)

SURROGATE_WEIGHTS := $(NZK_EMISSIONS_HOME)/data/interim/spatial/gcam_kaist_surrogate_weights.parquet
REFERENCE := src/nzk_emissions/reference
TREND_MULTIPLIERS := $(NZK_EMISSIONS_HOME)/results/diagnostics/ef_groups/gcam_kaist_ef_multipliers_historical_trend.csv
POWER_OPTION = $(if $(POWER_FACTORS),--power-factors $(POWER_FACTORS),)

.PHONY: help install all inputs activity require-activity bundle trend-sensitivity stack-sensitivity \
	install-standalone require-input \
	ef-groups ef-groups-check capss-editions gcam-emissions gcam-nonco2 gcamdata-tables \
	gcam-nonco2-check \
	surrogates facilities-check release-inputs \
	validate format lint test check clean

help:
	@awk 'BEGIN {FS = ":.*?## "} /^##@/ {printf "\n\033[1m%s\033[0m\n", substr($$0, 5)} \
		/^[a-zA-Z0-9-]+:.*?## / {printf "  \033[36m%-24s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

##@ Quick start: `make install`, then `make all ACTIVITY=<APHIAM activity folder>`

install:  ## Create the venv and install the package with the dev and spatial extras
	python3 -m venv .venv
	.venv/bin/pip install -e ".[dev,spatial]"

# pip keeps an installed APHIAM of the same version even when its commit is not the pin, so the
# second step reinstalls the pinned commit.
install-standalone:  ## Add APHIAM's GCAM reader at the pinned commit (replacing any other) so the build can read GCAM scenarios itself
	@test -x .venv/bin/pip || { echo "No .venv here: run this in the checkout that owns the venv (not a worktree)"; exit 1; }
	.venv/bin/pip install -e ".[standalone]"
	.venv/bin/pip install --no-deps --force-reinstall "$(APHIAM_PIN)"

all: require-input  ## Fetch missing inputs, then build the emissions bundle for every scenario in ACTIVITY or SCENARIOS
	$(PYTHON_INTERPRETER) -m nzk_emissions.run.cli build $(if $(ACTIVITY),--activity "$(ACTIVITY)",--scenarios "$(SCENARIOS)") $(if $(EF_MULTIPLIERS),--ef-multipliers "$(EF_MULTIPLIERS)",) $(if $(OUTPUT_DIR),--output-dir "$(OUTPUT_DIR)",) $(POWER_OPTION)

# The map layers are fetched even when an input file fails, and the target still fails after them.
inputs:  ## Fetch CAPSS from its publishers and the pinned OpenStreetMap extract from the release, then the open map layers (about 2 GB)
	$(PYTHON_INTERPRETER) -m nzk_emissions.run.input_files --fetch; status=$$?; \
		$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.sources --fetch && exit $$status

require-activity:
	@test -n "$(ACTIVITY)" || { echo "Set ACTIVITY to an APHIAM activity folder, e.g. ACTIVITY=../APHIAM/results/runs/aphiam/korea/activity"; exit 1; }

require-input:
	@test -n "$(ACTIVITY)$(SCENARIOS)" || { echo "Set ACTIVITY to an APHIAM activity folder, or SCENARIOS to a folder of GCAM scenarios"; exit 1; }
	@test -z "$(ACTIVITY)" -o -z "$(SCENARIOS)" || { echo "Set ACTIVITY or SCENARIOS, not both"; exit 1; }

##@ The emissions bundle (run/, spatial/)

activity: require-activity  ## Import an APHIAM activity folder (ACTIVITY=...) into this workspace
	$(PYTHON_INTERPRETER) -m nzk_emissions.run.activity --activity "$(ACTIVITY)"

bundle: $(SURROGATE_WEIGHTS)  ## Write the emissions bundle: emissions grid and stack files per scenario-year
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.bundle $(if $(EF_MULTIPLIERS),--ef-multipliers "$(EF_MULTIPLIERS)",) $(POWER_OPTION)

trend-sensitivity: $(SURROGATE_WEIGHTS)  ## The historical-trend sensitivity run (F1, constant-factors-from-2021)
	@test -f $(TREND_MULTIPLIERS) || { echo "$(TREND_MULTIPLIERS) is missing; run make ef-groups first."; exit 1; }
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.bundle --ef-multipliers $(TREND_MULTIPLIERS) \
		--output-dir $(NZK_EMISSIONS_HOME)/model_inputs/historical_trend_sensitivity $(POWER_OPTION)

# P19 (stack-height-sensitivity): every stack 30% lower and 30% higher, masses unchanged.
stack-sensitivity: $(SURROGATE_WEIGHTS)  ## The stack-height sensitivity runs: every stack's height x 0.7 and x 1.3 (P19, stack-height-sensitivity)
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.bundle --stack-height-scale 0.7 \
		--output-dir $(NZK_EMISSIONS_HOME)/model_inputs/stack_height_sensitivity/minus_30 $(POWER_OPTION)
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.bundle --stack-height-scale 1.3 \
		--output-dir $(NZK_EMISSIONS_HOME)/model_inputs/stack_height_sensitivity/plus_30 $(POWER_OPTION)

##@ Spatial allocation (spatial/)

$(SURROGATE_WEIGHTS): $(wildcard $(REFERENCE)/gcam_kaist_spatial_*.csv) $(REFERENCE)/gcam_kaist_road_class_weights.csv
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.surrogates

surrogates:  ## Rebuild the per-district surrogate weights on the 0.01-degree grid (about 7 GB RAM)
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.surrogates

facilities-check:  ## Rebuild the facility table from GPPD and OpenStreetMap (coal stacks copied, not rebuilt), and fail if it differs
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.facilities --check

##@ Emission factors (factors/, values pinned by the expected factor table)

ef-groups:  ## Calibrate on ref (or CALIBRATION_SCENARIO=label), apply to every scenario, write diagnostics
	$(PYTHON_INTERPRETER) -m nzk_emissions.factors.cli $(if $(EF_MULTIPLIERS),--ef-multipliers "$(EF_MULTIPLIERS)",) $(if $(CALIBRATION_SCENARIO),--calibration-scenario $(CALIBRATION_SCENARIO),) $(POWER_OPTION)

ef-groups-check:  ## Rebuild the emission factor table (power calibrated to CAPSS 2021) and fail if any factor differs from the expected factor table
	$(PYTHON_INTERPRETER) -m nzk_emissions.factors.cli --check

##@ Non-CO2 input files for GCAM-KAIST (gcam_nonco2/)

capss-editions:  ## Fetch every CAPSS edition (1999-2023) from air.go.kr, check its SHA-256, write per-edition diagnostics
	$(PYTHON_INTERPRETER) -m nzk_emissions.gcam_nonco2.capss_editions --fetch --summary

gcam-emissions:  ## GCAM-KAIST's own emissions from the BaseX databases SCENARIO_DBS (in DB_PATH, or registered in BaseX)
	$(PYTHON_INTERPRETER) -m nzk_emissions.gcam_nonco2.gcam_db.nonco2_by_sector --scenario-dbs $(SCENARIO_DBS) $(if $(DB_PATH),--db-path "$(DB_PATH)",)

gcam-nonco2: $(if $(GCAMDATA_OUT),,require-input)  ## CAPSS-based non-CO2 input files for GCAM-KAIST, 2005, 2010, 2015 and 2021 (ACTIVITY=<folder with those years> or SCENARIOS=<folder>, or GCAMDATA_OUT=<gcamdata outputs/> GCAM_KAIST=<gcam-kaist9 checkout> with ACTIVITY or SCENARIOS for the years after 2021. Add POWER_FACTORS=kepco for KEPCO's 2021 power)
	$(PYTHON_INTERPRETER) -m nzk_emissions.gcam_nonco2.cli $(if $(ACTIVITY),--activity "$(ACTIVITY)",$(if $(SCENARIOS),--scenarios "$(SCENARIOS)",)) $(if $(GCAMDATA_OUT),--gcamdata-out "$(GCAMDATA_OUT)",) $(if $(GCAM_KAIST),--gcam-kaist "$(GCAM_KAIST)",) $(POWER_OPTION)

gcamdata-tables:  ## The four tables GCAM-KAIST's gcamdata reads, for a pull request: the capss_only gcam-nonco2 build of the calibration years from GCAMDATA_OUT (a gcamdata build made with gcam.KOREA_NONCO2_CAPSS = "none") and GCAM_KAIST, only from a clean checkout at the release tag (README.md, Refreshing the gcamdata CSVs)
	@test -n "$(GCAMDATA_OUT)" -a -n "$(GCAM_KAIST)" || { echo "Set GCAMDATA_OUT=<gcamdata outputs/> and GCAM_KAIST=<gcam-kaist9 checkout>"; exit 1; }
	$(PYTHON_INTERPRETER) -m nzk_emissions.gcam_nonco2.cli --gcamdata-tables --gcamdata-out "$(GCAMDATA_OUT)" --gcam-kaist "$(GCAM_KAIST)" --power-factors capss_only

gcam-nonco2-check:  ## Check a GCAM run that loaded the non-CO2 files (RUN=<BaseX folder, scenario XML or emissions CSV> [CONFIG=<configuration xml>] [SCENARIO=<name>] [DATE=<run date>] [GCAM_DIR=<folder GCAM ran in>] [RUN_WITHOUT_FILES=<run without the files>] [POWER_FACTORS=<capss_only or kepco, default: the one CONFIG loads>])
	$(PYTHON_INTERPRETER) -m nzk_emissions.gcam_nonco2.run_check.cli "$(RUN)" $(if $(CONFIG),--config "$(CONFIG)",) $(if $(SCENARIO),--scenario $(SCENARIO),) $(if $(DATE),--date $(DATE),) $(if $(GCAM_DIR),--gcam-dir "$(GCAM_DIR)",) $(if $(RUN_WITHOUT_FILES),--run-without-files "$(RUN_WITHOUT_FILES)",) $(POWER_OPTION)

##@ Maintenance

release-inputs:  ## Copy the mirrored input files into dist/inputs/ for upload to the inputs release
	$(PYTHON_INTERPRETER) -m nzk_emissions.run.input_files --release-dir dist/inputs

validate:  ## Check the packaged reference tables agree with each other
	$(PYTHON_INTERPRETER) -m nzk_emissions.factors.cli --validate-only
	$(PYTHON_INTERPRETER) -m nzk_emissions.spatial.rules --validate-only
	$(PYTHON_INTERPRETER) -m nzk_emissions.run.input_files --validate-only

format:  ## Apply the formatter
	$(PYTHON_INTERPRETER) -m ruff format src tests

lint:  ## Lint and check import ordering
	$(PYTHON_INTERPRETER) -m ruff check src tests

test:  ## Run the tests, listing each skip. Data tests need NZK_EMISSIONS_HOME, and STRICT=1 fails any skip
	$(PYTHON_INTERPRETER) -m pytest -q

check:  ## Everything that must pass before a commit: formatting (checked, not applied), lint, tests
	$(PYTHON_INTERPRETER) -m ruff format --check src tests
	$(MAKE) --no-print-directory lint test

clean:  ## Remove caches and build artifacts
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache build dist *.egg-info
