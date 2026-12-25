"""Жизненный цикл Сима: статус, проблемы запуска, тела, перенос, остановка.

Вынесено из class Symbiont (symbiont_core.py) без изменения поведения.
Symbiont наследует LifecycleMixin, поэтому self здесь — это сам Symbiont.
"""
from __future__ import annotations


import contextlib
import json
import time

from core import provenance
from core.symbiont import _core


class LifecycleMixin:
    def _journal_transfer_in(self):
        path = self.root / _core.transfer_module.MARKER_IN
        if not path.exists():
            return
        try:
            info = _core.json.loads(path.read_text(encoding="utf-8"))
            if info.get("journaled"):
                return
            restored = info.get("purpose") == _core.transfer_module.BACKUP
            self.journal.append("continuity.backup.restored" if restored else "continuity.transfer.imported", {
                "from_device": info.get("from_device", ""),
                "to_device": self.devices.this_device(),
                "exported_at": info.get("exported_at", ""), "files": info.get("files", 0),
            })
            info["journaled"] = True
            _core.atomic_write(path, _core.json.dumps(info, ensure_ascii=False, indent=2))
        except Exception:
            pass

    def transfer_export(self, out_path, passphrase):
        """Выгрузить всего симбионта в зашифрованный файл и остановить этот экземпляр."""
        provenance.guard("continuity.transfer")
        if not self.devices.is_primary():
            raise _core.transfer_module.TransferError("Выгружать можно только с главного устройства")
        manifest = _core.transfer_module.export_symbiont(
            self.root, out_path, passphrase,
            symbiont_id=self.identity.id(), device_id=self.devices.this_device())
        _core.transfer_module.mark_transferred(self.root, manifest)
        self.transferred_out = _core.transfer_module.transferred_out(self.root)
        try:
            self.journal.append("continuity.transfer.exported", {
                "device": self.devices.this_device(), "files": len(manifest["files"]),
                "archive_sha256": manifest["archive_sha256"],
            })
        except Exception:
            pass
        return manifest

    @contextlib.contextmanager
    def _writing_paused(self):
        """Память и журнал на миг замирают, чтобы копия не застала их на полуслове."""
        until = time.monotonic() + 30
        while True:
            if self.memory.lock.acquire(timeout=1):
                if self.journal.lock.acquire(timeout=1):
                    break
                self.memory.lock.release()      # журнал занят тем, кому нужна память: уступить
            if time.monotonic() > until:
                raise _core.transfer_module.TransferError("Память занята, попробуй ещё раз")
        try:
            with self.journal._process_lock(exclusive=True):
                yield
        finally:
            self.journal.lock.release()
            self.memory.lock.release()

    def backup_create(self, out_path, passphrase):
        """Зашифрованная копия всего Сима. Он продолжает работать здесь.

        Успех — только если из готового файла Сим действительно запустился."""
        provenance.guard("continuity.backup")
        transfer = _core.transfer_module
        if not self.devices.is_primary():
            raise transfer.TransferError("Копию делает главное устройство")
        manifest = transfer.export_symbiont(
            self.root, out_path, passphrase, symbiont_id=self.identity.id(),
            device_id=self.devices.this_device(), purpose=transfer.BACKUP, locked=self._writing_paused())
        try:
            found = transfer.check_backup(out_path, passphrase)
        except transfer.TransferError as exc:
            _core.Path(out_path).unlink(missing_ok=True)      # негодная копия хуже никакой
            raise transfer.TransferError(f"Копия не прошла проверку и удалена. {exc}") from exc
        _core.atomic_write(self.root / transfer.LAST_BACKUP, json.dumps({
            "at": manifest["created_at"], "file": str(out_path), "memories": found["memories"],
            "sha256": manifest["archive_sha256"]}, ensure_ascii=False))
        self.journal.append("continuity.backup.created", {
            "archive_sha256": manifest["archive_sha256"], "files": len(manifest["files"]),
            "memories": found["memories"]})
        return found

    def transfer_cancel(self):
        provenance.guard("continuity.transfer")
        if not _core.transfer_module.cancel_transfer(self.root):
            return False
        self.transferred_out = None
        try:
            self.journal.append("continuity.transfer.cancelled", {"device": self.devices.this_device()})
        except Exception:
            pass
        return True

    def startup_faults(self):
        """What is degraded or was set aside at start, in plain words, for the owner."""
        faults = list(self._startup_notes)
        for name, moved, reason in self._startup_quarantined:
            faults.append(f"{name} был повреждён — отложен как {_core.Path(moved).name}, используются значения по умолчанию")
        profile = getattr(self, "profile", None)
        if getattr(profile, "quarantined", None):
            faults.append(f"agent.json был повреждён — отложен как {_core.Path(profile.quarantined).name}, профиль по умолчанию")
        devices = getattr(self, "devices", None)
        # Law, article 6: memory changed behind the Symbiont's back is an alarm the owner
        # learns about at once, not only when asking.
        if getattr(self, "memory_integrity", None) is not None:
            integrity = self._memory_integrity_status()
            seal = integrity.get("seal") or {}
            if integrity.get("status") == "INVALID":
                parts = []
                for key, label in (("changed", "изменено"), ("removed", "пропало"),
                                   ("added", "добавлено в обход"), ("forged", "подделано отпечатков")):
                    count = len(integrity.get(key) or [])
                    if count:
                        parts.append(f"{label}: {count}")
                problems = [item for item in (seal.get("problems") or [])
                            if not str(item).startswith("подделаны отпечатки")]
                if not parts and problems:
                    parts.append("печать: " + "; ".join(problems))
                    problems = []
                message = ("Память изменена в обход Сима (" + (", ".join(parts) or "не совпадает с эталоном")
                           + ")")
                if problems:
                    message += ". Печать: " + "; ".join(problems)
                if integrity.get("changed"):
                    message += ". Изменённые записи в ответы не беру"
                faults.append(message + ". Закон, ст. 6. Подробности: memory-integrity status")
            elif integrity.get("status") == "SEAL_UNAVAILABLE":
                faults.append("печать памяти не проверена: SIS недоступен")
        law = getattr(self, "law", None)
        if law is not None:
            if law.quarantined:
                faults.append(f"law_approval.json был повреждён — отложен как {_core.Path(law.quarantined).name}; "
                              "утверди Закон заново: «закон утвердить»")
            state, details = law.state()
            if state == _core.law_module.CHANGED:
                faults.append("Закон изменён без утверждения владельца: " + ", ".join(details["changed"])
                              + ". Посмотри изменения и, если согласен, «закон утвердить»")
            elif state == _core.law_module.BROKEN:
                faults.append(f"файлы Закона повреждены или пропали: {details.get('error')}")
        owner = getattr(self, "owner", None)
        if getattr(owner, "quarantined", None):
            faults.append(f"owner.json был повреждён — отложен как {_core.Path(owner.quarantined).name}; "
                          "знакомство можно пройти заново командой «знакомство»")
        if getattr(devices, "quarantined", None):
            faults.append(f"devices.json был повреждён — отложен как {_core.Path(devices.quarantined).name}")
        if self.immune_memory is None and self.immune_memory_error:
            faults.append(f"иммунная память выключена: {self.immune_memory_error}")
        elif self.immune_memory_error:
            faults.append(f"иммунная память: {self.immune_memory_error}")
        if self.immune_cross_check_error:
            faults.append(
                "иммунная память не сходится с якорями SIS — часть свидетельств утрачена "
                f"или изменена ({self.immune_cross_check_error.split(': ', 1)[-1]})"
            )
        if self.sis_integrity is None and self.sis_integrity_error:
            faults.append(f"SIS выключен: {self.sis_integrity_error}")
        learner = getattr(self, "adaptive_immunity", None)
        if learner is None:
            faults.append(f"приобретённый иммунитет не работает: {getattr(self, 'adaptive_immunity_error', '?')}")
        elif learner.mended:
            faults.append("память приобретённого иммунитета (immune_cells.json) не сошлась с журналом: пропало "
                          f"{learner.mended['lost']}, изменено {learner.mended['changed']}. Восстановил по журналу")
        if getattr(self, "canaries", None) is None:
            faults.append("ловушки для секретов не работают"
                          + (f" ({self.canary_error})" if getattr(self, "canary_error", None) else "")
                          + ": что уходит наружу, никто не проверяет")
        delivery = getattr(self, "evidence_delivery", None)
        delivery_problem = delivery.problem() if delivery is not None else None
        if delivery_problem:
            faults.append(delivery_problem + ". Подробности: immunity delivery")
        elif delivery is None and getattr(self, "evidence_delivery_error", None):
            faults.append(f"курсор доставки доказательств не создан: {self.evidence_delivery_error}")
        if self.scp_identity is None:
            faults.append("ключ узла (NodeIdentity) не загружен — подписи SCA-1 и P2P недоступны")
        if self.continuity_shadow is None and self.continuity_shadow_error:
            faults.append(f"SCA-1 Shadow выключен: {self.continuity_shadow_error}")
        witness_error = getattr(self, "continuity_witness_error", None)
        if witness_error:
            if "LOCAL_BEHIND" in witness_error or "FORK_OR_REWRITE" in witness_error:
                faults.append("ТРЕВОГА: журнал непрерывности позади свидетеля или переписан — "
                              "похоже на откат или подмену. Shadow идёт без свидетеля; "
                              f"принять это нельзя, нужен разбор ({witness_error})")
            elif "LOCAL_AHEAD_UNCONFIRMED" in witness_error:
                faults.append("свидетель SCA-1 отстал: журнал ушёл вперёд, пока свидетель был выключен. "
                              "Shadow идёт без него. Принять проверенный журнал: «свидетель принять»")
            elif "missing" in witness_error and self._witness_was_created():
                faults.append("ТРЕВОГА: база свидетеля SCA-1 была создана, а теперь её нет — "
                              "похоже на удаление. Shadow идёт без свидетеля. Новую базу создавай, "
                              "только если знаешь, куда делась старая («свидетель создать»)")
            else:
                hint = " — создать: «свидетель создать»" if "missing" in witness_error else ""
                faults.append("свидетель SCA-1 не работает, Shadow идёт без него: "
                              f"{witness_error}{hint}")
        if self.tsk is None and self.tsk_initialization_error:
            hint = " — восстанови: tsk enable" if self.tsk_initialization_error in (
                "TSKStateMissing", "TSKError", "TSKIntegrityError") else ""
            faults.append(f"TSK не загружен: {self.tsk_initialization_error}{hint}")
        return faults

    def _witness_was_created(self):
        """The journal remembers that the owner created a witness store."""
        try:
            return any(e.get("type") == "security.sca1.witness_initialized"
                       for e in self.journal.all_events())
        except Exception:
            return False

    def reconcile_body_registry(self, authority, *, confirm=False):
        """Explicitly reconcile Core and SCA-1 Body state after operator approval.

        authority is either "core" or "sca1". No implicit winner is selected.
        """
        provenance.guard("continuity.bodies")
        if confirm is not True:
            raise ValueError("explicit confirmation required")
        if not self.permissions.authorize_body_operation("reconcile", authority):
            raise PermissionError("body registry reconciliation is not permitted")
        if authority not in {"core", "sca1"}:
            raise ValueError("authority must be 'core' or 'sca1'")
        if self.continuity_shadow is None or _core.BodyIdentity is None:
            raise RuntimeError("SCA-1 Continuity is unavailable")

        manager = self.continuity_shadow.body_manager
        core_active = self.bodies.active()
        sca_active = manager.state.active_body
        chosen = core_active if authority == "core" else sca_active
        if chosen is not None and chosen not in self.bodies.list():
            raise RuntimeError(f"chosen Body {chosen!r} is absent from Core registry")
        if chosen is not None and chosen not in manager.bodies:
            raise RuntimeError(f"chosen Body {chosen!r} is absent from SCA-1 registry")

        # Keep the bridge closed until both durable stores agree. If either
        # write fails, the caller must resolve the remaining mismatch explicitly.
        self.bodies.set_continuity_bridge()

        # First commit the explicit decision to the signed SCA-1 Ledger.
        manager.reconcile_active_body(chosen, confirmed=True)

        # Then update Core's derived registry without invoking the ordinary
        # bridge callback (which would otherwise create a second handoff).
        with self.bodies.lock:
            for body_id, record in self.bodies.data["bodies"].items():
                record["status"] = "ACTIVE" if body_id == chosen else "MONITORED"
            self.bodies.data["active"] = chosen
            self.bodies.save()

        def _register(body_id, body_type):
            current = self.continuity_shadow.body_manager
            if body_id not in current.bodies:
                current.register(_core.BodyIdentity.create(
                    body_type=body_type,
                    bridge_version="core-bodies/1",
                    capabilities={"lifecycle_source": "core"},
                    body_id=body_id,
                ))

        def _activate(body_id):
            current = self.continuity_shadow.body_manager
            if body_id not in current.bodies:
                record = self.bodies.list().get(body_id, {})
                _register(body_id, record.get("type", "device"))
            active_id = current.state.active_body
            if active_id == body_id:
                return
            if active_id and active_id in current.bodies:
                current.handoff(active_id, body_id)
            else:
                current.attach(body_id, activate=True)

        def _detach(body_id):
            self.continuity_shadow.body_manager.detach(str(body_id))

        def _revoke(body_id):
            self.continuity_shadow.body_manager.revoke(str(body_id))

        self.bodies.set_continuity_bridge(
            register_callback=_register,
            activate_callback=_activate,
            detach_callback=_detach,
            revoke_callback=_revoke,
        )
        self.continuity_shadow_error = None
        self.journal.append("continuity.body_registry_reconciled", {
            "authority": authority,
            "active_body": chosen,
            "core_previous_active": core_active,
            "sca1_previous_active": sca_active,
        })
        return {
            "ok": True,
            "authority": authority,
            "active_body": chosen,
            "ledger_valid": bool(self.continuity_shadow.ledger.verify()),
        }

    def sss_status(self):
        """Integrity of the evidence chain: journal, Immune Memory, SIS, delivery.

        The security part of status(), on its own: SAR reads it as evidence.
        No network calls and no writes.
        """
        valid, events = self.journal.verify()
        journal_status = {
            "valid": valid,
            "events": events,
            "observer_error_count": self.journal._listener_error_count,
            "last_observer_error": self.journal._last_listener_error,
        }

        immune_memory_status = {
            "enabled": self.immune_memory is not None,
            "verified": None,
            "evidence_count": None,
            "error": self.immune_memory_error,
        }
        if self.immune_memory is not None:
            try:
                immune_valid, immune_count = self.immune_memory.verify()
                immune_memory_status["verified"] = bool(immune_valid)
                immune_memory_status["evidence_count"] = immune_count
            except Exception as exc:
                immune_memory_status["error"] = (
                    immune_memory_status["error"]
                    or f"verify failed: {type(exc).__name__}"
                )

        if self.sis_integrity is not None:
            try:
                sis_integrity_status = dict(self.sis_integrity.status())
                sis_integrity_status["enabled"] = True
                sis_integrity_status["error"] = self.sis_integrity_error
            except Exception as exc:
                sis_integrity_status = {
                    "enabled": True,
                    "valid": False,
                    "anchored_records": None,
                    "error": (
                        self.sis_integrity_error
                        or f"status failed: {type(exc).__name__}"
                    ),
                }
        else:
            sis_integrity_status = {
                "enabled": False,
                "valid": None,
                "anchored_records": None,
                "error": self.sis_integrity_error,
            }

        immune_count = immune_memory_status["evidence_count"]
        anchored_count = sis_integrity_status.get("anchored_records")
        count_mismatch = (
            immune_count != anchored_count
            if (
                immune_memory_status["enabled"]
                and sis_integrity_status["enabled"]
                and isinstance(immune_count, int)
                and isinstance(anchored_count, int)
            )
            else None
        )

        # SIS anchors are only meaningful when compared with Immune Memory.
        cross_check = None
        if self.immune_memory is not None and self.sis_integrity is not None:
            try:
                cross_check = self.sis_integrity.cross_check(self.immune_memory)
            except Exception as exc:
                cross_check = {
                    "valid": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }

        # Immune Memory and SIS remember which journal events they hold
        # evidence for. If those events are gone from the journal (or changed),
        # the journal was rolled back or rewritten, even when its own hash
        # chain and a recreated high-water mark look clean.
        journal_link = None
        if self.immune_memory is not None and valid:
            try:
                journal_link = self._journal_evidence_link()
            except Exception as exc:
                journal_link = {"valid": False, "error": f"{type(exc).__name__}: {exc}"}

        component_errors = bool(
            immune_memory_status["error"] or sis_integrity_status["error"]
        )
        integrity_failure = (
            not valid
            or immune_memory_status["verified"] is False
            or sis_integrity_status.get("valid") is False
            or count_mismatch is True
            or (cross_check is not None and cross_check.get("valid") is False)
            or (journal_link is not None and journal_link.get("valid") is False)
        )

        if integrity_failure:
            sss_state = "degraded"
        elif not immune_memory_status["enabled"] and not sis_integrity_status["enabled"]:
            sss_state = "unavailable" if component_errors else "disabled"
        elif (
            component_errors
            or not immune_memory_status["enabled"]
            or not sis_integrity_status["enabled"]
            or immune_memory_status["verified"] is not True
            or sis_integrity_status.get("valid") is not True
        ):
            sss_state = "degraded"
        else:
            sss_state = "healthy"

        delivery = getattr(self, "evidence_delivery", None)
        evidence_delivery_status = (
            delivery.status() if delivery is not None
            else {"delivery_state": "DISABLED",
                  "error": getattr(self, "evidence_delivery_error", None)}
        )

        sss_status = {
            "state": sss_state,
            "journal": journal_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "evidence_count_mismatch": count_mismatch,
            "anchor_cross_check": cross_check,
            "journal_evidence_link": journal_link,
            "evidence_delivery": evidence_delivery_status,
            "permission_listener_errors": getattr(
                getattr(self, "permissions", None), "listener_error_count", None
            ),
        }
        return sss_status

    def doors_status(self):
        """Карта дверей: какая дверь открыта, закрыта или спит (read-only)."""
        from core.doors import door_states
        return door_states(getattr(self, "permissions", None))

    def _journal_evidence_link(self, limit=20):
        """Every evidence record delivered from the journal must still be there.

        Evidence written by other sources (law approval, law checks, PGI) has no
        journal event behind it and is skipped. Read-only.
        """
        from core.sss.evidence_domains import is_evidence_event_type

        events = {
            str(event.get("event_id")): str(event.get("hash"))
            for event in self.journal.all_events()
        }
        missing, changed, checked = [], [], 0
        for item in self.immune_memory.list_evidence():
            details = item.get("details") or {}
            from_journal = (
                is_evidence_event_type(item.get("source_event_type"))
                and isinstance(details, dict)
                and details.get("event_type") == item.get("source_event_type")
                and str(item.get("summary", "")).startswith("Observed Core ")
            )
            if not from_journal:
                continue
            checked += 1
            known = events.get(str(item.get("source_event_id")))
            if known is None:
                missing.append(str(item.get("source_event_id")))
            elif known != str(item.get("source_event_hash")):
                changed.append(str(item.get("source_event_id")))
        return {
            "valid": not (missing or changed),
            "evidence_checked": checked,
            "missing_from_journal": len(missing),
            "hash_changed": len(changed),
            "missing_examples": missing[:limit],
            "changed_examples": changed[:limit],
        }

    def status(self):
        self.memory_integrity_status = self._memory_integrity_status()
        sss_status = self.sss_status()
        journal_status = sss_status["journal"]
        immune_memory_status = sss_status["immune_memory"]
        sis_integrity_status = sss_status["sis_integrity"]

        return {
            "core": _core.CORE_VERSION,
            "symbiont_id": self.identity.id(),
            "public_key": self.identity.public_key()[:16] + "...",
            "agent": {"name": self.profile.name(), "aliases": self.profile.aliases(),
                      "style": self.profile.style(), "role": self.profile.role(),
                      "traits": self.profile.traits()},
            "device": self.devices.status(),
            "bodies": {"active": self.bodies.active(),
                       "battery": self.bodies.battery(),
                       "all": list(self.bodies.list().keys())},
            "cognitive_state": dict(self.state.data),
            "motivations": self.mind.motivations,
            "proactive": self.mind.proactive,
            "proactive_worker": self.proactive_worker.status(),
            "immunity_worker": self.immunity_worker.status(),
            "memory_count": self.memory.count(),
            "memory_integrity": dict(self.memory_integrity_status),
            "memory_v2": (
                {
                    **self.memory_v2.status(),
                    "initialization_error": self.memory_v2_error,
                }
                if self.memory_v2 is not None
                else {"enabled": False, "available": False}
            ),
            "archived_count": self.memory.archived_count(),
            "peers": len(self.peers.alive()),
            "permissions": self.permissions.snapshot(),
            "security": (
                self.security_bootstrap.evaluate()
                if getattr(self, "security_bootstrap", None) is not None
                else {"status": "UNAVAILABLE", "ready": False}
            ),
            "smsa": {
                "enabled": self.smsa is not None,
                "mapped_capabilities": {
                    core_cap: self.smsa.check(smsa_cap)
                    for core_cap, smsa_cap in _core.SMSA_PERMISSION_MAP.items()
                } if self.smsa is not None else {},
            },
            "economy": self.economy.snapshot(),
            "income": self.income.status(),
            "work": self.work_board.status(),
            "service": {"accepting": self.service_rules.accepting(),
                        "approved": self.service_rules.is_approved(),
                        "stopped": self.service_rules.get()["stopped"]},
            "journal": journal_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "sss": sss_status,
            "continuity": (
                {**self.continuity_shadow.status(),
                 "witness_error": getattr(self, "continuity_witness_error", None)}
                if self.continuity_shadow
                else {
                    "enabled": False,
                    "error": self.continuity_shadow_error,
                    "observer_error_count": self.journal._listener_error_count,
                    "last_observer_error": self.journal._last_listener_error,
                }
            ),
            "llm": self.llm_status(),
            # SAR in shadow mode: the last evaluation, not a new one.
            "sar": (self.sar_shadow.status() if getattr(self, "sar_shadow", None) is not None
                    else {"mode": "shadow", "error": getattr(self, "sar_shadow_error", None)}),
            "listening": self.listener.is_active(),
            "started_at": self.started_at,
        }

    def _stop_background_components(self):
        lifecycle = getattr(self, "background_lifecycle", None)
        if lifecycle is not None:
            return lifecycle.stop_all()

        # Compatibility for lightweight test doubles and older embeddings.
        results = []
        for component in (
            getattr(self, "proactive_worker", None),
            getattr(self, "immunity_worker", None),
            getattr(self, "listener", None),
            getattr(self, "p2p", None),
        ):
            if component is None:
                continue
            try:
                results.append(component.stop())
            except Exception:
                results.append(False)
        return all(result is not False for result in results)

    def close(self):
        with self._shutdown_lock:
            if self._shutdown_complete:
                return True

            listener = getattr(self, "_provenance_refusal_listener", None)
            if listener is not None:
                from core import provenance
                provenance.remove_refusal_listener(listener)

            # Stop all registered background workers before touching resources.
            background_stopped = self._stop_background_components()

            # The physical Body is a process-level adapter today. Stop its
            # listeners before closing journals or other persistent resources.
            # Keep this optional for headless/test environments.
            try:
                body_close = getattr(_core.BODY, "close", None)
                body_stopped = body_close() if callable(body_close) else True
            except Exception:
                body_stopped = False

            if (
                not background_stopped
                or not body_stopped
            ):
                return False

            # Записываем событие завершения ровно один раз.
            if not self._shutdown_event_written:
                try:
                    self.journal.append(
                        "symbiont.shutdown",
                        {"id": self.identity.id()},
                    )
                    self._shutdown_event_written = True
                except Exception:
                    return False

            # Shutdown event is delivered while observers and their stores are
            # still live. Detach every Core-owned observer before closing stores.
            if not getattr(self, "_shutdown_listeners_removed", False):
                subscriptions = tuple(
                    getattr(self, "_journal_subscriptions", ())
                )
                remove_listener = getattr(self.journal, "remove_listener", None)
                if callable(remove_listener):
                    for listener in subscriptions:
                        remove_listener(listener)
                # Memory V2 shadow-index observers on MemoryVault are Core-owned too.
                record_listener = getattr(self, "_memory_v2_record_listener", None)
                if record_listener is not None:
                    self.memory.remove_record_listener(record_listener)
                    self._memory_v2_record_listener = None
                link_listener = getattr(self, "_memory_v2_link_listener", None)
                if link_listener is not None:
                    self.memory.remove_link_listener(link_listener)
                    self._memory_v2_link_listener = None
                integrity_listener = getattr(self, "_memory_integrity_record_listener", None)
                if integrity_listener is not None:
                    self.memory.remove_record_listener(integrity_listener)
                    self._memory_integrity_record_listener = None
                # The rule watcher is Core-owned as well.
                remove_record = getattr(self.memory, "remove_record_listener", None)
                if callable(remove_record):
                    remove_record(self._watch_rules)
                    for name in ("aliases", "shelves"):
                        if getattr(self.mind, name, None) is not None:
                            remove_record(getattr(self.mind, name).add)
                    self._detach_meaning()
                self._shutdown_listeners_removed = True
                self._journal_subscriptions = []

            # Закрываем ресурсы независимо: ошибка одного не пропускает остальные.
            components = (
                ("continuity_shadow", getattr(self, "continuity_shadow", None)),
                ("sis_integrity", self.sis_integrity),
                ("immune_memory", self.immune_memory),
                ("memory", self.memory),
            )

            failed = False
            for name, component in components:
                if component is None or name in self._shutdown_closed_components:
                    continue

                try:
                    component.close()
                    self._shutdown_closed_components.add(name)
                except Exception:
                    failed = True

            if failed:
                return False

            self._shutdown_complete = True
            return True
