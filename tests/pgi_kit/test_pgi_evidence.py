import pytest
from pgi.analytic.evidence import PGIEvidenceCorrelator


def rec(eid, source, polarity="SUPPORTS", group=None, claim="journal.valid"):
    return {"evidence_id": eid, "source": source, "claim_key": claim,
            "polarity": polarity, "observed_at": "2026-12-09T12:00:00Z",
            "provenance": {"record_id": eid, "locator": "test"},
            "independence_group": group, "freshness": "CURRENT"}


def test_single_source_is_not_confirmation():
    out = PGIEvidenceCorrelator().correlate([rec("e1", "EventJournal")])
    assert out["claims"]["journal.valid"]["status"] == "SINGLE_SOURCE"


def test_different_sources_do_not_claim_independence_without_declaration():
    out = PGIEvidenceCorrelator().correlate([rec("e1", "EventJournal"), rec("e2", "ImmuneMemory")])
    claim = out["claims"]["journal.valid"]
    assert claim["status"] == "MULTI_SOURCE_INDEPENDENCE_UNVERIFIED"
    assert claim["independence_verified_by_pgi"] is False


def test_declared_groups_are_reported_but_not_verified():
    out = PGIEvidenceCorrelator().correlate([rec("e1", "A", group="g1"), rec("e2", "B", group="g2")])
    claim = out["claims"]["journal.valid"]
    assert claim["status"] == "CORROBORATED_BY_DECLARED_GROUPS"
    assert claim["independence_verified_by_pgi"] is False


def test_conflicting_polarities_are_explicit():
    out = PGIEvidenceCorrelator().correlate([rec("e1", "A"), rec("e2", "B", "REFUTES")])
    assert out["claims"]["journal.valid"]["status"] == "CONFLICT"


def test_exact_duplicate_content_is_reported():
    a = rec("e1", "A")
    b = dict(a, evidence_id="e2")
    out = PGIEvidenceCorrelator().correlate([a, b])
    assert out["duplicate_count"] == 1
    assert out["unique_evidence_count"] == 1


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError):
        PGIEvidenceCorrelator().correlate([rec("e1", "A"), rec("e1", "B")])


def test_missing_provenance_rejected():
    item = rec("e1", "A")
    del item["provenance"]
    with pytest.raises(ValueError):
        PGIEvidenceCorrelator().correlate([item])


def test_invalid_polarity_rejected():
    with pytest.raises(ValueError):
        PGIEvidenceCorrelator().correlate([rec("e1", "A", "MAYBE")])


def test_empty_input_is_unknown():
    out = PGIEvidenceCorrelator().correlate([])
    assert out["status"] == "UNKNOWN"
    assert out["claims"] == {}
