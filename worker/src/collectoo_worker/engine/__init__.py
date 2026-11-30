"""The calculation engine (design docs/design/m3-calculation.md §8): pure, deterministic Python.

No I/O, no clock and no float anywhere in this package — `today`, `through` and `known_at` are
parameters, amounts are integer minor units and rates integer micro-percent (a static test,
worker/tests/test_rates.py, scans every module). M3a-1 adds `rates` (the RateBook); the timeline,
the rules and the replay follow in M3a-4.
"""
