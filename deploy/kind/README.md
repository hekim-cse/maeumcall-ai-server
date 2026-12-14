# 로컬 Kubernetes 실습

## 목적과 적용 범위

이 구성은 Docker 기반 `kind` 클러스터에서 PostgreSQL, Alembic 마이그레이션 Job, 로컬 NLU 모델을 사용하는 API를 순서대로 실행하는 실습용입니다. `hostPath` 모델 캐시와 로컬 이미지, 더미 자격 증명을 사용하므로 AWS·운영 클러스터에 그대로 적용하지 않습니다. TTS는 비활성화합니다.

| 매니페스트 | 역할 |
| --- | --- |
| [postgres.yaml](postgres.yaml) | PostgreSQL Deployment, Service 및 테스트 데이터를 저장할 PVC |
| [migrate.yaml](migrate.yaml) | Alembic `upgrade head` 실행 Job |
| [api.yaml](api.yaml) | 모델 캐시 읽기 전용 마운트, API Deployment·Service, 헬스체크 |

## 준비 및 실행

### 1. 이미지와 로컬 모델 캐시

Docker Engine, `kubectl`, `kind`가 필요합니다. API 매니페스트의 메모리 요청량은 5Gi, 한도는 7Gi이며 PostgreSQL과 클러스터 실행에 추가 여유가 필요합니다. 다음 명령은 저장소 루트에서 실행합니다.

고정 NLU 모델 캐시는 약 4.3GB이며, [모델 캐시 준비 스크립트](../../scripts/prepare_hf_model_cache.py)로 다운로드합니다. 아래 호스트 캐시 경로는 실제 절대 경로로 바꿉니다. 로컬 실습 전용 kubeconfig를 사용해 기존 클러스터를 잘못 변경하지 않도록 합니다.

```bash
export HF_MODEL_CACHE_DIR=/absolute/path/to/huggingface/cache
export LAB_KUBECONFIG=/tmp/maeumcall-kind-kubeconfig

docker build --target core-runtime --tag maeum-call-ai-server:2.2.0-core .
docker build --target ml-runtime --tag maeum-call-ai-server:2.2.0-ml .
mkdir -p "$HF_MODEL_CACHE_DIR"
docker run --rm --user 0:0 \
  --volume "$HF_MODEL_CACHE_DIR:/models" --env HF_HOME=/models \
  --entrypoint python maeum-call-ai-server:2.2.0-ml \
  -m scripts.prepare_hf_model_cache

cat > /tmp/maeumcall-kind-config.yaml <<EOF_KIND
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
    extraMounts:
      - hostPath: $HF_MODEL_CACHE_DIR
        containerPath: /models
        readOnly: true
EOF_KIND

kind create cluster --name maeumcall-lab \
  --config /tmp/maeumcall-kind-config.yaml \
  --kubeconfig "$LAB_KUBECONFIG"
kind load docker-image maeum-call-ai-server:2.2.0-core \
  maeum-call-ai-server:2.2.0-ml --name maeumcall-lab
```

### 2. 실습용 Secret 및 데이터베이스

다음 Secret은 **로컬 확인 전용 더미값**입니다. 실제 OpenAI·Firebase·Kakao 호출에 사용하지 않으며, 외부 인증 성공을 입증하지 않습니다. 실자격 증명은 저장소에 넣지 않습니다.

```bash
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  create namespace maeumcall-lab

kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab create secret generic maeumcall-lab \
  --from-literal=POSTGRES_PASSWORD=lab-only-password \
  --from-literal='DATABASE_URL=postgresql+asyncpg://maeumcall:lab-only-password@postgres:5432/maeumcall' \
  --from-literal=OPENAI_API_KEY=lab-no-external-openai-requests \
  --from-literal=BASELINE_ID_HMAC_SECRET=lab-only-baseline-secret-32-characters \
  --from-literal=AUTH_SUBJECT_HMAC_SECRET=lab-only-subject-secret-32-characters \
  --from-literal=KAKAO_APP_ID=lab-only-kakao-app \
  --from-literal=FIREBASE_PROJECT_ID=lab-only-firebase-project

kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  apply -f deploy/kind/postgres.yaml
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab rollout status deployment/postgres --timeout=180s
```

### 3. 마이그레이션 및 API 실행

```bash
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab delete job maeumcall-migrate --ignore-not-found
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  apply -f deploy/kind/migrate.yaml
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab wait --for=condition=complete job/maeumcall-migrate --timeout=180s
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  apply -f deploy/kind/api.yaml
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab rollout status deployment/maeumcall-api --timeout=300s
```

## 검증과 상태

별도 터미널에서 로컬 포트 포워딩을 실행합니다.

```bash
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab port-forward service/maeumcall-api 18001:8001
```

다른 터미널에서 서비스 준비 상태 및 병원 예약 한 턴을 확인합니다. OpenAI가 필요한 등록형 시나리오나 외부 인증 기능은 이 더미 자격 증명 환경의 검증 대상이 아닙니다.

```bash
curl --fail-with-body http://127.0.0.1:18001/health/ready
curl --fail-with-body -H 'Content-Type: application/json' \
  -d '{"category":"예약","title":"병원 예약","description":"훈련 예약","userMessage":"안과 진료 예약을 하고 싶습니다.","history":[]}' \
  http://127.0.0.1:18001/chat
```

`/health/ready`의 OpenAI·인증 항목은 이 환경에서 더미 설정의 존재나 구성 상태만 확인하며 실제 외부 API 인증을 뜻하지 않습니다. 첫 통화 응답의 `conversationState`, `scenarioState`, `simulation.externalEffect`도 별도로 확인합니다.

2026-10-09 Apple Silicon Docker 환경에서 kind v0.33.0/Kubernetes v1.37.0으로 실습한 기록이 있습니다. 당시 PostgreSQL과 API Pod가 `1/1 Running`, 마이그레이션 Job은 `Complete`, `/health/ready`와 병원 예약 한 턴은 HTTP 200으로 응답했습니다. 병원 예약은 `asking_time`으로 전이되었으며 약 36.9초가 걸렸습니다. 이는 당시 CPU 단일 실습 기록으로 최신 성능 벤치마크·운영 배포·현재 실행 중임을 의미하지 않습니다.

## 중지·재개 및 정리

포트 포워딩을 중단한 다음 API만 중지하면 모델이 점유한 메모리를 반환할 수 있습니다. PostgreSQL과 클러스터는 이 방법으로 종료되지 않습니다.

```bash
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab scale deployment/maeumcall-api --replicas=0
```

재개할 때는 API replica를 1로 되돌리고 rollout을 확인합니다.

```bash
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab scale deployment/maeumcall-api --replicas=1
kubectl --kubeconfig "$LAB_KUBECONFIG" --context kind-maeumcall-lab \
  -n maeumcall-lab rollout status deployment/maeumcall-api --timeout=300s
```

실습이 끝나고 **전용 클러스터의 테스트 DB까지 삭제해도 될 때만** 다음 명령으로 정리합니다. 로컬 Docker 이미지와 호스트 모델 캐시의 삭제는 별도 작업입니다.

```bash
kind delete cluster --name maeumcall-lab --kubeconfig "$LAB_KUBECONFIG"
```

## 관련 문서

- [컨테이너 실행 환경](../../docs/architecture/container_runtime.md)
- [AWS 비공개 소형 실습 기록](../../docs/architecture/aws_small_lab.md)
- [프로젝트 README](../../README.md)
