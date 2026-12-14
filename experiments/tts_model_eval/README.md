# 한국어 TTS 공급자 비교

## 목적과 평가 범위

운영 TTS 공급자를 이름이나 공개 지표만으로 교체하지 않고, 동일한 한국어 문장과 고정된 모델 리비전으로 직접 청취한다. 생성 WAV는 Git에 올리지 않으며, 모델·실행 경로·문장·생성 설정·파일 SHA-256을 manifest로 남겨 비교 계약만 버전 관리한다.

기본 평가 문장은 다음과 같다.

> 안녕하세요. 마음콜 통화 연습을 시작하겠습니다. 천천히 말씀해 주세요.

## 결과와 현재 상태

청취 평가로 선정한 배역 버전 2는 현재 서버의 [배역 계약](../../services/tts/casting.py) 및
[TTS 런타임](../../services/tts/service.py)에 연결되어 있다. 배역 버전 1의 매핑도 호환을 위해
보존한다. 기존 평가에서 선택한 다른 모델·음색을 사용하려면 별도 승인 및 런타임 계약이 필요하다.
선정과 서버 코드 연결은 확인했지만, 현재 운영 배포·실기기 청취·지연 검증 완료를 뜻하지 않는다.
운영 경계와 실제 배역 버전 2의 전체 매핑은
[공급자 및 배역 계약](../../docs/architecture/tts_provider_boundary.md#배역-버전-2),
[API 계약](../../docs/api-contract.md#tts-합성-계약)을 확인한다.

| 선정된 배역 | 버전 2 음색 | 선정·연결 경계 |
| --- | --- | --- |
| 예약·시청·고객센터 공유 상담원 | Qwen3-TTS Ryan | 사용자 승인 및 서버 매핑 |
| 배달 상담원 | Qwen3-TTS Vivian | 사용자 승인 및 서버 매핑 |
| 가족 아빠 | Qwen3-TTS Aiden | 사용자 승인 및 명시적 `personaId=father` |
| 가족 엄마 | 승인 ICL Voice Clone | VoiceDesign 후보 선정 및 Base Voice Clone 검증, 명시적 `personaId=mother` |
| 회사 상사 | Bark Small `v2/ko_speaker_5` | 사용자 승인 및 서버 매핑 |

[배역 선정 기록](../../artifacts/tts-casting/cast-v2-selection.json)은 승인·거절 사유,
모델 리비전과 생성 파일 해시를 보존한다. [역할별 Qwen 청취 manifest](../../artifacts/tts-role-auditions/cast-v2/qwen3-tts/manifest.json)
및 [승인된 엄마 음성 Voice Clone manifest](../../artifacts/tts-clone-prompts/cast-v2/family-mother-qwen3-1.7b-base-high-prosody-smooth-phrasing-icl/manifest.json)에 따른 기록이며
WAV나 운영 음성 자산 자체는 저장소에 포함하지 않는다.

## 비교 경계

| 공급자 | 실행 경계 | 비교 목적 |
|---|---|---|
| Qwen3-TTS 0.6B CustomVoice | Apple MPS 로컬 실행 | 고정 9개 음색 비교의 기준선 |
| NVIDIA MagpieTTS v2607 | NVIDIA 공식 Hugging Face Space | 한국어를 지원하는 5개 고정 음성 비교 |
| MeloTTS Korean | 격리된 Python 3.11 CPU 환경 | 단일 한국어 경량 모델의 속도·품질 기준선 |
| Chatterbox Multilingual V3 | 격리된 Python 3.11 Apple MPS 환경 | 호출 한도 없는 한국어 로컬 생성과 음성 복제 후보 |
| Bark Small | Python 3.11 Apple MPS 로컬 실행 | 기준 음성 없이 선택 가능한 한국어 프리셋 10개 비교 |
| Qwen3-TTS 1.7B VoiceDesign | Python 3.11 Apple MPS 로컬 실행 | 자연어 음색 지시로 가족 엄마 역할 후보 설계 |

Magpie 공식 Space 호출은 평가 전용이다. 입력 문장이 외부 NVIDIA Hugging Face Space로 전송되므로 실제 사용자 발화나 개인정보를 사용하지 않는다. 운영 API 공급자로 채택하려면 공개 데모가 아닌 고정 체크포인트 또는 정식 운영 엔드포인트를 별도로 구성해야 한다.

로컬에서 실행하는 Qwen과 MeloTTS는 Python·NumPy·PyTorch 난수 시드를 42로 고정하고 manifest에 기록한다. Magpie 공식 데모 API는 시드 입력을 제공하지 않으므로 모델·Space 리비전과 생성 파일 해시는 기록하되, 동일 WAV 바이트의 재생성을 보장하는 후보로 취급하지 않는다.

### 격리 환경과 재현성

MeloTTS는 `transformers==4.27.4`와 `librosa==0.9.1`을 요구한다. 현재 서버와 Qwen TTS의 의존성을 낮추지 않도록 반드시 별도 Linux 컨테이너에서만 실행한다. Librosa 0.9.1이 사용하는 `pkg_resources`를 제공하기 위해 평가 환경의 `setuptools`도 80.9.0으로 고정한다. 직접 관리하는 요구사항과 실제 합성에 성공한 전체 전이 의존성 잠금 파일을 분리해, 후보 갱신 의도와 재현 가능한 설치 결과를 함께 관리한다. 한국어 텍스트 처리에 내부적으로 사용하는 `kykim/bert-kor-base`는 현재 Hub SHA를 검증한 뒤 그 SHA 자체로 내려받고 manifest에 함께 기록한다.

Chatterbox는 `torch==2.6.0`과 `transformers==5.2.0`을 사용하므로 Qwen 운영 환경과 분리한다. PyPI 0.1.7 배포본에는 V3 모델 선택 API가 없어서, V3 API가 포함된 공식 소스 커밋을 고정했다. Perth 워터마킹 패키지가 선언하지 않은 `pkg_resources` 런타임 요구사항은 `setuptools==80.9.0`으로 명시한다. 워터마크를 비활성화하거나 V2를 V3로 기록하는 우회는 허용하지 않는다.

## 로컬 후보 비교와 채택 판단

Hugging Face는 모델 파일을 배포하는 저장소와 연산을 대신 수행하는 Space·Inference 서비스를 함께 제공한다. 모델 가중치를 고정해 로컬에서 실행하면 외부 Space의 요청 횟수 한도는 적용받지 않지만 로컬 장치와 자원을 사용한다. 공개 Space 호출에는 서비스의 GPU 사용 한도가 적용된다.

다음 라이선스·한국어 지원 표는 당시 비교 기록의 판단이며 최신 약관 확인을 대신하지 않는다.

| 후보 | 라이선스·한국어 | 역할 음성 구성 | 평가 당시 결정 |
|---|---|---|---|
| Chatterbox Multilingual V3 | MIT·한국어 공식 지원 | 내장 기준 음성 1개, 권리 확보된 기준 음성으로 복제 | Apple MPS 합성은 성공했으나 사용자 청취 평가에서 탈락 |
| Bark Small | MIT·한국어 공식 지원 | 한국어 V2 프리셋 10개 | 회사 역할에 `ko_speaker_5` 승인, 나머지 프리셋은 배역 후보에서 제외 |
| Qwen3-TTS 1.7B VoiceDesign | Apache-2.0·한국어 공식 지원 | 자연어 지시로 음색 설계 | 가족 엄마 역할 최종 음성 선정 완료 |
| OpenVoice V2 | MIT·한국어 공식 지원 | 기준 음성의 음색 복제 | 의존성이 오래됐고 별도 기준 음성이 필요해 2순위 |
| Fun-CosyVoice 3 | Apache-2.0·한국어 공식 지원 | 제로샷 음성 복제와 지시 기반 운율 | 향후 NVIDIA GPU 운영 서버 후보 |
| MeloTTS Korean | MIT·한국어 공식 지원 | 한국어 고정 음성 1개 | 경량 CPU 기준선 유지 |

Meta MMS-TTS Korean은 CC-BY-NC 4.0, XTTS-v2는 Coqui Public Model License, Fish Speech는 상업 이용에 별도 계약이 필요한 라이선스이므로 장기 운영 후보에서 제외한다. Piper는 공식 음성 목록에 한국어가 없고, VibeVoice 1.5B 공식 모델은 영어·중국어용이므로 제외한다.

Chatterbox·OpenVoice·CosyVoice로 여러 배역을 만들 때는 본인 녹음 또는 사용 범위에 명시적으로 동의한 성우 음성만 기준 음성으로 사용한다. 인터넷 영상이나 다른 TTS 결과를 임의로 복제하지 않는다. 공급자를 바꾸면 `Sofia`, `Aria` 같은 기존 모델의 음색 이름과 정체성도 이전되지 않으므로, 새 음성을 직접 듣고 새 배역 버전으로 승인해야 한다.

Bark는 전통적인 음소 기반 TTS가 아니라 생성형 text-to-audio 모델이다. 한국어 프리셋이 다양하다는 장점이 있지만 대본을 벗어난 발화나 비언어 소리를 만들 수 있으므로, 음색뿐 아니라 대본 충실도 검증을 반드시 함께 통과해야 한다.

### 가족 음색 선정과 검증

가족 엄마와 아빠는 하나의 음성으로 묶지 않는다. 모바일이 `personaId`로 통화 상대를
명시하고 서버가 배역 계약을 검증한다. VoiceDesign은 오프라인 후보 설계에만 사용하며,
승인된 음색은 Voice Clone의 고정 ICL 프롬프트로 재현한다.

엄마 배역은 VoiceDesign의 `reference_warm_everyday_mature_age_restrained_prosody`를
선정하고 1.7B Base Voice Clone ICL 프롬프트의 일곱 번째 후보를 최종 승인했다.
최초 억양, 전체 문장 처리 방식, 문장부호 제거·복원, 주 화자 온도 `0.9` → `1.05`
→ `1.15` 순서로 비교했고 보조 화자 온도는 `0.9`로 유지했다.
음색·프롬프트·시드·청취 거절 사유와 문장부호 변화는
[가족 통화 상대와 Voice Clone 검증 기록](../../docs/architecture/tts_provider_boundary.md#가족-통화-상대-계약),
[다화자 음향 기준 및 참조 데이터](../../docs/architecture/tts_voice_reference_data.md)에
보존되어 있다. `x-vector only` 모드는 품질 저하 가능성 때문에 제외했다.
승인된 운영 자산은 로컬 절대 경로로 설정해야 하며 저장소에 없는 자산을 승인되지 않은 음성으로
자동 대체하지 않는다.

## 생성 명령

저장소 루트에서 Python 3.11 환경으로 실행한다. Qwen/Bark 등 로컬 후보에 필요한
선택 의존성은 [requirements-tts.txt](../../requirements-tts.txt)를 확인한다.
Chatterbox와 MeloTTS는 아래처럼 격리한다. 출력 명령은 비교 자료 생성용이며
`--allow-network`가 있는 생성은 외부 통신 및 다운로드를 명시적으로 허용하므로
실제 사용자 발화와 개인정보를 입력하지 않는다. 기존 manifest 및 결과 파일은 덮어쓰지 않는다.

```bash
python -m scripts.generate_tts_auditions \
  --output-dir /absolute/path/to/qwen \
  --device mps \
  --dtype bfloat16

python -m scripts.generate_magpie_tts_auditions \
  --output-dir /absolute/path/to/magpie \
  --allow-network

python3.11 -m venv /absolute/path/to/chatterbox-eval
/absolute/path/to/chatterbox-eval/bin/python -m pip install \
  -r experiments/tts_model_eval/requirements-tts-eval-chatterbox.lock.txt
/absolute/path/to/chatterbox-eval/bin/python \
  -m scripts.generate_chatterbox_audition \
  --output-dir artifacts/tts-auditions/chatterbox-multilingual-v3 \
  --device mps \
  --allow-network

python -m scripts.generate_bark_korean_auditions \
  --output-dir artifacts/tts-auditions/bark-small-korean \
  --device mps \
  --seed 42 \
  --allow-network

python -m scripts.generate_qwen_role_casting_auditions \
  --output-dir artifacts/tts-role-auditions/cast-v2/qwen3-tts \
  --device mps \
  --dtype bfloat16

python -m scripts.generate_qwen_mother_voice_design_auditions \
  --output-dir artifacts/tts-role-auditions/cast-v2/qwen3-voice-design-family-mother \
  --device mps \
  --dtype bfloat16 \
  --allow-network

python -m scripts.generate_qwen_mother_voice_design_auditions \
  --output-dir artifacts/tts-role-auditions/cast-v2/qwen3-voice-design-family-mother-refinements/natural-everyday-mature-low \
  --device mps \
  --dtype bfloat16 \
  --design-id natural_everyday_mature_low

python -m scripts.generate_qwen_mother_voice_design_auditions \
  --output-dir artifacts/tts-role-auditions/cast-v2/qwen3-voice-design-family-mother-refinements/lower-fuller-corrections \
  --device mps \
  --dtype bfloat16 \
  --design-id natural_everyday_deep_alto \
  --design-id natural_everyday_contralto \
  --design-id natural_everyday_warm_husky

docker build \
  --file experiments/tts_model_eval/melotts.Dockerfile \
  --tag maeum-call-melotts-eval:2026-08-18 \
  experiments/tts_model_eval
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --env HOME=/tmp/melotts-home \
  --env HF_HOME=/tmp/melotts-home/huggingface \
  --volume "$PWD:/workspace" \
  maeum-call-melotts-eval:2026-08-18 \
  --output-dir /workspace/artifacts/tts-auditions/melotts-korean \
  --device cpu \
  --allow-network
```

UniDic 다운로드는 약 526MB이며, 한국어 합성에서도 MeloTTS가 일본어 모듈을 함께 초기화하기 때문에 필요하다. 한국어 G2P가 실행 중에 패키지를 설치하지 않도록 `python-mecab-ko`와 사전 버전도 평가 요구사항에 선제 고정했다. macOS의 대소문자 비구분 파일시스템에서는 한국어용 `mecab`과 일본어용 `MeCab` 패키지 경로가 충돌하므로, MeloTTS 평가는 digest가 고정된 Python 3.11 Linux 컨테이너에서 실행한다. 컨테이너는 `--rm`으로 실행해 종료 후 남겨두지 않는다. 이 추가 설치 비용과 언어별 모듈이 분리되지 않은 초기화 구조도 운영성 평가에 포함한다.

Dockerfile 전용 ignore 규칙은 빌드 컨텍스트에 평가 요구사항 파일만 포함한다. 소스 코드·환경 파일·로컬 산출물이 이미지 빌더로 전달되지 않도록 경계를 좁힌다.

## 청취 평가 기준

1. 대본 충실도: 누락·반복·원문 밖 발화가 없는가.
2. 한국어 발음: 받침, 조사, 외래어, 숫자 표현이 자연스러운가.
3. 전화 상황 적합성: 통화 음질에서도 의미와 감정이 분명한가.
4. 역할 다양성: 여러 시나리오에 구분 가능한 음색을 배정할 수 있는가.
5. 운영성: 모델 크기, 생성 시간, 실행 장비, 라이선스를 지속해서 관리할 수 있는가.

공식 지표의 CER와 WER는 평가 데이터와 단위가 달라 공급자 사이의 절대 순위로 사용하지 않는다. 최종 음색 배정은 동일 문장 청취 결과와 실제 시나리오 문장 평가를 모두 통과한 뒤 확정한다.

## 시나리오 배역 청취

아래는 초기 사용자 청취에 따른 **배역 버전 1의 과거 배역표**다. 현재 버전 2는 문서 상단에
연결한 배역 계약을 확인한다. Magpie의 공식 데모는 여기서 평가한 경로이며 운영 API 공급자
가용성을 보장하지 않는다.

| 카테고리 | 공급자 | 음색 | 시나리오 수 |
|---|---|---|---:|
| 예약 | NVIDIA Magpie | Sofia | 4 |
| 교수님 | Qwen3-TTS | Eric | 3 |
| 배달 | NVIDIA Magpie | Jason | 3 |
| 시청 | NVIDIA Magpie | Sofia | 3 |
| 고객센터 | NVIDIA Magpie | Sofia | 3 |
| 가족 | NVIDIA Magpie | Aria | 3 |
| 친구 | Qwen3-TTS | Serena | 5 |
| 연인 | Qwen3-TTS | Uncle Fu | 4 |
| 회사 | NVIDIA Magpie | Leo | 4 |

버전 1의 배역표는 32개 시나리오 키를 명시한다. 현재 버전 2는 중앙 LangGraph 레지스트리에서 시나리오별 배역을 구성하고 가족 시나리오의 두 역할을 구분한다.

시나리오별 대사는 해당 상세 그래프의 첫 업무 질문 또는 등록형 역할의 대표 응답으로 작성한다. 공급자 제한이 한쪽 결과를 지우지 않도록 로컬 Qwen 12개와 공식 Space 기반 Magpie 20개를 별도 산출물로 생성한다.

```bash
python -m scripts.generate_scenario_tts_auditions \
  --output-dir artifacts/tts-scenario-auditions/cast-v1/qwen3-tts \
  --provider qwen3-tts \
  --device mps \
  --dtype bfloat16 \
  --seed 42

python -m scripts.generate_scenario_tts_auditions \
  --output-dir artifacts/tts-scenario-auditions/cast-v1/nvidia-magpie \
  --provider nvidia-magpie \
  --allow-network
```

Magpie 생성은 Hugging Face ZeroGPU 사용 한도의 적용을 받는다. 한도가 소진되면 다른 공개 Space나 다른 음색으로 우회하지 않고 공식 한도 복구 후 다시 실행한다.
