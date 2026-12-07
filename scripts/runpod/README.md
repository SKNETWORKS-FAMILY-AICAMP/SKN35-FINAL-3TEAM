# Raon-1-mini 서버를 RunPod 에 다시 만들기

채팅·규정 안내 평가에 쓰는 LLM(KRAFTON Raon-1-mini)을 RunPod GPU 파드에 올리는 방법이다. 파드를 지워도 이 문서대로 하면 약 30분 안에 같은 서버를 다시 만들 수 있다. 2026-12-04에 쓴 파드 `raon-serve-migration`(4mcbk6v4kkaazx)과 같은 설정이다.

## 1. 파드 만들기 (RunPod 콘솔)

콘솔 https://console.runpod.io/pods → Deploy.

| 항목 | 값 |
|---|---|
| GPU | A40 × 1 (48GB). Secure cloud. 2026-12-04 기준 $0.59/시간 + 디스크 |
| 템플릿 | Runpod Pytorch 2.8.0 (`CUDA 12.8.1 · Ubuntu 24.04`, 이미지 `runpod/pytorch:2.2.0-cu1281-torch280-ubuntu2404`). 2026-12-04 기준 기본 선택은 CUDA 13.2.0판(`…-cu1320-…`)이다. 12.8.1판에서만 확인했으니 템플릿을 바꿀 수 있으면 12.8.1을 고른다 |
| 컨테이너 디스크 | 50GB. Raon 모델 19.7GB + Qwen3-8B 5GB + 빌드 |
| 볼륨 | 없음. 지우면 모델·빌드가 모두 사라지고, 다시 만들 때 받는다 |
| HTTP 포트 | 8080 (llama-server), 8888 (Jupyter) |

참고:
- Raon-1-mini는 28.8B 파라미터라 GPU 메모리가 약 20GB 필요하다. 24GB GPU는 문맥을 줄여야 할 수 있다.
- 포트를 나중에 바꾸면 파드가 다시 시작돼 `/workspace` 밖이 지워진다. 처음 만들 때 넣는다.
- 멈춘(Stop) 파드를 다시 켜면 GPU가 없을 수 있다. 이때 "migrate"를 누르면 빈 디스크로 새 파드가 생긴다. 쓰지 않을 때는 멈추기보다 지우고(Terminate) 다시 만드는 편이 깔끔하다.

## 2. 서버 설치 (약 20분)

콘솔의 파드 → Connect 탭 → "Jupyter Lab" 링크를 연다.
- 주소: `https://<파드ID>-8888.proxy.runpod.net`
- 토큰: 링크의 `?token=` 값

두 값을 내 셸에만 넣는다. 저장소나 `.env`에는 넣지 않는다.

```bash
export POD_JUPYTER=https://<파드ID>-8888.proxy.runpod.net POD_TOKEN=<토큰>
```

설치 스크립트를 올린다.

```bash
.venv/bin/python scripts/runpod/pod_run.py upload scripts/runpod/setup_raon.sh workspace/setup_raon.sh
```

```bash
.venv/bin/python scripts/runpod/pod_run.py upload scripts/runpod/swap_model.sh workspace/swap_model.sh
```

설치를 백그라운드로 시작한다.

```bash
.venv/bin/python scripts/runpod/pod_run.py run "nohup bash /workspace/setup_raon.sh >/dev/null 2>&1 &" 10
```

진행 상황을 본다. "서버 준비됨"이 나오면 끝이다.

```bash
.venv/bin/python scripts/runpod/pod_run.py run "tail -5 /workspace/raon.log" 10
```

`setup_raon.sh`가 하는 일 (이 폴더의 스크립트):
1. KRAFTON llama.cpp 포크(`krafton-ai/llama.cpp`, 브랜치 `raon-1-mini`)를 CUDA로 빌드한다.
2. `KRAFTON/Raon-1-mini-gguf`의 `raon-1-mini-Q4_K_M.gguf`를 받는다.
3. `llama-server`를 켠다.
   - 포트 8080, 모델 이름 `raon-1-mini`
   - 문맥 24,576, 슬롯 1개
   - `--reasoning-effort none`, `enable_thinking: false`

Jupyter Lab 터미널에서 `bash /workspace/setup_raon.sh`를 직접 돌려도 된다.

확인:

```bash
curl -s https://<파드ID>-8080.proxy.runpod.net/v1/models
```

## 3. 앱·평가에서 쓰기

내 셸에서 설정한다. `.env`의 팀 기본값은 건드리지 않는다.

```bash
export LLM_BASE_URL=https://<파드ID>-8080.proxy.runpod.net/v1 LLM_MODEL=raon-1-mini LLM_API_KEY=none LLM_CONTEXT_TOKENS=24576 LLM_TIMEOUT_SECONDS=120
```

- `LLM_CONTEXT_TOKENS`: llama-server에는 문맥 길이를 물어볼 수 없어 직접 준다.
- 평가 실행 방법과 결과: `docs/evaluation/2026-12-04-규정안내-RAG-평가.md`의 "다시 재는 방법".

## 4. 모델 바꾸기 (같은 파드, 포트 8080)

Qwen3-8B로 바꾼다. 파일이 없으면 먼저 받는다 (약 5GB).

```bash
.venv/bin/python scripts/runpod/pod_run.py run "bash /workspace/swap_model.sh qwen" 600
```

Raon으로 되돌린다.

```bash
.venv/bin/python scripts/runpod/pod_run.py run "bash /workspace/swap_model.sh raon" 600
```

Qwen으로 쓸 때는 `LLM_MODEL=qwen3-8b`로 바꾼다.

## 5. 끄기

- 콘솔 → 파드 → ⋮ → Terminate.
- 볼륨이 없으므로 모델과 빌드도 함께 지워진다. 다시 쓰려면 1번부터 하면 된다.
- 켜 둔 시간만큼 과금된다 (A40 약 $0.60/시간).

## 주의

- 프록시 주소(`https://<파드ID>-8080.proxy.runpod.net`)는 인터넷에 공개돼 있다. 서버는 `--api-key` 없이 켜진다. 주소를 아는 사람은 누구나 쓸 수 있으니 공유하지 않는다.
- 오래 켜 둘 거라면 `setup_raon.sh`의 서버 명령에 `--api-key <값>`을 넣고, `LLM_API_KEY`에 같은 값을 준다.
- 실제 고객 정보가 든 질문은 보내지 않는다. 앱이 주민·카드·계좌번호를 가리기는 하지만, 외부 GPU 서버다.
