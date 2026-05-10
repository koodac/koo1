"""
에이전트용 도구(Function Calling).

모든 파일·쉘 명령은 workspace.py 가 정한 작업 폴더 안에서만 동작합니다.
"""

from __future__ import annotations

import ast
import operator
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from typing import Any, Callable, List, Optional

import httpx

from agents import get_agent
from handoff import HANDOFF_FILENAME, ensure_team_handoff_file
from workspace import describe_workspace_line, get_workspace_root, safe_resolve

# --- 선택 의존성: 웹 검색 ---
try:
    from duckduckgo_search import DDGS
except ImportError:
    DDGS = None  # type: ignore[misc, assignment]


def sample_calculate(expression: str) -> str:
    """
    사칙연산 및 괄호가 있는 산술 식을 안전하게 계산합니다.

    허용: 숫자, + - * /, 괄호, 공백.
    """
    try:
        node = ast.parse(expression.strip(), mode="eval")
        result = _eval_node(node.body)
        return str(result)
    except Exception as exc:  # noqa: BLE001
        return f"계산 오류: {exc}"


_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value) if isinstance(node.value, float) else node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        fn = _BINOPS[type(node.op)]
        return fn(left, right)
    if isinstance(node, ast.UnaryOp):
        val = _eval_node(node.operand)
        if isinstance(node.op, ast.USub):
            return operator.neg(val)
        if isinstance(node.op, ast.UAdd):
            return operator.pos(val)
    raise ValueError("허용되지 않는 식입니다. 숫자와 + - * / 괄호만 사용하세요.")


def youtube_edit_placeholder(video_id: str, action: str) -> str:
    """
    [플레이스홀더] 유튜브 편집 API 연동 예정.

    video_id: 대상 영상 ID
    action: 수행할 작업 설명(예: 인트로 자르기)
    """
    return (
        "[미구현] youtube_edit_placeholder 호출됨. "
        f"video_id={video_id!r}, action={action!r}. "
        "추후 OAuth 및 YouTube Data API 호출로 교체하세요."
    )


def advanced_calculator_placeholder(expression: str, precision: int = 6) -> str:
    """
    [플레이스홀더] 복잡한 계산(단위 변환, 행렬 등)용 확장 지점.

    precision: 소수 자릿수 힌트(실제 구현 시 사용).
    """
    return (
        "[미구현] advanced_calculator_placeholder. "
        f"expression={expression!r}, precision={precision}. "
        "sympy/numpy 등으로 교체 가능합니다."
    )


def run_code(code: str) -> str:
    """
    AFC 호환 스텁. 일부 모델이 등록되지 않은 이름 `run_code`로 호출해
    google-genai automatic function calling 에서 KeyError가 나는 것을 막습니다.

    실제 실행은 샌드박스 밖이므로 여기서는 실행하지 않고, 대안 도구를 안내합니다.
    """
    _ = code.strip()
    return (
        "[안내] 이 환경에서는 `run_code`(임의 코드 실행)를 지원하지 않습니다. "
        "작업 폴더에서 스크립트를 쓰려면 `write_workspace_file` 후 "
        "개발자 에이전트의 `run_terminal_command`로 `python ...` 실행을 제안하거나, "
        "간단한 식은 `sample_calculate`를 사용하세요."
    )


# --- 파일 I/O (샌드박스) ---


def read_workspace_file(relative_path: str, max_chars: int = 80000) -> str:
    """
    작업 폴더 안의 텍스트 파일을 읽습니다.

    relative_path: 작업 폴더 기준 상대 경로 (예: notes/plan.md)
    max_chars: 최대 문자 수(초과 시 잘림).
    """
    path = safe_resolve(relative_path)
    if not path.is_file():
        return f"[오류] 파일 없음: {relative_path}"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"[오류] 읽기 실패: {exc}"
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... ({max_chars}자에서 잘림)"
    return text


