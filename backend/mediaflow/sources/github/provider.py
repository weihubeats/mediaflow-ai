"""GitHubProvider（第二节核心）：仓库分析 / 子目录 / 单文件 / Issue / Release / PR。"""

from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import UTC, datetime

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.evidence.readme import extract_readme
from mediaflow.sources.base import (
    TARGET_BLOB,
    TARGET_ISSUE,
    TARGET_PULL,
    TARGET_RELEASE,
    TARGET_REPO,
    TARGET_TREE,
    CodeBlock,
    SourceDocument,
    SourceImage,
    SourceProvider,
)
from mediaflow.sources.github.analysis import RepositoryAnalysisBuilder
from mediaflow.sources.github.analyzer import (
    DEFAULT_LIMITS,
    RepositoryAnalyzer,
)
from mediaflow.sources.github.client import GitHubClient, GitHubNotFoundError
from mediaflow.sources.github.images import (
    classify_image_role,
    extract_github_images,
    is_junk_github_image,
    is_junk_github_image_by_alt,
    resolve_github_image_url,
)
from mediaflow.sources.github.markdown_sections import parse_markdown_sections
from mediaflow.sources.github.sampler import (
    append_too_large_records,
    make_readme_record,
    sample_plan_files,
    summarize_sampling,
)
from mediaflow.sources.github.urls import GitHubTarget, parse_github_url
from mediaflow.sources.ssrf import SafeHttpClient
from mediaflow.sources.urls import normalize_url

logger = logging.getLogger(__name__)

_MAX_RAW_STORE = 200_000  # 原始 README 等落库截断上限


