import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib import error, request

from common import (
    append_log,
    atomic_write_json,
    safe_read_json,
    safe_update_json,
)


ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PATH = ROOT / "config" / "settings.json"
RESEARCH_PROMPT_PATH = ROOT / "agents" / "researcher.md"
WRITER_PROMPT_PATH = ROOT / "agents" / "writer.md"
DEFAULT_USE_RESEARCH = False


def load_json(path: Path):
    """기존 시그니처 유지 (다른 모듈에서 import 함). 깨진 JSON 은 빈 리스트로 처리."""
    return safe_read_json(path, [])


def write_json(path: Path, data):
    """기존 시그니처 유지. 원자적 쓰기로 업그레이드."""
    atomic_write_json(path, data)


def log_line(log_path: Path, msg: str):
    """기존 시그니처 유지."""
    append_log(log_path, msg)


_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)\n?```", re.DOTALL)


def extract_json_block(text: str):
    """모델 응답에서 JSON 객체를 안전하게 뽑아낸다.

    1) ```json ... ``` 코드 펜스가 있으면 그 안의 내용을 우선 사용
    2) 그 외에는 첫 '{' ~ 마지막 '}' 구간을 사용 (앞뒤 잡문 제거)
    3) 그래도 깨지면 json.JSONDecodeError 가 그대로 올라감
    """
    body = (text or "").strip()
    if not body:
        raise ValueError("empty response")

    fence = _FENCE_RE.search(body)
    candidate = fence.group(1).strip() if fence else body

    if not candidate.lstrip().startswith("{"):
        first = candidate.find("{")
        last = candidate.rfind("}")
        if first >= 0 and last > first:
            candidate = candidate[first:last + 1]

    return json.loads(candidate)


def apply_file_actions(target_dir: Path, actions: list):
    """모델이 만든 파일 변경안을 target_dir 안에만 적용한다.

    - rel 가 절대경로면 거부 (탈출 방지)
    - rel 가 부모(..)로 빠져나가면 거부 (relative_to 검사)
    """
    applied = []
    base = Path(target_dir).resolve()
    for item in actions:
        if not isinstance(item, dict):
            continue
        rel_raw = str(item.get("path", "")).strip().replace("\\", "/")
        content = item.get("content")
        if not rel_raw or content is None:
            continue

        # 절대경로 거부 (Windows: C:\..., POSIX: /..., UNC: //server/...)
        if (
            rel_raw.startswith("/")
            or rel_raw.startswith("\\")
            or (len(rel_raw) >= 2 and rel_raw[1] == ":")
        ):
            continue
        rel = Path(rel_raw)
        if rel.is_absolute() or any(part == ".." for part in rel.parts):
            continue

        dest = (base / rel).resolve()
        try:
            dest.relative_to(base)
        except ValueError:
            continue

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(str(content), encoding="utf-8")
        applied.append(str(dest))
    return applied


def call_ollama(base_url: str, model: str, system_prompt: str, user_prompt: str, timeout_sec: int, max_retries: int, backoff_sec: int):
    endpoint = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
    }
    data = json.dumps(payload).encode("utf-8")

    last_err = None
    for attempt in range(1, max_retries + 1):
        req = request.Request(endpoint, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with request.urlopen(req, timeout=timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
                body = json.loads(raw)
                return body["message"]["content"].strip()
        except (error.URLError, error.HTTPError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt < max_retries:
                time.sleep(backoff_sec * attempt)

    raise RuntimeError(f"Ollama call failed after retries: {last_err}")


def claim_pending_tasks(inbox_path: Path):
    """락 안에서 pending → in_progress 로 마킹하고 그 목록을 반환.

    워커가 처리 도중 launcher 가 새 task 를 추가해도, 새 task 는
    여기서 잡지 않은 (status='pending') 상태로 남아 다음 사이클에 처리된다.
    """
    claimed = []

    def _mutate(tasks):
        if not isinstance(tasks, list):
            tasks = []
        for t in tasks:
            if isinstance(t, dict) and t.get("status") == "pending":
                t["status"] = "in_progress"
                claimed.append(dict(t))
        return tasks

    safe_update_json(inbox_path, _mutate, default=[])
    return claimed


def finalize_task(inbox_path: Path, task_id: str, updates: dict):
    """락 안에서 task_id 항목을 updates 로 갱신."""
    def _mutate(tasks):
        if not isinstance(tasks, list):
            return tasks
        for t in tasks:
            if isinstance(t, dict) and t.get("id") == task_id:
                t.update(updates)
                break
        return tasks

    safe_update_json(inbox_path, _mutate, default=[])


def run_once():
    settings = safe_read_json(SETTINGS_PATH, {})
    inbox_path = ROOT / settings["inbox_path"]
    output_dir = ROOT / settings["output_dir"]
    log_path = ROOT / settings["log_path"]

    pending = claim_pending_tasks(inbox_path)
    if not pending:
        append_log(log_path, "No pending tasks.")
        return

    writer_prompt = WRITER_PROMPT_PATH.read_text(encoding="utf-8")
    use_research = bool(settings.get("use_research", DEFAULT_USE_RESEARCH))
    researcher_prompt = RESEARCH_PROMPT_PATH.read_text(encoding="utf-8") if use_research else ""

    for task in pending:
        task_id = task.get("id", f"task-{int(time.time())}")
        title = task.get("title", "Untitled")
        prompt = task.get("prompt", "")
        append_log(log_path, f"Start task: {task_id} / {title}")

        if use_research:
            research = call_ollama(
                settings["ollama_base_url"],
                settings["research_model"],
                researcher_prompt,
                prompt,
                settings["request_timeout_sec"],
                settings["max_retries"],
                settings["retry_backoff_sec"],
            )
            writer_input = f"[사용자 요청]\n{prompt}\n\n[리서치 결과]\n{research}"
        else:
            research = "(skipped)"
            writer_input = f"[사용자 요청]\n{prompt}"

        final = call_ollama(
            settings["ollama_base_url"],
            settings["writer_model"],
            writer_prompt,
            writer_input,
            settings["request_timeout_sec"],
            settings["max_retries"],
            settings["retry_backoff_sec"],
        )

        applied_paths = []
        apply_error = ""
        target_dir_raw = (task.get("target_dir") or "").strip()
        if target_dir_raw:
            target_dir = Path(target_dir_raw)
            if target_dir.exists() and target_dir.is_dir():
                try:
                    payload = extract_json_block(final)
                    files = payload.get("files", []) if isinstance(payload, dict) else []
                    applied_paths = apply_file_actions(target_dir, files)
                except (ValueError, json.JSONDecodeError) as exc:
                    apply_error = f"json parse: {exc}"
                except OSError as exc:
                    apply_error = f"io: {exc}"

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = output_dir / f"{ts}_{task_id}.md"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        applied_text = "\n".join(f"- {p}" for p in applied_paths) if applied_paths else "(none)"
        out_path.write_text(
            (
                f"# {title}\n\n## Prompt\n{prompt}\n\n## Research\n{research}\n\n## Final\n{final}\n\n"
                f"## Applied Files\n{applied_text}\n\n## Apply Error\n{apply_error or '(none)'}\n"
            ),
            encoding="utf-8",
        )

        updates = {
            "status": "done",
            "output": str(out_path.relative_to(ROOT)).replace("\\", "/"),
            "applied_count": len(applied_paths),
        }
        if applied_paths:
            updates["applied_files"] = applied_paths
        if apply_error:
            updates["apply_error"] = apply_error
        finalize_task(inbox_path, task_id, updates)
        append_log(log_path, f"Done task: {task_id} -> {updates['output']}")


if __name__ == "__main__":
    run_once()
