"""
로컬 Knowledge 인덱싱 및 질의별 발췌 검색.

- 인덱스 대상은 **이 프로젝트 폴더(스크립트 루트) 하나로 고정**입니다.
- 데이터: 같은 폴더의 database.db(청크) + local_index.json(요약).
- 파일 스캔·청크 저장은 전부 로컬; 질의 응답 생성 시에만 외부 LLM API를 씁니다.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from config import ensure_loaded

# 이 앱·프로젝트가 있는 디렉터리 — Knowledge 인덱싱 루트(고정).
ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT

DATABASE_PATH = ROOT / "database.db"
LOCAL_INDEX_JSON = ROOT / "local_index.json"

# 동시에 두 번 인덱싱되면 SQLite·GUI 모두 악화됨(워처·수동 업데이트 겹침 방지)
_INDEX_ALL_LOCK = threading.Lock()

TEXT_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".json",
    ".md",
    ".mdx",
    ".yaml",
    ".yml",
    ".toml",
    ".txt",
    ".css",
    ".scss",
    ".html",
    ".htm",
    ".vue",
    ".rs",
    ".go",
    ".java",
    ".kt",
    ".cs",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
}

SKIP_DIR_NAMES = {
    "node_modules",
    ".git",
    "__pycache__",
    ".next",
    "dist",
    "build",
    ".venv",
    "venv",
    "env",
    ".idea",
    ".vscode",
    "coverage",
    ".turbo",
    "target",
}

SKIP_FILES = {".env", ".pem"}
MAX_FILE_BYTES = 600_000
CHUNK_SIZE = 3500
CHUNK_OVERLAP = 300


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _init_knowledge_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            added_at TEXT NOT NULL,
            last_indexed_at TEXT,
            last_stats TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL,
            rel_path TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            FOREIGN KEY(source_id) REFERENCES knowledge_sources(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_source ON knowledge_chunks(source_id)"
    )
    conn.commit()


def _ensure_fixed_project_source() -> None:
    """다른 경로로 등록된 소스는 제거하고, PROJECT_ROOT 하나만 남깁니다."""
    root_norm = str(ROOT.resolve())
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        cur = conn.execute("SELECT id, path FROM knowledge_sources")
        for sid, p in cur.fetchall():
            try:
                pn = str(Path(p).resolve())
            except OSError:
                pn = ""
            if pn != root_norm:
                conn.execute("DELETE FROM knowledge_chunks WHERE source_id = ?", (sid,))
                conn.execute("DELETE FROM knowledge_sources WHERE id = ?", (sid,))
        conn.execute(
            "INSERT OR IGNORE INTO knowledge_sources (path, added_at) VALUES (?, ?)",
            (root_norm, _utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def init_knowledge_tables() -> None:
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        _init_knowledge_schema(conn)
    finally:
        conn.close()
    _ensure_fixed_project_source()


def count_knowledge_chunks() -> int:
    """knowledge_chunks 행 수 — 0이면 아직 인덱싱 안 됨."""
    init_knowledge_tables()
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        cur = conn.execute("SELECT COUNT(*) FROM knowledge_chunks")
        row = cur.fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def list_sources() -> List[Tuple[int, str, Optional[str], Optional[str]]]:
    """(id, path, last_indexed_at, last_stats_json)"""
    init_knowledge_tables()
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        cur = conn.execute(
            "SELECT id, path, last_indexed_at, last_stats FROM knowledge_sources ORDER BY id ASC"
        )
        return [(int(r[0]), str(r[1]), r[2], r[3]) for r in cur.fetchall()]
    finally:
        conn.close()


def add_source_folder(path_str: str) -> int:
    """폴더 경로 등록. 존재해야 함."""
    p = Path(path_str).expanduser().resolve()
    if not p.is_dir():
        raise ValueError(f"폴더가 아닙니다: {path_str}")
    init_knowledge_tables()
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO knowledge_sources (path, added_at) VALUES (?, ?)",
            (str(p), _utc_now()),
        )
        conn.commit()
        cur = conn.execute("SELECT id FROM knowledge_sources WHERE path = ?", (str(p),))
        row = cur.fetchone()
        if not row:
            raise RuntimeError("경로 저장 실패")
        return int(row[0])
    finally:
        conn.close()


def remove_source(source_id: int) -> None:
    init_knowledge_tables()
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        conn.execute("DELETE FROM knowledge_chunks WHERE source_id = ?", (source_id,))
        conn.execute("DELETE FROM knowledge_sources WHERE id = ?", (source_id,))
        conn.commit()
    finally:
        conn.close()


def _should_skip_file(rel: Path) -> bool:
    name = rel.name.lower()
    for suf in SKIP_FILES:
        if name.endswith(suf) or name == suf.lstrip("*"):
            return True
    return False


def _iter_text_files(root: Path) -> List[Path]:
    out: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in SKIP_DIR_NAMES and not d.startswith(".")
        ]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                rel = p.relative_to(root)
            except ValueError:
                continue
            if _should_skip_file(rel):
                continue
            if p.suffix.lower() not in TEXT_EXTENSIONS:
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            out.append(p)
    return out


def _read_text_file(path: Path) -> Optional[str]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16", errors="replace")
        except UnicodeDecodeError:
            return None
    try:
        return raw.decode("utf-8", errors="replace")
    except UnicodeDecodeError:
        return None


def _chunk_text(text: str) -> List[str]:
    if not text.strip():
        return []
    chunks: List[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + CHUNK_SIZE, n)
        chunks.append(text[start:end])
        if end >= n:
            break
        start = end - CHUNK_OVERLAP
        if start < 0:
            start = 0
    return chunks


def _index_source(
    conn: sqlite3.Connection,
    source_id: int,
    root: Path,
    progress_cb: Optional[Callable[[str], None]],
) -> Tuple[int, int]:
    conn.execute("DELETE FROM knowledge_chunks WHERE source_id = ?", (source_id,))
    files = _iter_text_files(root)
    total_chunks = 0
    n_files = len(files)
    # 진행 로그는 소스당 약 40회 상한 — Tk 메인 스레드 큐 폭주 방지
    _cap = 40
    log_every = max(1, (n_files + _cap - 1) // _cap) if n_files else 1
    for fi, fp in enumerate(files):
        try:
            rel = str(fp.relative_to(root)).replace("\\", "/")
        except ValueError:
            continue
        body = _read_text_file(fp)
        if not body:
            continue
        parts = _chunk_text(body)
        for i, content in enumerate(parts):
            conn.execute(
                """
                INSERT INTO knowledge_chunks (source_id, rel_path, chunk_index, content)
                VALUES (?,?,?,?)
                """,
                (source_id, rel, i, content),
            )
            total_chunks += 1
        if progress_cb and (fi % log_every == 0 or fi == n_files - 1):
            progress_cb(
                f"[인덱스] ({fi + 1}/{n_files}) {rel[:72]}"
                + ("…" if len(rel) > 72 else "")
                + f" · 청크 +{len(parts)}"
            )
    return len(files), total_chunks


def index_all_sources(
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Dict[str, int]:
    """등록된 모든 소스 폴더를 다시 스캔합니다."""
    with _INDEX_ALL_LOCK:
        init_knowledge_tables()
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        stats = {"sources": 0, "files": 0, "chunks": 0}
        try:
            cur = conn.execute("SELECT id, path FROM knowledge_sources")
            rows = cur.fetchall()
            for sid, path_str in rows:
                root = Path(path_str)
                if not root.is_dir():
                    if progress_cb:
                        progress_cb(f"[건너뜀] 경로 없음: {path_str}")
                    continue
                stats["sources"] += 1
                if progress_cb:
                    progress_cb(f"[시작] 소스 #{sid} {root}")
                nf, nc = _index_source(conn, int(sid), root, progress_cb)
                stats["files"] += nf
                stats["chunks"] += nc
                conn.execute(
                    "UPDATE knowledge_sources SET last_indexed_at = ?, last_stats = ? WHERE id = ?",
                    (
                        _utc_now(),
                        json.dumps({"files": nf, "chunks": nc}, ensure_ascii=False),
                        sid,
                    ),
                )
                conn.commit()
                if progress_cb:
                    progress_cb(f"[완료] 소스 #{sid} — 파일 {nf}, 청크 {nc}")
        finally:
            conn.close()
        try:
            write_local_index_json()
        except OSError:
            pass
        return stats


def write_local_index_json() -> None:
    """
    인덱스 요약을 local_index.json 에 기록 (@Codebase 유사 파일 목록).
    """
    init_knowledge_tables()
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        cur = conn.execute(
            """
            SELECT ks.id, ks.path, ks.last_indexed_at, COUNT(kc.id)
            FROM knowledge_sources ks
            LEFT JOIN knowledge_chunks kc ON kc.source_id = ks.id
            GROUP BY ks.id
            """
        )
        sources_out: List[Dict[str, object]] = []
        for sid, path, last_ix, chunk_count in cur.fetchall():
            cur2 = conn.execute(
                "SELECT DISTINCT rel_path FROM knowledge_chunks WHERE source_id=? ORDER BY rel_path",
                (sid,),
            )
            files = [r[0] for r in cur2.fetchall()]
            sources_out.append(
                {
                    "id": int(sid),
                    "root": path,
                    "last_indexed_at": last_ix,
                    "indexed_file_count": len(files),
                    "chunk_count": int(chunk_count or 0),
                    "files": files,
                }
            )
        payload = {
            "updated_at": _utc_now(),
            "version": 1,
            "description": "로컬 Knowledge 요약 — 상세 청크는 database.db",
            "sources": sources_out,
        }
        LOCAL_INDEX_JSON.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    finally:
        conn.close()


_TOKEN_RE = re.compile(r"[\w가-힣]+", re.UNICODE)


def _query_terms(query: str) -> List[str]:
    q = query.lower()
    terms = [t for t in _TOKEN_RE.findall(q) if len(t) >= 2]
    if not terms:
        terms = [q.strip()[:80]] if q.strip() else []
    return terms[:48]


def _score_chunk(content_lower: str, terms: Sequence[str], rel_lower: str) -> int:
    s = 0
    for t in terms:
        if t in content_lower:
            s += content_lower.count(t)
        if t in rel_lower:
            s += 5
    return s


def retrieve_for_query(
    query: str,
    *,
    max_chars: int = 26000,
    max_chunks: int = 36,
) -> str:
    """질의와 관련된 청크를 점수순으로 이어 붙입니다 (비어 있으면 '')."""
    if not query.strip():
        return ""
    init_knowledge_tables()
    terms = _query_terms(query)
    if not terms:
        return ""

    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        cur = conn.execute(
            """
            SELECT ks.path, kc.rel_path, kc.chunk_index, kc.content
            FROM knowledge_chunks kc
            JOIN knowledge_sources ks ON ks.id = kc.source_id
            """
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    scored: List[Tuple[int, str, str, str]] = []
    for root_path, rel_path, chunk_idx, content in rows:
        rel_l = rel_path.lower()
        cl = content.lower()
        sc = _score_chunk(cl, terms, rel_l)
        if sc <= 0:
            continue
        header = f"### {root_path} / {rel_path} (청크 {chunk_idx})\n"
        scored.append((sc, header, content, rel_path))

    scored.sort(key=lambda x: -x[0])
    out_parts: List[str] = []
    total = 0
    for _sc, header, content, _rp in scored[: max_chunks * 2]:
        block = header + content
        if total + len(block) > max_chars:
            remain = max_chars - total
            if remain > 200:
                out_parts.append(block[:remain] + "\n…(잘림)")
            break
        out_parts.append(block)
        total += len(block)
        if len(out_parts) >= max_chunks:
            break

    return "\n\n".join(out_parts).strip()


def format_knowledge_instruction_block(retrieved: str) -> str:
    """시스템 프롬프트에 붙일 접두 설명 + 본문."""
    if not retrieved.strip():
        return ""
    return (
        "\n\n---\n[로컬 Knowledge Source — 우선 참고]\n"
        "아래는 이 PC에 인덱싱된 폴더에서 검색·발췌한 내용입니다. "
        "일반 웹 지식보다 우선하여 답변하고, 없는 내용만 다른 근거로 보완하세요.\n\n"
        f"{retrieved.strip()}\n---\n"
    )


# 기본 참조 문서 (파일이 삭제된 경우에만 코드에서 복구)
KNOWLEDGE_DIR = ROOT / "knowledge"
TEAM_LOCAL_CONTEXT_FILE = KNOWLEDGE_DIR / "team_local_context.md"

_FALLBACK_TEAM_CONTEXT = """# AI 비서 팀 — 로컬 참조 (자동 생성)