class GitHubProvider(SourceProvider):
    source_type = "github"

    def __init__(self, client: GitHubClient | None = None):
        self._client = client or GitHubClient()

    # ---- inspect：轻探测 ----

    async def inspect(self, url: str) -> dict:
        target = parse_github_url(url)
        result: dict = {
            "source_type": self.source_type,
            "target_kind": target.kind,
            "owner": target.owner,
            "repo": target.repo,
            "normalized_url": normalize_url(url),
        }
        if target.kind in (TARGET_ISSUE, TARGET_PULL):
            result["number"] = target.number
        elif target.kind == TARGET_RELEASE:
            result["tag"] = target.tag
        elif target.kind in (TARGET_TREE, TARGET_BLOB):
            result["branch"] = target.branch
            result["path"] = target.path
        # 仓库元数据快速预览（1 次 API 调用）
        try:
            repo = await self._client.get_repo(target.owner, target.repo)
            result["preview"] = {
                "full_name": repo.get("full_name"),
                "description": repo.get("description") or "",
                "stars": repo.get("stargazers_count", 0),
                "forks": repo.get("forks_count", 0),
                "language": repo.get("language"),
                "default_branch": repo.get("default_branch", "main"),
                "license": (repo.get("license") or {}).get("name"),
                "updated_at": (repo.get("pushed_at") or "")[:10],
            }
            result["title"] = repo.get("full_name") or target.slug
            result["description"] = repo.get("description") or ""
        except Exception as exc:  # noqa: BLE001 预览失败不阻塞（fetch 时再报完整错误）
            result["preview_error"] = str(exc)
        return result

    # ---- fetch：完整抓取 ----

    async def fetch(self, url: str, *, options: dict | None = None,
                    manual_text: str | None = None) -> SourceDocument:
        options = options or {}
        target = parse_github_url(url)
        normalized = normalize_url(url)

        if manual_text:
            return self._manual_document(url, normalized, target, manual_text)

        handlers = {
            TARGET_REPO: self._fetch_repo_analysis,
            TARGET_TREE: self._fetch_subtree,
            TARGET_BLOB: self._fetch_blob,
            TARGET_ISSUE: self._fetch_issue,
            TARGET_RELEASE: self._fetch_release,
            TARGET_PULL: self._fetch_pull,
        }
        handler = handlers.get(target.kind)
        if handler is None:
            raise ValidationError(f"不支持的 GitHub 目标类型: {target.kind}")

        document = await handler(url, normalized, target, options)
        document.fetched_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return document

    # ---- 各目标类型 ----

    async def _fetch_repo_analysis(self, url: str, normalized: str, target: GitHubTarget,
                                   options: dict) -> SourceDocument:
        warnings: list[str] = []
        limits = {k: v for k, v in options.items() if k in DEFAULT_LIMITS}
        analyzer = RepositoryAnalyzer(limits=limits)

        repo = await self._client.get_repo(target.owner, target.repo)
        branch = options.get("branch") or repo.get("default_branch") or "main"

        await self._progress("获取仓库目录树")
        try:
            tree_data = await self._client.get_tree(target.owner, target.repo, branch)
        except GitHubNotFoundError:
            tree_data = {}
            warnings.append(f"分支 {branch} 目录树获取失败，仅基于 README 分析")

        languages: dict = {}
        try:
            languages = await self._client.get_languages(target.owner, target.repo)
        except Exception:  # noqa: BLE001
            warnings.append("语言分布获取失败")
        primary_languages = tuple(
            sorted(languages, key=languages.get, reverse=True)[:3]
        ) if languages else tuple([repo.get("language")] if repo.get("language") else [])

        tree_files = analyzer.analyze_tree(tree_data, primary_languages)
        profile = analyzer.detect_profile(tree_files, languages)
        structure = analyzer.discover_structure(tree_files, profile)

        # README（专用接口；独立预算池，记录显式预算/读取/保留）
        await self._progress("获取 README")
        readme_raw = ""
        readme_text = ""
        try:
            readme_raw = await self._client.get_readme(
                target.owner,
                target.repo,
                max_chars=min(
                    int(analyzer.limits["source_fetch_max_chars"]),
                    max(int(analyzer.limits["readme_max_chars"]) * 2, 30000),
                ),
            )
        except GitHubNotFoundError:
            warnings.append("仓库没有 README")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"README 获取失败: {exc}")
        if readme_raw and not readme_raw.strip():
            warnings.append("README 内容为空，跳过")
            readme_raw = ""
        if readme_raw:
            readme_text = readme_raw[: int(analyzer.limits["readme_max_chars"])]
        readme_size = next(
            (f.size for f in tree_files if f.path.lower() == "readme.md"),
            len(readme_raw.encode("utf-8")) if readme_raw else 0,
        )
        readme_record = make_readme_record(
            raw_text=readme_raw,
            kept_text=readme_text,
            original_size=readme_size,
            limits=analyzer.limits,
        ) if readme_raw else None

        # README 章节语义标注（供前端素材过滤面板使用；原文完整保留）
        readme_section_dicts: list[dict] = []
        readme_section_dicts_for_meta: list[dict] = []
        if readme_text:
            readme_sections = parse_markdown_sections(readme_text)
            readme_section_dicts_for_meta = [section.to_dict() for section in readme_sections]
            readme_section_dicts = readme_section_dicts_for_meta
            for section in readme_section_dicts:
                for image in section.get("images") or []:
                    raw_src = str(image.get("url") or "")
                    resolved = resolve_github_image_url(
                        raw_src, owner=target.owner, repo=target.repo,
                        branch=branch, source_file="README.md",
                    )
                    image["resolved_url"] = resolved or ""
                    image["junk"] = bool(
                        not resolved
                        or is_junk_github_image(resolved)
                        or is_junk_github_image_by_alt(str(image.get("alt") or ""))
                    )
                    role, confidence = classify_image_role(
                        alt=str(image.get("alt") or ""),
                        source_path="README.md",
                        url=resolved or raw_src,
                        section_heading=str(section.get("heading") or ""),
                        content_role=str(section.get("content_role") or ""),
                        section_text=str(section.get("raw_content") or ""),
                    )
                    image["image_role"] = role.value
                    image["role_confidence"] = round(confidence, 2)
        excluded_sections = [
            {
                "key": d.get("key", ""),
                "heading": d.get("heading", ""),
                "role": d.get("content_role", ""),
                "reason": d.get("exclusion_reason", ""),
                "start_line": d.get("start_line", 0),
                "end_line": d.get("end_line", 0),
                "source_path": d.get("source_path", "README.md"),
            }
            for d in readme_section_dicts
            if d.get("exclusion_reason")
        ]
        if excluded_sections:
            warnings.append(
                f"README 章节语义识别：{len(excluded_sections)} 个赞助/推广章节默认排除（原文完整保留）"
            )

        # 源码计划与预算化采样（README 已占用部分总预算）
        readme_kept = readme_record.kept_chars if readme_record else 0
        available = max(0, int(analyzer.limits["max_total_chars"]) - readme_kept)
        plan = analyzer.plan(tree_files, structure, available_chars=available)
        sampled_records = await sample_plan_files(
            self._client,
            owner=target.owner,
            repo=target.repo,
            branch=branch,
            plan=plan,
            limits=analyzer.limits,
            warnings=warnings,
            progress=self._progress,
        )
        sampled_records = append_too_large_records(
            sampled_records, tree_files=tree_files, limits=analyzer.limits
        )
        all_records = ([readme_record] if readme_record else []) + sampled_records
        summary = summarize_sampling(
            all_records,
            structure=structure,
            profile=profile,
            tree_truncated=bool(tree_data.get("truncated")),
            limits=analyzer.limits,
        )

        # 图片提取：README + 文档文件
        await self._progress("提取图片链接")
        images: list[SourceImage] = extract_github_images(
            readme_text, owner=target.owner, repo=target.repo,
            branch=branch, source_path="README.md",
        )
        for doc_file in sampled_records:
            if doc_file.category == "doc" and doc_file.usable and doc_file.path != "README.md":
                images.extend(extract_github_images(
                    doc_file.content, owner=target.owner, repo=target.repo,
                    branch=branch, source_path=doc_file.path,
                ))
        images = _dedupe_images(images)[:15]

        # 辅助事实（失败不阻断）
        _releases, commits, _issues = [], [], []
        try:
            _releases = await self._client.get_releases(target.owner, target.repo, limit=3)
        except Exception:  # noqa: BLE001
            warnings.append("Releases 获取失败")
        try:
            commits = await self._client.get_commits(target.owner, target.repo, limit=3)
        except Exception:  # noqa: BLE001
            warnings.append("提交记录获取失败")
        try:
            _issues = await self._client.get_issues(target.owner, target.repo, limit=3)
        except Exception:  # noqa: BLE001
            warnings.append("Issues 获取失败")

        commit_sha = ""
        if commits:
            commit_sha = str((commits[0] or {}).get("sha") or "") if isinstance(commits[0], dict) else ""
        readme_extraction = extract_readme(readme_text) if readme_text else None
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        builder = RepositoryAnalysisBuilder(
            repo_info=repo,
            readme_text=readme_text,
            records=all_records,
            summary=summary,
            structure=structure,
            profile=profile,
            image_dicts=[asdict(img) for img in images],
            readme_extraction=readme_extraction,
            commit_sha=commit_sha,
            repo_url=f"https://github.com/{repo.get('full_name') or target.slug}",
            branch=branch,
            generated_at=now,
            limits=analyzer.limits,
        )
        analysis = builder.build()
        analysis["generated_at"] = now

        content = readme_text or "\n".join(
            part for part in (str(repo.get("full_name") or ""), str(repo.get("description") or "")) if part
        )
        code_blocks = _extract_code_blocks(readme_text)
        readme_line_count = readme_text.count("\n") + 1 if readme_text else 0

        official_site, site_warnings = await self._fetch_official_site(
            repo.get("homepage"), readme_text
        )
        warnings.extend(site_warnings)
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=repo.get("full_name") or target.slug,
            author=target.owner,
            description=repo.get("description") or "",
            content=content[:_MAX_RAW_STORE],
            markdown_content=content[:_MAX_RAW_STORE],
            images=images,
            code_blocks=code_blocks[:10],
            metadata={
                "target_kind": TARGET_REPO,
                "branch": branch,
                "commit_sha": commit_sha,
                "collected_at": now,
                "repo_url": f"https://github.com/{repo.get('full_name') or target.slug}",
                "readme_path": "README.md",
                "readme_line_offset": 0,
                "readme_line_count": readme_line_count,
                "project_type": profile.project_type,
                "stacks": profile.stacks,
                "repo": {k: repo.get(k) for k in (
                    "full_name", "description", "stargazers_count", "forks_count",
                    "language", "default_branch", "license", "topics", "homepage",
                    "created_at", "pushed_at", "open_issues_count",
                )},
                "languages": languages,
                "tree_stats": analyzer.tree_stats,
                "sampling_limits": analyzer.limits,
                "sampling_summary": summary,
                "collection_diagnostics": summary,
                "analysis": analysis,
                "official_website": official_site,
                "markdown_sections": readme_section_dicts_for_meta,
                "material_filter": {
                    "strategy": "auto",
                    "overrides": [],
                    "excluded_sections": excluded_sections,
                },
            },
            fetch_status="fetched",
            warnings=warnings,
        )

    async def _fetch_official_site(
        self, homepage: object, readme_text: str
    ) -> tuple[dict | None, list[str]]:
        """仓库有官网时抓取首页内容作为补充分析材料（失败只告警，不影响仓库抓取）。"""
        candidate = _official_site_url(homepage, readme_text)
        if not candidate:
            return None, []
        try:
            async with SafeHttpClient(timeout_seconds=12, max_bytes=2 * 1024 * 1024) as client:
                response = await client.get(candidate)
            html = response.text
        except Exception as exc:  # noqa: BLE001
            return None, [f"官网抓取失败（{candidate}）：{exc}"]
        title, description, text = _parse_site_html(html)
        if not text and not description:
            return None, [f"官网内容为空（{candidate}）"]
        return {
            "url": candidate,
            "title": title,
            "description": description,
            "text_excerpt": text[:4000],
        }, []

    async def _fetch_subtree(self, url: str, normalized: str, target: GitHubTarget,
                             options: dict) -> SourceDocument:
        assert target.branch and target.path
        warnings: list[str] = []
        limits = {k: v for k, v in options.items() if k in DEFAULT_LIMITS}
        repo = await self._client.get_repo(target.owner, target.repo)
        branch = target.branch or repo.get("default_branch") or "main"

        await self._progress(f"读取子目录 {target.path}")
        analyzer = RepositoryAnalyzer(limits=limits)
        tree_data = await self._client.get_tree(target.owner, target.repo, branch)
        prefix = target.path.rstrip("/") + "/"
        subtree = {
            "tree": [e for e in (tree_data.get("tree") or []) if str(e.get("path", "")).startswith(prefix)],
            "truncated": tree_data.get("truncated", False),
        }
        if not subtree["tree"]:
            raise NotFoundError(f"子目录不存在或为空: {target.path}")

        languages: dict = {}
        try:
            languages = await self._client.get_languages(target.owner, target.repo)
        except Exception:  # noqa: BLE001
            warnings.append("语言分布获取失败")
        tree_files = analyzer.analyze_tree(
            subtree,
            tuple(sorted(languages, key=languages.get, reverse=True)[:3]) if languages else (),
        )
        profile = analyzer.detect_profile(tree_files, languages)
        structure = analyzer.discover_structure(tree_files, profile)
        plan = analyzer.plan(tree_files, structure)
        sampled_records = await sample_plan_files(
            self._client,
            owner=target.owner,
            repo=target.repo,
            branch=branch,
            plan=plan,
            limits=analyzer.limits,
            warnings=warnings,
            progress=self._progress,
        )
        summary = summarize_sampling(
            sampled_records,
            structure=structure,
            profile=profile,
            tree_truncated=bool(tree_data.get("truncated")),
            limits=analyzer.limits,
        )

        images: list[SourceImage] = []
        for doc_file in sampled_records:
            if doc_file.category in ("doc", "readme") and doc_file.usable:
                images.extend(extract_github_images(
                    doc_file.content, owner=target.owner, repo=target.repo,
                    branch=branch, source_path=doc_file.path,
                ))
        images = _dedupe_images(images)[:15]

        collected_files = [f for f in sampled_records if f.usable]
        body_lines = [f"# {target.owner}/{target.repo} 子目录：{target.path}", ""]
        for f in collected_files:
            if f.category == "doc":
                body_lines.append(f.content)
        for f in collected_files:
            if f.category == "source":
                lang = f.path.rsplit(".", 1)[-1] if "." in f.path else ""
                body_lines.append(f"\n## {f.path}\n\n```{lang}\n{f.content}\n```")
        content = "\n\n".join(body_lines)

        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=f"{target.slug}/tree/{branch}/{target.path}",
            author=target.owner,
            description=f"子目录采样（{len(collected_files)} 个文件）",
            content=content[:_MAX_RAW_STORE],
            markdown_content=content[:_MAX_RAW_STORE],
            images=images,
            metadata={
                "target_kind": TARGET_TREE,
                "branch": branch,
                "path": target.path,
                "collected_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "project_type": profile.project_type,
                "stacks": profile.stacks,
                "repo": {"full_name": repo.get("full_name"), "description": repo.get("description")},
                "sampling": {
                    "files": [_record_sampling_dict(r) for r in sampled_records],
                    "summary": summary,
                },
                "sampling_summary": summary,
                "collection_diagnostics": summary,
            },
            fetch_status="fetched",
            warnings=warnings,
        )

    async def _fetch_blob(self, url: str, normalized: str, target: GitHubTarget,
                          options: dict) -> SourceDocument:
        assert target.branch and target.path
        repo = await self._client.get_repo(target.owner, target.repo)
        content = await self._client.get_blob_content(
            target.owner, target.repo, target.branch, target.path,
            max_chars=12000 + 2000,
        )
        lang = target.path.rsplit(".", 1)[-1] if "." in target.path else ""
        images = extract_github_images(
            content, owner=target.owner, repo=target.repo,
            branch=target.branch, source_path=target.path,
        ) if target.path.endswith((".md", ".rst", ".html")) else []
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=f"{target.slug}: {target.path}",
            author=target.owner,
            description=f"文件 {target.path}（分支 {target.branch}）",
            content=content,
            markdown_content=content,
            images=_dedupe_images(images)[:15],
            code_blocks=[CodeBlock(language=lang, code=content[:12000], file_path=target.path)],
            metadata={
                "target_kind": TARGET_BLOB,
                "branch": target.branch,
                "path": target.path,
                "repo": {"full_name": repo.get("full_name")},
            },
            fetch_status="fetched",
        )

    async def _fetch_issue(self, url: str, normalized: str, target: GitHubTarget,
                           options: dict) -> SourceDocument:
        assert target.number is not None
        await self._progress(f"获取 Issue #{target.number}")
        issue = await self._client.get_issue(target.owner, target.repo, target.number)
        body = issue.get("body") or ""
        images = extract_github_images(
            body, owner=target.owner, repo=target.repo,
            branch=(await self._safe_default_branch(target)),
            source_path=f"issue-{target.number}",
        )
        content = f"# {issue.get('title', 'Untitled')}\n\n{body}"
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=issue.get("title", f"Issue #{target.number}"),
            author=(issue.get("user") or {}).get("login", target.owner),
            description=f"Issue #{target.number} · {issue.get('state', '')}",
            content=content[:_MAX_RAW_STORE],
            markdown_content=content[:_MAX_RAW_STORE],
            images=_dedupe_images(images)[:15],
            metadata={
                "target_kind": TARGET_ISSUE,
                "number": target.number,
                "state": issue.get("state"),
                "labels": [item.get("name") for item in issue.get("labels") or []],
                "comments": issue.get("comments", 0),
                "repo": {"full_name": f"{target.owner}/{target.repo}"},
            },
            fetch_status="fetched",
        )

    async def _fetch_release(self, url: str, normalized: str, target: GitHubTarget,
                             options: dict) -> SourceDocument:
        await self._progress("获取 Release")
        if target.tag:
            release = await self._client.get_release_by_tag(target.owner, target.repo, target.tag)
        else:
            release = await self._client.get_latest_release(target.owner, target.repo)
        body = release.get("body") or ""
        images = extract_github_images(
            body, owner=target.owner, repo=target.repo,
            branch=(await self._safe_default_branch(target)),
            source_path=f"release-{release.get('tag_name', '')}",
        )
        content = f"# {release.get('name') or release.get('tag_name', 'Release')}\n\n{body}"
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=release.get("name") or release.get("tag_name", "Release"),
            author=target.owner,
            description=f"Release {release.get('tag_name', '')}",
            content=content[:_MAX_RAW_STORE],
            markdown_content=content[:_MAX_RAW_STORE],
            images=_dedupe_images(images)[:15],
            metadata={
                "target_kind": TARGET_RELEASE,
                "tag": release.get("tag_name"),
                "published_at": release.get("published_at"),
                "assets": [a.get("name") for a in release.get("assets") or []][:10],
                "repo": {"full_name": f"{target.owner}/{target.repo}"},
            },
            fetch_status="fetched",
        )

    async def _fetch_pull(self, url: str, normalized: str, target: GitHubTarget,
                          options: dict) -> SourceDocument:
        assert target.number is not None
        await self._progress(f"获取 PR #{target.number}")
        pull = await self._client.get_pull(target.owner, target.repo, target.number)
        body = pull.get("body") or ""
        images = extract_github_images(
            body, owner=target.owner, repo=target.repo,
            branch=(await self._safe_default_branch(target)),
            source_path=f"pull-{target.number}",
        )
        files_changed = pull.get("changed_files", 0)
        content = (
            f"# PR #{target.number}: {pull.get('title', '')}\n\n"
            f"{pull.get('user', {}).get('login', '')} 想将 {pull.get('head', {}).get('ref', '')} "
            f"合入 {pull.get('base', {}).get('ref', '')}（{files_changed} 个文件变更，"
            f"+{pull.get('additions', 0)}/-{pull.get('deletions', 0)}）\n\n{body}"
        )
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=pull.get("title", f"PR #{target.number}"),
            author=(pull.get("user") or {}).get("login", target.owner),
            description=f"PR #{target.number} · {pull.get('state', '')}",
            content=content[:_MAX_RAW_STORE],
            markdown_content=content[:_MAX_RAW_STORE],
            images=_dedupe_images(images)[:15],
            metadata={
                "target_kind": TARGET_PULL,
                "number": target.number,
                "state": pull.get("state"),
                "changed_files": files_changed,
                "additions": pull.get("additions"),
                "deletions": pull.get("deletions"),
                "head": pull.get("head", {}).get("ref"),
                "base": pull.get("base", {}).get("ref"),
                "repo": {"full_name": f"{target.owner}/{target.repo}"},
            },
            fetch_status="fetched",
        )

    # ---- 辅助 ----

    async def _safe_default_branch(self, target: GitHubTarget) -> str:
        try:
            repo = await self._client.get_repo(target.owner, target.repo)
            return repo.get("default_branch") or "main"
        except Exception:  # noqa: BLE001
            return "main"

    def _manual_document(self, url: str, normalized: str, target: GitHubTarget,
                         manual_text: str) -> SourceDocument:
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=f"{target.slug}",
            author=target.owner,
            description="手动粘贴内容",
            content=manual_text,
            markdown_content=manual_text,
            metadata={"target_kind": target.kind, "fetcher": "github_manual"},
            fetch_status="fetched",
        )

    async def _progress(self, message: str) -> None:
        """供 handler 注入进度回调；Provider 单独使用时为空操作。"""
        hook = getattr(self, "_progress_hook", None)
        if hook is not None:
            await hook(message)


