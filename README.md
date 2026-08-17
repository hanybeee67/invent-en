# Everest Inventory System

에베레스트 레스토랑 7개 지점의 재고·구매·판매를 관리하는 시스템입니다.
Streamlit 웹 화면과 POS 연동용 REST API로 구성되어 있습니다.

Inventory, purchasing and sales management for Everest Restaurant's seven
branches: a Streamlit web app plus a REST API for POS integration.

---

## 주요 기능 (Features)

| 기능 | 설명 |
|------|------|
| 재고 등록 / 수정 | 지점별 품목의 현재 수량과 최소 필요 수량 관리 |
| 재고 조회 / 출력 | 지점·카테고리·기간별 조회, HTML·CSV 다운로드 |
| 구매 / 발주 | 구매처별 자동 분류, 문자 발송, 입고 확정 시 재고 자동 반영 |
| 입출고 기록 | IN/OUT 기록 시 재고 자동 갱신, 재고 부족 출고 차단 |
| 사용량 분석 | 월별·지점별·품목별 출고량 집계 |
| 월간 보고서 | Excel(다중 시트) 및 PDF 요약 생성 |
| 데이터 관리 | 엑셀 대량 업로드, 백업 / 복원, 스냅샷 |
| 판매 / 원가 | 메뉴 판매 시 레시피 기반 재고 자동 차감, 원가·마진 기록 |
| POS 연동 API | 결제 완료 시 재고 자동 차감, 재고 부족 알림 조회 |

---

## 빠른 시작 (Quick start)

```bash
git clone https://github.com/hanybeee67/invent-en.git
cd invent-en

python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # 비밀번호 등 설정
streamlit run app-en.py
```

POS 연동 API를 함께 띄우려면:

```bash
uvicorn api_server:app --host 127.0.0.1 --port 8000 --reload
```

---

## 설정 (Configuration)

모든 설정은 환경변수로 합니다. 전체 목록은 [`.env.example`](.env.example) 참고.

### 반드시 설정해야 하는 값

| 변수 | 이유 |
|------|------|
| `MANAGER_PASSWORD_HASH` | 관리자 로그인. 설정하지 않으면 운영 환경에서 로그인이 **모두 거부**됩니다. |
| `INTERNAL_API_KEY` | POS 연동 인증. 설정하지 않으면 API가 **503으로 거부**합니다. |

비밀번호 해시 생성:

```bash
python -m utils.security 'your-password'
# → pbkdf2_sha256$200000$...  이 값을 MANAGER_PASSWORD_HASH 에 넣습니다
```

### 데이터 저장 위치

`config.py`가 순서대로 결정합니다:

1. `DATA_DIR` 환경변수 (명시적 지정)
2. `/data` — Render 영구 디스크가 마운트된 경우
3. `<프로젝트>/data` — 로컬 개발

> ⚠️ 클라우드에서 영구 디스크 없이 3번으로 동작하면 **재시작할 때마다 데이터가
> 사라집니다.** 이 상태일 때 앱 상단과 `/api/health` 응답에 경고가 표시됩니다.

---

## 단위 규칙 (중요)

레시피(`recipe_db.csv`)는 모든 재료를 **그램(g)** 으로 저장하고, 재고는 매장이
세는 단위(kg, L, box, ea …)로 저장합니다. 판매 시 자동 차감은 이 둘을 환산해야
가능합니다.

| 재고 단위 | 판매 시 자동 차감 |
|-----------|-------------------|
| `kg` `g` `mg` `근` | ✅ 가능 |
| `L` `mL` `cc` | ✅ 가능 (1 mL ≈ 1 g 기준) |
| `box` `ea` `pcs` `팩` `봉지` … | ❌ 불가 — 판매 화면에 '확인 필요'로 표시, 수동 차감 |

개수 단위는 한 상자가 몇 그램인지 알 수 없으므로 **추정하지 않고 알려줍니다.**
추정해서 차감하면 재고 숫자가 조용히 망가지기 때문입니다.

---

## POS 연동 API

모든 인증 필요 엔드포인트는 `X-API-Key` 헤더를 요구합니다.

| Method | Endpoint | 설명 |
|--------|----------|------|
| `GET` | `/api/health` | 상태 확인 (인증 불필요) |
| `GET` | `/api/menus` | 등록된 메뉴 목록 |
| `GET` | `/api/recipe/ingredients?menuId=…&servings=1` | 메뉴별 식재료·원가 |
| `POST` | `/api/inventory/out` | 판매분 재고 차감 |
| `GET` | `/api/inventory/alerts?branch_id=1` | 지점별 재고 부족 목록 |

### 재고 차감 요청 예시

```bash
curl -X POST https://<host>/api/inventory/out \
  -H "X-API-Key: $INTERNAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
        "branch_id": 1,
        "order_id": "pos-20260817-0042",
        "items": [
          { "item_id": "치킨머커니", "qty": 2 },
          { "item_id": "갈릭난",     "qty": 3 }
        ]
      }'
```

**`order_id`를 반드시 보내세요.** 이 값이 있으면 네트워크 타임아웃 후 POS가
재시도해도 같은 판매가 두 번 차감되지 않습니다.

응답의 `alerts` 배열에는 최소 재고 미달 품목과 자동 차감이 불가능한 품목이
들어옵니다.

---

## 배포 (Render.com)

[`render.yaml`](render.yaml)이 서비스 정의를 담고 있습니다.

- `start.sh`가 Caddy 리버스 프록시 뒤에서 Streamlit(UI)과 uvicorn(API)을
  하나의 포트로 서비스합니다.
- 자식 프로세스가 하나라도 죽으면 컨테이너 전체가 종료되어 Render가 재시작합니다.
  (v2에서는 API가 죽어도 화면은 살아 있어 연동 장애를 아무도 몰랐습니다.)
- 헬스체크: `/api/health`
- 영구 디스크를 `/data`에 마운트해야 데이터가 보존됩니다 (유료 플랜 필요).

---

## 프로젝트 구조

```
app-en.py           Streamlit 화면 (표시 전용 — 데이터 로직 없음)
api_server.py       POS 연동 FastAPI 서버
config.py           모든 설정과 파일 경로의 단일 기준점
core/
  logic.py          재고 도메인 로직 (화면과 API가 공유)
  storage.py        원자적 쓰기 · 파일 잠금 · 스키마 정규화
  units.py          레시피(g) ↔ 재고 단위 환산
utils/
  security.py       비밀번호 해싱 · 세션 · 로그인 잠금
  backup.py         백업 생성 / 복원 / 정리
  drive_utils.py    거래명세서 Google Drive 업로드
tests/              pytest 스위트 (130개)
data/               레시피·원가 기준 데이터 (CSV)
```

**설계 원칙:** 화면과 API는 반드시 `core/logic.py`를 통해서만 데이터를 읽고
씁니다. v2에서는 `app-en.py`가 자체 데이터 계층 사본을 갖고 있었고, 그것이
화면과 API가 서로 다른 파일을 보게 된 원인이었습니다.

---

## 테스트

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest
```

130개 테스트가 저장 계층의 원자성, 단위 환산, 재고 로직, 인증, 그리고 앱
전체 렌더링(위젯 키 중복 등 크래시 회귀)을 검증합니다.

---

## 변경 이력

버전별 변경 내용은 [CHANGELOG.md](CHANGELOG.md)를 참고하세요.
