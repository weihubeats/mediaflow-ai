"""真实平台发布 Provider（能力诚实：未配置授权时绝不假装发布）。

- WeChatPublisher：公众号官方 API（token → 素材 → 草稿 → 发布提交），需 app_id/app_secret；
- TwitterPublisher：X API v2 POST /2/tweets（OAuth 1.0a 用户上下文），需 4 项密钥；
- WordPressPublisher：REST API（Application Password），需 base_url/username/application_password；
- UnsupportedPublisher：知乎/小红书等未开放发布 API 的平台，仅可手动导出。

平台凭证只在内存中使用，不写入日志/异常消息/API 响应（统一 _redact 脱敏）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from mediaflow.core.errors import (
    ExternalServiceError,
    PublishOutcomeUnknownError,
    ValidationError,
)
from mediaflow.publishers.base import PublisherProvider, PublishPayload, PublishResult
from mediaflow.publishers.exporters import EXPORT_FORMATS
from mediaflow.publishers.formatting import (
    format_for_platform,
    replace_local_images,
    twitter_weighted_length,
)
from mediaflow.publishers.themes import DEFAULT_THEME, Theme, theme_from_snapshot
from mediaflow.sources.ssrf import SafeHttpClient
from mediaflow.storage.base import StorageProvider

WECHAT_API_BASE = "https://api.weixin.qq.com"
TWITTER_API_URL = "https://api.twitter.com/2/tweets"


def _payload_theme(payload: PublishPayload) -> Theme | str:
    """发布/预览共用同一主题：优先使用主题快照，其次请求 options.theme。"""
    snapshot = theme_from_snapshot(payload.options.get("theme_snapshot"))
    if snapshot is not None:
        return snapshot
    return str(payload.options.get("theme") or DEFAULT_THEME)

PLATFORM_LIMITS: dict[str, dict[str, Any]] = {
    "wechat": {"title_max": 64, "content_max": 20000, "image_max_bytes": 1_048_576},
    "twitter": {"max_length": 280, "length_unit": "weighted", "thread_max_tweets": 100},
    "wordpress": {"title_max": 200, "content_max": 100000},
}

TWITTER_CONTENT_MODES: list[dict[str, Any]] = [
    {
        "key": "single",
        "label": "单条推文",
        "supported": True,
        "available": True,
        "max_length": 280,
        "description": "符合 X 单条 280 加权长度限制的纯文本推文",
    },
    {
        "key": "thread",
        "label": "推文串",
        "supported": True,
        "available": True,
        "max_length": 280,
        "max_tweets": 100,
        "description": "将长文按语义段落拆分为多条相互回复的推文，逐条受 280 加权长度限制",
    },
    {
        "key": "long_form",
        "label": "X 长文",
        "supported": False,
        "available": False,
        "reason": (
            "当前 X API v2 /2/tweets 不支持长文（Article）发布，普通账户权限也无对应接口；"
            "请使用单条推文或推文串，推文串不会被伪装成长文"
        ),
    },
]

PLATFORM_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "wechat": ("app_id", "app_secret"),
    "twitter": ("consumer_key", "consumer_secret", "access_token", "access_token_secret"),
    "wordpress": ("base_url", "username", "application_password"),
}

PLATFORM_SECRET_KEYS: dict[str, tuple[str, ...]] = {
    "wechat": ("app_secret", "access_token"),
    "twitter": ("consumer_secret", "access_token_secret", "access_token", "consumer_key"),
    "wordpress": ("application_password",),
}


@dataclass(frozen=True)
class PlatformSpec:
    name: str
    label: str
    implementation: str  # real_publish / manual_export / unsupported
    description: str
    formats: tuple[str, ...]
    requires_auth: bool = False

    @classmethod
    def catalog(cls) -> list[PlatformSpec]:
        return [
            cls(
                name="local_markdown",
                label="本地导出",
                implementation="manual_export",
                description="导出 Markdown / Markdown+图片 ZIP / HTML / TXT / PDF / DOCX 到本地 exports 目录",
                formats=EXPORT_FORMATS,
            ),
            cls(
                name="wechat",
                label="微信公众号",
                implementation="real_publish",
                description="经公众号官方 API 上传图片、创建草稿并提交发布（需已认证公众号与接口权限）",
                formats=("wechat_html",),
                requires_auth=True,
            ),
            cls(
                name="twitter",
                label="X / Twitter",
                implementation="real_publish",
                description=(
                    "经 X API v2 以 OAuth 1.0a 用户上下文发布单条推文或推文串"
                    "（仅文本，单条 280 加权长度限制；当前 API 不支持 X 长文发布）"
                ),
                formats=("plain_text",),
                requires_auth=True,
            ),
            cls(
                name="wordpress",
                label="WordPress",
                implementation="real_publish",
                description="经 WordPress REST API + Application Password 发布文章并上传媒体库",
                formats=("wordpress_html",),
                requires_auth=True,
            ),
            cls(
                name="zhihu",
                label="知乎",
                implementation="unsupported",
                description="知乎未开放文章直接发布 API，仅支持导出后手动发布",
                formats=("manual_text",),
            ),
            cls(
                name="xiaohongshu",
                label="小红书",
                implementation="unsupported",
                description="小红书未开放图文直接发布 API，仅支持导出后手动发布",
                formats=("manual_text",),
            ),
        ]


def _section(config: dict | None, name: str) -> dict:
    value = (config or {}).get(name)
    return value if isinstance(value, dict) else {}


def redact(text: str, secrets: list[str]) -> str:
    """把文本中的密钥替换为 ***，用于异常消息与记录。"""
    out = str(text or "")
    for secret in sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True):
        out = out.replace(secret, "***")
    return out


def missing_fields(platform: str, config: dict | None) -> list[str]:
    section = _section(config, platform)
    return [
        field
        for field in PLATFORM_REQUIRED_FIELDS.get(platform, ())
        if not str(section.get(field) or "").strip()
    ]


def capability(platform: str, config: dict | None) -> dict:
    spec = next((s for s in PlatformSpec.catalog() if s.name == platform), None)
    if spec is None:
        raise ValidationError(f"未知发布平台: {platform}")
    section = _section(config, platform)
    required = list(PLATFORM_REQUIRED_FIELDS.get(platform, ()))
    missing = missing_fields(platform, config) if spec.requires_auth else []
    if spec.implementation == "manual_export":
        mode = "manual_export_only"
        can_publish = False
        label = "仅支持手动导出"
        reason = "本地导出已实现，文件保存到 exports 目录"
    elif spec.implementation == "unsupported":
        mode = "unsupported"
        can_publish = False
        label = "当前平台 API 不支持"
        reason = "当前平台 API 不支持：未开放直接发布 API，请导出后手动发布"
    else:
        if missing:
            mode = "requires_authorization"
            can_publish = False
            label = "需要用户授权"
            reason = "缺少配置：" + "、".join(missing)
        else:
            mode = "real_publish"
            can_publish = True
            label = "已实现真实发布"
            reason = "授权配置完整，可调用平台官方 API 发布"
    warnings: list[str] = []
    if platform == "wechat" and not section.get("thumb_media_id"):
        warnings.append("未配置封面 thumb_media_id 时，将自动使用正文第一张本地图片作为封面")
        if not section.get("app_id"):
            warnings.pop()  # 未授权时无需提示封面
    if platform == "twitter":
        warnings.append(
            "X 发布当前仅发送文本，图片请在客户端补充或使用媒体上传；"
            "支持单条推文与推文串，X API 当前不支持长文（Article）发布"
        )
    return {
        "platform": platform,
        "name": platform,
        "label": spec.label,
        "description": spec.description,
        "implementation": spec.implementation,
        "mode": mode,
        "status": mode,
        "status_label": label,
        "reason": reason,
        "configured": not missing if spec.requires_auth else True,
        "missing": missing,
        "required_fields": required,
        "can_publish": can_publish,
        "supports_manual_export": True,
        "manual_export_formats": list(EXPORT_FORMATS),
        "formats": list(spec.formats),
        "limits": PLATFORM_LIMITS.get(platform, {}),
        "content_modes": list(TWITTER_CONTENT_MODES) if platform == "twitter" else [],
        "supports_thread": platform == "twitter",
        "warnings": warnings,
    }


def list_capabilities(config: dict | None) -> list[dict]:
    return [capability(spec.name, config) for spec in PlatformSpec.catalog()]


# ---------------------------------------------------------------------------
# 共用工具
# ---------------------------------------------------------------------------


def _local_image_key(url: str) -> str | None:
    if url.startswith("/files/"):
        return url[len("/files/") :]
    return None


async def _upload_local_images(
    markdown: str,
    storage: StorageProvider,
    uploader,  # async (key, filename, data) -> url
) -> tuple[str, dict[str, str]]:
    """读取正文中的本地 /files/<key> 图片并逐个交给 uploader，返回替换后的 Markdown。"""
    import re

    pattern = re.compile(r"/files/((?:[\w\-.]+/)*[\w\-.]+\.(?:png|jpe?g|gif|webp|bmp))", re.IGNORECASE)
    keys: list[str] = []
    for match in pattern.finditer(markdown or ""):
        key = match.group(1)
        if key not in keys:
            keys.append(key)
    replacements: dict[str, str] = {}
    for key in keys:
        data = await storage.read(key)
        filename = key.rsplit("/", 1)[-1]
        new_url = await uploader(key, filename, data)
        replacements[f"/files/{key}"] = new_url
    return replace_local_images(markdown, replacements), replacements


def _oauth1_authorization(
    method: str,
    url: str,
    *,
    consumer_key: str,
    consumer_secret: str,
    access_token: str,
    access_token_secret: str,
) -> str:
    """RFC 5849 OAuth 1.0a HMAC-SHA1 签名（仅用于 X API v2 JSON POST）。"""
    oauth = {
        "oauth_consumer_key": consumer_key,
        "oauth_nonce": uuid.uuid4().hex,
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": access_token,
        "oauth_version": "1.0",
    }

    def enc(value: str) -> str:
        return quote(str(value), safe="~")

    normalized = "&".join(f"{enc(k)}={enc(v)}" for k, v in sorted(oauth.items()))
    base_string = "&".join([method.upper(), enc(url), enc(normalized)])
    signing_key = f"{enc(consumer_secret)}&{enc(access_token_secret)}"
    digest = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1).digest()
    oauth["oauth_signature"] = base64.b64encode(digest).decode()
    return "OAuth " + ", ".join(f'{enc(k)}="{enc(v)}"' for k, v in sorted(oauth.items()))


def _multipart(field: str, filename: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = f"----Mediaflow{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _guess_image_mime(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower()
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
        "bmp": "image/bmp",
    }.get(ext, "application/octet-stream")


def _json_body(response) -> dict:  # noqa: ANN001
    try:
        data = json.loads(response.content or b"{}")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ExternalServiceError("平台返回了无法解析的响应") from exc
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# 微信公众号
# ---------------------------------------------------------------------------


class WeChatPublisher(PublisherProvider):
    name = "wechat"
    label = "微信公众号"

    def __init__(self, config: dict, *, storage: StorageProvider, http_timeout: float = 30.0):
        self._config = dict(config or {})
        self._storage = storage
        self._timeout = http_timeout

    def _secrets(self) -> list[str]:
        return [str(self._config.get(k) or "") for k in PLATFORM_SECRET_KEYS["wechat"]]

    async def _fail(self, exc: Exception | str) -> None:  # noqa: ANN401
        message = redact(str(exc), self._secrets())
        raise ExternalServiceError(f"微信公众号发布失败：{message}") from None

    async def publish(self, payload: PublishPayload) -> PublishResult:
        app_id = str(self._config.get("app_id") or "").strip()
        app_secret = str(self._config.get("app_secret") or "").strip()
        if not app_id or not app_secret:
            raise ValidationError("微信公众号需要先配置 app_id 与 app_secret")

        preview = format_for_platform(
            "wechat", payload.title, payload.content_markdown, theme=_payload_theme(payload)
        )
        if preview["errors"]:
            raise ValidationError("；".join(preview["errors"]))

        access_token = ""
        try:
            async with SafeHttpClient(timeout_seconds=self._timeout, max_bytes=2 * 1024 * 1024) as client:
                token_url = (
                    f"{WECHAT_API_BASE}/cgi-bin/token?grant_type=client_credential"
                    f"&appid={quote(app_id)}&secret={quote(app_secret)}"
                )
                token_resp = await client.get(token_url)
                token_data = _json_body(token_resp)
                access_token = str(token_data.get("access_token") or "")
                if not access_token:
                    raise ExternalServiceError(
                        f"获取 access_token 失败: errcode={token_data.get('errcode')} "
                        f"errmsg={token_data.get('errmsg')}"
                    )

                markdown = payload.content_markdown
                uploaded_images: list[tuple[str, str, bytes]] = []

                async def upload_content_image(key: str, filename: str, data: bytes) -> str:
                    if len(data) > PLATFORM_LIMITS["wechat"]["image_max_bytes"]:
                        raise ValidationError(f"微信正文图片需小于 1MB：{filename}（{len(data)} 字节）")
                    body, content_type = _multipart("media", filename, data, _guess_image_mime(filename))
                    resp = await client.post_raw(
                        f"{WECHAT_API_BASE}/cgi-bin/media/uploadimg?access_token={quote(access_token)}",
                        body,
                        headers={"Content-Type": content_type},
                    )
                    result = _json_body(resp)
                    url = str(result.get("url") or "")
                    if not url:
                        raise ExternalServiceError(
                            f"上传正文图片失败 {filename}: errcode={result.get('errcode')} "
                            f"errmsg={result.get('errmsg')}"
                        )
                    uploaded_images.append((key, filename, data))
                    return url

                markdown, _ = await _upload_local_images(markdown, self._storage, upload_content_image)
                html = format_for_platform(
                    "wechat", payload.title, markdown, theme=_payload_theme(payload)
                )["content"]

                thumb_media_id = str(self._config.get("thumb_media_id") or "").strip()
                if not thumb_media_id and uploaded_images:
                    key, filename, data = uploaded_images[0]
                    body, content_type = _multipart("media", filename, data, _guess_image_mime(filename))
                    resp = await client.post_raw(
                        f"{WECHAT_API_BASE}/cgi-bin/material/add_material?access_token={quote(access_token)}&type=image",
                        body,
                        headers={"Content-Type": content_type},
                    )
                    material = _json_body(resp)
                    thumb_media_id = str(material.get("media_id") or "")
                    if not thumb_media_id:
                        raise ExternalServiceError(
                            f"上传封面素材失败: errcode={material.get('errcode')} errmsg={material.get('errmsg')}"
                        )
                if not thumb_media_id:
                    raise ValidationError("微信公众号发布需要配置 thumb_media_id，或在正文中至少包含一张本地图片作为封面")

                digest = "".join(preview["text"].split("\n")[1:])[:120] or payload.title[:120]
                article = {
                    "title": payload.title.strip()[:64],
                    "author": str(self._config.get("author") or "")[:16],
                    "digest": digest,
                    "content": html,
                    "content_source_url": "",
                    "thumb_media_id": thumb_media_id,
                    "need_open_comment": 0,
                    "only_fans_can_comment": 0,
                }
                draft_resp = await client.post_json(
                    f"{WECHAT_API_BASE}/cgi-bin/draft/add?access_token={quote(access_token)}",
                    {"articles": [article]},
                )
                draft = draft_resp if isinstance(draft_resp, dict) else {}
                draft_media_id = str(draft.get("media_id") or "")
                if not draft_media_id:
                    raise ExternalServiceError(
                        f"创建微信草稿失败: errcode={draft.get('errcode')} errmsg={draft.get('errmsg')}"
                    )

                publish_mode = str(self._config.get("publish_mode") or "publish").lower()
                publish_id = ""
                if publish_mode != "draft":
                    submit_resp = await client.post_json(
                        f"{WECHAT_API_BASE}/cgi-bin/freepublish/submit?access_token={quote(access_token)}",
                        {"media_id": draft_media_id},
                    )
                    submit = submit_resp if isinstance(submit_resp, dict) else {}
                    publish_id = str(submit.get("publish_id") or "")
                    if not publish_id:
                        raise ExternalServiceError(
                            f"提交微信发布失败: errcode={submit.get('errcode')} errmsg={submit.get('errmsg')}"
                        )
        except ValidationError:
            raise
        except ExternalServiceError as exc:
            await self._fail(exc.message)
        except Exception as exc:  # noqa: BLE001
            await self._fail(exc)

        return PublishResult(
            provider=self.name,
            location="",
            url="https://mp.weixin.qq.com/",
            format="wechat_html",
            message="已提交公众号发布" if publish_id else "已保存到公众号草稿箱",
            meta={
                "draft_media_id": draft_media_id,
                "publish_id": publish_id,
                "publish_mode": publish_mode,
                "images_uploaded": len(uploaded_images),
            },
        )


# ---------------------------------------------------------------------------
# X / Twitter
# ---------------------------------------------------------------------------


class TwitterPublisher(PublisherProvider):
    name = "twitter"
    label = "X / Twitter"
    supports_thread = True

    def __init__(self, config: dict, *, storage: StorageProvider | None = None, http_timeout: float = 30.0):
        self._config = dict(config or {})
        self._storage = storage
        self._timeout = http_timeout

    def _secrets(self) -> list[str]:
        return [
            str(self._config.get(k) or "")
            for k in ("consumer_key", "consumer_secret", "access_token", "access_token_secret")
        ]

    async def publish_tweet(
        self,
        text: str,
        *,
        in_reply_to_tweet_id: str | None = None,
    ) -> PublishResult:
        """发布单条推文；推文串由上层逐条调用并传入 in_reply_to_tweet_id 串成回复链。

        注意：X API v2 /2/tweets 不提供幂等键，重复请求可能产生重复推文；
        一致性由本地上层 request_id + 逐条状态机保证，超时/5xx 标记为状态未知。
        """
        missing = [
            k for k in PLATFORM_REQUIRED_FIELDS["twitter"] if not str(self._config.get(k) or "").strip()
        ]
        if missing:
            raise ValidationError("X/Twitter 发布需要配置：" + "、".join(missing))
        content = (text or "").strip()
        if not content:
            raise ValidationError("推文内容不能为空")
        weighted = twitter_weighted_length(content)
        if weighted > 280:
            raise ValidationError(f"推文超过 X 长度限制（加权 {weighted}/280）")
        payload: dict[str, Any] = {"text": content}
        if in_reply_to_tweet_id:
            payload["reply"] = {"in_reply_to_tweet_id": str(in_reply_to_tweet_id)}
        authorization = _oauth1_authorization(
            "POST",
            TWITTER_API_URL,
            consumer_key=str(self._config["consumer_key"]),
            consumer_secret=str(self._config["consumer_secret"]),
            access_token=str(self._config["access_token"]),
            access_token_secret=str(self._config["access_token_secret"]),
        )
        try:
            async with SafeHttpClient(timeout_seconds=self._timeout, max_bytes=1 * 1024 * 1024) as client:
                response = await client.post_raw(
                    TWITTER_API_URL,
                    json.dumps(payload).encode("utf-8"),
                    headers={"Authorization": authorization, "Content-Type": "application/json"},
                )
        except ValidationError:
            raise
        except httpx.TimeoutException as exc:
            raise PublishOutcomeUnknownError(
                "X/Twitter 发布请求超时，平台可能已接收，状态未知："
                + redact(str(exc), self._secrets())
            ) from None
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "X/Twitter 发布失败：" + redact(str(exc), self._secrets())
            ) from None
        if response.status_code >= 500:
            detail = redact(response.text[:400], self._secrets())
            raise PublishOutcomeUnknownError(
                f"X/Twitter 服务异常（HTTP {response.status_code}），平台可能已接收，状态未知：{detail}"
            )
        if response.status_code >= 400:
            detail = redact(response.text[:400], self._secrets())
            raise ExternalServiceError(f"X/Twitter 发布失败（HTTP {response.status_code}）：{detail}")
        try:
            body = _json_body(response)
        except ExternalServiceError as exc:
            raise PublishOutcomeUnknownError(
                "X/Twitter 返回了无法解析的响应，平台可能已接收，状态未知：" + exc.message
            ) from None
        tweet_id = str((body.get("data") or {}).get("id") or "")
        if not tweet_id:
            raise PublishOutcomeUnknownError(
                "X/Twitter 返回缺少推文 id，平台可能已接收，状态未知"
            )
        return PublishResult(
            provider=self.name,
            location="",
            url=f"https://x.com/i/web/status/{tweet_id}",
            format="plain_text",
            message="推文已发布",
            meta={
                "tweet_id": tweet_id,
                "weighted_length": weighted,
                "in_reply_to_tweet_id": str(in_reply_to_tweet_id or ""),
            },
        )

    async def publish(self, payload: PublishPayload) -> PublishResult:
        missing = [k for k in PLATFORM_REQUIRED_FIELDS["twitter"] if not str(self._config.get(k) or "").strip()]
        if missing:
            raise ValidationError("X/Twitter 发布需要配置：" + "、".join(missing))
        preview = format_for_platform(
            "twitter", payload.title, payload.content_markdown, theme=DEFAULT_THEME
        )
        if preview["errors"]:
            raise ValidationError("；".join(preview["errors"]))
        return await self.publish_tweet(preview["content"])


# ---------------------------------------------------------------------------
# WordPress
# ---------------------------------------------------------------------------


class WordPressPublisher(PublisherProvider):
    name = "wordpress"
    label = "WordPress"

    def __init__(self, config: dict, *, storage: StorageProvider, http_timeout: float = 30.0):
        self._config = dict(config or {})
        self._storage = storage
        self._timeout = http_timeout

    def _secrets(self) -> list[str]:
        password = str(self._config.get("application_password") or "")
        token = ""
        if password:
            token = base64.b64encode(f"{self._config.get('username', '')}:{password}".encode()).decode()
        return [password, token]

    async def publish(self, payload: PublishPayload) -> PublishResult:
        base_url = str(self._config.get("base_url") or "").strip().rstrip("/")
        username = str(self._config.get("username") or "").strip()
        password = str(self._config.get("application_password") or "").strip()
        if not base_url or not username or not password:
            raise ValidationError("WordPress 发布需要配置 base_url、username 与 application_password")
        if not base_url.startswith(("http://", "https://")):
            raise ValidationError("WordPress base_url 必须以 http:// 或 https:// 开头")
        preview = format_for_platform(
            "wordpress", payload.title, payload.content_markdown, theme=_payload_theme(payload)
        )
        if preview["errors"]:
            raise ValidationError("；".join(preview["errors"]))

        basic = base64.b64encode(f"{username}:{password}".encode()).decode()
        auth_headers = {"Authorization": f"Basic {basic}"}
        uploaded: dict[str, str] = {}
        try:
            async with SafeHttpClient(timeout_seconds=self._timeout, max_bytes=5 * 1024 * 1024) as client:
                async def upload_media(key: str, filename: str, data: bytes) -> str:
                    body, content_type = _multipart("file", filename, data, _guess_image_mime(filename))
                    resp = await client.post_raw(
                        f"{base_url}/wp-json/wp/v2/media",
                        body,
                        headers={
                            **auth_headers,
                            "Content-Type": content_type,
                            "Content-Disposition": f'attachment; filename="{filename}"',
                        },
                    )
                    if resp.status_code >= 400:
                        raise ExternalServiceError(
                            f"上传媒体失败（HTTP {resp.status_code}）：{resp.text[:300]}"
                        )
                    media = _json_body(resp)
                    url = str(media.get("source_url") or "")
                    if not url:
                        raise ExternalServiceError("WordPress 媒体库返回缺少 source_url")
                    return url

                markdown, uploaded = await _upload_local_images(
                    payload.content_markdown, self._storage, upload_media
                )
                html = format_for_platform(
                    "wordpress", payload.title, markdown, theme=_payload_theme(payload)
                )["content"]
                post_status = str(payload.options.get("status") or self._config.get("default_status") or "publish")
                resp = await client.post_raw(
                    f"{base_url}/wp-json/wp/v2/posts",
                    json.dumps(
                        {"title": payload.title.strip(), "content": html, "status": post_status}
                    ).encode("utf-8"),
                    headers={**auth_headers, "Content-Type": "application/json"},
                )
                if resp.status_code >= 400:
                    raise ExternalServiceError(
                        f"发布文章失败（HTTP {resp.status_code}）：{resp.text[:300]}"
                    )
                post = _json_body(resp)
        except ValidationError:
            raise
        except ExternalServiceError as exc:
            raise ExternalServiceError(
                "WordPress 发布失败：" + redact(exc.message, self._secrets())
            ) from None
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "WordPress 发布失败：" + redact(str(exc), self._secrets())
            ) from None

        post_id = str(post.get("id") or "")
        link = str(post.get("link") or (f"{base_url}/?p={post_id}" if post_id else ""))
        if not post_id:
            raise ExternalServiceError(
                "WordPress 发布失败：" + redact(json.dumps(post, ensure_ascii=False)[:300], self._secrets())
            )
        return PublishResult(
            provider=self.name,
            location="",
            url=link,
            format="wordpress_html",
            message="WordPress 文章已发布",
            meta={"post_id": post_id, "status": post_status, "images_uploaded": len(uploaded)},
        )


# ---------------------------------------------------------------------------
# 未开放 API 的平台
# ---------------------------------------------------------------------------


class UnsupportedPublisher(PublisherProvider):
    def __init__(self, name: str, label: str):
        self.name = name
        self.label = label

    async def publish(self, payload: PublishPayload) -> PublishResult:
        raise ValidationError(f"{self.label} 当前平台 API 不支持直接发布，请使用手动导出")


def build_publisher(
    platform: str,
    *,
    config: dict | None,
    storage: StorageProvider,
) -> PublisherProvider:
    section = _section(config, platform)
    if platform == "wechat":
        return WeChatPublisher(section, storage=storage)
    if platform == "twitter":
        return TwitterPublisher(section, storage=storage)
    if platform == "wordpress":
        return WordPressPublisher(section, storage=storage)
    if platform == "zhihu":
        return UnsupportedPublisher("zhihu", "知乎")
    if platform == "xiaohongshu":
        return UnsupportedPublisher("xiaohongshu", "小红书")
    raise ValidationError(f"未知发布平台: {platform}")


def is_platform(name: str) -> bool:
    return any(spec.name == name for spec in PlatformSpec.catalog())


def is_export_format(name: str) -> bool:
    return name in EXPORT_FORMATS
