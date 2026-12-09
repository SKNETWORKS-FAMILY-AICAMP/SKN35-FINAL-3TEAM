#!/usr/bin/env bash
# Raon-1-mini 서버 준비 (RunPod GPU 파드 안에서 실행): KRAFTON llama.cpp 빌드 + 모델 받기 + 서버 켜기.
#   bash /workspace/setup_raon.sh   (약 20분. 진행은 /workspace/raon.log, 서버 로그는 /workspace/server.log)
# 서버: 포트 8080, OpenAI 호환 /v1, 모델 이름 raon-1-mini, 문맥 24,576, 슬롯 1개, 생각(thinking) 끔.
# API 키: /workspace/raon_api_key 파일이 있으면 그 키를 건다 (앱의 LLM_API_KEY 와 같게). 키는 저장소에 넣지 않는다.
# 파드를 새로 만드는 방법은 scripts/runpod/README.md
exec >>/workspace/raon.log 2>&1
say(){ echo "[$(date +%H:%M:%S)] $*"; }
say "시작"; nvidia-smi --query-gpu=name,memory.total,compute_cap --format=csv,noheader
apt-get update -qq && apt-get install -y -qq git cmake build-essential libssl-dev libcurl4-openssl-dev curl >/dev/null
pip install -q -U "huggingface_hub[cli]" 2>/dev/null || pip install -q -U --break-system-packages "huggingface_hub[cli]"
mkdir -p /workspace/models
say "모델 받기 시작 (뒤에서)"
( hf download KRAFTON/Raon-1-mini-gguf raon-1-mini-Q4_K_M.gguf --local-dir /workspace/models >/workspace/download.log 2>&1 && echo "[$(date +%H:%M:%S)] 모델 받기 완료" || echo "[$(date +%H:%M:%S)] 모델 받기 실패" ) &
DL=$!
cd /workspace
[ -d raon-llama ] || git clone -q --depth 1 -b raon-1-mini https://github.com/krafton-ai/llama.cpp raon-llama
cd raon-llama
CC=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -1 | tr -d '.')
say "빌드 시작 (CUDA arch $CC)"
cmake -B build -DGGML_CUDA=ON -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES=$CC -DLLAMA_BUILD_BORINGSSL=ON >/workspace/build.log 2>&1  && cmake --build build --config Release -j $(nproc) --target llama-server >>/workspace/build.log 2>&1
[ -x build/bin/llama-server ] && say "빌드 완료" || { say "빌드 실패 (build.log)"; exit 1; }
wait $DL
[ -f /workspace/models/raon-1-mini-Q4_K_M.gguf ] || { say "모델 파일 없음"; exit 1; }
H=$(build/bin/llama-server --help 2>&1)
EXTRA=()
grep -q -- "--reasoning-effort" <<<"$H" && EXTRA+=(--reasoning-effort none) || say "주의: --reasoning-effort 옵션 없음"
grep -q -- "--chat-template-kwargs" <<<"$H" && EXTRA+=(--chat-template-kwargs '{"enable_thinking": false}')
say "서버 켜기: ${EXTRA[*]}"
KEY=/workspace/raon_api_key
if [ -s "$KEY" ]; then
  grep -q -- "--api-key-file" <<<"$H" && EXTRA+=(--api-key-file "$KEY") || EXTRA+=(--api-key "$(tr -d '\n' <"$KEY")")
  say "API 키 켬"
else
  say "주의: API 키 없음 (주소를 아는 누구나 쓸 수 있음)"
fi
nohup build/bin/llama-server -m /workspace/models/raon-1-mini-Q4_K_M.gguf --alias raon-1-mini -c 24576 -np 1 -ngl 99 --jinja --host 0.0.0.0 --port 8080 "${EXTRA[@]}" >/workspace/server.log 2>&1 &
for i in $(seq 180); do curl -sf http://127.0.0.1:8080/health >/dev/null && { say "서버 준비됨"; exit 0; }; sleep 5; done
say "서버가 15분 안에 안 켜짐 (server.log)"
$scriptPath = 'C:\Users\rlaeh\OneDrive\바탕 화면\SKN35-FINAL-3TEAM\scripts\runpod\setup_raon.sh'
$encodedScript = [Convert]::ToBase64String([IO.File]::ReadAllBytes($scriptPath))
Set-Clipboard -Value "printf '%s' '$encodedScript' | base64 -d > /workspace/setup_raon.sh"