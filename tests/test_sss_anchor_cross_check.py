"""SSS is one chain: events -> Immune Memory -> SIS anchors.

Immune Memory's hash chain is unkeyed, so a full rewrite of its database
passes its own verify(). The keyed SIS anchors must be compared with it.
"""

import sqlite3

import pytest

from core.sss.immune_memory import ImmuneMemory
from symbiont_core import Symbiont


def rewrite_immune_record(root, predicate, new_summary):
    """Attacker: change one record and recompute the whole unkeyed chain."""
    db = sqlite3.connect(root / "immune_memory.sqlite3")
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute("SELECT * FROM immune_evidence ORDER BY sequence")]
    target = next(row for row in rows if predicate(row))
    previous = "0" * 64
    for row in rows:
        if row["sequence"] == target["sequence"]:
            row["summary"] = new_summary
        row["previous_hash"] = previous
        row.pop("record_hash")
        digest = ImmuneMemory._record_hash(row)
        db.execute(
            "UPDATE immune_evidence SET summary = ?, previous_hash = ?, record_hash = ? WHERE sequence = ?",
            (row["summary"], previous, digest, row["sequence"]),
        )
        previous = digest
    db.commit()
    db.close()


@pytest.fixture
def root(tmp_path):
    return tmp_path / "symbiont"


def test_healthy_chain_passes_cross_check(root):
    sym = Symbiont(root=root, show_recovery_phrase=False)
    try:
        sym.run_immunity_scan()
        sss = sym.status()["sss"]
        assert sss["state"] == "healthy"
        assert sss["anchor_cross_check"]["valid"] is True
    finally:
        sym.close()


def test_rewritten_scan_evidence_is_detected(root):
    sym = Symbiont(root=root, show_recovery_phrase=False)
    sym.run_immunity_scan()
    sym.close()

    rewrite_immune_record(
        root,
        lambda row: row["source_event_type"].startswith("immune."),
        "Сканер ничего не нашёл",
    )

    sym = Symbiont(root=root, show_recovery_phrase=False)
    try:
        assert ImmuneMemory(root / "immune_memory.sqlite3").verify()[0] is True
        sss = sym.status()["sss"]
        assert sss["state"] == "degraded"
        assert sss["anchor_cross_check"]["valid"] is False
        assert sss["anchor_cross_check"]["mismatched"]

        report = sym.run_immunity_scan()
        check = next(
            item for item in report["integrity_diagnostics"]["checks"]
            if item["component"] == "sss_anchor_cross_check"
        )
        assert check["status"] == "FAIL"
    finally:
        sym.close()


def test_unanchored_evidence_is_detected(root):
    sym = Symbiont(root=root, show_recovery_phrase=False)
    try:
        sym.immune_memory.record_evidence(
            source_event_id="manual-unanchored",
            source_event_type="security.manual",
            source_event_hash="a" * 64,
            evidence_kind="fact",
            summary="Записано без якоря",
            incident_id="manual",
            details={},
        )
        check = sym.sis_integrity.cross_check(sym.immune_memory)
        assert check["valid"] is False
        assert len(check["unanchored_evidence"]) == 1
    finally:
        sym.close()
