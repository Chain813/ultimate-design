"""Minimal startup smoke checks for Desktop Sidecar & Harness CI."""

import py_compile
from pathlib import Path

TARGETS = [
    "run_desktop.py",
    "desktop/backend/main.py",
    "desktop/backend/routers/system.py",
    "desktop/backend/routers/site_assets.py",
    "desktop/backend/routers/diagnosis.py",
    "desktop/backend/routers/strategy_plan.py",
    "desktop/backend/routers/detail_aigc.py",
    "desktop/backend/routers/delivery_skills.py",
    "desktop/backend/routers/copilot.py",
    "desktop/backend/routers/harness_agent.py",
    "desktop/backend/routers/harness_sp2.py",
    "desktop/backend/routers/harness_planning.py",
    "desktop/backend/routers/urban_draw.py",
    "desktop/backend/harness_core/agent_loop.py",
]


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    failed = []
    for target in TARGETS:
        target_path = root / target
        if not target_path.exists():
            failed.append((target, "File does not exist"))
            continue
        try:
            py_compile.compile(str(target_path), doraise=True)
        except Exception as exc:  # pragma: no cover - smoke diagnostics
            failed.append((target, str(exc)))

    if failed:
        print("[ERROR] Startup smoke check failed:")
        for target, message in failed:
            print(f" - {target}: {message}")
        return 1

    print("[OK] Startup smoke check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
