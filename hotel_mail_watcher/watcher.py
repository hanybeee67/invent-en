"""설정 읽기 + 메일 확인 1회 처리(가져오기 → 분석 → 저장).

화면(GUI)과 분리해 두었기 때문에 테스트하거나 다른 화면에 붙이기 쉽다.
"""
from __future__ import annotations

import configparser
from dataclasses import dataclass
from pathlib import Path

import reservation_parser as rp
from mail_client import MailClient, MailItem
from store import Store

BASE_DIR = Path(__file__).resolve().parent


def _split(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


@dataclass
class Settings:
    host: str = ""
    port: int = 993
    username: str = ""
    password: str = ""
    folder: str = "INBOX"
    initial_days: int = 3
    interval: int = 60
    sound: bool = True
    urgent_days: int = 1
    corp_domains: list[str] = None
    corp_names: list[str] = None
    otas: dict[str, list[str]] = None

    @property
    def mail_ready(self) -> bool:
        return bool(self.host and self.username and self.password
                    and "example" not in self.host)


def load_settings(path: Path | None = None) -> Settings:
    path = path or BASE_DIR / "config.ini"
    cp = configparser.ConfigParser()
    cp.read(path, encoding="utf-8-sig")  # 메모장 BOM 저장 대응
    g = lambda s, k, d="": cp.get(s, k, fallback=d).strip()  # noqa: E731

    otas = {k: list(v) for k, v in rp.DEFAULT_OTAS.items()}
    for pair in _split(g("ota", "extra")):
        if "=" in pair:
            name, dom = pair.split("=", 1)
            otas.setdefault(name.strip(), []).append(dom.strip())

    return Settings(
        host=g("mail", "host"), port=int(g("mail", "port", "993") or 993),
        username=g("mail", "username"), password=g("mail", "password"),
        folder=g("mail", "folder", "INBOX") or "INBOX",
        initial_days=int(g("mail", "initial_days", "3") or 3),
        interval=max(30, int(g("watch", "interval_seconds", "60") or 60)),
        sound=g("watch", "sound", "yes").lower() in ("yes", "y", "true", "1"),
        urgent_days=int(g("watch", "urgent_days", "1") or 1),
        corp_domains=_split(g("corporate", "domains")),
        corp_names=_split(g("corporate", "names")),
        otas=otas,
    )


def ingest(store: Store, items: list[MailItem], s: Settings) -> list[int]:
    """메일 목록을 분석해 저장. 새로 저장된 '예약 메일'의 id 목록을 돌려준다."""
    new_ids: list[int] = []
    for it in items:
        if store.has(it.message_id):
            continue
        r = rp.parse(it.sender, it.subject, it.body, otas=s.otas,
                     corp_domains=s.corp_domains, corp_names=s.corp_names,
                     ref_year=(it.received_at.year if it.received_at else None))
        # 예약과 무관한 메일(광고, 사내공지 등)은 저장하지 않는다.
        # 단, OTA/기업에서 온 메일은 놓치면 안 되므로 무조건 저장한다.
        if not r.is_reservation and r.channel == rp.CHANNEL_DIRECT:
            continue
        rid = store.add(it.message_id, it.received_at, it.sender, it.subject, it.body, r)
        if rid:
            new_ids.append(rid)
    return new_ids


def check_once(store: Store, s: Settings) -> list[int]:
    client = MailClient(s.host, s.port, s.username, s.password, s.folder)
    last_uid = int(store.get_meta("last_uid", "0") or 0)
    items = client.fetch_new(last_uid, s.initial_days)
    new_ids = ingest(store, items, s)
    if items:
        store.set_meta("last_uid", str(max(i.uid for i in items)))
    return new_ids
