"""Actionability Engine：核验正文中的操作内容是否真实、完整、可执行。

只检查文章主动承诺或实际提供的操作内容，不强迫每篇文章都提供安装命令：
- 提取安装/启动/配置命令、下载链接、UI 路径、API 示例、预期结果与时间承诺；
- 逐项对照 Evidence Store 核验，不把模型推测写成官方操作说明；
- 按 article_type 执行差异化策略（项目推荐/技术教程/深度分析）；
- 生成可定位的 QualityIssue，并保留 ActionItem 证据与核验状态。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from mediaflow.evidence.models import EvidenceStore
from mediaflow.generation.schemas import (
    ActionabilityReport,
    ActionItem,
    QualityIssue,
)

STRATEGIES: dict[str, dict[str, Any]] = {
    "project_recommendation": {
        "label": "项目推荐",
        "requires_commands": False,
        "requires_prerequisites": False,
        "requires_expected_result": False,
        "requires_try_path_when_promised": True,
        "prompt": "最低要求是清楚的尝试路径、适合谁、所需环境与如何验证项目价值；不强制安装命令。",
    },
    "technical_tutorial": {
        "label": "技术教程",
        "requires_commands": True,
        "requires_prerequisites": True,
        "requires_expected_result": True,
        "requires_try_path_when_promised": True,
        "prompt": "必须提供必要的命令、代码、前置条件和预期结果，步骤必须可执行。",
    },
    "deep_analysis": {
        "label": "深度分析",
        "requires_commands": False,
        "requires_prerequisites": False,
        "requires_expected_result": False,
        "requires_try_path_when_promised": False,
        "prompt": "不强制出现安装步骤，重点检查数据、技术结论和分析推理；仅核验实际出现的操作内容。",
    },
}

DEFAULT_STRATEGY = {
    "label": "通用文章",
    "requires_commands": False,
    "requires_prerequisites": False,
    "requires_expected_result": False,
    "requires_try_path_when_promised": True,
    "prompt": "只有文章主动承诺操作内容时才检查是否兑现，不强制安装命令。",
}

_COMMAND_VERBS = {
    "brew", "npm", "pnpm", "yarn", "pip", "pip3", "cargo", "go", "apt", "apt-get",
    "winget", "scoop", "choco", "curl", "wget", "git", "docker", "podman", "make",
    "cmake", "python", "python3", "node", "npx", "deno", "uv", "poetry", "open",
    "code", "vim", "cd", "mkdir", "cp", "mv", "rm", "export", "set", "source",
    "openidea-plugin", "openidea",
}
_INSTALL_RE = re.compile(
    r"(?:^|\s)(?:brew\s+install|brew\s+install\s+--cask|npm\s+(?:install|i)\b|"
    r"pnpm\s+(?:install|add)\b|yarn\s+add\b|pip(?:3)?\s+install\b|"
    r"cargo\s+install\b|go\s+install\b|apt(?:-get)?\s+install\b|"
    r"winget\s+install\b|scoop\s+install\b|choco\s+install\b|"
    r"curl\s+[^\n|]+\|\s*(?:ba)?sh|wget\s+[^\n]+|make\s+install)",
    re.IGNORECASE,
)
_START_RE = re.compile(
    r"(?:^|\s)(?:npm\s+(?:run\s+)?(?:dev|start)|pnpm\s+(?:dev|start)|yarn\s+(?:dev|start)|"
    r"cargo\s+run|go\s+run\b|python(?:3)?\s+[^\s]+\.py|node\s+[^\s]+\.js|"
    r"uvicorn\s+[^\s]+|docker\s+run\b|\.\/[\w./-]+|openidea(?:-plugin)?\s+[^\n]+)",
    re.IGNORECASE,
)
_CONFIG_RE = re.compile(
    r"(?:^|\s)(?:export\s+[A-Z_][A-Z0-9_]*=|git\s+config\b|npm\s+config\s+set\b|"
    r"pip\s+config\s+set\b|openidea-plugin\s+config\b)",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s)）>,，。；;\"']+")
_MALFORMED_URL_RE = re.compile(r"https?://(?=\s|$|[)）>,，。；;])")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n([\s\S]*?)```", re.MULTILINE)
_UI_PATH_RE = re.compile(
    r"(?:打开|点击|进入|选择|前往|点击菜单|依次打开)\s*[：:]?\s*"
    r"([^\n。；;]{1,80}?(?:→|->|>|»|/|菜单|选项|设置|偏好|插件|工具窗口|Extensions|Plugins|Settings|Preferences)[^\n。；;]{0,100})",
    re.IGNORECASE,
)
_UI_DIRECT_PATH_RE = re.compile(
    r"(?:File|Edit|View|Tools|Window|Help|Settings|Preferences|Plugins|Extensions)"
    r"\s*(?:>|→|->|»)\s*[^\n。；;]{1,100}",
    re.IGNORECASE,
)
_TIME_PROMISE_RE = re.compile(
    r"(?:只需|只需要|仅需|仅用|不到|用|花)?\s*"
    r"(\d+(?:\.\d+)?)\s*(分钟|小时|天|秒|周)\s*(?:就|即可|可以|能|足够)?\s*"
    r"(?:上手|学会|掌握|完成|部署|搭建|跑通|安装完成|搞定|开始使用|做出|实现)",
    re.IGNORECASE,
)
_TIME_CLAIM_RE = re.compile(
    r"(?:十分钟|几分钟|一分钟|三分钟|5\s*分钟|10\s*分钟|半小时|一小时).{0,12}"
    r"(?:上手|学会|完成|部署|搭建|搞定|入门)",
    re.IGNORECASE,
)
_PROMISE_RE = re.compile(
    r"(?:安装方式|安装命令|安装步骤|可以通过|可通过|支持通过|使用\s*Homebrew|通过\s*Homebrew|"
    r"一键安装|快速安装|运行命令|启动命令|配置命令|下载地址|下载链接|下载安装包|"
    r"官方(?:安装|操作)?(?:步骤|说明|教程|文档)|按照官方)",
    re.IGNORECASE,
)
_PREREQ_RE = re.compile(r"前置|准备|环境|版本|依赖|要求|需要先|Prerequisite|Requirements", re.IGNORECASE)
_EXPECTED_RE = re.compile(r"预期|结果应|应该看到|会看到|输出|返回|验证成功|成功后|检查", re.IGNORECASE)
_API_HINT_RE = re.compile(
    r"(?:^|\n)\s*(?:import\s+|from\s+\S+\s+import|def\s+|class\s+|const\s+|let\s+|"
    r"async\s+def|func\s+|client\.|requests\.|fetch\(|await\s+|curl\s+-X|createClient\()",
)
_OFFICIAL_CLAIM_RE = re.compile(r"(官方文档|官方说明|官方步骤|官方教程|官方操作|按照官方|官方推荐)", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(r"(?:<[^>]+>|YOUR_|your_|example\.com|xxx|\.\.\.|…|TODO|placeholder)", re.IGNORECASE)
_UI_ALIASES = {
    "设置": ("设置", "settings", "preferences"),
    "偏好": ("偏好", "preferences", "settings"),
    "插件": ("插件", "plugins", "extensions", "plugin", "extension"),
    "扩展": ("扩展", "extensions", "plugins"),
    "工具窗口": ("工具窗口", "tool windows", "tool window"),
    "文件": ("文件", "file"),
    "视图": ("视图", "view"),
    "帮助": ("帮助", "help"),
    "窗口": ("窗口", "window"),
    "菜单": ("菜单", "menu"),
    "终端": ("终端", "terminal"),
    "项目": ("项目", "project"),
    "新建": ("新建", "new"),
    "打开": ("打开", "open"),
}


@dataclass
class _EvidenceCorpus:
    store: EvidenceStore

    def __post_init__(self) -> None:
        self.items = list(self.store.items)
        self.haystacks: list[tuple[str, str, str]] = []
        self.urls: dict[str, str] = {}
        for item in self.items:
            text = "\n".join(
                part
                for part in (
                    item.claim,
                    item.content,
                    item.source_url,
                    item.citation_url,
                    item.file_path,
                    str(item.metadata.get("module") or "") if item.metadata else "",
                )
                if part
            )
            self.haystacks.append((item.evidence_id, item.evidence_type.value, text))
            for url in _URL_RE.findall(text):
                self.urls[self._normalize_url(url)] = item.evidence_id
            if item.source_url:
                self.urls[self._normalize_url(item.source_url)] = item.evidence_id
            if item.citation_url:
                self.urls[self._normalize_url(item.citation_url)] = item.evidence_id
        self.full_text = "\n".join(text for _, _, text in self.haystacks)

    @staticmethod
    def _normalize_url(url: str) -> str:
        value = (url or "").strip().rstrip("，。；;,.!?！？")
        try:
            parts = urlsplit(value)
        except ValueError:
            return value.rstrip("/").lower()
        if not parts.scheme or not parts.hostname:
            return value.rstrip("/").lower()
        return urlunsplit(
            (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, "")
        )

    def match_exact(self, text: str) -> list[str]:
        needle = re.sub(r"\s+", " ", (text or "").strip())
        if not needle:
            return []
        matched: list[str] = []
        for evidence_id, _, haystack in self.haystacks:
            if needle.lower() in re.sub(r"\s+", " ", haystack).lower():
                matched.append(evidence_id)
        return matched

    def match_tokens(self, text: str, *, min_tokens: int = 1) -> list[str]:
        tokens = [
            token.lower()
            for token in re.findall(r"[A-Za-z][A-Za-z0-9_.\-]{2,}|[\u4e00-\u9fff]{2,}", text or "")
            if token.lower() not in {"the", "and", "for", "with", "from", "this", "that", "项目", "官方", "文档"}
        ]
        if not tokens:
            return []
        matched: list[str] = []
        for evidence_id, _, haystack in self.haystacks:
            lower = haystack.lower()
            hits = sum(1 for token in set(tokens) if token in lower)
            if hits >= min_tokens:
                matched.append(evidence_id)
        return matched

    def match_url(self, url: str) -> list[str]:
        normalized = self._normalize_url(url)
        evidence_id = self.urls.get(normalized)
        if evidence_id:
            return [evidence_id]
        # 允许路径前缀/尾部参数差异：精确 URL 出现在证据文本里
        bare = normalized.split("?", 1)[0]
        return self.match_exact(bare)

    def match_ui_path(self, path: str) -> list[str]:
        segments = [
            segment.strip()
            for segment in re.split(r"\s*(?:→|->|>|»|/)\s*", path or "")
            if segment.strip()
        ]
        if len(segments) < 2:
            return []
        matched: list[str] = []
        for evidence_id, _, haystack in self.haystacks:
            lower = haystack.lower()
            hits = 0
            for segment in segments:
                aliases = _UI_ALIASES.get(segment.lower(), (segment.lower(),))
                if any(alias.lower() in lower for alias in aliases):
                    hits += 1
            if hits >= max(2, len(segments) - 1):
                matched.append(evidence_id)
        return matched


def _strategy_for(article_type: str) -> dict[str, Any]:
    return STRATEGIES.get(article_type, DEFAULT_STRATEGY)


def _line_location(line_no: int) -> str:
    return f"第 {line_no} 行"


def _issue(
    code: str,
    message: str,
    *,
    location: str = "正文",
    suggestion: str = "",
    excerpt: str = "",
    severity: str = "warning",
    category: str = "editorial",
) -> QualityIssue:
    return QualityIssue(
        category=category,
        code=code,
        severity=severity,
        gate_level="BLOCKER" if severity == "blocker" else "WARNING",
        dimension="practical_completeness",
        location=location,
        message=message[:300],
        fix_suggestion=suggestion[:300],
        excerpt=excerpt[:200],
        revision_required=True,
    )


def _valid_url(url: str) -> bool:
    value = (url or "").strip().rstrip("，。；;,.!?！？")
    if not value or _PLACEHOLDER_RE.search(value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and bool(parts.hostname) and "." in parts.hostname


def _is_command_like(text: str) -> bool:
    clean = text.strip().strip("$").strip()
    if not clean or len(clean) > 300:
        return False
    if _URL_RE.fullmatch(clean):
        return False
    first = re.split(r"\s+", clean)[0]
    if first in _COMMAND_VERBS:
        return True
    if re.match(r"^[a-z][a-z0-9_-]*(?:-[a-z0-9_-]+)+\s+\S+", clean):
        return True
    if re.match(r"^(?:\./|/usr/|/opt/|https?://)", clean):
        return True
    return False


def _command_type(command: str) -> str:
    if _CONFIG_RE.search(command):
        return "config_command"
    if _INSTALL_RE.search(command):
        return "install_command"
    if _START_RE.search(command):
        return "start_command"
    return "start_command"


def _extract_commands(content: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    # Fenced code blocks: preserve line numbers and distinguish shell commands from API examples
    for match in _FENCE_RE.finditer(content):
        start_line = content[: match.start()].count("\n") + 1
        lang = (match.group(1) or "").lower()
        body = match.group(2) or ""
        body_start = start_line + 1
        if lang in {"bash", "sh", "zsh", "shell", "console", "powershell", "ps1", ""}:
            for offset, line in enumerate(body.splitlines()):
                clean = line.strip().lstrip("$").strip()
                if not clean or clean.startswith(("#", "//")):
                    continue
                if _is_command_like(clean):
                    key = (clean, body_start + offset)
                    if key not in seen:
                        seen.add(key)
                        found.append(
                            {
                                "command": clean,
                                "line": body_start + offset,
                                "language": lang,
                                "api_body": "",
                            }
                        )
        if lang not in {"bash", "sh", "zsh", "shell", "console", "powershell", "ps1"} or _API_HINT_RE.search(body):
            if _API_HINT_RE.search(body):
                found.append(
                    {
                        "command": "",
                        "line": start_line,
                        "language": lang,
                        "api_body": body.strip(),
                    }
                )
    # Inline code commands
    for match in _INLINE_CODE_RE.finditer(content):
        candidate = match.group(1).strip()
        if not _is_command_like(candidate):
            continue
        line_no = content[: match.start()].count("\n") + 1
        key = (candidate, line_no)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            {
                "command": candidate,
                "line": line_no,
                "language": "inline",
                "api_body": "",
            }
        )
    return found


def _verify_command(
    command: str,
    corpus: _EvidenceCorpus,
) -> tuple[str, list[str], str]:
    if _PLACEHOLDER_RE.search(command):
        return "invalid", [], "命令包含占位符或示例值，读者无法直接执行"
    ids = corpus.match_exact(command)
    if not ids:
        # 允许 shell 提示符/行尾标点差异后再次匹配
        cleaned = command.strip().rstrip("。；;")
        ids = corpus.match_exact(cleaned)
    if ids:
        return "verified", ids, f"在证据 {', '.join(ids)} 中找到相同命令"
    # 命令可能写在源码里（如 Command::new("xcode-select").arg("-p")）：
    # 所有 token 都出现在同一条证据中时，记为“部分核验”，不直接判为编造。
    tokens = [token for token in re.split(r"\s+", cleaned) if len(token) >= 3]
    if tokens:
        for evidence_id, _, haystack in corpus.haystacks:
            lower = haystack.lower()
            if any(token.lower() not in lower for token in tokens):
                continue
            return (
                "unverified",
                [evidence_id],
                f"命令由证据 {evidence_id} 中的调用/代码片段组合而来，需读者按实际环境核对",
            )
    return "unsupported", [], "素材证据中没有提供该命令，不能把模型推测写成可执行命令"


def _verify_api_example(
    body: str,
    corpus: _EvidenceCorpus,
) -> tuple[str, list[str], str]:
    if not body.strip():
        return "unsupported", [], "空代码示例"
    if _PLACEHOLDER_RE.search(body):
        return "invalid", [], "API 示例包含占位符，读者无法直接执行"
    identifiers = {
        token
        for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", body)
        if token
        not in {
            "def", "return", "import", "from", "const", "let", "await", "async",
            "function", "class", "print", "true", "false", "None", "null", "public",
            "static", "void", "new", "if", "else", "for", "while", "try", "except",
        }
    }
    if not identifiers:
        return "unverified", [], "示例仅包含通用语句，无法确认项目 API 真实性"
    matched: list[str] = []
    for evidence_id, _, haystack in corpus.haystacks:
        lower = haystack.lower()
        hits = sum(1 for token in identifiers if token.lower() in lower)
        if hits >= 1:
            matched.append(evidence_id)
    if matched:
        return "verified", matched, f"示例中的关键标识符在证据 {', '.join(matched)} 中找到"
    return "unsupported", [], "API 示例中的关键标识符在素材证据中不存在，疑似编造"


def _extract_time_promises(content: str) -> list[dict[str, Any]]:
    promises: list[dict[str, Any]] = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        if line.lstrip().startswith(("```", "|", ":::")):
            continue
        for pattern in (_TIME_PROMISE_RE, _TIME_CLAIM_RE):
            for match in pattern.finditer(line):
                promises.append(
                    {
                        "text": match.group(0).strip(),
                        "line": line_no,
                        "sentence": line.strip(),
                    }
                )
    return promises


def _clean_ui_path(value: str) -> str:
    segments = [
        segment.strip()
        for segment in re.split(r"\s*(?:→|->|>|»|/)\s*", value or "")
        if segment.strip()
    ]
    cleaned: list[str] = []
    for segment in segments:
        # 去掉菜单路径后紧跟的标点/中文动作描述（如 “Plugins，然后启用” → “Plugins”）
        segment = re.split(r"[，,。；;]", segment)[0]
        segment = re.split(r"\s+(?=[\u4e00-\u9fff])", segment)[0].strip(" ：:，,。；;")
        if segment:
            cleaned.append(segment)
    return " → ".join(cleaned)


def _extract_ui_paths(content: str) -> list[dict[str, Any]]:
    paths: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    all_aliases = {alias.lower() for aliases in _UI_ALIASES.values() for alias in aliases}
    for line_no, line in enumerate(content.splitlines(), start=1):
        if line.lstrip().startswith(("```", "|", ":::")):
            continue
        for pattern in (_UI_PATH_RE, _UI_DIRECT_PATH_RE):
            for match in pattern.finditer(line):
                value = match.group(1) if match.lastindex else match.group(0)
                value = _clean_ui_path(value.strip(" ：:，,。；;"))
                if not value or len(value) < 3:
                    continue
                # 至少包含一个已知菜单词，避免把普通斜杠表达当作 UI 路径
                if not any(alias in value.lower() for alias in all_aliases):
                    continue
                key = (re.sub(r"\s+", "", value.lower()), line_no)
                if key in seen:
                    continue
                seen.add(key)
                paths.append({"path": value, "line": line_no, "sentence": line.strip()})
    return paths


def _extract_download_links(content: str) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    in_references = False
    for line_no, line in enumerate(content.splitlines(), start=1):
        heading = re.match(r"^##\s+(.+)$", line.strip())
        if heading:
            in_references = "参考来源" in heading.group(1)
        if in_references:
            continue
        context = line.strip()
        is_download = bool(
            re.search(r"下载|download|安装包|release|官网|获取|地址|链接", context, re.IGNORECASE)
        )
        if not is_download:
            continue
        matched_urls: set[str] = set()
        for match in _URL_RE.finditer(line):
            url = match.group(0).strip().rstrip("，。；;,.!?！？")
            if url not in matched_urls:
                matched_urls.add(url)
                links.append({"url": url, "line": line_no, "sentence": context})
        if not matched_urls:
            for match in _MALFORMED_URL_RE.finditer(line):
                links.append({"url": match.group(0), "line": line_no, "sentence": context})
    return links


def _extract_missing_promises(
    content: str,
    existing_commands: list[dict[str, Any]],
    existing_links: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    promises: list[dict[str, Any]] = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        if line.lstrip().startswith(("```", "|", ":::", "#")):
            continue
        if not _PROMISE_RE.search(line):
            continue
        has_command = any(abs(item["line"] - line_no) <= 2 for item in existing_commands)
        has_link = any(abs(item["line"] - line_no) <= 2 for item in existing_links)
        # 该行自身有内联命令或 URL 也算已兑现
        line_has_inline = bool(_INLINE_CODE_RE.search(line) or _URL_RE.search(line))
        if has_command or has_link or line_has_inline:
            continue
        promises.append({"line": line_no, "sentence": line.strip()})
    return promises


def verify_actionability(
    content: str,
    store: EvidenceStore | None,
    *,
    article_type: str = "project_recommendation",
    brief: Any | None = None,
) -> ActionabilityReport:
    """检查正文操作内容；没有主动承诺操作内容的文章不会误报。"""
    text = content or ""
    strategy = _strategy_for(article_type)
    corpus = _EvidenceCorpus(store or EvidenceStore(items=[]))
    items: list[ActionItem] = []
    issues: list[QualityIssue] = []
    seq = 0

    def add_item(**kwargs: Any) -> ActionItem:
        nonlocal seq
        seq += 1
        item = ActionItem(action_id=f"act-{seq:03d}", **kwargs)
        items.append(item)
        return item

    extracted_commands = _extract_commands(text)
    command_items: list[ActionItem] = []
    for raw in extracted_commands:
        command = raw["command"]
        if raw.get("api_body"):
            status, evidence_ids, note = _verify_api_example(raw["api_body"], corpus)
            item = add_item(
                action_type="api_example",
                description=f"API 调用示例（{raw.get('language') or 'code'}）",
                command="",
                url="",
                source_evidence_ids=evidence_ids,
                prerequisite="",
                expected_result="",
                verification_status=status,
                verification_note=note,
                location=_line_location(raw["line"]),
            )
            if status == "unsupported":
                issues.append(
                    _issue(
                        "actionability_unsupported_api_example",
                        "正文提供了无法在素材中核验的 API 调用示例，可能是编造的接口或参数",
                        location=item.location,
                        suggestion="删除该 API 示例，或改为证据中真实存在的接口/官方文档链接",
                        excerpt=raw["api_body"][:180],
                    )
                )
            elif status == "invalid":
                issues.append(
                    _issue(
                        "actionability_invalid_api_example",
                        "API 示例包含占位符，读者无法直接执行",
                        location=item.location,
                        suggestion="替换为素材中的真实调用示例，或明确标注为示意伪代码而非可执行代码",
                        excerpt=raw["api_body"][:180],
                    )
                )
            continue
        status, evidence_ids, note = _verify_command(command, corpus)
        action_type = _command_type(command)
        item = add_item(
            action_type=action_type,
            description=f"执行命令：{command}",
            command=command,
            url="",
            source_evidence_ids=evidence_ids,
            prerequisite="",
            expected_result="",
            verification_status=status,
            verification_note=note,
            location=_line_location(raw["line"]),
        )
        command_items.append(item)
        if status == "unsupported":
            issues.append(
                _issue(
                    "actionability_unsupported_command",
                    f"命令「{command[:80]}」没有素材证据支持，不能写成可执行步骤",
                    location=item.location,
                    suggestion=(
                        "删除具体命令并改为官方安装/使用说明链接，或只保留素材中真实提供的命令；"
                        "不得自行编造 CLI 命令"
                    ),
                    excerpt=command[:180],
                )
            )
        elif status == "invalid":
            issues.append(
                _issue(
                    "actionability_invalid_command",
                    f"命令「{command[:80]}」包含占位符或不可执行内容",
                    location=item.location,
                    suggestion="替换为素材中的真实命令，或删除具体命令改为官方说明链接",
                    excerpt=command[:180],
                )
            )

    # 下载链接
    extracted_links = _extract_download_links(text)
    link_items: list[ActionItem] = []
    for raw in extracted_links:
        url = raw["url"]
        valid = _valid_url(url)
        evidence_ids = corpus.match_url(url) if valid else []
        if not valid:
            status = "invalid"
            note = "URL 格式无效或为占位符，读者无法打开"
        elif evidence_ids:
            status = "verified"
            note = f"链接在证据 {', '.join(evidence_ids)} 中得到支持"
        else:
            status = "unsupported"
            note = "素材证据中没有提供该下载链接，可能编造或无来源"
        item = add_item(
            action_type="download_link",
            description="下载/安装链接",
            command="",
            url=url,
            source_evidence_ids=evidence_ids,
            prerequisite="",
            expected_result="",
            verification_status=status,
            verification_note=note,
            location=_line_location(raw["line"]),
        )
        link_items.append(item)
        if status == "invalid":
            issues.append(
                _issue(
                    "actionability_invalid_url",
                    f"下载链接无效或为占位符：{url}",
                    location=item.location,
                    suggestion="删除无效链接，改为证据中的真实官方链接",
                    excerpt=raw["sentence"][:180],
                    severity="blocker",
                    category="factual",
                )
            )
        elif status == "unsupported":
            issues.append(
                _issue(
                    "actionability_unsupported_download_link",
                    f"下载链接没有来源支持：{url}",
                    location=item.location,
                    suggestion="删除无来源下载链接，或替换为证据中真实存在的官方下载地址",
                    excerpt=raw["sentence"][:180],
                )
            )

    # UI 操作路径
    for raw in _extract_ui_paths(text):
        path = raw["path"]
        evidence_ids = corpus.match_ui_path(path)
        status = "verified" if evidence_ids else "unsupported"
        note = (
            f"UI 路径在证据 {', '.join(evidence_ids)} 中找到对应菜单"
            if evidence_ids
            else "素材中没有该功能入口/菜单说明，不能写成官方操作路径"
        )
        item = add_item(
            action_type="ui_path",
            description=f"UI 操作路径：{path}",
            command="",
            url="",
            source_evidence_ids=evidence_ids,
            prerequisite="",
            expected_result="",
            verification_status=status,
            verification_note=note,
            location=_line_location(raw["line"]),
        )
        if status == "unsupported":
            issues.append(
                _issue(
                    "actionability_unsupported_ui_path",
                    f"UI 操作路径「{path[:90]}」没有官方文档/素材证据支持，疑似描述不存在的功能入口",
                    location=item.location,
                    suggestion="删除具体路径并改为官方文档说明，或补充真实可核验的 UI 路径",
                    excerpt=raw["sentence"][:180],
                )
            )

    # 安装/运行等承诺但缺少实际操作
    for raw in _extract_missing_promises(text, extracted_commands, extracted_links):
        sentence = raw["sentence"]
        is_install = bool(re.search(r"安装|Homebrew|brew", sentence, re.IGNORECASE))
        recovered: list[str] = []
        if is_install:
            recovered = re.findall(r"brew\s+install[^\n`]*", corpus.full_text)
        suggestion = (
            "补充素材中真实的安装/运行命令或官方链接；素材没有提供命令时不要编造具体命令"
        )
        if recovered:
            suggestion = f"补充素材中真实提供的最小命令：`{recovered[0].strip()}`"
        item = add_item(
            action_type="install_command" if is_install else "start_command",
            description=f"文章承诺了操作方式但没有给出可执行内容：{sentence[:120]}",
            command="",
            url="",
            source_evidence_ids=[],
            prerequisite="",
            expected_result="",
            verification_status="missing",
            verification_note="正文只有操作方式/承诺，没有给出命令、代码或链接",
            location=_line_location(raw["line"]),
        )
        issues.append(
            _issue(
                "actionability_missing_command",
                f"文章声称提供操作方式但没有给出可执行命令/链接：{sentence[:120]}",
                location=item.location,
                suggestion=suggestion,
                excerpt=sentence[:180],
            )
        )

    # 时间承诺
    for raw in _extract_time_promises(text):
        promise_text = raw["text"]
        numbers = re.findall(r"\d+(?:\.\d+)?", promise_text)
        evidence_ids: list[str] = []
        if numbers and all(number in corpus.full_text for number in numbers):
            evidence_ids = corpus.match_tokens(promise_text, min_tokens=1)
        if evidence_ids and re.search(r"(分钟|小时|天|周)", promise_text) and any(
            number in corpus.full_text for number in numbers
        ):
            status = "verified"
            note = f"时间承诺在证据 {', '.join(evidence_ids)} 中有对应数据"
        else:
            status = "unverified"
            note = "素材证据中没有提供该时间承诺的依据"
        item = add_item(
            action_type="time_promise",
            description=f"时间承诺：{promise_text}",
            command="",
            url="",
            source_evidence_ids=evidence_ids,
            prerequisite="",
            expected_result="",
            verification_status=status,
            verification_note=note,
            location=_line_location(raw["line"]),
        )
        if status != "verified":
            suggestion = "删除无法核验的时间承诺，改为可验证的步骤、条件与预期结果"
            if not command_items:
                suggestion += "；文章还没有可执行步骤，需补充真实来源支持的命令/代码或删除上手承诺"
            issues.append(
                _issue(
                    "actionability_unverified_time_promise",
                    f"时间承诺没有验证依据：{promise_text}",
                    location=item.location,
                    suggestion=suggestion,
                    excerpt=raw["sentence"][:180],
                )
            )

    # 预期结果（只检查带具体输出/数字/符号的承诺）
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith(("```", "|", ":::")):
            continue
        if not re.search(r"(预期结果|应该看到|会看到|输出为|返回为|结果应为|成功后)", line):
            continue
        has_specific = bool(
            re.search(r"\d|`[^`]+`|[A-Za-z][A-Za-z0-9_.\-]{2,}", line)
        )
        if not has_specific:
            continue
        tokens = re.findall(r"\d+(?:\.\d+)?|`([^`]+)`|[A-Za-z][A-Za-z0-9_.\-]{2,}", line)
        flat = [token if isinstance(token, str) else "" for token in tokens]
        evidence_ids = [
            evidence_id
            for evidence_id, _, haystack in corpus.haystacks
            if any((token and token in haystack) for token in flat if token)
        ]
        if evidence_ids:
            status = "verified"
            note = f"预期输出在证据 {', '.join(evidence_ids)} 中找到"
        else:
            status = "unsupported"
            note = "预期结果中的具体输出/标识符在素材证据中不存在"
        item = add_item(
            action_type="expected_result",
            description=f"运行结果承诺：{line.strip()[:120]}",
            command="",
            url="",
            source_evidence_ids=evidence_ids,
            prerequisite="",
            expected_result=line.strip()[:200],
            verification_status=status,
            verification_note=note,
            location=_line_location(line_no),
        )
        if status == "unsupported":
            issues.append(
                _issue(
                    "actionability_unsupported_expected_result",
                    "正文承诺了具体运行结果，但素材中没有对应输出/标识符支持",
                    location=item.location,
                    suggestion="删除无依据的具体输出，或改为证据中真实的预期结果说明",
                    excerpt=line.strip()[:180],
                )
            )

    # 前置条件与预期结果信息可挂到已有操作项
    prerequisites = [
        match.group(0)[:160]
        for match in _PREREQ_RE.finditer(text)
    ]
    expected_hits = [
        match.group(0)[:160]
        for match in _EXPECTED_RE.finditer(text)
    ]
    for item in items:
        if not item.prerequisite:
            item = item.model_copy(update={"prerequisite": prerequisites[0] if prerequisites else ""})
        if not item.expected_result:
            item = item.model_copy(update={"expected_result": expected_hits[0] if expected_hits else ""})
        # 更新 items 中同一 action_id 的条目
        for index, existing in enumerate(items):
            if existing.action_id == item.action_id:
                items[index] = item
                break

    # 文章类型策略
    promised = bool(
        re.search(
            r"(安装|上手|步骤|命令|运行|使用方式|配置|下载|体验|CLI|API|试一下|快速开始|部署)",
            text,
            re.IGNORECASE,
        )
    )
    verified_count = len([item for item in items if item.verification_status == "verified"])
    unsupported_items = [
        item
        for item in items
        if item.verification_status in {"unsupported", "invalid", "missing", "unverified"}
    ]
    if article_type == "technical_tutorial":
        if strategy["requires_commands"] and not command_items:
            if not any(item.action_type == "api_example" for item in items):
                issues.append(
                    _issue(
                        "actionability_tutorial_missing_commands",
                        "技术教程没有提供可执行的命令、代码或 API 示例",
                        location="全文",
                        suggestion="补充素材中真实支持的命令/代码/配置步骤；素材未提供时不要编造",
                        excerpt=text[:180],
                    )
                )
        if strategy["requires_prerequisites"] and not _PREREQ_RE.search(text):
            issues.append(
                _issue(
                    "actionability_missing_prerequisites",
                    "技术教程缺少前置条件/环境要求",
                    location="全文",
                    suggestion="补充所需环境、版本、依赖和开始前准备；只写素材支持的要求",
                    excerpt=text[:180],
                )
            )
        if strategy["requires_expected_result"] and not _EXPECTED_RE.search(text):
            issues.append(
                _issue(
                    "actionability_missing_expected_result",
                    "技术教程缺少预期结果或验证方式",
                    location="全文",
                    suggestion="为关键步骤补充预期输出或验证命令，让读者知道是否成功",
                    excerpt=text[:180],
                )
            )
    elif article_type == "project_recommendation":
        has_textual_try_path = bool(
            re.search(
                r"(?:先|第一步).{0,120}(?:再|然后|最后).{0,160}"
                r"(?:验证|确认|判断|对比|测试|检查)",
                text,
                re.S,
            )
            and re.search(r"环境|准备|依赖|版本|目标读者|目标用户|适合|适用", text)
        )
        if promised and not (command_items or link_items or items) and not has_textual_try_path:
            issues.append(
                _issue(
                    "actionability_missing_try_path",
                    "项目推荐承诺了上手/安装/体验内容，但没有给出清楚的尝试路径",
                    location="全文",
                    suggestion=(
                        "提供素材支持的最小尝试路径（命令、官方链接或清楚的前置条件+步骤+验证方式）；"
                        "素材没有命令时不要编造"
                    ),
                    excerpt=text[:180],
                )
            )
    # deep_analysis 不强制安装步骤，只核验实际出现的操作内容

    # 把“官方操作说明”但没有来源支持的问题写成明确问题
    if _OFFICIAL_CLAIM_RE.search(text) and unsupported_items and not issues:
        first = unsupported_items[0]
        issues.append(
            _issue(
                "actionability_official_instruction_unverified",
                "文章把操作步骤写成官方操作说明，但素材证据无法支持该步骤",
                location=first.location or "正文",
                suggestion="补充官方文档证据，或删除“官方步骤/官方说明”表述并降级为待核验信息",
                excerpt=(first.command or first.description or "")[:180],
            )
        )

    # 补全 ActionItem 的来源证据（对于缺失项尽量从原文/证据中回填）
    if not corpus.items:
        # 没有证据时，声称命令/链接也不能算已验证；上面已生成 unsupported，保留即可
        pass

    issues = _dedupe_issues(issues)
    passed = not issues
    summary_parts = [
        f"{len(items)} 项操作内容（已验证 {verified_count}，未核验 {len(unsupported_items)}）",
        f"{len(issues)} 个操作内容问题" if issues else "未发现操作内容问题",
        f"策略：{strategy['label']} — {strategy['prompt']}",
    ]
    return ActionabilityReport(
        items=items,
        issues=issues,
        passed=passed,
        checked_count=len(items),
        verified_count=verified_count,
        unsupported_count=len(unsupported_items),
        article_type=article_type,
        strategy=strategy["prompt"],
        summary="；".join(summary_parts),
    )


def _dedupe_issues(issues: list[QualityIssue]) -> list[QualityIssue]:
    result: list[QualityIssue] = []
    seen: set[tuple[str, str, str]] = set()
    for item in issues:
        key = (item.code, item.location, item.excerpt)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def is_action_issue(issue: QualityIssue) -> bool:
    return issue.code.startswith("actionability_") or issue.dimension == "practical_completeness"
