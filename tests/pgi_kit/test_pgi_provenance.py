import pytest
from pgi.analytic.provenance import PGIProvenanceVerifier, payload_digest


def record(payload=None, **extra):
    payload = {"event": "anchor", "value": 7} if payload is None else payload
    return {"evidence_id": "ev-1", "source": "EventJournal",
            "source_record_id": "evt-17", "payload": payload,
            "content_hash": payload_digest(payload), **extra}


def test_matching_content_hash_is_not_source_authentication():
    result = PGIProvenanceVerifier().verify_record(record())
    assert result["status"] == "CONTENT_HASH_MATCHED_ANCHOR_UNVERIFIED"
    assert "does not authenticate" in result["limitations"][0]
    assert result["execution_permitted"] is False


def test_matching_declared_anchor_hash_is_reported_conservatively():
    item = record()
    item["anchor_hash"] = item["content_hash"]
    item["anchor_source"] = "caller-declared SIS reference"
    assert PGIProvenanceVerifier().verify_record(item)["status"] == "HASH_AND_DECLARED_ANCHOR_MATCHED"


def test_content_tampering_is_detected():
    item = record()
    item["payload"]["value"] = 8
    assert PGIProvenanceVerifier().verify_record(item)["status"] == "CONTENT_HASH_MISMATCH"


def test_anchor_mismatch_is_detected():
    item = record(anchor_hash="0" * 64)
    assert PGIProvenanceVerifier().verify_record(item)["status"] == "ANCHOR_HASH_MISMATCH"


def test_missing_fields_are_unknown_not_pass():
    result = PGIProvenanceVerifier().verify_record({"evidence_id": "ev-1"})
    assert result["status"] == "INSUFFICIENT_INFORMATION"


def test_invalid_digest_format_is_rejected():
    item = record()
    item["content_hash"] = "xyz"
    assert PGIProvenanceVerifier().verify_record(item)["status"] == "INVALID_DIGEST_FORMAT"


def test_manifest_detects_missing_changed_new_and_unchanged():
    verifier = PGIProvenanceVerifier()
    baseline = [{"evidence_id": "same", "content_hash": "a"},
                {"evidence_id": "gone", "content_hash": "b"},
                {"evidence_id": "edit", "content_hash": "c"}]
    current = [{"evidence_id": "same", "content_hash": "a"},
               {"evidence_id": "edit", "content_hash": "d"},
               {"evidence_id": "fresh", "content_hash": "e"}]
    result = verifier.compare_manifest(baseline, current)
    assert result["counts"] == {"UNCHANGED": 1, "NEW": 1, "MISSING": 1, "CHANGED": 1}


def test_manifest_duplicate_ids_are_rejected():
    rows = [{"evidence_id": "x", "content_hash": "a"},
            {"evidence_id": "x", "content_hash": "b"}]
    with pytest.raises(ValueError, match="duplicate evidence_id"):
        PGIProvenanceVerifier().compare_manifest(rows, [])


def test_empty_manifest_comparison_is_unknown():
    result = PGIProvenanceVerifier().compare_manifest([], [])
    assert result["status"] == "UNKNOWN"


def test_nan_payload_cannot_be_canonicalized():
    with pytest.raises(ValueError):
        payload_digest({"x": float("nan")})