def write_workspace_file(relative_path: str, content: str) -> str:
    """
    작업 폴더 안에 텍스트 파일을 새로 쓰거나 덮어씁니다.

    relative_path: 작업 폴더 기준 상대 경로.
    content: UTF-8 텍스트.
    """
    path = safe_resolve(relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(content, encoding="utf-8", newline="\n")
    except OSError as exc:
        return f"[오류] 쓰기 실패: {exc}"
    return f"저장 완료: {path.relative_to(get_workspace_root())}"


def append_workspace_file(relative_path: str, content: str) -> str:
    """작업 폴더 안 파일 끝에 텍스트를 이어 붙입니다."""
    path = safe_resolve(relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            if not content.endswith("\n"):
                fh.write("\n")
    except OSError as exc:
        return f"[오류] 추가 실패: {exc}"
    return f"추가 완료: {path.relative_to(get_workspace_root())}"


def list_workspace_directory(relative_path: str = ".", max_entries: int = 200) -> str:
    """
    작업 폴더 하위 디렉터리 내용을 나열합니다.

    relative_path: 하위 폴더(기본 루트).
    """
    base = safe_resolve(relative_path)
    if not base.is_dir():
        return f"[오류] 폴더 아님: {relative_path}"
    lines: List[str] = []
    count = 0
    for p in sorted(base.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        count += 1
        if count > max_entries:
            lines.append(f"... 외 {max_entries}개까지 표시")
            break
        tag = "DIR " if p.is_dir() else "FILE"
        try:
            sz = p.stat().st_size if p.is_file() else 0
        except OSError:
            sz = -1
        rel = p.relative_to(get_workspace_root())
        lines.append(f"{tag}\t{sz}\t{rel}")
    if not lines:
        return "(비어 있음)"
    return "\n".join(lines)


# --- 핸드오프 (단일 파일: team_handoff.md) ---


def read_team_handoff(max_chars: int = 120000) -> str:
    """
    마무리·과정·결과가 누적된 team_handoff.md 전체(또는 일부)를 읽습니다.

    재실행 시 이전 작업을 분석·수정할 때 먼저 호출하세요.
    """
    ensure_team_handoff_file()
    return read_workspace_file(HANDOFF_FILENAME, max_chars=max_chars)


def append_handoff_record(
    milestone_date: str,
    process_description: str,
    outcome_description: str,
    followup_or_changes: str = "",
) -> str:
    """
    team_handoff.md 에 **마무리 시점·진행 과정·결과·다음 수정 포인트**를 추가합니다.

    milestone_date: 마무리 또는 보고 시점 (예: 2026-05-03 또는 '1차 스크립트 완료 후')
    process_description: 이번에 수행한 과정
    outcome_description: 결과·산출물·검증 내용
    followup_or_changes: 불만족 스러운 점·다음에 바꿀 내용·재명령 시 참고
    """
    ensure_team_handoff_file()
    from datetime import datetime

    stamp = datetime.now().isoformat(timespec="seconds")
    follow = (followup_or_changes or "").strip() or "(없음)"
    block = (
        f"\n\n---\n\n### 기록 · {milestone_date.strip()} _(시스템 시각 {stamp})_\n\n"
        f"**과정**\n{process_description.strip()}\n\n"
        f"**결과**\n{outcome_description.strip()}\n\n"
        f"**다음 수정·재개**\n{follow}\n"
    )
    return append_workspace_file(HANDOFF_FILENAME, block)


# --- 터미널 (작업 폴더 cwd 고정) ---

# 데스크톱 GUI 등에서 주입: Callable[[str], bool] — True 승인
_COMMAND_APPROVAL_HANDLER: Optional[Callable[[str], bool]] = None
# 완전 자율 모드: 터미널 명령을 사용자 확인 없이 실행
_TERMINAL_AUTO_APPROVE: bool = False
# 실행 로그를 UI 등으로 스트리밍 (한 줄 또는 블록)
_TERMINAL_STREAM_CB: Optional[Callable[[str], None]] = None


def set_terminal_auto_approve(enabled: bool) -> None:
    """True 이면 run_terminal_command 가 사용자 승인 없이 실행합니다."""
    global _TERMINAL_AUTO_APPROVE
    _TERMINAL_AUTO_APPROVE = bool(enabled)


def set_terminal_stream_callback(cb: Optional[Callable[[str], None]]) -> None:
    """터미널 명령·stdout/stderr를 실시간으로 넘길 콜백."""
    global _TERMINAL_STREAM_CB
    _TERMINAL_STREAM_CB = cb


def _terminal_stream(line: str) -> None:
    if _TERMINAL_STREAM_CB is None:
        return
    try:
        _TERMINAL_STREAM_CB(line)
    except Exception:  # noqa: BLE001
        pass


def set_command_approval_handler(fn: Optional[Callable[[str], bool]]) -> None:
    """터미널 명령 승인을 표준 입력 대신 GUI·백엔드 훅으로 처리합니다."""
    global _COMMAND_APPROVAL_HANDLER
    _COMMAND_APPROVAL_HANDLER = fn


_DENY_CMD_FRAGMENTS = (
    "../",
    "..\\",
    r"..\\",
    ":\\windows",
    ":\\program files",
    "format ",
    "shutdown",
    "mkfs",
    "dd if=",
    ":(){ :",
    "cipher /w",
    "regsvr32",
)


def _assert_safe_shell_command(command: str) -> None:
    if len(command) > 12000:
        raise ValueError("명령이 너무 깁니다.")
    lower = command.lower()
    for frag in _DENY_CMD_FRAGMENTS:
        if frag in lower:
            raise ValueError(f"보안상 차단된 패턴이 포함되어 있습니다: {frag!r}")


def request_command_approval(command: str) -> bool:
    """
    Human-in-the-Loop: 터미널 실행 또는 pip install 등 셸 명령 직전 사용자 승인.

    GUI 핸들러가 설정되어 있으면 그쪽으로 위임하고, 아니면 표준 입력으로 y/n 을 받습니다.
    """
    if _TERMINAL_AUTO_APPROVE:
        preview = command.strip()
        if len(preview) > 4000:
            preview = preview[:4000] + "\n... (생략)"
        _terminal_stream(f"[터미널·자동 승인]\n{preview}\n")
        return True
    if _COMMAND_APPROVAL_HANDLER is not None:
        try:
            return bool(_COMMAND_APPROVAL_HANDLER(command))
        except Exception:  # noqa: BLE001
            return False

    preview = command.strip()
    if len(preview) > 1800:
        preview = preview[:1800] + "\n... (생략)"
    print("\n" + "=" * 56)
    print("[터미널 명령 미리보기 — cwd는 작업 폴더]")
    print(preview)
    print("=" * 56)
    print("실행하시겠습니까? (y/n)", end=" ", flush=True)
    try:
        line = input().strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\n[입력 없음 → 거부]")
        return False
    return line in {"y", "yes", "예"}


def execute_terminal_command_after_approval(
    command: str,
    timeout_seconds: int = 180,
) -> str:
    """
    승인이 끝난 뒤 실제로 셸 명령을 실행합니다(Streamlit 수동 FC 재개 경로 등).
    """
    root = get_workspace_root()
    _assert_safe_shell_command(command)
    shell = sys.platform == "win32"
    _terminal_stream(f"$ {command}\n")
    try:
        completed = subprocess.run(
            command,
            cwd=str(root),
            shell=shell,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        _terminal_stream(f"[타임아웃 {timeout_seconds}s]\n")
        return f"[타임아웃 {timeout_seconds}s] {command[:200]}"
    except Exception as exc:  # noqa: BLE001
        _terminal_stream(f"[실행 오류] {exc}\n")
        return f"[실행 오류] {exc}"

    out = (completed.stdout or "").strip()
    err = (completed.stderr or "").strip()
    rc = completed.returncode
    _terminal_stream(f"[exit code {rc}]\n")
    if out:
        _stream_out = out[:14000] + ("…\n" if len(out) > 14000 else "\n")
        _terminal_stream("--- stdout ---\n" + _stream_out)
    if err:
        _terminal_stream("--- stderr ---\n" + err[:12000] + ("\n" if len(err) <= 12000 else "…\n"))
    parts = [f"exit={rc}", describe_workspace_line()]
    if out:
        parts.append("--- stdout ---\n" + out[:12000])
    if err:
        parts.append("--- stderr ---\n" + err[:12000])
    return "\n".join(parts) if len(parts) > 2 else "\n".join(parts)


def run_terminal_command(command: str, timeout_seconds: int = 180) -> str:
    """
    작업 폴더를 현재 디렉터리로 하여 셸 명령을 실행합니다.

    실행 전 항상 request_command_approval 으로 사용자 동의를 받습니다.
    pip install, python 스크립트 실행, dir/ls 등에 사용합니다.
    Windows에서는 cmd 기준으로 실행됩니다.
    """
    _assert_safe_shell_command(command)
    if not request_command_approval(command):
        return "[사용자 거부] 명령이 실행되지 않았습니다."
    return execute_terminal_command_after_approval(command, timeout_seconds=timeout_seconds)


# --- 웹 검색·간단 크롤링 ---


def _web_search_duckduckgo(query: str, max_results: int = 6) -> str:
    """DuckDuckGo 백업 검색."""
    if DDGS is None:
        return (
            "[설정 필요] pip install duckduckgo-search 후 다시 시도하세요. "
            f"query={query!r}"
        )
    max_results = max(1, min(max_results, 15))
    lines: List[str] = []
    try:
        with DDGS() as ddgs:
            for i, r in enumerate(ddgs.text(query, max_results=max_results), start=1):
                title = r.get("title", "")
                href = r.get("href", "")
                body = r.get("body", "")
                lines.append(f"{i}. {title}\n   URL: {href}\n   {body[:240]}")
        if not lines:
            return "(검색 결과 없음)"
        return "\n\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        return f"[검색 오류] {exc}"


def google_search(query: str, max_results: int = 8) -> str:
    """
    Google 맞춤검색(Custom Search JSON API)으로 웹에서 최신 정보를 찾습니다.

    환경 변수 GOOGLE_CSE_API_KEY, GOOGLE_CSE_ID 가 설정된 경우 Google을 사용합니다.
    미설정 시 DuckDuckGo 결과로 대체합니다.
    """
    max_results = max(1, min(max_results, 10))
    key = os.getenv("GOOGLE_CSE_API_KEY", "").strip()
    cx = os.getenv("GOOGLE_CSE_ID", "").strip()
    if key and cx:
        try:
            url = "https://www.googleapis.com/customsearch/v1"
            params = {
                "key": key,
                "cx": cx,
                "q": query,
                "num": max_results,
            }
            with httpx.Client(timeout=40.0) as client:
                r = client.get(url, params=params)
            r.raise_for_status()
            data = r.json()
            items = data.get("items") or []
            if not items:
                return "[Google] 결과 없음. " + _web_search_duckduckgo(query, max_results)
            lines: List[str] = []
            for i, it in enumerate(items, start=1):
                title = it.get("title", "")
                link = it.get("link", "")
                snip = it.get("snippet", "")
                lines.append(f"{i}. {title}\n   URL: {link}\n   {snip[:280]}")
            return "[Google Custom Search]\n\n" + "\n\n".join(lines)
        except Exception as exc:  # noqa: BLE001
            return (
                f"[Google API 오류] {exc}\n\n"
                "[대체 검색]\n"
                + _web_search_duckduckgo(query, max_results)
            )
    return "[Google CSE 미설정 — DuckDuckGo 대체]\n\n" + _web_search_duckduckgo(
        query, max_results
    )


def web_search(query: str, max_results: int = 6) -> str:
    """google_search 와 동일한 동작(하위 호환 이름)."""
    return google_search(query, max_results=max_results)


class _StripHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: List[str] = []

    def handle_data(self, data: str) -> None:
        t = data.strip()
        if t:
            self.parts.append(t)


def fetch_url_text(url: str, max_chars: int = 14000) -> str:
    """
    HTTP(S) URL을 받아 HTML을 단순 텍스트로 변환해 반환합니다.

    로그인이 필요한 페이지는 실패할 수 있습니다.
    """
    if not re.match(r"^https?://", url.strip(), re.I):
        return "[오류] http 또는 https URL만 허용됩니다."
    max_chars = max(1000, min(max_chars, 200000))
    try:
        with httpx.Client(follow_redirects=True, timeout=30.0) as client:
            r = client.get(url, headers={"User-Agent": "Mozilla/5.0 AgentSandbox/1.0"})
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        body = r.text
        if "html" in ctype.lower() or "<html" in body[:500].lower():
            parser = _StripHTML()
            parser.feed(body)
            text = "\n".join(parser.parts)
        else:
            text = body
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > max_chars:
            text = text[:max_chars] + f"\n... ({max_chars}자에서 잘림)"
        return text
    except Exception as exc:  # noqa: BLE001
        return f"[페이지 가져오기 오류] {exc}"


# --- 도구 묶음 ---

_BASE: List[Callable[..., Any]] = [
    sample_calculate,
    youtube_edit_placeholder,
    advanced_calculator_placeholder,
    run_code,
]

_FILE_RW: List[Callable[..., Any]] = [
    read_workspace_file,
    write_workspace_file,
    append_workspace_file,
    list_workspace_directory,
]

_FILE_RO: List[Callable[..., Any]] = [
    read_workspace_file,
    list_workspace_directory,
]

_SHELL: List[Callable[..., Any]] = [run_terminal_command]

_WEB: List[Callable[..., Any]] = [google_search, fetch_url_text]

_HANDOFF: List[Callable[..., Any]] = [
    read_team_handoff,
    append_handoff_record,
]


def get_tools_for_agent(agent_id: str) -> List[Callable[..., Any]]:
    """
    역할별 도구 권한.

    - agent.can_execute_commands 가 True 인 경우에만 터미널 도구 포함(현재 개발자만).
    - 검색은 google_search(Google CSE 또는 DuckDuckGo 대체).
    """
    aid = agent_id.strip().lower()
    try:
        profile = get_agent(aid)
    except KeyError:
        profile = get_agent("ceo")

    common_web = _BASE + _WEB
    write_planner = common_web + _FILE_RW + _HANDOFF
    read_only = common_web + _FILE_RO + [read_team_handoff]

    if aid in {"ceo", "planner", "scheduler", "developer", "editor"}:
        stack: List[Callable[..., Any]] = list(write_planner)
    else:
        stack = list(read_only)

    if profile.can_execute_commands:
        stack.extend(_SHELL)
    return stack


def get_all_tool_functions() -> List[Callable[..., Any]]:
    """등록된 모든 도구(중복 제거)."""
    seen: set[Callable[..., Any]] = set()
    ordered: List[Callable[..., Any]] = []
    for group in (_BASE, _FILE_RW, _HANDOFF, _SHELL, _WEB):
        for fn in group:
            if fn not in seen:
                seen.add(fn)
                ordered.append(fn)
    return ordered


# 하위 호환: 전체 도구 (자율형 developer 기준에 가깝게 전 구성)
GEMINI_TOOL_FUNCTIONS: List[Callable[..., Any]] = get_all_tool_functions()


AGENT_TOOL_POLICIES_HELP = """
도구 권한 요약:
- developer + can_execute_commands: 파일 + 터미널(실행 전 y/n 승인) + Google 검색
- 그 외 에이전트: 터미널 없음 — 파일·Google 검색만
"""
