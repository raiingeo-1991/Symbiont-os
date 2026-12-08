import subprocess
import sys
from pathlib import Path

import pytest

import symbiont_core as core
from core import agent_profile, body_registry, context_bus, permission_gate

PROJECT_ROOT = Path(__file__).resolve().parents[1]

CLASSES = [
    ("AgentProfile", agent_profile, "core.agent_profile"),
    ("Bodies", body_registry, "core.body_registry"),
    ("PermissionGate", permission_gate, "core.permission_gate"),
    ("ContextBus", context_bus, "core.context_bus"),
]


@pytest.mark.parametrize("name,module,_path", CLASSES)
def test_symbiont_core_reexports_the_class(name, module, _path):
    assert getattr(core, name) is getattr(module, name)


@pytest.mark.parametrize("name,module,path", CLASSES)
def test_module_does_not_import_the_core(name, module, path):
    code = f"import sys; import {path}; assert 'symbiont_core' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, check=True)


def test_bodies_read_the_core_hardware_body_at_call_time(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch

    bodies = core.Bodies(tmp_path / "bodies.json")
    # replacing symbiont_core.BODY must still reach Bodies.battery(), as before the extraction
    with patch.object(core, "BODY", SimpleNamespace(battery=lambda: 42.0)):
        assert bodies.battery() == 42.0
    with patch.object(core, "BODY", None):
        assert isinstance(bodies.battery(), float)
    assert body_registry.get_hardware_body() is core.BODY
