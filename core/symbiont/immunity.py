"""Иммунитет Сима: сканирование, учения, лечение, отчёты PGI.

Вынесено из class Symbiont (symbiont_core.py) без изменения поведения.
Symbiont наследует ImmunityMixin, поэтому self здесь — это сам Symbiont.
Иммунитет обнаруживает и предлагает; права исправлять сам по себе он не даёт.
"""
from __future__ import annotations

import threading

from core.sss.evidence_cursor import (
    CATCH_UP_BATCH, STAGE_MEMORY_WRITE, EvidenceDeliveryError, deliver_evidence,
)
from core.sss.evidence_domains import is_evidence_event_type
from core.sss.immune_memory import Suspicions
from core.sss.sis_integrity import key_from_file
from core import provenance
from core.symbiont import _core


class ImmunityMixin:
    def sis_key(self, purpose):
        """Ключ для печати памяти, печати TSK и ловушек; None — ключа нет.

        SIS выключается, когда испорчена иммунная память или его якоря. Ключ при этом цел, и берётся он тогда прямо
        из файла: одно сломанное звено не должно гасить ловушки и печати, они нужны как раз в такую минуту.
        """
        sis = getattr(self, "sis_integrity", None)
        try:
            return sis.derive_key(purpose) if sis is not None else key_from_file(self.root / "sis_integrity", purpose)
        except Exception:
            return None

    def _startup_immune_cross_check(self):
        """Compare keyed SIS anchors with Immune Memory right at start.

        Immune Memory refills its facts from the journal at start, so a deleted
        database looks healthy on its own; only the keyed anchors show what is
        gone (for example scan evidence that is not in the journal).
        """
        if self.immune_memory is None or self.sis_integrity is None:
            return
        try:
            check = self.sis_integrity.cross_check(self.immune_memory)
        except Exception as exc:
            self.immune_cross_check = {"valid": None, "error_type": type(exc).__name__}
            return
        self.immune_cross_check = check
        if check.get("valid") is not False:
            return
        summary = {
            "anchors_without_evidence": len(check.get("anchors_without_evidence") or []),
            "mismatched": len(check.get("mismatched") or []),
            "unanchored_evidence": len(check.get("unanchored_evidence") or []),
        }
        # Kept apart from immune_memory_error, which successful recordings reset.
        self.immune_cross_check_error = (
            "SIS cross-check failed at start: "
            + ", ".join(f"{k}={v}" for k, v in summary.items())
        )
        try:
            self.journal.append("security.immune_cross_check_failed", summary)
        except Exception:
            pass

    def _record_immune_evidence(self, event):
        """Persist security, economy, quest, income and work events as factual evidence."""
        event_type = str(event.get("type", ""))
        # Один список доменов на всех: слушатель, курсор доставки и проба PGI.
        if not is_evidence_event_type(event_type):
            return
        if self.immune_memory is None:
            return

        # Та же функция доставки, что у курсора (core/sss/evidence_cursor.py):
        # формат доказательства один, иначе повторная доставка — «конфликт».
        # Сорвавшееся здесь событие догонит курсор: при запуске, в цикле
        # ImmunityWorker или по команде «иммунитет доставка».
        try:
            deliver_evidence(event, self.immune_memory, self.sis_integrity)
        except EvidenceDeliveryError as exc:
            # EventJournal isolates observer failures; expose them on Core.
            message = f"{type(exc.cause).__name__}: {exc.cause}"
            if exc.stage == STAGE_MEMORY_WRITE:
                self.immune_memory_error = message
            else:
                self.immune_memory_error = None
                self.sis_integrity_error = message
            return
        self.immune_memory_error = None
        if self.sis_integrity is not None:
            self.sis_integrity_error = None

    def evidence_catch_up(self, max_events=CATCH_UP_BATCH):
        """Догнать доставку доказательств по курсору; вернуть её состояние.

        Только доставка уже записанных событий в ImmuneMemory/SIS: ничего не
        пропускает, не чинит и не даёт прав.
        """
        delivery = getattr(self, "evidence_delivery", None)
        if delivery is None:
            return {"delivery_state": "DISABLED",
                    "error": getattr(self, "evidence_delivery_error", None)}
        return delivery.catch_up(max_events=max_events)

    def sar_evaluate(self):
        """SAR в режиме тени: оценить состояние по существующим проверкам.

        Только наблюдение: ничего не блокирует, не разрешает и не чинит.
        """
        shadow = getattr(self, "sar_shadow", None)
        if shadow is None:
            return {"mode": "shadow", "operational_state": None,
                    "error": getattr(self, "sar_shadow_error", None) or "SAR не создан"}
        return shadow.evaluate()

    def _autonomous_immunity_scan(self):
        """Read-only cycle for ImmunityWorker: discovery and diagnostics only."""
        report = self.run_immunity_scan()
        checks = report.get("integrity_diagnostics", {}).get("checks", [])
        scan_evidence = report.get("scan_evidence") or {}
        summary = {
            "ok": report.get("ok"),
            "errors": list(report.get("errors") or []),
            "integrity_fail": sum(item.get("status") == "FAIL" for item in checks),
            "candidate_count": int(scan_evidence.get("candidate_count", 0)),
            "result": report.get("result"),
        }
        # One cycle: the scan, then PGI's contract checks recorded as suspicions.
        try:
            found = self.record_pgi_findings()
            summary["pgi_suspicions"], summary["pgi_findings"] = found.get("recorded", 0), found.get("findings", [])
        except Exception as exc:
            summary["pgi_error"] = type(exc).__name__
        # Integration hardening: the joints between components, every cycle.
        try:
            from pgi.contracts import IntegrationChainProbe
            from pgi.contracts.integration_chain import finding_keys
            summary["integration_findings"] = finding_keys(IntegrationChainProbe.from_symbiont(self).check())
        except Exception as exc:
            summary["integration_error"] = type(exc).__name__
        # The immune system drills itself (pgi.sandbox.drill), when the code changed or
        # once a day: Law Gate → authority → sandbox → attack polygon → completeness →
        # suspicions → vaccine drafts → owner decision. It detects; it never accepts a
        # risk and never fixes. Only what is new and undecided becomes an alert.
        try:
            drill = self.run_immunity_drill()
            if drill is not None:
                summary["sandbox"] = drill
        except Exception as exc:
            summary["sandbox"] = {"ran": False, "error": type(exc).__name__}
        # Evidence delivery: deliver what the live listener could not record.
        try:
            summary["evidence_delivery"] = self.evidence_catch_up().get("delivery_state")
        except Exception as exc:
            summary["evidence_delivery_error"] = type(exc).__name__
        # Law, articles 15–17: the Law's hash and the journal are checked every cycle.
        try:
            law_report = self.law_check(record=True)
            summary["law_deviations"] = law_report.get("counts", {}).get(_core.law_module.DEVIATION, 0)
            summary["law_alarm"] = bool(law_report.get("alarm"))
        except Exception as exc:
            summary["law_error"] = type(exc).__name__
        # SAR in shadow mode reads everything above; it decides nothing, it only reports.
        try:
            sar = self.sar_evaluate()
            summary["sar"] = {key: sar.get(key) for key in (
                "operational_state", "decision_gate", "worse", "changed", "error")}
        except Exception as exc:
            summary["sar"] = {"error": type(exc).__name__}
        return summary

    _ONE_DRILL = threading.Lock()

    def run_immunity_drill(self, *, force=False):
        """Учения иммунитета. Сами идут раз в день и после правки кода; force — владелец просит сейчас."""
        from pgi.sandbox.drill import ImmunityDrill
        with self._ONE_DRILL:                       # фоновые и по просьбе владельца: только по очереди
            return ImmunityDrill(self.root, law_guard=self.law, immune_memory=self.immune_memory,
                                 sis_integrity=self.sis_integrity, journal=self.journal).run(force=force)

    def pgi_chain_reports(self):
        """Read-only: every PGI chain check this installation can run."""
        reports = []
        try:
            from pgi.contracts import (
                MemoryJournalProbe, ImmuneChainProbe, ContinuityChainProbe,
                PermissionChainProbe, default_contract, baseline_threshold,
            )
        except Exception:
            return reports
        probe = MemoryJournalProbe(self.memory, self.journal)
        try:
            window = baseline_threshold(
                probe.observed_delays(), unit="seconds",
                multiplier=_core.PGI_TRANSITION_BASELINE_MULTIPLIER,
                floor=_core.PGI_TRANSITION_BASELINE_FLOOR_SECONDS,
                min_samples=_core.PGI_TRANSITION_BASELINE_MIN_SAMPLES,
            )
        except ValueError:
            window = None
        reports.append(MemoryJournalProbe(self.memory, self.journal, default_contract(window)).check())
        if self.immune_memory is not None:
            reports.append(ImmuneChainProbe(self.journal, self.immune_memory, self.sis_integrity).check())
        reports.append(ContinuityChainProbe(
            self.journal, self.continuity_shadow, self.root / "continuity" / "ledger.jsonl").check())
        reports.append(PermissionChainProbe(
            self.permissions, self.journal, smsa=self.smsa, smsa_requested=self.smsa_requested,
            permission_map=self.smsa_permission_map, policy_path=self.root / "security_policy.json",
        ).check())
        try:
            from pgi.contracts import IntegrationChainProbe
            reports.append(IntegrationChainProbe.from_symbiont(self).check())
        except Exception:
            pass
        return reports

    def record_pgi_findings(self):
        """Record PGI contract findings as anchored suspicions (hypotheses, never facts).

        ``findings`` — ключи находок для владельца. О стыках компонентов ImmunityWorker говорит отдельно, а запись,
        которая дошла до журнала с опозданием, уже дошла: это не новость.

        Подозрение, которого проверка больше не находит, закрывается, если этот договор она сейчас действительно
        проверила. ``closed`` — сколько закрыто.
        """
        found, reports = [], self.pgi_chain_reports()
        for report in reports:
            contract = (report.get("contract") or {}).get("contract_id")
            found += [(report, finding, {"contract": finding.get("transition") or contract,
                                         "record": finding.get("record_id"), "reason": finding.get("reason")})
                      for finding in report.get("findings") or []
                      if finding.get("status") in self.PGI_RECORDED_STATUSES]
        findings = sorted({f"{key['contract']}|{key['record']}|{key['reason']}" for report, _, key in found
                           if not str(report.get("version", "")).startswith("PGI-INTEGRATION")
                           and key["reason"] != "DELIVERED_LATE"})
        if self.immune_memory is None or self.sis_integrity is None:
            return {"recorded": 0, "reason": "immune memory or SIS unavailable", "findings": findings}
        suspicions, now = Suspicions(self.immune_memory, self.sis_integrity), set()
        for report, finding, key in found:
            identity = _core.hashlib.sha256(_core.canonical_json(key).encode("utf-8")).hexdigest()
            suspicions.found(identity, source_id="pgi-finding-" + identity, event_type="immune.pgi.finding.candidate",
                             source_hash=identity,
                             summary=f"PGI {finding.get('status')}: {key['contract']} {key['reason']}",
                             details={**key, "status": finding.get("status"), "pgi_version": report.get("version")})
            now.add(identity)
        checked, unsure = self._checked_contracts(reports)
        closed = sum(suspicions.gone(identity, "проверка договоров PGI")
                     for identity, item in suspicions.open("immune.pgi.finding").items()
                     if identity not in now and item["details"].get("contract") in checked
                     and (item["details"].get("contract"), item["details"].get("record")) not in unsure)
        return {"recorded": len(now), "findings": findings, "closed": closed}

    @staticmethod
    def _checked_contracts(reports):
        """Договоры, которые PGI сейчас проверил, и записи, о которых не смог сказать ничего."""
        checked, unsure = set(), set()
        for report in reports:
            contract = (report.get("contract") or {}).get("contract_id")
            counts = {contract: report.get("counts")} if contract else report.get("counts") or {}
            blind = {(f.get("transition") or contract, f.get("record_id")) for f in report.get("findings") or []
                     if f.get("status") == "UNKNOWN"}
            if any(f.get("reason") == "CHECK_FAILED" for f in report.get("findings") or []):
                continue                            # проверка сорвалась посередине: где именно, не видно
            unsure |= blind
            checked |= {name for name, by in counts.items() if by and (name, None) not in blind}
        return checked, unsure

    def run_p2p_drill(self, *, record=True):
        """Owner-started attack drill on throw-away nodes (fresh keys, 127.0.0.1 only)."""
        _core.sys.path.insert(0, str(_core.Path(_core.__file__).resolve().parent / "experiments" / "active_immunity"))
        from p2p_drill import P2PDrill
        report = P2PDrill(_core.Path(_core.__file__).resolve().parent).run()
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        stamp = _core.datetime.now(_core.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = reports / f"p2p-drill-{stamp}.json"
        _core.atomic_write(path, _core.json.dumps(report, ensure_ascii=False, indent=2))
        report["report_path"] = str(path)
        if record and self.immune_memory is not None and self.sis_integrity is not None:
            report["evidence"] = P2PDrill.record(report, self.immune_memory, self.sis_integrity)
        return report

    def run_fault_drill(self, *, record=True, timeout_seconds=120):
        """Owner-started drill on temporary copies of the data folder; live data stays untouched."""
        _core.sys.path.insert(0, str(_core.Path(_core.__file__).resolve().parent / "experiments" / "active_immunity"))
        from fault_drill import FaultDrill
        report = FaultDrill(_core.Path(_core.__file__).resolve().parent, self.root,
                            timeout_seconds=timeout_seconds).run()
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        stamp = _core.datetime.now(_core.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = reports / f"fault-drill-{stamp}.json"
        _core.atomic_write(path, _core.json.dumps(report, ensure_ascii=False, indent=2))
        report["report_path"] = str(path)
        if record and self.immune_memory is not None and self.sis_integrity is not None:
            report["evidence"] = FaultDrill.record(report, self.immune_memory, self.sis_integrity)
        return report

    def run_mutation_drill(self, *, modules=None, count=20, rerun=False, record=True, log=None,
                           seed=None):
        """Owner-started drill: mutate a COPY of the code, check that tests notice.
        The live project is never modified; findings are suspicions only."""
        _core.sys.path.insert(0, str(_core.Path(_core.__file__).resolve().parent / "experiments" / "active_immunity"))
        from mutation_drill import MutationDrill
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        drill = MutationDrill(_core.Path(_core.__file__).resolve().parent, reports, log=log)
        previous_score = drill.last_score()
        only = None
        if rerun:
            only = drill.last_survivors()
            if not only:
                return {"status": "NOTHING_TO_RERUN", "findings": [], "results": []}
        report = drill.run(modules=modules, count=count, only=only, seed=seed)
        report["rerun"] = bool(rerun)
        report["previous_score"] = previous_score
        stamp = _core.datetime.now(_core.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = reports / f"mutation-drill-{stamp}.json"
        _core.atomic_write(path, _core.json.dumps(report, ensure_ascii=False, indent=2))
        report["report_path"] = str(path)
        if record and self.immune_memory is not None and self.sis_integrity is not None:
            report["evidence"] = MutationDrill.record(report, self.immune_memory, self.sis_integrity)
        return report

    def _heal_lab(self, log=None):
        _core.sys.path.insert(0, str(_core.Path(_core.__file__).resolve().parent / "experiments" / "active_immunity"))
        from heal_lab import HealLab
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        return HealLab(_core.Path(_core.__file__).resolve().parent, reports, log=log)

    def heal_open_findings(self):
        """Пропущенные поломки из последних мутационных учений, ещё без кандидата."""
        _core.sys.path.insert(0, str(_core.Path(_core.__file__).resolve().parent / "experiments" / "active_immunity"))
        from mutation_drill import MutationDrill
        reports = self.root / "immune_reports"
        drill = MutationDrill(_core.Path(_core.__file__).resolve().parent, reports)
        lab = self._heal_lab()
        taken = {(c["finding"]["module"], c["finding"]["line"], c["finding"].get("id"))
                 for c in lab.candidates() if c["status"] in ("ready", "applied", "rejected")}
        cache = {}
        cache_path = reports / "mutation_coverage_cache.json"
        if cache_path.is_file():
            try:
                cache = _core.json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                cache = {}
        for path in reversed(drill.previous_reports()):
            try:
                report = _core.json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            out = []
            for r in report.get("results", []):
                if r.get("status") != "survived":
                    continue
                if (r["module"], r["line"], r["id"]) in taken:
                    continue
                out.append(({"module": r["module"], "line": r["line"], "id": r["id"],
                             "source_line": r["source_line"], "point": r["point"]},
                            MutationDrill.tests_for(cache, r["module"], r["line"]) if cache else []))
            return out
        return []

    def heal_prepare(self, count=3, attempts=3, log=None):
        lab = self._heal_lab(log=log)
        prepared = []
        for finding, tests in self.heal_open_findings()[:max(1, int(count))]:
            data = lab.prepare(self.guarded_llm(), finding, tests, attempts=attempts)
            prepared.append(data)
            tried = list(dict.fromkeys(what for a in data["attempts"] for what in a.get("refused", [])))
            if tried:                               # клетка не пустила, но модель, которая так пишет, — это новость
                self.journal.append("security.cage.refused", {"model": str(data.get("model", "?"))[:80],
                                                              "candidate": data["id"], "tried": tried[:10]})
            try:
                self.journal.append("immunity.heal.prepared", {
                    "candidate": data["id"], "module": finding["module"], "line": finding["line"],
                    "status": data["status"], "attempts": len(data["attempts"]),
                    "code_sha256": data["code_sha256"], "walls": data.get("walls", []),
                    "refused": [what for a in data["attempts"] for what in a.get("refused", [])]})
            except Exception:
                pass
        return prepared

    def heal_apply(self, cid):
        """Только по «да» владельца: тест пишется в tests/immune/ и проверяется заново."""
        provenance.guard("immunity.heal")
        if not self.devices.is_primary():
            raise RuntimeError("Применять можно только на главном устройстве")
        lab = self._heal_lab()
        try:
            data = lab.apply(cid, confirmed_by_owner=True)
        except Exception as exc:
            try:
                self.journal.append("immunity.heal.apply_failed", {"candidate": cid, "reason": str(exc)[:200]})
            except Exception:
                pass
            raise
        try:
            self.journal.append("immunity.heal.applied", {"candidate": cid, "path": data["applied_path"],
                                                          "code_sha256": data["code_sha256"]})
        except Exception:
            pass
        return data

    def start_autonomous_immunity(self):
        """Start the autonomous immunity loop unless the owner turned it off."""
        flag = _core.os.getenv("SYMBIONT_IMMUNITY_AUTONOMOUS", "1").strip().lower()
        if flag in {"0", "false", "no", "off"}:
            return False
        learner = getattr(self, "adaptive_immunity", None)
        if learner is not None:
            learner.start()
        return self.immunity_worker.start()

    def run_immunity_scan(
        self,
        *,
        candidate_patch=None,
        allowed_files=None,
        test_paths=None,
        support_files=None,
        timeout_seconds=120,
        allow_local_candidate_execution=False,
    ):
        """Run discovery/reproduction and optionally evaluate a patch in copies.

        Candidate patches are never applied to the live project tree.
        """
        from datetime import datetime, timezone
        import hashlib
        import json

        report = {
            "ok": False,
            "mode": "read_only_discovery_and_isolated_reproduction",
            "patches_applied": False,
            "memory_recorded": False,
            "sis_anchored": False,
            "candidate_evaluated": False,
            "candidate_accepted": None,
            "candidate_memory_recorded": False,
            "candidate_sis_anchored": False,
            "candidate_result": None,
            "scan_evidence_recorded": False,
            "scan_evidence_anchored": False,
            "scan_evidence": None,
            "errors": [],
        }
        candidate_requested = candidate_patch is not None

        if candidate_requested and (not allowed_files or not test_paths):
            report["errors"].append(
                "Candidate evaluation requires allowed_files and test_paths"
            )
            return report

        if _core.ImmuneCycle is None:
            report["errors"].append("ImmuneCycle import unavailable")
            return report

        project_root = _core.Path(_core.__file__).resolve().parent
        cycle = _core.ImmuneCycle(project_root, self.root / "immune_reports")
        try:
            report["integrity_diagnostics"] = cycle.diagnose_integrity_components(
                memory_integrity=getattr(self, "memory_integrity", None),
                immune_memory=getattr(self, "immune_memory", None),
                sis_integrity=getattr(self, "sis_integrity", None),
            )
            discovery = cycle.discover_economy_write_order()
            report["discovery"] = discovery
            try:
                project_scan = cycle.discover_project_risks()
                report["project_scan"] = project_scan
                report["scan_complete"] = project_scan.get("scan_complete") is True
                report["scan_finding_count"] = int(project_scan.get("finding_count", 0))
                if not report["scan_complete"]:
                    report["errors"].append("Project risk scan incomplete")
                try:
                    if self.immune_memory is None or self.sis_integrity is None:
                        raise RuntimeError("ImmuneMemory and SISIntegrity are required for scan evidence")
                    scan_evidence = cycle.record_scan_report(
                        self.immune_memory, self.sis_integrity, project_scan
                    )
                    report["scan_evidence"] = scan_evidence
                    report["scan_evidence_recorded"] = (
                        scan_evidence.get("candidate_evidence_recorded", 0)
                        == scan_evidence.get("candidate_count", 0)
                    )
                    report["scan_evidence_anchored"] = (
                        scan_evidence.get("summary_anchored") is True
                        and scan_evidence.get("all_candidates_anchored") is True
                    )
                    if not report["scan_evidence_recorded"] or not report["scan_evidence_anchored"]:
                        report["errors"].append("Project scan evidence was not fully recorded and anchored")
                except Exception as evidence_exc:
                    report["errors"].append(
                        f"Project scan evidence failed: {type(evidence_exc).__name__}: {evidence_exc}"
                    )
            except Exception as scan_exc:
                report["project_scan"] = {"scan_complete": False, "error": str(scan_exc)}
                report["scan_complete"] = False
                report["errors"].append(
                    f"Project risk scan failed: {type(scan_exc).__name__}: {scan_exc}"
                )
            report["reproduction"] = None
            report["evidence_id"] = None

            finding = next(
                (
                    item for item in discovery.get("findings", [])
                    if item.get("method") == "credit"
                    and item.get("rule_id") == "ECONOMY-SAVE-BEFORE-JOURNAL"
                ),
                None,
            )
            if finding is not None:
                finding = dict(finding)
                finding["source_sha256"] = discovery.get("source_sha256", "")

            if finding is None:
                # The vulnerable ordering has been replaced by a durable outbox.
                # Verify the mitigation under an injected failure instead.
                finding = {
                    "rule_id": "ECONOMY-OUTBOX-RECOVERY",
                    "method": "credit",
                    "status": "mitigation_candidate",
                    "reason": "Economy persists a journal outbox before delivery.",
                    "source_sha256": discovery.get("source_sha256", ""),
                }

            if finding is not None:
                reproduction = cycle.reproduce_credit_journal_failure()
                report["reproduction"] = reproduction

                if reproduction.get("confirmed") is True:
                    if self.immune_memory is None:
                        report["errors"].append("ImmuneMemory unavailable")
                    else:
                        evidence_id = cycle.record_reproduction(
                            self.immune_memory, finding, reproduction
                        )
                        report["evidence_id"] = evidence_id
                        report["memory_recorded"] = True

                        reproduction_json = json.dumps(
                            reproduction, sort_keys=True,
                            ensure_ascii=False, default=str,
                        )
                        incident_digest = hashlib.sha256(
                            (
                                str(finding["source_sha256"]) + "|"
                                + str(finding["rule_id"]) + "|"
                                + str(finding["method"]) + "|"
                                + reproduction_json
                            ).encode("utf-8")
                        ).hexdigest()

                        if self.sis_integrity is not None:
                            try:
                                evidence = next(
                                    (
                                        item for item in
                                        self.immune_memory.list_evidence(
                                            incident_id=incident_digest
                                        )
                                        if item.get("evidence_id") == evidence_id
                                    ),
                                    None,
                                )
                                if evidence is None:
                                    raise RuntimeError(
                                        "Recorded evidence could not be retrieved"
                                    )
                                self.sis_integrity.anchor_evidence(evidence)
                                self.sis_integrity_error = None
                                report["sis_anchored"] = True
                            except Exception as exc:
                                self.sis_integrity_error = (
                                    f"{type(exc).__name__}: {exc}"
                                )
                                report["errors"].append(
                                    "SIS anchor failed: "
                                    + self.sis_integrity_error
                                )
                        else:
                            report["errors"].append("SISIntegrity unavailable")

                    report["result"] = "reproduction_confirmed"

                    # Candidate evaluation is gated by successful reproduction.
                    if candidate_requested:
                        try:
                            evaluation = cycle.evaluate_candidate_patch(
                                patch_text=candidate_patch,
                                allowed_files=list(allowed_files),
                                test_paths=list(test_paths),
                                support_files=list(support_files or []),
                                timeout_seconds=timeout_seconds,
                                allow_local_execution=allow_local_candidate_execution,
                            )
                            report["candidate_evaluated"] = True
                            report["candidate_accepted"] = bool(evaluation.get("accepted"))
                            report["candidate_result"] = evaluation
                            candidate_evidence = cycle.record_candidate_evaluation(
                                self.immune_memory, finding, evaluation
                            ) if self.immune_memory is not None else None
                            if candidate_evidence is None:
                                raise RuntimeError("ImmuneMemory unavailable for candidate evidence")
                            report["candidate_memory_recorded"] = True
                            report["candidate_evidence_id"] = candidate_evidence["evidence_id"]
                            report["candidate_incident_id"] = candidate_evidence["incident_id"]

                            if self.sis_integrity is None:
                                raise RuntimeError("SISIntegrity unavailable for candidate anchor")
                            candidate_item = next(
                                (item for item in self.immune_memory.list_evidence(
                                    incident_id=candidate_evidence["incident_id"]
                                ) if item.get("evidence_id") == candidate_evidence["evidence_id"]),
                                None,
                            )
                            if candidate_item is None:
                                raise RuntimeError("Candidate evidence could not be retrieved")
                            self.sis_integrity.anchor_evidence(candidate_item)
                            self.sis_integrity_error = None
                            report["candidate_sis_anchored"] = True
                        except Exception as exc:
                            report["errors"].append(
                                f"Candidate evaluation failed: {type(exc).__name__}: {exc}"
                            )
                else:
                    report["result"] = "reproduction_not_confirmed"

            report["ok"] = (
                report.get("result") == "reproduction_confirmed"
                and report["memory_recorded"]
                and report["sis_anchored"]
                and report.get("scan_complete") is True
                and report.get("scan_evidence_recorded") is True
                and report.get("scan_evidence_anchored") is True
                and (not candidate_requested or (
                    report["candidate_evaluated"]
                    and report["candidate_memory_recorded"]
                    and report["candidate_sis_anchored"]
                ))
                and not report["errors"]
            )
        except Exception as exc:
            report["errors"].append(f"{type(exc).__name__}: {exc}")

        try:
            report_path = cycle.save_report(report)
            report["report_path"] = str(report_path)
        except Exception as exc:
            report["errors"].append(
                f"Report save failed: {type(exc).__name__}: {exc}"
            )
            report["ok"] = False

        if report["errors"]:
            report["ok"] = False
        return report
