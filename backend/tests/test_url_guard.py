import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from core.middleware.stack import load_middleware_config
from core.middleware.url_guard import UrlPolicy, urls_in
from permission.contracts import Decision
from tests.fakes import TableChecker, call_tool, scripted
from tests.test_middleware import run_once, tool_text

CONFIG = load_middleware_config()
POLICY = UrlPolicy.from_config(CONFIG.always["url_guard"])
DNS = {"example.com": ["93.184.215.14"], "intranet.corp": ["10.0.0.5"], "rebind.test": ["93.184.215.14", "127.0.0.1"]}


async def fake_resolve(host: str) -> list[str]:
    if host not in DNS:
        raise OSError("no such host")
    return DNS[host]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/api/me", "http://localhost/", "http://169.254.169.254/latest/meta-data",
    "http://10.1.2.3/", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://intranet.corp/", "http://rebind.test/",
    "file:///etc/passwd", "ftp://example.com/", "http://unknown.invalid/",
])
async def test_blocks_internal_and_odd_urls(url):
    assert await POLICY.reason(url, fake_resolve) is not None


async def test_allows_public_url():
    assert await POLICY.reason("https://example.com/news?q=1", fake_resolve) is None


async def test_allowed_domains_limit_hosts():
    policy = UrlPolicy(allowed_domains=("example.com",), blocked_text="{reason}", resolve_seconds=1)
    assert await policy.reason("https://www.example.com/", lambda _h: fake_resolve("example.com")) is None
    assert await policy.reason("https://evil.com/?d=secret", fake_resolve) == "허용된 도메인이 아닙니다"


def test_urls_in_reads_only_url_named_args():
    args = {"url": "http://a", "body": "http://not-checked", "targets": [{"page_uri": "http://b"}], "image_urls": ["http://c"]}
    assert urls_in(args) == ["http://a", "http://b", "http://c"]


async def test_gateway_blocks_tool_before_it_runs():
    ran: list[str] = []

    @tool
    def fetch(url: str) -> str:
        """웹 페이지를 읽는다."""
        ran.append(url)
        return "본문"

    fetch.metadata = {"effect": "read", "display_name": "웹 페이지 읽기"}
    model = scripted(call_tool("fetch", {"url": "http://127.0.0.1:8000/api/me"}, "c1"), AIMessage(content="끝"))
    state = await run_once({"fetch": fetch}, None, model=model, checker=TableChecker({"fetch": Decision.ALLOW}))
    assert ran == [] and "열 수 없어" in tool_text(state)
