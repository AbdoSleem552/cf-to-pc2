from __future__ import annotations

import contextlib
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Literal

from pc2_bridge import verify_pc2_contest_load
from pc2_bridge.cdp import sanitize_cdp_short_name

from ..problem_db import ProblemDatabase, ProblemDBEntry, add_problem_from_url_to_db
from .theme import PALETTE, make_button, open_local_path


def _db_entry_tree_row(entry: ProblemDBEntry, *, selected: bool) -> tuple[Any, ...]:
    mark = "[✓]" if selected else "[ ]"
    ready_label = (
        "Ready"
        if entry.pc2_ready
        else (entry.readiness_note[:32] or "Incomplete")
    )
    if entry.problem_type == "float_tolerance" and entry.float_epsilon is not None:
        ptype_label = f"float ({entry.float_epsilon:g})"
    else:
        ptype_label = entry.problem_type
    tests_label = (
        f"{entry.has_ans_count}/{entry.testcase_count}"
        if entry.problem_type in {"standard", "float_tolerance"}
        else str(entry.testcase_count)
    )
    return (
        mark,
        entry.title,
        ptype_label,
        tests_label,
        ready_label,
        entry.source_url or "(local)",
    )


class ProblemDBPage(tk.Frame):
    """Single-window page to manage the problem database and build importable PC^2 CDP contests."""

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, bg=PALETTE["bg"])
        self.app = app
        self._busy_task = False
        self._entries_by_id: dict[str, ProblemDBEntry] = {}
        self._selected_order: list[str] = []
        self._last_cdp_config_dir: Path | None = None
        self._last_export_root: Path | None = None

        self._build_ui()
        self.refresh_entries()

    @property
    def db(self) -> ProblemDatabase:
        return self.app.problem_db

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=PALETTE["bg"], padx=26, pady=16)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=PALETTE["bg"])
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col,
            text="Problem DB & PC² Contest Builder",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 16, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text=(
                "Store problems with their source URL and all PC² tests/checkers, "
                "then assemble an importable multi-problem PC² contest."
            ),
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        hdr_actions = tk.Frame(header, bg=PALETTE["bg"])
        hdr_actions.pack(side="right")

        self.count_pill = tk.Label(
            hdr_actions,
            text="0 problems",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.count_pill.pack(side="left", padx=(0, 8))

        make_button(
            hdr_actions,
            "Import dumps/",
            self._on_import_dumps,
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        make_button(
            hdr_actions,
            "Add Local Folder...",
            self._on_add_local_folder,
            padx=10,
            pady=4,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 6))

        make_button(
            hdr_actions,
            "Open DB Folder",
            lambda: open_local_path(self.db.db_dir, self),
            padx=10,
            pady=4,
            font=("Segoe UI", 8),
        ).pack(side="left")

        tk.Frame(self, bg=PALETTE["border"], height=1).pack(fill="x")

        # Add Problem by Source URL card
        add_card = tk.Frame(
            self,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=16,
            pady=10,
        )
        add_card.pack(fill="x", padx=26, pady=(12, 10))

        add_row = tk.Frame(add_card, bg=PALETTE["card"])
        add_row.pack(fill="x")

        tk.Label(
            add_row,
            text="Source Problem URL",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9, "bold"),
            width=16,
            anchor="w",
        ).pack(side="left")

        self.add_url_var = tk.StringVar()
        url_entry = tk.Entry(
            add_row,
            textvariable=self.add_url_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 9),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        url_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        url_entry.bind("<Return>", lambda _e: self._on_add_from_url())

        self.add_url_btn = make_button(
            add_row,
            "+ Add & Prepare for PC²",
            self._on_add_from_url,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
            fg="#ffffff",
            padx=12,
            pady=5,
            font=("Segoe UI", 8, "bold"),
        )
        self.add_url_btn.pack(side="left", padx=(0, 6))

        make_button(
            add_row,
            "Save Active Problem",
            self._on_save_active_problem,
            padx=10,
            pady=5,
            font=("Segoe UI", 8),
        ).pack(side="left")

        self.add_status_lbl = tk.Label(
            add_card,
            text=f"DB Folder: {self.db.db_dir}",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.add_status_lbl.pack(fill="x", pady=(6, 0))

        # Split Workspace: DB Table (left) + Contest Builder (right)
        split = tk.PanedWindow(
            self,
            orient="horizontal",
            bg=PALETTE["border"],
            sashwidth=1,
            sashrelief="flat",
            bd=0,
            showhandle=False,
        )
        split.pack(fill="both", expand=True, padx=26, pady=(0, 16))

        left_pane = tk.Frame(split, bg=PALETTE["bg"], padx=2)
        right_pane = tk.Frame(split, bg=PALETTE["bg"], padx=10)
        split.add(left_pane, minsize=460, stretch="always")
        split.add(right_pane, minsize=360, width=430)

        self._build_db_list_pane(left_pane)
        self._build_contest_builder_pane(right_pane)

    def _build_db_list_pane(self, parent: tk.Misc) -> None:
        filter_row = tk.Frame(parent, bg=PALETTE["bg"])
        filter_row.pack(fill="x", pady=(0, 8))

        tk.Label(
            filter_row,
            text="Search",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_a: self.refresh_entries())
        tk.Entry(
            filter_row,
            textvariable=self.search_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Segoe UI", 9),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        ).pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))

        self.type_filter_var = tk.StringVar(value="All")
        type_combo = ttk.Combobox(
            filter_row,
            textvariable=self.type_filter_var,
            values=(
                "All",
                "standard",
                "float_tolerance",
                "custom_checker",
                "interactive",
                "communication",
                "output_only",
            ),
            state="readonly",
            width=15,
            style="Dark.TCombobox",
            font=("Segoe UI", 8),
        )
        type_combo.pack(side="left", padx=(0, 6))
        type_combo.bind("<<ComboboxSelected>>", lambda _e: self.refresh_entries())

        make_button(
            filter_row, "Refresh", self.refresh_entries, padx=9, pady=4, font=("Segoe UI", 8)
        ).pack(side="left")

        table_card = tk.Frame(
            parent,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=4,
            pady=4,
        )
        table_card.pack(fill="both", expand=True)

        cols = ("selected", "title", "ptype", "tests", "ready", "source")
        self.db_tree = ttk.Treeview(
            table_card,
            columns=cols,
            show="headings",
            style="Dark.Treeview",
            selectmode="browse",
        )
        col_defs: tuple[tuple[str, str, int, Literal["center", "w"], bool], ...] = (
            ("selected", "✓", 36, "center", False),
            ("title", "Problem Title", 170, "w", True),
            ("ptype", "Type", 105, "center", False),
            ("tests", "Tests", 60, "center", False),
            ("ready", "PC² Status", 110, "w", False),
            ("source", "Source Link", 190, "w", True),
        )
        for cid, heading, width, anchor, stretch in col_defs:
            self.db_tree.heading(cid, text=heading)
            self.db_tree.column(cid, width=width, anchor=anchor, stretch=stretch)

        self.db_tree.tag_configure("ready", foreground=PALETTE["success"])
        self.db_tree.tag_configure("incomplete", foreground=PALETTE["warn"])

        scroll = ttk.Scrollbar(table_card, orient="vertical", command=self.db_tree.yview)
        self.db_tree.configure(yscrollcommand=scroll.set)
        self.db_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.db_tree.bind("<Button-1>", self._on_db_tree_click)
        self.db_tree.bind("<Double-1>", lambda _e: self._toggle_focused_entry())
        self.db_tree.bind("<space>", lambda _e: self._toggle_focused_entry())

        row_actions = tk.Frame(parent, bg=PALETTE["bg"])
        row_actions.pack(fill="x", pady=(8, 0))

        make_button(
            row_actions,
            "Toggle Select",
            self._toggle_focused_entry,
            padx=9,
            pady=4,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 6))
        make_button(
            row_actions,
            "Open Entry Folder",
            self._open_focused_folder,
            padx=9,
            pady=4,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 6))
        make_button(
            row_actions,
            "Open Source Link",
            self._open_focused_source,
            padx=9,
            pady=4,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 6))
        make_button(
            row_actions,
            "Remove",
            self._remove_focused_entry,
            padx=9,
            pady=4,
            font=("Segoe UI", 8),
        ).pack(side="right")

    def _build_contest_builder_pane(self, parent: tk.Misc) -> None:
        meta_card = tk.Frame(
            parent,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        meta_card.pack(fill="x", pady=(0, 10))

        tk.Label(
            meta_card,
            text="PC² CONTEST SETTINGS",
            bg=PALETTE["card"],
            fg=PALETTE["accent"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        def _make_field(
            label: str, default: str, width: int | None = None
        ) -> tuple[tk.Frame, tk.StringVar]:
            row = tk.Frame(meta_card, bg=PALETTE["card"])
            row.pack(fill="x", pady=3)
            tk.Label(
                row,
                text=label,
                bg=PALETTE["card"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8, "bold"),
                width=13,
                anchor="w",
            ).pack(side="left")
            var = tk.StringVar(value=default)
            ent = tk.Entry(
                row,
                textvariable=var,
                bg=PALETTE["surface"],
                fg=PALETTE["text"],
                insertbackground=PALETTE["text"],
                relief="flat",
                font=("Segoe UI", 9),
                highlightbackground=PALETTE["border"],
                highlightthickness=1,
                width=width or 20,
            )
            ent.pack(side="left", fill="x" if width is None else "none", expand=(width is None), ipady=3)
            return row, var

        _, self.contest_name_var = _make_field("Contest Name", "Custom PC^2 Contest")
        _, self.short_name_var = _make_field("Short Name", "CFPC2")

        self.duration_var = tk.StringVar(value="5:00:00")
        self.teams_var = tk.StringVar(value="20")
        self.judges_var = tk.StringVar(value="5")

        grid_row = tk.Frame(meta_card, bg=PALETTE["card"])
        grid_row.pack(fill="x", pady=4)
        for lbl_txt, grid_var in (
            ("Duration", self.duration_var),
            ("Teams", self.teams_var),
            ("Judges", self.judges_var),
        ):
            cell = tk.Frame(grid_row, bg=PALETTE["card"])
            cell.pack(side="left", fill="x", expand=True, padx=(0, 6))
            tk.Label(
                cell,
                text=lbl_txt,
                bg=PALETTE["card"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            ).pack(anchor="w")
            tk.Entry(
                cell,
                textvariable=grid_var,
                bg=PALETTE["surface"],
                fg=PALETTE["text"],
                insertbackground=PALETTE["text"],
                relief="flat",
                font=("Consolas", 9),
                highlightbackground=PALETTE["border"],
                highlightthickness=1,
                width=8,
            ).pack(fill="x", ipady=3)

        exp_row = tk.Frame(meta_card, bg=PALETTE["card"])
        exp_row.pack(fill="x", pady=(6, 4))
        tk.Label(
            exp_row,
            text="Export Folder",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
            width=13,
            anchor="w",
        ).pack(side="left")
        default_export = self.db.db_dir.parent / "pc2_contests" / "cfpc2"
        self.export_dir_var = tk.StringVar(value=str(default_export))
        tk.Entry(
            exp_row,
            textvariable=self.export_dir_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 8),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        ).pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 6))
        make_button(
            exp_row, "...", self._browse_export_dir, padx=7, pady=2, font=("Segoe UI", 8)
        ).pack(side="left")

        opts_row = tk.Frame(meta_card, bg=PALETTE["card"])
        opts_row.pack(fill="x", pady=(4, 0))
        self.include_subs_var = tk.BooleanVar(value=True)
        self.create_zip_var = tk.BooleanVar(value=True)
        for text, var in (
            ("Include AC/WA submissions", self.include_subs_var),
            ("Also build .zip", self.create_zip_var),
        ):
            tk.Checkbutton(
                opts_row,
                text=text,
                variable=var,
                bg=PALETTE["card"],
                fg=PALETTE["text"],
                selectcolor=PALETTE["surface"],
                activebackground=PALETTE["card"],
                activeforeground=PALETTE["text"],
                font=("Segoe UI", 8),
            ).pack(side="left", padx=(0, 10))

        # Ordered Selected Problems Card
        sel_card = tk.Frame(
            parent,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        sel_card.pack(fill="both", expand=True, pady=(0, 8))

        sel_hdr = tk.Frame(sel_card, bg=PALETTE["card"])
        sel_hdr.pack(fill="x", pady=(0, 6))
        self.selected_hdr_lbl = tk.Label(
            sel_hdr,
            text="SELECTED FOR CONTEST (0)",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
        )
        self.selected_hdr_lbl.pack(side="left")

        make_button(
            sel_hdr, "Clear", self._clear_selected, padx=7, pady=1, font=("Segoe UI", 8)
        ).pack(side="right")

        self.sel_tree = ttk.Treeview(
            sel_card,
            columns=("letter", "title", "ptype"),
            show="headings",
            style="Dark.Treeview",
            selectmode="browse",
            height=6,
        )
        sel_col_defs: tuple[tuple[str, str, int, Literal["center", "w"], bool], ...] = (
            ("letter", "#", 36, "center", False),
            ("title", "Problem", 180, "w", True),
            ("ptype", "Type", 96, "center", False),
        )
        for cid, heading, width, anchor, stretch in sel_col_defs:
            self.sel_tree.heading(cid, text=heading)
            self.sel_tree.column(cid, width=width, anchor=anchor, stretch=stretch)
        self.sel_tree.pack(fill="both", expand=True)

        order_bar = tk.Frame(sel_card, bg=PALETTE["card"])
        order_bar.pack(fill="x", pady=(6, 0))
        make_button(
            order_bar, "▲ Up", lambda: self._move_selected(-1), padx=8, pady=2, font=("Segoe UI", 8)
        ).pack(side="left", padx=(0, 4))
        make_button(
            order_bar, "▼ Down", lambda: self._move_selected(1), padx=8, pady=2, font=("Segoe UI", 8)
        ).pack(side="left", padx=(0, 4))
        make_button(
            order_bar, "✕ Remove", self._remove_selected_from_contest, padx=8, pady=2, font=("Segoe UI", 8)
        ).pack(side="left")

        # Export CTA buttons + Status
        cta_row = tk.Frame(parent, bg=PALETTE["bg"])
        cta_row.pack(fill="x")

        self.generate_btn = make_button(
            cta_row,
            "Generate PC² Contest (CDP)",
            self._on_generate_contest,
            bg=PALETTE["success"],
            hover_bg=PALETTE["success_hover"],
            fg="#ffffff",
            padx=12,
            pady=6,
            font=("Segoe UI", 9, "bold"),
        )
        self.generate_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.verify_btn = make_button(
            cta_row,
            "Verify in PC²",
            self._on_verify_in_pc2,
            padx=10,
            pady=6,
            font=("Segoe UI", 8, "bold"),
        )
        self.verify_btn.pack(side="left", padx=(0, 6))

        make_button(
            cta_row,
            "Open Folder",
            self._open_last_export,
            padx=10,
            pady=6,
            font=("Segoe UI", 8),
        ).pack(side="left")

        self.export_status_lbl = tk.Label(
            parent,
            text="Select problems from the DB to assemble a PC² CDP contest.",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
            wraplength=410,
        )
        self.export_status_lbl.pack(fill="x", pady=(6, 0))

    def sync_from_app(self) -> None:
        self.refresh_entries()

    def refresh_entries(self) -> None:
        search = self.search_var.get() if hasattr(self, "search_var") else ""
        ptype = self.type_filter_var.get() if hasattr(self, "type_filter_var") else "All"
        all_entries = self.db.list_entries()
        self._entries_by_id = {e.id: e for e in all_entries}
        self._selected_order = [
            eid for eid in self._selected_order if eid in self._entries_by_id
        ]

        filtered = self.db.list_entries(search=search, problem_type=ptype)
        for item in self.db_tree.get_children():
            self.db_tree.delete(item)
        for entry in filtered:
            tag = "ready" if entry.pc2_ready else "incomplete"
            self.db_tree.insert(
                "",
                "end",
                iid=entry.id,
                values=_db_entry_tree_row(
                    entry, selected=(entry.id in self._selected_order)
                ),
                tags=(tag,),
            )

        ready_cnt = sum(1 for e in all_entries if e.pc2_ready)
        self.count_pill.configure(
            text=f"{len(all_entries)} problems ({ready_cnt} PC² ready)"
        )
        self.add_status_lbl.configure(text=f"DB Folder: {self.db.db_dir}")
        self._refresh_selected_tree()

    def _refresh_selected_tree(self) -> None:
        for item in self.sel_tree.get_children():
            self.sel_tree.delete(item)
        for idx, eid in enumerate(self._selected_order):
            entry = self._entries_by_id.get(eid)
            if entry is None:
                continue
            letter = chr(ord("A") + idx) if idx < 26 else f"P{idx + 1}"
            self.sel_tree.insert(
                "",
                "end",
                iid=eid,
                values=(letter, entry.title, entry.problem_type),
            )
        self.selected_hdr_lbl.configure(
            text=f"SELECTED FOR CONTEST ({len(self._selected_order)})"
        )

    def _on_db_tree_click(self, event: tk.Event[Any]) -> None:
        region = self.db_tree.identify("region", event.x, event.y)
        col = self.db_tree.identify_column(event.x)
        row_id = self.db_tree.identify_row(event.y)
        if region != "cell" or not row_id:
            return
        self.db_tree.selection_set(row_id)
        self.db_tree.focus(row_id)
        if col == "#1":
            self.toggle_entry_selection(row_id)

    def toggle_entry_selection(self, entry_id: str) -> None:
        if entry_id not in self._entries_by_id:
            return
        if entry_id in self._selected_order:
            self._selected_order.remove(entry_id)
        else:
            self._selected_order.append(entry_id)
        self.refresh_entries()

    def _toggle_focused_entry(self) -> None:
        sel = self.db_tree.selection()
        if sel:
            self.toggle_entry_selection(sel[0])

    def _move_selected(self, delta: int) -> None:
        sel = self.sel_tree.selection()
        if not sel:
            return
        eid = sel[0]
        if eid not in self._selected_order:
            return
        idx = self._selected_order.index(eid)
        nxt = idx + delta
        if 0 <= nxt < len(self._selected_order):
            self._selected_order[idx], self._selected_order[nxt] = (
                self._selected_order[nxt],
                self._selected_order[idx],
            )
            self._refresh_selected_tree()
            self.sel_tree.selection_set(eid)

    def _remove_selected_from_contest(self) -> None:
        sel = self.sel_tree.selection()
        if sel and sel[0] in self._selected_order:
            self._selected_order.remove(sel[0])
            self.refresh_entries()

    def _clear_selected(self) -> None:
        self._selected_order.clear()
        self.refresh_entries()

    def _open_focused_folder(self) -> None:
        sel = self.db_tree.selection()
        if not sel:
            return
        entry = self._entries_by_id.get(sel[0])
        if entry is not None:
            open_local_path(entry.entry_dir(self.db.db_dir), self)

    def _open_focused_source(self) -> None:
        sel = self.db_tree.selection()
        if not sel:
            return
        entry = self._entries_by_id.get(sel[0])
        if entry is None or not entry.source_url:
            messagebox.showinfo("Source URL", "This entry has no source URL.", parent=self)
            return
        webbrowser.open(entry.source_url)

    def _remove_focused_entry(self) -> None:
        sel = self.db_tree.selection()
        if not sel:
            return
        eid = sel[0]
        entry = self._entries_by_id.get(eid)
        if entry is None:
            return
        if not messagebox.askyesno(
            "Remove Problem",
            f"Remove '{entry.title}' from your Problem DB?",
            parent=self,
        ):
            return
        self.db.remove_entry(eid, delete_files=True)
        if eid in self._selected_order:
            self._selected_order.remove(eid)
        self.refresh_entries()

    def _on_import_dumps(self) -> None:
        dumps_root = self.app._current_output_dir()
        added = self.db.import_from_dumps_dir(dumps_root)
        self.refresh_entries()
        self.add_status_lbl.configure(
            text=f"Imported {len(added)} problem(s) from {dumps_root}",
            fg=PALETTE["success"] if added else PALETTE["warn"],
        )

    def _on_save_active_problem(self) -> None:
        saved = self.app.save_active_or_selected_to_db(use_selected_only=False)
        self.refresh_entries()
        if saved:
            for e in saved:
                if e.id not in self._selected_order:
                    self._selected_order.append(e.id)
            self.refresh_entries()
            self.add_status_lbl.configure(
                text=f"Saved {', '.join(e.title for e in saved)} to Problem DB.",
                fg=PALETTE["success"],
            )

    def _on_add_local_folder(self) -> None:
        chosen = filedialog.askdirectory(
            title="Select Prepared Problem Directory",
            initialdir=str(self.app._current_output_dir()),
            parent=self,
        )
        if not chosen:
            return
        src_url = self.add_url_var.get().strip()
        try:
            entry = self.db.add_from_problem_dir(Path(chosen), source_url=src_url)
        except (OSError, ValueError, FileNotFoundError) as exc:
            messagebox.showerror("Add Problem Error", str(exc), parent=self)
            return
        if entry.id not in self._selected_order:
            self._selected_order.append(entry.id)
        self.refresh_entries()
        self.add_status_lbl.configure(
            text=f"Added '{entry.title}' ({entry.readiness_note})",
            fg=PALETTE["success"] if entry.pc2_ready else PALETTE["warn"],
        )

    def _on_add_from_url(self) -> None:
        raw_url = self.add_url_var.get().strip()
        if not raw_url:
            messagebox.showinfo(
                "Missing Problem Link",
                "Paste a Codeforces problem URL (e.g. https://codeforces.com/contest/.../problem/A).",
                parent=self,
            )
            return
        if not self.app.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Connect the browser extension first so Codeforces pages can be fetched.",
                parent=self,
            )
            return
        if self._busy_task or self.app._busy:
            messagebox.showinfo("Busy", "Wait for the running task to finish.", parent=self)
            return

        self._set_busy(True, "Fetching problem and preparing PC^2 files...")
        extra_steps = self.app._extra_steps()
        dump_opts = self.app.dump_options
        work_out = self.app._current_output_dir()

        def _on_progress(msg: str) -> None:
            def _apply(text: str = msg) -> None:
                self.add_status_lbl.configure(text=text[:110], fg=PALETTE["blue"])

            self.after(0, _apply)

        async def _run() -> ProblemDBEntry:
            return await add_problem_from_url_to_db(
                self.app.runtime.dumper,
                self.db,
                raw_url,
                work_output_dir=work_out,
                extra_steps=extra_steps,
                options=dump_opts,
                on_progress=_on_progress,
            )

        def _ok(entry: ProblemDBEntry) -> None:
            self._set_busy(False)
            if entry.id not in self._selected_order:
                self._selected_order.append(entry.id)
            self.refresh_entries()
            self.add_status_lbl.configure(
                text=f"Added '{entry.title}' to DB — {entry.readiness_note}",
                fg=PALETTE["success"] if entry.pc2_ready else PALETTE["warn"],
            )

        def _err(exc: Exception) -> None:
            self._set_busy(False)
            self.add_status_lbl.configure(text=f"Error: {exc}", fg=PALETTE["error"])
            messagebox.showerror("Add Problem from Link Error", str(exc), parent=self)

        self.app.runtime.submit(_run(), self.app.root, _ok, _err)

    def _browse_export_dir(self) -> None:
        chosen = filedialog.askdirectory(
            title="Select Export Folder for PC^2 CDP Contest",
            initialdir=str(self.db.db_dir.parent),
            parent=self,
        )
        if chosen:
            short = sanitize_cdp_short_name(self.short_name_var.get(), "cfpc2")
            self.export_dir_var.set(str(Path(chosen) / short))

    def _resolve_export_dir(self) -> Path:
        raw = self.export_dir_var.get().strip()
        base_parent = self.db.db_dir.parent
        if not raw:
            short = sanitize_cdp_short_name(
                self.short_name_var.get() or self.contest_name_var.get(), "cfpc2"
            )
            p = base_parent / "pc2_contests" / short
            self.export_dir_var.set(str(p))
            return p
        p = Path(raw)
        return p if p.is_absolute() else (base_parent / p)

    def _on_generate_contest(self) -> None:
        if not self._selected_order:
            messagebox.showinfo(
                "No Problems Selected",
                "Select one or more PC^2-ready problems from the Problem DB table.",
                parent=self,
            )
            return
        export_dir = self._resolve_export_dir()
        with contextlib.suppress(ValueError):
            teams = int(self.teams_var.get() or "20")
        if "teams" not in locals():
            teams = 20
        try:
            judges = int(self.judges_var.get() or "5")
        except ValueError:
            judges = 5

        try:
            res = self.db.build_pc2_contest(
                list(self._selected_order),
                export_dir,
                contest_name=self.contest_name_var.get().strip() or "Custom PC^2 Contest",
                short_name=self.short_name_var.get().strip() or "CFPC2",
                duration=self.duration_var.get().strip() or "5:00:00",
                team_count=max(1, teams),
                judge_count=max(1, judges),
                include_submissions=bool(self.include_subs_var.get()),
                create_zip=bool(self.create_zip_var.get()),
            )
        except (ValueError, KeyError, FileNotFoundError, OSError, RuntimeError) as exc:
            messagebox.showerror("Generate PC^2 Contest Error", str(exc), parent=self)
            return

        self._last_export_root = export_dir
        self._last_cdp_config_dir = Path(res["config_dir"])
        zip_note = f"\nZIP: {res['zip_path']}" if res.get("zip_path") else ""
        self.export_status_lbl.configure(
            text=(
                f"Generated {res['problem_count']} problem(s) in {res['config_dir']}{zip_note}\n"
                f"Import directly in PC^2 via: pc2server --load \"{res['config_dir']}\" or Admin -> Load CDP."
            ),
            fg=PALETTE["success"],
        )

    def _on_verify_in_pc2(self) -> None:
        if self._last_cdp_config_dir is None or not (self._last_cdp_config_dir / "contest.yaml").is_file():
            candidate = self._resolve_export_dir() / "config"
            if (candidate / "contest.yaml").is_file():
                self._last_cdp_config_dir = candidate
            else:
                self._on_generate_contest()
                if self._last_cdp_config_dir is None:
                    return
        cdp_cfg = self._last_cdp_config_dir
        pc2_path = self.app._pc2_override_path()
        self._set_busy(True, "Booting PC^2 to verify contest import...")

        async def _run() -> list[str]:
            import asyncio

            return await asyncio.to_thread(
                verify_pc2_contest_load,
                cdp_cfg,
                pc2_dir=pc2_path,
            )

        def _ok(loaded: list[str]) -> None:
            self._set_busy(False)
            self.export_status_lbl.configure(
                text=f"PC^2 import verified ({len(loaded)} problem(s)): " + ", ".join(loaded[:8]),
                fg=PALETTE["success"],
            )

        def _err(exc: Exception) -> None:
            self._set_busy(False)
            self.export_status_lbl.configure(
                text=f"PC^2 import verification failed: {exc}",
                fg=PALETTE["error"],
            )
            messagebox.showerror("PC^2 Verification Failed", str(exc), parent=self)

        self.app.runtime.submit(_run(), self.app.root, _ok, _err)

    def _open_last_export(self) -> None:
        target = self._last_export_root or self._resolve_export_dir()
        open_local_path(target, self)

    def _set_busy(self, busy: bool, status_text: str | None = None) -> None:
        self._busy_task = busy
        state: Literal["normal", "disabled"] = "disabled" if busy else "normal"
        self.add_url_btn.configure(state=state)
        self.generate_btn.configure(state=state)
        self.verify_btn.configure(state=state)
        if status_text:
            self.add_status_lbl.configure(text=status_text, fg=PALETTE["blue"])
