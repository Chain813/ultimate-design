"""Single source of truth for the UltimateDESIGN application version.

Versioning policy (pure 3-part SemVer, no ``-hot.N`` suffix):
- Ordinary fixes, UX polish, or incremental features -> PATCH + 1 (e.g. 7.4.1 -> 7.4.2)
- Major feature updates -> MINOR + 1, PATCH = 0 (e.g. 7.4.x -> 7.5.0)
- Generational or breaking milestones -> MAJOR + 1, MINOR = PATCH = 0 (e.g. 7.x.x -> 8.0.0)
"""

__version__ = "7.5.0"
# Only bump MIN_SHELL_VERSION on Electron shell or Python runtime breaking changes;
# ordinary/minor/major bumps stay compatible so existing shells take seamless hot-updates.
MIN_SHELL_VERSION = "7.4.0"
