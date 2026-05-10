import time
import traceback
from pathlib import Path

from run_pipeline import ROOT, load_json, log_line, run_once


def main():
    settings = load_json(ROOT / "config" / "settings.json")
    log_path = ROOT / settings["log_path"]
    interval = int(settings.get("poll_interval_sec", 15))

    log_line(log_path, f"Watchdog started. poll_interval={interval}s")
    while True:
        try:
            run_once()
        except Exception as exc:
            log_line(log_path, f"Watchdog error: {exc}")
            log_line(log_path, traceback.format_exc())
        time.sleep(interval)


if __name__ == "__main__":
    Path(ROOT / "logs").mkdir(parents=True, exist_ok=True)
    main()
