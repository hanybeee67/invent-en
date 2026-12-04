import sys
from datetime import date
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import demo_samples  # noqa: E402
import reservation_parser as rp  # noqa: E402
import watcher  # noqa: E402
from mail_client import parse_message  # noqa: E402
from store import Store  # noqa: E402

S = watcher.load_settings(Path(__file__).resolve().parents[1] / "config.example.ini")


def p(sender, subject, body):
    return rp.parse(sender, subject, body, otas=S.otas, corp_domains=S.corp_domains,
                    corp_names=S.corp_names, ref_year=2026)


def test_booking_new():
    r = p("noreply@booking.com", "New reservation - Booking number 4417283910",
          "Booking number: 4417283910\nGuest name: John Smith\n"
          "Check-in: Thu, 24 Dec 2026\nCheck-out: Sat, 26 Dec 2026\nRoom type: Deluxe Double")
    assert (r.channel, r.kind, r.guest, r.confirmation) == ("Booking.com", "신규", "John Smith", "4417283910")
    assert (r.check_in, r.check_out, r.nights) == (date(2026, 12, 24), date(2026, 12, 26), 2)


def test_cancel_beats_reservation_word():
    r = p("no-reply@agoda.com", "예약 취소 안내", "예약번호: 12345678\n체크인: 2026-12-24")
    assert r.kind == "취소" and r.channel == "Agoda"


def test_corporate_by_domain_and_korean_dates():
    r = p("hong@samsung.com", "출장 숙박 예약 요청",
          "투숙객: 이영희\n체크인: 2026년 12월 5일\n체크아웃: 2026년 12월 7일\n객실 수: 2")
    assert r.channel == "기업" and r.company == "samsung.com"
    assert r.check_in == date(2026, 12, 5) and r.rooms == "2"


def test_corporate_by_name_in_body():
    r = p("someone@gmail.com", "숙박 예약 문의", "LG전자 출장자 예약 부탁드립니다. 입실 12월 3일")
    assert r.channel == "기업" and r.check_in == date(2026, 12, 3)


def test_date_range_and_full_month():
    r = p("x@trip.com", "New Booking", "Stay: 2026-12-24 ~ 2026-12-27\nGuest Name: WANG LEI")
    assert (r.check_in, r.check_out) == (date(2026, 12, 24), date(2026, 12, 27))
    assert rp.parse_date("December 7th, 2026") == date(2026, 12, 7)


def test_missing_data_is_flagged():
    r = p("x@expedia.com", "Booking", "Please see attached.")
    assert r.channel == "Expedia" and r.notes


def test_html_mail_body_is_flattened():
    m = MIMEMultipart("alternative")
    m["From"] = "=?utf-8?b?7JW864aA7J6Q?= <partner@yanolja.com>"
    m["Subject"] = "=?utf-8?b?W+yVvOuGgOyekF0g7Iug6rec7JiI7JW9?="
    m["Message-ID"] = "<abc@yanolja.com>"
    m["Date"] = "Fri, 04 Dec 2026 10:00:00 +0900"
    m.attach(MIMEText("<table><tr><td>예약번호</td><td>YN-1234</td></tr>"
                      "<tr><td>입실일</td><td>2026-12-24</td></tr></table>", "html", "utf-8"))
    item = parse_message(7, m.as_bytes())
    assert item.sender.startswith("야놀자") and "신규" in item.subject
    r = p(item.sender, item.subject, item.body)
    assert r.confirmation == "YN-1234" and r.check_in == date(2026, 12, 24)


def test_ingest_dedupes_and_skips_unrelated(tmp_path):
    st = Store(tmp_path / "t.db")
    mails = demo_samples.samples()
    ids = watcher.ingest(st, mails, S)
    assert len(ids) == 5                      # 회식 공지는 제외
    assert watcher.ingest(st, mails, S) == []  # 두 번째엔 중복 없음
    st.set_handled(ids[0], True, "NA")
    assert st.summary()["open"] == 4
    assert st.export_csv(tmp_path / "o.csv") == 5
