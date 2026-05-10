import time
import traceback

from common import append_log, safe_read_json
from run_pipeline import ROOT, run_once
from run_review import run_review_once


def main():
    settings = safe_read_json(ROOT / "config" / "settings.json", {})
    log_path = ROOT / settings["log_path"]
    interval = int(settings.get("poll_interval_sec", 15))

    append_log(log_path, f"Full cycle started. poll_interval={interval}s")
    while True:
        try:
            run_once()
        except Exception as exc:
            append_log(log_path, f"Cycle write step error: {exc}")
            append_log(log_path, traceback.format_exc())

        try:
            run_review_once()
        except Exception as exc:
            append_log(log_path, f"Cycle review step error: {exc}")
            append_log(log_path, traceback.format_exc())

        time.sleep(interval)


if __name__ == "__main__":
    main()
