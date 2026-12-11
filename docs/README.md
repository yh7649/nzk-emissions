Interim text, to be rewritten by the project owner.

# Documentation

Every document, grouped by what you need (tutorial, how-to guides, reference, explanation).

## Tutorial: learn by doing

- [Quick start](../README.md#quick-start-a-first-build) in the top README: install, get the
  activity, build, and look at the result.

## How-to guides: get a task done

- [Use or skip the KEPCO power factors](how-to/use_or_skip_kepco_factors.md)
- [Change the emission factors for future model years](how-to/change_future_emission_factors.md)
- [Make the non-CO2 input files and check them in a GCAM run](how-to/make_gcam_nonco2_files.md)
- [Refresh the gcamdata tables when GCAM-KAIST's energy data change](how-to/refresh_gcamdata_tables.md)
- [Refresh or replace an input file](how-to/refresh_an_input_file.md)
- [Split an emission factor group in two](how-to/split_an_emission_factor_group.md)
- [Add a pollutant](how-to/add_a_pollutant.md)
- [Update the KEPCO power factors](how-to/update_kepco_power_factors.md)

## Reference: facts to look up

- [`glossary.md`](glossary.md): every project term, in a sentence or two.
- [`decisions.csv`](decisions.csv): every modeling decision, with its status and where the code
  implements it. IDs start with the topic: S scope, G grouping, C CAPSS mapping and calibration,
  K KEPCO power factors, F future model years, P spatial allocation, N non-CO2 files.
- [`../src/nzk_emissions/README.md`](../src/nzk_emissions/README.md) and the README in each step
  folder: what each file does, what it reads and writes, and its decisions.
- [`../src/nzk_emissions/reference/README.md`](../src/nzk_emissions/reference/README.md): every
  packaged table, column by column.
- [`data_provenance.md`](data_provenance.md): every external data source, its license and how
  it is fetched.
- [`roadmap.md`](roadmap.md): open work.

## Explanation: how the model works and why

Read these in order, since each builds on the one before.

1. [`factors.md`](factors.md): how each GCAM-KAIST technology gets a Korean emission factor, and
   how factor times activity becomes national emissions.
2. [`spatial.md`](spatial.md): how national emissions are spatially allocated to a 0.01° grid and to stacks.
3. [`bundle.md`](bundle.md): what `nzk-emissions build` writes for APHIAM, and the interface
   between the two.
4. [`gcam_nonco2.md`](gcam_nonco2.md): the CAPSS-based non-CO2 input files for GCAM-KAIST.
5. [`gcamdata_tables.md`](gcamdata_tables.md): the tables GCAM-KAIST's data system reads to
   write those files, and the interface between the two.
