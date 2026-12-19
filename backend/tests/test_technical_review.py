"""Final Technical Review（技术文章最终技术事实审查）确定性回归测试。"""

from mediaflow.pipeline.technical_review import build_technical_review


def _source():
    return {
        "id": "src-1",
        "url": "https://github.com/acme/engine",
        "title": "acme/engine",
        "source_type": "github",
        "content": "# engine\n\n顺序写速度从 100 提升到 120。",
        "markdown_content": "# engine\n\n顺序写速度从 100 提升到 120。",
        "metadata": {},
        "analysis": {
            "repo_url": "https://github.com/acme/engine",
            "commit_sha": "abc123",
            "sampling": {
                "files": [
                    {
                        "path": "src/engine.py",
                        "line_start": 10,
                        "line_end": 20,
                        "excerpt": "def run():\n    return 120",
                        "evidence_type": "SOURCE_CODE",
                    }
                ]
            },
        },
    }


def _verified_fact():
    return {
        "fact_id": "f1",
        "fact_text": "顺序写速度提升 20%",
        "fact_type": "performance",
        "evidence_type": "SOURCE_CODE",
        "source_file_path": "src/engine.py",
        "source_line_start": 12,
        "source_line_end": 12,
        "source_excerpt": "return 120",
        "commit_sha": "abc123",
        "source_url": "https://github.com/acme/engine/blob/abc123/src/engine.py",
        "verification_status": "VERIFIED",
    }


def _verified_claim():
    return {
        "claim_id": "c1",
        "claim_text": "顺序写速度提升 20%",
        "claim_type": "MEASURED_RESULT",
        "verification_status": "VERIFIED",
        "declared_claim_type": "MEASURED_RESULT",
        "evidence_ids": ["f1"],
        "source_paths": ["src/engine.py"],
        "conclusion_domain": "performance",
        "hedging_required": False,
        "background_knowledge": False,
        "excerpt": "顺序写速度提升 20%",
    }


def test_verdicts_map_verified_inference_unsupported():
    claims = [
        _verified_claim(),
        {
            "claim_id": "c2",
            "claim_text": "索引层是延迟随规模上升的主要瓶颈",
            "claim_type": "INFERENCE",
            "verification_status": "UNVERIFIED",
            "evidence_ids": ["f1"],
            "source_paths": ["src/engine.py"],
            "conclusion_domain": "performance",
            "hedging_required": True,
            "background_knowledge": False,
            "excerpt": "索引层是延迟随规模上升的主要瓶颈",
        },
        {
            "claim_id": "c3",
            "claim_text": "系统完全支持任意规模集群",
            "claim_type": "UNKNOWN",
            "verification_status": "UNVERIFIED",
            "evidence_ids": [],
            "source_paths": [],
            "conclusion_domain": "",
            "hedging_required": False,
            "background_knowledge": False,
            "excerpt": "系统完全支持任意规模集群",
        },
    ]
    report = build_technical_review(
        "顺序写速度提升 20%。索引层是延迟随规模上升的主要瓶颈。系统完全支持任意规模集群。",
        [_verified_fact()],
        [_source()],
        claims=claims,
    )
    by_id = {c["claim_id"]: c["verdict"] for c in report["claims"]}
    assert by_id["c1"] == "VERIFIED"
    assert by_id["c2"] == "INFERENCE"
    assert by_id["c3"] == "UNSUPPORTED"
    assert report["metrics"]["verified"] == 1
    assert report["metrics"]["inference"] == 1
    assert report["metrics"]["unsupported"] == 1


def test_code_path_missing_is_located():
    fact = dict(_verified_fact())
    fact["source_file_path"] = "src/missing.py"
    claims = [dict(_verified_claim(), source_paths=["src/missing.py"])]
    report = build_technical_review(
        "顺序写速度提升 20%。", [fact], [_source()], claims=claims
    )
    rules = {p["rule"] for p in report["problems"]}
    assert "code_path_missing" in rules
    problem = next(p for p in report["problems"] if p["rule"] == "code_path_missing")
    assert problem["file_path"] == "src/missing.py"


def test_line_content_mismatch_is_located():
    fact = dict(_verified_fact())
    fact["source_excerpt"] = "return 999"
    claims = [_verified_claim()]
    report = build_technical_review(
        "顺序写速度提升 20%。", [fact], [_source()], claims=claims
    )
    rules = {p["rule"] for p in report["problems"]}
    assert "line_content_mismatch" in rules
    problem = next(p for p in report["problems"] if p["rule"] == "line_content_mismatch")
    assert problem["file_path"] == "src/engine.py"


def test_performance_claim_requires_benchmark():
    claims = [_verified_claim()]
    report = build_technical_review(
        "顺序写速度提升 20%。", [_verified_fact()], [_source()], claims=claims
    )
    assert any(p["rule"] == "performance_no_benchmark" for p in report["problems"])


def test_calculation_mismatch_is_flagged():
    fact = {
        "fact_id": "f1",
        "fact_text": "顺序写速度从 100 提升到 120",
        "fact_type": "performance",
        "evidence_type": "README",
        "source_file_path": "",
        "source_excerpt": "顺序写速度从 100 提升到 120",
        "verification_status": "VERIFIED",
    }
    claim = {
        "claim_id": "c1",
        "claim_text": "顺序写速度提升 50%",
        "claim_type": "MEASURED_RESULT",
        "verification_status": "VERIFIED",
        "evidence_ids": ["f1"],
        "source_paths": [],
        "conclusion_domain": "performance",
        "hedging_required": False,
        "background_knowledge": False,
        "excerpt": "顺序写速度提升 50%",
    }
    report = build_technical_review("顺序写速度提升 50%。", [fact], [_source()], claims=[claim])
    assert any(p["rule"] == "calculation_error" for p in report["problems"])


