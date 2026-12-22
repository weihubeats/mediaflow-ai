"""GitHub 预算化源码采样执行器。

对采样计划中的每个文件显式记账：
- original_size（目录树字节数）/ original_chars（读取到的字符数）
- allocated_budget（分配预算）
- fetched_chars（实际读取大小）
- kept_chars（最终保留大小）
- truncation_strategy（none / symbol_selection / head_truncate / skipped）
- failure_reason（budget_zero / file_too_large / fetch_failed / empty_content）

预算为 0 的文件不会发起读取、不会产生内容，也绝不会进入 Evidence 集合。
"""

from __future__ import annotations

import logging
from typing import Any

from mediaflow.materials.models import MaterialFile
from mediaflow.sources.github.analyzer import (
    FAIL_BUDGET_ZERO,
    FAIL_EMPTY_CONTENT,
    FAIL_FETCH_FAILED,
    FAIL_FILE_TOO_LARGE,
    STATUS_SAMPLED,
    STATUS_SKIPPED,
    STATUS_TRUNCATED,
    TRUNCATION_HEAD,
    TRUNCATION_NONE,
    TRUNCATION_SKIPPED,
    PlanItem,
    ProjectProfile,
    TreeFile,
)
from mediaflow.sources.github.symbol_slicing import slice_source

logger = logging.getLogger(__name__)


def make_readme_record(
    *,
    raw_text: str,
    kept_text: str,
    original_size: int,
    limits: dict[str, Any],
) -> MaterialFile:
    budget = int(limits["readme_max_chars"])
    truncated = len(raw_text) > len(kept_text) or len(kept_text) >= budget
    status = STATUS_TRUNCATED if truncated else STATUS_SAMPLED
    return MaterialFile(
        path="README.md",
        category="readme",
        role="doc",
        module=".",
        language="markdown",
        status=status,
        content=kept_text,
        original_size=original_size,
        original_chars=len(raw_text),
        allocated_budget=budget,
        fetched_chars=len(raw_text),
        kept_chars=len(kept_text),
        truncation_strategy=TRUNCATION_HEAD if truncated else TRUNCATION_NONE,
        failure_reason="",
        line_count=kept_text.count("\n") + 1 if kept_text else 0,
        metadata={"readme": True},
    )


def _skipped_record(
    item: PlanItem,
    *,
    reason: str,
    original_chars: int = 0,
    fetched_chars: int = 0,
) -> MaterialFile:
    return MaterialFile(
        path=item.path,
        category=item.category,
        role=item.role,
        module=item.module,
        language=item.language,
        status=STATUS_SKIPPED,
        content="",
        original_size=item.size,
        original_chars=original_chars,
        allocated_budget=item.allocated_budget,
        fetched_chars=fetched_chars,
        kept_chars=0,
        truncation_strategy=TRUNCATION_SKIPPED,
        failure_reason=reason,
        line_count=0,
        symbols=[],
        call_edges=[],
        metadata={"importance": item.importance, "reason": item.reason},
    )


