"""Checks a GCAM run that loaded the non-CO2 files against the files themselves.

When GCAM-KAIST runs with ``korea_nonco2_capss.xml`` (and ``korea_nonco2_capss_pm.xml``), its
own output should report every written calibration-year mass back. A sector, subsector or
technology name the run does not have is skipped silently (the files use ``nocreate``), so a
missing entry is the sign of a renamed or removed technology.

The files come in two variants, one per power-factor choice (``settings.VARIANTS``), with different
names. ``capss_only`` writes ``korea_nonco2_capss.xml`` and its tables, and ``kepco`` writes the
same names with ``_kepco`` before the extension. The check compares the run with the tables of the
variant whose files the configuration loads, or of ``--power-factors`` (default: ``POWER_FACTORS``
in ``config/constants.py``) without a configuration, and matches the loaded files' versions within
that variant.

README.md in this folder lists the modules and how they fit together.

Reads: nothing (a package marker).
Writes: nothing.
Decisions: none
"""
