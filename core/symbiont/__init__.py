"""Части класса Symbiont, вынесенные из symbiont_core.py (этап 4, декомпозиция).

Каждая часть — класс-примесь (mixin); Symbiont наследует их, поэтому для
остального кода ничего не меняется. Имена модуля symbiont_core примеси читают
в момент вызова через _core.<имя>: symbiont_core.py сам вызывает bind_core(...).
"""


class _CoreModule:
    """Имена модуля symbiont_core, читаемые в момент вызова: _core.ImmuneCycle и т.п."""

    _module = None

    def __getattr__(self, name):
        module = type(self)._module
        if module is None:
            raise RuntimeError("core.symbiont не привязан к ядру: импортируй symbiont_core")
        return getattr(module, name)


_core = _CoreModule()


def bind_core(module):
    """Вызывается из symbiont_core.py при импорте."""
    _CoreModule._module = module
