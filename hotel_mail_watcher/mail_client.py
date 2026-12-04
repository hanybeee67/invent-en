"""회사 메일(IMAP)에 접속해 새 메일을 가져온다.

- 메일은 '읽기 전용'으로 열기 때문에 이 프로그램이 메일을 읽어도
  메일함에서 '읽음' 표시가 바뀌거나 삭제되지 않는다.
- UID(메일 고유번호)를 기억해 두고 그 이후 메일만 가져온다.
"""
from __future__ import annotations

import email
import imaplib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape


@dataclass
class MailItem:
    uid: int
    message_id: str
    received_at: datetime | None
    sender: str
    subject: str
    body: str


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>|</h\d>", "\n", html)
    html = re.sub(r"(?i)</td>|</th>", " : ", html)   # 표 형식 '항목 | 값' 을 '항목 : 값' 으로
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r" : \s*\n", "\n", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _part_text(part) -> str:
    payload = part.get_payload(decode=True) or b""
    charset = part.get_content_charset() or "utf-8"
    for cs in (charset, "utf-8", "cp949", "euc-kr", "latin-1"):
        try:
            return payload.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace")


def extract_body(msg: email.message.Message) -> str:
    plain, html = "", ""
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        if part.get_content_maintype() == "multipart":
            continue
        if "attachment" in (part.get("Content-Disposition") or "").lower():
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain" and not plain:
            plain = _part_text(part)
        elif ctype == "text/html" and not html:
            html = _part_text(part)
    # OTA 메일은 표(HTML)로 오는 경우가 많아 HTML 이 있으면 그쪽을 우선 사용
    if html:
        return html_to_text(html)
    return plain.strip()


def parse_message(uid: int, raw: bytes) -> MailItem:
    msg = email.message_from_bytes(raw)
    name, addr = parseaddr(_decode(msg.get("From")))
    sender = f"{name} <{addr}>" if name else addr
    try:
        received = parsedate_to_datetime(msg.get("Date"))
        if received and received.tzinfo:
            received = received.astimezone().replace(tzinfo=None)
    except Exception:
        received = None
    mid = (msg.get("Message-ID") or "").strip() or f"uid-{uid}"
    return MailItem(uid, mid, received, sender, _decode(msg.get("Subject")), extract_body(msg))


class MailClient:
    def __init__(self, host: str, port: int, username: str, password: str, folder: str = "INBOX"):
        self.host, self.port = host, port
        self.username, self.password = username, password
        self.folder = folder

    def fetch_new(self, last_uid: int, initial_days: int = 3) -> list[MailItem]:
        """last_uid 보다 큰 UID 의 메일을 가져온다. last_uid 가 0 이면 최근 N일치."""
        with imaplib.IMAP4_SSL(self.host, self.port, timeout=30) as imap:
            imap.login(self.username, self.password)
            # 한글 폴더명은 IMAP UTF-7 인코딩이 필요할 수 있으므로 따옴표로 감싼다.
            typ, _ = imap.select(f'"{self.folder}"', readonly=True)
            if typ != "OK":
                raise RuntimeError(f"메일함 '{self.folder}' 을(를) 열 수 없습니다.")

            if last_uid > 0:
                typ, data = imap.uid("SEARCH", None, f"UID {last_uid + 1}:*")
            else:
                since = (datetime.now() - timedelta(days=initial_days)).strftime("%d-%b-%Y")
                typ, data = imap.uid("SEARCH", None, f"SINCE {since}")
            uids = [int(u) for u in (data[0] or b"").split() if int(u) > last_uid]

            items: list[MailItem] = []
            for uid in sorted(uids)[-300:]:     # 한 번에 너무 많이 가져오지 않도록
                typ, msg_data = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                items.append(parse_message(uid, msg_data[0][1]))
            return items

    def test_login(self) -> None:
        with imaplib.IMAP4_SSL(self.host, self.port, timeout=20) as imap:
            imap.login(self.username, self.password)
