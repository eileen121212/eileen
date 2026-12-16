"""홈택스 합계표 일괄 저장 - 화면 (tkinter)."""
from __future__ import annotations

import importlib
import importlib.util
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import __version__
from .clients import Client, bizno_valid, digits, export_clients, format_bizno, import_clients, load_clients, save_clients
from .certs import find_certs, has_cert
from .engine import Engine, StopRequested, check_hometax_dir, find_node, load_modules, node_bin_ok
from .exporter import QueryResult, RunExporter
from .periods import PERIOD_NAMES, build_periods, default_period
from .storage import APP_DIR, CLIENTS_FILE, TARGET_NAMES, load_settings, save_settings

NAVY = "#1F3864"
FONT = ("맑은 고딕", 10) if sys.platform == "win32" else ("TkDefaultFont", 10)
BOLD = (FONT[0], 10, "bold")
# 모듈 이름 → pip 패키지 이름 (hometax-py 가 쓰는 것 포함)
REQUIRED = {"openpyxl": "openpyxl", "requests": "requests", "cryptography": "cryptography", "pypdf": "pypdf"}


def missing_packages() -> list[str]:
    importlib.invalidate_caches()
    return [pkg for mod, pkg in REQUIRED.items() if importlib.util.find_spec(mod) is None]


