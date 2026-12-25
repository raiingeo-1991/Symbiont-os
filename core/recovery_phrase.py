"""Recovery phrase and identity derivation (extracted from symbiont_core.py)."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from core.utils import same_secret


WORDLIST = [
    "alpha","beacon","cipher","delta","echo","forge","gamma","helix",
    "ion","jade","kernel","lunar","mirror","nova","orbit","prism",
    "quantum","ridge","signal","torch","umbra","vector","wave","xenon",
    "yield","zenith","anchor","bridge","crystal","dawn","ember","flux",
    "grove","harbor","iris","jewel","keystone","lattice","moss","nexus",
    "oak","pulse","quill","raven","stone","tide","unity","vale",
    "willow","axiom","blade","coral","drift","eagle","frost","glow",
    "haze","ivory","kite","loom","mint","north","opal","pine",
    "quartz","reef","sage","thorn","ultra","vortex","wind","xray",
    "yarn","zinc","arc","bolt","cove","dune","edge","fern",
    "gale","hill","isle","knoll","lake","mesa","nest","oasis",
    "peak","quarry","summit","trail",
]

def generate_recovery_phrase(words=12):
    chosen = [secrets.choice(WORDLIST) for _ in range(max(8, words))]
    raw = " ".join(chosen)
    chk = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4]
    return f"{raw} {chk}"

def validate_recovery_phrase(phrase):
    parts = phrase.strip().lower().split()
    if len(parts) < 9: return False
    body, chk = " ".join(parts[:-1]), parts[-1]
    expected = hashlib.sha256(body.encode("utf-8")).hexdigest()[:4]
    return same_secret(expected, chk)

def derive_master_seed(phrase, owner_salt="symbiont-v11"):
    normalized = " ".join(phrase.strip().lower().split())
    salt = (owner_salt + "|identity").encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", normalized.encode("utf-8"), salt, 120_000, dklen=32)

def derive_identity(master_seed):
    def h(label):
        return hmac.new(master_seed, label.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "symbiont_id": "sym-" + h("node_id")[:16],
        "public_key": h("public_key"),
        "secret_key": h("secret_key"),
    }
