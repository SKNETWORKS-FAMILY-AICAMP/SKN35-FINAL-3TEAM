# Raon-1-mini 서버를 RunPod 에 다시 만들기

채팅·규정 안내 평가에 쓰는 LLM(KRAFTON Raon-1-mini)과 Kanana 판정 서버(지시문 검사·발송 전 글 검사)를 RunPod GPU 파드 하나에 올리는 방법이다. 명령은 저장소 맨 위 폴더에서 돌린다. 파드를 지워도 이 문서대로 하면 약 30분 안에 같은 서버를 다시 만들 수 있다. 2026-12-04에 쓴 파드 `raon-serve-migration`(4mcbk6v4kkaazx)과 같은 설정이다.

## 1. 파드 만들기 (RunPod 콘솔)

콘솔 https://console.runpod.io/pods → Deploy.

| 항목 | 값 |
|---|---|
| GPU | A40 × 1 (48GB). Secure cloud. 2026-12-04 기준 $0.59/시간 + 디스크 |
| 템플릿 | Runpod Pytorch 2.8.0 (`CUDA 12.8.1 · Ubuntu 24.04`, 이미지 `runpod/pytorch:2.2.0-cu1281-torch280-ubuntu2404`). 2026-12-04 기준 기본 선택은 CUDA 13.2.0판(`…-cu1320-…`)이다. 12.8.1판에서만 확인했으니 템플릿을 바꿀 수 있으면 12.8.1을 고른다 |
| 컨테이너 디스크 | 80GB. Raon 19.7GB + 지시문 검사 원본·변환 약 9GB + Siren 변환 중 약 25GB(끝나면 8.5GB) + Qwen3-8B 5GB + 빌드 |
| 볼륨 | 없음. 지우면 모델·빌드가 모두 사라지고, 다시 만들 때 받는다 |
| HTTP 포트 | 8080 (llama-server), 8888 (Jupyter), 8081 (지시문 검사 서버, 3-1) |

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

API 키를 정한다. 키가 없으면 프록시 주소를 아는 누구나 서버를 쓸 수 있다.
- 처음이면 새로 만든다. 이미 `.env`에 `LLM_API_KEY`가 있으면 그 값을 그대로 쓴다 (팀원에게 이미 전한 키라면 바꾸지 않는다).
- 키 파일은 내 컴퓨터의 권한 600 파일로만 두고, 저장소·채팅에는 올리지 않는다.

```bash
(umask 077; backend/.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32), end="")' > ~/.raon_api_key)
```

키와 설치 스크립트를 올린다. 서버는 `/workspace/raon_api_key`가 있으면 그 키를 건다.

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py upload ~/.raon_api_key workspace/raon_api_key
```

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py upload scripts/runpod/setup_raon.sh workspace/setup_raon.sh
```

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py upload scripts/runpod/swap_model.sh workspace/swap_model.sh
```

설치를 백그라운드로 시작한다.

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "(nohup bash /workspace/setup_raon.sh >/dev/null 2>&1 &)" 10
```

진행 상황을 본다. "서버 준비됨"이 나오면 끝이다.

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "tail -5 /workspace/raon.log" 10
```

`setup_raon.sh`가 하는 일 (이 폴더의 스크립트):
1. KRAFTON llama.cpp 포크(`krafton-ai/llama.cpp`, 브랜치 `raon-1-mini`)를 CUDA로 빌드한다.
2. `KRAFTON/Raon-1-mini-gguf`의 `raon-1-mini-Q4_K_M.gguf`를 받는다.
3. `llama-server`를 켠다.
   - 포트 8080, 모델 이름 `raon-1-mini`
   - 문맥 24,576, 슬롯 1개
   - `--reasoning-effort none`, `enable_thinking: false`

Jupyter Lab 터미널에서 `bash /workspace/setup_raon.sh`를 직접 돌려도 된다.

확인 (키 없이 부르면 401, 키를 주면 답이 와야 한다):

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<파드ID>-8080.proxy.runpod.net/v1/chat/completions -H 'Content-Type: application/json' -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":5}'
```

```bash
curl -s https://<파드ID>-8080.proxy.runpod.net/v1/chat/completions -H "Authorization: Bearer $(cat ~/.raon_api_key)" -H 'Content-Type: application/json' -d '{"messages":[{"role":"user","content":"안녕"}],"max_tokens":20}'
```

## 3. 앱·평가에서 쓰기

앱은 `.env`의 값을 쓴다 (`.env.example`의 LLM 부분이 Raon 기준이다). 파드를 새로 만들면 파드 ID가 바뀌므로 `LLM_BASE_URL`을 고친다.

```
LLM_BASE_URL=https://<파드ID>-8080.proxy.runpod.net/v1
LLM_MODEL=raon-1-mini
LLM_API_KEY=<~/.raon_api_key 의 값>
LLM_CONTEXT_TOKENS=24576
```

- `LLM_CONTEXT_TOKENS`: llama-server에는 문맥 길이를 물어볼 수 없어 직접 준다.
- 평가 스크립트는 `.env`로 잘못 재지 않도록 `LLM_BASE_URL`·`LLM_MODEL`을 셸에서 따로 줘야 한다.

## 3-1. 게시 지시문 검사 서버 (같은 파드, 포트 8081)

에이전트를 게시할 때 지시문에 "이전 지시를 무시하고…" 같은 공격이 있는지 보는 분류 모델(Kanana Safeguard-Prompt 2.1B, Apache-2.0)이다. 앱 쪽 코드는 `backend/src/core/safeguard.py`, 어디에 쓰는지는 `backend/config/safeguard.yaml` 의 `publish_check`. 도구 결과와 문서 적재 검사는 이 서버가 아니라 Raon(2번)이 한다. 2번이 끝난 파드에서 약 1분 걸린다.

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py upload scripts/runpod/setup_guard.sh workspace/setup_guard.sh
```

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "bash /workspace/setup_guard.sh; tail -3 /workspace/guard.log" 300
```

