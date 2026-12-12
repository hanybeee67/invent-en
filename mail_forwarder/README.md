# 네이버 메일 → Gmail 자동 전달

하루 두 번(한국 시간 08:07, 20:07) 네이버 받은편지함에 새로 온 메일을 Gmail 받은편지함으로 옮겨 담습니다.

- 보낸 사람, 제목, 받은 시간, 첨부파일이 원본 그대로 유지됩니다.
- Gmail에서는 읽지 않은 메일로 들어오고 `Naver` 라벨이 붙습니다.
- 네이버 쪽 메일은 그대로 남습니다(읽음 처리도 하지 않음).
- 처음 실행할 때는 최근 24시간 안에 온 메일부터 옮깁니다.

## 1. 네이버 준비
1. 네이버 메일 → 환경설정 → **POP3/IMAP 설정** → IMAP/SMTP 사용 **사용함** → 저장
2. 네이버 2단계 인증을 쓰고 있다면: 네이버 내정보 → 보안설정 → 2단계 인증 → **애플리케이션 비밀번호** 생성
   (2단계 인증을 쓰지 않는다면 평소 비밀번호를 쓰게 되는데, 보안상 2단계 인증 + 앱 비밀번호를 권장)

## 2. Gmail 준비
1. Google 계정 → 보안 → **2단계 인증** 켜기
2. https://myaccount.google.com/apppasswords 에서 앱 비밀번호(16자리) 생성

## 3. GitHub에 비밀번호 등록
저장소 → Settings → Secrets and variables → Actions → **New repository secret** 으로 4개 등록:

| 이름 | 값 |
|---|---|
| `NAVER_USER` | 네이버 아이디 (`@naver.com` 앞부분) |
| `NAVER_PASSWORD` | 네이버 애플리케이션 비밀번호 |
| `GMAIL_USER` | Gmail 주소 |
| `GMAIL_APP_PASSWORD` | Gmail 앱 비밀번호 16자리 |

## 4. 첫 실행
저장소 → Actions → **Naver mail -> Gmail** → **Run workflow** 버튼. 초록색 체크가 뜨면 Gmail을 확인하세요.

시간을 바꾸려면 `.github/workflows/naver-to-gmail.yml`의 `cron` 줄을 고치면 됩니다(UTC 기준, 한국 시간 - 9시간).
