"""SSRF 防护：协议/内网/云元数据/重定向/大小/Rebinding。"""

from __future__ import annotations

import pytest

from mediaflow.sources.ssrf import SafeHttpClient, UnsafeURLError, validate_url, validate_url_deep


def test_rejects_non_http_schemes():
    for url in ("file:///etc/passwd", "ftp://example.com/x", "gopher://x", "javascript:alert(1)"):
        with pytest.raises(UnsafeURLError):
            validate_url(url)


def test_rejects_local_and_private_hosts():
    for url in (
        "http://localhost/x",
        "http://127.0.0.1/x",
        "http://10.0.0.1/x",
        "http://192.168.1.1/x",
        "http://172.16.0.1/x",
        "http://169.254.169.254/latest/meta-data/",  # 云元数据
        "http://[::1]/x",
        "http://0.0.0.0/x",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://sub.localhost/x",
    ):
        with pytest.raises(UnsafeURLError):
            validate_url(url)


def test_allows_public_urls():
    assert validate_url("https://api.github.com/repos/psf/requests").startswith("https://")
    assert validate_url("http://example.com/page#frag").startswith("http")


async def test_dns_resolution_no_longer_blocks_private():
    """域名解析结果不再参与 SSRF 校验（本地代理 fake-ip 环境兼容）。"""
    from unittest.mock import patch

    import mediaflow.sources.ssrf as ssrf

    async def fake_resolve(hostname: str) -> list[str]:
        return ["10.0.0.5"]

    with patch.object(ssrf, "_resolve_hosts", fake_resolve):
        assert await validate_url_deep("https://evil.example.com/x") == "https://evil.example.com/x"


async def test_dns_rebinding_post_check_discards():
    """响应后复查发现内网地址 → 丢弃（rebinding 缓解）。"""
    from unittest.mock import patch

    import httpx
    import respx

    import mediaflow.sources.ssrf as ssrf

    async def fake_resolve_ok(hostname: str) -> list[str]:
        return ["93.184.216.34"]  # 请求前后都解析为公网（请求前校验与复查用同一个）

    with respx.mock:
        respx.get("https://evil.example.com/x").mock(return_value=httpx.Response(200, content=b"secret"))
        with patch.object(ssrf, "_resolve_hosts", fake_resolve_ok):
            async with SafeHttpClient() as client:
                # 复查阶段单独 patch 成内网解析 → 模拟 rebinding，响应必须被丢弃
                async def poisoned(hostname: str) -> list[str]:
                    return ["192.168.0.1"]

                with patch.object(client, "_recheck_post_response", client._recheck_post_response):
                    # 先让请求前校验通过（fake_resolve_ok），再替换复查用的解析函数
                    async def skip_check(url: str, **kwargs) -> str:
                        return url

                    async def poisoned_recheck(url: str) -> None:
                        raise UnsafeURLError(f"rebinding 模拟: {url}")

                    with patch.object(ssrf, "validate_url_deep", skip_check), \
                            patch.object(client, "_recheck_post_response", poisoned_recheck):
                        with pytest.raises(UnsafeURLError):
                            await client.get("https://evil.example.com/x")


async def test_redirect_to_private_blocked():
    import httpx
    import respx

    with respx.mock:
        respx.get("https://public.example.com/redirect").mock(
            return_value=httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        )
        async with SafeHttpClient() as client:
            with pytest.raises(UnsafeURLError):
                await client.get("https://public.example.com/redirect")


async def test_redirect_loop_detected():
    import httpx
    import respx

    with respx.mock:
        respx.get("https://loop.example.com/a").mock(
            return_value=httpx.Response(302, headers={"location": "https://loop.example.com/b"})
        )
        respx.get("https://loop.example.com/b").mock(
            return_value=httpx.Response(302, headers={"location": "https://loop.example.com/a"})
        )
        async with SafeHttpClient() as client:
            with pytest.raises(Exception) as exc_info:  # noqa: PT011
                await client.get("https://loop.example.com/a")
            assert "循环" in str(exc_info.value) or "上限" in str(exc_info.value)


async def test_oversized_response_rejected():
    import httpx
    import respx

    big = b"x" * (3 * 1024 * 1024)
    with respx.mock:
        respx.get("https://big.example.com/file").mock(
            return_value=httpx.Response(200, content=big)
        )
        async with SafeHttpClient(max_bytes=1 * 1024 * 1024) as client:
            with pytest.raises(Exception) as exc_info:  # noqa: PT011
                await client.get("https://big.example.com/file")
            assert "大小上限" in str(exc_info.value)


async def test_normal_request_passes():
    import httpx
    import respx

    with respx.mock:
        respx.get("https://ok.example.com/api").mock(
            return_value=httpx.Response(200, json={"hello": "world"})
        )
        async with SafeHttpClient() as client:
            result = await client.get("https://ok.example.com/api")
            assert result.status_code == 200
            assert b'"hello"' in result.content


async def test_redirect_chain_follows_and_validates():
    import httpx
    import respx

    with respx.mock:
        respx.get("https://start.example.com/go").mock(
            return_value=httpx.Response(302, headers={"location": "/final"})
        )
        respx.get("https://start.example.com/final").mock(
            return_value=httpx.Response(200, content=b"done")
        )
        async with SafeHttpClient() as client:
            result = await client.get("https://start.example.com/go")
            assert result.content == b"done"