이 문서는 로컬 Knowledge 인덱스가 비어 있을 때 복구용으로 생성됩니다.
「지금 업데이트」로 전체 프로젝트를 스캔하면 코드·문서가 SQLite 청크로 들어갑니다.

## 팀 구성
CEO, 리서처, 분석가, 개발자, 스케줄러, 기획자, 편집자, 회계사, 법무사, 요약가 — 총 10명.
작업 폴더 루트의 `team_handoff.md`에 미션 결과가 누적됩니다.

## 비용·동작
로컬 DB 발췌가 시스템 프롬프트에 붙으면 일반 지식만으로 추측하는 비중이 줄어듭니다.
인덱스가 비어 있으면 Gemini API 호출은 그대로이며, 컨텍스트 보강만 없습니다.

## 검색 키워드
비서 팀, 새프로젝트, 로컬 knowledge, 인덱스, 코드, 작업 폴더, CEO, 미션, 첨부 파일.
"""


def ensure_default_knowledge_documents() -> None:
    """
    `knowledge/team_local_context.md` 가 없거나 거의 비어 있으면 채웁니다.
    AI 비서들이 로컬 검색으로 찾을 수 있는 고정 참조 텍스트입니다.
    """
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if TEAM_LOCAL_CONTEXT_FILE.exists() and TEAM_LOCAL_CONTEXT_FILE.stat().st_size >= 80:
            return
    except OSError:
        pass
    try:
        TEAM_LOCAL_CONTEXT_FILE.write_text(_FALLBACK_TEAM_CONTEXT, encoding="utf-8")
    except OSError:
        pass


def knowledge_import_from_git(repo_url: str) -> Tuple[bool, str]:
    """
    공개 Git 저장소를 `knowledge/github_import`에 clone 또는 pull 합니다.
    이후 「지금 업데이트」로 청크 인덱싱하세요.
    """
    ensure_default_knowledge_documents()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    dest = KNOWLEDGE_DIR / "github_import"
    url = repo_url.strip()
    if not url.startswith(("http://", "https://", "git@")):
        return False, "URL 형식을 확인하세요 (https://... .git 권장)."
    try:
        if dest.exists() and (dest / ".git").is_dir():
            r = subprocess.run(
                ["git", "-C", str(dest), "pull", "--ff-only"],
                capture_output=True,
                text=True,
                timeout=300,
                encoding="utf-8",
                errors="replace",
            )
            if r.returncode != 0:
                err = (r.stderr or r.stdout or "").strip()
                return False, f"git pull 실패:\n{err[:2000]}"
            return True, f"pull 완료 → {dest}\n「지금 업데이트」로 인덱스하세요."
        if dest.exists():
            shutil.rmtree(dest)
        r = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(dest)],
            capture_output=True,
            text=True,
            timeout=600,
            encoding="utf-8",
            errors="replace",
        )
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip()
            return False, f"git clone 실패:\n{err[:2000]}"
        return True, f"clone 완료 → {dest}\n「지금 업데이트」로 인덱스하세요."
    except FileNotFoundError:
        return False, "git 명령을 찾을 수 없습니다. Git for Windows를 설치하세요."
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def knowledge_precheck_for_send(query: str) -> Tuple[Optional[str], str]:
    """
    전송 전 로컬 Knowledge 활용 가능 여부 안내.

    반환 (level, message):
    - (None, "") — 로컬 발췌가 붙을 수 있음(알림 불필요).
    - ("warning", ...) — 인덱스 청크 없음 · API 위주(확인/취소용).
    - ("info", ...) — 인덱스는 있으나 이번 질의와 매칭 발췌 없음.

    query 가 매우 길면 앞부분 위주로 검색합니다(첨부 대용량 대비).
    """
    ensure_loaded()
    ensure_default_knowledge_documents()
    init_knowledge_tables()
    q = (query or "").strip()
    if not q:
        return None, ""
    sample = q if len(q) <= 14000 else (q[:10000] + "\n" + q[-4000])
    n_chunks = count_knowledge_chunks()
    retrieved = retrieve_for_query(sample).strip()

    if n_chunks == 0:
        return (
            "warning",
            "로컬 Knowledge 인덱스에 텍스트 청크가 없습니다.\n\n"
            "먼저 「지금 업데이트」로 이 폴더(새프로젝트) 소스를 스캔하면 DB에 넣을 수 있어 "
            "API 호출만으로 추측하는 비중을 줄일 수 있습니다.\n\n"
            "지금 전송하면 Gemini API로 답변 생성만 진행됩니다(비용 발생).",
        )
    if not retrieved:
        return (
            "info",
            "이번 입력 문구와 겹치는 로컬 DB 발췌가 없습니다.\n"
            "첨부·입력 본문과 API(일반 지식) 비중이 커집니다.\n"
            "(인덱스에는 데이터가 있습니다.)",
        )
    return None, ""
