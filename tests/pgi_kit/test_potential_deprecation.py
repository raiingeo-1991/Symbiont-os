import warnings

import pytest

from pgi.analytic.potential import PGIPotentialAnalyzer, PotentialBoundary


def test_analyzer_warns_that_it_is_deprecated():
    with pytest.warns(DeprecationWarning):
        PGIPotentialAnalyzer([])


def test_undeclared_threshold_is_marked_and_warned():
    b = PotentialBoundary("b1", "x", "y", "ms", 10)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        r = PGIPotentialAnalyzer([b]).analyze({"metrics": {"x": 1, "y": 2}})
    assert r["deprecated"] is True and r["superseded_by"] == "pgi.contracts"
    assert r["findings"][0]["threshold_source"] == "UNDECLARED"
    assert r["warnings"]


def test_declared_threshold_source_is_kept():
    b = PotentialBoundary("b1", "x", "y", "ms", 10, threshold_source="TEST", threshold_source_ref="test_x")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        r = PGIPotentialAnalyzer([b]).analyze({"metrics": {"x": 1, "y": 2}})
    assert r["findings"][0]["threshold_source"] == "TEST" and not r["warnings"]


def test_bad_threshold_source_is_rejected():
    with pytest.raises(ValueError):
        PotentialBoundary("b1", "x", "y", "ms", 10, threshold_source="GUESS", threshold_source_ref="x")
    with pytest.raises(ValueError):
        PotentialBoundary("b1", "x", "y", "ms", 10, threshold_source="TEST")
