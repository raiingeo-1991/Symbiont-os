"""Semantic comparison for PGI snapshots; no persistence or source mutation."""
from __future__ import annotations
from typing import Any

_VOLATILE_KEYS = {"captured_at", "last_run"}

def _normalize(value: Any):
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in sorted(value.items()) if k not in _VOLATILE_KEYS}
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    return value

def _diff(a: Any, b: Any, path: str = ""):
    out=[]
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a)|set(b)):
            p=f"{path}.{key}" if path else str(key)
            if key not in a: out.append({"path":p,"classification":"APPEARED","before":None,"after":b[key]})
            elif key not in b: out.append({"path":p,"classification":"MISSING_OR_UNAVAILABLE","before":a[key],"after":None})
            else: out.extend(_diff(a[key],b[key],p))
    elif isinstance(a,list) and isinstance(b,list):
        if a != b: out.append({"path":path,"classification":"VALUE_CHANGED","before":a,"after":b})
    elif a != b: out.append({"path":path,"classification":"VALUE_CHANGED","before":a,"after":b})
    return out

class ShadowComparator:
    VERSION="PGI-SHADOW-COMPARATOR/1.0"
    def compare(self, before: dict, after: dict) -> dict:
        if not isinstance(before,dict) or not isinstance(after,dict):
            return {"status":"ERROR","reason":"SNAPSHOT_MUST_BE_OBJECT","changes":[]}
        if before.get("schema") != after.get("schema"):
            return {"status":"UNKNOWN","reason":"SCHEMA_MISMATCH","changes":[]}
        a=_normalize(before); b=_normalize(after)
        # Missing/unavailable component status is uncertainty, not a confirmed change.
        changes=_diff(a,b)
        uncertain = any(
            c["classification"] == "MISSING_OR_UNAVAILABLE" or
            c["path"].endswith(".status") and c.get("after") == "UNKNOWN"
            for c in changes
        )
        return {"status":"UNKNOWN" if uncertain else "CHANGED" if changes else "UNCHANGED",
                "compared":True,"changes":changes,"volatile_fields_ignored":sorted(_VOLATILE_KEYS)}
