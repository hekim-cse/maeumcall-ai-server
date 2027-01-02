# 실행 환경과 설치

## Python 3.11 개발 환경 구성

`.python-version`을 단일 버전 기준으로 사용한다. Python 3.11 설치 후 저장소의 구성 스크립트를 실행한다.

```bash
# macOS Homebrew 예시
brew install python@3.11

./scripts/bootstrap_python.sh
```

다른 운영체제에서는 `python3.11` 명령을 제공하도록 Python 3.11을 설치한 뒤 같은 스크립트를 실행한다. 기존 `.venv`가 다른 Python 버전이면 스크립트는 덮어쓰지 않고 중단한다.

## 가상환경 활성화

```bash
source .venv/bin/activate
# .env가 없을 때 생성
test -f .env || cp .env.example .env
```

## 선택 의존성 설치

기본 서버·개발·테스트 의존성은 구성 스크립트가 설치한다. 로컬 Kanana 모델이나 TTS가 필요한 경우에만 선택 의존성을 추가한다.

### 로컬 Kanana

```bash
python -m pip install -r requirements-ml.txt
# 기존 .env에서 HF_LOCAL_MODEL_ENABLED=1 설정
# 최초 다운로드에는 HF_LOCAL_FILES_ONLY=0 사용. 캐시 준비 후 HF_LOCAL_FILES_ONLY=1로 전환 권장
```

### 음성 합성

```bash
# macOS. 다른 운영체제에서도 SoX 실행 파일을 먼저 설치합니다.
brew install sox
python -m pip install -r requirements-tts.txt
# 기존 .env를 편집합니다.
# Apple Silicon 검증값: TTS_ENABLED=1, TTS_DEVICE=mps, TTS_DTYPE=bfloat16
# 고정 리비전을 내려받은 뒤 TTS_LOCAL_FILES_ONLY=1 유지
# 엄마 배역은 승인 manifest와 safetensors가 있는 저장소 밖 절대 경로를
# TTS_VOICE_CLONE_MANIFEST_PATH에 지정
```

9개 음색을 같은 문장으로 비교하려면 기존 WAV가 없는 절대 경로를 지정한다. 결과 WAV는 Git에 넣지 않고 manifest의 모델 리비전과 SHA-256으로 식별한다.

```bash
python -m scripts.generate_tts_auditions \
  --output-dir /absolute/path/to/voice-auditions \
  --device mps \
  --dtype bfloat16 \
  --allow-network
```

첫 생성 이후에는 `--allow-network`를 제거해 고정 리비전의 로컬 캐시만 사용한다. Apple MPS는 FlashAttention을 지원하지 않으므로 코드가 명시적으로 PyTorch eager attention 경로를 사용한다.

## PostgreSQL 시작과 스키마 적용

로컬 API에서 Compose의 DB를 사용하려면 `.env`의 `POSTGRES_PASSWORD`에 URL에 안전한 비밀번호를 넣고 아래 주소의 `PASSWORD`도 같은 값으로 바꾼다.

```dotenv
DATABASE_URL=postgresql+asyncpg://maeumcall:PASSWORD@127.0.0.1:5432/maeumcall
```

사용자 인증 기능에는 `KAKAO_APP_ID`, `FIREBASE_PROJECT_ID`, 32바이트 이상의 별도 인증용 HMAC 비밀값, Firebase Admin 자격 증명이 필요하다. 비밀값은 환경 변수에 직접 넣거나 `AUTH_SUBJECT_HMAC_SECRET_FILE`·`BASELINE_ID_HMAC_SECRET_FILE`에 저장소 밖 절대 경로를 지정하며, 같은 비밀값의 두 방식을 동시에 설정하지 않는다. 로컬 파일은 소유자만 읽을 수 있도록 권한을 제한하고, 인증용 HMAC 비밀값은 음성 기준선 식별자 비밀값과 분리한다.

```bash
docker compose up -d --wait postgres
alembic upgrade head
```

기존 데이터의 이관 절차는 [기준선 저장 설계](../architecture/voice_baseline_postgresql.md)와 [사용자 문서 이관](../architecture/auth_identity_boundary.md)을 따른다. 두 이관 도구 모두 dry-run으로 검증한 뒤 `--apply`로 적용한다.

## 서버 실행

```bash
python -m uvicorn main:app --reload
```

또는 이식 가능한 실행 스크립트를 사용할 수 있다.

```bash
./run_server.sh --reload
```

로컬 실행 스크립트의 기본 포트는 8000이다.

## Docker 핵심 실행 환경

`.env.example`을 기준으로 URL-safe `POSTGRES_PASSWORD`와 서버 설정을 준비한 뒤 PostgreSQL, 일회성 Alembic 마이그레이션, API를 순서대로 실행한다.

```bash
docker compose up --build --detach
docker compose ps --all
```

Docker API는 `http://127.0.0.1:8001`을 사용한다. 현재 `core-runtime`은 대용량 로컬 NLU·TTS 패키지와 모델 자산을 포함하지 않으며 Compose에서 두 기능을 명시적으로 비활성화한다. 따라서 `/health`는 200이지만 `/health/ready`는 `local_nlu` 미준비를 503으로 공개한다.

사용이 끝나면 영속 PostgreSQL 볼륨을 보존한 채 컨테이너를 중지한다.

```bash
docker compose down
```

[컨테이너 구성과 실행 순서](../architecture/container_runtime.md)

## 테스트

```bash
# 네트워크 없이 재현 가능한 기본 검증
python -m pytest -q

# 로컬 모델을 포함한 수동 통합 검증
HF_LOCAL_MODEL_ENABLED=1 HF_LOCAL_FILES_ONLY=0 \
  python -m pytest -m "integration and not postgres" tests/integration -v

# 실제 PostgreSQL 저장소 통합 검증
# 별도 테스트 DB의 접속 주소를 셸에 export한 뒤 실행
: "${TEST_DATABASE_URL:?테스트 전용 DB 주소를 설정하세요}"
DATABASE_URL="$TEST_DATABASE_URL" alembic upgrade head
python -m pytest -m postgres tests/integration -v
```

CI별 검증 범위와 실행 기록은 [평가 문서](../evaluation/README.md#ci-확인-기록)에 정리했다.

## 모델과 API 사용 조건

기본 설정에서는 로컬 Kanana와 TTS가 꺼져 있다. 등록형 16개 시나리오의 기본 생성기는 OpenAI이므로 해당 API 키가 필요하다. 평가 실행기에서 Kanana로 대체한 설정은 일반 서버 실행에 자동 적용되지 않는다.

환경변수는 [설정 예시](../../.env.example), 오류와 준비 상태는 [API 안내](../api/README.md#오류와-실행-상태)를 참고한다.

## 배포와 데이터 이관

모델 가중치와 사용자 음성은 저장소에 넣지 않는다. TTS 캐시와 가족 역할의 승인 음성 자산도 실행 환경에서 따로 제공한다.

- [컨테이너 구성과 ML 실행 계층](../architecture/container_runtime.md)
- [로컬 Kubernetes 실습](../../deploy/kind/README.md)
- [AWS 소형 서버 실습과 당시 정리 기록](../architecture/aws_small_lab.md)
- [인증과 기존 사용자 문서 이관](../architecture/auth_identity_boundary.md)
- [기준선 데이터 이관과 트랜잭션](../architecture/voice_baseline_postgresql.md)

[문서 안내](../README.md) · [대표 README](../../README.md)
