# Agent Argus 화면 (프론트엔드)

React 19 + Vite 7 화면입니다. FastAPI 백엔드(`apps/api`)에 붙어 작업 채팅, 에이전트 만들기·관리·공유, 워크플로, 관리자 화면을 보여 줍니다.

## 실행

Node.js 20.19 이상이 필요합니다. 저장소 루트에서 실행합니다.

```bash
(cd apps/web && npm ci)
```

```bash
npm --prefix apps/web run dev
```

http://localhost:5173 을 엽니다. `/api` 요청은 `vite.config.js`의 프록시가 http://127.0.0.1:8000 으로 넘깁니다. 백엔드 주소가 다르면 `AGENT_API_URL`을 주고 켭니다.

```bash
AGENT_API_URL=http://127.0.0.1:8003 npm --prefix apps/web run dev
```

서버가 `AUTH_MODE=dev`이면 사용자를 고르는 화면이, `AUTH_MODE=session`이면 로그인 화면이 먼저 나옵니다.

## 폴더

| 폴더 | 내용 |
|---|---|
| `src/app` | 앱 뼈대: 로그인, 왼쪽 메뉴(`Shell`), 화면 목록·권한 키(`routes.js`) |
| `src/features` | 화면별 코드 (chat, agents, workflow, admin, knowledge, tools, documents, inbox, shares) |
| `src/lib` | 화면과 상관없는 함수 (API 호출, 대화 기록, 워크플로 그래프, 이벤트 해석) |
| `src/ui` | 공통 컴포넌트 (버튼·표·탭·알림 등) |
| `src/styles` | 디자인 토큰과 화면별 CSS |
| `tests` | `node --test` 단위 테스트 |

메뉴 숨김은 보기 편하게 하려는 것일 뿐입니다. 권한은 서버가 API마다 다시 확인합니다.

## 테스트·빌드

```bash
(cd apps/web && node --test tests/)
```

```bash
npm --prefix apps/web run build
```
