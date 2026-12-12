"""PGI Integration Kit v3.0: unified distribution of historical PGI layers."""
__version__ = "3.0.0"
from .symbiont_snapshot_adapter import SymbiontSnapshotAdapter
from .legacy_symbiont_adapter import SymbiontReadOnlyAdapter, SymbiontAdapterError
from .shadow.comparator import ShadowComparator
__all__ = ["__version__", "SymbiontSnapshotAdapter", "SymbiontReadOnlyAdapter", "SymbiontAdapterError", "ShadowComparator"]
