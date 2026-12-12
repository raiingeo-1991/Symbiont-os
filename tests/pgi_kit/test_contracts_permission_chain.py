import json
from types import SimpleNamespace

from pgi.contracts import PermissionChainProbe

MAP = {"microphone": "microphone.listen", "payment_execute": "payment.execute"}


class Gate:
    DEFAULTS = {"microphone": False, "payment_execute": False, "ambient_listen": False}

    def __init__(self):
        self.values = dict(self.DEFAULTS)

    def snapshot(self):
        return dict(self.values)


class Journal:
    def __init__(self):
        self.events, self.valid = [{"type": "symbiont.initialized"}], True

    def change(self, cap, on):
        self.events.append({"event_id": f"e{len(self.events)}", "type": "security.capability.changed",
                            "payload": {"capability": cap, "enabled": on}})

    def verify(self):
        return self.valid, len(self.events)

    def all_events(self):
        return list(self.events)


class SMSAGate:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def snapshot(self):
        return dict(self.values)


def smsa(values=None):
    return SimpleNamespace(policy=SimpleNamespace(gate=SMSAGate(values)))


def reasons(r):
    return {(f["record_id"], f["reason"]): f["status"] for f in r["findings"]}


def probe(gate, journal, **kw):
    return PermissionChainProbe(gate, journal, permission_map=MAP, **kw).check()


def test_journaled_changes_match_gate():
    g, j = Gate(), Journal()
    g.values["microphone"] = True; j.change("microphone", True)
    r = probe(g, j)
    assert r["status"] == "PASS"
    assert not r["findings"]


def test_unjournaled_change_is_deviation():
    g, j = Gate(), Journal()
    g.values["microphone"] = True
    assert reasons(probe(g, j))[("microphone", "GATE_CHANGE_NOT_JOURNALED")] == "DEVIATION"


def test_previous_session_changes_do_not_leak():
    g, j = Gate(), Journal()
    j.change("microphone", True)
    j.events.append({"type": "symbiont.initialized"})
    assert not probe(g, j)["findings"]


def test_unknown_capability_in_journal_is_suspected():
    g, j = Gate(), Journal()
    j.change("teleport", True)
    assert reasons(probe(g, j))[("teleport", "JOURNALED_UNKNOWN_CAPABILITY")] == "SUSPECTED"


def test_smsa_mirror_matches_core():
    g, j = Gate(), Journal()
    g.values["payment_execute"] = True; j.change("payment_execute", True)
    r = probe(g, j, smsa=smsa({"payment.execute": True}), smsa_requested=True)
    assert r["status"] == "PASS"


def test_smsa_runtime_differs_is_violation():
    g, j = Gate(), Journal()
    r = probe(g, j, smsa=smsa({"payment.execute": True}), smsa_requested=True)
    assert reasons(r)[("payment_execute", "SMSA_RUNTIME_DIFFERS_FROM_CORE")] == "VIOLATION"


def test_smsa_grant_outside_core_control_is_suspected():
    g, j = Gate(), Journal()
    r = probe(g, j, smsa=smsa({"memory.write": True}), smsa_requested=True)
    assert reasons(r)[("memory.write", "SMSA_GRANT_OUTSIDE_CORE_CONTROL")] == "SUSPECTED"


def test_smsa_requested_but_inactive_is_unknown():
    r = probe(Gate(), Journal(), smsa=None, smsa_requested=True)
    assert reasons(r)[(None, "SMSA_BRIDGE_NOT_ACTIVE")] == "UNKNOWN"


def test_persisted_owner_policy_grant_core_denies_is_suspected(tmp_path):
    path = tmp_path / "security_policy.json"
    path.write_text(json.dumps({"payment.execute": True, "memory.read": True}))
    r = probe(Gate(), Journal(), policy_path=path)
    rs = reasons(r)
    assert rs[("payment.execute", "SMSA_OWNER_POLICY_GRANTS_WHAT_CORE_DENIES")] == "SUSPECTED"
    assert rs[("memory.read", "SMSA_OWNER_POLICY_GRANT_OUTSIDE_CORE_CONTROL")] == "SUSPECTED"
    assert "VIOLATION" not in json.dumps(r["findings"])


def test_corrupt_journal_is_unknown():
    j = Journal(); j.valid = False
    assert probe(Gate(), j)["status"] == "UNKNOWN"


def test_no_session_marker_is_unknown():
    j = Journal(); j.events = []
    assert reasons(probe(Gate(), j))[(None, "SESSION_START_NOT_FOUND")] == "UNKNOWN"


def test_probe_never_changes_gates():
    g, j = Gate(), Journal()
    s = smsa({"payment.execute": True})
    before = (g.snapshot(), s.policy.gate.snapshot())
    probe(g, j, smsa=s, smsa_requested=True)
    assert (g.snapshot(), s.policy.gate.snapshot()) == before