async def sample_plan_files(
    client,  # noqa: ANN001 GitHubClient
    *,
    owner: str,
    repo: str,
    branch: str,
    plan: list[PlanItem],
    limits: dict[str, Any],
    warnings: list[str],
    progress=None,  # noqa: ANN001
) -> list[MaterialFile]:
    """按计划抓取文件内容并执行预算内符号选择。"""
    records: list[MaterialFile] = []
    fetch_cap_global = int(limits["source_fetch_max_chars"])
    total = len(plan)
    for index, item in enumerate(plan, start=1):
        if progress and (index % 4 == 0 or index == total):
            await progress(f"采样文件 {index}/{total}")
        if item.allocated_budget <= 0:
            records.append(_skipped_record(item, reason=FAIL_BUDGET_ZERO))
            continue
        if item.size > int(limits["max_file_size_bytes"]):
            records.append(_skipped_record(item, reason=FAIL_FILE_TOO_LARGE))
            continue
        budget = int(item.allocated_budget)
        fetch_limit = min(fetch_cap_global, max(3000, budget * 4))
        try:
            raw = await client.get_blob_content(
                owner, repo, branch, item.path, max_chars=fetch_limit
            )
        except Exception as exc:  # noqa: BLE001 单文件失败不阻断整体采样
            warnings.append(f"文件 {item.path} 读取失败: {exc}")
            records.append(_skipped_record(item, reason=FAIL_FETCH_FAILED))
            continue
        if not raw or not raw.strip():
            warnings.append(f"跳过空文件 {item.path}")
            records.append(_skipped_record(item, reason=FAIL_EMPTY_CONTENT))
            continue

        original_chars = len(raw)
        fetch_capped = original_chars >= fetch_limit
        if item.category in ("source", "test"):
            sliced = slice_source(raw, item.path, max_chars=budget, file_role=item.role)
            strategy = str(sliced.get("truncation_strategy") or TRUNCATION_NONE)
            content = str(sliced.get("text") or "")
            symbols = list(sliced.get("symbols") or [])
            call_edges = list(sliced.get("call_edges") or [])
            kept_chars = len(content)
            if strategy == TRUNCATION_NONE and not fetch_capped:
                status = STATUS_SAMPLED
            else:
                status = STATUS_TRUNCATED if kept_chars < original_chars or fetch_capped else STATUS_SAMPLED
            metadata = {
                "importance": item.importance,
                "reason": item.reason,
                "identified_symbols": int(sliced.get("identified_symbols") or 0),
                "selected_symbols": int(sliced.get("selected_symbols") or 0),
                "coverage": sliced.get("coverage", 0.0),
                "fetch_capped": fetch_capped,
            }
        else:
            truncated = original_chars > budget
            content = raw[:budget] if truncated else raw
            strategy = TRUNCATION_HEAD if truncated else TRUNCATION_NONE
            status = STATUS_TRUNCATED if truncated else STATUS_SAMPLED
            symbols = []
            call_edges = []
            kept_chars = len(content)
            metadata = {
                "importance": item.importance,
                "reason": item.reason,
                "fetch_capped": fetch_capped,
            }
        if not content.strip():
            warnings.append(f"文件 {item.path} 采样后为空，跳过")
            records.append(_skipped_record(item, reason=FAIL_EMPTY_CONTENT, fetched_chars=original_chars))
            continue
        records.append(
            MaterialFile(
                path=item.path,
                category=item.category,
                role=item.role,
                module=item.module,
                language=item.language,
                status=status,
                content=content,
                original_size=item.size,
                original_chars=original_chars,
                allocated_budget=budget,
                fetched_chars=original_chars,
                kept_chars=kept_chars,
                truncation_strategy=strategy,
                failure_reason="",
                line_count=raw.count("\n") + 1,
                symbols=symbols,
                call_edges=call_edges,
                metadata=metadata,
            )
        )
    return records


def append_too_large_records(
    records: list[MaterialFile],
    *,
    tree_files: list[TreeFile],
    limits: dict[str, Any],
    limit: int = 8,
) -> list[MaterialFile]:
    """把因超过大小上限被排除的大文件显式记录（预算 0，不进入证据）。"""
    out = list(records)
    existing = {r.path for r in out}
    count = 0
    for root in sorted(
        (f for f in tree_files if f.size > int(limits["max_file_size_bytes"])),
        key=lambda f: -f.size,
    ):
        if root.path in existing:
            continue
        out.append(
            MaterialFile(
                path=root.path,
                category=root.category,
                role=root.role,
                module=root.module,
                language=root.language,
                status=STATUS_SKIPPED,
                content="",
                original_size=root.size,
                original_chars=0,
                allocated_budget=0,
                fetched_chars=0,
                kept_chars=0,
                truncation_strategy=TRUNCATION_SKIPPED,
                failure_reason=FAIL_FILE_TOO_LARGE,
                line_count=0,
                metadata={"importance": root.importance, "reason": "too_large_excluded"},
            )
        )
        existing.add(root.path)
        count += 1
        if count >= limit:
            break
    return out