def test_calculation_ok_not_flagged():
    fact = {
        "fact_id": "f1",
        "fact_text": "顺序写速度从 100 提升到 120",
        "fact_type": "performance",
        "evidence_type": "README",
        "source_file_path": "",
        "source_excerpt": "顺序写速度从 100 提升到 120",
        "verification_status": "VERIFIED",
    }
    claim = {
        "claim_id": "c1",
        "claim_text": "顺序写速度提升 20%",
        "claim_type": "MEASURED_RESULT",
        "verification_status": "VERIFIED",
        "evidence_ids": ["f1"],
        "source_paths": [],
        "conclusion_domain": "performance",
        "hedging_required": False,
        "background_knowledge": False,
        "excerpt": "顺序写速度提升 20%",
    }
    report = build_technical_review("顺序写速度提升 20%。", [fact], [_source()], claims=[claim])
    assert not any(p["rule"] == "calculation_error" for p in report["problems"])
    derivation = report["claims"][0]["derivation"]
    assert any(item.get("status") == "derivation_ok" for item in derivation)


def test_inference_as_fact_requires_hedge():
    claim = {
        "claim_id": "c1",
        "claim_text": "索引层是延迟随规模上升的主要瓶颈",
        "claim_type": "INFERENCE",
        "verification_status": "UNVERIFIED",
        "evidence_ids": ["f1"],
        "source_paths": ["src/engine.py"],
        "conclusion_domain": "performance",
        "hedging_required": True,
        "background_knowledge": False,
        "excerpt": "索引层是延迟随规模上升的主要瓶颈",
    }
    report = build_technical_review(
        "索引层是延迟随规模上升的主要瓶颈。", [_verified_fact()], [_source()], claims=[claim]
    )
    assert any(p["rule"] == "inference_as_fact" for p in report["problems"])
    assert len(report["inference_hedging_required"]) == 1


def test_common_knowledge_as_measured():
    claim = {
        "claim_id": "c1",
        "claim_text": "通常来说 Rust 更快，本项目实测性能提升 40%",
        "claim_type": "INFERENCE",
        "verification_status": "UNVERIFIED",
        "evidence_ids": [],
        "source_paths": [],
        "conclusion_domain": "performance",
        "hedging_required": True,
        "background_knowledge": True,
        "excerpt": "通常来说 Rust 更快，本项目实测性能提升 40%",
    }
    report = build_technical_review(
        "通常来说 Rust 更快，本项目实测性能提升 40%。", [], [_source()], claims=[claim]
    )
    assert any(p["rule"] == "common_knowledge_as_measured" for p in report["problems"])


def test_unsourced_causality():
    claim = {
        "claim_id": "c1",
        "claim_text": "由于使用了 Rust，性能提升 40%",
        "claim_type": "INFERENCE",
        "verification_status": "UNVERIFIED",
        "evidence_ids": ["f1"],
        "source_paths": ["src/engine.py"],
        "conclusion_domain": "causality|performance",
        "hedging_required": True,
        "background_knowledge": False,
        "excerpt": "由于使用了 Rust，性能提升 40%",
    }
    report = build_technical_review(
        "由于使用了 Rust，性能提升 40%。", [_verified_fact()], [_source()], claims=[claim]
    )
    assert any(p["rule"] == "unsourced_causality" for p in report["problems"])


def test_reference_missing_path_is_located():
    fact = {
        "fact_id": "f2",
        "fact_text": "默认开启 WAL 模式",
        "fact_type": "feature",
        "evidence_type": "SOURCE_CODE",
        "source_file_path": "src/unverified.py",
        "source_line_start": 1,
        "source_excerpt": "WAL",
        "commit_sha": "abc123",
        "verification_status": "UNVERIFIED",
    }
    claim = {
        "claim_id": "c1",
        "claim_text": "默认开启 WAL 模式",
        "claim_type": "DIRECT_FACT",
        "verification_status": "UNVERIFIED",
        "evidence_ids": ["f2"],
        "source_paths": ["src/unverified.py"],
        "conclusion_domain": "",
        "hedging_required": False,
        "background_knowledge": False,
        "excerpt": "默认开启 WAL 模式",
    }
    report = build_technical_review("默认开启 WAL 模式。", [fact], [_source()], claims=[claim])
    assert any(p["rule"] == "reference_missing_path" for p in report["problems"])


def test_important_fact_omitted():
    fact = {
        "fact_id": "f3",
        "fact_text": "支持中文逐字检索",
        "fact_type": "feature",
        "evidence_type": "README",
        "source_file_path": "",
        "source_excerpt": "支持中文逐字检索",
        "verification_status": "VERIFIED",
    }
    report = build_technical_review(
        "这篇文章只介绍写入速度，没有展开检索能力。", [fact], [_source()], claims=[]
    )
    assert any(p["rule"] == "important_fact_omitted" for p in report["problems"])


def test_unsupported_important_conclusion_requires_delete():
    claim = {
        "claim_id": "c1",
        "claim_text": "系统完全支持任意规模集群",
        "claim_type": "UNKNOWN",
        "verification_status": "UNVERIFIED",
        "declared_claim_type": "DIRECT_FACT",
        "evidence_ids": [],
        "source_paths": [],
        "conclusion_domain": "architecture",
        "hedging_required": False,
        "background_knowledge": False,
        "excerpt": "系统完全支持任意规模集群",
    }
    report = build_technical_review("系统完全支持任意规模集群。", [], [_source()], claims=[claim])
    actions = {a["claim_id"]: a for a in report["required_actions"]}
    assert "c1" in actions
    assert actions["c1"]["action"] == "delete"
    assert report["ok"] is False
