"""MangaVerse AI test suite (stdlib unittest; no cloud, no extra deps).

Data isolation lives in ``tests/_testenv.py``. Every test module imports it
before any ``backend`` module, so isolation holds however the suite is started.
"""
from . import _testenv  # noqa: F401