def console_python() -> str:
    """지금 이 프로그램을 돌리는 바로 그 파이썬 (pythonw.exe 면 옆의 python.exe)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


STATUS_COLORS = {"자료있음": "#1a7f37", "자료없음": "#666666", "확인필요": "#b35900", "오류": "#c62828"}


def open_path(p: Path) -> None:
    if sys.platform == "win32":
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


class ClientDialog(simpledialog.Dialog):
    def __init__(self, parent, title, client: Client | None = None):
        self.client = client
        self.result_client: Client | None = None
        super().__init__(parent, title)

    def body(self, master):
        ttk.Label(master, text="상호").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Label(master, text="사업자번호").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Label(master, text="비고").grid(row=2, column=0, sticky="w", pady=3)
        self.e_name, self.e_biz, self.e_memo = (ttk.Entry(master, width=32) for _ in range(3))
        for i, e in enumerate((self.e_name, self.e_biz, self.e_memo)):
            e.grid(row=i, column=1, padx=6, pady=3)
        if self.client:
            self.e_name.insert(0, self.client.name)
            self.e_biz.insert(0, self.client.bizno_fmt)
            self.e_memo.insert(0, self.client.memo)
        return self.e_name

    def validate(self):
        b = digits(self.e_biz.get())
        if len(b) != 10:
            messagebox.showwarning("확인", "사업자번호 10자리를 입력하세요.", parent=self)
            return False
        if not bizno_valid(b) and not messagebox.askyesno(
                "확인", "사업자번호 검증번호가 맞지 않습니다. 그래도 저장할까요?", parent=self):
            return False
        return True

    def apply(self):
        b = digits(self.e_biz.get())
        self.result_client = Client(self.e_name.get().strip() or b, b, self.e_memo.get().strip(),
                                    self.client.selected if self.client else True)


class LoginDialog(simpledialog.Dialog):
    """비밀번호는 이 프로그램이 켜져 있는 동안 메모리에만 둔다."""

    def __init__(self, parent, fields: list[tuple[str, str]]):
        self.fields = fields
        self.values: dict[str, str] | None = None
        super().__init__(parent, "홈택스 로그인 정보")

    def body(self, master):
        ttk.Label(master, text="비밀번호는 저장되지 않습니다. 프로그램을 끄면 지워집니다.").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.entries = {}
        for i, (key, label) in enumerate(self.fields, 1):
            ttk.Label(master, text=label).grid(row=i, column=0, sticky="w", pady=3)
            e = ttk.Entry(master, show="*", width=28)
            e.grid(row=i, column=1, padx=6, pady=3)
            self.entries[key] = e
        return next(iter(self.entries.values()))

    def validate(self):
        first = self.fields[0][0]
        if not self.entries[first].get():
            messagebox.showwarning("확인", f"{self.fields[0][1]}을(를) 입력하세요.", parent=self)
            return False
        return True

    def apply(self):
        self.values = {k: e.get() for k, e in self.entries.items()}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"홈택스 합계표 일괄 저장 v{__version__}")
        self.geometry("1180x760")
        self.minsize(1000, 640)
        self.option_add("*Font", FONT)
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Treeview", rowheight=24)
        style.configure("Big.TButton", font=(FONT[0], 12, "bold"), padding=8)

        self.settings = load_settings()
        self.clients: list[Client] = load_clients(CLIENTS_FILE)
        self.secrets: dict[str, str] = {}
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.engine: Engine | None = None
        self.worker: threading.Thread | None = None
        self.exporter: RunExporter | None = None
        self.log_lines: list[str] = []
        self.counts = {}

        self._build_header()
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.nb = nb
        self.tab_run = ttk.Frame(nb, padding=8)
        self.tab_clients = ttk.Frame(nb, padding=8)
        self.tab_settings = ttk.Frame(nb, padding=12)
        nb.add(self.tab_run, text="  실행  ")
        nb.add(self.tab_clients, text="  거래처 관리  ")
        nb.add(self.tab_settings, text="  설정  ")
        self._build_run_tab()
        self._build_clients_tab()
        self._build_settings_tab()
        self.refresh_clients()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._poll)
        if check_hometax_dir(self.settings.get("hometax_dir", "")):
            self.after(400, lambda: (self.nb.select(self.tab_settings),
                                     self.log("먼저 [설정] 탭에서 hometax-py 폴더와 세무대리인 인증서를 지정하세요.")))

    # ================================================================ 머리글
    def _build_header(self):
        bar = tk.Frame(self, bg=NAVY, height=56)
        bar.pack(fill="x")
        tk.Label(bar, text="홈택스 합계표 일괄 저장", bg=NAVY, fg="white", font=(FONT[0], 15, "bold")).pack(
            side="left", padx=16, pady=10)
        tk.Label(bar, text="전자(세금)계산서 매출·매입 합계표 · 세무대리인 조회", bg=NAVY, fg="#C9D3E8",
                 font=FONT).pack(side="left", pady=10)

    # ================================================================ 실행 탭
    def _build_run_tab(self):
        left = ttk.Frame(self.tab_run, width=330)
        left.pack(side="left", fill="y", padx=(0, 10))
        right = ttk.Frame(self.tab_run)
        right.pack(side="left", fill="both", expand=True)

        # 1. 거래처
        f1 = ttk.LabelFrame(left, text=" 1. 조회 거래처 ", padding=8)
        f1.pack(fill="x", pady=(0, 6))
        self.lbl_sel = ttk.Label(f1, text="")
        self.lbl_sel.pack(side="left")
        ttk.Button(f1, text="거래처 관리", command=lambda: self.nb.select(self.tab_clients)).pack(side="right")

        # 2. 기간
        f2 = ttk.LabelFrame(left, text=" 2. 조회 기간 ", padding=8)
        f2.pack(fill="x", pady=6)
        dy, dp = default_period(date.today())
        this = date.today().year
        self.var_year = tk.StringVar(value=str(self.settings.get("year") or dy))
        self.var_period = tk.StringVar(value=self.settings.get("period") if self.settings.get("period") in PERIOD_NAMES else dp)
        row = ttk.Frame(f2)
        row.pack(fill="x")
        ttk.Combobox(row, textvariable=self.var_year, values=[str(y) for y in range(this + 1, this - 6, -1)],
                     width=6, state="readonly").pack(side="left")
        ttk.Label(row, text="년 ").pack(side="left")
        ttk.Combobox(row, textvariable=self.var_period, values=PERIOD_NAMES, width=20, state="readonly").pack(side="left")
        self.lbl_range = ttk.Label(f2, text="", foreground="#555")
        self.lbl_range.pack(anchor="w", pady=(6, 0))
        self.var_year.trace_add("write", lambda *_: self._update_range())
        self.var_period.trace_add("write", lambda *_: self._update_range())

        # 3. 대상
        f3 = ttk.LabelFrame(left, text=" 3. 조회 대상 ", padding=8)
        f3.pack(fill="x", pady=6)
        self.var_targets = {t: tk.BooleanVar(value=t in self.settings.get("targets", TARGET_NAMES)) for t in TARGET_NAMES}
        for i, t in enumerate(TARGET_NAMES):
            ttk.Checkbutton(f3, text=t, variable=self.var_targets[t]).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 12), pady=2)

        # 4. 저장
        f4 = ttk.LabelFrame(left, text=" 4. 저장 ", padding=8)
        f4.pack(fill="x", pady=6)
        r = ttk.Frame(f4)
        r.pack(fill="x")
        self.var_save_dir = tk.StringVar(value=self.settings.get("save_dir", ""))
        ttk.Entry(r, textvariable=self.var_save_dir, state="readonly").pack(side="left", fill="x", expand=True)
        ttk.Button(r, text="변경", width=6, command=self.choose_save_dir).pack(side="left", padx=(4, 0))
        self.var_per_client = tk.BooleanVar(value=self.settings.get("per_client_folder", True))
        self.var_pdf = tk.BooleanVar(value=self.settings.get("save_pdf", True))
        self.var_stmt = tk.BooleanVar(value=self.settings.get("pdf_statement", True))
        ttk.Checkbutton(f4, text="거래처별 폴더 나눠 저장", variable=self.var_per_client).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(f4, text="인쇄본(PDF) 저장", variable=self.var_pdf).pack(anchor="w")
        ttk.Checkbutton(f4, text="   └ 인쇄본에 거래처별 명세서 포함", variable=self.var_stmt).pack(anchor="w")
        ttk.Label(f4, text="엑셀(합계 금액)은 항상 저장됩니다.", foreground="#777").pack(anchor="w", pady=(4, 0))

        # 버튼
        self.btn_start = ttk.Button(left, text="시작", style="Big.TButton", command=self.start)
        self.btn_start.pack(fill="x", pady=(10, 4))
        b = ttk.Frame(left)
        b.pack(fill="x")
        self.btn_pause = ttk.Button(b, text="일시정지", command=self.toggle_pause, state="disabled")
        self.btn_pause.pack(side="left", fill="x", expand=True)
        self.btn_stop = ttk.Button(b, text="정지", command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.btn_open = ttk.Button(left, text="결과 폴더 열기", command=self.open_result, state="disabled")
        self.btn_open.pack(fill="x", pady=4)

        # 진행 상황
        top = ttk.LabelFrame(right, text=" 진행 상황 ", padding=8)
        top.pack(fill="x")
        pr = ttk.Frame(top)
        pr.pack(fill="x")
        self.progress = ttk.Progressbar(pr, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True)
        self.lbl_prog = ttk.Label(pr, text="0 / 0", width=12, anchor="e")
        self.lbl_prog.pack(side="left")
        self.lbl_now = ttk.Label(top, text="대기", foreground="#555")
        self.lbl_now.pack(anchor="w", pady=(4, 6))
        stats = ttk.Frame(top)
        stats.pack(fill="x")
        self.stat_labels = {}
        for i, key in enumerate(["전체", "자료있음", "자료없음", "확인필요", "오류"]):
            box = ttk.Frame(stats, relief="solid", borderwidth=1, padding=(10, 4))
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            stats.columnconfigure(i, weight=1)
            ttk.Label(box, text=key, foreground=STATUS_COLORS.get(key, "#333")).pack(anchor="w")
            lab = ttk.Label(box, text="0", font=(FONT[0], 18, "bold"), foreground=STATUS_COLORS.get(key, "#333"))
            lab.pack(anchor="w")
            self.stat_labels[key] = lab

        mid = ttk.LabelFrame(right, text=" 조회 결과 ", padding=6)
        mid.pack(fill="both", expand=True, pady=6)
        cols = ("상호", "구분", "기간", "매수", "공급가액", "세액", "결과", "비고")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=10)
        widths = (170, 110, 100, 60, 120, 100, 80, 260)
        for c, w in zip(cols, widths):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="e" if c in ("매수", "공급가액", "세액") else "w", stretch=c == "비고")
        for st, color in STATUS_COLORS.items():
            self.tree.tag_configure(st, foreground=color)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")

        bot = ttk.LabelFrame(right, text=" 작업 기록 ", padding=6)
        bot.pack(fill="both", expand=False)
        self.txt_log = tk.Text(bot, height=9, bg="#0F1B33", fg="#E6EDF7", insertbackground="white",
                               font=("Consolas", 9) if sys.platform == "win32" else ("TkFixedFont", 9), wrap="word")
        self.txt_log.pack(fill="both", expand=True)
        self._update_range()

    def _update_range(self):
        try:
            ps = build_periods(int(self.var_year.get()), self.var_period.get())
            self.lbl_range.config(text="조회기간: " + ", ".join(p.range_text() for p in ps))
        except Exception:
            self.lbl_range.config(text="")

    # ================================================================ 거래처 탭
    def _build_clients_tab(self):
        bar = ttk.Frame(self.tab_clients)
        bar.pack(fill="x", pady=(0, 6))
        for text, cmd in [("추가", self.add_client), ("수정", self.edit_client), ("삭제", self.delete_clients),
                          ("엑셀/CSV 불러오기", self.import_file), ("엑셀로 내보내기", self.export_file)]:
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 4))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
        for text, val in [("전체 선택", True), ("전체 해제", False)]:
            ttk.Button(bar, text=text, command=lambda v=val: self.select_all(v)).pack(side="left", padx=(0, 4))
        ttk.Button(bar, text="표시된 것만 선택", command=self.select_visible).pack(side="left")
        self.var_search = tk.StringVar()
        ttk.Entry(bar, textvariable=self.var_search, width=20).pack(side="right")
        ttk.Label(bar, text="검색 ").pack(side="right")
        self.var_search.trace_add("write", lambda *_: self.refresh_clients())

        cols = ("선택", "상호", "사업자번호", "비고", "번호검증")
        frame = ttk.Frame(self.tab_clients)
        frame.pack(fill="both", expand=True)
        self.ctree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="extended")
        for c, w in zip(cols, (50, 260, 130, 300, 80)):
            self.ctree.heading(c, text=c)
            self.ctree.column(c, width=w, anchor="center" if c in ("선택", "번호검증") else "w", stretch=c == "비고")
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.ctree.yview)
        self.ctree.configure(yscrollcommand=sb.set)
        self.ctree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.ctree.bind("<Button-1>", self._client_click)
        self.ctree.bind("<Double-1>", lambda e: self.edit_client())
        self.ctree.bind("<space>", lambda e: self._toggle_selected())
        ttk.Label(self.tab_clients, foreground="#666",
                  text="'선택' 칸을 누르거나 스페이스바로 조회 대상을 켜고 끕니다. 불러오기 파일은 '상호', '사업자번호' 머리글이 있으면 자동 인식합니다.").pack(anchor="w", pady=(6, 0))

    def _visible_clients(self) -> list[Client]:
        q = self.var_search.get().strip() if hasattr(self, "var_search") else ""
        if not q:
            return self.clients
        qd = digits(q)
        return [c for c in self.clients if q in c.name or q in c.memo or (qd and qd in c.bizno)]

    def refresh_clients(self):
        if hasattr(self, "ctree"):
            self.ctree.delete(*self.ctree.get_children())
            for c in self._visible_clients():
                self.ctree.insert("", "end", iid=c.bizno, values=(
                    "✔" if c.selected else "", c.name, c.bizno_fmt, c.memo, "정상" if bizno_valid(c.bizno) else "확인"))
        n = sum(c.selected for c in self.clients)
        self.lbl_sel.config(text=f"{len(self.clients)}곳 중 {n}곳 선택")

    def _save_clients(self):
        save_clients(CLIENTS_FILE, self.clients)
        self.refresh_clients()

    def _client_by_iid(self, iid) -> Client | None:
        return next((c for c in self.clients if c.bizno == iid), None)

    def _client_click(self, e):
        if self.ctree.identify_region(e.x, e.y) == "cell" and self.ctree.identify_column(e.x) == "#1":
            c = self._client_by_iid(self.ctree.identify_row(e.y))
            if c:
                c.selected = not c.selected
                self._save_clients()
                return "break"

    def _toggle_selected(self):
        for iid in self.ctree.selection():
            c = self._client_by_iid(iid)
            if c:
                c.selected = not c.selected
        sel = self.ctree.selection()
        self._save_clients()
        self.ctree.selection_set([i for i in sel if self.ctree.exists(i)])

    def add_client(self):
        d = ClientDialog(self, "거래처 추가")
        if d.result_client:
            if any(c.bizno == d.result_client.bizno for c in self.clients):
                messagebox.showinfo("확인", "이미 등록된 사업자번호입니다.")
                return
            self.clients.append(d.result_client)
            self._save_clients()

    def edit_client(self):
        sel = self.ctree.selection()
        c = self._client_by_iid(sel[0]) if sel else None
        if not c:
            return
        d = ClientDialog(self, "거래처 수정", c)
        if d.result_client:
            nc = d.result_client
            if nc.bizno != c.bizno and any(x.bizno == nc.bizno for x in self.clients):
                messagebox.showinfo("확인", "이미 등록된 사업자번호입니다.")
                return
            self.clients[self.clients.index(c)] = nc
            self._save_clients()

    def delete_clients(self):
        sel = set(self.ctree.selection())
        if sel and messagebox.askyesno("삭제", f"{len(sel)}곳을 삭제할까요?"):
            self.clients = [c for c in self.clients if c.bizno not in sel]
            self._save_clients()

    def import_file(self):
        path = filedialog.askopenfilename(title="거래처 파일", filetypes=[("엑셀/CSV", "*.xlsx *.xlsm *.csv"), ("모든 파일", "*.*")])
        if not path:
            return
        try:
            got = import_clients(Path(path))
        except Exception as e:
            messagebox.showerror("불러오기 실패", str(e))
            return
        known = {c.bizno for c in self.clients}
        new = [c for c in got if c.bizno not in known]
        self.clients.extend(new)
        self._save_clients()
        bad = sum(not bizno_valid(c.bizno) for c in new)
        messagebox.showinfo("불러오기", f"{len(got)}곳을 읽어 새로 {len(new)}곳을 추가했습니다."
                            + (f"\n사업자번호 검증이 맞지 않는 곳 {bad}곳 - '번호검증' 칸을 확인하세요." if bad else ""))

    def export_file(self):
        path = filedialog.asksaveasfilename(title="거래처 내보내기", defaultextension=".xlsx",
                                            initialfile="거래처목록.xlsx", filetypes=[("엑셀", "*.xlsx")])
        if path:
            export_clients(Path(path), self.clients)
            messagebox.showinfo("내보내기", "저장했습니다.")

    def select_all(self, value: bool):
        for c in self.clients:
            c.selected = value
        self._save_clients()

    def select_visible(self):
        vis = {c.bizno for c in self._visible_clients()}
        for c in self.clients:
            c.selected = c.bizno in vis
        self._save_clients()

    # ================================================================ 설정 탭
    def _build_settings_tab(self):
        bar = ttk.Frame(self.tab_settings)
        bar.pack(side="bottom", fill="x", pady=(8, 0))   # 먼저 배치해서 화면이 좁아도 항상 보이게
        t = ttk.Frame(self.tab_settings)
        t.pack(side="top", fill="both", expand=True)
        t.columnconfigure(1, weight=1)
        self.svars: dict[str, tk.Variable] = {}
        row = 0

        def section(text):
            nonlocal row
            ttk.Label(t, text=text, font=BOLD).grid(row=row, column=0, columnspan=3, sticky="w", pady=(12 if row else 0, 4))
            row += 1

        def entry(key, label, browse=None, hint="", extra=None):
            nonlocal row
            ttk.Label(t, text=label).grid(row=row, column=0, sticky="w", pady=3)
            v = tk.StringVar(value=str(self.settings.get(key) or ""))
            self.svars[key] = v
            ttk.Entry(t, textvariable=v).grid(row=row, column=1, sticky="ew", padx=6)
            if browse or extra:
                bx = ttk.Frame(t)
                bx.grid(row=row, column=2, sticky="w")
                if browse:
                    ttk.Button(bx, text="찾기", width=6, command=lambda: self._browse(v, browse)).pack(side="left")
                if extra:
                    ttk.Button(bx, text=extra[0], command=extra[1]).pack(side="left", padx=(4, 0))
            row += 1
            if hint:
                ttk.Label(t, text=hint, foreground="#777").grid(row=row, column=1, sticky="w", padx=6)
                row += 1

        section("조회 엔진 (hometax-py)")
        entry("hometax_dir", "hometax-py 폴더", "dir", "hometax.py 와 hometax_cli 폴더가 들어있는 폴더")
        entry("node_bin", "node 실행파일", "file", "비워두면 PATH 의 node 를 씁니다 (Node.js 18 이상)")
        self.lbl_env = ttk.Label(t, text="", foreground="#555", wraplength=520, justify="left")
        self.lbl_env.grid(row=row, column=1, columnspan=2, sticky="w", padx=6, pady=(4, 0))
        row += 1

        section("세무대리인 로그인")
        self.svars["login_mode"] = tk.StringVar(value=self.settings.get("login_mode", "cert"))
        mf = ttk.Frame(t)
        mf.grid(row=row, column=1, sticky="w", padx=6)
        ttk.Radiobutton(mf, text="공동인증서 파일", value="cert", variable=self.svars["login_mode"]).pack(side="left")
        ttk.Radiobutton(mf, text="암호 저장고(.vault)", value="vault", variable=self.svars["login_mode"]).pack(side="left", padx=12)
        row += 1
        entry("agent_cert_path", "인증서 폴더", "dir", "signCert.der, signPri.key 가 들어있는 폴더 - '인증서 찾기'로 고르면 편해요",
              extra=("인증서 찾기", self.pick_cert))
        pf = ttk.Frame(t)
        pf.grid(row=row, column=1, columnspan=2, sticky="w", padx=6)
        ttk.Label(pf, text="인증서가 .pfx / .p12 파일이면 →", foreground="#555").pack(side="left")
        ttk.Button(pf, text="PFX 변환", command=self.convert_pfx).pack(side="left", padx=6)
        row += 1
        entry("agent_user_id", "부서사용자 아이디", None, "부서사용자로 로그인할 때만 (선택)")
        entry("agent_admin_no", "세무대리인 관리번호", None, "세무법인 등 관리번호 로그인이 필요할 때만 (선택)")
        entry("agent_business_no", "세무대리인 사업자번호", None, "선택")
        entry("vault_path", "암호 저장고 파일", "file", "hometax.py seal 로 만든 파일 (저장고 방식일 때)")

        section("조회 옵션")
        entry("delay_sec", "조회 간격(초)", None, "홈택스에 부담을 주지 않도록 건마다 쉬는 시간")

        bf = bar
        ttk.Button(bf, text="설정 저장", command=self.save_settings_from_ui).pack(side="left")
        ttk.Button(bf, text="환경 점검", command=self.check_env).pack(side="left", padx=6)
        ttk.Button(bf, text="인증서 찾기", command=self.pick_cert).pack(side="left", padx=(0, 6))
        ttk.Button(bf, text="비밀번호 다시 입력", command=lambda: (self.secrets.clear(), self.log("저장된 비밀번호를 지웠습니다."))).pack(side="left")
        self.check_env()

    def convert_pfx(self):
        missing = missing_packages()
        if missing:
            if messagebox.askyesno("패키지 설치", "변환에 필요한 파이썬 패키지가 없습니다:\n  " + ", ".join(missing)
                                   + "\n\n지금 설치할까요? 설치 후 다시 'PFX 변환'을 누르세요."):
                self.install_packages(missing)
            return
        var = self.svars["agent_cert_path"]
        cur = var.get().strip()
        start = cur if Path(cur).is_dir() else str(Path(cur).parent) if cur else str(Path.home())
        path = filedialog.askopenfilename(title="PFX 인증서 선택", initialdir=start,
                                          filetypes=[("PFX 인증서", "*.pfx *.p12"), ("모든 파일", "*.*")])
        if not path:
            return
        d = LoginDialog(self, [("pw", "PFX 비밀번호")])
        if not d.values:
            return
        pw = d.values["pw"]
        try:
            load_modules(self.svars["hometax_dir"].get().strip())
            npki = importlib.import_module("hometax_cli.npki")
            from .pfx import convert_pfx
            out = convert_pfx(path, pw, APP_DIR / "인증서", npki.seed_cbc_encrypt, npki.seed_cbc_decrypt)
            npki.NpkiSigner.from_files(out.folder / "signCert.der", out.folder / "signPri.key", pw)  # hometax-py 로 열리는지 확인
        except Exception as e:
            msg = str(e) if type(e).__name__ in ("PfxError", "RuntimeError") else f"{type(e).__name__}: {e}"
            messagebox.showerror("PFX 변환 실패", msg)
            return
        var.set(str(out.folder))
        self.secrets["HOMETAX_AGENT_CERT_PASSWORD"] = pw   # 같은 비밀번호로 저장했으므로 다시 묻지 않는다
        self.svars["login_mode"].set("cert")
        self.save_settings_from_ui(quiet=True)
        self.log(f"PFX 변환 완료: {out.name} (만료 {out.expires}) → {out.folder}")
        text = f"변환했습니다.\n\n인증서: {out.name}\n만료일: {out.expires}\n저장 위치: {out.folder}\n\n비밀번호는 PFX 비밀번호와 같습니다."
        if not out.has_random:
            text += ("\n\n※ 이 PFX 에는 본인확인값(VID)이 없습니다. 홈택스가 로그인을 거부하면, "
                     "인증서 프로그램에서 '하드디스크'로 복사한 공동인증서(signCert.der/signPri.key)를 쓰세요.")
            self.log("※ PFX 에 본인확인값(VID)이 없습니다 - 로그인이 거부될 수 있습니다.")
        messagebox.showinfo("PFX 변환", text)

    def pick_cert(self):
        var = self.svars["agent_cert_path"]
        self.config(cursor="watch")
        self.update()
        try:
            certs = find_certs([var.get().strip()])
        finally:
            self.config(cursor="")
        if not certs:
            messagebox.showinfo("인증서 찾기",
                "PC에서 공동인증서 파일(signCert.der)을 찾지 못했습니다.\n\n"
                "• USB에 있다면 USB를 꽂고 다시 누르세요.\n"
                "• 브라우저/금융인증서/클라우드에만 저장된 인증서는 파일이 없어 쓸 수 없습니다.\n"
                "  홈택스 등에서 인증서를 '하드디스크'로 복사(내보내기)한 뒤 다시 찾아보세요.\n"
                "• 위치를 알면 '찾기'로 signCert.der 가 든 폴더를 직접 고르세요.")
            return
        win = tk.Toplevel(self)
        win.title("인증서 선택")
        win.geometry("820x360")
        win.transient(self)
        win.grab_set()
        ttk.Label(win, text="세무대리인 인증서를 고르고 '선택'을 누르세요 (두 번 클릭해도 됩니다).").pack(anchor="w", padx=10, pady=(10, 4))
        cols = ("이름", "발급기관", "만료일", "폴더")
        tv = ttk.Treeview(win, columns=cols, show="headings", height=10)
        for c, w in zip(cols, (220, 90, 90, 400)):
            tv.heading(c, text=c)
            tv.column(c, width=w, stretch=c == "폴더")
        tv.tag_configure("expired", foreground="#999")
        for i, c in enumerate(certs):
            exp = c.expires + (" (만료)" if c.expired else "")
            tv.insert("", "end", iid=str(i), values=(c.name, c.issuer, exp, str(c.folder)),
                      tags=("expired",) if c.expired else ())
        tv.pack(fill="both", expand=True, padx=10)
        tv.selection_set("0")

        def choose(_e=None):
            sel = tv.selection()
            if not sel:
                return
            c = certs[int(sel[0])]
            if c.expired and not messagebox.askyesno("확인", "만료된 인증서입니다. 그래도 선택할까요?", parent=win):
                return
            if not c.has_key:
                messagebox.showwarning("확인", "이 폴더에는 signPri.key 가 없어 로그인할 수 없습니다.", parent=win)
                return
            var.set(str(c.folder))
            win.destroy()
            self.save_settings_from_ui(quiet=True)
            self.log(f"인증서 선택: {c.name}")

        tv.bind("<Double-1>", choose)
        bf = ttk.Frame(win)
        bf.pack(fill="x", padx=10, pady=10)
        ttk.Button(bf, text="선택", command=choose).pack(side="right")
        ttk.Button(bf, text="취소", command=win.destroy).pack(side="right", padx=6)

    def _browse(self, var: tk.StringVar, kind: str):
        p = filedialog.askdirectory() if kind == "dir" else filedialog.askopenfilename()
        if p:
            var.set(p)

    def save_settings_from_ui(self, quiet=False):
        for k, v in self.svars.items():
            val = v.get().strip() if isinstance(v.get(), str) else v.get()
            if k == "delay_sec":
                try:
                    val = max(0.0, float(val))
                except ValueError:
                    val = 1.0
            self.settings[k] = val
        self.settings.update(
            year=int(self.var_year.get()), period=self.var_period.get(),
            targets=[t for t, v in self.var_targets.items() if v.get()],
            save_dir=self.var_save_dir.get(), per_client_folder=self.var_per_client.get(),
            save_pdf=self.var_pdf.get(), pdf_statement=self.var_stmt.get(),
        )
        save_settings(self.settings)
        self.check_env()
        if not quiet:
            self.log("설정을 저장했습니다.")

    def check_env(self) -> bool:
        problems = []
        err = check_hometax_dir(self.svars["hometax_dir"].get().strip())
        if err:
            problems.append(err)
        node_bin = self.svars["node_bin"].get().strip()
        if node_bin and not node_bin_ok(node_bin):
            problems.append("node 실행파일 칸에는 node.exe 만 넣으세요 (보통은 비워두면 됩니다).")
        elif not find_node(node_bin):
            problems.append("Node.js 를 찾지 못했습니다.")
        mode = self.svars["login_mode"].get()
        cert_dir = self.svars["agent_cert_path"].get().strip()
        if mode == "cert" and not cert_dir:
            problems.append("인증서 폴더를 지정하세요.")
        elif mode == "cert" and cert_dir.lower().endswith((".pfx", ".p12")):
            problems.append("PFX 인증서는 'PFX 변환' 버튼으로 변환한 뒤 쓰세요.")
        elif mode == "cert" and not has_cert(cert_dir):
            hint = "'인증서 찾기'를 누르세요"
            try:
                if any(f.suffix.lower() in (".pfx", ".p12") for f in Path(cert_dir).iterdir()):
                    hint = "이 폴더의 .pfx 파일은 'PFX 변환' 버튼으로 변환하세요"
            except OSError:
                pass
            problems.append(f"인증서 폴더 안에 signCert.der 가 없습니다 - {hint}.")
        if mode == "vault" and not self.svars["vault_path"].get().strip():
            problems.append("암호 저장고 파일을 지정하세요.")
        self.lbl_env.config(text="✔ 준비됨" if not problems else "⚠ " + " / ".join(problems),
                            foreground="#1a7f37" if not problems else "#c62828")
        return not problems

    def choose_save_dir(self):
        p = filedialog.askdirectory(initialdir=self.var_save_dir.get() or str(Path.home()))
        if p:
            self.var_save_dir.set(p)

    # ================================================================ 실행
    def _login_env(self) -> dict | None:
        s = self.settings
        if s.get("login_mode") == "vault":
            need = [("HOMETAX_VAULT_PASSWORD", "저장고 비밀번호")]
            env = {"HOMETAX_VAULT": s.get("vault_path", "")}
        else:
            need = [("HOMETAX_AGENT_CERT_PASSWORD", "인증서 비밀번호")]
            if s.get("agent_user_id"):
                need.append(("HOMETAX_AGENT_PASSWORD", "부서사용자 비밀번호"))
            if s.get("agent_admin_no"):
                need.append(("HOMETAX_AGENT_ADMIN_PASSWORD", "관리번호 비밀번호"))
            env = {"HOMETAX_AGENT_CERT_PATH": s.get("agent_cert_path", ""),
                   "HOMETAX_AGENT_USER_ID": s.get("agent_user_id", ""),
                   "HOMETAX_AGENT_ADMIN_NO": s.get("agent_admin_no", "")}
        env["HOMETAX_AGENT_BUSINESS_NO"] = digits(s.get("agent_business_no", ""))
        if s.get("node_bin"):
            env["HOMETAX_NODE_BIN"] = s["node_bin"]
        missing = [(k, l) for k, l in need if not self.secrets.get(k)]
        if missing:
            d = LoginDialog(self, missing)
            if not d.values:
                return None
            self.secrets.update(d.values)
        env.update({k: self.secrets[k] for k, _ in need})
        return env

    def install_packages(self, pkgs: list[str]) -> None:
        """필요한 패키지를 이 프로그램이 쓰는 파이썬에 설치한다."""
        self.btn_start.config(state="disabled")
        self.log(f"패키지 설치 중: {', '.join(pkgs)} (1~2분 걸릴 수 있어요)")
        self.log(f"사용 중인 파이썬: {sys.executable}")

        def work():
            cmd = [console_python(), "-m", "pip", "install", "--disable-pip-version-check", *pkgs]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
                out = (p.stdout or "") + (p.stderr or "")
                if p.returncode != 0 and "Permission" in out:
                    p = subprocess.run(cmd[:4] + ["--user"] + cmd[4:], capture_output=True, text=True, creationflags=flags)
                    out = (p.stdout or "") + (p.stderr or "")
                self.events.put(("installed", p.returncode == 0, out[-1500:]))
            except Exception as e:
                self.events.put(("installed", False, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _installed(self, ok: bool, out: str) -> None:
        self.btn_start.config(state="normal")
        still = missing_packages()
        if ok and not still:
            self.log("패키지 설치 완료. 다시 '시작'을 누르세요.")
            messagebox.showinfo("설치 완료", "필요한 패키지를 설치했습니다.\n다시 '시작'을 누르세요.")
        elif ok:
            self.log(f"설치는 끝났지만 아직 불러오지 못했습니다: {', '.join(still)}")
            messagebox.showinfo("설치 완료", "설치가 끝났습니다. 프로그램을 껐다가 다시 켜 주세요.")
        else:
            for line in out.strip().splitlines()[-12:]:
                self.log("  " + line)
            messagebox.showerror("설치 실패", "패키지 설치에 실패했습니다. 작업 기록의 내용을 알려주세요.")

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        missing = missing_packages()
        if missing:
            if messagebox.askyesno("패키지 설치", "조회에 필요한 파이썬 패키지가 없습니다:\n  " + ", ".join(missing)
                                   + "\n\n지금 설치할까요? (인터넷 연결 필요, 1~2분)"):
                self.install_packages(missing)
            return
        self.save_settings_from_ui(quiet=True)
        if not self.check_env():
            messagebox.showwarning("설정 확인", "설정 탭의 빨간 안내를 먼저 해결하세요.")
            self.nb.select(self.tab_settings)
            return
        clients = [c for c in self.clients if c.selected]
        targets = [t for t in TARGET_NAMES if self.var_targets[t].get()]
        if not clients:
            messagebox.showwarning("확인", "조회할 거래처를 선택하세요 (거래처 관리 탭).")
            return
        if not targets:
            messagebox.showwarning("확인", "조회 대상을 하나 이상 고르세요.")
            return
        save_dir = self.var_save_dir.get()
        if not save_dir or not Path(save_dir).is_dir():
            messagebox.showwarning("확인", "저장 폴더를 지정하세요.")
            return
        periods = build_periods(int(self.var_year.get()), self.var_period.get())
        env = self._login_env()
        if env is None:
            return

        total = len(clients) * len(targets) * len(periods)
        self.tree.delete(*self.tree.get_children())
        self.counts = {k: 0 for k in self.stat_labels}
        self.counts["전체"] = total
        self._refresh_stats()
        self.progress.config(maximum=total, value=0)
        self.lbl_prog.config(text=f"0 / {total}")
        self.exporter = RunExporter(save_dir, self.var_per_client.get())
        self.log_lines = []
        self.log(f"시작: 거래처 {len(clients)}곳 × {len(targets)}종 × 기간 {len(periods)}개 = {total}건")
        self.log(f"저장 폴더: {self.exporter.root}")
        self.engine = Engine(dict(self.settings), env, log=lambda m: self.events.put(("log", m)))
        self.btn_start.config(state="disabled")
        self.btn_pause.config(state="normal", text="일시정지")
        self.btn_stop.config(state="normal")
        self.btn_open.config(state="normal")

        def work():
            try:
                self.engine.run(clients, targets, periods, self.exporter,
                                lambda r, d, t: self.events.put(("result", r, d, t)))
                self.events.put(("finished", "완료"))
            except StopRequested:
                self.events.put(("finished", "정지됨"))
            except Exception as e:
                self.events.put(("failed", f"{type(e).__name__}: {e}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def toggle_pause(self):
        if not self.engine:
            return
        if self.engine.pause_flag.is_set():
            self.engine.pause_flag.clear()
            self.btn_pause.config(text="일시정지")
            self.log("계속합니다.")
        else:
            self.engine.pause_flag.set()
            self.btn_pause.config(text="계속")
            self.log("일시정지 - 지금 조회 중인 건이 끝나면 멈춥니다.")

    def stop(self):
        if self.engine:
            self.engine.stop_flag.set()
            self.engine.pause_flag.clear()
            self.log("정지 요청 - 지금 조회 중인 건이 끝나면 멈춥니다.")

    def open_result(self):
        if self.exporter and self.exporter.root.exists():
            open_path(self.exporter.root)

    def _refresh_stats(self):
        for k, lab in self.stat_labels.items():
            lab.config(text=f"{self.counts.get(k, 0):,}")

    def _on_result(self, r: QueryResult, done: int, total: int):
        self.counts[r.status] = self.counts.get(r.status, 0) + 1
        self._refresh_stats()
        self.progress.config(value=done)
        self.lbl_prog.config(text=f"{done} / {total}")
        self.lbl_now.config(text=f"{r.client.name} · {r.target} · {r.period.label}")
        blank = r.status == "오류"
        tax = "" if r.tax is None or r.status in ("오류", "자료없음") else f"{r.tax:,.0f}"
        note = r.note or (f"인쇄본 {r.pdf}" if r.pdf else "")
        iid = self.tree.insert("", "end", tags=(r.status,), values=(
            r.client.name, r.target, r.period.label, "" if blank else f"{r.count:,.0f}",
            "" if blank else f"{r.amount:,.0f}", tax, r.status, note))
        self.tree.see(iid)
        line = f"{r.client.name} {r.target} {r.period.label}: {r.status}"
        if r.status in ("자료있음", "확인필요"):
            line += f" 매수 {r.count:,.0f} 공급가액 {r.amount:,.0f}" + (" 인쇄본" if r.pdf else "")
        if r.note:
            line += f" ({r.note})"
        self.log(line)

    def _finish(self, msg: str):
        self.btn_start.config(state="normal")
        self.btn_pause.config(state="disabled", text="일시정지")
        self.btn_stop.config(state="disabled")
        self.lbl_now.config(text=msg)
        self.log(msg)
        if self.exporter:
            self.log(f"결과: {self.exporter.root}")
            try:
                self.exporter.write_log(self.log_lines)
            except Exception:
                pass

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "log":
                    self.log(ev[1])
                elif ev[0] == "result":
                    self._on_result(*ev[1:])
                elif ev[0] == "finished":
                    self._finish(ev[1])
                elif ev[0] == "installed":
                    self._installed(ev[1], ev[2])
                elif ev[0] == "failed":
                    self._finish("중단됨")
                    self.log(f"오류: {ev[1]}")
                    if "비밀번호" in ev[1] or "인증서" in ev[1] or "로그인" in ev[1]:
                        self.secrets.clear()
                    messagebox.showerror("중단", ev[1])
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def log(self, msg: str):
        line = msg if msg[:2].isdigit() and msg[2:3] == ":" else f"{datetime.now():%H:%M:%S} {msg}"
        self.log_lines.append(line)
        self.txt_log.insert("end", line + "\n")
        self.txt_log.see("end")

    def on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("종료", "조회 중입니다. 정지하고 종료할까요?"):
                return
            self.stop()
        try:
            self.save_settings_from_ui(quiet=True)
        except Exception:
            pass
        self.destroy()


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()
