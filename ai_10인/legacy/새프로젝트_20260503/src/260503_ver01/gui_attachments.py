"""
사용자 메시지에 로컬 파일 내용을 합쳐 에이전트에 전달합니다.
폴더(프로젝트)를 넣으면 하위 파일을 골라 목록에 넣습니다.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, List

MAX_ATTACH_FILES = 100
MAX_BYTES_PER_FILE = 200_000

# 폴더 스캔 시 제외할 디렉터리·확장자
SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "dist",
        "build",
        ".idea",
        ".cursor",
        ".mypy_cache",
        ".pytest_cache",
        "eggs",
        ".tox",
    }
)

# 폴더 첨부 시 용량·토큰 폭증 방지(예: npm lock 전체, Gemini 무료 한도 초과)
SKIP_FILE_NAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "pnpm-lock.yml",
        "bun.lockb",
        "composer.lock",
        "Gemfile.lock",
        "Cargo.lock",
    }
)

SKIP_EXT = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".zip",
        ".7z",
        ".rar",
        ".pdf",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".mp4",
        ".mp3",
        ".wav",
        ".pyc",
        ".pyo",
    }
)


def collect_project_files(root: Path, *, max_files: int = MAX_ATTACH_FILES) -> List[Path]:
    """
    프로젝트 폴더 아래 파일 경로를 수집합니다(깊이·개수 상한).
    README·*.py·설정 파일 우선 정렬.
    """
    root = root.resolve()
    if not root.is_dir():
        return []

    collected: List[Path] = []
    max_depth = 12

    def walk(d: Path, depth: int) -> None:
        if depth > max_depth or len(collected) >= max_files:
            return
        try:
            items = sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except OSError:
            return
        for p in items:
            if len(collected) >= max_files:
                return
            if p.is_dir():
                if p.name in SKIP_DIR_NAMES or (
                    p.name.startswith(".") and p.name not in {".github"}
                ):
                    continue
                walk(p, depth + 1)
            else:
                if p.name in SKIP_FILE_NAMES:
                    continue
                if p.suffix.lower() in SKIP_EXT:
                    continue
                if p.name.startswith(".") and p.name not in {
                    ".env",
                    ".gitignore",
                    ".env.example",
                }:
                    continue
                collected.append(p)

    walk(root, 0)

    def prio(p: Path) -> tuple:
        try:
            rel = str(p.relative_to(root))
        except ValueError:
            rel = p.name
        n = p.name.lower()
        if n in ("readme.md", "readme.txt", "readme.rst"):
            return (0, rel)
        if n == ".gitignore" or n == ".env.example":
            return (0, rel)
        if n.endswith(".py"):
            return (1, rel)
        if n.endswith((".md", ".json", ".toml", ".yaml", ".yml", ".txt", ".cfg", ".ini")):
            return (2, rel)
        return (3, rel)

    collected.sort(key=prio)
    return collected[:max_files]


def _display_path_for_list(paths: List[Path]) -> Callable[[Path], str]:
    """여러 첨부가 같은 프로젝트일 때 상대 경로로 짧게 표시."""
    try:
        resolved = [p.resolve() for p in paths]
        common = Path(os.path.commonpath([str(p) for p in resolved]))
        if not common.is_dir():
            common = common.parent

        def disp(p: Path) -> str:
            try:
                return str(p.resolve().relative_to(common))
            except ValueError:
                return p.name

        return disp
    except Exception:
        return lambda p: p.name


def read_file_for_prompt(path: Path) -> str:
    try:
        data = path.read_bytes()[:MAX_BYTES_PER_FILE]
    except OSError as exc:
        return f"(파일을 읽지 못했습니다: {exc})"

    truncated = len(data) == MAX_BYTES_PER_FILE
    note = f"\n... (앞부분 {MAX_BYTES_PER_FILE}바이트만 포함)" if truncated else ""

    for enc in ("utf-8", "cp949", "utf-8-sig"):
        try:
            text = data.decode(enc)
            return text + note
        except UnicodeDecodeError:
            continue
    return (
        f"(바이너리 또는 인코딩 미지원 — 경로만 참고하세요)\n"
        f"절대경로: {path.resolve()}"
    )


def build_message_with_attachments(user_text: str, paths: list[Path]) -> str:
    """입력란 문장 + 첨부 파일 내용을 하나의 사용자 메시지로 합칩니다."""
    parts: list[str] = []
    t = user_text.strip()
    if t:
        parts.append(t)
    if paths:
        if parts:
            parts.append("")
        parts.append("--- 첨부 파일 ---")
        disp = _display_path_for_list(paths)
        for p in paths:
            parts.append(f"\n### {disp(p)}\n경로: `{p.resolve()}`\n")
            parts.append(read_file_for_prompt(p))
    return "\n".join(parts).strip()
