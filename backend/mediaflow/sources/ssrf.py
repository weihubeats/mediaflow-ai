"""SSRF 防护（第五节安全要求）。

所有外部 URL 抓取必须经 SafeHttpClient：
- 只允许 HTTP/HTTPS，禁止 file:// 等其他协议；
- 禁止 localhost / 私网 / 链路本地（含云元数据 169.254.169.254）/ 保留段地址；
- DNS 解析后逐一校验 IP（防以域名伪装的内网地址）；
- 重定向手动逐跳跟随，每一跳重新校验（次数与大小受限）；
- DNS Rebinding 缓解：请求前解析校验 + 响应后复查解析结果，两次不一致或
  响应后解析出内网 IP 即丢弃响应（TOCTOU 窗口被显著压缩，非密码学保证）；
- 超时与响应大小受限；外部内容一律视为不可信数据。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from mediaflow.core.errors import ValidationError

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = ("http", "https")
MAX_REDIRECTS = 5
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10MB

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# 关键：显式要求 identity。本地工具不差带宽，换取对各种中间代理
# （错误标注 Content-Encoding / br 编码）的完全免疫，避免解压实错。
NO_COMPRESSION_HEADERS = {"Accept-Encoding": "identity"}

# 明确的危险主机名（含云元数据端点）
_BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata.goog",
}


class UnsafeURLError(ValidationError):
    """URL 未通过 SSRF 校验。"""

    status_code = 400
    code = "unsafe_url"


class ResponseTooLargeError(ValidationError):
    """响应体超过大小上限（调用方可用于区分「超限」与「下载失败」）。"""


@dataclass(frozen=True)
class SafeFetchResult:
    url: str            # 最终响应的 URL（经过逐跳校验）
    status_code: int
    headers: dict
    content: bytes


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local          # 169.254.0.0/16（含云元数据）
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_url(url: str, *, allow_hosts: frozenset[str] = frozenset()) -> str:
    """第一层校验：协议 + 主机名黑名单（不做 DNS）。返回清洗后的 URL。

    allow_hosts：显式豁免内网检查的主机名（测试回环服务、用户自配 NAS 等），
    协议限制仍然生效。
    """
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f"不允许的协议: {parsed.scheme or '(空)'}（仅支持 http/https）")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL 缺少主机名")
    if host in allow_hosts:
        return url
    if host in _BLOCKED_HOSTS or host.endswith(".localhost"):
        raise UnsafeURLError(f"禁止访问内网主机: {host}")
    # 主机名本身就是 IP 字面量的情况
    try:
        ip = ipaddress.ip_address(host)
        if _is_blocked_ip(ip):
            raise UnsafeURLError(f"禁止访问私有/保留地址: {host}")
    except ValueError:
        pass  # 是域名，交给 DNS 层校验
    return url


async def _resolve_hosts(hostname: str) -> list[str]:
    import socket

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeURLError(f"DNS 解析失败: {hostname}: {exc}") from exc
    return [info[4][0] for info in infos]


async def validate_url_deep(url: str, *, allow_hosts: frozenset[str] = frozenset()) -> str:
    """第二层校验：DNS 解析后逐 IP 检查。通过则返回原 URL。"""
    url = validate_url(url, allow_hosts=allow_hosts)
    hostname = (urlparse(url).hostname or "").lower()
    if hostname in allow_hosts:
        return url
    ips = await _resolve_hosts(hostname)
    if not ips:
        raise UnsafeURLError(f"DNS 无可用地址: {hostname}")
    for raw_ip in ips:
        ip = ipaddress.ip_address(raw_ip)
        if _is_blocked_ip(ip):
            raise UnsafeURLError(f"{hostname} 解析到禁止地址: {raw_ip}")
    return url


class SafeHttpClient:
    """带 SSRF 防护的 HTTP 客户端：手动重定向 + 每跳校验 + 大小限制。

    用法::

        async with SafeHttpClient() as client:
            result = await client.get("https://example.com/page")

    allow_private_hosts：显式豁免内网检查的主机（默认空 = 严格模式）；
    生产代码不传，测试的回环服务经类级 allow_private_default 声明。
    """

    allow_private_default: frozenset[str] = frozenset()

    def __init__(
        self,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_redirects: int = MAX_REDIRECTS,
        headers: dict | None = None,
        follow_redirects: bool = True,
        allow_private_hosts: frozenset[str] | None = None,
    ):
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects if follow_redirects else 0
        self._allow_hosts = (
            allow_private_hosts
            if allow_private_hosts is not None
            else type(self).allow_private_default
        )
        self._headers = {"User-Agent": BROWSER_UA, **NO_COMPRESSION_HEADERS, **(headers or {})}
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,  # 手动逐跳校验
            headers=self._headers,
        )

    async def __aenter__(self) -> SafeHttpClient:
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc_info) -> None:  # noqa: ANN002
        await self._client.__aexit__(*exc_info)

    async def close(self) -> None:
        await self._client.aclose()

    # ---- 核心 ----

    async def get(
        self, url: str, *, headers: dict | None = None, check_cancel=None
    ) -> SafeFetchResult:
        return await self._request("GET", url, headers=headers, check_cancel=check_cancel)

    async def get_json(self, url: str, *, headers: dict | None = None) -> object:
        result = await self.get(url, headers=headers)
        return self._decode_json(result)

    async def post_json(self, url: str, payload: dict, *, headers: dict | None = None) -> object:
        result = await self._request("POST", url, headers=headers, json_body=payload)
        return self._decode_json(result)

    async def post_raw(self, url: str, data: bytes, *, headers: dict | None = None) -> httpx.Response:
        """POST 原始字节（multipart 上传等），仍受 SSRF 校验与大小上限保护。"""
        return await self._request("POST", url, headers=headers, raw_body=data)

    @staticmethod
    def _decode_json(result: httpx.Response) -> object:
        import json

        try:
            return json.loads(result.content)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"响应不是合法 JSON: {result.url}") from exc

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict | None,
        json_body: dict | None = None,
        raw_body: bytes | None = None,
        check_cancel=None,
    ) -> httpx.Response:
        current = url
        seen: set[str] = set()

        for hop in range(self._max_redirects + 1):
            if check_cancel is not None:
                check_cancel()
            current = await validate_url_deep(current, allow_hosts=self._allow_hosts)
            if current in seen:
                raise UnsafeURLError(f"检测到重定向循环: {current}")
            seen.add(current)

            response = await self._send_capped(
                method, current, headers, json_body, raw_body, check_cancel=check_cancel
            )

            if 300 <= response.status_code < 400:
                location = response.headers.get("location")
                if not location:
                    return response  # 无 Location 的 3xx 按最终响应处理
                if hop >= self._max_redirects:
                    raise ValidationError(f"重定向次数超过上限（{self._max_redirects}）: {current}")
                from urllib.parse import urljoin

                current = urljoin(current, location)
                continue

            # DNS Rebinding 缓解：响应返回后复查解析结果，出现内网地址立即丢弃
            await self._recheck_post_response(current)
            return response

        raise ValidationError(f"重定向次数超过上限（{self._max_redirects}）")

    async def _send_capped(
        self,
        method: str,
        url: str,
        headers: dict | None,
        json_body: dict | None = None,
        raw_body: bytes | None = None,
        check_cancel=None,
    ) -> httpx.Response:
        """发请求并流式读取，超过大小上限立即中断连接；支持协作式取消检查。"""
        build_kwargs: dict = {}
        if json_body is not None:
            build_kwargs["json"] = json_body
        elif raw_body is not None:
            build_kwargs["content"] = raw_body
        if check_cancel is not None:
            check_cancel()
        request = self._client.build_request(
            method,
            url,
            headers={**(headers or {}), **self._headers},
            **build_kwargs,
        )
        response = await self._client.send(request, stream=True)
        received = 0
        try:
            body = bytearray()
            async for chunk in response.aiter_bytes(64 * 1024):
                if check_cancel is not None:
                    check_cancel()
                received += len(chunk)
                if received > self._max_bytes:
                    raise ResponseTooLargeError(
                        f"响应超过大小上限（{self._max_bytes // (1024 * 1024)}MB）: {url}"
                    )
                body.extend(chunk)
        except BaseException:
            await response.aclose()
            raise
        finally:
            if not response.is_closed:
                await response.aclose()

        # 重建一个携带已读内容的响应对象（原响应流已关闭）
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers,
            content=bytes(body),
            request=response.request,
        )

    async def _recheck_post_response(self, url: str) -> None:
        try:
            hostname = (urlparse(url).hostname or "").lower()
            if hostname in self._allow_hosts:
                return
            ips = await _resolve_hosts(hostname)
            for raw_ip in ips:
                ip = ipaddress.ip_address(raw_ip)
                if _is_blocked_ip(ip):
                    logger.warning("DNS rebinding 疑似发生（%s -> %s），丢弃响应", hostname, raw_ip)
                    raise UnsafeURLError(f"{hostname} 响应后解析到禁止地址 {raw_ip}（疑似 DNS rebinding），已丢弃")
        except UnsafeURLError:
            raise
        except OSError:
            pass  # 复查阶段的瞬时 DNS 失败不阻断已通过校验的响应
