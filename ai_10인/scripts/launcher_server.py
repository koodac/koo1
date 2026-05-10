import json
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from common import append_log as _common_append_log
from common import safe_read_json, safe_update_json


ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "launcher"
UPLOADS_DIR = ROOT / "tasks" / "uploads"
TASKS_PATH = ROOT / "tasks" / "inbox.json"
REVIEW_PATH = ROOT / "tasks" / "review_inbox.json"
RUNTIME_LOG = ROOT / "logs" / "runtime.log"
MAX_INLINE_CHARS = 12000
MAX_REF_FILES = 30
MAX_REQUEST_BYTES = 8 * 1024 * 1024


def append_log(message: str):
    _common_append_log(RUNTIME_LOG, message)


def read_text_safely(path: Path) -> str:
    for enc in ("utf-8", "cp949", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except Exception:
            continue
    return ""


def truncate_text(text: str, limit: int = MAX_INLINE_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n...[truncated {len(text) - limit} chars]"


def resolve_path_references(command: str):
    lines = command.splitlines()
    remaining = []
    refs = []
    warnings = []
    target_dirs = []

    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("@"):
            remaining.append(line)
            continue

        raw = stripped[1:].strip().strip('"').strip("'")
        if not raw:
            continue

        p = Path(raw)
        if not p.is_absolute():
            p = (ROOT / raw).resolve()

        if not p.exists():
            warnings.append(f"missing path: {raw}")
            continue

        if p.is_file():
            refs.append(p)
            continue

        target_dirs.append(str(p))
        added = 0
        for child in sorted(p.rglob("*")):
            if child.is_file():
                refs.append(child)
                added += 1
                if added >= MAX_REF_FILES:
                    warnings.append(f"folder clipped to {MAX_REF_FILES} files: {str(p)}")
                    break

    cleaned = "\n".join(x for x in remaining).strip()
    return cleaned, refs[:MAX_REF_FILES], warnings, target_dirs


def make_agent_status():
    tasks = safe_read_json(TASKS_PATH, [])
    reviews = safe_read_json(REVIEW_PATH, [])
    pending_tasks = [x for x in tasks if isinstance(x, dict) and x.get("status") == "pending"]
    in_progress_tasks = [x for x in tasks if isinstance(x, dict) and x.get("status") == "in_progress"]
    pending_reviews = [x for x in reviews if isinstance(x, dict) and x.get("status") == "pending"]
    in_progress_reviews = [x for x in reviews if isinstance(x, dict) and x.get("status") == "in_progress"]

    write_busy = bool(pending_tasks or in_progress_tasks)
    review_busy = bool(pending_reviews or in_progress_reviews)

    return {
        "agents": [
            {"id": "research", "name": "리서치 팀원", "status": "작업중" if write_busy else "대기", "queue": len(pending_tasks)},
            {"id": "writer", "name": "작성 팀원", "status": "작업중" if write_busy else "대기", "queue": len(pending_tasks)},
            {"id": "review", "name": "검토 팀원", "status": "작업중" if review_busy else "대기", "queue": len(pending_reviews)},
        ],
        "pending_tasks": len(pending_tasks),
        "in_progress_tasks": len(in_progress_tasks),
        "pending_reviews": len(pending_reviews),
        "in_progress_reviews": len(in_progress_reviews),
        "timestamp": datetime.now().strftime("%H:%M:%S"),
    }


class LauncherHandler(BaseHTTPRequestHandler):
    def _json(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_file(self, file_path: Path):
        if not file_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        content = file_path.read_bytes()
        ext = file_path.suffix.lower()
        ctype = "text/plain; charset=utf-8"
        if ext == ".html":
            ctype = "text/html; charset=utf-8"
        elif ext == ".css":
            ctype = "text/css; charset=utf-8"
        elif ext == ".js":
            ctype = "application/javascript; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path == "/api/status":
            self._json(make_agent_status())
            return

        req_path = self.path
        if req_path == "/":
            req_path = "/index.html"
        file_path = STATIC_DIR / req_path.lstrip("/")
        self._serve_file(file_path)

    def do_POST(self):
        if self.path == "/api/command":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_REQUEST_BYTES:
                    self._json({"ok": False, "message": "요청 크기가 너무 큽니다. 파일 수를 줄여주세요."}, status=413)
                    return

                raw = self.rfile.read(length)
                body = json.loads(raw.decode("utf-8")) if raw else {}
                command = (body.get("command") or "").strip()
                files = body.get("files") or []

                if not command:
                    self._json({"ok": False, "message": "명령어가 비어 있습니다."}, status=400)
                    return

                base_command, path_refs, ref_warnings, target_dirs = resolve_path_references(command)
                if not base_command:
                    base_command = command

                saved = []
                inline_blocks = []
                UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
                now = int(time.time())
                for idx, f in enumerate(files):
                    name = (f.get("name") or f"upload-{idx}.txt").replace("/", "_").replace("\\", "_")
                    content = f.get("content") or ""
                    out = UPLOADS_DIR / f"{now}_{name}"
                    out.write_text(content, encoding="utf-8")
                    saved.append(str(out.relative_to(ROOT)).replace("\\", "/"))
                    inline_blocks.append(f"### {name}\n{truncate_text(content)}")

                for rp in path_refs:
                    rel = str(rp)
                    try:
                        rel = str(rp.relative_to(ROOT)).replace("\\", "/")
                    except Exception:
                        rel = str(rp)
                    content = read_text_safely(rp)
                    if not content:
                        continue
                    inline_blocks.append(f"### {rel}\n{truncate_text(content)}")

                task_id = f"task-{int(time.time() * 1000)}"
                prompt = base_command
                if saved:
                    prompt += "\n\n[첨부 파일]\n" + "\n".join(f"- {p}" for p in saved)
                if inline_blocks:
                    prompt += "\n\n[첨부 내용]\n" + "\n\n".join(inline_blocks)
                if ref_warnings:
                    prompt += "\n\n[경로 참조 경고]\n" + "\n".join(f"- {w}" for w in ref_warnings)

                new_task = {
                    "id": task_id,
                    "title": base_command[:40],
                    "prompt": prompt,
                    "status": "pending",
                    "source": "launcher",
                    "target_dir": target_dirs[0] if target_dirs else "",
                }

                def _append(tasks):
                    if not isinstance(tasks, list):
                        tasks = []
                    tasks.append(new_task)
                    return tasks

                safe_update_json(TASKS_PATH, _append, default=[])
                append_log(f"Launcher queued task: {task_id}")
                self._json({"ok": True, "task_id": task_id, "saved_files": saved, "path_refs": len(path_refs)})
                return
            except Exception as exc:
                append_log(f"Launcher error: {exc}")
                self._json({"ok": False, "message": "서버 처리 중 오류가 발생했습니다. 파일 수를 줄여 재시도해주세요."}, status=500)
                return

        self._json({"ok": False, "message": "Unsupported endpoint"}, status=404)


def run():
    host = "127.0.0.1"
    port = 5600
    print(f"Launcher running at http://{host}:{port}")
    server = ThreadingHTTPServer((host, port), LauncherHandler)
    server.serve_forever()


if __name__ == "__main__":
    run()