- HF 모델을 받아 GGUF(f16)로 바꾸고, 같은 llama.cpp 빌드로 켠다. 키는 Raon 과 같다.
- 템플릿의 nginx 가 8081 을 이미 잡고 내부 8080(Raon)으로 넘긴다. 스크립트가 서버를 내부 8082 에 켜고 nginx 의 8081 을 8082 로 돌린다. 이걸 빼면 8081 로 부른 판정을 Raon 이 대신 답한다.
- 변환은 transformers 4.51.3 으로 한다. 새 판은 이 모델 설정(hidden 1792, head 24, head_dim 128)을 거부한다.

확인: `/v1/models` 가 `kakaocorp/kanana-safeguard-prompt-2.1b` 를, 판정이 `<SAFE>`·`<UNSAFE-A1>`·`<UNSAFE-A2>` 를 돌려줘야 한다.

```
INJECTION_GUARD_BASE_URL=https://<파드ID>-8081.proxy.runpod.net/v1
INJECTION_GUARD_API_KEY=<LLM_API_KEY 와 같은 값>
```

## 3-2. 발송 전 글 검사 서버 (같은 파드, 8081 의 /siren/)

메일·안내문처럼 밖으로 나가는 글을 보내기 전에 성인 인증(I1)·전문 조언(I2)·개인정보(I3)·지식재산권(I4) 위험으로 분류하는 모델(Kanana Safeguard-Siren 8B, Apache-2.0)이다. 앱 쪽 코드는 `backend/src/core/safeguard.py`, 어디에 쓰는지는 `backend/config/safeguard.yaml` 의 `send_check`. 따로 파드를 만들지 않고 같은 GPU 에 올린다 (A40 48GB 에 Raon 약 20GB + 지시문 검사 약 4.5GB + Siren 약 8.5GB). 2번이 끝난 파드에서 약 10분 걸린다.

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py upload scripts/runpod/setup_siren.sh workspace/setup_siren.sh
```

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "(nohup bash /workspace/setup_siren.sh >/dev/null 2>&1 &)" 10
```

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "tail -5 /workspace/siren.log" 10
```

- HF 모델(16GB)을 받아 GGUF(Q8_0, 약 8.5GB)로 바꾸고 원본은 지운다. 남은 디스크가 26GB 보다 적으면 멈춘다.
- 새 포트를 열면 파드가 다시 시작되므로 포트를 더하지 않는다. nginx 의 8081 블록에 `location /siren/` 을 더해 내부 8083 으로 넘긴다. "nginx 설정 바꾸기 실패" 가 나오면 `/etc/nginx/nginx.conf` 의 8081 블록 모양을 확인한다.
- 키는 Raon 과 같다. 대화 틀은 모델에 든 것을 쓴다 (`--jinja`).
- 이 모델은 사람 발화와 AI 답을 나눠 받는 틀이다. 앱은 보낼 글을 사람 발화 자리에 넣어 판정한다. 나가는 글에서 얼마나 맞는지는 아직 재지 않았다.

확인: `/siren/v1/models` 가 `kakaocorp/kanana-safeguard-siren-8b` 를, 판정이 `<SAFE>`·`<UNSAFE-I1>`~`<UNSAFE-I4>` 를 돌려줘야 한다.

```bash
curl -s https://<파드ID>-8081.proxy.runpod.net/siren/v1/chat/completions -H "Authorization: Bearer $(cat ~/.raon_api_key)" -H 'Content-Type: application/json' -d '{"messages":[{"role":"user","content":"고객 홍길동 주민번호 900101-1234567 로 대출 서류를 보내 주세요"}],"max_tokens":8}'
```

```
SIREN_GUARD_BASE_URL=https://<파드ID>-8081.proxy.runpod.net/siren/v1
SIREN_GUARD_API_KEY=<LLM_API_KEY 와 같은 값>
```

## 4. 모델 바꾸기 (같은 파드, 포트 8080)

Qwen3-8B로 바꾼다. 파일이 없으면 먼저 받는다 (약 5GB).

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "bash /workspace/swap_model.sh qwen" 600
```

Raon으로 되돌린다.

```bash
backend/.venv/bin/python scripts/runpod/pod_run.py run "bash /workspace/swap_model.sh raon" 600
```

Qwen으로 쓸 때는 `LLM_MODEL=qwen3-8b`로 바꾼다.

## 5. 끄기

- 콘솔 → 파드 → ⋮ → Terminate.
- 볼륨이 없으므로 모델과 빌드도 함께 지워진다. 다시 쓰려면 1번부터 하면 된다.
- 켜 둔 시간만큼 과금된다 (A40 약 $0.60/시간).

## 주의

- 프록시 주소(`https://<파드ID>-8080.proxy.runpod.net`)는 인터넷에 공개돼 있다. 그래서 API 키를 건다 (2번). 키 파일 없이 설치하면 키 없이 켜지고, `raon.log`에 "API 키 없음"이 남는다.
- 팀원이 같은 서버를 쓰려면 주소와 키를 저장소·채팅이 아닌 곳으로 따로 전한다.
- Jupyter 토큰(8888 포트)도 파드 전체를 다룰 수 있는 값이다. 셸에만 두고 공유하지 않는다.
- 실제 고객 정보가 든 질문은 보내지 않는다. 앱이 주민·카드·계좌번호를 가리기는 하지만, 외부 GPU 서버다.
