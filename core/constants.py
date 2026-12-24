"""Shared constants of the Symbiont core (extracted from symbiont_core.py)."""

from __future__ import annotations

from pathlib import Path

SMSA_PERMISSION_MAP = {
    "microphone": "microphone.listen",
    "camera": "camera.read",
    "sensor_read": "sensor.read",
    "location_read": "location.read",
    "network_send": "network.send",
    "network_receive": "network.receive",
    "payment_execute": "payment.execute",
    "file_write": "file.write",
    "external_ai": "external_ai.call",
    "task_execution": "task.execute",
    # ambient_listen is an internal Listener control, not microphone access.
}

CORE_VERSION = "11.0"
ROOT_DIR = Path("symbiont_data")
MAX_MEMORY_RESULTS = 12
PROMPT_MEMORIES = 8  # сколько найденных воспоминаний видит модель
ON_STORY = 3         # а когда владелец рассказывает, а не спрашивает, — столько записей о том же
DEFAULT_FOOD_BUDGET = 10.0
CURRENCY = "SYM"
DECAY_PER_DAY = 0.15
DECAY_MIN_WEIGHT = 1.5
RECALL_BOOST = 0.3
GUESSES = 5  # сколько догадок поиска по смыслу видит модель
ABOUT_LINES = 12     # «что ты обо мне знаешь?»: столько фраз владельца о себе показать
RECALL_LIMIT = 3.0  # больше этого частые вспоминания к весу не прибавляют
DEFAULT_LLM_URL = "http://localhost:11434"
DEFAULT_LLM_MODEL = "llama3.2"
LISTEN_MIN_LENGTH = 4
LISTEN_DEBOUNCE_SEC = 0.5
P2P_UDP_PORT = 50999
P2P_TCP_PORT = 51000
P2P_BROADCAST_INTERVAL = 5.0
P2P_PEER_TIMEOUT = 30.0
BATTERY_MIN = 15.0

# Скольким найденным записям показать разговор вокруг них (core/talk.py).
TALKS = 5

# Сколько перемен подряд проследить: Михаил → Семён → Рустам (core/change.py).
CHANGES = 3