def _record_sampling_dict(record) -> dict:  # noqa: ANN001
    from mediaflow.sources.github.sampler import record_to_sampling_dict

    return record_to_sampling_dict(record)


def _dedupe_images(images: list[SourceImage]) -> list[SourceImage]:
    seen: set[str] = set()
    result: list[SourceImage] = []
    for img in images:
        if img.url not in seen:
            seen.add(img.url)
            result.append(img)
    return result


def _extract_code_blocks(markdown_text: str) -> list[CodeBlock]:
    import re

    blocks: list[CodeBlock] = []
    for match in re.finditer(r"```(\w*)\n([\s\S]*?)```", markdown_text or ""):
        code = match.group(2).strip()
        if code:
            blocks.append(CodeBlock(language=match.group(1), code=code[:4000]))
    return blocks


def _compose_content(repo: dict, readme_text: str) -> str:
    parts = [f"# {repo.get('full_name', '')}"]
    if repo.get("description"):
        parts.append(f"> {repo['description']}\n")
    topics = repo.get("topics") or []
    if topics:
        parts.append(f"**Topics:** {', '.join(topics)}\n")
    if readme_text:
        parts.append(readme_text)
    return "\n\n".join(parts)


_OFFICIAL_SITE_SKIP_HOSTS = (
    "github.com",
    "raw.githubusercontent.com",
    "twitter.com",
    "x.com",
    "discord.gg",
    "discord.com",
    "youtube.com",
    "linkedin.com",
    "opencollective.com",
    "patreon.com",
)


