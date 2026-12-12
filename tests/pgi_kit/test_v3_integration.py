import tempfile
from pathlib import Path
from pgi import ShadowComparator, SymbiontSnapshotAdapter
from pgi.shadow.persistent import PersistentShadowHistory
from pgi.shadow.backup import create_backup, restore_backup

def snap(t, count=11):
    return {"schema":"PGI-SYMBIONT-ADAPTER/0.1", "captured_at":t, "source":"existing_symbiont_instance", "components": {"immune_memory":{"status":"MATCH","records_checked":count}, "sis_integrity":{"status":"MATCH","anchored_records":count}, "immunity_worker":{"status":"OBSERVED","running":True,"last_run":t}}}

def test_comparator_ignores_capture_and_worker_times():
    result=ShadowComparator().compare(snap("t1"),snap("t2"))
    assert result["status"] == "UNCHANGED"

def test_comparator_detects_semantic_change():
    result=ShadowComparator().compare(snap("t1"),snap("t2",12))
    assert result["status"] == "CHANGED"

def test_comparator_marks_unknown_component_as_unknown():
    after=snap("t2"); after["components"]["sis_integrity"]["status"]="UNKNOWN"
    assert ShadowComparator().compare(snap("t1"),after)["status"] == "UNKNOWN"

def test_persistent_history_and_backup_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"history.jsonl"; b=Path(d)/"backup.jsonl"; r=Path(d)/"restored.jsonl"
        h=PersistentShadowHistory(p); h.append(snap("t1"),captured_at="t1")
        assert h.verify()["valid"]
        assert create_backup(h,b)["verified"]
        assert restore_backup(b,r)["verified"]
        assert PersistentShadowHistory(r).verify()["valid"]

def test_snapshot_adapter_requires_existing_instance():
    try: SymbiontSnapshotAdapter(None)
    except ValueError: pass
    else: raise AssertionError("None must be rejected")
