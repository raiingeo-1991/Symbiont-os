Adaptive SCE routing experiment v0.2

Run from the repository root:
  python experiments/research/cognitive_hybrid_adaptive_v02.py

The script uses the real SCE KnowledgeStore, GraphView and built-in Strategies.
It creates only temporary synthetic knowledge stores. It does not modify runtime
source, owner settings, canonical memory, or Git branches. The final owner-control
check writes a temporary config event in a temporary test store only.

See docs/COGNITIVE_HYBRID_ADAPTIVE_ROUTING_V02.md for method, results and limits.
