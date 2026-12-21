#!/usr/bin/env bash
# 8080 포트의 llama-server 모델을 바꾼다 (파드 안에서): bash /workspace/swap_model.sh qwen | raon
# 옵션은 Raon 과 같게 (문맥 24,576, 슬롯 1개, 생각 끔). setup_raon.sh 로 빌드한 /workspace/raon-llama 를 쓴다.
# Qwen3-8B 파일이 없으면 먼저 받는다 (약 5GB).
set -u
cd /workspace/raon-llama || { echo "먼저 setup_raon.sh 를 돌리세요"; exit 1; }
case "${1:-}" in
  qwen) M=/workspace/models/Qwen3-8B-Q4_K_M.gguf; A=qwen3-8b
        [ -f "$M" ] || hf download Qwen/Qwen3-8B-GGUF Qwen3-8B-Q4_K_M.gguf --local-dir /workspace/models ;;
  raon) M=/workspace/models/raon-1-mini-Q4_K_M.gguf; A=raon-1-mini ;;
  *) echo "사용: bash swap_model.sh qwen | raon"; exit 1 ;;
esac
KEY=(); [ -s /workspace/raon_api_key ] && KEY=(--api-key-file /workspace/raon_api_key)   # setup_raon.sh 와 같은 키
pkill -f -- "--port 8080"; sleep 3   # 8080 만. 같은 빌드로 도는 판정 서버(8082·8083)는 그대로 둔다
nohup build/bin/llama-server -m "$M" --alias "$A" -c 24576 -np 1 -ngl 99 --jinja --host 0.0.0.0 --port 8080 \
  --reasoning-effort none --chat-template-kwargs '{"enable_thinking": false}' "${KEY[@]}" >"/workspace/server_$1.log" 2>&1 &
for i in $(seq 120); do curl -sf http://127.0.0.1:8080/health >/dev/null && { echo "SWAP_OK $A"; exit 0; }; sleep 3; done
echo "SWAP_FAIL"; tail -20 "/workspace/server_$1.log"
