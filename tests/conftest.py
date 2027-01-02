"""Shared offline test isolation and path setup for UltimateDESIGN."""

import os
import sys
from pathlib import Path

# Isolate offline tests from local .env Gemini Decision 2 settings
for _k, _v in (
    ("UD_DECISION_RAG_MODE", "off"),
    ("UD_DECISION_AIGC_MODE", "off"),
    ("UD_DECISION_GATEWAY_URL", ""),
    ("DECISION_GATEWAY_URL", ""),
    ("UD_DECISION_API_KEY", ""),
    ("UD_DECISION_PROXY_SECRET", ""),
):
    os.environ[_k] = _v

# Add project root to sys.path
root = Path(__file__).resolve().parents[1]
if str(root) not in sys.path:
    sys.path.insert(0, str(root))
