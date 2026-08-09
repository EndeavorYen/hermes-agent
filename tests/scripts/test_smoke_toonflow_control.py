from __future__ import annotations

import subprocess
import sys
import json
from pathlib import Path


def test_fake_server_no_spend_smoke_reports_continuation_ready() -> None:
    root = Path(__file__).resolve().parents[2]
    completed = subprocess.run([sys.executable, "scripts/smoke_toonflow_control.py", "--fake-server", "--no-spend"], cwd=root, check=False, capture_output=True, text=True)
    assert completed.returncode == 0
    payload = json.loads(completed.stdout)
    assert payload["status"] == "running"
    assert payload["continuation"] is True
    assert payload["no_spend"] is True
    assert payload["plugin_discovered"] is True
    assert payload["resumed_after_restart"] is True
