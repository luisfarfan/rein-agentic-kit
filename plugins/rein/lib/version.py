"""The one place REIN's version lives.

`bin/rein` and the records REIN writes (ship state, gate log, quick record, review
episode) read it from here; `tests/test_version_lock.py` pins it against the packaging files.
"""

VERSION = "2.5.2"
