#!/usr/bin/env bash
# 발송 전 글 검사 서버 (RunPod 파드 안에서, setup_raon.sh 다음에): Kanana Safeguard-Siren 8B 를 GGUF(Q8_0)로 바꿔 켠다.
#   bash /workspace/setup_siren.sh   (약 10분. 진행은 /workspace/siren.log, 서버 로그는 /workspace/siren_server.log)
# 새 포트를 열면 파드가 다시 시작되므로, 이미 열린 8081(지시문 검사)의 nginx 에 /siren/ 경로를 더해 내부 8083 으로 넘긴다.
# 앱 설정: SIREN_GUARD_BASE_URL=https://<파드ID>-8081.proxy.runpod.net/siren/v1, SIREN_GUARD_API_KEY=LLM_API_KEY 와 같은 값
# 앱 쪽 코드는 backend/src/core/safeguard.py (판정 지점은 backend/config/safeguard.yaml 의 send_check)
exec >>/workspace/siren.log 2>&1
say(){ echo "[$(date +%H:%M:%S)] $*"; }
REPO=kakaocorp/kanana-safeguard-siren-8b
HF_DIR=/workspace/models/kanana-safeguard-siren-hf
GGUF=/workspace/models/kanana-safeguard-siren-q8_0.gguf
INNER=8083
NEED_GB=26   # 받기 16GB + Q8_0 결과 8.5GB + 여유
cd /workspace/raon-llama || { say "먼저 setup_raon.sh 를 돌리세요"; exit 1; }
say "시작"
if [ ! -f "$GGUF" ]; then
  FREE=$(df -BG --output=avail /workspace | tail -1 | tr -dc '0-9')
  [ "$FREE" -ge "$NEED_GB" ] || { say "디스크 부족: ${FREE}GB 남음, ${NEED_GB}GB 필요 (README 1번의 컨테이너 디스크)"; exit 1; }
  hf download "$REPO" --local-dir "$HF_DIR" >/workspace/siren_download.log 2>&1 || { say "모델 받기 실패"; exit 1; }
  say "모델 받기 완료"
  # Llama 구조라 llama.cpp 변환기가 바로 읽는다. 변환에 필요한 것만 설치한다 (torch 를 CPU 판으로 바꾸지 않게)
  PKGS=("transformers>=4.51,<5" "huggingface_hub<1.0" sentencepiece protobuf)
  pip install -q "${PKGS[@]}" 2>/dev/null || pip install -q --break-system-packages "${PKGS[@]}"
  python convert_hf_to_gguf.py "$HF_DIR" --outtype q8_0 --outfile "$GGUF" >/workspace/siren_convert.log 2>&1 \
    || { say "GGUF 변환 실패 (siren_convert.log)"; exit 1; }
  rm -rf "$HF_DIR"  # 원본은 변환에만 쓴다 (16GB)
  say "GGUF 변환 완료"
fi

NGINX=/etc/nginx/nginx.conf
if ! grep -q "location /siren/" "$NGINX"; then
  # 8081 서버 블록의 첫 location 앞에 /siren/ 을 넣는다 (끝의 / 가 /siren 접두어를 떼고 넘긴다)
  perl -0pi -e 's/(listen 8081;.*?)(\n(\s*)location )/$1\n$3location \/siren\/ { proxy_pass http:\/\/localhost:'$INNER'\/; proxy_read_timeout 60s; }$2/s' "$NGINX"
  grep -q "location /siren/" "$NGINX" && nginx -t && nginx -s reload \
    && say "nginx 8081/siren/ → $INNER" || { say "nginx 설정 바꾸기 실패 ($NGINX 의 8081 블록을 확인)"; exit 1; }
fi

KEY=(); [ -s /workspace/raon_api_key ] && KEY=(--api-key-file /workspace/raon_api_key)   # Raon·지시문 검사와 같은 키
pkill -f -- "--port $INNER" ; sleep 2
# 슬롯 4개 × 문맥 4,096 (앱이 조각을 4개씩 동시에 보낸다). 판정은 분류 코드 하나라 생성은 짧다.
# --jinja: 모델에 든 대화 틀(<human>…</human><ai>…</ai> 를 분류 코드로 답하게 하는 틀)을 그대로 쓴다
nohup build/bin/llama-server -m "$GGUF" --alias "$REPO" -c 16384 -np 4 -ngl 99 --jinja \
  --host 127.0.0.1 --port $INNER "${KEY[@]}" >/workspace/siren_server.log 2>&1 &
for i in $(seq 60); do
  curl -sf "http://127.0.0.1:$INNER/health" >/dev/null && { say "Siren 서버 준비됨 (내부 $INNER, 밖 8081/siren/)"; exit 0; }
  sleep 3
done
say "Siren 서버가 3분 안에 안 켜짐 (siren_server.log)"
