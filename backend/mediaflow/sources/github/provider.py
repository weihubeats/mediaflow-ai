"""GitHubProvider（第二节核心）：仓库分析 / 子目录 / 单文件 / Issue / Release / PR。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from mediaflow.core.errors import NotFoundError, ValidationError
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
    SKIP_BUDGET_EXHAUSTED,
    SKIP_EMPTY_CONTENT,
    SKIP_FETCH_FAILED,
    SKIP_FILE_TOO_LARGE,
    RepositoryAnalyzer,
    SampledFile,
)
from mediaflow.sources.github.client import GitHubClient, GitHubNotFoundError
from mediaflow.sources.github.images import (
    classify_image_role,
    extract_github_images,
    is_junk_github_image,
    is_junk_github_image_by_alt,
    resolve_github_image_url,
)
from mediaflow.sources.github.markdown_sections import (
    collect_excluded_sections,
    parse_markdown_sections,
)
from mediaflow.sources.github.symbol_slicing import slice_source
from mediaflow.sources.github.urls import GitHubTarget, parse_github_url
from mediaflow.sources.urls import normalize_url

logger = logging.getLogger(__name__)

_MAX_RAW_STORE = 200_000  # 原始 README 等落库截断上限


class GitHubProvider(SourceProvider):
    source_type = "github"

    def __init__(self, client: GitHubClient | None = None):
        self._client = client or GitHubClient()

    async def _sample_one(
        self,
        *,
        owner: str,
        repo: str,
        branch: str,
        path: str,
        category: str,
        analyzer: RepositoryAnalyzer,
        warnings: list[str],
        enable_symbol_slicing: bool = True,
    ) -> SampledFile:
        """拉取单文件原文 → （源码）符号切片 → 预算截断。任何失败都返回明确标记 skipped 的记录。

        绝不返回 0 字符空壳作为成功采集；也不把跳过记录加入 evidence_index。
        """
        fetch_cap = int(analyzer.limits["source_fetch_max_chars"])
        per_file_cap = (
            analyzer.limits["readme_max_chars"] if category == "readme"
            else analyzer.limits["doc_file_max_chars"] if category == "doc"
            else analyzer.limits["source_file_max_chars"]
        )
        try:
            raw = await self._client.get_blob_content(
                owner, repo, branch, path, max_chars=fetch_cap
            )
        except Exception as exc:  # noqa: BLE001 单文件失败不阻断
            warnings.append(f"文件 {path} 读取失败: {exc}")
            return analyzer.skipped(path, category, SKIP_FETCH_FAILED)

        if not raw or not raw.strip():
            warnings.append(f"跳过空文件 {path}")
            return analyzer.skipped(path, category, SKIP_EMPTY_CONTENT)

        symbols_meta: list[dict] = []
        content_to_budget = raw
        if enable_symbol_slicing and category == "source":
            sliced = slice_source(raw, path, max_chars=int(per_file_cap))
            content_to_budget = sliced["text"] or raw[:int(per_file_cap)]
            symbols_meta = sliced.get("symbols") or []
            if sliced.get("sliced") and sliced.get("coverage", 1.0) < 1.0:
                warnings.append(
                    f"源码 {path} 按符号切片：采纳 {len(symbols_meta)}/{sliced.get('identified_symbols', 0)} "
                    f"个符号（优先保留入口/核心类/关键函数）"
                )

        sampled = analyzer.truncate(path, category, content_to_budget)
        if sampled is None:
            warnings.append(f"预算耗尽，跳过文件 {path}（不计入成功采集）")
            return analyzer.skipped(path, category, SKIP_BUDGET_EXHAUSTED, original_chars=len(raw))
        sampled.symbols = symbols_meta
        return sampled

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

        languages = {}
        try:
            languages = await self._client.get_languages(target.owner, target.repo)
        except Exception:  # noqa: BLE001
            warnings.append("语言分布获取失败")
        primary_languages = tuple(sorted(languages, key=languages.get, reverse=True)[:3]) if languages else tuple(
            [repo.get("language")] if repo.get("language") else []
        )

        tree_files = analyzer.analyze_tree(tree_data, primary_languages)
        plan = analyzer.plan(tree_files)

        # README（专用接口，独立预算池；不参与符号切片）
        await self._progress("获取 README")
        readme_text = ""
        try:
            readme_text = await self._client.get_readme(
                target.owner, target.repo, max_chars=analyzer.limits["readme_max_chars"]
            )
        except GitHubNotFoundError:
            warnings.append("仓库没有 README")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"README 获取失败: {exc}")
        if readme_text and not readme_text.strip():
            warnings.append("README 内容为空，跳过")
            readme_text = ""

        # README 章节语义识别：只做标注，原文与图片清单完整保留
        readme_sections = parse_markdown_sections(readme_text) if readme_text else []
        readme_section_dicts = [section.to_dict() for section in readme_sections]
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
                # 图片语义标注：章节上下文优先，规则分类结果随 SourceDocument 元数据保留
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
        excluded_sections = collect_excluded_sections(readme_sections)
        if excluded_sections:
            warnings.append(
                f"README 章节语义识别：共 {len(readme_sections)} 个章节，"
                f"{len(excluded_sections)} 个赞助/推广章节按技术解读默认策略排除"
                "（原文完整保留，可在素材中心手动恢复）"
            )

        # 采样文件内容（含 skipped 记录，供采集诊断统计；skipped 不进 evidence_index）
        sampled: list[SampledFile] = []
        analyzer.reset_budget()
        if readme_text:
            readme_sample = analyzer.truncate("README.md", "readme", readme_text)
            if readme_sample is not None:
                sampled.append(readme_sample)
            else:
                warnings.append("README 超出独立预算池，跳过")
        total_planned = sum(len(items) for items in plan.values())
        planned_count = total_planned + (1 if readme_text else 0)
        done = 0
        for category, items in plan.items():
            for tree_file in items:
                done += 1
                if done % 3 == 0 or done == total_planned:
                    await self._progress(f"采样源码 {done}/{total_planned}")
                if tree_file.size > analyzer.limits["max_file_size_bytes"]:
                    warnings.append(f"跳过大文件 {tree_file.path}（{tree_file.size} bytes）")
                    sampled.append(analyzer.skipped(
                        tree_file.path, tree_file.category, SKIP_FILE_TOO_LARGE, tree_file.size))
                    continue
                sampled.append(await self._sample_one(
                    owner=target.owner, repo=target.repo, branch=branch,
                    path=tree_file.path, category=category,
                    analyzer=analyzer, warnings=warnings,
                ))
        _ = planned_count  # 诊断用：计划文件数（README + plan）

        # 图片提取：README + 文档文件
        await self._progress("提取图片链接")
        images: list[SourceImage] = extract_github_images(
            readme_text, owner=target.owner, repo=target.repo,
            branch=branch, source_path="README.md",
        )
        for doc_file in sampled:
            if doc_file.category == "doc" and doc_file.path != "README.md":
                images.extend(extract_github_images(
                    doc_file.content, owner=target.owner, repo=target.repo,
                    branch=branch, source_path=doc_file.path,
                ))
        images = _dedupe_images(images)[:15]

        # 辅助事实（失败不阻断）
        releases, commits, issues = [], [], []
        try:
            releases = await self._client.get_releases(target.owner, target.repo, limit=3)
        except Exception:  # noqa: BLE001
            warnings.append("Releases 获取失败")
        try:
            commits = await self._client.get_commits(target.owner, target.repo, limit=3)
        except Exception:  # noqa: BLE001
            warnings.append("提交记录获取失败")
        try:
            issues = await self._client.get_issues(target.owner, target.repo, limit=3)
        except Exception:  # noqa: BLE001
            warnings.append("Issues 获取失败")

        # 采集诊断（Task 4）：成功率 / 预算分配 / 截断与空内容文件清单
        collection_diagnostics = _build_collection_diagnostics(analyzer, sampled, planned_count)

        # 报告（确定性事实，可追溯）：保留 commit SHA 以便证据链定位到具体版本
        commit_sha = ""
        if commits:
            commit_sha = str((commits[0] or {}).get("sha") or "") if isinstance(commits[0], dict) else ""
        builder = RepositoryAnalysisBuilder(
            repo_info=repo, readme_text=readme_text, sampled_files=sampled,
            languages=languages, releases=releases, commits=commits,
            issues=issues, doc_files=[f for f in sampled if f.category == "doc"],
            images=images, tree_stats=analyzer.tree_stats,
            sections=readme_section_dicts,
            commit_sha=commit_sha,
            repo_url=f"https://github.com/{repo.get('full_name') or target.slug}",
            branch=branch,
            collection_diagnostics=collection_diagnostics,
        )
        analysis = builder.build()
        analysis["generated_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        content = _compose_content(repo, readme_text)
        code_blocks = _extract_code_blocks(readme_text)
        # README 行号映射：落库正文由「仓库标题/描述/topics + README」拼接而成，
        # 记录 README 在组合正文中的行偏移与总行数，参考来源才能给出真实 README 行号。
        readme_line_count = readme_text.count("\n") + 1 if readme_text else 0
        readme_line_offset = 0
        if readme_text:
            readme_index = content.rfind(readme_text)
            if readme_index > 0:
                readme_line_offset = content[:readme_index].count("\n")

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
                "repo_url": f"https://github.com/{repo.get('full_name') or target.slug}",
                "readme_path": "README.md",
                "readme_line_offset": readme_line_offset,
                "readme_line_count": readme_line_count,
                "repo": {k: repo.get(k) for k in (
                    "full_name", "description", "stargazers_count", "forks_count",
                    "language", "default_branch", "license", "topics", "homepage",
                    "created_at", "pushed_at", "open_issues_count",
                )},
                "languages": languages,
                "tree_stats": analyzer.tree_stats,
                "sampling_limits": analyzer.limits,
                "collection_diagnostics": collection_diagnostics,
                "analysis": analysis,  # RepositoryAnalysis 报告（事实可追溯）
                # 章节语义标注与默认过滤结果（均不删改原始 SourceDocument）
                "markdown_sections": readme_section_dicts,
                "material_filter": {
                    "strategy": "auto",
                    "overrides": [],
                    "excluded_sections": excluded_sections,
                },
            },
            fetch_status="fetched",
            warnings=warnings,
        )

    async def _fetch_subtree(self, url: str, normalized: str, target: GitHubTarget,
                             options: dict) -> SourceDocument:
        assert target.branch and target.path
        warnings: list[str] = []
        repo = await self._client.get_repo(target.owner, target.repo)
        branch = target.branch or repo.get("default_branch") or "main"

        await self._progress(f"读取子目录 {target.path}")
        analyzer = RepositoryAnalyzer()
        tree_data = await self._client.get_tree(target.owner, target.repo, branch)
        # 过滤出子目录内的条目
        prefix = target.path.rstrip("/") + "/"
        subtree = {
            "tree": [e for e in (tree_data.get("tree") or []) if str(e.get("path", "")).startswith(prefix)],
            "truncated": tree_data.get("truncated", False),
        }
        if not subtree["tree"]:
            raise NotFoundError(f"子目录不存在或为空: {target.path}")

        languages = await self._client.get_languages(target.owner, target.repo)
        _ = languages  # 子目录分析暂不使用语言分布（保留接口对称性）
        tree_files = analyzer.analyze_tree(subtree, tuple([repo.get("language")] if repo.get("language") else []))
        plan = analyzer.plan(tree_files)
        analyzer.reset_budget()

        sampled: list[SampledFile] = []
        planned_count = sum(len(items) for items in plan.values())
        for category, items in plan.items():
            for tree_file in items:
                if tree_file.size > analyzer.limits["max_file_size_bytes"]:
                    warnings.append(f"跳过大文件 {tree_file.path}（{tree_file.size} bytes）")
                    sampled.append(analyzer.skipped(
                        tree_file.path, tree_file.category, SKIP_FILE_TOO_LARGE, tree_file.size))
                    continue
                sampled.append(await self._sample_one(
                    owner=target.owner, repo=target.repo, branch=branch,
                    path=tree_file.path, category=category,
                    analyzer=analyzer, warnings=warnings,
                ))
        subtree_diagnostics = _build_collection_diagnostics(analyzer, sampled, planned_count)

        images: list[SourceImage] = []
        for doc_file in sampled:
            if doc_file.category in ("doc", "readme"):
                images.extend(extract_github_images(
                    doc_file.content, owner=target.owner, repo=target.repo,
                    branch=branch, source_path=doc_file.path,
                ))
        images = _dedupe_images(images)[:15]

        collected_files = [f for f in sampled if f.collected]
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
            description=f"子目录采样（{len(sampled)} 个文件）",
            content=content[:_MAX_RAW_STORE],
            markdown_content=content[:_MAX_RAW_STORE],
            images=images,
            metadata={
                "target_kind": TARGET_TREE,
                "branch": branch,
                "path": target.path,
                "repo": {"full_name": repo.get("full_name"), "description": repo.get("description")},
                "sampled": [
                    {"path": f.path, "category": f.category, "chars": f.chars,
                     "status": f.status, "skip_reason": f.skip_reason}
                    for f in sampled
                ],
                "collection_diagnostics": subtree_diagnostics,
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


def _build_collection_diagnostics(
    analyzer: RepositoryAnalyzer, sampled: list[SampledFile], planned_count: int
) -> dict:
    """汇总文件采集成功率、预算分配、截断/跳过/空内容清单（确定性，供诊断面板）。"""
    total = len(sampled) or planned_count
    succeeded = [f for f in sampled if f.collected]
    skipped = [f for f in sampled if f.status == "skipped"]
    truncated = [f for f in sampled if f.truncated and f.collected]
    empty = [f for f in sampled if f.status == "skipped" and f.skip_reason in ("empty_content",)]
    return {
        "planned_files": planned_count,
        "attempted_files": total,
        "collected_files": len(succeeded),
        "skipped_files": len(skipped),
        "success_rate": round(len(succeeded) / total, 4) if total else 0.0,
        "budget": analyzer.budget_report(),
        "truncated_files": [
            {"path": f.path, "original_chars": f.original_chars,
             "kept_chars": max(0, f.original_chars - f.omitted_chars),
             "omitted_chars": f.omitted_chars}
            for f in truncated
        ],
        "empty_files": [
            {"path": f.path, "reason": f.skip_reason} for f in empty
        ],
        "skipped_files_detail": [
            {"path": f.path, "reason": f.skip_reason, "original_chars": f.original_chars}
            for f in skipped
        ],
    }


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
