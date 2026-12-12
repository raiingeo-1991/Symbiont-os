# PGI Integration Kit v3.0

Единая дистрибуция исходных подсистем PGI из архивов v0.1–v2.3.

## Состав
- `pgi/analytic/` — аналитическое ядро v0.9 (Potential, Gradient, Predictive, Prevention, Validation, Learning, Observer, Registry, Dependency, Scenarios, PGICore).
- `pgi/runtime/` — runtime manifest, collector и events из v1.4.
- `pgi/analysis/` — Cross-Layer Analysis и Evidence-to-Decision из v1.6.
- `pgi/scenarios/` — Scenario Engine из v1.7.
- `pgi/reliability/` — Predictive Reliability Ledger из v1.8.
- `pgi/legacy_symbiont_adapter.py` — исторический read-only adapter v1.9.
- `pgi/shadow/` — Shadow Session v2.0, in-memory history v2.1, persistent history v2.2, backup/restore v2.3, Comparator v3.0.
- `pgi/symbiont_snapshot_adapter.py` — адаптер, соответствующий проверенной Termux-интеграции с уже существующим экземпляром Symbiont.
- `docs/source_versions/` — документация и changelog из всех предоставленных архивов.

## Безопасность и режим работы
- PGI не создаёт экземпляр Symbiont.
- Snapshot adapter не сохраняет снимок автоматически.
- PersistentShadowHistory создаёт файл только при явном создании объекта. Не создавайте его при обычном старте Symbiont.
- Никаких автоматических записей в EventJournal, ImmuneMemory или SIS anchors.
- Прогнозы остаются гипотезами; результаты не дают разрешения на выполнение действий.
- `UNKNOWN` не трактуется как `MATCH` или как доказанное повреждение.
- Hash chain — локальный контроль целостности, не внешний trust anchor.

## Быстрая проверка
```bash
python -m pip install pytest
python -m pytest -q
python -m compileall -q pgi tests
```

## Импорт
```python
from pgi import SymbiontSnapshotAdapter, ShadowComparator
from pgi.analytic import PGICore, PGIEngine
from pgi.analysis import CrossLayerAnalyzer, EvidenceDecisionEngine
from pgi.scenarios import ScenarioEngine
from pgi.reliability import ReliabilityLedger
```

## Важно о полноте интеграции
Это единая поставка модулей с сохранением их исторических API, но не автоматическое включение всех аналитических механизмов в Symbiont Shell. Интеграция Shell остаётся отдельным, контролируемым шагом. В текущем архиве v3.0 не изменяются исходники Symbiont.
