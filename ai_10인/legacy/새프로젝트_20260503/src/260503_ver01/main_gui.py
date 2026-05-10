"""
로컬 전용 CustomTkinter 앱 — 웹 브라우저 없이 단독 데스크톱 창.

history.json · database.db 동기화. 닫기(X)는 트레이로 최소화(완전 종료 아님).
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk
from PIL import Image, ImageDraw

from agents import AGENTS
from backend import create_backend
from config import (
    CONFIG_JSON,
    auto_index_if_empty,
    default_terminal_auto_approve,
    llm_backend,
    ollama_base_url,
    ollama_model,
)
from gui_attachments import (
    MAX_ATTACH_FILES,
    build_message_with_attachments,
    collect_project_files,
)
from knowledge_store import (
    PROJECT_ROOT,
    ensure_default_knowledge_documents,
    index_all_sources,
    init_knowledge_tables,
    knowledge_import_from_git,
    knowledge_precheck_for_send,
    list_sources,
)
from knowledge_watcher import start_knowledge_watchers

try:
    import pystray
except ImportError:
    pystray = None

POLL_MS = 120

# 대시보드 다크 팔레트
APP_BG = ("gray92", "#0d1117")
SIDEBAR_BG = ("gray90", "#161b22")
CARD_IDLE = ("gray88", "#21262d")
CARD_BUSY = ("#1a4a7a", "#1f6feb")
TOPBAR_BG = ("gray85", "#010409")
LOG_BG = ("gray95", "#0d1117")
ACCENT = "#58a6ff"
ONLINE = "#3fb950"
BUSY = "#58a6ff"


class AssistantApp:
    def __init__(self) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.backend = create_backend()
        ensure_default_knowledge_documents()
        self._approval_dialog_open = False
        self._tray_icon: Any = None
        self._agent_rows: Dict[str, Dict[str, Any]] = {}
        self._attach_paths: List[Path] = []
        self._attach_inner: Any = None
        self._drop_zone: Any = None
        self._kb_inner: Any = None
        self._kb_status: Any = None
        self._kb_indexing = False
        self._kb_pulse_after: Optional[str] = None
        self._auto_term_var = ctk.StringVar(
            value="on" if default_terminal_auto_approve() else "off"
        )
        self._file_observer: Any = None

        self.root.title("AI 비서 팀 · 1인 기업 모드 · 로컬 Knowledge")
        self.root.geometry("1200x860")
        self.root.minsize(960, 640)
        self.root.configure(fg_color=APP_BG)

        self._build_ui()
        self._restore_log_preview()
        self._log_append(
            f"[시스템] 로컬 DB(database.db) 연결됨 — 등록 에이전트 {len(AGENTS)}명 · "
            "첨부는 끌어놓기·「파일…」 · 코드 검색은 「지금 업데이트」 또는 첫 실행 자동 스캔."
        )
        self._setup_file_drop()
        self._refresh_attach_ui()

        self.backend.set_terminal_auto(self._auto_term_var.get() == "on")
        self.backend.start_worker()
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)
        self.entry.bind("<Return>", lambda _e: self._send_chat())

        if pystray is not None:
            self._ensure_tray()

        for aid in AGENTS:
            self._update_agent_ui(aid, self.backend.agent_status.get(aid, "대기중"))

        self._poll_loop()
        self.root.after(1500, self._maybe_auto_index_empty_project)

    def _maybe_auto_index_empty_project(self) -> None:
        """Knowledge 청크가 비어 있으면 프로젝트 파일을 로컬 DB로 한 번 가져옵니다."""
        if self._kb_indexing:
            return
        try:
            ensure_default_knowledge_documents()
            if not auto_index_if_empty():
                return
            from knowledge_store import count_knowledge_chunks, init_knowledge_tables

            init_knowledge_tables()
            if count_knowledge_chunks() > 0:
                return
            self._log_append(
                "[Knowledge] 로컬 인덱스가 비어 있어 이 폴더 소스코드를 자동 스캔합니다… "
                "(비활성: AUTO_INDEX_IF_EMPTY=0)"
            )
            self._kb_update_now()
        except Exception as exc:  # noqa: BLE001
            self._log_append(f"[Knowledge] 자동 인덱스 생략: {exc}")

    def _status_ui(self, raw: str) -> Tuple[str, str, Tuple[str, str]]:
        """(표시 문구, 글자색, 카드 배경) — 백엔드 대기중/실행중 → 온라인/작업중."""
        if raw == "실행중":
            return "● 작업중", BUSY, CARD_BUSY
        if raw == "대기중":
            return "● 온라인", ONLINE, CARD_IDLE
        return f"● {raw}", ACCENT, CARD_IDLE

    def _refresh_llm_subtitle(self) -> None:
        if getattr(self, "_enterprise_sub", None) is None:
            return
        if llm_backend() == "ollama":
            self._enterprise_sub.configure(
                text=(
                    f"1인 기업 모드 · 로컬 Ollama ({ollama_model()} @ {ollama_base_url()}) "
                    "· 인덱스·Git 권장"
                )
            )
        else:
            self._enterprise_sub.configure(
                text="1인 기업 모드 · Gemini API · 로컬 Knowledge로 근거 보강 · 데이터는 이 PC"
            )

    def _persist_llm_backend(self, mode: str) -> None:
        os.environ["LLM_BACKEND"] = mode
        data: Dict[str, Any] = {}
        if CONFIG_JSON.exists():
            try:
                raw = CONFIG_JSON.read_text(encoding="utf-8")
                data = json.loads(raw) if raw.strip() else {}
            except (json.JSONDecodeError, OSError):
                data = {}
        if not isinstance(data, dict):
            data = {}
        data["llm_backend"] = mode
        try:
            CONFIG_JSON.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def _on_llm_backend_change(self, choice: str) -> None:
        mode = "ollama" if "Ollama" in choice else "gemini"
        self._persist_llm_backend(mode)
        self._refresh_llm_subtitle()
        self._log_append(
            f"[시스템] 추론 백엔드 변경 → {'로컬 Ollama (API 비용 없음)' if mode == 'ollama' else 'Gemini API'} "
            "(다음 메시지부터 적용)"
        )

    def _kb_git_import_click(self) -> None:
        url = simpledialog.askstring(
            "Git 지식 가져오기",
            "공개 저장소 HTTPS URL:\n"
            "(예: https://github.com/octocat/Hello-World.git)\n\n"
            "복제 위치: knowledge/github_import\n이후 「지금 업데이트」로 인덱스하세요.",
            parent=self.root,
        )
        if not url or not str(url).strip():
            return
        ok, msg = knowledge_import_from_git(str(url).strip())
        if ok:
            messagebox.showinfo("Knowledge", msg)
            self._log_append(f"[Knowledge] {msg}")
        else:
            messagebox.showerror("Knowledge", msg)

    def _build_ui(self) -> None:
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(1, weight=1)

        topbar = ctk.CTkFrame(self.root, height=56, corner_radius=0, fg_color=TOPBAR_BG)
        topbar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=0, pady=0)
        topbar.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(topbar, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w", padx=16, pady=10)
        ctk.CTkLabel(
            title_box,
            text="AI 비서 팀",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=("gray10", "#f0f6fc"),
        ).pack(anchor="w")
        sub_text = (
            f"1인 기업 모드 · 로컬 Ollama ({ollama_model()}) · 인덱스·Git 동기화"
            if llm_backend() == "ollama"
            else "1인 기업 모드 · Gemini API · 로컬 Knowledge로 근거 보강 · 데이터는 이 PC"
        )
        self._enterprise_sub = ctk.CTkLabel(
            title_box,
            text=sub_text,
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "#8b949e"),
        )
        self._enterprise_sub.pack(anchor="w")

        top_right = ctk.CTkFrame(topbar, fg_color="transparent")
        top_right.grid(row=0, column=1, sticky="e", padx=16, pady=6)
        self._llm_var = ctk.StringVar(
            value="Ollama 로컬" if llm_backend() == "ollama" else "Gemini API"
        )
        ctk.CTkLabel(
            top_right,
            text="추론",
            font=ctk.CTkFont(size=12),
            text_color="#8b949e",
        ).pack(side="left", padx=(0, 4))
        ctk.CTkOptionMenu(
            top_right,
            values=["Gemini API", "Ollama 로컬"],
            variable=self._llm_var,
            command=self._on_llm_backend_change,
            width=138,
            height=30,
            fg_color="#21262d",
            button_color="#30363d",
            button_hover_color="#484f58",
        ).pack(side="left", padx=(0, 10))
        ctk.CTkSwitch(
            top_right,
            text="터미널 자동 (Auto)",
            variable=self._auto_term_var,
            onvalue="on",
            offvalue="off",
            command=self._on_toggle_auto_terminal,
            font=ctk.CTkFont(size=12),
            text_color=("#1a1a1a", "#c9d1d9"),
        ).pack(side="left", padx=(0, 12))
        ctk.CTkButton(
            top_right,
            text="앱 완전 종료",
            width=120,
            height=32,
            fg_color="#da3633",
            hover_color="#a40e26",
            command=self._quit_confirm,
        ).pack(side="left")

        left = ctk.CTkFrame(self.root, width=268, corner_radius=12, fg_color=SIDEBAR_BG)
        left.grid(row=1, column=0, sticky="nsew", padx=(12, 6), pady=(0, 12))
        left.grid_propagate(False)

        ctk.CTkLabel(
            left,
            text="에이전트 모니터",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=("gray15", "#f0f6fc"),
        ).pack(anchor="w", padx=14, pady=(14, 6))

        ctk.CTkLabel(
            left,
            text="상태: 온라인 · 작업중",
            font=ctk.CTkFont(size=11),
            text_color=("gray45", "#8b949e"),
        ).pack(anchor="w", padx=14, pady=(0, 8))

        scroll = ctk.CTkScrollableFrame(left, corner_radius=10, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=10, pady=(0, 12))

        for aid, prof in AGENTS.items():
            row = ctk.CTkFrame(scroll, corner_radius=10, fg_color=CARD_IDLE)
            row.pack(fill="x", pady=4)
            ctk.CTkLabel(
                row,
                text=prof.name_ko,
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color=("gray15", "#f0f6fc"),
                anchor="w",
            ).pack(anchor="w", padx=12, pady=(10, 2))
            st_lbl = ctk.CTkLabel(
                row,
                text="● 온라인",
                font=ctk.CTkFont(size=12),
                text_color=ONLINE,
                anchor="w",
            )
            st_lbl.pack(anchor="w", padx=12, pady=(0, 10))
            self._agent_rows[aid] = {"frame": row, "status": st_lbl}

        center = ctk.CTkFrame(self.root, corner_radius=12, fg_color=SIDEBAR_BG)
        center.grid(row=1, column=1, sticky="nsew", padx=(6, 12), pady=(0, 12))
        center.grid_columnconfigure(0, weight=1)

        r = 0
        if self.backend.client is None:
            warn = ctk.CTkLabel(
                center,
                text="GEMINI_API_KEY 없음 — .env 에 키를 넣고 다시 실행하세요.",
                text_color="#d29922",
                anchor="w",
            )
            warn.grid(row=r, column=0, sticky="ew", padx=14, pady=(12, 4))
            r += 1

        cap = ctk.CTkFrame(center, fg_color="transparent")
        cap.grid(row=r, column=0, sticky="ew", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            cap,
            text="실시간 협업 로그",
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color="#f0f6fc",
            anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            cap,
            text="  ·  토론 · 도구 · 파일/터미널 (승인 시)",
            font=ctk.CTkFont(size=12),
            text_color="#8b949e",
            anchor="w",
        ).pack(side="left")

        r += 1
        self.log = ctk.CTkTextbox(
            center,
            font=ctk.CTkFont(family="Consolas", size=12),
            corner_radius=10,
            wrap="word",
            fg_color=LOG_BG,
            border_width=1,
            border_color="#30363d",
        )
        self.log.grid(row=r, column=0, sticky="nsew", padx=14, pady=8)
        center.grid_rowconfigure(r, weight=1)

        r_kb = r + 1
        kb_outer = ctk.CTkFrame(center, fg_color="transparent")
        kb_outer.grid(row=r_kb, column=0, sticky="ew", padx=14, pady=(4, 6))

        kb_hdr = ctk.CTkFrame(kb_outer, fg_color="transparent")
        kb_hdr.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            kb_hdr,
            text="Knowledge Source",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color="#f0f6fc",
            anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            kb_hdr,
            text="  ·  이 앱 프로젝트 폴더(고정) — database.db / local_index.json",
            font=ctk.CTkFont(size=11),
            text_color="#8b949e",
            anchor="w",
        ).pack(side="left")

        kb_btns = ctk.CTkFrame(kb_outer, fg_color="transparent")
        kb_btns.pack(fill="x", pady=(0, 6))
        ctk.CTkButton(
            kb_btns,
            text="지금 업데이트",
            width=140,
            height=34,
            fg_color="#238636",
            hover_color="#2ea043",
            command=self._kb_update_now,
        ).pack(side="left", padx=3)
        ctk.CTkButton(
            kb_btns,
            text="Git 지식 가져오기",
            width=138,
            height=34,
            fg_color="#30363d",
            hover_color="#484f58",
            command=self._kb_git_import_click,
        ).pack(side="left", padx=3)
        ctk.CTkLabel(
            kb_btns,
            text="  로컬 스캔 · 추론은 상단 「추론」메뉴 (Gemini/Ollama)",
            font=ctk.CTkFont(size=11),
            text_color="#484f58",
            anchor="w",
        ).pack(side="left", padx=(12, 0))

        self._kb_status = ctk.CTkLabel(
            kb_outer,
            text="",
            font=ctk.CTkFont(size=11),
            text_color="#8b949e",
            anchor="w",
            justify="left",
        )
        self._kb_status.pack(anchor="w", pady=(0, 6))

        self._kb_progress = ctk.CTkProgressBar(
            kb_outer,
            height=10,
            corner_radius=4,
            fg_color="#21262d",
            progress_color="#238636",
        )
        self._kb_progress.pack(fill="x", pady=(0, 8))
        self._kb_progress.set(0)

        kb_scroll = ctk.CTkScrollableFrame(
            kb_outer,
            height=108,
            fg_color="#0d1117",
            corner_radius=8,
            border_width=1,
            border_color="#30363d",
        )
        kb_scroll.pack(fill="x")
        self._kb_inner = ctk.CTkFrame(kb_scroll, fg_color="transparent")
        self._kb_inner.pack(fill="x")

        r_attach = r_kb + 1
        attach_outer = ctk.CTkFrame(center, fg_color="transparent")
        attach_outer.grid(row=r_attach, column=0, sticky="ew", padx=14, pady=(0, 6))

        attach_hdr = ctk.CTkFrame(attach_outer, fg_color="transparent")
        attach_hdr.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            attach_hdr,
            text="파일 첨부",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#f0f6fc",
            anchor="w",
        ).pack(side="left")
        ctk.CTkButton(
            attach_hdr,
            text="파일…",
            width=72,
            height=28,
            command=self._pick_attach_files,
        ).pack(side="left", padx=(12, 6))
        ctk.CTkButton(
            attach_hdr,
            text="폴더…",
            width=72,
            height=28,
            command=self._pick_attach_folder,
        ).pack(side="left", padx=3)
        ctk.CTkButton(
            attach_hdr,
            text="첨부 비우기",
            width=92,
            height=28,
            fg_color=("gray70", "#30363d"),
            hover_color=("gray60", "#484f58"),
            command=self._clear_attachments,
        ).pack(side="left", padx=3)

        ctk.CTkLabel(
            attach_outer,
            text="전송하면 파일 내용이 메시지 본문에 붙고, 아래 목록만 비웁니다 · 로그에 파일명이 남습니다.",
            font=ctk.CTkFont(size=11),
            text_color="#8b949e",
            anchor="w",
            wraplength=560,
            justify="left",
        ).pack(anchor="w", padx=2, pady=(0, 4))

        self._drop_zone = ctk.CTkFrame(
            attach_outer,
            height=78,
            corner_radius=10,
            fg_color="#161b22",
            border_width=2,
            border_color="#30363d",
        )
        self._drop_zone.pack(fill="x", pady=(0, 6))
        self._drop_zone.pack_propagate(False)

        self._tk_drop_target = tk.Frame(self._drop_zone, bg="#161b22", highlightthickness=0)
        self._tk_drop_target.place(relx=0, rely=0, relwidth=1, relheight=1)

        self._dnd_hint = tk.Label(
            self._tk_drop_target,
            text="파일·폴더를 여기로 끌어다 놓으세요 · 폴더면 프로젝트 파일이 자동으로 모입니다",
            fg="#8b949e",
            bg="#161b22",
            font=("Segoe UI", 11),
        )
        self._dnd_hint.place(relx=0.5, rely=0.5, anchor="center")

        self._attach_scroll = ctk.CTkScrollableFrame(
            attach_outer,
            height=76,
            fg_color="#0d1117",
            corner_radius=8,
            border_width=1,
            border_color="#30363d",
        )
        self._attach_scroll.pack(fill="x")
        self._attach_inner = ctk.CTkFrame(self._attach_scroll, fg_color="transparent")
        self._attach_inner.pack(fill="x")

        r_cmd = r_attach + 1
        bottom = ctk.CTkFrame(center, fg_color="transparent")
        bottom.grid(row=r_cmd, column=0, sticky="ew", padx=14, pady=(0, 10))

        ctk.CTkLabel(
            bottom,
            text="팀 명령",
            width=72,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#f0f6fc",
            anchor="w",
        ).pack(side="left", padx=(0, 10))

        self.entry = ctk.CTkEntry(
            bottom,
            placeholder_text="지시 입력 · 파일 첨부 후 전송 (예: 이전 프로젝트 이어서 반영해줘)",
            height=40,
            font=ctk.CTkFont(size=14),
            border_width=1,
            border_color="#30363d",
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 10))

        ctk.CTkButton(bottom, text="전송", width=96, height=40, command=self._send_chat).pack(
            side="left", padx=3
        )
        ctk.CTkButton(
            bottom,
            text="미션",
            width=80,
            height=40,
            fg_color="#238636",
            hover_color="#2ea043",
            command=self._send_mission,
        ).pack(side="left", padx=3)

        r_term = r_cmd + 1
        term_outer = ctk.CTkFrame(center, fg_color="transparent")
        term_outer.grid(row=r_term, column=0, sticky="ew", padx=14, pady=(0, 8))
        ctk.CTkLabel(
            term_outer,
            text="실시간 터미널·실행 출력",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#f0f6fc",
            anchor="w",
        ).pack(anchor="w", pady=(0, 4))
        self.term_console = ctk.CTkTextbox(
            term_outer,
            height=130,
            font=ctk.CTkFont(family="Consolas", size=11),
            fg_color="#010409",
            border_width=1,
            border_color="#30363d",
            wrap="word",
        )
        self.term_console.pack(fill="x")

        hint = ctk.CTkLabel(
            center,
            text="기록: history.json · database.db · automation_log · local_index.json  ·  닫기(X)→트레이",
            font=ctk.CTkFont(size=11),
            text_color="#8b949e",
            anchor="w",
        )
        hint.grid(row=r_term + 1, column=0, sticky="w", padx=14, pady=(0, 10))

        self._kb_refresh_list()
        self._start_watch_if_possible()

    def _start_watch_if_possible(self) -> None:
        if self._file_observer is not None:
            try:
                self._file_observer.stop()
                self._file_observer.join(timeout=3.0)
            except Exception:
                pass
            self._file_observer = None

        def prog(msg: str) -> None:
            self.root.after(0, lambda m=msg: self._log_append(m))

        self._file_observer = start_knowledge_watchers(progress_cb=prog)

    def _kb_refresh_list(self) -> None:
        if self._kb_inner is None:
            return
        for w in self._kb_inner.winfo_children():
            w.destroy()
        init_knowledge_tables()
        rows = list_sources()
        path_disp = str(PROJECT_ROOT.resolve())
        if len(path_disp) > 124:
            path_disp = path_disp[:121] + "…"

        if not rows:
            if self._kb_status:
                self._kb_status.configure(
                    text="아직 인덱스 없음 — 「지금 업데이트」로 이 폴더 파일을 스캔합니다."
                )
            ctk.CTkLabel(
                self._kb_inner,
                text=f"고정 루트: {path_disp}",
                font=ctk.CTkFont(size=11),
                text_color="#8b949e",
                anchor="w",
            ).pack(anchor="w", padx=10, pady=(8, 8))
            return

        _sid, _path, last_ix, stats = rows[0]
        meta_parts: List[str] = []
        if last_ix:
            meta_parts.append(f"마지막 인덱스 {last_ix[:19].replace('T', ' ')}")
        if stats:
            try:
                d = json.loads(stats)
                meta_parts.append(
                    f"파일 {d.get('files', '?')}개 · 청크 {d.get('chunks', '?')}개"
                )
            except (json.JSONDecodeError, TypeError):
                pass
        meta = " · ".join(meta_parts) if meta_parts else "상세 없음"

        if self._kb_status:
            self._kb_status.configure(
                text=f"로컬 DB 갱신: 「지금 업데이트」 — {meta}"
            )
        ctk.CTkLabel(
            self._kb_inner,
            text=f"경로: {path_disp}",
            font=ctk.CTkFont(size=11),
            text_color="#c9d1d9",
            anchor="w",
        ).pack(anchor="w", padx=10, pady=(8, 4))
        ctk.CTkLabel(
            self._kb_inner,
            text=meta,
            font=ctk.CTkFont(size=11),
            text_color="#8b949e",
            anchor="w",
        ).pack(anchor="w", padx=10, pady=(0, 8))

    def _kb_update_now(self) -> None:
        if self._kb_indexing:
            messagebox.showinfo("Knowledge", "이미 인덱싱 중입니다.")
            return
        init_knowledge_tables()
        rows = list_sources()
        if not rows:
            messagebox.showwarning(
                "Knowledge",
                "인덱스 소스를 준비하지 못했습니다. 이 폴더의 database.db 권한을 확인하세요.",
            )
            return

        self._kb_indexing = True
        if self._kb_status:
            self._kb_status.configure(text="인덱싱 중… (진행 막대 · 로그 참고)")
        self._kb_pulse_start()

        def worker() -> None:
            # 파일마다 로그하면 Tk after 큐가 폭증해 메인 스레드가 멈춤(응답 없음).
            _prog_ts = [0.0]

            def prog(msg: str) -> None:
                urgent = msg.startswith(("[완료]", "[시작]", "[건너뜀]"))
                now = time.monotonic()
                if (
                    not urgent
                    and now - _prog_ts[0] < 0.2
                    and "[Knowledge 오류]" not in msg
                ):
                    return
                if not urgent:
                    _prog_ts[0] = now
                self.root.after(0, lambda m=msg: self._log_append(m))

            try:
                stats = index_all_sources(progress_cb=prog)
                summary = (
                    f"[Knowledge] 인덱스 완료 — 소스 {stats['sources']}개, "
                    f"파일 {stats['files']}개, 청크 {stats['chunks']}개"
                )

                def done() -> None:
                    self._kb_indexing = False
                    self._kb_pulse_stop()
                    self._kb_progress.set(1.0)
                    self._kb_refresh_list()
                    self._start_watch_if_possible()
                    if self._kb_status:
                        self._kb_status.configure(text=summary.replace("[Knowledge] ", ""))
                    self._log_append(summary)
                    self.root.after(
                        450,
                        lambda: self._kb_progress.set(0.0) if self._kb_progress else None,
                    )

                self.root.after(0, done)
            except Exception as exc:  # noqa: BLE001

                def err() -> None:
                    self._kb_indexing = False
                    self._kb_pulse_stop()
                    self._kb_progress.set(0.0)
                    if self._kb_status:
                        self._kb_status.configure(text=f"인덱스 오류: {exc}")
                    self._log_append(f"[Knowledge 오류] {exc}")

                self.root.after(0, err)

        threading.Thread(target=worker, daemon=True).start()

    def _kb_pulse_start(self) -> None:
        self._kb_pulse_stop()

        def tick(phase: float) -> None:
            if not self._kb_indexing:
                return
            v = 0.08 + 0.84 * (0.5 + 0.5 * math.sin(phase))
            self._kb_progress.set(v)
            self._kb_pulse_after = self.root.after(
                100, lambda p=phase + 0.45: tick(p)
            )

        tick(0.0)

    def _kb_pulse_stop(self) -> None:
        if self._kb_pulse_after is not None:
            try:
                self.root.after_cancel(self._kb_pulse_after)
            except Exception:
                pass
            self._kb_pulse_after = None

    def _terminal_append(self, line: str) -> None:
        tc = getattr(self, "term_console", None)
        if tc is None:
            return
        tc.configure(state="normal")
        tc.insert("end", line + "\n")
        tc.see("end")
        tc.configure(state="disabled")

    def _on_toggle_auto_terminal(self) -> None:
        self.backend.set_terminal_auto(self._auto_term_var.get() == "on")

    def _log_append(self, line: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _restore_log_preview(self) -> None:
        msgs = self.backend.memory.as_plain_messages()
        if not msgs:
            self._log_append("[시스템] 저장된 대화가 없습니다. 아래에 명령을 입력하세요.")
            return
        self._log_append("──── 저장된 기록 불러옴 (history / DB) ────")
        for m in msgs[-100:]:
            if m.role == "user":
                self._log_append(f"[사용자] {m.content}")
            else:
                tag = m.agent_id or "assistant"
                self._log_append(f"[{tag}] {m.content}")
        self._log_append("──── 여기부터 현재 세션 ────")

    def _setup_file_drop(self) -> None:
        try:
            from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore[import-untyped]
        except ImportError:
            self._dnd_hint.configure(
                text="「파일 선택…」으로 첨부 · 드래그 앤 드롭은 pip install tkinterdnd2"
            )
            return
        try:
            TkinterDnD._require(self.root)
            self._tk_drop_target.drop_target_register(DND_FILES)
            self._tk_drop_target.dnd_bind("<<Drop>>", self._on_file_drop)
            self._dnd_hint.configure(
                text="파일·폴더를 끌어다 놓으세요 · 폴더는 프로젝트 파일이 자동 수집됩니다"
            )
        except Exception:
            self._dnd_hint.configure(
                text="드래그 초기화 실패 → 「파일 선택…」으로 첨부하세요."
            )

    def _on_file_drop(self, event: Any) -> None:
        try:
            paths = list(self.root.tk.splitlist(event.data))
        except tk.TclError:
            return

        # 드롭 핸들러는 메인 스레드에서 UI 갱신하도록 넘김 (일부 환경에서 멈춤 방지)
        def apply() -> None:
            self._add_paths_from_strings(paths)

        try:
            self.root.after(0, apply)
        except tk.TclError:
            apply()

    def _pick_attach_files(self) -> None:
        paths = filedialog.askopenfilenames(title="첨부할 파일 선택")
        if paths:
            self._add_paths_from_strings(list(paths))

    def _pick_attach_folder(self) -> None:
        path = filedialog.askdirectory(title="프로젝트·폴더 선택 (하위 파일이 첨부 목록에 모입니다)")
        if path:
            self._ingest_project_folder(Path(path))

    def _clear_attachments(self) -> None:
        self._attach_paths.clear()
        self._refresh_attach_ui()

    def _remove_attachment(self, path: Path) -> None:
        try:
            self._attach_paths.remove(path)
        except ValueError:
            return
        self._refresh_attach_ui()

    def _add_paths_from_strings(self, paths: List[str]) -> None:
        for raw in paths:
            s = raw.strip().strip('"')
            # Windows tkinterdnd2 단일 경로: "{C:\...\file.txt}"
            if s.startswith("{") and s.endswith("}"):
                s = s[1:-1]
            if not s:
                continue
            self._add_path(Path(s))

    def _ingest_project_folder(self, folder: Path) -> None:
        try:
            folder = folder.expanduser().resolve()
        except OSError:
            messagebox.showwarning("첨부", "폴더 경로를 사용할 수 없습니다.")
            return
        if not folder.is_dir():
            return
        remaining = MAX_ATTACH_FILES - len(self._attach_paths)
        if remaining <= 0:
            messagebox.showwarning(
                "첨부",
                f"첨부는 최대 {MAX_ATTACH_FILES}개까지입니다. 비운 뒤 다시 시도하세요.",
            )
            return
        files = collect_project_files(folder, max_files=remaining)
        if not files:
            messagebox.showinfo(
                "첨부",
                "포함할 파일이 없습니다.\n"
                "(확장자 제외·숨김 폴더 제외·이미 목록이 찼을 수 있습니다)",
            )
            return
        existing = {p.resolve() for p in self._attach_paths}
        added = 0
        for p in files:
            if len(self._attach_paths) >= MAX_ATTACH_FILES:
                break
            r = p.resolve()
            if r in existing:
                continue
            self._attach_paths.append(p)
            existing.add(r)
            added += 1
        self._refresh_attach_ui()
        if added == 0 and files:
            messagebox.showinfo(
                "첨부",
                "폴더 안 파일이 모두 이미 첨부 목록에 있거나 생략되었습니다.",
            )

    def _add_path(self, path: Path) -> None:
        try:
            path = path.expanduser().resolve()
        except OSError:
            messagebox.showwarning("첨부", f"경로를 사용할 수 없습니다:\n{path}")
            return
        if path.is_dir():
            self._ingest_project_folder(path)
            return
        if not path.is_file():
            messagebox.showinfo("첨부", "파일 또는 폴더만 추가할 수 있습니다.")
            return
        resolved = [x.resolve() for x in self._attach_paths]
        if path in resolved:
            return
        if len(self._attach_paths) >= MAX_ATTACH_FILES:
            messagebox.showwarning("첨부", f"첨부는 최대 {MAX_ATTACH_FILES}개까지입니다.")
            return
        self._attach_paths.append(path)
        self._refresh_attach_ui()

    def _refresh_attach_ui(self) -> None:
        if self._attach_inner is None:
            return
        for w in self._attach_inner.winfo_children():
            w.destroy()
        if not self._attach_paths:
            ctk.CTkLabel(
                self._attach_inner,
                text="(첨부 없음)",
                font=ctk.CTkFont(size=11),
                text_color="#484f58",
            ).pack(anchor="w", padx=10, pady=8)
            return
        for p in self._attach_paths:
            row = ctk.CTkFrame(self._attach_inner, fg_color="#21262d", corner_radius=8)
            row.pack(fill="x", padx=4, pady=3)
            disp = p.name if len(p.name) <= 52 else p.name[:49] + "…"
            ctk.CTkLabel(
                row,
                text=disp,
                font=ctk.CTkFont(size=12),
                anchor="w",
            ).pack(side="left", fill="x", expand=True, padx=(10, 6), pady=6)
            ctk.CTkButton(
                row,
                text="✕",
                width=34,
                height=26,
                fg_color="#30363d",
                hover_color="#484f58",
                command=lambda path=p: self._remove_attachment(path),
            ).pack(side="right", padx=10, pady=4)

    def _update_agent_ui(self, agent_id: str, status: str) -> None:
        row = self._agent_rows.get(agent_id)
        if not row:
            return
        label, color, bg = self._status_ui(status)
        row["status"].configure(text=label, text_color=color)
        row["frame"].configure(fg_color=bg)

    def _log_send_with_attachments(self, paths: List[Path], label: str) -> None:
        if not paths:
            return
        n = len(paths)
        names = [p.name for p in paths[:4]]
        extra = f" 외 {n - 4}건" if n > 4 else ""
        self._log_append(
            f"[시스템] {label} 전송 — 첨부 {n}건이 메시지 본문에 포함되었습니다: "
            f"{', '.join(names)}{extra}"
        )

    def _maybe_warn_local_kb_before_send(self, payload: str) -> bool:
        """
        로컬 발췌가 없으면 API 위주임을 알립니다.
        False 이면 전송 취소(입력·첨부 유지).
        """
        ensure_default_knowledge_documents()
        level, msg = knowledge_precheck_for_send(payload)
        if not level:
            return True
        if level == "warning":
            return bool(
                messagebox.askokcancel(
                    "로컬 Knowledge",
                    msg + "\n\n「확인」은 전송 · 「취소」는 입력 유지",
                )
            )
        messagebox.showinfo("로컬 Knowledge", msg)
        return True

    def _send_chat(self) -> None:
        text = self.entry.get().strip()
        paths = list(self._attach_paths)
        if not text and not paths:
            return
        payload = build_message_with_attachments(text, paths)
        if not self._maybe_warn_local_kb_before_send(payload):
            return
        self._log_send_with_attachments(paths, "채팅")
        self.entry.delete(0, "end")
        self._clear_attachments()
        self.backend.submit_user_text(payload, forced_agent=None)

    def _send_mission(self) -> None:
        text = self.entry.get().strip()
        paths = list(self._attach_paths)
        if not text and not paths:
            return
        payload = build_message_with_attachments(text, paths)
        if not self._maybe_warn_local_kb_before_send(payload):
            return
        self._log_send_with_attachments(paths, "미션")
        self.entry.delete(0, "end")
        self._clear_attachments()
        self.backend.submit_mission(payload)

    def _poll_loop(self) -> None:
        try:
            for kind, payload in self.backend.poll_events():
                if kind == "log":
                    self._log_append(str(payload))
                elif kind == "terminal":
                    self._terminal_append(str(payload))
                elif kind == "status" and isinstance(payload, dict):
                    aid = str(payload.get("agent_id", ""))
                    st = str(payload.get("status", ""))
                    self._update_agent_ui(aid, st)

            cmd = self.backend.approval.pending_command
            if cmd is not None and not self._approval_dialog_open:
                self._open_approval_modal(str(cmd))
        finally:
            self.root.after(POLL_MS, self._poll_loop)

    def _open_approval_modal(self, command: str) -> None:
        self._approval_dialog_open = True
        if self.root.state() == "withdrawn" or not self._main_window_visible():
            self.root.deiconify()
            self.root.lift()

        top = ctk.CTkToplevel(self.root)
        top.title("보안 승인")
        top.geometry("580x300")
        top.resizable(True, True)
        top.configure(fg_color=("#f6f8fa", "#161b22"))
        top.transient(self.root)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text="시스템 작업 승인",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color="#f0f6fc",
        ).pack(anchor="w", padx=20, pady=(18, 6))
        ctk.CTkLabel(
            top,
            text="에이전트가 설치·파일·터미널 등을 건드리려 합니다.",
            font=ctk.CTkFont(size=13),
            text_color="#8b949e",
        ).pack(anchor="w", padx=20, pady=(0, 8))

        box = ctk.CTkTextbox(
            top,
            height=130,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color=LOG_BG,
            border_color="#30363d",
            border_width=1,
        )
        box.pack(fill="both", expand=True, padx=20, pady=8)
        box.insert("1.0", command)
        box.configure(state="disabled")

        btn_row = ctk.CTkFrame(top, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(0, 18))

        def finish(approved: bool) -> None:
            self.backend.approve_pending(approved)
            self._approval_dialog_open = False
            try:
                top.grab_release()
            except Exception:
                pass
            top.destroy()

        ctk.CTkButton(
            btn_row,
            text="승인",
            width=140,
            height=36,
            fg_color="#238636",
            hover_color="#2ea043",
            command=lambda: finish(True),
        ).pack(side="right", padx=6)
        ctk.CTkButton(
            btn_row,
            text="거절",
            width=140,
            height=36,
            fg_color=("gray70", "#30363d"),
            hover_color=("gray60", "#484f58"),
            command=lambda: finish(False),
        ).pack(side="right", padx=6)

        top.protocol("WM_DELETE_WINDOW", lambda: finish(False))

    def _main_window_visible(self) -> bool:
        try:
            return int(self.root.winfo_viewable()) == 1
        except Exception:
            return True

    def _ensure_tray(self) -> None:
        if pystray is None or self._tray_icon is not None:
            return
        image = Image.new("RGB", (64, 64), (13, 17, 23))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(31, 111, 235))

        def show(_icon: Any = None, _item: Any = None) -> None:
            self.root.after(0, self._show_main_window)

        def quit_app(_icon: Any = None, _item: Any = None) -> None:
            self.root.after(0, self._quit_confirm_tray)

        menu = pystray.Menu(
            pystray.MenuItem("창 열기", show),
            pystray.MenuItem("완전 종료", quit_app),
        )
        self._tray_icon = pystray.Icon(
            "local_ai_desktop",
            image,
            "AI 비서 팀 (로컬)",
            menu,
        )

        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _show_main_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_window_close(self) -> None:
        """X 버튼: 종료하지 않고 트레이 또는 작업 표시줄로 최소화."""
        if pystray is not None:
            self._ensure_tray()
            self.root.withdraw()
            return
        self.root.iconify()

    def _quit_confirm(self) -> None:
        if messagebox.askyesno(
            "종료",
            "워커를 중지하고 앱을 완전히 종료할까요?\n"
            "(미저장 작업은 큐에 남아 있을 수 있습니다.)",
        ):
            self._quit_app()

    def _quit_confirm_tray(self) -> None:
        self.root.after(0, self._quit_confirm)

    def _quit_app(self) -> None:
        if self._file_observer is not None:
            try:
                self._file_observer.stop()
                self._file_observer.join(timeout=4.0)
            except Exception:
                pass
            self._file_observer = None
        self.backend.stop_worker(timeout=12.0)
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.root.quit()
        self.root.destroy()


def main() -> None:
    app = AssistantApp()
    app.root.mainloop()


if __name__ == "__main__":
    main()