_GENERIC_CALLEES = {
    "run", "new", "main", "default", "get", "set", "from", "into", "build", "load",
    "save", "list", "read", "write", "len", "iter", "clone", "fmt", "display", "drop",
    "test", "init", "start", "stop", "open", "close", "call", "apply", "next", "collect",
    "push", "pop", "insert", "remove", "update", "create", "delete", "parse", "format",
    "send", "recv", "as_ref", "to_string", "to_owned", "unwrap", "expect", "print",
    "println", "debug", "info", "warn", "error", "ok", "err", "map", "filter", "find",
}


def cross_file_call_relationships(records: list[MaterialFile]) -> list[dict[str, Any]]:
    """从采样符号的调用名推断关键调用关系（只记录真实出现的符号名）。

    - 过滤通用方法名（run/new/get 等），避免把同名函数误连成调用链；
    - 优先同文件、同模块的候选目标，跨模块只保留少量高置信匹配。
    """
    index: dict[str, list[tuple[str, int, str]]] = {}
    for record in records:
        if not record.usable and record.category != "source":
            continue
        for symbol in record.symbols:
            name = str(symbol.get("name") or "")
            if not name or name.startswith("<"):
                continue
            index.setdefault(name, []).append(
                (record.path, int(symbol.get("line_start") or 1), str(symbol.get("kind") or "function"))
            )
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for record in records:
        for symbol in record.symbols:
            caller = str(symbol.get("name") or "")
            if not caller:
                continue
            for callee in symbol.get("calls") or []:
                callee_name = str(callee)
                if not callee_name or callee_name in _GENERIC_CALLEES or len(callee_name) < 3:
                    continue
                targets = index.get(callee_name) or []
                if not targets:
                    continue
                ordered = sorted(
                    targets,
                    key=lambda t: (
                        0 if t[0] == record.path else (1 if _same_module(record.path, t[0]) else 2),
                        t[1],
                    ),
                )
                best_rank = 0 if ordered[0][0] == record.path else (
                    1 if _same_module(record.path, ordered[0][0]) else 2
                )
                for target_path, target_line, target_kind in ordered[: (2 if best_rank < 2 else 1)]:
                    key = (record.path, caller, target_path, callee_name)
                    if key in seen:
                        continue
                    seen.add(key)
                    edges.append({
                        "caller": caller,
                        "caller_file": record.path,
                        "caller_line": int(symbol.get("line_start") or 0),
                        "callee": callee_name,
                        "callee_file": target_path,
                        "callee_line": target_line,
                        "callee_kind": target_kind,
                    })
                    if len(edges) >= 120:
                        return edges
    return edges


def _same_module(path_a: str, path_b: str) -> bool:
    return path_a.rsplit("/", 1)[0] == path_b.rsplit("/", 1)[0]


