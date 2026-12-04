"""거성호텔 예약메일 알리미 (PC 프로그램)

실행 방법
    python app.py          # 실제 회사 메일 감시 (config.ini 필요)
    python app.py --demo   # 메일 계정 없이 샘플 메일로 체험
"""
from __future__ import annotations

import os
import queue
import shutil
import sys
import threading
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import demo_samples
import reservation_parser as rp
import watcher
from store import Store

APP_NAME = "거성호텔 예약메일 알리미"
BASE = watcher.BASE_DIR
DEMO = "--demo" in sys.argv

KIND_COLORS = {rp.TYPE_NEW: "#e8f5e9", rp.TYPE_MODIFY: "#fff3e0",
               rp.TYPE_CANCEL: "#ffebee", rp.TYPE_UNKNOWN: "#f3e5f5"}


def beep() -> None:
    try:
        import winsound  # Windows 전용
        for _ in range(3):
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1280x780")
        self.minsize(980, 600)

        self.settings = watcher.load_settings(
            BASE / "config.example.ini" if DEMO else BASE / "config.ini")
        db_path = BASE / ("demo.db" if DEMO else "reservations.db")
        if DEMO and db_path.exists():
            db_path.unlink()
        self.store = Store(db_path)
        self.events: queue.Queue = queue.Queue()
        self.checking = False
        self.demo_count = 0
        self.staff = ""

        self._build_ui()
        self.refresh()

        if DEMO:
            self.after(500, lambda: self._handle_new(
                watcher.ingest(self.store, demo_samples.samples(), self.settings)))
        elif not self.settings.mail_ready:
            self.after(300, self._first_run_help)
        else:
            self.after(300, self.check_now)
        self.after(200, self._poll_events)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        base_font = ("맑은 고딕", 10)
        style.configure(".", font=base_font)
        style.configure("Treeview", rowheight=26, font=base_font)
        style.configure("Treeview.Heading", font=("맑은 고딕", 10, "bold"))
        style.configure("Big.TLabel", font=("맑은 고딕", 15, "bold"))

        # 상단 요약 카드
        top = ttk.Frame(self, padding=(12, 10))
        top.pack(fill="x")
        self.card_vars = {}
        for key, label, color in [("open", "미처리", "#c62828"),
                                  ("open_cancel", "미처리 취소", "#ad1457"),
                                  ("arrivals_today", "오늘 도착", "#1565c0"),
                                  ("received_today", "오늘 수신", "#2e7d32")]:
            box = tk.Frame(top, bg="white", highlightbackground="#ddd", highlightthickness=1)
            box.pack(side="left", padx=(0, 10))
            tk.Label(box, text=label, bg="white", fg="#555", font=("맑은 고딕", 9)).pack(padx=16, pady=(6, 0))
            v = tk.StringVar(value="0")
            tk.Label(box, textvariable=v, bg="white", fg=color,
                     font=("맑은 고딕", 20, "bold")).pack(padx=16, pady=(0, 6))
            self.card_vars[key] = v

        right = ttk.Frame(top)
        right.pack(side="right")
        self.status = tk.StringVar(value="데모 모드" if DEMO else "대기 중")
        ttk.Label(right, textvariable=self.status, foreground="#555").pack(anchor="e")
        btns = ttk.Frame(right)
        btns.pack(anchor="e", pady=(6, 0))
        ttk.Button(btns, text="지금 확인", command=self.check_now).pack(side="left", padx=2)
        if DEMO:
            ttk.Button(btns, text="새 메일 도착 (시험)", command=self._demo_new_mail).pack(side="left", padx=2)
        ttk.Button(btns, text="엑셀(CSV) 내보내기", command=self.export).pack(side="left", padx=2)
        ttk.Button(btns, text="설정", command=self.open_settings).pack(side="left", padx=2)

        # 필터
        flt = ttk.Frame(self, padding=(12, 0, 12, 6))
        flt.pack(fill="x")
        self.only_open = tk.BooleanVar(value=False)
        ttk.Checkbutton(flt, text="미처리만 보기", variable=self.only_open,
                        command=self.refresh).pack(side="left")
        ttk.Label(flt, text="   채널").pack(side="left")
        self.channel = tk.StringVar(value="전체")
        self.channel_box = ttk.Combobox(flt, textvariable=self.channel, width=14, state="readonly")
        self.channel_box.pack(side="left", padx=4)
        self.channel_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(flt, text="   검색(이름/예약번호/기업)").pack(side="left")
        self.search = tk.StringVar()
        ent = ttk.Entry(flt, textvariable=self.search, width=24)
        ent.pack(side="left", padx=4)
        ent.bind("<KeyRelease>", lambda e: self.refresh())
        legend = ttk.Frame(flt)
        legend.pack(side="right")
        for k, c in KIND_COLORS.items():
            tk.Label(legend, text=f" {k} ", bg=c, font=("맑은 고딕", 9)).pack(side="left", padx=2)
        tk.Label(legend, text=" 체크인 임박 ", fg="#c62828", font=("맑은 고딕", 9, "bold")).pack(side="left", padx=2)

        # 목록 + 상세 (위아래 분할)
        pane = ttk.PanedWindow(self, orient="vertical")
        pane.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        list_frame = ttk.Frame(pane)
        cols = [("received_at", "수신시각", 130), ("channel", "채널", 95), ("kind", "종류", 70),
                ("guest", "투숙객", 170), ("check_in", "체크인", 95), ("check_out", "체크아웃", 95),
                ("nights", "박", 40), ("confirmation", "예약번호", 150), ("room_type", "객실", 150),
                ("state", "처리", 120)]
        self.tree = ttk.Treeview(list_frame, columns=[c[0] for c in cols], show="headings",
                                 selectmode="browse")
        for cid, title, w in cols:
            self.tree.heading(cid, text=title)
            self.tree.column(cid, width=w, anchor="w" if w > 80 else "center")
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for k, c in KIND_COLORS.items():
            self.tree.tag_configure(k, background=c)
        self.tree.tag_configure("urgent", foreground="#c62828", font=("맑은 고딕", 10, "bold"))
        self.tree.tag_configure("done", foreground="#9e9e9e", background="#fafafa")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<Double-1>", lambda e: self.toggle_handled())
        pane.add(list_frame, weight=3)

        detail = ttk.Frame(pane, padding=(0, 8, 0, 0))
        head = ttk.Frame(detail)
        head.pack(fill="x")
        self.detail_title = tk.StringVar(value="예약을 선택하면 원문 메일이 여기에 표시됩니다.")
        ttk.Label(head, textvariable=self.detail_title, style="Big.TLabel").pack(side="left")
        self.handle_btn = ttk.Button(head, text="처리완료 표시", command=self.toggle_handled,
                                     state="disabled")
        self.handle_btn.pack(side="right")
        self.memo_btn = ttk.Button(head, text="메모", command=self.edit_memo, state="disabled")
        self.memo_btn.pack(side="right", padx=6)
        self.detail_info = tk.StringVar()
        ttk.Label(detail, textvariable=self.detail_info, foreground="#444",
                  wraplength=1200, justify="left").pack(fill="x", pady=4)
        self.body = tk.Text(detail, height=10, wrap="word", font=("맑은 고딕", 10),
                            bg="#fbfbfb", relief="solid", borderwidth=1)
        self.body.pack(fill="both", expand=True)
        self.body.configure(state="disabled")
        pane.add(detail, weight=2)

    # ---------------------------------------------------------- 목록 갱신
    def refresh(self) -> None:
        sel = self.tree.selection()
        ch = self.channel.get()
        rows = self.store.list(only_open=self.only_open.get(),
                               channel="" if ch in ("", "전체") else ch,
                               search=self.search.get().strip())
        self.tree.delete(*self.tree.get_children())
        today = date.today()
        for r in rows:
            nights = ""
            urgent = False
            if r["check_in"]:
                ci = date.fromisoformat(r["check_in"])
                urgent = 0 <= (ci - today).days <= self.settings.urgent_days
                if r["check_out"]:
                    nights = (date.fromisoformat(r["check_out"]) - ci).days
            if r["handled"]:
                state = f"완료 {r['handled_by']}".strip()
                tags = ("done",)
            else:
                state = "⚠ 원문확인" if r["notes"] else "미처리"
                tags = (r["kind"],) + (("urgent",) if urgent else ())
            guest = r["guest"] or (f"[{r['company']}]" if r["company"] else "")
            self.tree.insert("", "end", iid=str(r["id"]), tags=tags, values=(
                r["received_at"], r["channel"], r["kind"], guest, r["check_in"],
                r["check_out"], nights, r["confirmation"], r["room_type"], state))
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])

        self.channel_box["values"] = ["전체"] + self.store.channels()
        summary = self.store.summary()
        for k, v in summary.items():
            self.card_vars[k].set(str(v))
        self.title(f"({summary['open']}) {APP_NAME}" if summary["open"] else APP_NAME)

    def _selected(self):
        sel = self.tree.selection()
        return self.store.get(int(sel[0])) if sel else None

    def show_detail(self) -> None:
        r = self._selected()
        if not r:
            return
        self.detail_title.set(f"[{r['channel']} · {r['kind']}]  {r['subject']}")
        info = [f"보낸사람: {r['sender']}", f"수신: {r['received_at']}"]
        if r["company"]:
            info.append(f"기업: {r['company']}")
        if r["rooms"]:
            info.append(f"객실수: {r['rooms']}")
        if r["handled"]:
            info.append(f"처리: {r['handled_by']} {r['handled_at']}")
        if r["notes"]:
            info.append(f"⚠ {r['notes']}")
        if r["memo"]:
            info.append(f"메모: {r['memo']}")
        self.detail_info.set("    ".join(info))
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        self.body.insert("1.0", r["body"])
        self.body.configure(state="disabled")
        self.handle_btn.configure(state="normal",
                                  text="처리완료 취소" if r["handled"] else "처리완료 표시")
        self.memo_btn.configure(state="normal")

    # ------------------------------------------------------------- 처리
    def toggle_handled(self) -> None:
        r = self._selected()
        if not r:
            return
        if not r["handled"]:
            name = simpledialog.askstring("처리완료", "처리한 직원 이름(또는 이니셜):",
                                          initialvalue=self.staff, parent=self)
            if name is None:
                return
            self.staff = name.strip()
            self.store.set_handled(r["id"], True, self.staff)
        else:
            self.store.set_handled(r["id"], False)
        self.refresh()
        self.show_detail()

    def edit_memo(self) -> None:
        r = self._selected()
        if not r:
            return
        memo = simpledialog.askstring("메모", "메모 (예: PMS 입력완료, 객실 배정 302호)",
                                      initialvalue=r["memo"], parent=self)
        if memo is not None:
            self.store.conn.execute("UPDATE reservations SET memo=? WHERE id=?", (memo, r["id"]))
            self.store.conn.commit()
            self.refresh()
            self.show_detail()

    # ------------------------------------------------------ 메일 확인
    def check_now(self) -> None:
        if DEMO:
            self.status.set(f"데모 모드 · 마지막 확인 {datetime.now():%H:%M:%S}")
            return
        if self.checking or not self.settings.mail_ready:
            if not self.settings.mail_ready:
                self._first_run_help()
            return
        self.checking = True
        self.status.set("메일 확인 중…")
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self) -> None:
        try:
            # 백그라운드 스레드 전용 DB 연결
            st = Store(self.store_path())
            ids = watcher.check_once(st, self.settings)
            self.events.put(("ok", ids))
        except Exception as e:  # 네트워크 오류 등은 다음 주기에 재시도
            self.events.put(("err", str(e)))

    def store_path(self) -> Path:
        return BASE / "reservations.db"

    def _poll_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self.checking = False
                if kind == "ok":
                    self.status.set(f"정상 · 마지막 확인 {datetime.now():%H:%M:%S} "
                                    f"· {self.settings.interval}초마다 자동 확인")
                    self._handle_new(payload)
                else:
                    self.status.set(f"⚠ 메일 확인 실패 ({datetime.now():%H:%M}) - {payload[:80]}")
                self.after(self.settings.interval * 1000, self.check_now)
        except queue.Empty:
            pass
        self.after(500, self._poll_events)

    def _handle_new(self, ids: list[int]) -> None:
        self.refresh()
        if ids:
            self.alert([self.store.get(i) for i in ids])

    def _demo_new_mail(self) -> None:
        self.demo_count += 1
        ids = watcher.ingest(self.store, [demo_samples.live_sample(self.demo_count)], self.settings)
        self._handle_new(ids)

    # ------------------------------------------------------------- 알림
    def alert(self, rows) -> None:
        """확인 버튼을 누를 때까지 화면 맨 앞에 떠 있는 알림창."""
        if self.settings.sound:
            beep()
        self.bell()
        win = tk.Toplevel(self)
        win.title(f"새 예약 메일 {len(rows)}건")
        win.attributes("-topmost", True)
        win.configure(bg="#fffde7")
        win.resizable(False, False)
        tk.Label(win, text=f"📩 새 예약 메일 {len(rows)}건", bg="#fffde7",
                 font=("맑은 고딕", 16, "bold")).pack(padx=24, pady=(16, 8))
        for r in rows[:12]:
            color = {"취소": "#c62828", "변경": "#e65100"}.get(r["kind"], "#1b5e20")
            line = (f"[{r['channel']}] {r['kind']}  {r['guest'] or r['company'] or '-'}  "
                    f"{r['check_in'] or '?'} ~ {r['check_out'] or '?'}  {r['confirmation']}")
            tk.Label(win, text=line, bg="#fffde7", fg=color, anchor="w",
                     font=("맑은 고딕", 11, "bold" if r["kind"] == "취소" else "normal")
                     ).pack(fill="x", padx=24)
        if len(rows) > 12:
            tk.Label(win, text=f"… 외 {len(rows) - 12}건", bg="#fffde7").pack()

        def close():
            win.destroy()
            self.deiconify()
            self.lift()
            self.only_open.set(True)
            self.refresh()
        ttk.Button(win, text="확인 (목록 보기)", command=close).pack(pady=16)
        win.protocol("WM_DELETE_WINDOW", close)
        win.update_idletasks()
        x = self.winfo_screenwidth() - win.winfo_width() - 30
        y = self.winfo_screenheight() - win.winfo_height() - 80
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    # ------------------------------------------------------------- 기타
    def export(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV (엑셀)", "*.csv")],
            initialfile=f"예약메일_{date.today():%Y%m%d}.csv")
        if path:
            n = self.store.export_csv(path)
            messagebox.showinfo("내보내기", f"{n}건을 저장했습니다.\n{path}")

    def open_settings(self) -> None:
        cfg = BASE / "config.ini"
        if not cfg.exists():
            shutil.copy(BASE / "config.example.ini", cfg)
        if os.name == "nt":
            os.startfile(cfg)  # 메모장으로 열림
        messagebox.showinfo("설정", f"설정 파일:\n{cfg}\n\n저장한 뒤 프로그램을 다시 시작하세요.")

    def _first_run_help(self) -> None:
        self.status.set("⚠ 메일 계정이 설정되지 않았습니다 - [설정] 버튼을 누르세요")
        messagebox.showwarning(
            APP_NAME,
            "회사 메일 계정이 아직 설정되지 않았습니다.\n\n"
            "[설정] 버튼 → config.ini 에 메일 서버/아이디/비밀번호 입력 → 저장 후 재시작\n\n"
            "먼저 체험해 보려면 'python app.py --demo' 로 실행하세요.")

    def _on_close(self) -> None:
        n = self.store.summary()["open"]
        msg = "프로그램을 끄면 새 예약 알림을 받을 수 없습니다.\n정말 종료할까요?"
        if n:
            msg = f"미처리 예약이 {n}건 있습니다.\n\n" + msg
        if messagebox.askyesno("종료 확인", msg):
            self.destroy()


if __name__ == "__main__":
    App().mainloop()
