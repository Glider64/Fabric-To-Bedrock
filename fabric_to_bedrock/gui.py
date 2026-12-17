"""Modern Tkinter desktop GUI for Fabric-to-Bedrock converter and Modrinth integration."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .cli import collect_jar_paths
from .geyser_mapper import convert_fabric_mods
from .jar_inspector import analyze_fabric_jar
from .models import CompatibilityTier, ConversionMode, ConversionResult, ModAnalysis
from .modrinth import (
    ModrinthSearchHit,
    download_from_mrpack,
    download_modrinth_mod,
    search_modrinth_fabric,
)

# Dark slate theme palette
_BG = "#141821"
_CARD = "#1C2230"
_SURFACE = "#252D3F"
_BORDER = "#334155"
_TEXT = "#E2E8F0"
_MUTED = "#94A3B8"
_ACCENT = "#3B82F6"
_ACCENT_HOVER = "#2563EB"
_SUCCESS = "#22C55E"
_SUCCESS_HOVER = "#16A34A"

_TIER_COLORS: dict[CompatibilityTier, str] = {
    CompatibilityTier.SERVER_ONLY_COMPATIBLE: "#4ADE80",
    CompatibilityTier.ASSETS_CONVERTIBLE: "#38BDF8",
    CompatibilityTier.PARTIAL_CUSTOM_LOGIC: "#FBBF24",
    CompatibilityTier.CLIENT_ONLY_UNSUPPORTED: "#F87171",
}


def _apply_theme(root: tk.Tk | tk.Toplevel) -> None:
    root.configure(bg=_BG)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=_BG, foreground=_TEXT, fieldbackground=_SURFACE, font=("Segoe UI", 9))
    style.configure("TFrame", background=_BG)
    style.configure("Card.TFrame", background=_CARD)
    style.configure(
        "TLabelframe",
        background=_CARD,
        foreground=_TEXT,
        bordercolor=_BORDER,
        relief="solid",
        borderwidth=1,
    )
    style.configure("TLabelframe.Label", background=_CARD, foreground="#93C5FD", font=("Segoe UI", 9, "bold"))
    style.configure("TLabel", background=_BG, foreground=_TEXT)
    style.configure("Card.TLabel", background=_CARD, foreground=_TEXT)
    style.configure("Muted.TLabel", background=_BG, foreground=_MUTED)
    style.configure("CardMuted.TLabel", background=_CARD, foreground=_MUTED)
    style.configure("Title.TLabel", background=_BG, foreground="#F8FAFC", font=("Segoe UI", 14, "bold"))
    style.configure("Badge.TLabel", background=_SURFACE, foreground="#93C5FD", padding=(8, 3), font=("Segoe UI", 8, "bold"))

    style.configure(
        "TButton",
        background=_SURFACE,
        foreground=_TEXT,
        bordercolor=_BORDER,
        padding=(10, 5),
        relief="flat",
    )
    style.map("TButton", background=[("active", "#334155"), ("disabled", "#1E2433")], foreground=[("disabled", "#64748B")])

    style.configure(
        "Accent.TButton",
        background=_ACCENT,
        foreground="#FFFFFF",
        font=("Segoe UI", 9, "bold"),
        padding=(12, 6),
    )
    style.map("Accent.TButton", background=[("active", _ACCENT_HOVER), ("disabled", "#1E3A8A")])

    style.configure(
        "Success.TButton",
        background=_SUCCESS,
        foreground="#0F172A",
        font=("Segoe UI", 9, "bold"),
        padding=(12, 6),
    )
    style.map("Success.TButton", background=[("active", _SUCCESS_HOVER), ("disabled", "#14532D")])

    style.configure("TEntry", fieldbackground=_SURFACE, foreground=_TEXT, insertcolor=_TEXT, bordercolor=_BORDER)
    style.configure("TRadiobutton", background=_CARD, foreground=_TEXT)
    style.map("TRadiobutton", background=[("active", _CARD)])

    style.configure(
        "Treeview",
        background=_CARD,
        fieldbackground=_CARD,
        foreground=_TEXT,
        rowheight=26,
        bordercolor=_BORDER,
    )
    style.configure(
        "Treeview.Heading",
        background=_SURFACE,
        foreground="#CBD5E1",
        font=("Segoe UI", 9, "bold"),
        relief="flat",
    )
    style.map("Treeview", background=[("selected", "#1D4ED8")], foreground=[("selected", "#FFFFFF")])

    style.configure("TNotebook", background=_BG, bordercolor=_BORDER)
    style.configure("TNotebook.Tab", background=_SURFACE, foreground=_MUTED, padding=(12, 5))
    style.map("TNotebook.Tab", background=[("selected", _CARD)], foreground=[("selected", "#FFFFFF")])

    style.configure("TProgressbar", background=_ACCENT, troughcolor=_SURFACE, bordercolor=_BORDER)


class ModrinthDialog(tk.Toplevel):
    """Dialog to search Modrinth Fabric mods or download directly by URL/slug."""

    def __init__(
        self,
        parent: tk.Tk,
        download_dir: Path,
        on_downloaded: object,
    ) -> None:
        super().__init__(parent)
        self.title("Add Fabric Mods from Modrinth")
        self.geometry("820x520")
        self.minsize(680, 420)
        self.transient(parent)
        self.grab_set()
        self.configure(bg=_BG)

        self.download_dir = download_dir
        self.on_downloaded = on_downloaded
        self.hits_by_slug: dict[str, ModrinthSearchHit] = {}
        self.dialog_queue: queue.Queue[tuple[str, object]] = queue.Queue()

        self.query_var = tk.StringVar()
        self.mc_ver_var = tk.StringVar()
        self.url_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Search Modrinth or paste a mod URL / slug.")

        self._build()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(100, self._poll)

    def _build(self) -> None:
        pad = {"padx": 12, "pady": 6}

        url_frame = ttk.LabelFrame(
            self,
            text="Direct URL or Slug (e.g. https://modrinth.com/mod/fabric-api or sodium)",
            padding=10,
        )
        url_frame.pack(fill="x", **pad)
        url_entry = ttk.Entry(url_frame, textvariable=self.url_var)
        url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        url_entry.bind("<Return>", lambda _e: self._download_url())
        self.dl_url_btn = ttk.Button(
            url_frame,
            text="Download URL / Slug",
            style="Accent.TButton",
            command=self._download_url,
        )
        self.dl_url_btn.pack(side="left")

        search_frame = ttk.LabelFrame(self, text="Search Modrinth (Fabric Mods)", padding=10)
        search_frame.pack(fill="both", expand=True, **pad)

        top = ttk.Frame(search_frame, style="Card.TFrame")
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Query:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        q_entry = ttk.Entry(top, textvariable=self.query_var)
        q_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        q_entry.bind("<Return>", lambda _e: self._search())
        q_entry.focus_set()
        ttk.Label(top, text="MC Version (optional):", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(top, textvariable=self.mc_ver_var, width=12).pack(side="left", padx=(0, 10))
        self.search_btn = ttk.Button(top, text="Search", style="Accent.TButton", command=self._search)
        self.search_btn.pack(side="left")

        tree_wrap = ttk.Frame(search_frame, style="Card.TFrame")
        tree_wrap.pack(fill="both", expand=True)
        cols = ("slug", "title", "env", "downloads", "desc")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="extended")
        for col, title, width in (
            ("slug", "Slug", 130),
            ("title", "Title", 160),
            ("env", "Client / Server", 125),
            ("downloads", "Downloads", 90),
            ("desc", "Description", 250),
        ):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor="w")
        yscroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self._download_selected())

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=12, pady=(2, 12))
        self.dl_sel_btn = ttk.Button(
            bottom,
            text="Download Selected & Add",
            style="Success.TButton",
            command=self._download_selected,
        )
        self.dl_sel_btn.pack(side="left")
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=140)
        self.progress.pack(side="right", padx=(10, 0))
        ttk.Label(bottom, textvariable=self.status_var, style="Muted.TLabel").pack(side="right")

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.search_btn.configure(state=state)
        self.dl_url_btn.configure(state=state)
        self.dl_sel_btn.configure(state=state)
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _search(self) -> None:
        query = self.query_var.get().strip()
        mc_ver = self.mc_ver_var.get().strip() or None
        if not query:
            messagebox.showwarning("Empty Query", "Enter a mod name to search on Modrinth.", parent=self)
            return
        self._set_busy(True)
        self.status_var.set("Searching Modrinth...")

        def worker() -> None:
            try:
                hits = search_modrinth_fabric(query, mc_version=mc_ver, limit=30)
                self.dialog_queue.put(("hits", hits))
            except Exception as exc:
                self.dialog_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _download_url(self) -> None:
        ref = self.url_var.get().strip()
        mc_ver = self.mc_ver_var.get().strip() or None
        if not ref:
            messagebox.showwarning("Empty Input", "Paste a Modrinth URL or project slug.", parent=self)
            return
        self._download_refs([ref], mc_ver)

    def _download_selected(self) -> None:
        sel = list(self.tree.selection())
        if not sel:
            messagebox.showwarning("Nothing Selected", "Select one or more mods from the search results.", parent=self)
            return
        mc_ver = self.mc_ver_var.get().strip() or None
        self._download_refs(sel, mc_ver)

    def _download_refs(self, refs: list[str], mc_ver: str | None) -> None:
        self._set_busy(True)
        self.status_var.set(f"Downloading {len(refs)} mod(s) from Modrinth...")
        dl_dir = self.download_dir

        def worker() -> None:
            downloaded: list[tuple[Path, str]] = []
            try:
                for r in refs:
                    jp, resolved = download_modrinth_mod(r, dl_dir, mc_version=mc_ver)
                    downloaded.append((jp, f"{resolved.filename} (v{resolved.version_number})"))
                self.dialog_queue.put(("downloaded", downloaded))
            except Exception as exc:
                self.dialog_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.dialog_queue.get_nowait()
                if kind == "hits":
                    hits: list[ModrinthSearchHit] = payload  # type: ignore[assignment]
                    for item in self.tree.get_children():
                        self.tree.delete(item)
                    self.hits_by_slug.clear()
                    for h in hits:
                        self.hits_by_slug[h.slug] = h
                        self.tree.insert(
                            "",
                            "end",
                            iid=h.slug,
                            values=(
                                h.slug,
                                h.title,
                                f"{h.client_side} / {h.server_side}",
                                f"{h.downloads:,}",
                                h.description,
                            ),
                        )
                    self.status_var.set(f"Found {len(hits)} Fabric mod(s). Double-click to download.")
                    self._set_busy(False)
                elif kind == "downloaded":
                    items: list[tuple[Path, str]] = payload  # type: ignore[assignment]
                    self._set_busy(False)
                    self.status_var.set(f"Downloaded {len(items)} mod(s).")
                    self.on_downloaded(items)  # type: ignore[operator]
                    self.destroy()
                    return
                elif kind == "error":
                    self._set_busy(False)
                    self.status_var.set("Error occurred.")
                    messagebox.showerror("Modrinth Error", str(payload), parent=self)
        except queue.Empty:
            pass
        self.after(100, self._poll)


class FabricToBedrockApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Fabric-to-Bedrock Converter & Geyser Compatibility Studio")
        self.root.geometry("1040x760")
        self.root.minsize(880, 640)
        _apply_theme(self.root)

        self.selected_jars: list[Path] = []
        self.analyses_by_mod: dict[str, ModAnalysis] = {}
        self.last_result: ConversionResult | None = None
        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()

        self.output_dir_var = tk.StringVar(value=str(Path.home() / "FabricToBedrockOutput"))
        self.pack_name_var = tk.StringVar(value="FabricToBedrockPack")
        self.mode_var = tk.StringVar(value=ConversionMode.GEYSER_PACK.value)
        self.status_var = tk.StringVar(value="Ready. Add local .jar/.mrpack files or search Modrinth.")
        self.stats_badge_var = tk.StringVar(value="Mods queued: 0")

        self._build_ui()
        self.root.after(100, self._poll_queue)

    def _build_ui(self) -> None:
        pad = {"padx": 14, "pady": 6}

        # Header banner
        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=14, pady=(12, 4))
        left_hdr = ttk.Frame(header)
        left_hdr.pack(side="left", fill="x", expand=True)
        ttk.Label(left_hdr, text="Fabric-to-Bedrock Studio", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            left_hdr,
            text="Analyze Fabric mods, convert textures/models/sounds for Geyser + Floodgate, or export .mcaddon packs.",
            style="Muted.TLabel",
        ).pack(anchor="w")
        ttk.Label(header, textvariable=self.stats_badge_var, style="Badge.TLabel").pack(side="right", anchor="center")

        # 1. Input mods frame
        top_frame = ttk.LabelFrame(self.root, text="1. Mod Sources (.jar, mods folder, .mrpack, or Modrinth)", padding=10)
        top_frame.pack(fill="x", **pad)

        btn_row = ttk.Frame(top_frame, style="Card.TFrame")
        btn_row.pack(fill="x", pady=(0, 8))
        ttk.Button(btn_row, text="Add .jar / .mrpack...", command=self._add_jars).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Add Mods Folder...", command=self._add_folder).pack(side="left", padx=(0, 6))
        ttk.Button(
            btn_row,
            text="Add from Modrinth...",
            style="Accent.TButton",
            command=self._open_modrinth,
        ).pack(side="left", padx=(0, 12))
        ttk.Button(btn_row, text="Remove Selected", command=self._remove_selected_jars).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Clear All", command=self._clear_jars).pack(side="left")

        list_wrap = ttk.Frame(top_frame, style="Card.TFrame")
        list_wrap.pack(fill="x")
        self.jar_listbox = tk.Listbox(
            list_wrap,
            height=4,
            selectmode="extended",
            bg=_SURFACE,
            fg=_TEXT,
            selectbackground="#1D4ED8",
            selectforeground="#FFFFFF",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            font=("Consolas", 9),
        )
        list_scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.jar_listbox.yview)
        self.jar_listbox.configure(yscrollcommand=list_scroll.set)
        self.jar_listbox.pack(side="left", fill="x", expand=True)
        list_scroll.pack(side="right", fill="y")
        self.jar_listbox.bind("<Delete>", lambda _e: self._remove_selected_jars())

        # 2. Settings frame
        opt_frame = ttk.LabelFrame(self.root, text="2. Export Mode & Output Settings", padding=10)
        opt_frame.pack(fill="x", **pad)

        row1 = ttk.Frame(opt_frame, style="Card.TFrame")
        row1.pack(fill="x", pady=3)
        ttk.Label(row1, text="Mode:", width=14, style="Card.TLabel").pack(side="left")
        ttk.Radiobutton(
            row1,
            text="Geyser + Floodgate (.mcpack + Geyser Mappings) [Recommended]",
            variable=self.mode_var,
            value=ConversionMode.GEYSER_PACK.value,
        ).pack(side="left", padx=(0, 16))
        ttk.Radiobutton(
            row1,
            text="Standalone .mcaddon (Assets + Simple Items/Blocks/Recipes)",
            variable=self.mode_var,
            value=ConversionMode.STANDALONE_MCADDON.value,
        ).pack(side="left")

        row2 = ttk.Frame(opt_frame, style="Card.TFrame")
        row2.pack(fill="x", pady=(6, 2))
        ttk.Label(row2, text="Pack Name:", width=14, style="Card.TLabel").pack(side="left")
        ttk.Entry(row2, textvariable=self.pack_name_var, width=28).pack(side="left", padx=(0, 16))
        ttk.Label(row2, text="Output Folder:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(row2, textvariable=self.output_dir_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(row2, text="Browse...", command=self._browse_output).pack(side="left")

        # 3. Action bar
        action_frame = ttk.Frame(self.root)
        action_frame.pack(fill="x", padx=14, pady=6)
        self.analyze_btn = ttk.Button(action_frame, text="Analyze Compatibility", command=self._run_analyze)
        self.analyze_btn.pack(side="left", padx=(0, 8))
        self.convert_btn = ttk.Button(
            action_frame,
            text="Analyze & Convert",
            style="Success.TButton",
            command=self._run_convert,
        )
        self.convert_btn.pack(side="left", padx=(0, 8))
        ttk.Button(action_frame, text="Open Output Folder", command=self._open_output).pack(side="left", padx=(0, 8))
        self.open_report_btn = ttk.Button(
            action_frame,
            text="Open Report",
            command=self._open_report,
            state="disabled",
        )
        self.open_report_btn.pack(side="left", padx=(0, 8))
        self.open_checklist_btn = ttk.Button(
            action_frame,
            text="Open Checklist",
            command=self._open_checklist,
            state="disabled",
        )
        self.open_checklist_btn.pack(side="left")

        self.progress = ttk.Progressbar(action_frame, mode="indeterminate", length=140)
        self.progress.pack(side="right", padx=(10, 0))
        ttk.Label(action_frame, textvariable=self.status_var, style="Muted.TLabel").pack(side="right")

        # 4. Split results & inspector tabs
        paned = ttk.PanedWindow(self.root, orient="vertical")
        paned.pack(fill="both", expand=True, padx=14, pady=(2, 12))

        table_frame = ttk.LabelFrame(
            paned,
            text="Compatibility Matrix (Click a mod row to inspect warnings & assets)",
            padding=8,
        )
        tree_wrap = ttk.Frame(table_frame, style="Card.TFrame")
        tree_wrap.pack(fill="both", expand=True)
        columns = ("mod_id", "name", "version", "tier", "assets", "mixins")
        self.tree = ttk.Treeview(tree_wrap, columns=columns, show="headings", height=7)
        for col, title, width in (
            ("mod_id", "Mod ID", 140),
            ("name", "Name", 180),
            ("version", "Version", 95),
            ("tier", "Compatibility Tier", 220),
            ("assets", "Textures / Models", 135),
            ("mixins", "Mixins (C / All / S)", 130),
        ):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor="w")
        for tier, color in _TIER_COLORS.items():
            self.tree.tag_configure(tier.value, foreground=color)

        t_scroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=t_scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        t_scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select_mod)
        paned.add(table_frame, weight=1)

        notebook = ttk.Notebook(paned)

        # Tab 1: Mod Inspector
        inspector_tab = ttk.Frame(notebook, style="Card.TFrame", padding=6)
        self.inspector_text = scrolledtext.ScrolledText(
            inspector_tab,
            height=9,
            wrap="word",
            state="disabled",
            bg=_CARD,
            fg=_TEXT,
            insertbackground=_TEXT,
            borderwidth=0,
            font=("Segoe UI", 9),
        )
        self.inspector_text.tag_configure("heading", foreground="#93C5FD", font=("Segoe UI", 10, "bold"))
        self.inspector_text.tag_configure("warn", foreground="#FBBF24")
        self.inspector_text.tag_configure("note", foreground="#4ADE80")
        self.inspector_text.tag_configure("fix", foreground="#38BDF8")
        self.inspector_text.pack(fill="both", expand=True)
        notebook.add(inspector_tab, text="Mod Inspector")

        # Tab 2: Conversion Log
        log_tab = ttk.Frame(notebook, style="Card.TFrame", padding=6)
        self.log_text = scrolledtext.ScrolledText(
            log_tab,
            height=9,
            wrap="word",
            state="disabled",
            bg=_CARD,
            fg=_TEXT,
            insertbackground=_TEXT,
            borderwidth=0,
            font=("Consolas", 9),
        )
        self.log_text.pack(fill="both", expand=True)
        notebook.add(log_tab, text="Activity Log")

        # Tab 3: Geyser Setup Guide
        guide_tab = ttk.Frame(notebook, style="Card.TFrame", padding=10)
        self.guide_text = scrolledtext.ScrolledText(
            guide_tab,
            height=9,
            wrap="word",
            state="disabled",
            bg=_CARD,
            fg=_TEXT,
            borderwidth=0,
            font=("Segoe UI", 9),
        )
        self.guide_text.pack(fill="both", expand=True)
        self._set_guide_text(
            "Geyser + Floodgate Setup Guide:\n"
            "1. Install Fabric Loader + Fabric API + Geyser-Fabric + Floodgate-Fabric on your Java server.\n"
            "2. Run 'Analyze & Convert' in Geyser mode to produce your <PackName>.mcpack.\n"
            "3. Copy <PackName>.mcpack into your server's config/Geyser-Fabric/packs/ folder.\n"
            "4. Check geyser_mappings/*.json and conversion_report.md for custom items, blocks, and any client-only GUI warnings.\n"
            "5. Restart the Fabric server so Bedrock players automatically receive the resource pack on join."
        )
        notebook.add(guide_tab, text="Geyser Setup Guide")

        self.notebook = notebook
        paned.add(notebook, weight=1)

    def _set_guide_text(self, text: str) -> None:
        self.guide_text.configure(state="normal")
        self.guide_text.delete("1.0", "end")
        self.guide_text.insert("1.0", text)
        self.guide_text.configure(state="disabled")

    def _append_log(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {text}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _refresh_badge(self) -> None:
        self.stats_badge_var.set(f"Mods queued: {len(self.selected_jars)}")

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.analyze_btn.configure(state=state)
        self.convert_btn.configure(state=state)
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _add_jars(self) -> None:
        files = filedialog.askopenfilenames(
            title="Select Fabric .jar or Modrinth .mrpack File(s)",
            filetypes=[
                ("Fabric Mods / Modrinth Packs", "*.jar *.mrpack"),
                ("Java Archives", "*.jar"),
                ("Modrinth Modpacks", "*.mrpack"),
                ("All Files", "*.*"),
            ],
        )
        mrpacks: list[Path] = []
        added = 0
        for f in files:
            p = Path(f)
            if p.suffix.lower() == ".mrpack":
                mrpacks.append(p)
            elif p not in self.selected_jars:
                self.selected_jars.append(p)
                self.jar_listbox.insert("end", f"{p.name}   —   {p.parent}")
                added += 1
        if added:
            self._append_log(f"Added {added} local .jar file(s).")
            self._refresh_badge()

        if mrpacks:
            self._set_busy(True)
            self.status_var.set("Downloading mods from .mrpack...")
            dl_dir = Path(self.output_dir_var.get()) / "modrinth_downloads"

            def worker() -> None:
                added_items: list[tuple[Path, str]] = []
                try:
                    for mp in mrpacks:
                        for jp in download_from_mrpack(mp, dl_dir):
                            added_items.append((jp, f"{jp.name} (from {mp.name})"))
                    self.ui_queue.put(("jars_added", added_items))
                except Exception as exc:
                    self.ui_queue.put(("error", str(exc)))

            threading.Thread(target=worker, daemon=True).start()

    def _open_modrinth(self) -> None:
        dl_dir = Path(self.output_dir_var.get()) / "modrinth_downloads"

        def on_done(items: list[tuple[Path, str]]) -> None:
            self._register_downloaded_jars(items)

        ModrinthDialog(self.root, download_dir=dl_dir, on_downloaded=on_done)

    def _register_downloaded_jars(self, items: list[tuple[Path, str]]) -> None:
        added = 0
        for p, label in items:
            if p not in self.selected_jars:
                self.selected_jars.append(p)
                self.jar_listbox.insert("end", f"{p.name}   —   {p.parent}")
                added += 1
            self._append_log(f"[Modrinth] Ready: {label}")
        self._refresh_badge()
        self.status_var.set(f"Added {added} mod(s) from Modrinth.")

    def _add_folder(self) -> None:
        folder = filedialog.askdirectory(title="Select Fabric Mods Folder")
        if not folder:
            return
        jars = collect_jar_paths([Path(folder)])
        added = 0
        for p in jars:
            if p not in self.selected_jars:
                self.selected_jars.append(p)
                self.jar_listbox.insert("end", f"{p.name}   —   {p.parent}")
                added += 1
        self._refresh_badge()
        self._append_log(f"Added {added} .jar file(s) from {folder}.")
        self.status_var.set(f"Added {added} .jar file(s) from folder.")

    def _remove_selected_jars(self) -> None:
        indices = list(self.jar_listbox.curselection())
        if not indices:
            return
        for idx in reversed(indices):
            self.jar_listbox.delete(idx)
            del self.selected_jars[idx]
        self._refresh_badge()
        self.status_var.set(f"Removed {len(indices)} mod(s).")

    def _clear_jars(self) -> None:
        self.selected_jars.clear()
        self.jar_listbox.delete(0, "end")
        self._refresh_badge()
        self.status_var.set("Cleared mod list.")

    def _browse_output(self) -> None:
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_dir_var.set(folder)

    def _open_output(self) -> None:
        out_dir = Path(self.output_dir_var.get())
        out_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(out_dir)  # type: ignore[attr-defined]

    def _open_report(self) -> None:
        if self.last_result and self.last_result.report_markdown_path and os.name == "nt":
            os.startfile(self.last_result.report_markdown_path)  # type: ignore[attr-defined]

    def _open_checklist(self) -> None:
        if self.last_result and os.name == "nt":
            checklist = self.last_result.output_dir / "server_deployment_checklist.md"
            if checklist.exists():
                os.startfile(checklist)  # type: ignore[attr-defined]

    def _populate_tree(self, analyses: list[ModAnalysis]) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.analyses_by_mod.clear()
        for a in analyses:
            self.analyses_by_mod[a.metadata.mod_id] = a
            assets_summary = f"{len(a.textures)} tex / {len(a.item_models) + len(a.block_models)} mdl"
            mixins_summary = (
                f"{a.findings.client_mixins} / {a.findings.common_mixins} / {a.findings.server_mixins}"
            )
            self.tree.insert(
                "",
                "end",
                iid=a.metadata.mod_id,
                tags=(a.findings.tier.value,),
                values=(
                    a.metadata.mod_id,
                    a.metadata.name,
                    a.metadata.version,
                    a.findings.tier.value,
                    assets_summary,
                    mixins_summary,
                ),
            )
        if analyses:
            first_id = analyses[0].metadata.mod_id
            self.tree.selection_set(first_id)
            self._show_inspector(analyses[0])

    def _show_inspector(self, a: ModAnalysis) -> None:
        self.inspector_text.configure(state="normal")
        self.inspector_text.delete("1.0", "end")
        self.inspector_text.insert(
            "end",
            f"{a.metadata.name} ({a.metadata.mod_id} v{a.metadata.version})\n",
            "heading",
        )
        self.inspector_text.insert(
            "end",
            f"Tier: {a.findings.tier.value}   |   Environment: {a.metadata.environment}   |   Classes: {a.class_count}\n",
        )
        self.inspector_text.insert(
            "end",
            f"Mixins: {a.findings.client_mixins} client, {a.findings.common_mixins} common, {a.findings.server_mixins} server\n",
        )
        self.inspector_text.insert(
            "end",
            f"Assets: {len(a.textures)} textures ({len(a.mcmeta_files)} animated), "
            f"{len(a.item_models)} items, {len(a.block_models)} block models, "
            f"{len(a.blockstates)} blockstates, {len(a.sound_files)} sounds, "
            f"{len(a.recipe_files)} recipes, {len(a.loot_table_files)} loot tables\n\n",
        )
        if a.findings.notes:
            for note in a.findings.notes:
                self.inspector_text.insert("end", f"  [OK]  {note}\n", "note")
        if a.findings.warnings:
            for warn in a.findings.warnings:
                self.inspector_text.insert("end", f"  [!]   {warn}\n", "warn")
        if a.findings.recommendations:
            self.inspector_text.insert("end", "\nRecommended Fixes / Bridges:\n", "heading")
            for rec in a.findings.recommendations:
                self.inspector_text.insert("end", f"  [FIX] {rec}\n", "fix")
        self.inspector_text.configure(state="disabled")

    def _on_select_mod(self, _event: object) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        a = self.analyses_by_mod.get(sel[0])
        if a:
            self._show_inspector(a)
            self.notebook.select(0)

    def _run_analyze(self) -> None:
        if not self.selected_jars:
            messagebox.showwarning("No Mods Selected", "Add at least one Fabric .jar or Modrinth mod first.")
            return
        self._set_busy(True)
        self.status_var.set("Analyzing Fabric mods...")
        jars = list(self.selected_jars)

        def worker() -> None:
            results: list[ModAnalysis] = []
            logs: list[str] = []
            for jp in jars:
                try:
                    results.append(analyze_fabric_jar(jp))
                except ValueError as exc:
                    logs.append(f"[SKIP] {jp.name}: {exc}")
            self.ui_queue.put(("analyzed", (results, logs)))

        threading.Thread(target=worker, daemon=True).start()

    def _run_convert(self) -> None:
        if not self.selected_jars:
            messagebox.showwarning("No Mods Selected", "Add at least one Fabric .jar or Modrinth mod first.")
            return
        self._set_busy(True)
        self.status_var.set("Analyzing and converting...")
        jars = list(self.selected_jars)
        out_dir = Path(self.output_dir_var.get())
        pack_name = self.pack_name_var.get().strip() or "FabricToBedrockPack"
        mode = ConversionMode(self.mode_var.get())

        def worker() -> None:
            valid: list[Path] = []
            skip_logs: list[str] = []
            for jp in jars:
                try:
                    analyze_fabric_jar(jp)
                    valid.append(jp)
                except ValueError as exc:
                    skip_logs.append(f"[SKIP] {jp.name}: {exc}")

            if not valid:
                self.ui_queue.put(("error", "No valid Fabric mods found in the selected .jar files."))
                return

            try:
                res = convert_fabric_mods(
                    jar_paths=valid,
                    output_dir=out_dir,
                    mode=mode,
                    pack_name=pack_name,
                )
                res.logs = skip_logs + res.logs
                self.ui_queue.put(("converted", res))
            except Exception as exc:
                self.ui_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "analyzed":
                    analyses, logs = payload  # type: ignore[misc]
                    self._populate_tree(analyses)
                    for line in logs:
                        self._append_log(line)
                    self._append_log(f"Analysis complete: {len(analyses)} Fabric mod(s) inspected.")
                    self.status_var.set(f"Analyzed {len(analyses)} mod(s).")
                    self._set_busy(False)
                elif kind == "converted":
                    res: ConversionResult = payload  # type: ignore[assignment]
                    self.last_result = res
                    self._populate_tree(res.analyses)
                    for line in res.logs:
                        self._append_log(line)
                    if res.mcpack_path:
                        self._append_log(f"Created .mcpack: {res.mcpack_path}")
                    if res.mcaddon_path:
                        self._append_log(f"Created .mcaddon: {res.mcaddon_path}")
                    if res.report_markdown_path:
                        self._append_log(f"Report saved: {res.report_markdown_path}")
                        self.open_report_btn.configure(state="normal")
                    if (res.output_dir / "server_deployment_checklist.md").exists():
                        self.open_checklist_btn.configure(state="normal")
                    if res.bridge_dir:
                        self._append_log(f"Floodgate/Cumulus bridge template: {res.bridge_dir}")
                    self.stats_badge_var.set(
                        f"Mods: {len(res.analyses)} | Tex: {res.converted_textures} "
                        f"(Anim: {res.converted_animations}) | Items: {res.converted_items} | "
                        f"Blocks: {res.converted_blocks} | Entities: {res.converted_entities}"
                    )
                    self.status_var.set("Conversion complete!")
                    self._set_busy(False)
                    messagebox.showinfo(
                        "Conversion Complete",
                        f"Finished converting {len(res.analyses)} mod(s).\n"
                        f"Textures: {res.converted_textures} (Animated: {res.converted_animations})\n"
                        f"Items: {res.converted_items}, Blocks: {res.converted_blocks}, Entities: {res.converted_entities}\n"
                        f"Recipes: {res.converted_recipes}, Loot Tables: {res.converted_loot_tables}\n\n"
                        f"Output: {res.output_dir}",
                    )
                elif kind == "jars_added":
                    items: list[tuple[Path, str]] = payload  # type: ignore[assignment]
                    self._register_downloaded_jars(items)
                    self._set_busy(False)
                elif kind == "error":
                    self._set_busy(False)
                    self.status_var.set("Error occurred.")
                    messagebox.showerror("Error", str(payload))
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)


def launch_gui() -> None:
    root = tk.Tk()
    FabricToBedrockApp(root)
    root.mainloop()
