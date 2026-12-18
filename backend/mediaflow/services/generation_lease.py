"""文章级生成提交租约（fencing token）。

设计要点（不引入 Redis）：
- 租约表 article_generation_leases 以 article_id 为主键，一篇文章至多一行；
- 获取/抢占租约用 SQLite 条件 upsert（INSERT ... ON CONFLICT DO UPDATE ... WHERE），
  在同一条 SQL 语句内完成「判断旧持有者是否已终态」+「换成新 run」+「token+1」，
  是数据库层面的原子 CAS，多个并发请求只有一个能成功；
- token 单调递增作为 fencing token：文章版本提交时校验 run_id + token 都匹配，
  且 run 仍处于活跃状态，任何过期的 run（被取消/被抢占/迟到完成）都无法提交；
- 取消时调用 invalidate() 让租约立即失效（run_id 置 NULL），配合 token 校验确保
  旧 run 彻底失去写入资格；resume/regenerate_section 通过 acquire() 续租拿新 token。
"""

from __future__ import annotations

from sqlalchemy import or_, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.db.base import utcnow
from mediaflow.models.article import ArticleGenerationLease


class ArticleGenerationLeaseService:
    """文章生成提交权的获取、校验与失效。全部为短事务。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    async def acquire(self, article_id: str, run_id: str) -> int | None:
        """为 run 获取/抢占文章提交权，返回新的 fencing token。

        返回 None 表示该文章已有活跃 run 持有租约，获取失败（调用方应拒绝创建/续跑）。
        """
        if not article_id or not run_id:
            return None
        now = utcnow()
        # 相关子查询必须用原生 SQL 显式关联外层租约表：SQLAlchemy 的 exists() 会把
        # ArticleGenerationLease.run_id 当成独立 FROM 项，生成交叉连接，在多篇文章的
        # 租约表上误判活跃持有者（曾导致第二个 run 无法抢占已终态 run 的租约）。
        holder_still_active = text(
            "NOT EXISTS (SELECT 1 FROM generation_runs AS gr "
            "WHERE gr.id = article_generation_leases.run_id "
            "AND gr.status IN ('PENDING', 'RUNNING'))"
        )
        stmt = (
            sqlite_insert(ArticleGenerationLease)
            .values(
                article_id=article_id,
                run_id=run_id,
                token=1,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["article_id"],
                set_={
                    "run_id": run_id,
                    "token": ArticleGenerationLease.token + 1,
                    "updated_at": now,
                },
                where=or_(
                    # 自己续租（幂等）
                    ArticleGenerationLease.run_id == run_id,
                    # 租约已失效（如取消后 invalidate）
                    ArticleGenerationLease.run_id.is_(None),
                    # 旧持有 run 已终态，或已被删除
                    holder_still_active,
                ),
            )
        )
        async with self._factory() as session:
            result = await session.execute(stmt)
            await session.commit()
            if result.rowcount != 1:
                return None
            row = await session.get(ArticleGenerationLease, article_id)
            return int(row.token) if row is not None else None

    async def invalidate(self, article_id: str, run_id: str) -> None:
        """令指定 run 持有的租约失效（run_id 置 NULL），后续可被其它 run 抢占。

        只更新 run_id 仍等于自己的行；若已被新 run 抢占则不动，避免误伤。
        """
        if not article_id or not run_id:
            return
        async with self._factory() as session:
            await session.execute(
                update(ArticleGenerationLease)
                .where(
                    ArticleGenerationLease.article_id == article_id,
                    ArticleGenerationLease.run_id == run_id,
                )
                .values(run_id=None, updated_at=utcnow())
            )
            await session.commit()

    async def is_current(self, article_id: str, run_id: str, token: int) -> bool:
        """租约是否仍由指定 run + token 持有（供 resume/regenerate_section 预检）。"""
        if not article_id or not run_id or token is None:
            return False
        async with self._factory() as session:
            row = await session.get(ArticleGenerationLease, article_id)
            return (
                row is not None
                and row.run_id == run_id
                and int(row.token) == int(token)
            )
