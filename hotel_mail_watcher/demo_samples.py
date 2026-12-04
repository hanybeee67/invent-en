"""메일 계정 없이 프로그램을 시험해 볼 수 있는 가짜(샘플) 예약 메일.

실행: python app.py --demo
"""
from datetime import date, datetime, timedelta

from mail_client import MailItem


def samples() -> list[MailItem]:
    t = date.today()
    d = lambda n: (t + timedelta(days=n))  # noqa: E731
    now = datetime.now()
    return [
        MailItem(1, "<demo-1@booking.com>", now - timedelta(hours=5),
                 "Booking.com <noreply@booking.com>",
                 f"New reservation - Booking number 4417283910",
                 f"""Booking.com
Reservation details
Booking number: 4417283910
Guest name: John Smith
Check-in: {d(0).strftime('%a, %d %b %Y')}
Check-out: {d(2).strftime('%a, %d %b %Y')}
Room type: Deluxe Double Room
Number of rooms: 1
Total price: KRW 280,000"""),
        MailItem(2, "<demo-2@agoda.com>", now - timedelta(hours=4),
                 "Agoda <no-reply@agoda.com>",
                 "Booking Cancellation - Booking ID 987654321",
                 f"""Agoda booking cancelled
Booking ID: 987654321
Guest Name: KIM MINSU
Arrival: {d(3).strftime('%B %d, %Y')}
Departure: {d(4).strftime('%B %d, %Y')}
Room: Standard Twin"""),
        MailItem(3, "<demo-3@samsung.com>", now - timedelta(hours=3),
                 "홍길동 과장 <gildong.hong@samsung.com>",
                 "[삼성전자] 출장 숙박 예약 요청드립니다",
                 f"""안녕하세요, 삼성전자 총무팀 홍길동입니다.
아래와 같이 기업 계약요금으로 객실 예약 요청드립니다.

- 투숙객: 이영희 책임, 박철수 선임
- 체크인: {d(1).year}년 {d(1).month}월 {d(1).day}일
- 체크아웃: {d(3).year}년 {d(3).month}월 {d(3).day}일
- 객실 타입: 비즈니스 트윈
- 객실 수: 2
감사합니다."""),
        MailItem(4, "<demo-4@yanolja.com>", now - timedelta(hours=2),
                 "야놀자 <partner@yanolja.com>",
                 "[야놀자] 예약 변경 안내 (예약번호 YN20261204-5521)",
                 f"""[야놀자] 예약이 변경되었습니다.
예약번호: YN20261204-5521
예약자명: 최지우
입실일: {d(0).isoformat()}
퇴실일: {d(1).isoformat()}
객실: 스탠다드 더블"""),
        MailItem(5, "<demo-5@expedia.com>", now - timedelta(minutes=40),
                 "Expedia Partner Central <hotel@expediapartnercentral.com>",
                 "Expedia Booking Confirmation - Itinerary # 72910038441",
                 f"""Itinerary #: 72910038441
Guest: Maria Garcia
Check-in Date: {d(5).strftime('%b %d, %Y')}
Check-out Date: {d(8).strftime('%b %d, %Y')}
Room Type: Superior King"""),
        MailItem(6, "<demo-6@internal>", now - timedelta(minutes=10),
                 "총무팀 <admin@geosung-hotel.co.kr>",
                 "12월 직원 회식 안내",
                 "이번 달 회식은 금요일입니다."),   # 예약과 무관 → 무시돼야 함
    ]


def live_sample(n: int) -> MailItem:
    """데모 모드에서 '새 메일 도착'을 흉내 낼 때 쓰는 메일."""
    t = date.today() + timedelta(days=1)
    return MailItem(100 + n, f"<demo-live-{n}-{datetime.now().timestamp()}@trip.com>",
                    datetime.now(), "Trip.com <ebooking@trip.com>",
                    f"New Booking - Booking No. TC{88000 + n}",
                    f"""Booking No.: TC{88000 + n}
Guest Name: WANG LEI
Check-in: {t.isoformat()}
Check-out: {(t + timedelta(days=1)).isoformat()}
Room Type: Deluxe Twin""")