def summarize_sampling(
    records: list[MaterialFile],
    *,
    structure: dict[str, Any],
    profile: ProjectProfile,
    tree_truncated: bool,
    limits: dict[str, Any],
) -> dict[str, Any]:
    non_readme = [r for r in records if r.category != "readme"]
    usable = [r for r in non_readme if r.usable]
    source_usable = [r for r in usable if r.category == "source"]
    test_usable = [r for r in usable if r.category == "test"]
    truncated = [r for r in non_readme if r.status == STATUS_TRUNCATED]
    failed = [r for r in non_readme if r.failure_reason == FAIL_FETCH_FAILED]
    skipped = [r for r in non_readme if r.status == STATUS_SKIPPED]
    budget_zero = [r for r in non_readme if r.failure_reason == FAIL_BUDGET_ZERO]
    too_large = [r for r in non_readme if r.failure_reason == FAIL_FILE_TOO_LARGE]

    # 合并模块采样统计
    modules = [dict(m) for m in structure.get("modules", [])]
    module_by_name = {m["name"]: m for m in modules}
    for record in usable:
        if record.category not in ("source", "test"):
            continue
        name = record.module or "."
        entry = module_by_name.get(name)
        if entry is None:
            entry = {
                "name": name,
                "role_hint": "module",
                "source_files": 0,
                "test_files": 0,
                "size_bytes": 0,
                "entry_files": 0,
                "sample_score": 0.0,
                "key_files": [],
            }
            modules.append(entry)
            module_by_name[name] = entry
        entry.setdefault("sampled_files", 0)
        entry["sampled_files"] = int(entry.get("sampled_files") or 0) + 1
        if record.category == "source":
            entry["sampled_source_files"] = int(entry.get("sampled_source_files") or 0) + 1
        else:
            entry["sampled_test_files"] = int(entry.get("sampled_test_files") or 0) + 1
    for module in modules:
        module.setdefault("sampled_files", 0)
        module.setdefault("sampled_source_files", 0)
        module.setdefault("sampled_test_files", 0)
    sampled_modules = [m for m in modules if int(m.get("sampled_source_files") or 0) > 0]

    call_relationships = cross_file_call_relationships(usable)
    total_planned = len(non_readme)
    attempted = [r for r in non_readme if r.allocated_budget > 0 and r.status != STATUS_SKIPPED]
    sampled_total = len(usable)
    source_pool_allocated = sum(
        r.allocated_budget for r in non_readme if r.category in ("source", "test")
    )
    return {
        "project_type": profile.project_type,
        "stacks": profile.stacks,
        "tree_truncated": bool(tree_truncated),
        "planned_files": total_planned,
        "attempted_files": len(attempted),
        "sampled_files": sampled_total,
        "sampled_source_files": len(source_usable),
        "sampled_test_files": len(test_usable),
        "truncated_files": len(truncated),
        "failed_files": len(failed),
        "skipped_files": len(skipped),
        "budget_zero_files": len(budget_zero),
        "too_large_files": len(too_large),
        "total_source_files": int(structure.get("counts", {}).get("source_files") or 0),
        "total_test_files": int(structure.get("counts", {}).get("test_files") or 0),
        "tests_discovered": int(structure.get("counts", {}).get("test_files") or 0),
        "entry_files": int(structure.get("counts", {}).get("entry_files") or 0),
        "discovered_modules": int(structure.get("counts", {}).get("modules") or 0),
        "sampled_modules": len(sampled_modules),
        "modules": modules[:60],
        "call_relationships": call_relationships,
        "budget": {
            "max_total_chars": int(limits["max_total_chars"]),
            "total_allocated": sum(r.allocated_budget for r in non_readme),
            "source_pool_allocated": source_pool_allocated,
            "total_kept": sum(r.kept_chars for r in non_readme),
            "readme_kept": sum(r.kept_chars for r in records if r.category == "readme"),
            "source_kept": sum(r.kept_chars for r in source_usable),
            "test_kept": sum(r.kept_chars for r in test_usable),
        },
        "truncated_files_detail": [
            {
                "path": r.path,
                "original_size": r.original_size,
                "original_chars": r.original_chars,
                "allocated_budget": r.allocated_budget,
                "fetched_chars": r.fetched_chars,
                "kept_chars": r.kept_chars,
                "truncation_strategy": r.truncation_strategy,
            }
            for r in truncated[:20]
        ],
        "failed_files_detail": [
            {"path": r.path, "reason": r.failure_reason, "original_size": r.original_size}
            for r in failed + budget_zero + too_large
        ][:30],
        "sampled_module_names": [m["name"] for m in sampled_modules[:40]],
    }


def record_to_sampling_dict(record: MaterialFile) -> dict[str, Any]:
    """用于 analysis.sampling.files（保留内容供生成管线构建素材）。"""
    return {
        "path": record.path,
        "category": record.category,
        "role": record.role,
        "module": record.module,
        "language": record.language,
        "status": record.status,
        "content": record.content,
        "chars": record.kept_chars,
        "kept_chars": record.kept_chars,
        "original_size": record.original_size,
        "original_chars": record.original_chars,
        "allocated_budget": record.allocated_budget,
        "fetched_chars": record.fetched_chars,
        "omitted_chars": max(0, record.original_chars - record.kept_chars),
        "truncated": record.status == STATUS_TRUNCATED,
        "truncation_strategy": record.truncation_strategy,
        "skip_reason": record.failure_reason,
        "failure_reason": record.failure_reason,
        "line_count": record.line_count,
        "symbols": record.symbols,
        "call_edges": record.call_edges,
        "metadata": record.metadata,
    }
