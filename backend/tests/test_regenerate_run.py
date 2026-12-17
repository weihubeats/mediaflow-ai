"""重新生产（regenerate_run）：全链路重跑、写回同一篇文章、参数覆盖、原 run 只读。"""

from __future__ import annotations

from mediaflow.services import pipeline_service as ps_mod
from tests.test_pipeline import _wait_run_status


async def _seed_success_run(client) -> tuple[str, str]:
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "性能优化工具素材：顺序写速度提升 42%，默认开启 WAL 模式。",
        "manual_title": "性能优化工具",
        "instruction": "突出性能数据",
        "target_words": 1500,
    })
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    return run_id, run["article_id"]


async def test_regenerate_creates_new_run_updates_same_article(client, scripted_provider):
    """重新生产：新 run 全链路重跑、复用 article_id、文章版本增加、原 run 不变。"""
    run_id, article_id = await _seed_success_run(client)
    original_run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    versions_before = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    understand_calls_before = len(scripted_provider.prompts.get("understand", []))

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["from_run_id"] == run_id
    new_run_id = body["run"]["id"]
    assert new_run_id != run_id

    new_run = await _wait_run_status(client, new_run_id)
    assert new_run["status"] == "SUCCESS", new_run.get("error_message")
    # 全链路重跑：understand 又被调一次
    assert len(scripted_provider.prompts.get("understand", [])) == understand_calls_before + 1
    # 从 source_analysis 起，13 阶段全部重跑
    assert len(new_run["completed_stages"]) == 13
    # 产出写回同一篇文章
    assert new_run["article_id"] == article_id
    versions_after = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    assert len(versions_after) > len(versions_before)

    # 原 run 只读：状态/产物未变；父 run.extra 记录派生关系
    unchanged = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert unchanged["status"] == "SUCCESS"
    assert unchanged["stage_outputs"] == original_run["stage_outputs"]
    assert new_run_id in unchanged["extra"].get("regenerations", [])


async def test_regenerate_overrides_instruction_and_target_words(client, scripted_provider):
    """instruction/target_words 覆盖生效，未传则沿用原值。"""
    run_id, _article_id = await _seed_success_run(client)
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={
        "instruction": "改用新版指令：强调工程落地",
        "target_words": 2600,
    })
    assert resp.status_code == 200
    new_run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert new_run["status"] == "SUCCESS", new_run.get("error_message")
    assert new_run["instruction"] == "改用新版指令：强调工程落地"
    assert new_run["target_words"] == 2600


async def test_regenerate_uses_current_ai_settings_for_model(client, scripted_provider, monkeypatch):
    """重新生产读取当前 AI 配置：换模型后新 run 的 config_snapshot.model 为新值。"""
    run_id, _article_id = await _seed_success_run(client)

    async def _fake_ai_config(self):
        return {"provider_name": "new-provider", "model": "new-model-v2"}

    monkeypatch.setattr(ps_mod.PipelineService, "_ai_config", _fake_ai_config)

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={})
    assert resp.status_code == 200
    new_run = (await client.get(f"/api/v1/pipeline/runs/{resp.json()['run']['id']}")).json()
    snapshot = new_run["config_snapshot"]
    assert snapshot["provider_name"] == "new-provider"
    assert snapshot["model"] == "new-model-v2"


async def test_regenerate_rejects_running_run(client, scripted_provider):
    """运行中的 run 不能重新生产。"""
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": "素材：顺序写速度提升 42%，默认 WAL 模式。",
        "manual_title": "性能工具",
    })
    run_id = resp.json()["run"]["id"]
    # 直接把 run 置为 RUNNING 以模拟运行中
    container = client._transport.app.state.container
    from mediaflow.models.pipeline import RUN_RUNNING, GenerationRun

    async with container.session_factory() as session:
        row = await session.get(GenerationRun, run_id)
        row.status = RUN_RUNNING
        await session.commit()
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={})
    assert resp.status_code == 409
