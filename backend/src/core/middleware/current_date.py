"""오늘 날짜: 모델을 부를 때마다 서버 시계(한국 시간)의 오늘 날짜를 시스템 지시 끝에 붙인다.

모델은 스스로 오늘을 모른다. 날짜 도구가 있어도 부르지 않고 짐작하면 지난 연도로 조회하므로 늘 알려 준다.
문장은 config/middleware.yaml 의 always.current_date.instruction (자리 이름은 _with_date, 비우면 붙이지 않는다).
시각은 넣지 않는다: 부를 때마다 지시가 바뀌면 모델 서버가 앞부분을 다시 읽어 느려진다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import SystemMessage

from core.tools.today import WEEKDAYS, kst_today


class CurrentDateMiddleware(AgentMiddleware):
    name = "current_date"

    def __init__(self, instruction: str, today: Callable[[], date] = kst_today) -> None:
        super().__init__()
        self.instruction = instruction.strip()
        self.today = today

    def _with_date(self, request: ModelRequest) -> ModelRequest:
        day = self.today()
        line = self.instruction.format(date=f"{day.year}년 {day.month}월 {day.day}일", weekday=WEEKDAYS[day.weekday()],
                                       year=day.year, month=day.month, day=day.day, next_year=day.year + 1,
                                       next_january=day.year + (day.month > 1))
        prompt = request.system_prompt
        return request.override(system_message=SystemMessage(f"{prompt}\n\n{line}" if prompt else line))

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return handler(self._with_date(request))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        return await handler(self._with_date(request))
