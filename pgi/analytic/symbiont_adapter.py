"""Read-only adapter between an existing Symbiont instance and PGI.

No background thread is started. No Symbiont state is written or mutated.
Boundaries must be explicitly supplied with same-unit metric contracts.
"""
from __future__ import annotations

from typing import Iterable

from .core import PGICore
from .observer import PGIObserver
from .potential import PotentialBoundary
from .registry import PGIRegistry
from .evidence import PGIEvidenceCorrelator
from .provenance import PGIProvenanceVerifier


class SymbiontPGIAdapter:
    VERSION = "PGI-SYMBIONT-ADAPTER/1.0"

    def __init__(self, symbiont, boundaries: Iterable[PotentialBoundary] = (),
                 history_size: int = 128):
        if symbiont is None:
            raise ValueError("symbiont instance is required")
        self.symbiont = symbiont
        self.observer = PGIObserver(history_size=history_size)
        self.pgi = PGICore(boundaries=boundaries)
        self.registry = PGIRegistry()
        self.evidence_correlator = PGIEvidenceCorrelator()
        self.provenance_verifier = PGIProvenanceVerifier()
        self._closed = False
        self.observer.attach(symbiont)

    def inventory(self) -> dict:
        """Return source-backed component availability and declared edges."""
        return self.registry.inventory(self.symbiont)

    def observe(self) -> dict:
        if self._closed:
            raise RuntimeError("adapter is closed")
        return self.observer.observe()

    def analyze(self, boundary_id: str, horizon_seconds: float | None = None) -> dict:
        if self._closed:
            raise RuntimeError("adapter is closed")
        history = list(self.observer._history)
        return self.pgi.analyze_boundary(
            boundary_id, history, horizon_seconds=horizon_seconds
        )

    def observe_and_analyze(self, horizon_seconds: float | None = None) -> dict:
        """Collect one snapshot, then analyze every explicitly registered boundary."""
        snapshot = self.observe()
        results = {
            boundary.boundary_id: self.analyze(
                boundary.boundary_id, horizon_seconds=horizon_seconds
            )
            for boundary in self.pgi.boundaries
        }
        return {
            "schema": "PGI-SYMBIONT-INTEGRATION/1",
            "adapter_version": self.VERSION,
            "mode": "READ_ONLY",
            "observation": snapshot,
            "analyses": results,
            "registered_boundary_count": len(self.pgi.boundaries),
            "action": "NONE",
            "execution_permitted": False,
        }

    def correlate_evidence(self, records) -> dict:
        """Correlate explicitly supplied normalized evidence; performs no store writes."""
        if self._closed:
            raise RuntimeError("adapter is closed")
        return self.evidence_correlator.correlate(records)

    def verify_evidence_provenance(self, record: dict) -> dict:
        """Verify a caller-supplied payload digest; no source store is queried."""
        if self._closed:
            raise RuntimeError("adapter is closed")
        return self.provenance_verifier.verify_record(record)

    def compare_evidence_manifest(self, baseline, current) -> dict:
        """Compare caller-supplied manifests; baseline authenticity is not assumed."""
        if self._closed:
            raise RuntimeError("adapter is closed")
        return self.provenance_verifier.compare_manifest(baseline, current)

    def status(self) -> dict:
        return {
            "adapter_version": self.VERSION,
            "mode": "READ_ONLY",
            "closed": self._closed,
            "observer": self.observer.status(),
            "pgi": self.pgi.status(),
            "registered_components": len(self.registry.inventory(self.symbiont)["components"]),
        }

    def close(self) -> bool:
        """Detach observer only; does not shut down Symbiont workers or Core."""
        if self._closed:
            return True
        detached = self.observer.detach()
        self._closed = True
        return detached
