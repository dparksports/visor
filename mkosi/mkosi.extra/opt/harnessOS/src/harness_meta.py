"""M30-0: the single source of truth for the release version.

Every surface — the pyproject metadata, the CLI banner, the docs — reads
the version from here. Nothing else hardcodes it.
"""

__version__ = "3.0.0"
