"""권한 구현이 나오기 전까지 쓰는 임시 검사기와 감사 로그.

read 도구는 바로 실행하고, write·send 와 효과를 모르는 도구는 승인을 받는다.
역할·부서 같은 조건(ABAC)은 보지 않는다. 팀 권한 구현이 나오면 create_runtime 에 그것을 넘긴다.
"""

from __future__ import annotations

import logging

from permission.contracts import AuditRecord, Decision, PermissionResult, ToolCall

log = logging.getLogger("audit")


class EffectChecker:
    async def check(self, call: ToolCall) -> PermissionResult:
        if call.context.get("tool", {}).get("effect") == "read":
            return PermissionResult(Decision.ALLOW)
        return PermissionResult(Decision.ASK, reason="저장·발송 작업은 승인이 필요합니다.", rule_id="dev-effect")


class LogAudit:
    """인자·결과는 남기지 않는다 (메일 본문 등 개인정보)."""

    async def log(self, record: AuditRecord) -> None:
        log.info("tool=%s user=%s run=%s decision=%s approval=%s executed=%s ok=%s",
                 record.call.tool_name, record.call.principal.user_id, record.call.run_id,
                 record.result.decision.value, record.approval, record.executed, record.tool_ok)
