"""Wallet value object used by the economy subsystem."""

from dataclasses import dataclass


@dataclass
class Wallet:
    balance: float = 0.0
    lifetime_received: float = 0.0
    lifetime_spent: float = 0.0
