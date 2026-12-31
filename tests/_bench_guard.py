"""Real-data protection for the measurement scripts (bench_*.py).

They import ``tests/_testenv`` first, which points the app at a throwaway
folder - but only when the app has not been imported yet. On 2026-12-13 a
helper imported ``backend`` first, so the app kept the real ``data/`` folder
and bench_readers wrote 3 manga + 3 books (and usage counts) into it. This
check looks at the folder the ALREADY-IMPORTED app really uses and stops
before anything is written. (An ``assert`` would be skipped under ``python -O``.)
"""
from __future__ import annotations

import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def refuse_real_data(data_dir, project_root=PROJECT_ROOT, script: str = "benchmark") -> None:
    real = os.path.realpath(str(data_dir))
    root = os.path.realpath(str(project_root))
    if real == root or real.startswith(root + os.sep):
        raise SystemExit(f"{script}: refusing to run - the app's data folder is {real}, inside the project "
                         f"(real user data). Import tests/_testenv BEFORE any backend module.")
