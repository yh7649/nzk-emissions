"""Write CAPSS's Korean emissions into GCAM-KAIST's own non-CO2 input files.

GCAM keeps a technology's non-CO2 emissions as a mass for each calibration year (its
calibration-year emissions, ``input-emissions``). It divides that by the technology's driver (an
input such as delivered coal, or its output) to get the coefficient, and carries the last
calibrated coefficient into the future (``NonCO2Emissions::postCalc`` and ``copyGHGParameters`` in
gcam-core). GCAM-KAIST takes Korea's masses from CEDS through the standard data system. This
package writes them from CAPSS instead, through the factor step's emission factor groups, one
calibration year at a time, so GCAM-KAIST's own non-CO2 queries return CAPSS by sector in 2005,
2010, 2015 and 2021 and any scenario copies the 2021 coefficients forward. A missing factor is
never written as zero.

README.md in this folder lists the modules and how they fit together. docs/gcam_nonco2.md gives
the method and caveats.

Reads: nothing (a package marker).
Writes: nothing.
Decisions: none
"""
