"""예약 메일을 읽어서 '출처 / 종류 / 투숙객 / 날짜 / 예약번호'를 뽑아내는 모듈.

OTA·기업마다 메일 양식이 다르기 때문에 100% 정확할 수는 없다.
그래서 '확실히 알아낸 값'만 채우고, 모르는 값은 빈칸으로 두며
원문 메일은 항상 함께 보관해 사람이 최종 확인하도록 한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

# --------------------------------------------------------------------------
# 출처(채널) 판별용 기본 OTA 목록: 표시이름 -> 메일 주소/본문에 나오는 키워드
# --------------------------------------------------------------------------
DEFAULT_OTAS: dict[str, list[str]] = {
    "Booking.com": ["booking.com"],
    "Agoda": ["agoda.com", "agoda"],
    "Expedia": ["expedia.com", "expediapartnercentral", "expedia"],
    "Hotels.com": ["hotels.com"],
    "Trip.com": ["trip.com", "ctrip"],
    "Airbnb": ["airbnb.com"],
    "야놀자": ["yanolja.com", "야놀자"],
    "여기어때": ["goodchoice.kr", "gccompany.co.kr", "여기어때"],
    "네이버예약": ["booking.naver.com", "네이버 예약", "네이버예약"],
    "인터파크": ["interpark.com"],
}

CHANNEL_CORPORATE = "기업"
CHANNEL_DIRECT = "직접/기타"

TYPE_NEW = "신규"
TYPE_MODIFY = "변경"
TYPE_CANCEL = "취소"
TYPE_UNKNOWN = "확인필요"

# 순서 중요: '취소'가 '예약'보다 먼저 검사돼야 '예약 취소'가 신규로 잡히지 않는다.
_TYPE_KEYWORDS = [
    (TYPE_CANCEL, ["cancel", "cancellation", "취소", "canceled", "cancelled"]),
    (TYPE_MODIFY, ["modif", "amend", "change", "변경", "수정", "updated reservation"]),
    (TYPE_NEW, ["new reservation", "new booking", "confirmed", "confirmation",
                "신규", "예약 확정", "예약확정", "예약 요청", "예약요청", "객실 예약",
                "숙박 요청", "booking from", "reservation request"]),
]

# 예약 메일이 아닌 것(뉴스레터, 정산서 등)을 걸러내기 위한 최소 조건
_RESERVATION_HINTS = ["예약", "reservation", "booking", "check-in", "check in",
                      "체크인", "투숙", "숙박", "room", "객실"]

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


@dataclass
class Reservation:
    channel: str = CHANNEL_DIRECT
    kind: str = TYPE_UNKNOWN
    guest: str = ""
    check_in: date | None = None
    check_out: date | None = None
    confirmation: str = ""
    room_type: str = ""
    rooms: str = ""
    company: str = ""
    is_reservation: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def nights(self) -> int | None:
        if self.check_in and self.check_out:
            return (self.check_out - self.check_in).days
        return None


# --------------------------------------------------------------------------
# 날짜 파싱
# --------------------------------------------------------------------------
def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(text: str, ref_year: int | None = None) -> date | None:
    """'2026-12-24', '2026.12.24', '2026년 12월 24일', '24 Dec 2026',
    'Dec 24, 2026', '12월 24일(목)' 같은 흔한 형식을 처리한다."""
    text = text.strip()
    ref_year = ref_year or datetime.now().year

    m = re.search(r"(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", text)
    if m:
        return _safe_date(int(m[1]), int(m[2]), int(m[3]))

    m = re.search(r"(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]{3})[a-z]*\.?,?\s+(20\d{2})", text)
    if m and m[2].lower() in _MONTHS:
        return _safe_date(int(m[3]), _MONTHS[m[2].lower()], int(m[1]))

    m = re.search(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})", text)
    if m and m[1].lower() in _MONTHS:
        return _safe_date(int(m[3]), _MONTHS[m[1].lower()], int(m[2]))

    m = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", text)
    if m:
        return _safe_date(ref_year, int(m[1]), int(m[2]))
    return None


_DATE_TOKEN = (r"((?:20\d{2}\s*[-./년]\s*\d{1,2}\s*[-./월]\s*\d{1,2}\s*일?)"
               r"|(?:\d{1,2}\s*(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+20\d{2})"
               r"|(?:[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d{2})"
               r"|(?:\d{1,2}\s*월\s*\d{1,2}\s*일))")

_CHECKIN_LABELS = r"(?:check[\s-]*in(?:\s*date)?|arrival(?:\s*date)?|체크\s*인|입실(?:일)?|도착일)"
_CHECKOUT_LABELS = r"(?:check[\s-]*out(?:\s*date)?|departure(?:\s*date)?|체크\s*아웃|퇴실(?:일)?|출발일)"


def _labeled_date(text: str, labels: str, ref_year: int) -> date | None:
    m = re.search(labels + r"\s*[:：]?\s*[^\n\d]{0,15}?" + _DATE_TOKEN, text, re.I)
    return parse_date(m[1], ref_year) if m else None


def _date_range(text: str, ref_year: int) -> tuple[date | None, date | None]:
    """'2026-12-24 ~ 2026-12-26' 처럼 한 줄에 범위로 적힌 경우."""
    m = re.search(_DATE_TOKEN + r"\s*(?:~|-|–|to|부터)\s*" + _DATE_TOKEN, text, re.I)
    if not m:
        return None, None
    return parse_date(m[1], ref_year), parse_date(m[2], ref_year)


# --------------------------------------------------------------------------
# 필드 추출
# --------------------------------------------------------------------------
_LABEL_END = r"\s*[:：]\s*"


def _field(text: str, labels: str, value: str = r"([^\n\r]+)") -> str:
    m = re.search(r"(?:^|\n)\s*[-*•]?\s*(?:" + labels + r")" + _LABEL_END + value, text, re.I)
    return m[1].strip(" \t*") if m else ""


def _guest(text: str) -> str:
    name = _field(text, r"guest\s*name|guest|booker\s*name|booker|name of guest|"
                        r"투숙객(?:\s*명|\s*이름)?|예약자(?:\s*명|\s*이름)?|고객명|성함|이용자")
    return re.split(r"\s{2,}|\(|/|,\s*\d", name)[0].strip()[:60]


def _confirmation(text: str, subject: str) -> str:
    labels = (r"booking\s*(?:number|no\.?|id|reference)|reservation\s*(?:number|no\.?|id)|"
              r"confirmation\s*(?:number|no\.?|code)|itinerary\s*(?:number|#)|"
              r"예약\s*번호|예약\s*코드|확인\s*번호")
    val = _field(text, labels, r"#?\s*([A-Za-z0-9][A-Za-z0-9\-]{3,30})")
    if val:
        return val
    m = re.search(r"(?:" + labels + r")\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-]{3,30})", subject, re.I)
    if m:
        return m[1]
    m = re.search(r"#\s*(\d{6,})", subject)
    return m[1] if m else ""


def detect_channel(sender: str, subject: str, body: str,
                   otas: dict[str, list[str]],
                   corp_domains: list[str], corp_names: list[str]) -> tuple[str, str]:
    """(채널, 기업명) 반환. 보낸 사람 주소를 가장 먼저 보고, 그다음 제목/본문을 본다."""
    sender_l = sender.lower()
    head = (subject + "\n" + body[:1500]).lower()

    for d in corp_domains:
        if d and d.lower() in sender_l:
            return CHANNEL_CORPORATE, d
    for name, keys in otas.items():
        if any(k.lower() in sender_l for k in keys):
            return name, ""
    for n in corp_names:
        if n and n.lower() in head:
            return CHANNEL_CORPORATE, n
    for name, keys in otas.items():
        if any(k.lower() in head for k in keys):
            return name, ""
    if re.search(r"기업\s*(?:예약|요금)|corporate\s*(?:rate|booking)|법인", head):
        return CHANNEL_CORPORATE, ""
    return CHANNEL_DIRECT, ""


def detect_kind(subject: str, body: str) -> str:
    subj = subject.lower()
    # 제목이 가장 믿을 만하므로 제목에서 먼저 찾는다.
    for kind, keys in _TYPE_KEYWORDS:
        if any(k in subj for k in keys):
            return kind
    head = body[:600].lower()
    for kind, keys in _TYPE_KEYWORDS:
        if any(k in head for k in keys):
            return kind
    return TYPE_UNKNOWN


def parse(sender: str, subject: str, body: str, *,
          otas: dict[str, list[str]] | None = None,
          corp_domains: list[str] | None = None,
          corp_names: list[str] | None = None,
          ref_year: int | None = None) -> Reservation:
    otas = otas or DEFAULT_OTAS
    ref_year = ref_year or datetime.now().year
    r = Reservation()

    r.channel, r.company = detect_channel(sender, subject, body, otas,
                                          corp_domains or [], corp_names or [])
    full = subject + "\n" + body
    r.is_reservation = any(h in full.lower() for h in _RESERVATION_HINTS)
    r.kind = detect_kind(subject, body)

    r.guest = _guest(body)
    r.confirmation = _confirmation(body, subject)
    r.room_type = _field(body, r"room\s*type|room|객실\s*(?:타입|유형|종류)?|룸\s*타입")[:60]
    r.rooms = _field(body, r"number of rooms|no\.? of rooms|rooms|객실\s*수", r"(\d{1,3})")

    r.check_in = _labeled_date(body, _CHECKIN_LABELS, ref_year)
    r.check_out = _labeled_date(body, _CHECKOUT_LABELS, ref_year)
    if not (r.check_in and r.check_out):
        a, b = _date_range(body, ref_year)
        r.check_in = r.check_in or a
        r.check_out = r.check_out or b

    if r.check_in and r.check_out and r.check_out <= r.check_in:
        r.notes.append("체크아웃 날짜가 체크인보다 빠름 - 원문 확인")
    if r.is_reservation and not r.check_in:
        r.notes.append("체크인 날짜를 찾지 못함 - 원문 확인")
    if r.is_reservation and r.kind == TYPE_UNKNOWN:
        r.notes.append("신규/변경/취소 구분 불가 - 원문 확인")
    return r
