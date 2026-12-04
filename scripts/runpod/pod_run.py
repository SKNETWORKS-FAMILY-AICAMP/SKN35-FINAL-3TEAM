"""RunPod 파드의 Jupyter API 로 파일을 올리고, 터미널에서 명령 하나를 실행해 출력을 돌려준다 (SSH 없이).

    export POD_JUPYTER=https://<파드ID>-8888.proxy.runpod.net   # 콘솔 Connect 탭의 Jupyter Lab 주소
    export POD_TOKEN=<Jupyter 토큰>                               # 같은 링크의 ?token= 값. 저장소·.env 에 넣지 않는다
    python scripts/runpod/pod_run.py upload scripts/runpod/setup_raon.sh workspace/setup_raon.sh
    python scripts/runpod/pod_run.py run "nohup bash /workspace/setup_raon.sh >/dev/null 2>&1 &" 10
    python scripts/runpod/pod_run.py run "tail -5 /workspace/raon.log" 10

run 은 명령이 끝나면 바로 돌아오고, 끝나지 않으면 [기다릴 초] 뒤에 그때까지의 출력을 돌려준다.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.request

import websockets

DONE = "__POD_RUN_DONE__"


def api(base: str, token: str, method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(f"{base}/api/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "Authorization": f"token {token}",
                                          "User-Agent": "curl/8.7.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


async def run(base: str, token: str, command: str, wait: float) -> None:
    term = api(base, token, "POST", "terminals", {})["name"]
    ws_url = base.replace("https://", "wss://") + f"/terminals/websocket/{term}?token={token}"
    out: list[str] = []
    try:
        async with websockets.connect(ws_url, max_size=None) as ws:
            await ws.send(json.dumps(["stdin", f"{command}; echo {DONE}\n"]))
            end = asyncio.get_running_loop().time() + wait
            while asyncio.get_running_loop().time() < end:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=1))
                except TimeoutError:
                    continue
                if msg[0] == "stdout":
                    out.append(msg[1])
                    if "".join(out).count(DONE) >= 2:   # 한 번은 입력한 명령 줄, 한 번은 실제 출력
                        break
    finally:
        api(base, token, "DELETE", f"terminals/{term}")
    print("".join(out).replace(DONE, "")[-3000:])


def main() -> None:
    base, token = os.environ.get("POD_JUPYTER", "").rstrip("/"), os.environ.get("POD_TOKEN", "")
    if not base or not token:
        raise SystemExit("POD_JUPYTER · POD_TOKEN 환경 변수를 주세요 (파드 콘솔 Connect 탭의 Jupyter Lab 링크)")
    if len(sys.argv) >= 4 and sys.argv[1] == "upload":
        local, remote = sys.argv[2:4]
        with open(local, encoding="utf-8") as f:
            api(base, token, "PUT", f"contents/{remote}", {"type": "file", "format": "text", "content": f.read()})
        print("uploaded", remote)
    elif len(sys.argv) >= 3 and sys.argv[1] == "run":
        asyncio.run(run(base, token, sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 30))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
