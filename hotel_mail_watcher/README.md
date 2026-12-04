# 거성호텔 예약메일 알리미

회사 메일함을 **1분마다 자동으로 확인**해서 예약 메일(기업 계약 / OTA)을 찾아내고,
**새 예약·변경·취소가 오면 화면 맨 앞에 알림창 + 알림음**으로 알려주는 호텔 내부용 PC 프로그램입니다.

![메인 화면](docs/screenshot_main.png)

## 하는 일

| 기능 | 설명 |
|---|---|
| 자동 메일 확인 | 설정한 간격(기본 60초)마다 회사 메일함(IMAP)을 확인. 메일은 **읽기 전용**으로 열어서 '읽음' 표시·삭제 등 메일함을 전혀 바꾸지 않음 |
| 채널 분류 | Booking.com · Agoda · Expedia · Hotels.com · Trip.com · Airbnb · 야놀자 · 여기어때 · 네이버예약 · 인터파크 + **계약 기업(도메인/회사명으로 지정)** |
| 종류 분류 | 신규 / 변경 / **취소** / 확인필요 — 색으로 구분 |
| 정보 추출 | 투숙객, 체크인·체크아웃, 박수, 예약번호, 객실타입, 객실수 (한글·영문 메일 모두) |
| 놓침 방지 알림 | 새 예약이 오면 알림음 + **확인 버튼을 누를 때까지 닫히지 않는 알림창**. 창 제목에 미처리 건수 표시 |
| 처리 관리 | 더블클릭 → "처리완료"(처리한 직원 이름·시각 기록), 메모(예: PMS 입력완료) |
| 요약 | 미처리 / 미처리 취소 / 오늘 도착 / 오늘 수신 건수 |
| 체크인 임박 표시 | 체크인이 오늘~내일인 미처리 예약은 빨간 굵은 글씨 |
| 엑셀 내보내기 | CSV 저장(엑셀에서 한글 안 깨짐) — 인수인계·나이트 오딧 보고용 |

> ⚠ 자동 추출은 '보조' 입니다. OTA·기업마다 메일 양식이 달라 날짜 등을 못 찾으면
> `⚠ 원문확인` 으로 표시되며, 아래 칸에 **원문 메일이 그대로** 보이니 반드시 원문 기준으로 PMS 입력하세요.

## 설치 (Windows PC)

1. **Python 설치**: https://www.python.org/downloads/ 에서 설치 (설치 화면에서 *Add python.exe to PATH* 체크)
2. 이 `hotel_mail_watcher` 폴더를 PC에 복사
3. **체험해보기**: `run_demo.bat` 더블클릭 → 샘플 메일로 화면·알림 확인 (실제 메일 접속 안 함)
4. **실제 사용**:
   - `config.example.ini` 를 복사해서 `config.ini` 로 이름 변경
   - 메모장으로 열어 `[mail]` 의 host / username / password 입력, `[corporate]` 에 계약 기업 도메인·회사명 입력
   - `run.bat` 더블클릭

### 회사 메일 IMAP 설정 확인 (메일 관리자/IT 담당에게 문의)

| 메일 서비스 | host | 참고 |
|---|---|---|
| Gmail / Google Workspace | imap.gmail.com | 2단계 인증 후 **앱 비밀번호** 발급해서 입력 |
| 네이버웍스 | imap.worksmobile.com | 관리자 화면에서 IMAP 허용 필요 |
| 다음/카카오 메일 | imap.daum.net | 메일 환경설정에서 IMAP 사용 켜기 |
| Microsoft 365 / Outlook | outlook.office365.com | 회사 정책상 IMAP(기본인증)이 막혀 있을 수 있음 → IT 문의 |
| 호스팅 메일(카페24, 가비아 등) | 업체 안내 참조 | 대부분 993 포트 |

> 💡 가능하면 개인 계정이 아닌 **예약 전용 메일 계정**(예: reservation@...)을 연결하세요.

### PC 켜면 자동 실행

`Win + R` → `shell:startup` 입력 → 열린 폴더에 `run.bat` 의 **바로가기**를 넣으면 됩니다.

### .exe 파일로 만들기 (Python 없는 PC에 배포할 때)

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name 예약메일알리미 app.py
```
`dist\예약메일알리미.exe` 와 같은 폴더에 `config.ini`, `config.example.ini` 를 함께 두세요.

## 보안 / 운영 주의

- `config.ini` 에는 메일 비밀번호가 들어가므로 **공유 폴더·메신저·GitHub 에 올리지 마세요** (`.gitignore` 로 제외되어 있음).
- 예약 내역은 같은 폴더의 `reservations.db` 파일에만 저장됩니다(외부 전송 없음). 고객 개인정보이므로 이 PC 접근 권한을 관리하세요.
- 프론트 PC가 여러 대면 **한 대에서만** 실행하는 것을 권장 (처리완료 표시는 그 PC 안에만 저장됨).

## 파일 구성

| 파일 | 역할 |
|---|---|
| `app.py` | 화면(GUI), 알림창, 자동 확인 타이머 |
| `mail_client.py` | IMAP 접속, 메일 본문(텍스트/HTML)·한글 인코딩 처리 |
| `reservation_parser.py` | 채널·신규/변경/취소·투숙객·날짜·예약번호 추출 규칙 |
| `store.py` | SQLite 저장, 중복 방지, 처리완료, CSV 내보내기 |
| `watcher.py` | 설정 읽기, 메일 확인 1회 처리 |
| `demo_samples.py` | 체험용 샘플 메일 |
| `tests/` | 자동 테스트 (`python -m pytest tests`) |

## 새 OTA/양식 추가

- 새 OTA: `config.ini` 의 `[ota] extra = 이름=도메인` 에 추가
- 특정 OTA 메일에서 날짜/이름을 잘 못 읽으면: 그 메일 원문(개인정보 가린 것)을 개발자에게 전달 → `reservation_parser.py` 규칙과 `tests/` 에 예시 추가
