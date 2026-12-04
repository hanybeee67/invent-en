"""예약 내역을 PC 안의 SQLite 파일(reservations.db)에 저장한다.

메일의 Message-ID 로 중복을 막기 때문에, 프로그램을 껐다 켜도
같은 메일이 두 번 알림되지 않는다.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

from reservation_parser import Reservation

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id    TEXT UNIQUE NOT NULL,
    received_at   TEXT,
    sender        TEXT,
    subject       TEXT,
    body          TEXT,
    channel       TEXT,
    kind          TEXT,
    guest         TEXT,
    check_in      TEXT,
    check_out     TEXT,
    confirmation  TEXT,
    room_type     TEXT,
    rooms         TEXT,
    company       TEXT,
    notes         TEXT,
    handled       INTEGER DEFAULT 0,
    handled_by    TEXT DEFAULT '',
    handled_at    TEXT DEFAULT '',
    memo          TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path: str | Path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---- 메일 저장 --------------------------------------------------------
    def has(self, message_id: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM reservations WHERE message_id=?", (message_id,))
        return cur.fetchone() is not None

    def add(self, message_id: str, received_at: datetime | None, sender: str,
            subject: str, body: str, r: Reservation) -> int | None:
        """새로 저장되면 row id, 이미 있던 메일이면 None."""
        try:
            cur = self.conn.execute(
                """INSERT INTO reservations (message_id, received_at, sender, subject, body,
                    channel, kind, guest, check_in, check_out, confirmation, room_type,
                    rooms, company, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (message_id,
                 received_at.strftime("%Y-%m-%d %H:%M") if received_at else "",
                 sender, subject, body, r.channel, r.kind, r.guest,
                 r.check_in.isoformat() if r.check_in else "",
                 r.check_out.isoformat() if r.check_out else "",
                 r.confirmation, r.room_type, r.rooms, r.company, " / ".join(r.notes)))
            self.conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None

    # ---- 조회 --------------------------------------------------------------
    def list(self, *, only_open: bool = False, channel: str = "", search: str = "",
             limit: int = 500) -> list[sqlite3.Row]:
        sql = "SELECT * FROM reservations WHERE 1=1"
        args: list = []
        if only_open:
            sql += " AND handled=0"
        if channel:
            sql += " AND channel=?"
            args.append(channel)
        if search:
            sql += " AND (guest LIKE ? OR confirmation LIKE ? OR subject LIKE ? OR company LIKE ?)"
            args += [f"%{search}%"] * 4
        sql += " ORDER BY received_at DESC, id DESC LIMIT ?"
        args.append(limit)
        return self.conn.execute(sql, args).fetchall()

    def get(self, rid: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM reservations WHERE id=?", (rid,)).fetchone()

    def channels(self) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT channel FROM reservations ORDER BY channel")]

    def summary(self, today: date | None = None) -> dict[str, int]:
        today = (today or date.today()).isoformat()
        q = lambda sql, *a: self.conn.execute(sql, a).fetchone()[0]  # noqa: E731
        return {
            "open": q("SELECT COUNT(*) FROM reservations WHERE handled=0"),
            "open_cancel": q("SELECT COUNT(*) FROM reservations WHERE handled=0 AND kind='취소'"),
            "arrivals_today": q("SELECT COUNT(*) FROM reservations WHERE check_in=? AND kind!='취소'", today),
            "received_today": q("SELECT COUNT(*) FROM reservations WHERE received_at LIKE ?", today + "%"),
        }

    # ---- 처리 표시 ---------------------------------------------------------
    def set_handled(self, rid: int, handled: bool, by: str = "", memo: str | None = None) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M") if handled else ""
        self.conn.execute("UPDATE reservations SET handled=?, handled_by=?, handled_at=? WHERE id=?",
                          (1 if handled else 0, by if handled else "", now, rid))
        if memo is not None:
            self.conn.execute("UPDATE reservations SET memo=? WHERE id=?", (memo, rid))
        self.conn.commit()

    # ---- 기타 --------------------------------------------------------------
    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)", (key, value))
        self.conn.commit()

    def export_csv(self, path: str | Path) -> int:
        import csv
        rows = self.list(limit=100000)
        cols = ["received_at", "channel", "kind", "guest", "check_in", "check_out",
                "confirmation", "room_type", "rooms", "company", "handled",
                "handled_by", "handled_at", "memo", "subject", "sender"]
        heads = ["수신시각", "채널", "종류", "투숙객", "체크인", "체크아웃", "예약번호",
                 "객실타입", "객실수", "기업명", "처리완료", "처리자", "처리시각", "메모", "제목", "보낸사람"]
        # utf-8-sig: 엑셀에서 한글이 깨지지 않도록
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(heads)
            for r in rows:
                w.writerow([r[c] for c in cols])
        return len(rows)
