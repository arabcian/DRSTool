"""Hypothesis setup shared by the property tests.

CI and a plain test run use a fixed seed and few examples, so a run never fails by luck and stays
short. To search wider by hand:

    DRSTOOL_HYPOTHESIS=deep python -m pytest tests/test_properties_core.py tests/test_properties_gui.py
"""
import os
import unittest

try:
    import hypothesis
except ImportError:
    raise unittest.SkipTest("hypothesis not installed (test-only dependency)")

hypothesis.settings.register_profile(
    "drstool-ci", max_examples=60, deadline=None, derandomize=True, database=None,
    suppress_health_check=[hypothesis.HealthCheck.too_slow])
hypothesis.settings.register_profile(
    "drstool-deep", max_examples=3000, deadline=None, database=None,
    suppress_health_check=[hypothesis.HealthCheck.too_slow])
hypothesis.settings.load_profile(
    "drstool-deep" if os.environ.get("DRSTOOL_HYPOTHESIS") == "deep" else "drstool-ci")