def _official_site_url(homepage: object, readme_text: str) -> str | None:
    import re as _re

    def usable(value: str) -> bool:
        value = value.strip()
        if not value.startswith(("http://", "https://")):
            return False
        host = value.split("://", 1)[1].split("/", 1)[0].lower()
        if any(host == skip or host.endswith("." + skip) for skip in _OFFICIAL_SITE_SKIP_HOSTS):
            return False
        return True

    if isinstance(homepage, str) and usable(homepage):
        return homepage.strip()
    for match in _re.findall(r"https?://[^\s)\]\"'<>]+", readme_text or ""):
        cleaned = match.rstrip(".,;:)")
        if usable(cleaned):
            return cleaned
    return None


def _parse_site_html(html: str) -> tuple[str, str, str]:
    import html as _html
    import re as _re

    title_match = _re.search(r"<title[^>]*>(.*?)</title>", html, _re.IGNORECASE | _re.DOTALL)
    title = _html.unescape(_re.sub(r"\s+", " ", title_match.group(1))).strip() if title_match else ""
    description = ""
    for pattern in (
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
    ):
        found = _re.search(pattern, html, _re.IGNORECASE)
        if found:
            description = _html.unescape(found.group(1)).strip()
            break
    body = _re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    body = _re.sub(r"(?s)<[^>]+>", " ", body)
    body = _html.unescape(body)
    lines = [_re.sub(r"\s+", " ", line).strip() for line in body.splitlines()]
    text = "\n".join(line for line in lines if line)
    return title, description, text
