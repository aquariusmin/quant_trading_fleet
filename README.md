# Quant Trading Fleet

**Quant Trading Fleet**는 한국 투자 증권(KIS)과 바이낸스(Binance)를 한 곳에서 관리하는 풀스택 자동 매매 플랫폼입니다. 원래는 파이썬 CLI 봇들로 돌리던 걸 웹 대시보드 하나로 합쳤습니다. 모니터링, 봇 제어, 매매 내역 관리, 전략 파라미터 조정을 여기서 다 할 수 있어요.

## 할 수 있는 것

- KIS(국내/해외 주식)와 바이낸스(가상화폐 선물) 잔고를 실시간으로 봅니다.
- KOSPI 변동성 돌파, 미주 돌파, 크립토 돌파, 듀얼 모멘텀 봇을 웹 UI에서 바로 실행/중지할 수 있어요.
- 체결 내역은 전부 SQLite DB에 남습니다. 나중에 언제든 다시 보면서 복기할 수 있어요.
- `K-값`이나 투자 금액 같은 파라미터는 코드를 고치지 않고 웹에서 바로 바꿔 적용합니다.
- 타임존(KST) 동기화, 중복 매수 방지 로직, 에러 방어 코드를 넣었습니다. 실전 매매를 생각하고 넣은 부분이에요.

## 기술 스택

- **Backend:** FastAPI (Python 3.11), SQLAlchemy (ORM)
- **Frontend:** React, TypeScript, Vite, Vanilla CSS
- **Database:** SQLite (로컬 파일 기반, 영구 저장)
- **Container:** Docker, Docker Compose (멀티 스테이지 빌드)
- **Brokers:** CCXT (Binance), KIS API Wrapper

## 시작하기

### 1. 환경 설정
`.env` 파일을 만들고 API 키를 넣습니다.
```bash
cp .env.example .env
# .env 파일을 열어 실제 키 값으로 수정하세요.
```

### 2. 어플리케이션 실행
Docker Compose로 전체를 빌드하고 실행합니다.
```bash
docker compose up --build -d
```

### 3. 접속
브라우저에서 아래 주소로 들어가면 됩니다.
**http://localhost:8000**

## 프로젝트 구조

- `backend/`: FastAPI API 서버 및 비동기 봇 매니저 로직
- `frontend/`: React 대시보드 어플리케이션
- `brokers/`: KIS 및 바이낸스 API 통신 인터페이스 (매매 기록 로깅 포함)
- `strategies/`: 변동성 돌파 및 듀얼 모멘텀 전략 로직
- `config/`: 환경 변수 및 DB 기반 동적 설정 관리
- `logs/`: API 토큰 캐시 및 시스템 로그 저장

## 주의 사항
- 투자를 돕는 도구일 뿐이고, 투자 결과에 대한 책임은 전부 사용자 본인에게 있습니다.
- 처음 실행할 때는 꼭 `Settings` 탭에서 **Mock/Testnet** 모드인지 확인하고, 테스트 거래부터 해 보시는 걸 권합니다.
