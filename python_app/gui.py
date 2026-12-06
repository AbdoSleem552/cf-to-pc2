"""Single-window multi-page desktop workspace backed by `python_app.ui`."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import tkinter as tk
from collections.abc import Callable, Coroutine
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Literal

from .ai_agent import (
    chat_with_ai_about_problem,
    detect_problem_type_with_ai,
    extract_pdf_statement_with_ai,
    generate_communication_suite_with_ai,
    generate_custom_checker_suite_with_ai,
    generate_interactive_suite_with_ai,
    generate_output_only_suite_with_ai,
    generate_standard_tests_with_ai,
    make_checker_setup_pipeline_step,
    make_comm_setup_pipeline_step,
    make_detect_type_pipeline_step,
    make_generate_tests_pipeline_step,
    make_interactive_setup_pipeline_step,
    make_output_only_setup_pipeline_step,
    make_pdf_extract_pipeline_step,
    update_generator_with_ai,
)
from .cf_parser import DetectedContest, DetectedProblem, ParsedTarget
from .config import (
    BUNDLE_ROOT,
    CONFIG_PATH,
    PIPELINE_NODE_CONFIG_FIELDS,
    REPO_ROOT,
    load_config,
    resolve_active_model_profile,
    save_config,
)
from .dumper import (
    DEFAULT_STEPS,
    DumpOptions,
    PipelineStep,
    ProblemFlowState,
    SkipStep,
    StepRecord,
    resolve_active_branch,
    save_problem_step_cache,
)
from .models import ExtensionNotConnectedError
from .output_verifier import (
    BUCKET_CHECK_SPECS,
    check_solutions_in_pc2_for_problem,
    format_bucket_check_detail,
    make_check_bucket_pipeline_step,
    make_checker_test_ac_pipeline_step,
    make_checker_test_wrong_pipeline_step,
    make_comm_test_ac_pipeline_step,
    make_comm_test_wrong_pipeline_step,
    make_finish_pipeline_step,
    make_interactive_test_ac_pipeline_step,
    make_interactive_test_wrong_pipeline_step,
    make_output_only_test_ac_pipeline_step,
    make_output_only_test_wrong_pipeline_step,
    make_run_ac_pc2_pipeline_step,
    make_verify_outputs_pipeline_step,
    run_ac_solutions_in_pc2_for_problem,
    test_communication_ac_for_problem,
    test_communication_wrong_for_problem,
    test_custom_checker_ac_for_problem,
    test_custom_checker_wrong_for_problem,
    test_interactive_ac_for_problem,
    test_interactive_wrong_for_problem,
    test_output_only_ac_for_problem,
    test_output_only_wrong_for_problem,
    verify_ac_outputs_for_problem,
)
from .pipeline import is_step_valid_for_branch
from .problem_db import ProblemDatabase, ProblemDBEntry
from .solutions_dumper import (
    SolutionDumpConfig,
    SolutionFetcher,
    make_dump_solutions_pipeline_step,
)
from .ui import (
    PALETTE,
    STATUS_COLORS,
    AgentChatPanel,
    BridgeRuntime,
    ClaudeChatPanel,
    ModelsPage,
    PipelineGraphCanvas,
    ProblemDBPage,
    ProblemDetailWindow,
    ProblemWorkspacePanel,
    SettingsPage,
    enable_windows_polish,
    make_button,
    open_local_path,
    setup_ttk_styles,
)
from .ui.runtime import TaskCancelledError

_BridgeRuntime = BridgeRuntime

__all__ = [
    "PALETTE",
    "STATUS_COLORS",
    "AgentChatPanel",
    "BridgeRuntime",
    "ClaudeChatPanel",
    "CodeforcesDumperApp",
    "ModelsPage",
    "PipelineGraphCanvas",
    "ProblemDBPage",
    "ProblemDetailWindow",
    "ProblemWorkspacePanel",
    "launch_gui",
]


class CodeforcesDumperApp:
    """Single-window multi-page Codeforces & PC^2 studio with live workflow graph and interactive Agent Chat."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        default_output_dir: Path | None = None,
        config_path: Path | None = None,
    ) -> None:
        if os.name == "nt":
            with contextlib.suppress(Exception):
                import ctypes

                windll = getattr(ctypes, "windll", None)
                if windll is not None:
                    windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                        "cf_to_pc2.studio.app"
                    )
        self.root = tk.Tk()
        enable_windows_polish(self.root)
        self.root.title("CF → PC^2 Studio")
        self._app_icon_img: tk.PhotoImage | None = None
        ico_path = BUNDLE_ROOT / "assets" / "app_icon.ico"
        png_path = BUNDLE_ROOT / "assets" / "app_icon.png"
        if os.name == "nt" and ico_path.is_file():
            with contextlib.suppress(tk.TclError, OSError):
                self.root.iconbitmap(default=str(ico_path))
                self.root.iconbitmap(str(ico_path))
        elif png_path.is_file():
            with contextlib.suppress(tk.TclError, OSError):
                self._app_icon_img = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, self._app_icon_img)
        self.root.geometry("1440x900")
        try:
            self.root.state("zoomed")
        except tk.TclError:
            pass
        self.root.minsize(960, 620)
        self.root.configure(bg=PALETTE["bg"])

        self.runtime = BridgeRuntime(host=host, port=port)
        self.runtime.start()

        self.config_path: Path = config_path or CONFIG_PATH
        cfg = load_config(self.config_path)
        cfg_out = Path(cfg.output_dir)
        if not cfg_out.is_absolute():
            cfg_out = REPO_ROOT / cfg_out
        self.default_output = default_output_dir or cfg_out
        db_out = Path(cfg.problem_db_dir or "problems_db")
        if not db_out.is_absolute():
            base_for_db = self.config_path.parent if config_path is not None else REPO_ROOT
            db_out = base_for_db / db_out
        self.problem_db = ProblemDatabase(db_out)
        self._initial_output_str = str(self.default_output)
        self._output_dir_modified = False
        initial_profile = resolve_active_model_profile(config_path=self.config_path)
        self.active_model_profile: str = initial_profile.id
        self.active_model: str = initial_profile.model_id
        self.active_backend: str = initial_profile.backend
        self.current_contest: DetectedContest | None = None
        self.selected_indices: set[str] = set()
        self.active_problem_index: str | None = None
        self.problem_flows: dict[str, ProblemFlowState] = {}
        self.detail_windows: dict[str, ProblemWorkspacePanel | ProblemDetailWindow] = {}
        self._popout_windows: dict[str, ProblemDetailWindow] = {}
        self.last_dump_dir: Path | None = None
        self._busy = False
        self._chat_busy = False
        self._is_fullscreen = False
        self._sidebar_visible = True
        self._attachments_visible = False
        self.current_page: Literal[
            "contest", "db", "workflow", "docs", "chat", "models", "settings"
        ] = "contest"
        self.nav_buttons: dict[str, tk.Button] = {}
        self.sidebar_prob_buttons: dict[str, tk.Button] = {}
        self._last_connected_state: bool | None = None

        self.max_repair_cycles: int = cfg.max_repair_cycles
        self.dump_options = DumpOptions(
            save_html=cfg.save_html,
            save_markdown=cfg.save_markdown,
            save_samples=cfg.save_samples,
            download_attachments=cfg.download_attachments,
            download_images=cfg.download_images,
            use_cache=cfg.use_cache,
            max_repair_cycles=self.max_repair_cycles,
        )
        self.enable_ai_detect_type: bool = cfg.enable_ai_detect_type
        self.enable_pdf_extract: bool = cfg.enable_pdf_extract
        self.enable_ai_generate_tests: bool = cfg.enable_ai_generate_tests
        self.enable_dump_solutions: bool = cfg.enable_dump_solutions
        self.enable_run_ac_pc2: bool = cfg.enable_run_ac_pc2
        self.enable_verify_outputs: bool = cfg.enable_verify_outputs
        self.enable_check_wa: bool = cfg.enable_check_wa
        self.enable_check_tle: bool = cfg.enable_check_tle
        self.enable_check_re: bool = cfg.enable_check_re
        self.enable_custom_checker_pipeline: bool = cfg.enable_custom_checker_pipeline
        self.enable_interactive_pipeline: bool = cfg.enable_interactive_pipeline
        self.enable_communication_pipeline: bool = cfg.enable_communication_pipeline
        self.enable_output_only_pipeline: bool = cfg.enable_output_only_pipeline
        self.pc2_dir_override: str = cfg.pc2_dir
        self.max_ac_for_verify: int = cfg.max_ac_for_verify
        langs = [tok.strip() for tok in cfg.solution_languages.split(",") if tok.strip()]
        self.solution_config = SolutionDumpConfig(
            ac_count=cfg.solutions_ac_count,
            wa_count=cfg.solutions_wa_count,
            tle_count=cfg.solutions_tle_count,
            re_count=cfg.solutions_re_count,
            languages=langs or None,
        )
        self.solution_fetcher = SolutionFetcher(self.runtime.server)
        setup_ttk_styles(self.root)
        self._build_ui()
        self.root.bind("<F11>", lambda _e: self._toggle_fullscreen())
        self.root.bind("<Escape>", lambda _e: self._exit_fullscreen())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_connection_status()

    def _build_ui(self) -> None:
        # Slim Top Bar
        topbar = tk.Frame(self.root, bg=PALETTE["sidebar"], padx=14, pady=7)
        topbar.pack(fill="x")

        brand = tk.Frame(topbar, bg=PALETTE["sidebar"])
        brand.pack(side="left")

        self.sidebar_btn = make_button(
            brand,
            "☰",
            self._toggle_sidebar,
            padx=8,
            pady=3,
            font=("Segoe UI", 9, "bold"),
        )
        self.sidebar_btn.pack(side="left", padx=(0, 8))

        tk.Label(
            brand,
            text="✦ CF → PC² Studio",
            bg=PALETTE["sidebar"],
            fg=PALETTE["text"],
            font=("Segoe UI", 11, "bold"),
        ).pack(side="left", padx=(0, 10))

        self.conn_pill = tk.Label(
            brand,
            text="● Waiting...",
            bg=PALETTE["surface"],
            fg=PALETTE["warn"],
            padx=9,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        )
        self.conn_pill.pack(side="left", padx=(0, 10))

        self.page_crumb_lbl = tk.Label(
            brand,
            text="Contest & Problems",
            bg=PALETTE["sidebar"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
        )
        self.page_crumb_lbl.pack(side="left", padx=(4, 0))

        right_actions = tk.Frame(topbar, bg=PALETTE["sidebar"])
        right_actions.pack(side="right")

        make_button(
            right_actions,
            "◈ Models",
            lambda: self.show_page("models"),
            padx=9,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        make_button(
            right_actions,
            "⚙ Settings",
            self._open_options_dialog,
            padx=9,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        self.fullscreen_btn = make_button(
            right_actions,
            "⛶ Fullscreen",
            self._toggle_fullscreen,
            padx=9,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        )
        self.fullscreen_btn.pack(side="left")

        tk.Frame(self.root, bg=PALETTE["border"], height=1).pack(fill="x")

        # Main Single-Window Layout: Slim Navigation Sidebar + Active Page Stage
        self.main_paned = tk.PanedWindow(
            self.root,
            orient="horizontal",
            bg=PALETTE["border"],
            sashwidth=1,
            sashrelief="flat",
            bd=0,
            showhandle=False,
        )
        self.main_paned.pack(fill="both", expand=True)

        # Left Navigation Rail
        self.sidebar_frame = tk.Frame(self.main_paned, bg=PALETTE["sidebar"])

        nav_hdr = tk.Frame(self.sidebar_frame, bg=PALETTE["sidebar"], padx=12, pady=12)
        nav_hdr.pack(fill="x")
        tk.Label(
            nav_hdr,
            text="PAGES",
            bg=PALETTE["sidebar"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        def _make_nav_cmd(
            page_id: Literal["contest", "db", "workflow", "docs", "chat", "models", "settings"],
        ) -> Callable[[], None]:
            return lambda: self.show_page(page_id)

        nav_items: tuple[
            tuple[Literal["contest", "db", "workflow", "docs", "chat", "models", "settings"], str],
            ...,
        ] = (
            ("contest", "Contest & Problems"),
            ("db", "Problem DB & Contest"),
            ("workflow", "Workflow Graph"),
            ("docs", "Statement & Files"),
            ("chat", "Agent Chat"),
            ("models", "Models"),
            ("settings", "Settings"),
        )
        for p_id, p_title in nav_items:
            nbtn = tk.Button(
                nav_hdr,
                text=p_title,
                command=_make_nav_cmd(p_id),
                relief="flat",
                bd=0,
                padx=10,
                pady=7,
                anchor="w",
                cursor="hand2",
                font=("Segoe UI", 9),
            )
            nbtn.pack(fill="x", pady=2)
            self.nav_buttons[p_id] = nbtn

        tk.Frame(self.sidebar_frame, bg=PALETTE["border"], height=1).pack(
            fill="x", padx=12, pady=(4, 8)
        )

        # Sidebar Contest & Quick Problem Switcher
        contest_meta = tk.Frame(self.sidebar_frame, bg=PALETTE["sidebar"], padx=12)
        contest_meta.pack(fill="x")

        title_row = tk.Frame(contest_meta, bg=PALETTE["sidebar"])
        title_row.pack(fill="x", pady=(0, 4))

        self.kind_badge = tk.Label(
            title_row,
            text="READY",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=6,
            pady=2,
            font=("Segoe UI", 7, "bold"),
        )
        self.kind_badge.pack(side="left", padx=(0, 6))

        self.contest_title_label = tk.Label(
            title_row,
            text="No contest detected",
            bg=PALETTE["sidebar"],
            fg=PALETTE["text"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.contest_title_label.pack(side="left", fill="x", expand=True)

        tk.Label(
            contest_meta,
            text="PROBLEMS",
            bg=PALETTE["sidebar"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(8, 4))

        self.sidebar_problems_wrap = tk.Frame(self.sidebar_frame, bg=PALETTE["sidebar"], padx=12)
        self.sidebar_problems_wrap.pack(fill="both", expand=True)
        tk.Label(
            self.sidebar_problems_wrap,
            text="Detect a contest to switch problems here.",
            bg=PALETTE["sidebar"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
            wraplength=180,
            justify="left",
        ).pack(anchor="w")

        sb_foot = tk.Frame(self.sidebar_frame, bg=PALETTE["sidebar"], padx=12, pady=10)
        sb_foot.pack(fill="x", side="bottom")

        self.progress = ttk.Progressbar(
            sb_foot,
            style="Accent.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
        )
        self.progress.pack(fill="x", pady=(0, 4))

        self.status_label = tk.Label(
            sb_foot,
            text=f"Bridge ready ({self.runtime.server.ws_url})",
            bg=PALETTE["sidebar"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.status_label.pack(fill="x")

        # Main Single-Page Container
        self.page_stage = tk.Frame(self.main_paned, bg=PALETTE["bg"])

        self.contest_page = self._build_contest_page(self.page_stage)
        self.problem_db_page = ProblemDBPage(self.page_stage, self)
        self.workspace_panel = ProblemWorkspacePanel(
            self.page_stage,
            model_name=self.active_model,
            backend_name=self.active_backend,
            on_run_step=self._run_step_for_problem,
            on_run_graph=self._run_graph_for_problem,
            on_run_from_step=self._run_graph_from_step,
            on_stop_run=self._stop_active_task,
            on_send_chat=self._send_chat_message,
            on_clear_chat=self._clear_problem_chat,
            on_popout=None,
            on_toggle_node=self._on_node_toggled,
            on_open_models=lambda: self.show_page("models"),
            node_states=self.get_node_states(),
        )
        self.models_page = ModelsPage(self.page_stage, self)
        self.settings_page = SettingsPage(self.page_stage, self)

        self.main_paned.add(self.sidebar_frame, minsize=190, width=224)
        self.main_paned.add(self.page_stage, minsize=620, stretch="always")
        self.show_page("contest")

    def _build_contest_page(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=PALETTE["bg"], padx=26, pady=18)

        # Page header
        hdr = tk.Frame(page, bg=PALETTE["bg"])
        hdr.pack(fill="x", pady=(0, 12))
        tk.Label(
            hdr,
            text="Contest & Problems",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 16, "bold"),
            anchor="w",
        ).pack(side="left")

        # Simple Fetch + Output Card
        fetch_card = tk.Frame(
            page,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        fetch_card.pack(fill="x", pady=(0, 12))

        row1 = tk.Frame(fetch_card, bg=PALETTE["card"])
        row1.pack(fill="x", pady=(0, 8))
        tk.Label(
            row1,
            text="Contest / Problem",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9, "bold"),
            width=12,
            anchor="w",
        ).pack(side="left")

        self.input_var = tk.StringVar()
        self.input_entry = tk.Entry(
            row1,
            textvariable=self.input_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 9),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        self.input_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.input_entry.bind("<Return>", lambda _e: self._on_detect_clicked())

        self.kind_var = tk.StringVar(value="Auto")
        ttk.Combobox(
            row1,
            textvariable=self.kind_var,
            values=("Auto", "Contest", "Gym"),
            state="readonly",
            width=8,
            style="Dark.TCombobox",
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 8))

        self.detect_btn = make_button(
            row1,
            "Detect",
            self._on_detect_clicked,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
            fg="#ffffff",
            padx=14,
            pady=5,
        )
        self.detect_btn.pack(side="left", padx=(0, 6))

        self.active_tab_btn = make_button(
            row1,
            "Active Tab",
            self._detect_from_active_tab,
            padx=10,
            pady=5,
            font=("Segoe UI", 8, "bold"),
        )
        self.active_tab_btn.pack(side="left")

        row2 = tk.Frame(fetch_card, bg=PALETTE["card"])
        row2.pack(fill="x")
        tk.Label(
            row2,
            text="Output Folder",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9, "bold"),
            width=12,
            anchor="w",
        ).pack(side="left")

        self.output_var = tk.StringVar(value=str(self.default_output))
        out_entry = tk.Entry(
            row2,
            textvariable=self.output_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 9),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        out_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        out_entry.bind("<Return>", lambda _e: self._on_output_dir_edited())
        out_entry.bind("<FocusOut>", lambda _e: self._on_output_dir_edited())

        make_button(
            row2, "Folder...", self._browse_output, padx=9, pady=4, font=("Segoe UI", 8)
        ).pack(side="left", padx=(0, 6))
        make_button(
            row2, "Open Output", self._open_output_folder, padx=9, pady=4, font=("Segoe UI", 8)
        ).pack(side="left")

        # Selection & Actions Strip
        actions = tk.Frame(page, bg=PALETTE["bg"])
        actions.pack(fill="x", pady=(0, 8))
        make_button(
            actions, "All", self._select_all, padx=9, pady=4, font=("Segoe UI", 8)
        ).pack(side="left", padx=(0, 6))
        make_button(
            actions, "None", self._select_none, padx=9, pady=4, font=("Segoe UI", 8)
        ).pack(side="left", padx=(0, 6))
        self.attachments_btn = make_button(
            actions,
            "Attachments (0)",
            self._show_attachments_dialog,
            padx=9,
            pady=4,
            font=("Segoe UI", 8),
        )
        self.attachments_btn.pack(side="left", padx=(0, 6))

        make_button(
            actions,
            "+ Save to DB",
            self._on_save_selected_to_db,
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        self.dump_btn = make_button(
            actions,
            "Dump (0)",
            self._on_dump_clicked,
            bg=PALETTE["success"],
            hover_bg=PALETTE["success_hover"],
            fg="#ffffff",
            padx=14,
            pady=4,
        )
        self.dump_btn.pack(side="right")

        # Problems Table
        tree_card = tk.Frame(
            page,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=4,
            pady=4,
        )
        tree_card.pack(fill="both", expand=True)

        columns = ("selected", "index", "name", "samples", "step_path", "status")
        self.problems_tree = ttk.Treeview(
            tree_card,
            columns=columns,
            show="headings",
            style="Dark.Treeview",
            selectmode="browse",
        )
        col_specs: tuple[tuple[str, str, int, Literal["center", "w"], bool], ...] = (
            ("selected", "✓", 38, "center", False),
            ("index", "#", 40, "center", False),
            ("name", "Problem", 220, "w", True),
            ("samples", "Samples", 68, "center", False),
            ("step_path", "Flow", 190, "w", True),
            ("status", "Status", 130, "w", False),
        )
        for col, heading, width, anchor, stretch in col_specs:
            self.problems_tree.heading(col, text=heading)
            self.problems_tree.column(col, width=width, anchor=anchor, stretch=stretch)

        for status_name, color in STATUS_COLORS.items():
            self.problems_tree.tag_configure(status_name, foreground=color)

        scroll = ttk.Scrollbar(
            tree_card, orient="vertical", command=self.problems_tree.yview
        )
        self.problems_tree.configure(yscrollcommand=scroll.set)
        self.problems_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.problems_tree.bind("<Button-1>", self._on_tree_click)
        self.problems_tree.bind("<Return>", self._on_tree_enter)
        self.problems_tree.bind("<space>", self._on_tree_space)

        # Inline Attachments Card (shown inline instead of popup dialog)
        self.attachments_drawer = tk.Frame(
            page,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        att_hdr = tk.Frame(self.attachments_drawer, bg=PALETTE["card"])
        att_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(
            att_hdr,
            text="CONTEST ATTACHMENTS / PDFS",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")
        make_button(
            att_hdr, "Hide", self._show_attachments_dialog, padx=7, pady=1, font=("Segoe UI", 8)
        ).pack(side="right")
        self.attachments_list_label = tk.Label(
            self.attachments_drawer,
            text="No contest/gym attachments detected.",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Consolas", 8),
            anchor="w",
            justify="left",
        )
        self.attachments_list_label.pack(fill="x")

        return page

    def show_page(
        self,
        page_key: Literal["contest", "db", "workflow", "docs", "chat", "models", "settings"],
    ) -> None:
        """Switch the single active page inside the main window cleanly."""
        self.current_page = page_key
        for frame in (
            self.contest_page,
            self.problem_db_page,
            self.workspace_panel,
            self.models_page,
            self.settings_page,
        ):
            frame.pack_forget()

        titles = {
            "contest": "Contest & Problems",
            "db": "Problem DB & PC^2 Contest Builder",
            "workflow": "Workflow Graph",
            "docs": "Statement & Files",
            "chat": "Agent Chat",
            "models": "Models",
            "settings": "Settings",
        }
        self.page_crumb_lbl.configure(text=titles[page_key])

        if page_key == "contest":
            self.contest_page.pack(fill="both", expand=True)
        elif page_key == "db":
            self.problem_db_page.sync_from_app()
            self.problem_db_page.pack(fill="both", expand=True)
        elif page_key in {"workflow", "docs", "chat"}:
            self.workspace_panel.set_view_mode(page_key)
            self.workspace_panel.pack(fill="both", expand=True)
            if page_key == "chat":
                self.workspace_panel.show_live_chat_tab()
        elif page_key == "models":
            self.models_page.sync_from_app()
            self.models_page.pack(fill="both", expand=True)
        else:
            self.settings_page.sync_from_app()
            self.settings_page.pack(fill="both", expand=True)

        self._update_nav_styles()

    def _update_nav_styles(self) -> None:
        for p_id, btn in self.nav_buttons.items():
            active = p_id == self.current_page
            btn.configure(
                bg="#332722" if active else PALETTE["sidebar"],
                fg=PALETTE["text"] if active else PALETTE["muted"],
                activebackground="#3d2d26" if active else PALETTE["surface"],
                activeforeground=PALETTE["text"],
                highlightthickness=1 if active else 0,
                highlightbackground=PALETTE["accent"] if active else PALETTE["sidebar"],
                font=("Segoe UI", 9, "bold") if active else ("Segoe UI", 9),
            )

    def _refresh_sidebar_problems(self) -> None:
        for child in self.sidebar_problems_wrap.winfo_children():
            child.destroy()
        self.sidebar_prob_buttons.clear()

        if not self.current_contest or not self.current_contest.problems:
            tk.Label(
                self.sidebar_problems_wrap,
                text="Detect a contest to switch problems here.",
                bg=PALETTE["sidebar"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8),
                anchor="w",
                wraplength=180,
                justify="left",
            ).pack(anchor="w")
            return

        def _make_pick(idx: str) -> Callable[[], None]:
            return lambda: self._select_sidebar_problem(idx)

        for prob in self.current_contest.problems:
            active = prob.index == self.active_problem_index
            btn = tk.Button(
                self.sidebar_problems_wrap,
                text=f"{prob.index} · {prob.name}"[:26],
                command=_make_pick(prob.index),
                relief="flat",
                bd=0,
                padx=8,
                pady=4,
                anchor="w",
                cursor="hand2",
                bg=PALETTE["surface_alt"] if active else PALETTE["sidebar"],
                fg=PALETTE["text"] if active else PALETTE["muted"],
                activebackground=PALETTE["surface"],
                activeforeground=PALETTE["text"],
                font=("Segoe UI", 8, "bold") if active else ("Segoe UI", 8),
            )
            btn.pack(fill="x", pady=1)
            self.sidebar_prob_buttons[prob.index] = btn

    def _select_sidebar_problem(self, index: str) -> None:
        if not self.current_contest:
            return
        prob = next((p for p in self.current_contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return
        self.active_problem_index = index
        self.workspace_panel.update_state(prob, flow, force_chat=True)
        self.detail_windows[index] = self.workspace_panel
        if self.problems_tree.exists(index):
            self.problems_tree.selection_set(index)
        self._refresh_sidebar_problems()
        if self.current_page in {"contest", "db", "models", "settings"}:
            self.show_page("workflow")

    def _refresh_inline_attachments(self) -> None:
        atts = self.current_contest.attachments if self.current_contest else []
        if not atts:
            self.attachments_list_label.configure(
                text="No contest/gym attachments detected."
            )
        else:
            lines = [f"• {a.title}  —  {a.url}" for a in atts]
            self.attachments_list_label.configure(text="\n".join(lines))

    def get_node_states(self) -> dict[str, bool]:
        """Return current enabled state for every pipeline node toggle."""
        return {
            field: bool(getattr(self, field)) for field in PIPELINE_NODE_CONFIG_FIELDS
        }

    def _serialize_output_dir(self) -> str:
        raw_out = self._current_output_dir()
        try:
            return str(raw_out.resolve().relative_to(REPO_ROOT.resolve()))
        except ValueError:
            return str(raw_out)

    def set_active_model_profile(
        self, profile_id_or_model: str, *, save: bool = True
    ) -> None:
        """Select a configured model profile across Agent Chat, Settings, and Models page."""
        profile = resolve_active_model_profile(
            explicit_model=profile_id_or_model, config_path=self.config_path
        )
        self.active_model_profile = profile.id
        self.active_model = profile.model_id
        self.active_backend = profile.backend
        self.workspace_panel.set_model_name(
            profile.model_id, backend_name=profile.backend
        )
        for pop in self._popout_windows.values():
            pop.panel.set_model_name(profile.model_id, backend_name=profile.backend)
        if save:
            self.save_app_config()
        self.models_page.sync_from_app()
        if self.current_page == "settings":
            self.settings_page.sync_from_app()

    def save_app_config(self) -> Path:
        """Persist node toggles and pipeline settings to `self.config_path`."""
        cfg = load_config(self.config_path)
        cfg.gemini_model = self.active_model
        cfg.active_model_profile = self.active_model_profile
        cfg.max_repair_cycles = self.max_repair_cycles
        cfg.max_ac_for_verify = self.max_ac_for_verify
        cfg.pc2_dir = self.pc2_dir_override
        cfg.solutions_ac_count = self.solution_config.ac_count
        cfg.solutions_wa_count = self.solution_config.wa_count
        cfg.solutions_tle_count = self.solution_config.tle_count
        cfg.solutions_re_count = self.solution_config.re_count
        cfg.solution_languages = ",".join(self.solution_config.languages or [])
        if self._output_dir_modified or self.config_path != CONFIG_PATH:
            cfg.output_dir = self._serialize_output_dir()
        cfg.save_html = self.dump_options.save_html
        cfg.save_markdown = self.dump_options.save_markdown
        cfg.save_samples = self.dump_options.save_samples
        cfg.download_attachments = self.dump_options.download_attachments
        cfg.download_images = self.dump_options.download_images
        cfg.use_cache = self.dump_options.use_cache
        cfg.enable_ai_detect_type = self.enable_ai_detect_type
        cfg.enable_pdf_extract = self.enable_pdf_extract
        cfg.enable_ai_generate_tests = self.enable_ai_generate_tests
        cfg.enable_dump_solutions = self.enable_dump_solutions
        cfg.enable_run_ac_pc2 = self.enable_run_ac_pc2
        cfg.enable_verify_outputs = self.enable_verify_outputs
        cfg.enable_check_wa = self.enable_check_wa
        cfg.enable_check_tle = self.enable_check_tle
        cfg.enable_check_re = self.enable_check_re
        cfg.enable_custom_checker_pipeline = self.enable_custom_checker_pipeline
        cfg.enable_interactive_pipeline = self.enable_interactive_pipeline
        cfg.enable_communication_pipeline = self.enable_communication_pipeline
        cfg.enable_output_only_pipeline = self.enable_output_only_pipeline
        return save_config(cfg, self.config_path)

    def sync_node_toggles(self) -> None:
        states = self.get_node_states()
        self.workspace_panel.sync_node_toggles(states)
        self.settings_page.sync_from_app()
        for pop in self._popout_windows.values():
            pop.panel.sync_node_toggles(states)

    def _on_node_toggled(self, attr_key: str, enabled: bool) -> None:
        if attr_key in PIPELINE_NODE_CONFIG_FIELDS:
            setattr(self, attr_key, bool(enabled))
        self.sync_node_toggles()
        self.save_app_config()
        if self.current_contest and not self._busy:
            self._rebuild_flows()
            self._refresh_problem_tree()

    def _on_output_dir_edited(self) -> None:
        current = self.output_var.get().strip()
        if not current or current == self._initial_output_str:
            return
        self._initial_output_str = current
        self._output_dir_modified = True
        self.save_app_config()
        if self.current_contest and not self._busy:
            self._rebuild_flows()
            self._refresh_problem_tree()

    def _toggle_fullscreen(self) -> None:
        self._is_fullscreen = not self._is_fullscreen
        with contextlib.suppress(tk.TclError):
            self.root.attributes("-fullscreen", self._is_fullscreen)
        self.fullscreen_btn.configure(
            text="✕ Exit Full" if self._is_fullscreen else "⛶ Fullscreen"
        )

    def _exit_fullscreen(self) -> None:
        if self._is_fullscreen:
            self._toggle_fullscreen()

    def _toggle_sidebar(self) -> None:
        self._sidebar_visible = not self._sidebar_visible
        if self._sidebar_visible:
            self.main_paned.add(
                self.sidebar_frame, before=self.page_stage, minsize=190, width=224
            )
            self.sidebar_btn.configure(text="☰")
        else:
            self.main_paned.forget(self.sidebar_frame)
            self.sidebar_btn.configure(text="☰ Menu")

    def _poll_connection_status(self) -> None:
        connected = self.runtime.server.is_connected
        if connected != self._last_connected_state:
            self._last_connected_state = connected
            if connected:
                self.conn_pill.configure(text="● Connected", fg=PALETTE["success"])
            else:
                self.conn_pill.configure(text="● Waiting...", fg=PALETTE["warn"])
        self.root.after(500, self._poll_connection_status)

    def _set_busy(self, busy: bool, status_text: str) -> None:
        self._busy = busy
        self.status_label.configure(text=status_text)
        state: Literal["disabled", "normal"] = "disabled" if busy else "normal"
        self.detect_btn.configure(state=state)
        self.dump_btn.configure(state=state)
        self.active_tab_btn.configure(state=state)
        if hasattr(self, "workspace_panel"):
            self.workspace_panel.set_running_busy(busy)

    def _current_output_dir(self) -> Path:
        return Path(self.output_var.get().strip() or str(self.default_output))

    def _pc2_override_path(self) -> Path | None:
        return (
            Path(self.pc2_dir_override).expanduser()
            if self.pc2_dir_override.strip()
            else None
        )

    def _ensure_problem_dir_seeded(
        self, contest: DetectedContest, prob: DetectedProblem, flow: ProblemFlowState
    ) -> Path:
        prob_dir = flow.output_dir or (
            self.runtime.dumper.contest_output_dir(contest, self._current_output_dir())
            / prob.index
        )
        prob_dir.mkdir(parents=True, exist_ok=True)
        flow.output_dir = prob_dir

        if not (prob_dir / "problem.json").is_file():
            (prob_dir / "problem.json").write_text(
                json.dumps(prob.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            if "problem.json" not in flow.saved_files:
                flow.saved_files.append("problem.json")
        if prob.statement_text and not (prob_dir / "statement.md").is_file():
            (prob_dir / "statement.md").write_text(prob.statement_text, encoding="utf-8")
            if "statement.md" not in flow.saved_files:
                flow.saved_files.append("statement.md")
        return prob_dir

    def _detect_from_active_tab(self) -> None:
        if self._busy:
            return
        if not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Load and enable the Chrome extension first, then try again.",
            )
            return
        self._set_busy(True, "Reading active CF tab...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def _ok(info: dict[str, Any]) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, "Ready")
            tab_url = str(info.get("url") or "")
            if tab_url and (
                "/contest/" in tab_url
                or "/gym/" in tab_url
                or "/problemset/problem/" in tab_url
            ):
                self.input_var.set(tab_url)
                self.kind_var.set("Auto")
                self._on_detect_clicked()
            else:
                messagebox.showinfo(
                    "Active Codeforces Tab",
                    f"Active CF tab is:\n{tab_url or '(none)'}\n\nOpen a contest or gym page in Chrome, or paste its URL/ID manually.",
                )

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, f"Error: {exc}")
            messagebox.showerror("Error", str(exc))

        self.runtime.submit(self.runtime.server.get_page_info(), self.root, _ok, _err)

    def _on_detect_clicked(self) -> None:
        if self._busy:
            return
        raw = self.input_var.get().strip()
        if not raw:
            messagebox.showwarning(
                "Missing Input",
                "Enter a Codeforces contest, gym, group, or single problem URL / ID.",
            )
            return
        if not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "The Chrome extension is not connected yet.\nStart Chrome with the extension loaded and wait for the green status pill.",
            )
            return

        self._set_busy(True, "Detecting problems...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def _on_progress(msg: str) -> None:
            def _apply(text: str = msg) -> None:
                self.status_label.configure(text=text[:42])

            self.root.after(0, _apply)

        coro = self.runtime.dumper.detect_contest(
            raw,
            kind_hint=self.kind_var.get().lower(),
            fetch_statements=True,
            use_api=True,
            on_progress=_on_progress,
        )

        def _ok(contest: DetectedContest) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            self._set_busy(False, f"Detected {len(contest.problems)} problem(s)")
            self._apply_detected_contest(contest)

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, "Detection failed")
            messagebox.showerror("Detection Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _selected_model_ref(self) -> str:
        return self.active_model_profile or self.active_model

    def _extra_steps(self) -> list[PipelineStep]:
        steps: list[PipelineStep] = []
        pc2_path = self._pc2_override_path()
        model_ref = self._selected_model_ref()
        if self.enable_ai_detect_type:
            steps.append(make_detect_type_pipeline_step(model=model_ref))
        if self.enable_pdf_extract:
            steps.append(make_pdf_extract_pipeline_step(model=model_ref))

        any_scripted_branch = any(
            (
                self.enable_custom_checker_pipeline,
                self.enable_interactive_pipeline,
                self.enable_communication_pipeline,
                self.enable_output_only_pipeline,
            )
        )

        def _append_dump_solutions() -> None:
            if self.enable_dump_solutions:
                steps.append(
                    make_dump_solutions_pipeline_step(
                        self.runtime.server,
                        config=self.solution_config,
                        fetcher=self.solution_fetcher,
                    )
                )

        if any_scripted_branch:
            _append_dump_solutions()
        if self.enable_ai_generate_tests:
            steps.append(make_generate_tests_pipeline_step(model=model_ref))
        if not any_scripted_branch:
            _append_dump_solutions()
        if self.enable_run_ac_pc2:
            steps.append(
                make_run_ac_pc2_pipeline_step(
                    max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                )
            )
        if self.enable_verify_outputs:
            steps.append(make_verify_outputs_pipeline_step())
        for bucket, enabled in (
            ("WA", self.enable_check_wa),
            ("TLE", self.enable_check_tle),
            ("RE", self.enable_check_re),
        ):
            if enabled:
                steps.append(make_check_bucket_pipeline_step(bucket, pc2_dir=pc2_path))

        if self.enable_custom_checker_pipeline:
            steps.extend(
                [
                    make_checker_setup_pipeline_step(model=model_ref),
                    make_checker_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_checker_test_wrong_pipeline_step(pc2_dir=pc2_path),
                ]
            )
        if self.enable_interactive_pipeline:
            steps.extend(
                [
                    make_interactive_setup_pipeline_step(model=model_ref),
                    make_interactive_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_interactive_test_wrong_pipeline_step(pc2_dir=pc2_path),
                ]
            )
        if self.enable_communication_pipeline:
            steps.extend(
                [
                    make_comm_setup_pipeline_step(model=model_ref),
                    make_comm_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_comm_test_wrong_pipeline_step(pc2_dir=pc2_path),
                ]
            )
        if self.enable_output_only_pipeline:
            steps.extend(
                [
                    make_output_only_setup_pipeline_step(model=model_ref),
                    make_output_only_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_output_only_test_wrong_pipeline_step(pc2_dir=pc2_path),
                ]
            )
        if any_scripted_branch:
            steps.append(make_finish_pipeline_step())
        return steps

    def _rebuild_flows(self) -> None:
        if not self.current_contest:
            return
        self.problem_flows = self.runtime.dumper.build_initial_flows(
            self.current_contest,
            self._current_output_dir(),
            selected_indices=self.selected_indices,
            extra_steps=self._extra_steps(),
            options=self.dump_options,
            use_cache=self.dump_options.use_cache,
        )
        if self.active_problem_index and self.active_problem_index in self.problem_flows:
            prob = next(
                (p for p in self.current_contest.problems if p.index == self.active_problem_index),
                None,
            )
            if prob is not None:
                self.workspace_panel.update_state(prob, self.problem_flows[prob.index])

    def _apply_detected_contest(self, contest: DetectedContest) -> None:
        self.current_contest = contest
        self.selected_indices = {p.index for p in contest.problems}
        self.active_problem_index = contest.problems[0].index if contest.problems else None
        self._rebuild_flows()

        badge_color = (
            PALETTE["warn"]
            if contest.kind == "gym"
            else PALETTE["blue"]
            if contest.kind == "contest"
            else PALETTE["success"]
        )
        self.kind_badge.configure(text=contest.kind.upper(), fg=badge_color)
        self.contest_title_label.configure(
            text=f"{contest.title}  (#{contest.contest_id})"
        )
        self.attachments_btn.configure(
            text=f"Attachments ({len(contest.attachments)})"
        )
        self._refresh_inline_attachments()
        self._refresh_problem_tree()
        self._refresh_sidebar_problems()
        if contest.problems:
            first_idx = contest.problems[0].index
            first_prob = contest.problems[0]
            first_flow = self.problem_flows.get(first_idx)
            if first_flow is not None:
                self.workspace_panel.update_state(first_prob, first_flow, force_chat=True)
                self.detail_windows[first_idx] = self.workspace_panel
            if self.problems_tree.exists(first_idx):
                self.problems_tree.selection_set(first_idx)
        else:
            self.workspace_panel.clear_selection()

    def _format_status_cell(self, flow: ProblemFlowState) -> str:
        if flow.overall_status == "running":
            return f"Running: {flow.current_step_label}"
        if flow.overall_status == "done":
            return "Done"
        if flow.overall_status == "failed":
            return f"Failed: {flow.error or flow.current_step_label}"
        if flow.overall_status == "queued":
            return "Ready"
        if flow.overall_status == "skipped":
            return "Skipped"
        return flow.overall_status.title()

    def _refresh_problem_tree(self) -> None:
        for item in self.problems_tree.get_children():
            self.problems_tree.delete(item)
        if not self.current_contest:
            self.dump_btn.configure(text="Dump (0)")
            return

        for prob in self.current_contest.problems:
            flow = self.problem_flows.get(prob.index)
            if flow is None:
                continue
            mark = "[✓]" if prob.index in self.selected_indices else "[ ]"
            self.problems_tree.insert(
                "",
                "end",
                iid=prob.index,
                values=(
                    mark,
                    prob.index,
                    prob.name,
                    len(prob.samples),
                    flow.step_path_summary(),
                    self._format_status_cell(flow),
                ),
                tags=(flow.overall_status,),
            )

        self.dump_btn.configure(text=f"Dump ({len(self.selected_indices)})")

    def _update_single_problem_row(
        self, index: str, flow: ProblemFlowState, *, force_chat: bool = False
    ) -> None:
        self.problem_flows[index] = flow
        if not self.current_contest:
            return
        prob = next(
            (p for p in self.current_contest.problems if p.index == index), None
        )
        if prob is None:
            return

        if self.problems_tree.exists(index):
            mark = "[✓]" if index in self.selected_indices else "[ ]"
            self.problems_tree.item(
                index,
                values=(
                    mark,
                    prob.index,
                    prob.name,
                    len(prob.samples),
                    flow.step_path_summary(),
                    self._format_status_cell(flow),
                ),
                tags=(flow.overall_status,),
            )

        if index == self.active_problem_index:
            self.workspace_panel.update_state(prob, flow, force_chat=force_chat)
        if index in self._popout_windows:
            self._popout_windows[index].update_state(prob, flow, force_chat=force_chat)

    def _toggle_problem_index(self, index: str) -> None:
        if self._busy or not self.current_contest:
            return
        if index in self.selected_indices:
            self.selected_indices.remove(index)
        else:
            self.selected_indices.add(index)
        self._rebuild_flows()
        self._refresh_problem_tree()

    def _open_problem_detail(self, index: str) -> None:
        if not self.current_contest:
            return
        prob = next(
            (p for p in self.current_contest.problems if p.index == index), None
        )
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        self.active_problem_index = index
        self.workspace_panel.update_state(prob, flow, force_chat=True)
        self.detail_windows[index] = self.workspace_panel
        self._refresh_sidebar_problems()

    def save_active_or_selected_to_db(
        self, *, use_selected_only: bool = True
    ) -> list[ProblemDBEntry]:
        """Save the active or checked contest problems (with source links & PC^2 files) to Problem DB."""
        if not self.current_contest:
            messagebox.showinfo(
                "No Contest Loaded",
                "Detect a contest or add a problem by URL in Problem DB first.",
                parent=self.root,
            )
            return []

        if use_selected_only and self.selected_indices:
            indices = [
                p.index
                for p in self.current_contest.problems
                if p.index in self.selected_indices
            ]
        elif self.active_problem_index:
            indices = [self.active_problem_index]
        elif self.selected_indices:
            indices = [
                p.index
                for p in self.current_contest.problems
                if p.index in self.selected_indices
            ]
        else:
            indices = [self.current_contest.problems[0].index] if self.current_contest.problems else []

        saved: list[ProblemDBEntry] = []
        for idx in indices:
            prob = next(
                (p for p in self.current_contest.problems if p.index == idx), None
            )
            flow = self.problem_flows.get(idx)
            if prob is None or flow is None:
                continue
            prob_dir = self._ensure_problem_dir_seeded(self.current_contest, prob, flow)
            saved.append(
                self.problem_db.add_from_problem_dir(
                    prob_dir,
                    source_url=prob.url,
                    title_override=prob.name,
                )
            )
        if saved:
            self.problem_db_page.refresh_entries()
            self.status_label.configure(
                text=f"Saved {len(saved)} problem(s) to Problem DB"
            )
        return saved

    def _on_save_selected_to_db(self) -> None:
        saved = self.save_active_or_selected_to_db(use_selected_only=True)
        if saved:
            ready = sum(1 for e in saved if e.pc2_ready)
            messagebox.showinfo(
                "Saved to Problem DB",
                f"Saved {len(saved)} problem(s) to {self.problem_db.db_dir} ({ready} PC^2 ready).",
                parent=self.root,
            )
        self.show_page("workflow")

    def _popout_problem_window(self, index: str) -> None:
        if not self.current_contest:
            return
        prob = next(
            (p for p in self.current_contest.problems if p.index == index), None
        )
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        existing = self._popout_windows.get(index)
        if existing is not None:
            existing.update_state(prob, flow, force_chat=True)
            existing.focus()
            return

        def _on_popout_close(closed_idx: str) -> None:
            self._popout_windows.pop(closed_idx, None)
            if closed_idx == self.active_problem_index:
                self.detail_windows[closed_idx] = self.workspace_panel
            else:
                self.detail_windows.pop(closed_idx, None)

        pop = ProblemDetailWindow(
            self.root,
            prob,
            flow,
            _on_popout_close,
            model_name=self.active_model,
            on_run_step=self._run_step_for_problem,
            on_run_graph=self._run_graph_for_problem,
            on_run_from_step=self._run_graph_from_step,
            on_stop_run=self._stop_active_task,
            on_send_chat=self._send_chat_message,
            on_clear_chat=self._clear_problem_chat,
            on_toggle_node=self._on_node_toggled,
            node_states=self.get_node_states(),
        )
        self._popout_windows[index] = pop
        self.detail_windows[index] = pop

    def _send_chat_message(
        self, index: str, prompt_text: str, context_keys: set[str]
    ) -> None:
        if self._chat_busy or not self.current_contest:
            return
        contest = self.current_contest
        prob = next((p for p in contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        prob_dir = self._ensure_problem_dir_seeded(contest, prob, flow)
        prior_history = [
            (entry.role, entry.text)
            for entry in flow.chat_log
            if entry.role in {"user", "model"}
        ]
        flow.append_chat("user", "Agent Chat", prompt_text)
        self._update_single_problem_row(index, flow.copy(), force_chat=True)

        self._chat_busy = True
        self.workspace_panel.chat_panel.send_btn.configure(state="disabled")
        self.status_label.configure(text=f"[{index}] Agent thinking...")

        last_emit = [0.0]

        def _on_chat(role: str, text: str, append: bool) -> None:
            if role == "prompt":
                return

            def _apply() -> None:
                flow.append_chat(role, "Agent Chat", text, append_to_last=append)
                now = time.monotonic()
                if not append or (now - last_emit[0]) >= 0.05:
                    last_emit[0] = now
                    self._update_single_problem_row(index, flow.copy())

            self.root.after(0, _apply)

        coro = chat_with_ai_about_problem(
            prob_dir,
            prompt_text,
            context_keys=context_keys,
            history=prior_history,
            model=self.active_model_profile or self.active_model,
            on_chat_event=_on_chat,
        )

        def _ok(_res: dict[str, Any]) -> None:
            self._chat_busy = False
            self.workspace_panel.chat_panel.send_btn.configure(state="normal")
            save_problem_step_cache(contest.contest_id, prob_dir, flow)
            self._update_single_problem_row(index, flow.copy(), force_chat=True)
            self.status_label.configure(text=f"[{index}] Agent ready")

        def _err(exc: Exception) -> None:
            self._chat_busy = False
            self.workspace_panel.chat_panel.send_btn.configure(state="normal")
            flow.append_chat("error", "Agent Chat", str(exc))
            self._update_single_problem_row(index, flow.copy(), force_chat=True)
            self.status_label.configure(text=f"[{index}] Chat error")
            messagebox.showerror("Agent Chat Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _clear_problem_chat(self, index: str) -> None:
        flow = self.problem_flows.get(index)
        if flow is None:
            return
        flow.chat_log.clear()
        if self.current_contest and flow.output_dir is not None:
            save_problem_step_cache(self.current_contest.contest_id, flow.output_dir, flow)
        self._update_single_problem_row(index, flow.copy(), force_chat=True)

    def _run_step_for_problem(self, index: str, step_key: str) -> None:
        contest = self.current_contest
        if not contest:
            return
        pc2_path = self._pc2_override_path()

        if step_key == "dump_solutions":
            target = ParsedTarget(
                kind=contest.kind,
                contest_id=contest.contest_id,
                group_id=contest.group_id,
                explicit_kind=True,
            )

            def _coro_dump(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    res = await self.solution_fetcher.dump_solutions_for_problem(
                        contest,
                        target,
                        index,
                        prob_dir,
                        config=self.solution_config,
                        force_refresh=True,
                        on_log=lambda msg: on_chat("tool", msg, False),
                    )
                    if int(res["total"]) == 0:
                        raise SkipStep(
                            "No viewable AC/WA/TLE/RE sources found (enable Coach Mode on Gym if hidden)"
                        )
                    return res

                return _run()

            def _finish_dump(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                c = result.get("counts") or {}
                return f"AC:{c.get('AC', 0)} WA:{c.get('WA', 0)} TLE:{c.get('TLE', 0)} RE:{c.get('RE', 0)}"

            self._run_single_ai_step(
                index=index,
                step_key="dump_solutions",
                step_label="Dump Solutions",
                coro_factory=_coro_dump,
                finish_handler=_finish_dump,
                require_extension=True,
            )
            return

        if step_key == "detect_type":
            def _finish_detect(result: dict[str, Any], flow: ProblemFlowState) -> str:
                if "problem_type.json" not in flow.saved_files:
                    flow.saved_files.append("problem_type.json")
                ptype = str(result.get("problem_type") or "unknown")
                interactive_tag = " [INTERACTIVE]" if result.get("is_interactive") else ""
                return f"{ptype}{interactive_tag}"

            self._run_single_ai_step(
                index=index,
                step_key="detect_type",
                step_label="Detect Type (AI)",
                coro_factory=lambda prob_dir, on_chat: detect_problem_type_with_ai(
                    prob_dir, model=self._selected_model_ref(), on_chat_event=on_chat
                ),
                finish_handler=_finish_detect,
            )
            return

        if step_key in {"generate_tests", "update_generator"}:
            is_update = step_key == "update_generator"
            lbl = "Update Generator (AI)" if is_update else "Generate Tests (AI)"
            user_hints = self.workspace_panel.get_ai_hints()

            def _coro_gen(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                if is_update:
                    return update_generator_with_ai(
                        prob_dir,
                        user_hints=user_hints,
                        model=self._selected_model_ref(),
                        on_chat_event=on_chat,
                    )
                return generate_standard_tests_with_ai(
                    prob_dir,
                    user_hints=user_hints,
                    model=self._selected_model_ref(),
                    on_chat_event=on_chat,
                )

            def _finish_gen(result: dict[str, Any], flow: ProblemFlowState) -> str:
                if "generator.py" not in flow.saved_files:
                    flow.saved_files.append("generator.py")
                for fname in result.get("files") or []:
                    rel = f"inputs/{fname}"
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                if is_update:
                    targets = ", ".join(result.get("updated_for") or [])
                    return f"Refined {result.get('count', 0)} test(s) ({targets})"
                return f"Generated {result.get('count', 0)} test(s) in inputs/"

            self._run_single_ai_step(
                index=index,
                step_key="generate_tests",
                step_label=lbl,
                coro_factory=_coro_gen,
                finish_handler=_finish_gen,
            )
            return

        if step_key == "run_ac_pc2":
            max_ac = self.max_ac_for_verify

            def _finish_ac(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return f"Ran {result.get('ac_count', 0)} AC on {result.get('input_count', 0)} input(s)"

            self._run_single_ai_step(
                index=index,
                step_key="run_ac_pc2",
                step_label="Run AC (PC^2)",
                coro_factory=lambda prob_dir, on_chat: run_ac_solutions_in_pc2_for_problem(
                    prob_dir,
                    max_ac=max_ac,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                ),
                finish_handler=_finish_ac,
            )
            return

        if step_key == "verify_outputs":
            def _coro_verify(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    return await asyncio.to_thread(
                        verify_ac_outputs_for_problem,
                        prob_dir,
                        on_warning=lambda w: on_chat("retry", w, False),
                    )

                return _run()

            def _finish_verify(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                warn_cnt = int(result.get("warning_count", 0))
                total = int(result.get("total_tests", 0))
                matched = int(result.get("matched_tests", 0))
                eps = result.get("eps")
                mode = str(result.get("mode") or "standard")
                mode_tag = f"float(eps={eps:g})" if isinstance(eps, (int, float)) else mode
                return (
                    f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
                    if warn_cnt
                    else f"{matched}/{total} matched [{mode_tag}]"
                )

            self._run_single_ai_step(
                index=index,
                step_key="verify_outputs",
                step_label="Verify Outputs",
                coro_factory=_coro_verify,
                finish_handler=_finish_verify,
            )
            return

        bucket_map = {"check_wa": "WA", "check_tle": "TLE", "check_re": "RE"}
        if step_key in bucket_map:
            spec = BUCKET_CHECK_SPECS[bucket_map[step_key]]

            def _finish_check(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return format_bucket_check_detail(result)

            self._run_single_ai_step(
                index=index,
                step_key=spec.step_key,
                step_label=spec.step_label,
                coro_factory=lambda prob_dir, on_chat: check_solutions_in_pc2_for_problem(
                    prob_dir,
                    spec.bucket,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                    on_warning=lambda w: on_chat("retry", w, False),
                ),
                finish_handler=_finish_check,
            )
            return

        if step_key == "pdf_extract":
            def _finish_pdf(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in ("statement.md", "problem_type.json", *(result.get("saved_samples") or [])):
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return f"Extracted {result.get('problem_type', 'standard')} statement from PDF"

            self._run_single_ai_step(
                index=index,
                step_key="pdf_extract",
                step_label="Extract PDF (AI)",
                coro_factory=lambda prob_dir, on_chat: extract_pdf_statement_with_ai(
                    prob_dir, model=self._selected_model_ref(), on_chat_event=on_chat
                ),
                finish_handler=_finish_pdf,
            )
            return

        scripted_setup_specs: dict[str, tuple[str, str, str, str, str, Any]] = {
            "interactive_setup": (
                "Interactive Gen & Validator (AI)",
                "interactive",
                "generator.py",
                "validator.py",
                "custom interactive",
                generate_interactive_suite_with_ai,
            ),
            "checker_setup": (
                "Checker Gen & Judge (AI)",
                "custom_checker",
                "generator.py",
                "checker.py",
                "custom",
                generate_custom_checker_suite_with_ai,
            ),
            "comm_setup": (
                "Comm Gen & Harness (AI)",
                "communication",
                "generator.py",
                "harness.py",
                "custom",
                generate_communication_suite_with_ai,
            ),
            "output_only_setup": (
                "Output-Only Prep & Judge (AI)",
                "output_only",
                "extractor.py",
                "checker.py",
                "custom",
                generate_output_only_suite_with_ai,
            ),
        }
        if step_key in scripted_setup_specs:
            lbl, subdir, p_file, j_file, v_mode, setup_coro_fn = scripted_setup_specs[step_key]

            def _coro_scripted_setup(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    from pc2_bridge import build_cdp

                    res: dict[str, Any] = await setup_coro_fn(
                        prob_dir, model=self._selected_model_ref(), on_chat_event=on_chat
                    )
                    build_cdp(
                        prob_dir / subdir / "cdp" / "config",
                        prob_dir / "inputs",
                        timeout_sec=5,
                        allow_missing_ans=True,
                        interactive_validator=Path(str(res["validator_path"])),
                        validation_mode=v_mode,
                        execution_mode=subdir,
                    )
                    return res

                return _run()

            def _finish_scripted_setup(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in (
                    f"{subdir}/{p_file}",
                    f"{subdir}/{j_file}",
                    f"{subdir}/cdp/config/custom/problem.yaml",
                ):
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                for fname in result.get("files") or []:
                    rel = f"inputs/{fname}"
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return f"Built {j_file} + {result.get('count', 0)} {subdir} test(s)"

            self._run_single_ai_step(
                index=index,
                step_key=step_key,
                step_label=lbl,
                coro_factory=_coro_scripted_setup,
                finish_handler=_finish_scripted_setup,
            )
            return

        scripted_ac_specs: dict[str, tuple[str, Any]] = {
            "interactive_test_ac": ("Test Interactive AC (PC^2)", test_interactive_ac_for_problem),
            "checker_test_ac": ("Test Checker AC (PC^2)", test_custom_checker_ac_for_problem),
            "comm_test_ac": ("Test Comm AC (PC^2)", test_communication_ac_for_problem),
            "output_only_test_ac": ("Test Out-Only AC (PC^2)", test_output_only_ac_for_problem),
        }
        if step_key in scripted_ac_specs:
            max_ac = self.max_ac_for_verify
            lbl, runner_ac = scripted_ac_specs[step_key]

            def _finish_scripted_ac(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                matched = int(result.get("matched_count", 0))
                total = int(result.get("checked_count", 0))
                warn_cnt = int(result.get("warning_count", 0))
                return (
                    f"{matched}/{total} AC passed, {warn_cnt} warning(s)"
                    if warn_cnt
                    else f"{matched}/{total} AC passed (exit 42)"
                )

            self._run_single_ai_step(
                index=index,
                step_key=step_key,
                step_label=lbl,
                coro_factory=lambda prob_dir, on_chat: runner_ac(
                    prob_dir,
                    max_ac=max_ac,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                    on_warning=lambda w: on_chat("retry", w, False),
                ),
                finish_handler=_finish_scripted_ac,
            )
            return

        scripted_wrong_specs: dict[str, tuple[str, Any]] = {
            "interactive_test_wrong": ("Test Interactive Wrong (PC^2)", test_interactive_wrong_for_problem),
            "checker_test_wrong": ("Test Checker Wrong (PC^2)", test_custom_checker_wrong_for_problem),
            "comm_test_wrong": ("Test Comm Wrong (PC^2)", test_communication_wrong_for_problem),
            "output_only_test_wrong": ("Test Out-Only Wrong (PC^2)", test_output_only_wrong_for_problem),
        }
        if step_key in scripted_wrong_specs:
            lbl, runner_wrong = scripted_wrong_specs[step_key]

            def _finish_scripted_wrong(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                matched = int(result.get("matched_count", 0))
                total = int(result.get("checked_count", 0))
                warn_cnt = int(result.get("warning_count", 0))
                unexp_ac = int(result.get("unexpected_ac_count", 0))
                return (
                    f"{matched}/{total} Wrong rejected, {warn_cnt} warning(s)"
                    + (f" ({unexp_ac} got 42!)" if unexp_ac else "")
                    if warn_cnt
                    else f"{matched}/{total} Wrong rejected"
                )

            self._run_single_ai_step(
                index=index,
                step_key=step_key,
                step_label=lbl,
                coro_factory=lambda prob_dir, on_chat: runner_wrong(
                    prob_dir,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                    on_warning=lambda w: on_chat("retry", w, False),
                ),
                finish_handler=_finish_scripted_wrong,
            )
            return

        if step_key == "finish":
            def _coro_finish(
                prob_dir: Path, _on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    return {"branch": resolve_active_branch(prob_dir)}

                return _run()

            self._run_single_ai_step(
                index=index,
                step_key="finish",
                step_label="End",
                coro_factory=_coro_finish,
                finish_handler=lambda r, _f: f"Completed ({r.get('branch', 'standard')} path)",
            )

    def _stop_active_task(self) -> None:
        if self.runtime.cancel_active():
            self.status_label.configure(text="Stopping...")

    def _run_graph_from_step(self, index: str, step_key: str) -> None:
        self._run_graph_for_problem(index, force_from_key=step_key)

    def _run_graph_for_problem(
        self, index: str, *, force_from_key: str | None = None
    ) -> None:
        if self._busy or not self.current_contest:
            messagebox.showinfo(
                "Busy",
                "Wait for the current operation to finish before running the graph.",
            )
            return
        contest = self.current_contest
        prob = next((p for p in contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        contest_dir = self.runtime.dumper.contest_output_dir(
            contest, self._current_output_dir()
        )
        prob_dir = self._ensure_problem_dir_seeded(contest, prob, flow)

        extra = self._extra_steps()
        if not extra:
            pc2_path = self._pc2_override_path()
            extra = [make_detect_type_pipeline_step()]
            if self.runtime.server.is_connected or (
                prob_dir / "solutions" / "manifest.json"
            ).is_file():
                extra.append(
                    make_dump_solutions_pipeline_step(
                        self.runtime.server,
                        config=self.solution_config,
                        fetcher=self.solution_fetcher,
                    )
                )
            extra.extend(
                [
                    make_generate_tests_pipeline_step(),
                    make_run_ac_pc2_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_verify_outputs_pipeline_step(),
                    make_check_bucket_pipeline_step("WA", pc2_dir=pc2_path),
                    make_check_bucket_pipeline_step("TLE", pc2_dir=pc2_path),
                    make_check_bucket_pipeline_step("RE", pc2_dir=pc2_path),
                    make_interactive_setup_pipeline_step(),
                    make_interactive_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_interactive_test_wrong_pipeline_step(pc2_dir=pc2_path),
                    make_finish_pipeline_step(),
                ]
            )

        steps = [*DEFAULT_STEPS, *extra]
        if force_from_key:
            active_branch = resolve_active_branch(prob_dir)
            valid, reason = is_step_valid_for_branch(force_from_key, active_branch, steps)
            if not valid:
                messagebox.showwarning("Invalid Start Step", reason)
                return

        start_msg = (
            f"[{index}] Starting graph from {force_from_key}..."
            if force_from_key
            else f"[{index}] Running workflow graph..."
        )
        self._set_busy(True, start_msg)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def _on_progress(msg: str) -> None:
            def _apply_status(text: str = msg) -> None:
                self.status_label.configure(text=text[:42])

            self.root.after(0, _apply_status)

        def _on_prob_upd(p_idx: str, p_flow: ProblemFlowState) -> None:
            def _apply_row(idx_s: str = p_idx, fl: ProblemFlowState = p_flow) -> None:
                self._update_single_problem_row(idx_s, fl)

            self.root.after(0, _apply_row)

        coro = self.runtime.dumper.run_problem_steps(
            contest,
            prob,
            flow,
            steps,
            contest_dir=contest_dir,
            options=self.dump_options,
            force_from_key=force_from_key,
            on_progress=_on_progress,
            on_problem_update=_on_prob_upd,
        )

        def _ok(done_flow: ProblemFlowState) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            self._update_single_problem_row(index, done_flow.copy(), force_chat=True)
            self._set_busy(False, f"[{index}] {done_flow.current_step_label}")

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            if isinstance(exc, TaskCancelledError):
                self._update_single_problem_row(index, flow.copy(), force_chat=True)
                self._set_busy(False, f"[{index}] Stopped")
                return
            self._set_busy(False, f"[{index}] Graph failed")
            messagebox.showerror("Workflow Graph Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _run_single_ai_step(
        self,
        *,
        index: str,
        step_key: str,
        step_label: str,
        coro_factory: Callable[
            [Path, Callable[[str, str, bool], None]],
            Coroutine[Any, Any, dict[str, Any]],
        ],
        finish_handler: Callable[[dict[str, Any], ProblemFlowState], str],
        require_extension: bool = False,
    ) -> None:
        if self._busy or not self.current_contest:
            messagebox.showinfo(
                "Busy",
                "Wait for the current operation to finish before running this step.",
            )
            return
        if require_extension and not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Connect the browser extension first before fetching Codeforces submissions.",
            )
            return
        contest = self.current_contest
        prob = next((p for p in contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        prob_dir = self._ensure_problem_dir_seeded(contest, prob, flow)

        step_rec = next((s for s in flow.steps if s.key == step_key), None)
        if step_rec is None:
            step_rec = StepRecord(key=step_key, label=step_label)
            flow.steps.append(step_rec)

        step_rec.status = "running"
        step_rec.visits += 1
        step_rec.detail = f"Running {step_label}..."
        flow.overall_status = "running"
        flow.current_step_label = step_label
        flow.error = None
        flow.append_chat("step", step_label, f"Started {step_label}...")
        self._update_single_problem_row(index, flow.copy(), force_chat=True)

        self._set_busy(True, f"[{index}] {step_label}...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        last_emit = [0.0]

        def _on_chat(role: str, text: str, append: bool) -> None:
            def _apply() -> None:
                flow.append_chat(role, step_label, text, append_to_last=append)
                now = time.monotonic()
                if not append or (now - last_emit[0]) >= 0.06:
                    last_emit[0] = now
                    self._update_single_problem_row(index, flow.copy())

            self.root.after(0, _apply)

        t0 = time.perf_counter()
        coro = coro_factory(prob_dir, _on_chat)

        def _ok(result: dict[str, Any]) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            elapsed = int((time.perf_counter() - t0) * 1000)
            summary = finish_handler(result, flow)

            step_rec.status = "done"
            step_rec.duration_ms = elapsed
            step_rec.detail = summary
            flow.overall_status = "done"
            flow.current_step_label = f"Completed ({summary})"
            flow.append_chat("step", step_label, f"Done ({elapsed} ms): {summary}")
            save_problem_step_cache(contest.contest_id, prob_dir, flow)
            self._update_single_problem_row(index, flow.copy(), force_chat=True)
            self._set_busy(False, f"[{index}] {summary}")

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            elapsed = int((time.perf_counter() - t0) * 1000)
            if isinstance(exc, TaskCancelledError):
                step_rec.status = "failed"
                step_rec.duration_ms = elapsed
                step_rec.detail = "Stopped by user"
                flow.overall_status = "failed"
                flow.current_step_label = f"Stopped at {step_label}"
                flow.append_chat("error", step_label, "Stopped by user")
                save_problem_step_cache(contest.contest_id, prob_dir, flow)
                self._update_single_problem_row(index, flow.copy(), force_chat=True)
                self._set_busy(False, f"[{index}] Stopped")
                return
            if isinstance(exc, SkipStep):
                step_rec.status = "skipped"
                step_rec.duration_ms = elapsed
                step_rec.detail = str(exc)
                flow.overall_status = "done"
                flow.current_step_label = f"Skipped {step_label}"
                flow.append_chat("step", step_label, f"Skipped: {exc}")
                save_problem_step_cache(contest.contest_id, prob_dir, flow)
                self._update_single_problem_row(index, flow.copy(), force_chat=True)
                self._set_busy(False, f"[{index}] Skipped {step_label}")
                return

            step_rec.status = "failed"
            step_rec.duration_ms = elapsed
            step_rec.detail = str(exc)
            flow.overall_status = "failed"
            flow.error = str(exc)
            flow.current_step_label = f"Failed at {step_label}"
            flow.append_chat("error", step_label, f"Failed: {exc}")
            self._update_single_problem_row(index, flow.copy(), force_chat=True)
            self._set_busy(False, f"[{index}] {step_label} failed")
            messagebox.showerror(f"{step_label} Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _on_tree_click(self, event: tk.Event[Any]) -> None:
        region = self.problems_tree.identify("region", event.x, event.y)
        col = self.problems_tree.identify_column(event.x)
        row_id = self.problems_tree.identify_row(event.y)
        if region != "cell" or not row_id:
            return
        self.problems_tree.selection_set(row_id)
        self.problems_tree.focus(row_id)
        if col == "#1":
            self._toggle_problem_index(row_id)
        else:
            self._open_problem_detail(row_id)

    def _on_tree_enter(self, _event: tk.Event[Any]) -> None:
        sel = self.problems_tree.selection()
        if sel:
            self._open_problem_detail(sel[0])

    def _on_tree_space(self, _event: tk.Event[Any]) -> None:
        sel = self.problems_tree.selection()
        if sel:
            self._toggle_problem_index(sel[0])

    def _select_all(self) -> None:
        if self._busy or not self.current_contest:
            return
        self.selected_indices = {p.index for p in self.current_contest.problems}
        self._rebuild_flows()
        self._refresh_problem_tree()

    def _select_none(self) -> None:
        if self._busy or not self.current_contest:
            return
        self.selected_indices.clear()
        self._rebuild_flows()
        self._refresh_problem_tree()

    def _browse_output(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.output_var.get() or ".")
        if chosen:
            self.output_var.set(chosen)
            self._initial_output_str = chosen
            self._output_dir_modified = True
            self.save_app_config()
            if self.current_contest and not self._busy:
                self._rebuild_flows()
                self._refresh_problem_tree()

    def _open_output_folder(self) -> None:
        if self.last_dump_dir is not None:
            target = self.last_dump_dir
        elif self.current_contest is not None:
            target = self.runtime.dumper.contest_output_dir(
                self.current_contest, self._current_output_dir()
            )
        else:
            target = self._current_output_dir()
        target.mkdir(parents=True, exist_ok=True)
        open_local_path(target, self.root)

    def _open_options_dialog(self) -> None:
        self.show_page("settings")

    def _show_attachments_dialog(self) -> None:
        self.show_page("contest")
        self._refresh_inline_attachments()
        self._attachments_visible = not self._attachments_visible
        if self._attachments_visible:
            self.attachments_drawer.pack(fill="x", pady=(10, 0))
        else:
            self.attachments_drawer.pack_forget()

    def _on_dump_clicked(self) -> None:
        if self._busy:
            return
        if not self.current_contest:
            messagebox.showwarning(
                "Nothing Detected", "Detect a contest or gym first before dumping."
            )
            return
        if not self.selected_indices and not (
            self.dump_options.download_attachments and self.current_contest.attachments
        ):
            messagebox.showwarning(
                "No Problems Selected", "Select at least one problem to dump."
            )
            return
        if not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Connect the browser extension before dumping.",
            )
            return

        out_dir = self._current_output_dir()
        self._set_busy(True, "Starting problem-by-problem dump...")
        self.progress.configure(mode="determinate", value=0)

        def _on_progress(msg: str, done: int, total: int) -> None:
            pct = int((done / max(1, total)) * 100)

            def _apply(text: str = msg, progress_pct: int = pct) -> None:
                self.progress.configure(value=progress_pct)
                self.status_label.configure(text=text[:42])

            self.root.after(0, _apply)

        def _on_problem_update(idx: str, flow: ProblemFlowState) -> None:
            def _apply(p_idx: str = idx, p_flow: ProblemFlowState = flow) -> None:
                self._update_single_problem_row(p_idx, p_flow)

            self.root.after(0, _apply)

        coro = self.runtime.dumper.dump_contest(
            self.current_contest,
            out_dir,
            selected_indices=set(self.selected_indices),
            options=self.dump_options,
            extra_steps=self._extra_steps(),
            on_progress=_on_progress,
            on_problem_update=_on_problem_update,
        )

        def _ok(dump_path: Path) -> None:
            self.last_dump_dir = dump_path
            self.progress.configure(value=100)
            self._set_busy(False, f"Saved to {dump_path}")
            messagebox.showinfo(
                "Dump Complete", f"Saved contest dump to:\n{dump_path}"
            )

        def _err(exc: Exception) -> None:
            self._set_busy(False, "Dump failed")
            if isinstance(exc, ExtensionNotConnectedError):
                messagebox.showerror(
                    "Disconnected", "Browser extension disconnected during dump."
                )
            else:
                messagebox.showerror("Dump Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _on_close(self) -> None:
        for win in list(self._popout_windows.values()):
            with contextlib.suppress(tk.TclError):
                win.win.destroy()
        self._popout_windows.clear()
        self.detail_windows.clear()
        self.runtime.stop()
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0


def launch_gui(host: str = "127.0.0.1", port: int = 8765) -> int:
    app = CodeforcesDumperApp(host=host, port=port)
    return app.run()
