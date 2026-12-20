"""StyleReferenceImporter：公众号文章范文导入与写作风格提取。

在现有 style 系统上扩展，不另建风格系统：
- 输入：公众号文章 URL / 普通 URL / Markdown / TXT / 手动粘贴全文（可带作者、来源 URL）；
- URL 抓取复用现有采集能力（SafeHttpClient + BlogProvider/GenericWebProvider 降级链），
  公众号 URL 识别 mp.weixin.qq.com，保留 query 参数；抓取失败不伪造成功，明确返回
  失败原因与手动粘贴/上传引导（需要外部 Reader API Key 时明确提示，默认不接入付费服务）；
- HTML → Markdown 保留标题、正文、图片位置、小标题、引用、特殊排版块、作者与来源 URL；
- 落库 ImportedArticle 始终保持 usage=style_reference，绝不进入用户原创终稿语料库；
- 确定性分析生成 StyleProfile / StyleRuleProposal / StyleEvidence / RepresentativeSamples；
- 单篇低置信度（0.45），同一规则在多篇范文重复出现时按证据数聚合提升置信度；
- 提案按平台 + 文章类型隔离，复用现有 StyleProposal 审核流程；
- 删除引用样本时只清理该样本在 PENDING 提案与 imported_article 来源规则中的证据关系，
  不改动其他来源的已确认规则与历史记录。
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import new_uuid, utcnow
from mediaflow.style.common import (
    MIN_INJECT_CONFIDENCE,
    article_type_query_values,
    normalize_article_type,
    normalize_platform,
    reference_confidence,
    rule_fingerprint,
)
from mediaflow.style.html_markdown import (
    convert_html_to_markdown,
    extract_text_meta,
    normalize_text_to_markdown,
)
from mediaflow.style.models import (
    PROPOSAL_PENDING,
    SOURCE_IMPORTED,
    ImportedArticle,
    StyleProposal,
    StyleRule,
)
from mediaflow.style.reference_analyzer import (
    REFERENCE_SINGLE_CONFIDENCE,
    aggregate_reference_profile,
    analyze_reference_article,
    parse_reference_markdown,
)

logger = logging.getLogger(__name__)

MAX_ARTICLES = 20
MAX_ARTICLE_CHARS = 60_000
REFERENCE_USAGE = "style_reference"
SOURCE_KIND_WECHAT_URL = "wechat_url"
SOURCE_KIND_URL = "url"
SOURCE_KIND_MARKDOWN = "markdown"
SOURCE_KIND_TXT = "txt"
SOURCE_KIND_PASTE = "paste"


class ReferenceFetchError(Exception):
    """范文 URL 抓取失败（不伪造成功）。"""

    def __init__(self, message: str, *, attempts: list[str] | None = None, guidance: str = ""):
        super().__init__(message)
        self.attempts = attempts or []
        self.guidance = guidance


def detect_wechat_url(url: str) -> bool:
    host = (urlparse((url or "").strip()).hostname or "").lower()
    return host == "mp.weixin.qq.com" or host.endswith(".mp.weixin.qq.com")


def reference_source_kind(url: str) -> str:
    return SOURCE_KIND_WECHAT_URL if detect_wechat_url(url) else SOURCE_KIND_URL


def _fetch_guidance(kind: str, attempts: list[str]) -> str:
    if kind == SOURCE_KIND_WECHAT_URL:
        guidance = (
            "公众号文章抓取失败（可能需要登录/验证或受反爬限制）。请直接复制文章全文粘贴导入，"
            "或上传 Markdown/TXT 文件；本工具默认不接入付费抓取服务。"
        )
    else:
        guidance = (
            "该 URL 未能抓取到正文（可能需要登录/验证或站点限制）。请粘贴正文，"
            "或上传 Markdown/TXT 文件。"
        )
    if any("reader" in str(item) for item in attempts):
        guidance += (
            "已尝试 Reader 提取服务但失败；如需使用外部 Reader API，请先在设置中配置 API Key 后重试。"
        )
    return guidance


def _file_source_kind(filename: str) -> str:
    lowered = (filename or "").lower()
    if lowered.endswith((".md", ".markdown")):
        return SOURCE_KIND_MARKDOWN
    if lowered.endswith(".txt"):
        return SOURCE_KIND_TXT
    return SOURCE_KIND_PASTE


def _strip_extension(filename: str) -> str:
    return re.sub(r"\.(md|markdown|txt)$", "", filename or "", flags=re.IGNORECASE).strip()


class StyleReferenceImporter:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    # ---- 导入主流程 ----

    async def import_references(
        self,
        *,
        urls: list[str] | None = None,
        markdowns: list[dict] | None = None,
        texts: list[dict] | None = None,
        articles: list[dict] | None = None,
        files: list[dict] | None = None,
        platform: str = "",
        article_type: str = "",
    ) -> dict:
        article_type = normalize_article_type(article_type)
        explicit_platform = normalize_platform(platform) if (platform or "").strip() and (
            platform or ""
        ).strip().lower() != "auto" else ""

        fetch_errors: list[dict] = []
        pending: list[dict] = []

        url_list = [str(u).strip() for u in (urls or []) if str(u).strip()]
        if not any([url_list, markdowns, texts, articles, files]):
            raise ValidationError("请至少提供范文 URL、Markdown/TXT 内容或粘贴全文")

        for url in url_list[:MAX_ARTICLES]:
            kind = reference_source_kind(url)
            item_platform = explicit_platform or ("wechat" if kind == SOURCE_KIND_WECHAT_URL else "generic")
            try:
                fetched = await self._fetch_url_reference(url, kind)
                pending.append({
                    "source_kind": kind,
                    "url": url,
                    "title": fetched.get("title", ""),
                    "author": fetched.get("author", ""),
                    "markdown": fetched.get("markdown", ""),
                    "platform": item_platform,
                })
            except ReferenceFetchError as exc:
                fetch_errors.append({
                    "url": url,
                    "source_kind": kind,
                    "error": str(exc)[:300],
                    "attempts": exc.attempts[:10],
                    "manual_required": True,
                    "guidance": exc.guidance,
                })
            except Exception as exc:  # noqa: BLE001
                fetch_errors.append({
                    "url": url,
                    "source_kind": kind,
                    "error": str(exc)[:300],
                    "attempts": [],
                    "manual_required": True,
                    "guidance": _fetch_guidance(kind, []),
                })

        inline_items: list[dict] = []
        for entry in (articles or []) + (texts or []):
            if isinstance(entry, dict):
                inline_items.append({
                    "title": str(entry.get("title") or ""),
                    "author": str(entry.get("author") or ""),
                    "url": str(entry.get("url") or ""),
                    "content": str(entry.get("content") or ""),
                    "source_kind": str(entry.get("source_kind") or SOURCE_KIND_PASTE),
                    "platform": str(entry.get("platform") or ""),
                    "filename": "",
                })
        for entry in markdowns or []:
            if isinstance(entry, dict):
                inline_items.append({
                    "title": str(entry.get("title") or ""),
                    "author": str(entry.get("author") or ""),
                    "url": str(entry.get("url") or ""),
                    "content": str(entry.get("content") or ""),
                    "source_kind": SOURCE_KIND_MARKDOWN,
                    "platform": str(entry.get("platform") or ""),
                    "filename": "",
                })
        for entry in files or []:
            if isinstance(entry, dict):
                filename = str(entry.get("filename") or entry.get("name") or "")
                kind = _file_source_kind(filename)
                inline_items.append({
                    "title": str(entry.get("title") or ""),
                    "author": str(entry.get("author") or ""),
                    "url": str(entry.get("url") or ""),
                    "content": str(entry.get("content") or ""),
                    "source_kind": kind,
                    "platform": str(entry.get("platform") or ""),
                    "filename": filename,
                })

        remaining = max(0, MAX_ARTICLES - len(pending))
        for entry in inline_items[:remaining]:
            content = entry["content"].strip()
            if not content:
                fetch_errors.append({
                    "url": entry["url"],
                    "source_kind": entry["source_kind"],
                    "error": "输入内容为空",
                    "attempts": [],
                    "manual_required": False,
                    "guidance": "请提供非空的范文正文",
                })
                continue
            item_platform = explicit_platform or (
                normalize_platform(entry["platform"]) if entry["platform"] else ""
            )
            if not item_platform:
                if entry["url"] and detect_wechat_url(entry["url"]):
                    item_platform = "wechat"
                else:
                    item_platform = "generic"
            pending.append({
                "source_kind": entry["source_kind"],
                "url": entry["url"],
                "title": entry["title"],
                "author": entry["author"],
                "markdown": content,
                "platform": item_platform,
                "filename": entry["filename"],
            })

        imported: list[dict] = []
        duplicates: list[dict] = []
        scopes: set[tuple[str, str]] = set()
        for item in pending:
            result = await self._prepare_and_persist(item, article_type=article_type)
            if result["duplicate"]:
                duplicates.append(result["duplicate"])
                continue
            imported.append(result["article"])
            scopes.add((item["platform"], article_type))

        proposals_created = 0
        proposals_updated = 0
        proposals_skipped = 0
        touched_proposal_ids: list[str] = []
        touched_rules: list[str] = []
        for scope_platform, scope_type in sorted(scopes):
            sync = await self._sync_scope_proposals(scope_platform, scope_type)
            proposals_created += sync["created"]
            proposals_updated += sync["updated"]
            proposals_skipped += sync["skipped"]
            touched_proposal_ids.extend(sync["proposal_ids"])
            touched_rules.extend(sync["rules"])

        # 新导入的范文画像（若只有重复范文则按作用域返回已有范文画像）
        if imported:
            profile = await self.build_profile(article_ids=[a["id"] for a in imported])
        else:
            profile_platform = explicit_platform or None
            if profile_platform is None and pending:
                profile_platform = pending[0]["platform"]
            profile = await self.build_profile(
                platform=profile_platform, article_type=article_type or None
            )

        scope_platform = (
            explicit_platform
            or (imported[0]["platform"] if imported and len({a["platform"] for a in imported}) == 1 else "")
        )
        pending_low_confidence = await self._count_low_confidence_proposals(
            scope_platform or None, article_type or None
        )

        representative_samples: dict[str, list[dict]] = {}
        for article in imported:
            samples = (article.get("analysis") or {}).get("representative_samples") or {}
            for key, values in samples.items():
                representative_samples.setdefault(key, []).extend(values)

        return {
            "imported_count": len(imported),
            "imported_ids": [article["id"] for article in imported],
            "duplicates": duplicates,
            "fetch_errors": fetch_errors,
            "manual_required": any(error.get("manual_required") for error in fetch_errors),
            "proposals_created": proposals_created,
            "proposals_updated": proposals_updated,
            "proposals_skipped": proposals_skipped,
            "proposal_ids": list(dict.fromkeys(touched_proposal_ids)),
            "style_rules": list(dict.fromkeys(touched_rules)),
            "low_confidence_proposals": pending_low_confidence,
            "articles": imported,
            "profile": profile,
            "representative_samples": representative_samples,
        }

    async def _prepare_and_persist(self, item: dict, *, article_type: str) -> dict:
        markdown = item["markdown"]
        title = item.get("title") or ""
        author = item.get("author") or ""
        source_kind = item.get("source_kind") or SOURCE_KIND_PASTE

        # 粘贴 HTML 时同样转为 Markdown，保留图片与结构
        stripped = markdown.lstrip()
        if stripped.startswith("<") and re.search(r"<(?:p|div|section|h[1-6]|article|img)\b", stripped):
            converted = convert_html_to_markdown(markdown, base_url=item.get("url") or "")
            if converted["markdown"]:
                markdown = converted["markdown"]
                title = title or converted.get("title", "")
                author = author or converted.get("author", "")

        if source_kind in (SOURCE_KIND_TXT, SOURCE_KIND_PASTE):
            meta = extract_text_meta(markdown, title=title, author=author)
            title = meta["title"] or title
            author = meta["author"] or author
            markdown = normalize_text_to_markdown(markdown)
        else:
            markdown = markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
            meta = extract_text_meta(markdown, title=title, author=author)
            title = title or meta["title"]
            author = author or meta["author"]

        if not markdown.strip():
            return {
                "duplicate": {
                    "title": title,
                    "reason": "empty_content",
                    "existing_id": None,
                }
            }

        platform = item["platform"]
        structure = parse_reference_markdown(
            markdown,
            title=title,
            author=author,
            source_url=item.get("url") or "",
            source_kind=source_kind,
        )
        content_hash = structure["content_hash"]
        duplicate = await self._find_duplicate(
            content_hash=content_hash,
            url=item.get("url") or "",
            platform=platform,
            article_type=article_type,
        )
        if duplicate is not None:
            return {
                "duplicate": {
                    "title": structure["title"],
                    "reason": "content_duplicate",
                    "existing_id": duplicate.id,
                    "existing_title": duplicate.title,
                    "content_hash": content_hash,
                }
            }

        article_id = new_uuid()
        analysis = analyze_reference_article(
            structure,
            article_id=article_id,
            platform=platform,
            article_type=article_type,
        )
        row = ImportedArticle(
            id=article_id,
            url=item.get("url") or "",
            title=(
                structure["title"]
                or title
                or _strip_extension(item.get("filename") or "")
                or "未命名范文"
            )[:255],
            author=(structure["author"] or "")[:255],
            content=structure["markdown"][:MAX_ARTICLE_CHARS],
            platform=platform,
            article_type=article_type,
            source_kind=source_kind,
            content_hash=content_hash,
            analysis=analysis,
            usage=REFERENCE_USAGE,
        )
        async with self._factory() as session:
            session.add(row)
            await session.commit()

        return {
            "duplicate": None,
            "article": {
                "id": article_id,
                "title": row.title,
                "author": row.author,
                "url": row.url,
                "platform": row.platform,
                "article_type": normalize_article_type(row.article_type),
                "source_kind": row.source_kind,
                "content_hash": row.content_hash,
                "usage": row.usage,
                "markdown_preview": row.content[:300],
                "analysis": analysis,
                "profile": analysis["profile"],
                "dimensions": analysis["dimensions"],
                "rule_proposals": analysis["rule_proposals"],
                "evidence": analysis["evidence"],
                "representative_samples": analysis["representative_samples"],
            },
        }

    async def _find_duplicate(
        self, *, content_hash: str, url: str, platform: str, article_type: str
    ) -> ImportedArticle | None:
        type_values = article_type_query_values(article_type) or (article_type,)
        async with self._factory() as session:
            row = (await session.execute(
                select(ImportedArticle).where(
                    ImportedArticle.content_hash == content_hash,
                    ImportedArticle.platform == platform,
                    ImportedArticle.article_type.in_(type_values),
                )
            )).scalars().first()
            if row is not None:
                return row
            if url:
                row = (await session.execute(
                    select(ImportedArticle).where(
                        ImportedArticle.url == url,
                        ImportedArticle.platform == platform,
                        ImportedArticle.article_type.in_(type_values),
                    )
                )).scalars().first()
            return row

    # ---- URL 抓取 ----

    async def _fetch_url_reference(self, url: str, kind: str) -> dict:
        attempts: list[str] = []
        if kind == SOURCE_KIND_WECHAT_URL:
            # 公众号 URL 可能带 query（__biz/mid/idx/sn），先按原始 URL 直连抓取
            direct = await self._fetch_wechat_direct(url, attempts)
            if direct:
                return direct

        from mediaflow.sources.factory import detect_and_build

        try:
            provider = detect_and_build(url)
            document = await provider.fetch(url)
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"provider: {exc}")
            raise ReferenceFetchError(
                f"范文抓取失败：{exc}",
                attempts=attempts,
                guidance=_fetch_guidance(kind, attempts),
            ) from exc

        if document.fetch_status != "fetched" or not (
            document.markdown_content or document.content or ""
        ).strip():
            provider_attempts = list((document.metadata or {}).get("attempts") or [])
            all_attempts = attempts + [str(item) for item in provider_attempts]
            reason = "抓取被拒绝或未提取到正文" if not all_attempts else "；".join(all_attempts[:3])
            raise ReferenceFetchError(
                reason,
                attempts=all_attempts,
                guidance=_fetch_guidance(kind, all_attempts),
            )

        markdown = (document.markdown_content or document.content or "").strip()
        title = document.title or ""
        author = document.author or ""
        raw_html = str((document.metadata or {}).get("raw_html") or "")
        if raw_html:
            converted = convert_html_to_markdown(raw_html, base_url=url)
            if converted["markdown"] and (
                kind == SOURCE_KIND_WECHAT_URL or len(converted["markdown"].strip()) >= 24
            ):
                markdown = converted["markdown"]
                title = converted.get("title") or title
                author = converted.get("author") or author
        return {
            "markdown": markdown,
            "title": title or url,
            "author": author,
            "source_url": url,
        }

    async def _fetch_wechat_direct(self, url: str, attempts: list[str]) -> dict | None:
        from mediaflow.sources.ssrf import SafeHttpClient

        try:
            async with SafeHttpClient(timeout_seconds=20, max_bytes=8 * 1024 * 1024) as client:
                response = await client.get(url)
            if response.status_code >= 400:
                attempts.append(f"direct: HTTP {response.status_code}")
                return None
            html = response.content.decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"direct: {exc}")
            return None
        converted = convert_html_to_markdown(html, base_url=url)
        markdown = converted["markdown"]
        if not markdown or len(markdown.strip()) < 24:
            attempts.append("direct: 页面提取不到正文")
            return None
        return {
            "markdown": markdown,
            "title": converted.get("title") or url,
            "author": converted.get("author") or "",
            "source_url": url,
        }

    # ---- 规则提案聚合（平台 + 文章类型作用域隔离） ----

    async def _sync_scope_proposals(self, platform: str, article_type: str) -> dict:
        rows = await self._load_scope_rows(platform=platform, article_type=article_type)
        groups: dict[str, dict] = {}
        for row in rows:
            analysis = self._analysis_for_row(row)
            article_id = row["id"]
            for candidate in analysis.get("rule_proposals") or []:
                rule_text = str(candidate.get("rule") or "").strip()
                if not rule_text:
                    continue
                fingerprint = candidate.get("fingerprint") or rule_fingerprint(
                    rule_text, platform=platform, article_type=article_type
                )
                bucket = groups.setdefault(fingerprint, {
                    "fingerprint": fingerprint,
                    "rule": rule_text,
                    "category": candidate.get("category", "LANGUAGE"),
                    "apply_eligible": bool(candidate.get("apply_eligible", True)),
                    "article_ids": [],
                    "evidence": [],
                    "evidence_keys": set(),
                })
                if article_id not in bucket["article_ids"]:
                    bucket["article_ids"].append(article_id)
                for evidence in (candidate.get("evidence") or [])[:1]:
                    key = (
                        evidence.get("imported_article_id") or article_id,
                        evidence.get("evidence_id") or evidence.get("excerpt"),
                    )
                    if key in bucket["evidence_keys"]:
                        continue
                    bucket["evidence_keys"].add(key)
                    bucket["evidence"].append(evidence)

        created = updated = skipped = 0
        proposal_ids: list[str] = []
        rules: list[str] = []
        platform_norm = normalize_platform(platform)
        type_values = article_type_query_values(article_type) or (article_type,)
        for fingerprint, bucket in groups.items():
            rule_text = bucket["rule"]
            occurrences = len(bucket["article_ids"])
            confidence = reference_confidence(occurrences)
            evidence = bucket["evidence"][:20]
            suggested_action = (
                "多篇范文重复出现，可确认后作为个人风格规则"
                if occurrences >= 2
                else "单篇范文建议（低置信度，建议多篇范文佐证后再采纳）"
            )

            async with self._factory() as session:
                existing_rule = (await session.execute(
                    select(StyleRule).where(StyleRule.fingerprint == fingerprint)
                )).scalar_one_or_none()
                if existing_rule is not None:
                    skipped += 1
                    continue
                proposals = (await session.execute(
                    select(StyleProposal)
                    .where(
                        StyleProposal.fingerprint == fingerprint,
                        StyleProposal.source == SOURCE_IMPORTED,
                        StyleProposal.platform == platform_norm,
                        StyleProposal.article_type.in_(type_values),
                    )
                    .order_by(StyleProposal.created_at.asc())
                )).scalars().all()
                decided = next(
                    (p for p in proposals if p.status != PROPOSAL_PENDING), None
                )
                if decided is not None:
                    skipped += 1
                    continue
                pending = next((p for p in proposals if p.status == PROPOSAL_PENDING), None)
                if pending is not None:
                    pending.category = bucket["category"]
                    pending.rule = rule_text
                    pending.confidence = confidence
                    pending.evidence = evidence
                    pending.suggested_action = suggested_action
                    pending.updated_at = utcnow()
                    await session.commit()
                    updated += 1
                    proposal_ids.append(pending.id)
                    rules.append(rule_text)
                    continue
                proposal = StyleProposal(
                    category=bucket["category"],
                    rule=rule_text,
                    fingerprint=fingerprint,
                    confidence=confidence,
                    evidence=evidence,
                    suggested_action=suggested_action,
                    source=SOURCE_IMPORTED,
                    platform=platform_norm,
                    article_type=article_type,
                    article_id=bucket["article_ids"][0] if occurrences == 1 else None,
                )
                session.add(proposal)
                await session.commit()
                created += 1
                proposal_ids.append(proposal.id)
                rules.append(rule_text)

        return {
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "proposal_ids": proposal_ids,
            "rules": rules,
        }

    async def _count_low_confidence_proposals(
        self, platform: str | None, article_type: str | None
    ) -> int:
        async with self._factory() as session:
            stmt = select(StyleProposal).where(
                StyleProposal.source == SOURCE_IMPORTED,
                StyleProposal.status == PROPOSAL_PENDING,
            )
            if platform:
                stmt = stmt.where(StyleProposal.platform == normalize_platform(platform))
            if article_type:
                type_values = article_type_query_values(article_type) or (article_type,)
                stmt = stmt.where(StyleProposal.article_type.in_(type_values))
            rows = (await session.execute(stmt)).scalars().all()
        return len([row for row in rows if row.confidence < MIN_INJECT_CONFIDENCE])

    # ---- 查询 ----

    async def list_imported(
        self,
        *,
        limit: int = 50,
        platform: str | None = None,
        article_type: str | None = None,
    ) -> list[dict]:
        async with self._factory() as session:
            stmt = select(ImportedArticle).order_by(ImportedArticle.created_at.desc()).limit(limit)
            if platform:
                stmt = stmt.where(ImportedArticle.platform == normalize_platform(platform))
            if article_type:
                type_values = article_type_query_values(article_type) or (article_type,)
                stmt = stmt.where(ImportedArticle.article_type.in_(type_values))
            rows = (await session.execute(stmt)).scalars().all()
        result: list[dict] = []
        for row in rows:
            analysis = self._analysis_for_row(self._row_dict(row))
            structure = analysis.get("structure") or {}
            result.append({
                "id": row.id,
                "url": row.url,
                "title": row.title,
                "author": row.author or analysis.get("author", ""),
                "platform": row.platform,
                "article_type": normalize_article_type(row.article_type),
                "usage": row.usage,
                "source_kind": row.source_kind,
                "content_hash": row.content_hash,
                "style_rules": analysis.get("style_rules", []),
                "content_preview": (row.content or "")[:200],
                "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                if row.created_at else None,
                "analysis_summary": {
                    "summary": (analysis.get("profile") or {}).get("summary", ""),
                    "dimensions": {
                        key: value.get("summary", "")
                        for key, value in (analysis.get("dimensions") or {}).items()
                    },
                    "rule_count": len(analysis.get("rule_proposals") or []),
                    "image_count": len(structure.get("images") or []),
                    "subheading_count": len(structure.get("subheadings") or []),
                    "quote_count": len(structure.get("quotes") or []),
                    "block_count": len(structure.get("blocks") or []),
                    "low_confidence": all(
                        proposal.get("confidence", 0) < MIN_INJECT_CONFIDENCE
                        for proposal in (analysis.get("rule_proposals") or [])
                    ),
                },
            })
        return result

    async def get_imported(self, article_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(ImportedArticle, article_id)
            if row is None:
                raise NotFoundError(f"范文不存在: {article_id}")
            data = self._row_dict(row)
        analysis = self._analysis_for_row(data)
        return {
            **data,
            "analysis": analysis,
            "profile": analysis.get("profile"),
            "dimensions": analysis.get("dimensions"),
            "rule_proposals": analysis.get("rule_proposals"),
            "evidence": analysis.get("evidence"),
            "representative_samples": analysis.get("representative_samples"),
        }

    async def build_profile(
        self,
        *,
        platform: str | None = None,
        article_type: str | None = None,
        article_ids: list[str] | None = None,
    ) -> dict:
        platform_norm = normalize_platform(platform) if platform else None
        type_norm = normalize_article_type(article_type) if article_type else None
        async with self._factory() as session:
            stmt = select(ImportedArticle).order_by(ImportedArticle.created_at.asc())
            if platform_norm:
                stmt = stmt.where(ImportedArticle.platform == platform_norm)
            if type_norm:
                type_values = article_type_query_values(type_norm) or (type_norm,)
                stmt = stmt.where(ImportedArticle.article_type.in_(type_values))
            if article_ids:
                stmt = stmt.where(ImportedArticle.id.in_(article_ids))
            rows = (await session.execute(stmt)).scalars().all()
            proposal_stmt = select(StyleProposal).where(StyleProposal.source == SOURCE_IMPORTED)
            if platform_norm:
                proposal_stmt = proposal_stmt.where(StyleProposal.platform == platform_norm)
            if type_norm:
                type_values = article_type_query_values(type_norm) or (type_norm,)
                proposal_stmt = proposal_stmt.where(StyleProposal.article_type.in_(type_values))
            proposals = (await session.execute(proposal_stmt)).scalars().all()

        articles: list[dict] = []
        for row in rows:
            data = self._row_dict(row)
            analysis = self._analysis_for_row(data)
            data["analysis"] = analysis
            articles.append(data)

        proposals_map: dict[str, dict] = {}
        for proposal in sorted(proposals, key=lambda item: item.created_at or utcnow()):
            if proposal.status == "REJECTED":
                continue
            proposals_map[proposal.fingerprint] = {
                "id": proposal.id,
                "status": proposal.status,
                "confidence": proposal.confidence,
            }
        return aggregate_reference_profile(
            articles,
            platform=platform_norm,
            article_type=type_norm,
            proposals_map=proposals_map,
        )

    async def list_scope_proposals(
        self, *, platform: str | None = None, article_type: str | None = None
    ) -> list[dict]:
        async with self._factory() as session:
            stmt = select(StyleProposal).where(StyleProposal.source == SOURCE_IMPORTED)
            if platform:
                stmt = stmt.where(StyleProposal.platform == normalize_platform(platform))
            if article_type:
                type_values = article_type_query_values(article_type) or (article_type,)
                stmt = stmt.where(StyleProposal.article_type.in_(type_values))
            stmt = stmt.order_by(StyleProposal.created_at.desc())
            rows = (await session.execute(stmt)).scalars().all()
        result: list[dict] = []
        for row in rows:
            evidence = list(row.evidence or [])
            imported_ids = {
                str(item.get("imported_article_id"))
                for item in evidence
                if isinstance(item, dict) and item.get("imported_article_id")
            }
            occurrences = len(imported_ids) if imported_ids else len(evidence)
            result.append({
                "id": row.id,
                "category": row.category,
                "rule": row.rule,
                "fingerprint": row.fingerprint,
                "status": row.status,
                "confidence": round(row.confidence, 2),
                "low_confidence": row.confidence < MIN_INJECT_CONFIDENCE,
                "evidence": row.evidence,
                "occurrences": occurrences,
                "suggested_action": row.suggested_action,
                "source": row.source,
                "platform": row.platform or "generic",
                "article_type": normalize_article_type(row.article_type),
                "article_id": row.article_id,
                "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                if row.created_at else None,
            })
        return result

    # ---- 删除引用样本：清理证据关系，不改动其他来源的已确认规则/历史 ----

    async def delete_reference(self, article_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(ImportedArticle, article_id)
            if row is None:
                raise NotFoundError(f"范文不存在: {article_id}")
            await session.delete(row)
            await session.commit()

        proposals_updated = 0
        proposals_removed = 0
        rules_updated = 0
        rules_removed = 0
        async with self._factory() as session:
            # 仅处理 PENDING 的范文提案；APPROVED/REJECTED 作为历史记录保留
            pending_rows = (await session.execute(
                select(StyleProposal).where(
                    StyleProposal.source == SOURCE_IMPORTED,
                    StyleProposal.status == PROPOSAL_PENDING,
                )
            )).scalars().all()
            for proposal in pending_rows:
                evidence = list(proposal.evidence or [])
                remaining = [
                    item for item in evidence
                    if not (
                        isinstance(item, dict)
                        and (
                            item.get("imported_article_id") == article_id
                            or item.get("article_id") == article_id
                        )
                    )
                ]
                if len(remaining) == len(evidence):
                    continue
                if not remaining:
                    await session.delete(proposal)
                    proposals_removed += 1
                    continue
                distinct_articles = {
                    str(item.get("imported_article_id") or item.get("article_id") or "")
                    for item in remaining if isinstance(item, dict)
                }
                occurrences = max(1, len({item for item in distinct_articles if item}))
                proposal.evidence = remaining
                proposal.confidence = reference_confidence(occurrences)
                proposal.suggested_action = (
                    "多篇范文重复出现，可确认后作为个人风格规则"
                    if occurrences >= 2
                    else "单篇范文建议（低置信度，建议多篇范文佐证后再采纳）"
                )
                proposal.updated_at = utcnow()
                proposals_updated += 1

            # 只清理 imported_article 来源规则的证据；其他来源（终稿/手动/进化等）一律不动
            imported_rules = (await session.execute(
                select(StyleRule).where(StyleRule.source == SOURCE_IMPORTED)
            )).scalars().all()
            for rule in imported_rules:
                evidence = list(rule.evidence or [])
                supporting = list(rule.supporting_examples or [])
                new_evidence = [
                    item for item in evidence
                    if not (
                        isinstance(item, dict)
                        and (
                            item.get("imported_article_id") == article_id
                            or item.get("article_id") == article_id
                        )
                    )
                ]
                new_supporting = [
                    item for item in supporting
                    if not (
                        isinstance(item, dict)
                        and (
                            item.get("imported_article_id") == article_id
                            or item.get("article_id") == article_id
                        )
                    )
                ]
                if len(new_evidence) == len(evidence) and len(new_supporting) == len(supporting):
                    continue
                if not new_evidence and not new_supporting:
                    await session.execute(
                        update(StyleRule)
                        .where(StyleRule.conflict_with == rule.id)
                        .values(conflict_with=None)
                    )
                    await session.delete(rule)
                    rules_removed += 1
                    continue
                rule.evidence = new_evidence
                rule.supporting_examples = new_supporting
                rule.updated_at = utcnow()
                rules_updated += 1
            await session.commit()

        return {
            "deleted": article_id,
            "proposals_updated": proposals_updated,
            "proposals_removed": proposals_removed,
            "rules_updated": rules_updated,
            "rules_removed": rules_removed,
        }

    # ---- 内部辅助 ----

    async def _load_scope_rows(self, *, platform: str, article_type: str) -> list[dict]:
        async with self._factory() as session:
            type_values = article_type_query_values(article_type) or (article_type,)
            rows = (await session.execute(
                select(ImportedArticle)
                .where(
                    ImportedArticle.platform == normalize_platform(platform),
                    ImportedArticle.article_type.in_(type_values),
                )
                .order_by(ImportedArticle.created_at.asc())
            )).scalars().all()
        return [self._row_dict(row) for row in rows]

    @staticmethod
    def _row_dict(row: ImportedArticle) -> dict:
        return {
            "id": row.id,
            "url": row.url,
            "title": row.title,
            "author": row.author,
            "content": row.content,
            "platform": row.platform,
            "article_type": normalize_article_type(row.article_type),
            "source_kind": row.source_kind,
            "content_hash": row.content_hash,
            "usage": row.usage,
            "analysis": row.analysis or {},
            "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ")
            if row.created_at else None,
        }

    def _analysis_for_row(self, data: dict) -> dict:
        analysis = data.get("analysis") or {}
        if analysis.get("dimensions") and analysis.get("rule_proposals") is not None:
            return analysis
        # 兼容早期导入记录（仅有 style_rules）：按当前确定性分析补齐
        structure = parse_reference_markdown(
            data.get("content") or "",
            title=data.get("title") or "",
            author=data.get("author") or "",
            source_url=data.get("url") or "",
            source_kind=data.get("source_kind") or "",
        )
        return analyze_reference_article(
            structure,
            article_id=data.get("id") or "",
            platform=data.get("platform") or "generic",
            article_type=data.get("article_type") or "",
        )


__all__ = [
    "MAX_ARTICLES",
    "REFERENCE_SINGLE_CONFIDENCE",
    "REFERENCE_USAGE",
    "ReferenceFetchError",
    "StyleReferenceImporter",
    "detect_wechat_url",
    "reference_source_kind",
]
