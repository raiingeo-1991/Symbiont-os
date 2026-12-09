from dataclasses import asdict, is_dataclass

from core.wallet import Wallet as ModuleWallet
from symbiont_core import Wallet as CoreWallet


def test_wallet_is_reexported_without_changing_type_identity():
    assert CoreWallet is ModuleWallet
    assert is_dataclass(ModuleWallet)


def test_wallet_preserves_field_order_defaults_and_serialization():
    wallet = ModuleWallet()
    assert asdict(wallet) == {
        "balance": 0.0,
        "lifetime_received": 0.0,
        "lifetime_spent": 0.0,
    }

    positional = ModuleWallet(12.5, 20.0, 7.5)
    assert asdict(positional) == {
        "balance": 12.5,
        "lifetime_received": 20.0,
        "lifetime_spent": 7.5,
    }
