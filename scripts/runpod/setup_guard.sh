#!/usr/bin/env bash
# 툴 결과 지시문 검사 서버 (RunPod 파드 안에서, setup_raon.sh 다음에): Kanana Safeguard-Prompt 를 GGUF 로 바꿔 포트 8081 로 연다.
#   bash /workspace/setup_guard.sh   (약 5분. 진행은 /workspace/guard.log, 서버 로그는 /workspace/guard_server.log)
# 앱 설정: INJECTION_GUARD_BASE_URL=https://<파드ID>-8081.proxy.runpod.net/v1, INJECTION_GUARD_API_KEY=LLM_API_KEY 와 같은 값
# 파드를 만들 때 HTTP 포트 8081 을 열어 둬야 한다 (나중에 열면 파드가 다시 시작된다). 앱 쪽 코드는 backend/src/core/middleware/injection_guard.py
exec >>/workspace/guard.log 2>&1
say(){ echo "[$(date +%H:%M:%S)] $*"; }
REPO=kakaocorp/kanana-safeguard-prompt-2.1b
HF_DIR=/workspace/models/kanana-safeguard-prompt-hf
GGUF=/workspace/models/kanana-safeguard-prompt-f16.gguf
cd /workspace/raon-llama || { say "먼저 setup_raon.sh 를 돌리세요"; exit 1; }
say "시작"
if [ ! -f "$GGUF" ]; then
  hf download "$REPO" --local-dir "$HF_DIR" >/workspace/guard_download.log 2>&1 || { say "모델 받기 실패"; exit 1; }
  say "모델 받기 완료"
  # 변환에 필요한 것만 설치한다 (requirements 파일은 torch 를 CPU 판으로 바꿀 수 있어 쓰지 않는다).
  # transformers 는 모델 카드의 4.51.3 으로 고정: 새 판은 hidden_size(1792)가 head 수(24)의 배수가 아니라고 설정을 거부한다
  PKGS=("transformers==4.51.3" "huggingface_hub<1.0" sentencepiece protobuf)
  pip install -q "${PKGS[@]}" 2>/dev/null || pip install -q --break-system-packages "${PKGS[@]}"
  python convert_hf_to_gguf.py "$HF_DIR" --outtype f16 --outfile "$GGUF" >/workspace/guard_convert.log 2>&1 \
    || { say "GGUF 변환 실패 (guard_convert.log)"; exit 1; }
  say "GGUF 변환 완료"
fi
KEY=(); [ -s /workspace/raon_api_key ] && KEY=(--api-key-file /workspace/raon_api_key)   # Raon 서버와 같은 키
# RunPod 템플릿의 nginx 가 이미 8081 을 잡고 내부 8080(Raon)으로 넘긴다. 검사 서버는 내부 8082 에 켜고,
# nginx 의 8081 이 8082 로 넘기게 바꾼다 (바꾸지 않으면 8081 로 부른 판정을 Raon 이 대신 답한다).
# location / 의 것만 바꾼다 (setup_siren.sh 가 넣은 location /siren/ 은 8083 그대로)
INNER=8082
NGINX=/etc/nginx/nginx.conf
if grep -q "listen 8081;" "$NGINX"; then
  perl -0pi -e 's/(listen 8081;.*?location \/ \{.*?proxy_pass http:\/\/localhost:)\d+/${1}'$INNER'/s' "$NGINX" && nginx -s reload \
    && say "nginx 8081 → $INNER" || { say "nginx 설정 바꾸기 실패"; exit 1; }
fi
pkill -f -- "--port $INNER" ; sleep 2
# 슬롯 4개 × 문맥 4,096 (앱이 조각을 4개씩 동시에 보낸다). 판정은 토큰 하나라 생성은 짧다
nohup build/bin/llama-server -m "$GGUF" --alias "$REPO" -c 16384 -np 4 -ngl 99 --jinja \
  --host 127.0.0.1 --port $INNER "${KEY[@]}" >/workspace/guard_server.log 2>&1 &
for i in $(seq 60); do
  curl -sf "http://127.0.0.1:$INNER/health" >/dev/null && { say "검사 서버 준비됨 (내부 $INNER, 밖 8081)"; exit 0; }
  sleep 3
done
say "검사 서버가 3분 안에 안 켜짐 (guard_server.log)"
