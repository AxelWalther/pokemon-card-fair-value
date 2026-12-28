"""Read by pytest before the tests."""

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # five times faster for small tables
