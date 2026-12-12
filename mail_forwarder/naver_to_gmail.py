"""네이버 메일함의 새 메일을 Gmail 받은편지함으로 옮겨 담는 스크립트.

동작 방식
- 네이버 IMAP(imap.naver.com)에서 지난번 이후 새로 도착한 메일(UID 기준)을 읽습니다.
- 원본 메일을 그대로 Gmail IMAP(imap.gmail.com)의 받은편지함에 넣습니다(APPEND).
  → 보낸 사람, 받은 시간, 제목, 첨부파일이 원본 그대로 유지되고, 읽지 않음 상태로 들어갑니다.
- 네이버 쪽 메일은 건드리지 않습니다(읽음 표시도 하지 않음).
- 어디까지 옮겼는지는 state 파일(JSON)에 기록해 중복 전달을 막습니다.

필요한 환경변수
  NAVER_USER       네이버 아이디 (예: hanybeee67)
  NAVER_PASSWORD   네이버 비밀번호 또는 애플리케이션 비밀번호(2단계 인증 사용 시)
  GMAIL_USER       Gmail 주소
  GMAIL_APP_PASSWORD  Gmail 앱 비밀번호(16자리)
선택
  STATE_FILE       기본값: mail_forwarder/state.json
  FIRST_RUN_HOURS  처음 실행할 때 몇 시간 전 메일부터 옮길지(기본 24)
  GMAIL_LABEL      Gmail 라벨 이름(기본 "Naver"). 빈 값이면 라벨을 붙이지 않음
"""

import datetime as dt
import imaplib
import json
import os
import re
import sys

NAVER_HOST = "imap.naver.com"
GMAIL_HOST = "imap.gmail.com"
MAILBOX = "INBOX"


def env(name, default=None, required=True):
    value = os.environ.get(name, default)
    if required and not value:
        sys.exit(f"[오류] 환경변수 {name} 가 비어 있습니다.")
    return value


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(path, state):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f)


def check(result, what):
    typ, data = result
    if typ != "OK":
        raise RuntimeError(f"{what} 실패: {typ} {data!r}")
    return data


def uid_list(data):
    return [int(x) for x in (data[0] or b"").split()]


def add_label(gmail, append_data, label):
    """방금 넣은 메일에 Gmail 라벨을 붙입니다(실패해도 전달 자체는 유지)."""
    try:
        text = b" ".join(x for x in append_data if isinstance(x, bytes)).decode()
        m = re.search(r"APPENDUID \d+ (\d+)", text)
        if m:
            gmail.uid("STORE", m.group(1), "+X-GM-LABELS", f'("{label}")')
    except Exception as e:  # noqa: BLE001
        print(f"라벨 붙이기 실패(무시): {e}")


def main():
    naver_user = env("NAVER_USER")
    naver_pw = env("NAVER_PASSWORD")
    gmail_user = env("GMAIL_USER")
    gmail_pw = env("GMAIL_APP_PASSWORD").replace(" ", "")
    state_file = env("STATE_FILE", "mail_forwarder/state.json", required=False)
    first_hours = int(env("FIRST_RUN_HOURS", "24", required=False))
    label = env("GMAIL_LABEL", "Naver", required=False)

    state = load_state(state_file)

    naver = imaplib.IMAP4_SSL(NAVER_HOST, 993)
    check(naver.login(naver_user, naver_pw), "네이버 로그인")
    check(naver.select(MAILBOX, readonly=True), "네이버 받은편지함 열기")
    uidvalidity = int(naver.untagged_responses.get("UIDVALIDITY", [b"0"])[0])

    if state.get("uidvalidity") == uidvalidity and "last_uid" in state:
        last_uid = int(state["last_uid"])
        uids = uid_list(check(naver.uid("SEARCH", None, f"UID {last_uid + 1}:*"), "검색"))
        uids = [u for u in uids if u > last_uid]  # 'n:*'는 새 메일이 없어도 마지막 1통을 돌려줌
    else:
        since = (dt.datetime.now() - dt.timedelta(hours=first_hours)).strftime("%d-%b-%Y")
        uids = uid_list(check(naver.uid("SEARCH", None, f"SINCE {since}"), "검색"))
        last_uid = 0
        print(f"처음 실행(또는 기록 초기화): {since} 이후 메일부터 옮깁니다.")

    print(f"새 메일 {len(uids)}통")
    if not uids:
        state.update(uidvalidity=uidvalidity, last_uid=max([last_uid] + uids))
        save_state(state_file, state)
        naver.logout()
        return

    gmail = imaplib.IMAP4_SSL(GMAIL_HOST, 993)
    check(gmail.login(gmail_user, gmail_pw), "Gmail 로그인")
    if label:
        check(gmail.select(MAILBOX), "Gmail 받은편지함 열기")

    moved = 0
    try:
        for uid in sorted(uids):
            data = check(naver.uid("FETCH", str(uid), "(INTERNALDATE BODY.PEEK[])"), f"메일 {uid} 읽기")
            raw, date = None, None
            for part in data:
                if isinstance(part, tuple):
                    raw = part[1]
                    date = imaplib.Internaldate2tuple(part[0])
            if raw is None:
                print(f"메일 UID {uid}: 내용이 비어 있어 건너뜀")
            else:
                date_str = imaplib.Time2Internaldate(date) if date else None
                appended = check(gmail.append(MAILBOX, None, date_str, raw), f"메일 {uid} Gmail에 넣기")
                if label:
                    add_label(gmail, appended, label)
                moved += 1
            state.update(uidvalidity=uidvalidity, last_uid=uid)
            save_state(state_file, state)  # 한 통마다 기록 → 중간에 실패해도 중복 없음
    finally:
        print(f"Gmail로 옮긴 메일: {moved}통")
        gmail.logout()
        naver.logout()


if __name__ == "__main__":
    main()
