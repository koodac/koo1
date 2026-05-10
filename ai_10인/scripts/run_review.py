from datetime import datetime
from pathlib import Path

from common import append_log, safe_read_json, safe_update_json
from run_pipeline import call_ollama


ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PATH = ROOT / "config" / "settings.json"
REVIEW_PROMPT_PATH = ROOT / "agents" / "reviewer.md"


def claim_pending_reviews(review_inbox_path: Path):
    """락 안에서 pending → in_progress 로 마킹하고 그 목록을 반환."""
    claimed = []

    def _mutate(items):
        if not isinstance(items, list):
            items = []
        for it in items:
            if isinstance(it, dict) and it.get("status") == "pending":
                it["status"] = "in_progress"
                claimed.append(dict(it))
        return items

    safe_update_json(review_inbox_path, _mutate, default=[])
    return claimed


def finalize_review(review_inbox_path: Path, item_id: str, updates: dict):
    def _mutate(items):
        if not isinstance(items, list):
            return items
        for it in items:
            if isinstance(it, dict) and it.get("id") == item_id:
                it.update(updates)
                break
        return items

    safe_update_json(review_inbox_path, _mutate, default=[])


def run_review_once():
    settings = safe_read_json(SETTINGS_PATH, {})
    review_inbox_path = ROOT / settings["review_inbox_path"]
    review_output_dir = ROOT / settings["review_output_dir"]
    log_path = ROOT / settings["log_path"]
    reviewer_prompt = REVIEW_PROMPT_PATH.read_text(encoding="utf-8")

    pending = claim_pending_reviews(review_inbox_path)
    if not pending:
        append_log(log_path, "No pending review items.")
        return

    for item in pending:
        item_id = item.get("id", "review-unknown")
        title = item.get("title", "Untitled review")
        content = item.get("content", "")
        append_log(log_path, f"Start review: {item_id} / {title}")

        user_prompt = f"[검토 제목]\n{title}\n\n[검토 대상]\n{content}"
        review_result = call_ollama(
            settings["ollama_base_url"],
            settings["review_model"],
            reviewer_prompt,
            user_prompt,
            settings["request_timeout_sec"],
            settings["max_retries"],
            settings["retry_backoff_sec"],
        )

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = review_output_dir / f"{ts}_{item_id}.md"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            f"# {title}\n\n## Input\n{content}\n\n## Review\n{review_result}\n",
            encoding="utf-8",
        )

        updates = {
            "status": "done",
            "output": str(out_path.relative_to(ROOT)).replace("\\", "/"),
        }
        finalize_review(review_inbox_path, item_id, updates)
        append_log(log_path, f"Done review: {item_id} -> {updates['output']}")


if __name__ == "__main__":
    run_review_once()
