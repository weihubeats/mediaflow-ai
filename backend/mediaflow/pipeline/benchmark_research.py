"""Benchmark 与架构证据研究（确定性，无模型调用、无网络）。

定位：这是现有 GitHub 源码研究 / fact_extraction / 写作链路的「增强器」，不是新 Pipeline。
- 从 README / perf 文档原文解析 Benchmark 指标定义，构造 FactEvidence 兼容的事实；
- 复用 FactEvidence 作为唯一事实结构：只在原结构上挂一个可选 `benchmark` 字典，
  用户建议的证据字段中「与 FactEvidence 重复的字段」由 `benchmark_evidence_view()` 直接
  从现有字段映射，绝不新建并行的证据表/类；
- 检测正文把不同指标等同/互换、把 README 自述或 Cargo manifest 当成实现证据等错误；
- 提供可复用 Prompt 片段，注入写作与审查阶段，统一「官方声明/源码确认/Benchmark 测得/
  技术推断/作者判断」五层表述。

固定回归样例：OpenIDEA commit 035c49b32905316ccde82b4c33d57bb8d2df4060 的 README.md 与
perf/compare/README.md。指标口径严格按 perf/compare/README.md 原文，不臆造。
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# 一、Benchmark 指标规范（口径来自 OpenIDEA perf/compare/README.md 原文）
# ---------------------------------------------------------------------------

# 用户建议的 13 个技术证据字段。其中 evidence_* / verified_status 属于 FactEvidence
# 已有字段，统一由 benchmark_evidence_view() 映射，不在 benchmark 字典里重复存储。
BENCHMARK_EVIDENCE_FIELDS: tuple[str, ...] = (
    "metric_name",
    "metric_definition",
    "measurement_method",
    "measurement_scope",
    "test_environment",
    "test_conditions",
    "evidence_url",
    "evidence_file_path",
    "evidence_commit_sha",
    "evidence_line_start",
    "evidence_line_end",
    "limitations",
    "verified_status",
)

# 每条规范：定义 / 起止条件 / 测量方法 / 统计范围 / 环境 / 条件 / 限制。
# 关键：ready_s 是「窗口 + 必要标记 + 进程树 CPU 静默阈值」的组合判据，
# 绝不是「所有工作完成」；不同对象用各自 ready_after 标记，口径不同。
BENCHMARK_METRIC_SPECS: dict[str, dict[str, str]] = {
    "window_s": {
        "metric_definition": "第一个标题匹配 window_title（项目名）的窗口可见的时间",
        "measurement_start": "从启动应用开始计时",
        "measurement_end": "到首个标题匹配项目名的窗口可见为止",
        "measurement_method": "按平台窗口枚举（Windows user32 / macOS Quartz / Linux wmctrl）检测标题匹配",
        "measurement_scope": "单个应用窗口，不含子进程窗口",
        "test_environment": "同一台机器、同一电源计划并接电；仅 Release 构建",
        "test_conditions": "应用交错运行并轮换顺序；--warmup 预热轮不计入聚合",
        "limitations": "Linux 缺少 wmctrl 时跳过 window_s，就绪改从启动计时；macOS 读标题需要屏幕录制权限",
        "confusable_with": "ready_s, exit_s",
    },
    "ready_s": {
        "metric_definition": (
            "在窗口出现且必要标记（ready_after）满足后，"
            "进程树 CPU 低于 quiet-cores 阈值并持续 quiet-secs 的时间点"
        ),
        "measurement_start": "从启动应用开始计时",
        "measurement_end": "到窗口可见 + 必要标记满足 + 进程树 CPU 静默阈值持续 quiet-secs 为止",
        "measurement_method": "轮询窗口可见性、日志标记与进程树 CPU，三者同时满足才判定 Ready",
        "measurement_scope": "该次启动关联的整个进程树（含 WebView2/WebKit、jdtls、language server、JVM）",
        "test_environment": "同一台机器、同一电源计划并接电；仅 Release 构建",
        "test_conditions": "ready_after 标记必需；可选标记未观测到不构成失败；交错运行轮换顺序",
        "limitations": (
            "Ready 是 CPU 静默 + 各自标记的判据，不等于索引/分析/插件初始化全部完成；"
            "OpenIDEA 用 indexed、IDEA 用 exit dumb mode 作标记，不同对象口径不同，"
            "达到 Ready 时不能认为双方完成了相同工作；Linux 无 wmctrl 时从启动计时"
        ),
        "confusable_with": "window_s, total_cpu_s, exit_s",
    },
    "total_cpu_s": {
        "metric_definition": "直到 Ready 为止累计消耗的 CPU 时间",
        "measurement_start": "从启动应用开始累计",
        "measurement_end": "到 Ready 判定为止停止累计",
        "measurement_method": "对就绪前的进程树 CPU 时间求和，非墙钟时间",
        "measurement_scope": "该次启动关联的整个进程树",
        "test_environment": "同一台机器、同一电源计划并接电；仅 Release 构建",
        "test_conditions": "依赖 Ready 判据；交错运行轮换顺序；--warmup 不计入聚合",
        "limitations": (
            "CPU 时间不是墙钟经过时间；由于各对象 Ready 口径不同（各自 ready_after 标记），"
            "total_cpu_s 不能解释成双方完成了相同工作/同样工作或已完成全部索引"
        ),
        "confusable_with": "ready_s, exit_s, wall clock",
    },
    "uss_mb": {
        "metric_definition": "该次启动产生的所有相关进程的 USS（Unique Set Size）之和",
        "measurement_start": "统计启动关联的全部进程",
        "measurement_end": "统计到进程退出前的内存快照",
        "measurement_method": "对应用启动的所有进程 USS 求和（含 WebView2/WebKit、jdtls、language server、JVM）",
        "measurement_scope": "所有相关进程之和，不是单一进程或主进程",
        "test_environment": "同一台机器、同一电源计划并接电；仅 Release 构建",
        "test_conditions": "交错运行轮换顺序；非 Linux 的 PSS 记为不支持而非缺失",
        "limitations": "是全部相关进程 USS 总和，不是单进程内存；不能线性乘以多开项目数或外推到低配设备",
        "confusable_with": "rss_mb, pss_mb, peak_rss_mb",
    },
    "idle_cpu_pct": {
        "metric_definition": "Ready 之后进入空闲阶段（--idle-secs）期间的 CPU 使用",
        "measurement_start": "从 Ready 之后进入空闲开始",
        "measurement_end": "到空闲阶段持续 --idle-secs 结束",
        "measurement_method": "统计空闲窗口内的 CPU 使用百分比",
        "measurement_scope": "该次启动关联的整个进程树在空闲窗口内的 CPU",
        "test_environment": "同一台机器、同一电源计划并接电；仅 Release 构建",
        "test_conditions": "空闲阶段固定 --idle-secs；交错运行轮换顺序",
        "limitations": "只覆盖空闲阶段，不是启动阶段或索引阶段 CPU；Typometer 类型的输入延迟未覆盖",
        "confusable_with": "total_cpu_s",
    },
    "exit_s": {
        "metric_definition": "直到该次启动的所有相关进程全部退出的时间",
        "measurement_start": "从发出关闭命令开始计时",
        "measurement_end": "到所有相关进程全部退出为止",
        "measurement_method": "WM_CLOSE/退出命令后轮询进程树直至全部退出；关闭超时与强制清理单独计时",
        "measurement_scope": "该次启动关联的整个进程树（含孤儿子进程）",
        "test_environment": "同一台机器、同一电源计划并接电；仅 Release 构建",
        "test_conditions": "--close-timeout 约束退出命令与优雅等待；每次强制清理最多额外两秒回收进程",
        "limitations": "是退出阶段耗时，不是窗口可见时间或启动时间；只终止启动归属的进程，预存实例拒绝启动不终止",
        "confusable_with": "window_s, ready_s",
    },
}

# 固定样例 commit（测试与证据引用都固定到该版本）
OPENIDEA_COMMIT_SHA = "035c49b32905316ccde82b4c33d57bb8d2df4060"
OPENIDEA_REPO_URL = "https://github.com/l0ng-ai/openidea"
OPENIDEA_BENCHMARK_README_PATH = "perf/compare/README.md"

# 测试次数与统计方式（perf/compare/README.md 原文：交错运行 + 轮换顺序 + warmup 不计入聚合，
# 表格给中位数（min–max）与 valid/attempted 计数，仅完全有效的试验进入聚合）。
BENCHMARK_STATISTICS_METHOD = (
    "应用交错运行并轮换顺序，--warmup 预热轮不计入聚合；"
    "每固定指标给中位数（min–max）与 valid/attempted 计数，仅完全有效的试验进入聚合；"
    "失败试验保留部分测量与原因；空或不完整套件不算成功。"
)

_TABLE_ROW_RE = re.compile(r"^\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*$")
_METRIC_TOKEN_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")

# 架构证据分层：README 自述 / Cargo manifest 声明 / 源码实现。
ARCHITECTURE_EVIDENCE_TIERS: tuple[str, ...] = ("readme_claim", "manifest_declaration", "source_implementation")

# 写作五层表述，作为单一事实来源供 Prompt 片段使用。
EVIDENCE_TIERS: tuple[tuple[str, str], ...] = (
    ("官方声明/项目自述", "README、perf/compare/README.md、Cargo.toml、作者说法：写「按项目文档/项目自述」"),
    ("源码已经确认", "有真实源码路径 + 行号 + 逐字摘录：可写「源码中…」，标明文件位置"),
    ("Benchmark 已测得", "有指标定义 + 测试环境 + 测试条件 + 统计方式：写清口径，不能只给数字"),
    ("技术推断", "基于证据的推断：写「从现有实现来看/可能意味着/仍待验证」"),
    ("作者判断", "个人观点：写「我的判断是」或放 :::opinion，不得包装成事实"),
)

# 指标互换/等同错误（每组内 marker 全部命中才触发）。
_METRIC_CONFUSION_PATTERNS: tuple[dict[str, Any], ...] = (
    {
        "rule": "ready_s_equals_all_work",
        "metric_name": "ready_s",
        "message": "ready_s 是窗口 + 必要标记 + 进程树 CPU 静默阈值判据，不等于索引/分析/插件初始化全部完成",
        "groups": (
            ("ready_s", "CPU Ready", "cpu ready", "就绪时间", "ready 时间"),
            ("代表", "意味着", "等于", "说明", "就是", "即", "表明"),
            ("所有工作", "全部完成", "全部工作", "索引完成", "分析完成", "插件初始化", "都完成"),
        ),
    },
    {
        "rule": "total_cpu_equals_same_work",
        "metric_name": "total_cpu_s",
        "message": "total_cpu_s 是直到 Ready 的 CPU 时间；各对象 Ready 口径不同，不能说成双方完成同样工作",
        "groups": (
            ("total_cpu_s", "CPU 时间", "cpu time"),
            ("代表", "意味着", "等于", "说明", "表明"),
            ("同样的工作", "相同的工作", "完成相同", "工作量相同", "都完成", "同样多"),
        ),
    },
    {
        "rule": "window_s_equals_ready",
        "metric_name": "window_s",
        "message": "window_s 只是窗口首次可见时间，不等于 Ready/索引完成/所有进程退出",
        "groups": (
            ("window_s", "窗口首次可见", "窗口可见时间"),
            ("代表", "等于", "意味着", "就是", "即", "说明", "表示", "表明"),
            ("ready", "就绪", "索引完成", "完成索引", "所有进程", "全部完成", "初始化完成"),
        ),
    },
    {
        "rule": "idle_cpu_pct_as_startup",
        "metric_name": "idle_cpu_pct",
        "message": "idle_cpu_pct 只统计 Ready 后的空闲阶段，不是启动/索引阶段 CPU",
        "groups": (
            ("idle_cpu_pct", "空闲 CPU", "空闲阶段 CPU", "空闲时 CPU"),
            ("是", "代表", "等于", "指", "即"),
            ("启动阶段", "启动 CPU", "冷启动", "索引阶段", "初始化阶段"),
        ),
    },
    {
        "rule": "exit_s_as_window_visible",
        "metric_name": "exit_s",
        "message": "exit_s 是直到所有相关进程退出的时间，不是窗口可见或启动时间",
        "groups": (
            ("exit_s", "退出时间"),
            ("是", "代表", "等于", "即", "就是"),
            ("窗口可见", "窗口首次可见", "window_s", "启动时间", "就绪时间"),
        ),
    },
    {
        "rule": "uss_mb_single_process",
        "metric_name": "uss_mb",
        "message": "uss_mb 是所有相关进程 USS 之和，不是单一进程或主进程内存",
        "groups": (
            ("uss_mb", "USS"),
            ("是", "代表", "等于", "只统计", "仅统计"),
            ("单个进程", "单进程", "主进程", "一个进程"),
        ),
    },
    {
        "rule": "total_cpu_as_wallclock",
        "metric_name": "total_cpu_s",
        "message": "total_cpu_s 是 CPU 时间累计，不是墙钟经过时间",
        "groups": (
            ("total_cpu_s", "CPU 时间", "cpu time"),
            ("是", "等于", "即", "代表"),
            ("墙钟", "wall clock", "wallclock", "实际经过时间", "真实耗时"),
        ),
    },
)

# 架构过度推断：Cargo manifest / 文件名 / Topics 被当成实现证据。
_ARCHITECTURE_OVERREACH_PATTERNS: tuple[dict[str, Any], ...] = (
    {
        "rule": "cargo_manifest_as_implementation",
        "message": "Cargo.toml 只说明包描述、依赖与模块边界，crate 名称不能证明具体功能实现",
        "groups": (("Cargo.toml", "Cargo.toml 中", "manifest", "依赖声明"),
                   ("实现", "证明", "采用", "使用", "说明项目")),
    },
    {
        "rule": "crate_name_as_function",
        "message": "不能根据 crate 名称猜测具体功能，需要继续读取源码实现",
        "groups": (("crate", "ide-analysis", "ide-core", "ide-build", "ide-agent"),
                   ("负责", "实现", "意味着", "证明", "提供")),
    },
    {
        "rule": "readme_as_independently_verified",
        "message": "README 是项目自述，不能直接写成已独立验证的事实",
        "groups": (("README", "项目自述", "官方文档"),
                   ("已验证", "实际验证", "经过验证", "实测确认", "证明", "事实是", "确实")),
    },
)

# hedge / 否定：命中即视为有边界的分析，放行（与 technical_fact_rules 同口径，独立定义避免耦合）。
_HEDGE_MARKERS = (
    "可能", "推测", "推断", "如果", "若", "按设计", "设计上", "理论上", "预计", "未必",
    "尚", "未核实", "待验证", "待核实", "不足以确认", "尚不能确定", "从现有", "据称",
    "据项目", "作者认为", "不一定", "不代表", "不等于", "不能把", "不能将", "不应",
    "不可", "并非", "不是", "无法确认", "无法据此", "不能据此", "并不能", "尚未",
    "未验证", "不能证明", "区分", "没有证据", "缺少", "仍需", "仍待", "有待", "取决于",
    "通常", "一般来说", "只能说明", "仅能说明",
)


def _compact(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _has_any(text: Any, markers: tuple[str, ...] | list[str]) -> bool:
    lowered = str(text or "").lower()
    compact = _compact(text)
    for marker in markers:
        value = str(marker).lower()
        if value in lowered or _compact(value) in compact:
            return True
    return False


# ---------------------------------------------------------------------------
# 二、从文档原文解析指标定义 → 构造 FactEvidence 兼容事实
# ---------------------------------------------------------------------------


def parse_benchmark_table(text: str) -> list[dict[str, Any]]:
    """解析 Markdown `| Metric | How |` 表格，逐行提取指标名与原文定义。

    只从左列反引号 token 识别指标名，右列整段作为定义（保留原文口径）；
    跳过表头与分隔行。行号按源文档 1-based 记录，便于证据定位。
    """
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, line in enumerate(str(text or "").splitlines(), start=1):
        match = _TABLE_ROW_RE.match(line)
        if not match:
            continue
        left, right = match.group(1).strip(), match.group(2).strip()
        if left.lower() in ("metric", "how") or not right or set(left) <= set("-: "):
            continue
        for token in _METRIC_TOKEN_RE.findall(left):
            if token in seen:
                continue
            seen.add(token)
            results.append({
                "metric_name": token,
                "definition": right,
                "excerpt": line.strip(),
                "line_start": line_no,
                "line_end": line_no,
                "location": f"第 {line_no} 行",
            })
    return results


def detect_benchmark_metrics(text: str) -> list[str]:
    """识别文本中出现的 Benchmark 指标名（按固定顺序返回，去重）。"""
    lowered = str(text or "").lower()
    return [name for name in BENCHMARK_METRIC_SPECS if name in lowered]


def build_benchmark_facts(
    text: str,
    *,
    source_url: str = "",
    file_path: str = "",
    commit_sha: str = "",
    source_id: str = "",
    source_title: str = "",
) -> list[dict[str, Any]]:
    """把 Benchmark 文档中的指标定义转成 FactEvidence 兼容事实。

    指标定义来自 README/文档自述，默认 evidence_type=DOCUMENTATION、
    verification_status=PARTIALLY_VERIFIED，避免把项目自述写成独立实测。
    新字段集中在可选 `benchmark` 字典；重复字段不落地，由 view 映射。
    """
    facts: list[dict[str, Any]] = []
    for index, item in enumerate(parse_benchmark_table(text), start=1):
        name = item["metric_name"]
        spec = BENCHMARK_METRIC_SPECS.get(name, {})
        definition = str(item["definition"]).strip()
        facts.append({
            "fact_id": f"benchmark-{index}",
            "fact_text": f"{name}：{definition}",
            "fact_type": "performance",
            "claim_type_hint": "SOURCE_CLAIM",
            "evidence_type": "DOCUMENTATION",
            "verification_status": "PARTIALLY_VERIFIED",
            "source_url": source_url,
            "source_file_path": file_path,
            "source_title": source_title or "Benchmark 文档",
            "source_id": source_id,
            "source_location": item["location"],
            "source_excerpt": item["excerpt"],
            "source_line_start": item["line_start"],
            "source_line_end": item["line_end"],
            "commit_sha": commit_sha,
            "fact_evidence_source": "benchmark_research",
            "research_origin": "benchmark_metric_definition",
            "benchmark": {
                "metric_name": name,
                "metric_definition": definition,
                "measurement_method": spec.get("measurement_method", ""),
                "measurement_scope": spec.get("measurement_scope", ""),
                "measurement_start": spec.get("measurement_start", ""),
                "measurement_end": spec.get("measurement_end", ""),
                "test_environment": spec.get("test_environment", ""),
                "test_conditions": spec.get("test_conditions", ""),
                "statistics_method": BENCHMARK_STATISTICS_METHOD,
                "limitations": spec.get("limitations", ""),
                "confusable_with": spec.get("confusable_with", ""),
            },
        })
    return facts


_BENCHMARK_PATH_MARKERS = ("perf", "bench", "benchmark", "compare")


def collect_benchmark_documents(analysis: dict[str, Any] | None) -> list[dict[str, str]]:
    """从 GitHub analysis 的采样文档中收集 Benchmark 文档（含指标表格的文件）。

    只取文档类文件（doc/readme），并要求内容里能解析出至少一个已知指标，
    避免把普通 README 的功能表格误当 Benchmark。返回 path/content 原样，供调用方定位。
    """
    analysis = analysis if isinstance(analysis, dict) else {}
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    collected: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in sampling.get("files") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        category = str(item.get("category") or "").lower()
        content = str(item.get("content") or item.get("excerpt") or "")
        if not path or path in seen or not content.strip():
            continue
        if category not in ("doc", "readme", "documentation", "benchmark"):
            continue
        marker_hit = any(marker in path.lower() for marker in _BENCHMARK_PATH_MARKERS)
        parsed = parse_benchmark_table(content)
        known = [row for row in parsed if row["metric_name"] in BENCHMARK_METRIC_SPECS]
        if not known and not marker_hit:
            continue
        if not known:
            continue
        seen.add(path)
        collected.append({"path": path, "content": content})
    return collected


def build_benchmark_facts_from_analysis(
    analysis: dict[str, Any] | None,
    *,
    source_url: str = "",
    source_id: str = "",
) -> list[dict[str, Any]]:
    """从 GitHub analysis 的 Benchmark 文档构造事实（复用 build_benchmark_facts）。

    commit_sha 与 repo URL 从 analysis 取；每条事实的 source_file_path 指向真实文档路径，
    保证证据可定位到固定版本的具体文件与行号。
    """
    analysis = analysis if isinstance(analysis, dict) else {}
    commit_sha = str(analysis.get("commit_sha") or "")
    repo_url = str(analysis.get("repo_url") or source_url or "").rstrip("/")
    facts: list[dict[str, Any]] = []
    for doc in collect_benchmark_documents(analysis):
        from urllib.parse import quote

        path = doc["path"]
        url = f"{repo_url}/blob/{commit_sha or analysis.get('branch') or 'HEAD'}/{quote(path)}" if repo_url else ""
        facts.extend(
            build_benchmark_facts(
                doc["content"],
                source_url=url,
                file_path=path,
                commit_sha=commit_sha,
                source_id=source_id,
                source_title=f"Benchmark 文档 · {path}",
            )
        )
    return facts


def benchmark_evidence_view(fact: dict[str, Any]) -> dict[str, Any]:
    """输出用户建议的 13 个技术证据字段。

    重复字段（evidence_url / evidence_file_path / evidence_commit_sha /
    evidence_line_start / evidence_line_end / verified_status）直接从 FactEvidence
    现有字段映射，保证只有一套事实数据。
    """
    fact = fact or {}
    metric = fact.get("benchmark") or {}
    return {
        "metric_name": metric.get("metric_name", ""),
        "metric_definition": metric.get("metric_definition", ""),
        "measurement_method": metric.get("measurement_method", ""),
        "measurement_scope": metric.get("measurement_scope", ""),
        "test_environment": metric.get("test_environment", ""),
        "test_conditions": metric.get("test_conditions", ""),
        "evidence_url": fact.get("source_url", ""),
        "evidence_file_path": fact.get("source_file_path", ""),
        "evidence_commit_sha": fact.get("commit_sha", ""),
        "evidence_line_start": fact.get("source_line_start"),
        "evidence_line_end": fact.get("source_line_end"),
        "limitations": metric.get("limitations", ""),
        "verified_status": fact.get("verification_status", "UNVERIFIED"),
    }


# ---------------------------------------------------------------------------
# 三、正文错误检测：指标混用 + 架构过度推断
# ---------------------------------------------------------------------------


def detect_metric_confusion(content: str) -> list[dict[str, Any]]:
    """检测正文把不同 Benchmark 指标等同/互换的错误，带句子定位。"""
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for position, sentence in enumerate(_SENTENCE_SPLIT_RE.split(str(content or ""))):
        text = sentence.strip().strip("#*- ").strip()
        if len(text) < 8 or _has_any(text, _HEDGE_MARKERS):
            continue
        for pattern in _METRIC_CONFUSION_PATTERNS:
            if all(_has_any(text, group) for group in pattern["groups"]):
                key = (pattern["rule"], _compact(text))
                if key in seen:
                    continue
                seen.add(key)
                issues.append({
                    "rule": pattern["rule"],
                    "code": pattern["rule"],
                    "metric_name": pattern["metric_name"],
                    "message": pattern["message"],
                    "excerpt": text[:240],
                    "position": position,
                    "source": "benchmark_research",
                })
    return issues


def detect_architecture_overreach(content: str) -> list[dict[str, Any]]:
    """检测把 README/Cargo manifest/ Topics 等当实现证据的过度推断。"""
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for position, sentence in enumerate(_SENTENCE_SPLIT_RE.split(str(content or ""))):
        text = sentence.strip().strip("#*- ").strip()
        if len(text) < 8 or _has_any(text, _HEDGE_MARKERS):
            continue
        for pattern in _ARCHITECTURE_OVERREACH_PATTERNS:
            if all(_has_any(text, group) for group in pattern["groups"]):
                key = (pattern["rule"], _compact(text))
                if key in seen:
                    continue
                seen.add(key)
                issues.append({
                    "rule": pattern["rule"],
                    "code": pattern["rule"],
                    "message": pattern["message"],
                    "excerpt": text[:240],
                    "position": position,
                    "source": "benchmark_research",
                })
    return issues


# ---------------------------------------------------------------------------
# 四、可复用 Prompt 片段（写作与审查共用，单一来源）
# ---------------------------------------------------------------------------


def render_benchmark_evidence_rules() -> str:
    """渲染注入写作/审查 Prompt 的规则片段（紧凑版）。

    架构边界（README/Cargo/Topics/Rust/WASM）已在 common_technical_rules 的 R1/R5/R6/R9/R10
    覆盖，这里只补其没有的「6 指标口径 + 五层表述」，避免重复撑大 Prompt。
    指标的详细定义/环境/限制由事实清单的 benchmark_metric 字段逐条注入。
    """
    return (
        "【Benchmark 与证据分层（所有文章类型共用，必须遵守）】\n"
        "写作必须让读者分清五层，不得互相包装：官方声明/项目自述（写「按项目文档称」）、"
        "源码已确认（写明路径+行号+摘录）、Benchmark 已测得（写清指标定义/环境/条件/统计方式）、"
        "技术推断（写「从现有实现来看/可能/仍待验证」）、作者判断（写「我的判断是」或 :::opinion）。\n"
        "Benchmark 指标口径不得互换/等同/简化：window_s=窗口首次可见；"
        "ready_s=窗口+必要标记+进程树 CPU 静默阈值，绝不等于所有工作完成；"
        "total_cpu_s=直到 Ready 的 CPU 时间而非墙钟时间，不同对象用各自 ready_after 标记，"
        "达到 Ready 时不能认为完成相同工作；uss_mb=所有相关进程 USS 之和；"
        "idle_cpu_pct=Ready 后空闲阶段 CPU；exit_s=所有相关进程全部退出。\n"
        "架构证据边界：README/Cargo.toml 只是自述或包描述/依赖/模块边界，"
        "crate 名与 Topics 不能证明具体功能或架构；不能因 Rust 推导所有性能差距都来自 Rust，"
        "不能因 WebAssembly 推导插件资源完整隔离；无证据直接写「目前无法确认」，不要强行补架构解释。"
    )
