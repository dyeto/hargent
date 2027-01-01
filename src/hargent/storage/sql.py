"""SQLAlchemy implementation of `Repositories` (SQLite and PostgreSQL)."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Integer, String, cast, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from hargent.domain import models as d
from hargent.domain.ids import DEFAULT_TENANT, as_utc, utcnow
from hargent.domain.mcp import McpToolSchema, StoredToolList
from hargent.domain.policy import QueryFilter
from hargent.domain.skills import Skill
from hargent.interfaces.repositories import ActiveRunExists, NameTaken
from hargent.storage import tables as t

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
STARTUP_LOCK = 0x4A5267  # Postgres advisory lock key for migrations and checkpoint setup


class _UnitOfWork:
    """Shares one session between repository calls made inside `transaction()`."""

    def __init__(self, url: str) -> None:
        connect_args = {"timeout": 30} if url.startswith("sqlite") else {}
        self.engine = create_async_engine(url, connect_args=connect_args)
        self._factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self._current: ContextVar[AsyncSession | None] = ContextVar("hargent_sql_session", default=None)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        if (current := self._current.get()) is not None:
            yield current
            return
        async with self._factory() as s, s.begin():
            yield s

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        if self._current.get() is not None:  # nested: join the outer transaction
            yield
            return
        async with self._factory() as s, s.begin():
            token = self._current.set(s)
            try:
                yield
            finally:
                self._current.reset(token)


class _Repo:
    def __init__(self, uow: _UnitOfWork, tenant_id: str) -> None:
        self.uow = uow
        self.tenant_id = tenant_id


def _escape_like(text: str) -> str:
    """`text` matched literally in a LIKE pattern."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SqlUserRepo(_Repo):
    async def count(self) -> int:
        async with self.uow.session() as s:
            stmt = select(func.count()).select_from(t.User).where(t.User.tenant_id == self.tenant_id)
            return await s.scalar(stmt) or 0

    async def get(self, user_id: str) -> d.User | None:
        async with self.uow.session() as s:
            row = await s.get(t.User, user_id)
            return d.User.model_validate(row) if row and row.tenant_id == self.tenant_id else None

    async def get_by_email(self, email: str) -> d.User | None:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.User).where(
                    t.User.email == email.strip().lower(), t.User.tenant_id == self.tenant_id
                )
            )
            return d.User.model_validate(row) if row else None

    async def create(
        self,
        *,
        email: str,
        name: str,
        roles: list[str],
        password_hash: str | None,
        must_change_password: bool = False,
    ) -> d.User:
        async with self.uow.session() as s:
            row = t.User(
                tenant_id=self.tenant_id,
                email=email.strip().lower(),
                name=name,
                roles=roles,
                password_hash=password_hash,
                must_change_password=must_change_password,
            )
            s.add(row)
            await s.flush()
            return d.User.model_validate(row)

    async def list(self) -> list[d.User]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.User).where(t.User.tenant_id == self.tenant_id).order_by(t.User.created_at)
            )
            return [d.User.model_validate(r) for r in rows]

    async def search(self, query: str, limit: int) -> list[d.User]:
        like = f"%{_escape_like(query.strip().lower())}%"
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.User)
                .where(
                    t.User.tenant_id == self.tenant_id,
                    func.lower(t.User.email).like(like, escape="\\")
                    | func.lower(t.User.name).like(like, escape="\\"),
                )
                .order_by(t.User.email)
                .limit(limit)
            )
            return [d.User.model_validate(r) for r in rows]

    async def get_many(self, user_ids: Sequence[str]) -> list[d.User]:
        if not user_ids:
            return []
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.User).where(t.User.tenant_id == self.tenant_id, t.User.id.in_(list(user_ids)))
            )
            return [d.User.model_validate(r) for r in rows]

    async def get_by_identity(self, method: str, subject: str) -> d.User | None:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.User)
                .join(t.UserIdentity, t.UserIdentity.user_id == t.User.id)
                .where(
                    t.UserIdentity.tenant_id == self.tenant_id,
                    t.UserIdentity.method == method,
                    t.UserIdentity.subject == subject,
                )
            )
            return d.User.model_validate(row) if row else None

    async def add_identity(self, user_id: str, method: str, subject: str) -> None:
        async with self.uow.session() as s:
            s.add(t.UserIdentity(tenant_id=self.tenant_id, user_id=user_id, method=method, subject=subject))
            await s.flush()

    async def update(self, user_id: str, **fields: Any) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.User)
                .where(t.User.id == user_id, t.User.tenant_id == self.tenant_id)
                .values(updated_at=utcnow(), **fields)
            )


class SqlSessionRepo(_Repo):
    async def create(self, *, user_id: str, token_hash: str, login_method: str, expires_at: datetime) -> None:
        async with self.uow.session() as s:
            s.add(
                t.AuthSession(
                    tenant_id=self.tenant_id,
                    user_id=user_id,
                    token_hash=token_hash,
                    login_method=login_method,
                    expires_at=expires_at,
                )
            )
            await s.flush()

    async def get_by_token_hash(self, token_hash: str) -> d.AuthSession | None:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.AuthSession).where(t.AuthSession.token_hash == token_hash))
            return d.AuthSession.model_validate(row) if row else None

    async def revoke(self, token_hash: str) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.AuthSession)
                .where(t.AuthSession.token_hash == token_hash)
                .values(revoked_at=utcnow())
            )

    async def revoke_user(self, user_id: str, *, keep: str | None = None) -> None:
        c = t.AuthSession
        where = [c.tenant_id == self.tenant_id, c.user_id == user_id, c.revoked_at.is_(None)]
        if keep is not None:
            where.append(c.token_hash != keep)
        async with self.uow.session() as s:
            await s.execute(update(c).where(*where).values(revoked_at=utcnow()))


class SqlThreadRepo(_Repo):
    async def create(
        self,
        *,
        agent_id: str,
        agent_version: int,
        owner_id: str,
        title: str,
        model_override: str | None = None,
        schedule_id: str | None = None,
    ) -> d.Thread:
        async with self.uow.session() as s:
            row = t.Thread(
                tenant_id=self.tenant_id,
                agent_id=agent_id,
                agent_version=agent_version,
                owner_id=owner_id,
                title=title,
                model_override=model_override,
                schedule_id=schedule_id,
            )
            s.add(row)
            await s.flush()
            return d.Thread.model_validate(row)

    async def get(self, thread_id: str, *, for_update: bool = False) -> d.Thread | None:
        async with self.uow.session() as s:
            stmt = select(t.Thread).where(t.Thread.id == thread_id, t.Thread.tenant_id == self.tenant_id)
            if for_update and s.bind.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            row = await s.scalar(stmt)
            return d.Thread.model_validate(row) if row else None

    async def list(self, where: QueryFilter, *, archived: bool = False, limit: int = 100) -> list[d.Thread]:
        async with self.uow.session() as s:
            stmt = select(t.Thread).where(t.Thread.tenant_id == self.tenant_id, t.Thread.archived == archived)
            if where.owner_id is not None:
                stmt = stmt.where(t.Thread.owner_id == where.owner_id)
            rows = await s.scalars(stmt.order_by(t.Thread.updated_at.desc()).limit(limit))
            return [d.Thread.model_validate(r) for r in rows]

    async def update(self, thread_id: str, **fields: Any) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.Thread).where(t.Thread.id == thread_id).values(updated_at=utcnow(), **fields)
            )

    async def delete(self, thread_id: str) -> None:
        async with self.uow.session() as s:
            for table in (t.Event, t.InboxItem, t.Run, t.ShareLink):
                await s.execute(delete(table).where(table.thread_id == thread_id))
            await s.execute(delete(t.Thread).where(t.Thread.id == thread_id))

    async def count_for_agent(self, agent_id: str) -> int:
        async with self.uow.session() as s:
            stmt = select(func.count()).where(
                t.Thread.tenant_id == self.tenant_id, t.Thread.agent_id == agent_id
            )
            return await s.scalar(stmt) or 0

    async def next_seq(self, thread_id: str) -> int:
        async with self.uow.session() as s:
            seq = await s.scalar(
                update(t.Thread)
                .where(t.Thread.id == thread_id)
                .values(last_seq=t.Thread.last_seq + 1)
                .returning(t.Thread.last_seq)
            )
            if seq is None:
                raise LookupError(f"thread {thread_id} not found")
            return seq


class SqlRunRepo(_Repo):
    async def create(self, **fields: Any) -> d.Run:
        async with self.uow.session() as s:
            row = t.Run(tenant_id=self.tenant_id, **fields)
            try:
                async with s.begin_nested():
                    s.add(row)
                    await s.flush()
            except IntegrityError as exc:
                raise ActiveRunExists(fields.get("thread_id")) from exc
            return d.Run.model_validate(row)

    async def get(self, run_id: str) -> d.Run | None:
        async with self.uow.session() as s:
            row = await s.get(t.Run, run_id)
            return d.Run.model_validate(row) if row and row.tenant_id == self.tenant_id else None

    async def get_active(self, thread_id: str) -> d.Run | None:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.Run).where(t.Run.thread_id == thread_id, t.Run.status.in_(t.ACTIVE_RUN_STATUSES))
            )
            return d.Run.model_validate(row) if row else None

    async def list_for_thread(self, thread_id: str, limit: int = 50) -> list[d.Run]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Run)
                .where(t.Run.thread_id == thread_id)
                .order_by(t.Run.created_at.desc())
                .limit(limit)
            )
            return [d.Run.model_validate(r) for r in rows]

    async def update(self, run_id: str, **fields: Any) -> None:
        async with self.uow.session() as s:
            await s.execute(update(t.Run).where(t.Run.id == run_id).values(updated_at=utcnow(), **fields))

    async def transition(
        self, run_id: str, from_statuses: Sequence[str], to_status: str, **fields: Any
    ) -> bool:
        async with self.uow.session() as s:
            result = await s.execute(
                update(t.Run)
                .where(t.Run.id == run_id, t.Run.status.in_(list(from_statuses)))
                .values(status=to_status, updated_at=utcnow(), **fields)
            )
            return result.rowcount == 1

    async def _returning(self, stmt: Any) -> d.Run | None:
        async with self.uow.session() as s:
            row = (await s.execute(stmt.returning(t.Run))).scalar_one_or_none()
            return d.Run.model_validate(row) if row is not None else None

    async def claim(self, run_id: str, worker: str, lease_until: datetime) -> d.Run | None:
        now = utcnow()
        return await self._returning(
            update(t.Run)
            .where(t.Run.id == run_id, t.Run.status == "pending")
            .values(
                status="running",
                claimed_by=worker,
                lease_expires_at=lease_until,
                attempts=t.Run.attempts + 1,
                started_at=func.coalesce(t.Run.started_at, now),
                updated_at=now,
            )
        )

    async def renew(self, run_id: str, worker: str, lease_until: datetime) -> d.Run | None:
        return await self._returning(
            update(t.Run)
            .where(t.Run.id == run_id, t.Run.status == "running", t.Run.claimed_by == worker)
            .values(lease_expires_at=lease_until)
        )

    async def release(self, run_id: str, worker: str) -> bool:
        async with self.uow.session() as s:
            result = await s.execute(
                update(t.Run)
                .where(t.Run.id == run_id, t.Run.status == "running", t.Run.claimed_by == worker)
                .values(
                    status="pending",
                    claimed_by=None,
                    lease_expires_at=None,
                    attempts=t.Run.attempts - 1,
                    updated_at=utcnow(),
                )
            )
            return result.rowcount == 1

    async def expired(self, now: datetime, limit: int = 100) -> list[d.Run]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Run)
                .where(t.Run.status == "running", t.Run.lease_expires_at < now)
                .order_by(t.Run.lease_expires_at)
                .limit(limit)
            )
            return [d.Run.model_validate(r) for r in rows]

    async def requeue_expired(self, run_id: str, now: datetime) -> bool:
        async with self.uow.session() as s:
            result = await s.execute(
                update(t.Run)
                .where(t.Run.id == run_id, t.Run.status == "running", t.Run.lease_expires_at < now)
                .values(status="pending", claimed_by=None, lease_expires_at=None, updated_at=utcnow())
            )
            return result.rowcount == 1

    async def unclaimed(self, before: datetime, limit: int = 100) -> list[d.Run]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Run)
                .where(t.Run.status == "pending", t.Run.updated_at < before)
                .order_by(t.Run.updated_at)
                .limit(limit)
            )
            return [d.Run.model_validate(r) for r in rows]


class SqlSystemValueRepo(_Repo):
    async def get(self, key: str) -> str | None:
        async with self.uow.session() as s:
            row = await s.get(t.SystemValue, key)
            return row.value if row is not None else None

    async def put(self, key: str, value: str) -> None:
        async with self.uow.session() as s:
            row = await s.get(t.SystemValue, key)
            if row is None:
                s.add(t.SystemValue(key=key, value=value))
            else:
                row.value = value
            await s.flush()

    async def put_if_absent(self, key: str, value: str) -> str:
        try:
            async with self.uow.session() as s, s.begin_nested():
                s.add(t.SystemValue(key=key, value=value))
                await s.flush()
            return value
        except IntegrityError:
            stored = await self.get(key)
            assert stored is not None
            return stored

    async def increment(self, key: str) -> int:
        stmt = (
            update(t.SystemValue)
            .where(t.SystemValue.key == key)
            .values(value=cast(cast(t.SystemValue.value, Integer) + 1, String), updated_at=utcnow())
            .returning(t.SystemValue.value)
        )
        async with self.uow.session() as s:
            value = await s.scalar(stmt)
        if value is not None:
            return int(value)
        try:
            async with self.uow.session() as s, s.begin_nested():
                s.add(t.SystemValue(key=key, value="1"))
                await s.flush()
            return 1
        except IntegrityError:  # another process created it meanwhile
            async with self.uow.session() as s:
                return int(await s.scalar(stmt))

    async def delete(self, key: str) -> bool:
        async with self.uow.session() as s:
            result = await s.execute(delete(t.SystemValue).where(t.SystemValue.key == key))
            return result.rowcount == 1


class SqlEventRepo(_Repo):
    async def append(self, event: d.Event) -> None:
        async with self.uow.session() as s:
            s.add(
                t.Event(
                    id=event.id,
                    thread_id=event.thread_id,
                    run_id=event.run_id,
                    seq=event.seq,
                    type=event.type,
                    ns=event.ns,
                    data=event.data,
                    created_at=event.ts,
                )
            )
            await s.flush()

    async def prune(self, keep_runs: int) -> int:
        deleted = 0
        async with self.uow.session() as s:
            threads = await s.scalars(
                select(t.Run.thread_id)
                .where(t.Run.tenant_id == self.tenant_id)
                .group_by(t.Run.thread_id)
                .having(func.count() > keep_runs)
            )
            for thread_id in list(threads):
                kept = (
                    select(t.Run.id)
                    .where(t.Run.thread_id == thread_id)
                    .order_by(t.Run.created_at.desc())
                    .limit(keep_runs)
                    .scalar_subquery()
                )
                in_kept = (t.Event.thread_id == thread_id, t.Event.run_id.in_(kept))
                oldest = await s.scalar(select(func.min(t.Event.seq)).where(*in_kept))
                if oldest is None:
                    continue
                result = await s.execute(
                    delete(t.Event).where(t.Event.thread_id == thread_id, t.Event.seq < oldest)
                )
                deleted += result.rowcount or 0  # type: ignore[attr-defined]
        return deleted

    async def list_after(self, thread_id: str, after_seq: int, limit: int = 5000) -> list[d.Event]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Event)
                .where(t.Event.thread_id == thread_id, t.Event.seq > after_seq)
                .order_by(t.Event.seq)
                .limit(limit)
            )
            return [
                d.Event(
                    id=r.id,
                    thread_id=r.thread_id,
                    run_id=r.run_id,
                    seq=r.seq,
                    type=r.type,
                    ns=r.ns,
                    data=r.data,
                    ts=r.created_at,
                )
                for r in rows
            ]


class SqlInboxRepo(_Repo):
    async def create_many(self, items: Sequence[dict[str, Any]]) -> list[d.InboxItem]:
        async with self.uow.session() as s:
            rows = [t.InboxItem(tenant_id=self.tenant_id, **item) for item in items]
            s.add_all(rows)
            await s.flush()
            return [d.InboxItem.model_validate(r) for r in rows]

    async def get(self, item_id: str) -> d.InboxItem | None:
        async with self.uow.session() as s:
            row = await s.get(t.InboxItem, item_id)
            return d.InboxItem.model_validate(row) if row and row.tenant_id == self.tenant_id else None

    async def list_for_run(self, run_id: str) -> list[d.InboxItem]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.InboxItem)
                .where(t.InboxItem.run_id == run_id)
                .order_by(t.InboxItem.interrupt_id, t.InboxItem.action_index)
            )
            return [d.InboxItem.model_validate(r) for r in rows]

    async def list_pending(self, where: QueryFilter, *, thread_id: str | None = None) -> list[d.InboxItem]:
        async with self.uow.session() as s:
            stmt = (
                select(t.InboxItem)
                .join(t.Thread, t.Thread.id == t.InboxItem.thread_id)
                .where(t.InboxItem.tenant_id == self.tenant_id, t.InboxItem.status == "pending")
            )
            if where.owner_id is not None:
                stmt = stmt.where(t.Thread.owner_id == where.owner_id)
            if thread_id is not None:
                stmt = stmt.where(t.InboxItem.thread_id == thread_id)
            rows = await s.scalars(stmt.order_by(t.InboxItem.created_at, t.InboxItem.action_index))
            return [d.InboxItem.model_validate(r) for r in rows]

    async def update(self, item_id: str, **fields: Any) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.InboxItem).where(t.InboxItem.id == item_id).values(updated_at=utcnow(), **fields)
            )

    async def settle(self, item_id: str, status: str, **fields: Any) -> bool:
        async with self.uow.session() as s:
            result = await s.execute(
                update(t.InboxItem)
                .where(t.InboxItem.id == item_id, t.InboxItem.status == "pending")
                .values(status=status, updated_at=utcnow(), **fields)
            )
            return result.rowcount == 1

    async def list_expired(self, now: datetime) -> list[d.InboxItem]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.InboxItem)
                .where(
                    t.InboxItem.tenant_id == self.tenant_id,
                    t.InboxItem.status == "pending",
                    t.InboxItem.expires_at.is_not(None),
                    t.InboxItem.expires_at <= now,
                )
                .order_by(t.InboxItem.run_id, t.InboxItem.action_index)
            )
            return [d.InboxItem.model_validate(r) for r in rows]


_USAGE_SUMS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")


class SqlUsageRepo(_Repo):
    async def add(self, rows: list[dict[str, Any]]) -> None:
        async with self.uow.session() as s:
            s.add_all([t.RunUsage(tenant_id=self.tenant_id, **row) for row in rows])
            await s.flush()

    def _sums(self) -> list[Any]:
        sums = [func.sum(getattr(t.RunUsage, name)).label(name) for name in _USAGE_SUMS]
        # A cost is known when every row priced it; otherwise it stays unknown (None).
        priced = func.count(t.RunUsage.cost) == func.count()
        return [*sums, func.sum(t.RunUsage.cost).label("cost"), priced.label("priced")]

    @staticmethod
    def _row(row: Any) -> dict[str, Any]:
        out = {name: int(getattr(row, name) or 0) for name in _USAGE_SUMS}
        out["cost"] = float(row.cost) if row.priced and row.cost is not None else None
        return out

    async def for_runs(self, run_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not run_ids:
            return {}
        async with self.uow.session() as s:
            rows = await s.execute(
                select(t.RunUsage.run_id, *self._sums())
                .where(t.RunUsage.tenant_id == self.tenant_id, t.RunUsage.run_id.in_(run_ids))
                .group_by(t.RunUsage.run_id)
            )
            return {row.run_id: self._row(row) for row in rows}

    async def totals(self, group_by: str, since: datetime | None = None) -> list[dict[str, Any]]:
        column = {"user": t.RunUsage.user_id, "agent": t.RunUsage.agent_id, "model": t.RunUsage.model}[
            group_by
        ]
        query = (
            select(
                column.label("key"), func.count(func.distinct(t.RunUsage.run_id)).label("runs"), *self._sums()
            )
            .where(t.RunUsage.tenant_id == self.tenant_id)
            .group_by(column)
        )
        if since is not None:
            query = query.where(t.RunUsage.created_at >= since)
        async with self.uow.session() as s:
            rows = await s.execute(query)
            out = [{"key": row.key, "runs": int(row.runs), **self._row(row)} for row in rows]
        return sorted(out, key=lambda r: (-(r["cost"] or 0), -(r["input_tokens"] + r["output_tokens"])))


class SqlFeedbackRepo(_Repo):
    async def set(
        self, *, thread_id: str, message_id: str, user_id: str, rating: str | None, comment: str
    ) -> None:
        async with self.uow.session() as s:
            await s.execute(
                delete(t.Feedback).where(
                    t.Feedback.thread_id == thread_id,
                    t.Feedback.message_id == message_id,
                    t.Feedback.user_id == user_id,
                )
            )
            if rating is not None:
                s.add(
                    t.Feedback(
                        tenant_id=self.tenant_id,
                        thread_id=thread_id,
                        message_id=message_id,
                        user_id=user_id,
                        rating=rating,
                        comment=comment,
                    )
                )

    async def for_thread(self, thread_id: str, user_id: str) -> dict[str, str]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Feedback).where(t.Feedback.thread_id == thread_id, t.Feedback.user_id == user_id)
            )
            return {r.message_id: r.rating for r in rows}


class SqlAgentRepo(_Repo):
    async def _row(self, s: AsyncSession, name: str) -> t.AgentRecord | None:
        return await s.scalar(
            select(t.AgentRecord).where(t.AgentRecord.tenant_id == self.tenant_id, t.AgentRecord.name == name)
        )

    async def list(self) -> list[d.StoredAgent]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.AgentRecord)
                .where(t.AgentRecord.tenant_id == self.tenant_id)
                .order_by(t.AgentRecord.name)
            )
            return [d.StoredAgent.model_validate(r) for r in rows]

    async def get(self, name: str) -> d.StoredAgent | None:
        async with self.uow.session() as s:
            row = await self._row(s, name)
            return d.StoredAgent.model_validate(row) if row else None

    async def create(
        self,
        *,
        name: str,
        title: str,
        description: str,
        starters: list[str],
        spec: dict[str, Any],
        created_by: str | None,
    ) -> d.StoredAgent:
        async with self.uow.session() as s:
            row = t.AgentRecord(
                tenant_id=self.tenant_id,
                name=name,
                title=title,
                description=description,
                starters=starters,
                version=1,
                created_by=created_by,
            )
            s.add(row)
            await s.flush()
            s.add(
                t.AgentVersionRecord(
                    tenant_id=self.tenant_id, agent_id=row.id, version=1, spec=spec, created_by=created_by
                )
            )
            await s.flush()
            return d.StoredAgent.model_validate(row)

    async def update(self, name: str, **fields: Any) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.AgentRecord)
                .where(t.AgentRecord.tenant_id == self.tenant_id, t.AgentRecord.name == name)
                .values(updated_at=utcnow(), **fields)
            )

    async def publish(self, name: str, spec: dict[str, Any], created_by: str | None) -> int:
        async with self.uow.session() as s:
            row = await self._row(s, name)
            if row is None:
                raise KeyError(name)
            row.version += 1
            row.updated_at = utcnow()
            s.add(
                t.AgentVersionRecord(
                    tenant_id=self.tenant_id,
                    agent_id=row.id,
                    version=row.version,
                    spec=spec,
                    created_by=created_by,
                )
            )
            await s.flush()
            return row.version

    async def spec(self, name: str, version: int) -> dict[str, Any] | None:
        async with self.uow.session() as s:
            return await s.scalar(
                select(t.AgentVersionRecord.spec)
                .join(t.AgentRecord, t.AgentRecord.id == t.AgentVersionRecord.agent_id)
                .where(
                    t.AgentRecord.tenant_id == self.tenant_id,
                    t.AgentRecord.name == name,
                    t.AgentVersionRecord.version == version,
                )
            )

    async def delete(self, name: str) -> None:
        async with self.uow.session() as s:
            row = await self._row(s, name)
            if row is not None:
                await s.execute(delete(t.AgentVersionRecord).where(t.AgentVersionRecord.agent_id == row.id))
                await s.delete(row)


class _NamedRepo(_Repo):
    """Repository of named, versioned records (MCP servers, model providers)."""

    table: Any
    domain: Any

    async def _row(self, s: AsyncSession, name: str) -> Any:
        return await s.scalar(
            select(self.table).where(self.table.tenant_id == self.tenant_id, self.table.name == name)
        )

    async def list(self) -> list[Any]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(self.table).where(self.table.tenant_id == self.tenant_id).order_by(self.table.name)
            )
            return [self.domain.model_validate(r) for r in rows]

    async def get(self, name: str) -> Any:
        async with self.uow.session() as s:
            row = await self._row(s, name)
            return self.domain.model_validate(row) if row else None

    async def create(self, **fields: Any) -> Any:
        async with self.uow.session() as s:
            row = self.table(tenant_id=self.tenant_id, version=1, **fields)
            s.add(row)
            await s.flush()
            return self.domain.model_validate(row)

    async def update(self, name: str, /, **fields: Any) -> Any:
        async with self.uow.session() as s:
            row = await self._row(s, name)
            if row is None:
                raise KeyError(name)
            for key, value in fields.items():
                setattr(row, key, value)
            row.version += 1
            row.updated_at = utcnow()
            await s.flush()
            return self.domain.model_validate(row)

    async def delete(self, name: str) -> None:
        async with self.uow.session() as s:
            await s.execute(
                delete(self.table).where(self.table.tenant_id == self.tenant_id, self.table.name == name)
            )


class SqlMcpServerRepo(_NamedRepo):
    table = t.McpServerRecord
    domain = d.StoredMcpServer


class SqlPluginRepo(_NamedRepo):
    table = t.PluginRecord
    domain = d.StoredPlugin


class SqlAgentAdditionRepo(_NamedRepo):
    table = t.AgentAdditionRecord
    domain = d.StoredAgentAdditions


class SqlSkillRepo(_Repo):
    def _where(self, name: str) -> Any:
        return (t.SkillRecord.tenant_id == self.tenant_id, t.SkillRecord.name == name)

    async def list(self) -> list[Skill]:
        r = t.SkillRecord
        async with self.uow.session() as s:
            rows = await s.scalars(select(r).where(r.tenant_id == self.tenant_id).order_by(r.name))
            return [Skill.model_validate(row) for row in rows]

    async def get(self, name: str) -> Skill | None:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.SkillRecord).where(*self._where(name)))
            return Skill.model_validate(row) if row else None

    async def files(self, name: str) -> dict[str, bytes]:
        f = t.SkillFileRecord
        async with self.uow.session() as s:
            rows = await s.execute(
                select(f.path, f.content)
                .join(t.SkillRecord, t.SkillRecord.id == f.skill_id)
                .where(*self._where(name))
                .order_by(f.path)
            )
            return {path: content for path, content in rows}

    async def git_token(self, name: str) -> str | None:
        async with self.uow.session() as s:
            return await s.scalar(select(t.SkillRecord.git_token).where(*self._where(name)))

    async def create(self, files: dict[str, bytes], **fields: Any) -> Skill:
        async with self.uow.session() as s:
            row = t.SkillRecord(tenant_id=self.tenant_id, version=1, **fields)
            s.add(row)
            await s.flush()
            self._add_files(s, row.id, files)
            await s.flush()
            return Skill.model_validate(row)

    async def update(self, name: str, /, files: dict[str, bytes] | None = None, **fields: Any) -> Skill:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.SkillRecord).where(*self._where(name)))
            if row is None:
                raise KeyError(name)
            for key, value in fields.items():
                setattr(row, key, value)
            if files is not None:
                await s.execute(delete(t.SkillFileRecord).where(t.SkillFileRecord.skill_id == row.id))
                self._add_files(s, row.id, files)
                row.version += 1
            row.updated_at = utcnow()
            await s.flush()
            return Skill.model_validate(row)

    async def delete(self, name: str) -> None:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.SkillRecord).where(*self._where(name)))
            if row is not None:
                await s.execute(delete(t.SkillFileRecord).where(t.SkillFileRecord.skill_id == row.id))
                await s.delete(row)

    def _add_files(self, s: AsyncSession, skill_id: str, files: dict[str, bytes]) -> None:
        from hargent.skills.files import describe

        for path, content in files.items():
            mime_type, is_binary = describe(path, content)
            s.add(
                t.SkillFileRecord(
                    tenant_id=self.tenant_id,
                    skill_id=skill_id,
                    path=path,
                    content=content,
                    mime_type=mime_type,
                    is_binary=is_binary,
                )
            )


class SqlModelProviderRepo(_NamedRepo):
    table = t.ModelProviderRecord
    domain = d.StoredModelProvider


class SqlCredentialRepo(_Repo):
    def _where(self, user_id: str, server: str) -> Any:
        c = t.McpCredential
        return (c.tenant_id == self.tenant_id, c.user_id == user_id, c.server == server)

    async def get(self, user_id: str, server: str) -> d.StoredCredential | None:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.McpCredential).where(*self._where(user_id, server)))
            return d.StoredCredential.model_validate(row) if row else None

    async def put(
        self, user_id: str, server: str, *, kind: str, secret: str, expires_at: datetime | None
    ) -> None:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.McpCredential).where(*self._where(user_id, server)))
            if row is None:
                row = t.McpCredential(tenant_id=self.tenant_id, user_id=user_id, server=server)
                s.add(row)
            row.kind, row.secret, row.expires_at = kind, secret, expires_at
            await s.flush()

    async def touch(self, user_id: str, server: str) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.McpCredential).where(*self._where(user_id, server)).values(last_used_at=utcnow())
            )

    async def delete(self, user_id: str, server: str) -> None:
        async with self.uow.session() as s:
            await s.execute(delete(t.McpCredential).where(*self._where(user_id, server)))

    async def delete_server(self, server: str) -> None:
        c = t.McpCredential
        async with self.uow.session() as s:
            await s.execute(delete(c).where(c.tenant_id == self.tenant_id, c.server == server))

    async def for_user(self, user_id: str) -> list[d.StoredCredential]:
        c = t.McpCredential
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(c).where(c.tenant_id == self.tenant_id, c.user_id == user_id).order_by(c.server)
            )
            return [d.StoredCredential.model_validate(r) for r in rows]

    async def users_of(self, server: str) -> list[str]:
        c = t.McpCredential
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(c.user_id)
                .where(c.tenant_id == self.tenant_id, c.server == server)
                .order_by(c.last_used_at.desc().nulls_last(), c.created_at.desc())
            )
            return list(rows)


class SqlOAuthFlowRepo(_Repo):
    async def create(
        self, *, state: str, user_id: str, server: str, secret: str, expires_at: datetime
    ) -> None:
        async with self.uow.session() as s:
            s.add(
                t.OAuthFlow(
                    tenant_id=self.tenant_id,
                    state=state,
                    user_id=user_id,
                    server=server,
                    secret=secret,
                    expires_at=expires_at,
                )
            )
            await s.flush()

    async def claim(self, state: str, now: datetime) -> d.StoredOAuthFlow | None:
        f = t.OAuthFlow
        async with self.uow.session() as s:
            row = await s.scalar(select(f).where(f.tenant_id == self.tenant_id, f.state == state))
            if row is None:
                return None
            flow = d.StoredOAuthFlow.model_validate(row)
            # Deleting the row claims it: a second callback with the same state finds nothing.
            deleted = await s.execute(delete(f).where(f.id == row.id))
            await s.execute(delete(f).where(f.tenant_id == self.tenant_id, f.expires_at < now))
            if deleted.rowcount != 1 or as_utc(flow.expires_at) < now:
                return None
            return flow


class SqlOAuthClientRepo(_Repo):
    async def get(self, server: str) -> str | None:
        c = t.McpOAuthClient
        async with self.uow.session() as s:
            return await s.scalar(select(c.secret).where(c.tenant_id == self.tenant_id, c.server == server))

    async def put(self, server: str, secret: str) -> None:
        c = t.McpOAuthClient
        async with self.uow.session() as s:
            row = await s.scalar(select(c).where(c.tenant_id == self.tenant_id, c.server == server))
            if row is None:
                s.add(c(tenant_id=self.tenant_id, server=server, secret=secret))
            else:
                row.secret = secret
            await s.flush()

    async def delete(self, server: str) -> None:
        c = t.McpOAuthClient
        async with self.uow.session() as s:
            await s.execute(delete(c).where(c.tenant_id == self.tenant_id, c.server == server))


class SqlToolListRepo(_Repo):
    async def get(self, server: str) -> StoredToolList | None:
        c = t.McpToolList
        async with self.uow.session() as s:
            row = await s.scalar(select(c).where(c.tenant_id == self.tenant_id, c.server == server))
            if row is None:
                return None
            tools = [McpToolSchema.model_validate(tool) for tool in row.tools]
            return StoredToolList(
                server=row.server,
                fingerprint=row.fingerprint,
                tools=tools,
                instructions=row.instructions,
                listed_at=row.listed_at,
            )

    async def put(self, tools: StoredToolList) -> None:
        c = t.McpToolList
        values = {
            "fingerprint": tools.fingerprint,
            "tools": [tool.model_dump(mode="json") for tool in tools.tools],
            "instructions": tools.instructions,
            "listed_at": tools.listed_at,
        }
        async with self.uow.session() as s:
            row = await s.scalar(select(c).where(c.tenant_id == self.tenant_id, c.server == tools.server))
            if row is None:
                s.add(c(tenant_id=self.tenant_id, server=tools.server, **values))
            else:
                for key, value in values.items():
                    setattr(row, key, value)
            await s.flush()


class SqlGroupRepo(_Repo):
    async def list(self) -> list[d.Group]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Group).where(t.Group.tenant_id == self.tenant_id).order_by(t.Group.name)
            )
            return [await self._group(s, row) for row in rows]

    async def get(self, group_id: str) -> d.Group | None:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.Group).where(t.Group.tenant_id == self.tenant_id, t.Group.id == group_id)
            )
            return await self._group(s, row) if row else None

    async def get_by_name(self, name: str) -> d.Group | None:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.Group).where(t.Group.tenant_id == self.tenant_id, t.Group.name == name)
            )
            return await self._group(s, row) if row else None

    async def search(self, query: str, limit: int) -> list[d.Group]:
        like = f"%{_escape_like(query.strip().lower())}%"
        g = t.Group
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(g)
                .where(
                    g.tenant_id == self.tenant_id,
                    func.lower(g.name).like(like, escape="\\")
                    | func.lower(g.description).like(like, escape="\\"),
                )
                .order_by(g.name)
                .limit(limit)
            )
            return [await self._group(s, row) for row in rows]

    async def get_many(self, group_ids: Sequence[str]) -> list[d.Group]:
        if not group_ids:
            return []
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.Group).where(t.Group.tenant_id == self.tenant_id, t.Group.id.in_(list(group_ids)))
            )
            return [await self._group(s, row) for row in rows]

    async def create(self, name: str, description: str, member_ids: Sequence[str]) -> d.Group:
        async with self.uow.session() as s:
            row = t.Group(tenant_id=self.tenant_id, name=name, description=description)
            s.add(row)
            await s.flush()
            self._add_members(s, row.id, member_ids)
            await s.flush()
            return await self._group(s, row)

    async def update(self, group_id: str, name: str, description: str, member_ids: Sequence[str]) -> None:
        async with self.uow.session() as s:
            await s.execute(
                update(t.Group)
                .where(t.Group.tenant_id == self.tenant_id, t.Group.id == group_id)
                .values(name=name, description=description, updated_at=utcnow())
            )
            await s.execute(delete(t.GroupMember).where(t.GroupMember.group_id == group_id))
            self._add_members(s, group_id, member_ids)
            await s.flush()

    async def delete(self, group_id: str) -> None:
        async with self.uow.session() as s:
            await s.execute(delete(t.GroupMember).where(t.GroupMember.group_id == group_id))
            await s.execute(
                delete(t.Group).where(t.Group.tenant_id == self.tenant_id, t.Group.id == group_id)
            )

    async def of_user(self, user_id: str) -> list[str]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.GroupMember.group_id).where(
                    t.GroupMember.tenant_id == self.tenant_id, t.GroupMember.user_id == user_id
                )
            )
            return list(rows)

    def _add_members(self, s: AsyncSession, group_id: str, member_ids: Sequence[str]) -> None:
        for user_id in dict.fromkeys(member_ids):
            s.add(t.GroupMember(tenant_id=self.tenant_id, group_id=group_id, user_id=user_id))

    async def _group(self, s: AsyncSession, row: t.Group) -> d.Group:
        members = await s.scalars(select(t.GroupMember.user_id).where(t.GroupMember.group_id == row.id))
        return d.Group(
            id=row.id,
            tenant_id=row.tenant_id,
            name=row.name,
            description=row.description,
            member_ids=list(members),
            created_at=row.created_at,
        )


class SqlAclRepo(_Repo):
    async def list(self, resource_type: str, permission: str) -> dict[str, list[str]]:
        e = t.AclEntry
        async with self.uow.session() as s:
            rows = await s.execute(
                select(e.resource_id, e.principal_type, e.principal_id)
                .where(
                    e.tenant_id == self.tenant_id,
                    e.resource_type == resource_type,
                    e.permission == permission,
                )
                .order_by(e.created_at)
            )
            out: dict[str, list[str]] = {}
            for resource_id, kind, principal_id in rows:
                out.setdefault(resource_id, []).append(f"{kind}:{principal_id}")
            return out

    async def get(self, resource_type: str, resource_id: str, permission: str) -> list[str]:
        e = t.AclEntry
        async with self.uow.session() as s:
            rows = await s.execute(
                select(e.principal_type, e.principal_id).where(
                    e.tenant_id == self.tenant_id,
                    e.resource_type == resource_type,
                    e.resource_id == resource_id,
                    e.permission == permission,
                )
            )
            return [f"{kind}:{principal_id}" for kind, principal_id in rows]

    async def set(
        self, resource_type: str, resource_id: str, permission: str, principals: Sequence[str]
    ) -> None:
        e = t.AclEntry
        async with self.uow.session() as s:
            await s.execute(
                delete(e).where(
                    e.tenant_id == self.tenant_id,
                    e.resource_type == resource_type,
                    e.resource_id == resource_id,
                    e.permission == permission,
                )
            )
            for principal in dict.fromkeys(principals):
                kind, _, principal_id = principal.partition(":")
                s.add(
                    e(
                        tenant_id=self.tenant_id,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        permission=permission,
                        principal_type=kind,
                        principal_id=principal_id,
                    )
                )
            await s.flush()

    async def remove_principal(self, principal: str) -> None:
        e = t.AclEntry
        kind, _, principal_id = principal.partition(":")
        async with self.uow.session() as s:
            await s.execute(
                delete(e).where(
                    e.tenant_id == self.tenant_id, e.principal_type == kind, e.principal_id == principal_id
                )
            )


class SqlShareRepo(_Repo):
    async def get_by_thread(self, thread_id: str) -> d.ShareLink | None:
        return await self._one(t.ShareLink.thread_id == thread_id)

    async def get_by_token(self, token: str) -> d.ShareLink | None:
        return await self._one(t.ShareLink.token == token)

    async def put(self, thread_id: str, owner_id: str, snapshot: dict[str, Any]) -> d.ShareLink:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.ShareLink).where(
                    t.ShareLink.tenant_id == self.tenant_id, t.ShareLink.thread_id == thread_id
                )
            )
            if row is None:
                row = t.ShareLink(
                    tenant_id=self.tenant_id,
                    thread_id=thread_id,
                    owner_id=owner_id,
                    token=secrets.token_urlsafe(18),
                    snapshot=snapshot,
                )
                s.add(row)
            else:
                row.snapshot = snapshot
                row.updated_at = utcnow()
            await s.flush()
            return d.ShareLink.model_validate(row)

    async def delete(self, thread_id: str) -> None:
        async with self.uow.session() as s:
            await s.execute(
                delete(t.ShareLink).where(
                    t.ShareLink.tenant_id == self.tenant_id, t.ShareLink.thread_id == thread_id
                )
            )

    async def list_for_owner(self, owner_id: str) -> list[d.ShareLink]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.ShareLink)
                .where(t.ShareLink.tenant_id == self.tenant_id, t.ShareLink.owner_id == owner_id)
                .order_by(t.ShareLink.updated_at.desc())
            )
            return [d.ShareLink.model_validate(r) for r in rows]

    async def _one(self, where: Any) -> d.ShareLink | None:
        async with self.uow.session() as s:
            row = await s.scalar(select(t.ShareLink).where(t.ShareLink.tenant_id == self.tenant_id, where))
            return d.ShareLink.model_validate(row) if row else None


class SqlIdentityTokenRepo(_Repo):
    async def get(self, user_id: str) -> d.IdentityToken | None:
        it = t.IdentityToken
        async with self.uow.session() as s:
            row = await s.scalar(
                select(it)
                .where(it.tenant_id == self.tenant_id, it.user_id == user_id)
                .order_by(it.updated_at.desc())
                .limit(1)
            )
            return d.IdentityToken.model_validate(row) if row else None

    async def put(self, user_id: str, method: str, secret: str, expires_at: datetime | None) -> None:
        it = t.IdentityToken
        async with self.uow.session() as s:
            row = await s.scalar(
                select(it).where(it.tenant_id == self.tenant_id, it.user_id == user_id, it.method == method)
            )
            if row is None:
                s.add(
                    it(
                        tenant_id=self.tenant_id,
                        user_id=user_id,
                        method=method,
                        secret=secret,
                        expires_at=expires_at,
                    )
                )
            else:
                row.secret, row.expires_at, row.updated_at = secret, expires_at, utcnow()
            await s.flush()

    async def users(self) -> list[str]:
        it = t.IdentityToken
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(it.user_id).where(it.tenant_id == self.tenant_id).order_by(it.updated_at.desc())
            )
            return list(dict.fromkeys(rows))


class SqlScheduleRepo(_Repo):
    async def create(self, **fields: Any) -> d.Schedule:
        async with self.uow.session() as s:
            row = t.Schedule(tenant_id=self.tenant_id, name_key=fields["name"].strip().lower(), **fields)
            try:
                async with s.begin_nested():
                    s.add(row)
                    await s.flush()
            except IntegrityError as exc:
                raise NameTaken(fields["name"]) from exc
            return d.Schedule.model_validate(row)

    async def get(self, schedule_id: str) -> d.Schedule | None:
        async with self.uow.session() as s:
            row = await s.get(t.Schedule, schedule_id)
            return d.Schedule.model_validate(row) if row and row.tenant_id == self.tenant_id else None

    async def get_by_name(self, owner_id: str, name: str) -> d.Schedule | None:
        async with self.uow.session() as s:
            row = await s.scalar(
                select(t.Schedule).where(
                    t.Schedule.tenant_id == self.tenant_id,
                    t.Schedule.owner_id == owner_id,
                    t.Schedule.name_key == name.strip().lower(),
                )
            )
            return d.Schedule.model_validate(row) if row else None

    async def list(self, owner_id: str | None = None) -> list[d.Schedule]:
        async with self.uow.session() as s:
            stmt = select(t.Schedule).where(t.Schedule.tenant_id == self.tenant_id)
            if owner_id is not None:
                stmt = stmt.where(t.Schedule.owner_id == owner_id)
            rows = await s.scalars(stmt.order_by(t.Schedule.name_key))
            return [d.Schedule.model_validate(r) for r in rows]

    async def count_for_owner(self, owner_id: str) -> int:
        async with self.uow.session() as s:
            stmt = select(func.count()).where(
                t.Schedule.tenant_id == self.tenant_id, t.Schedule.owner_id == owner_id
            )
            return await s.scalar(stmt) or 0

    async def update(self, schedule_id: str, **fields: Any) -> None:
        if "name" in fields:
            fields["name_key"] = fields["name"].strip().lower()
        async with self.uow.session() as s:
            try:
                async with s.begin_nested():
                    await s.execute(
                        update(t.Schedule)
                        .where(t.Schedule.id == schedule_id)
                        .values(updated_at=utcnow(), **fields)
                    )
            except IntegrityError as exc:
                raise NameTaken(fields.get("name", "")) from exc

    async def delete(self, schedule_id: str) -> None:
        async with self.uow.session() as s:
            await s.execute(delete(t.ScheduleRun).where(t.ScheduleRun.schedule_id == schedule_id))
            await s.execute(delete(t.Schedule).where(t.Schedule.id == schedule_id))

    async def plan(self, schedule_id: str, at: datetime | None) -> None:
        async with self.uow.session() as s:
            await s.execute(
                delete(t.ScheduleRun).where(
                    t.ScheduleRun.schedule_id == schedule_id, t.ScheduleRun.status == "pending"
                )
            )
            if at is not None:
                s.add(
                    t.ScheduleRun(
                        tenant_id=self.tenant_id, schedule_id=schedule_id, scheduled_for=at, status="pending"
                    )
                )
            await s.execute(update(t.Schedule).where(t.Schedule.id == schedule_id).values(next_run_at=at))

    async def due(self, now: datetime, limit: int = 100) -> list[d.ScheduleRun]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.ScheduleRun)
                .where(
                    t.ScheduleRun.tenant_id == self.tenant_id,
                    t.ScheduleRun.status == "pending",
                    t.ScheduleRun.scheduled_for <= now,
                )
                .order_by(t.ScheduleRun.scheduled_for)
                .limit(limit)
            )
            return [d.ScheduleRun.model_validate(r) for r in rows]

    async def settle(self, time_id: str, status: str, **fields: Any) -> bool:
        async with self.uow.session() as s:
            result = await s.execute(
                update(t.ScheduleRun)
                .where(t.ScheduleRun.id == time_id, t.ScheduleRun.status == "pending")
                .values(status=status, updated_at=utcnow(), **fields)
            )
            return bool(result.rowcount)  # type: ignore[attr-defined]

    async def record(self, schedule_id: str, at: datetime, status: str, **fields: Any) -> d.ScheduleRun:
        async with self.uow.session() as s:
            row = t.ScheduleRun(
                tenant_id=self.tenant_id, schedule_id=schedule_id, scheduled_for=at, status=status, **fields
            )
            s.add(row)
            await s.flush()
            return d.ScheduleRun.model_validate(row)

    async def times(self, schedule_id: str, limit: int = 20) -> list[d.ScheduleRun]:
        async with self.uow.session() as s:
            rows = await s.scalars(
                select(t.ScheduleRun)
                .where(t.ScheduleRun.schedule_id == schedule_id, t.ScheduleRun.status != "pending")
                .order_by(t.ScheduleRun.scheduled_for.desc())
                .limit(limit)
            )
            return [d.ScheduleRun.model_validate(r) for r in rows]


class LeaderLock:
    """Held by one process at a time (the scheduler): a Postgres advisory lock kept on its own connection, so
    it is released when the process stops or loses the database. Always held on SQLite (one process)."""

    def __init__(self, engine: Any, key: int) -> None:
        self.engine = engine
        self.key = key
        self._conn: Any = None

    async def held(self) -> bool:
        """Whether this process holds the lock, taking it when free."""
        if self.engine.dialect.name != "postgresql":
            return True
        try:
            if self._conn is not None:
                await self._conn.scalar(text("SELECT 1"))  # still connected, so still held
                await self._conn.commit()
                return True
            conn = await self.engine.connect()
            if await conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": self.key}):
                await conn.commit()
                self._conn = conn
                return True
            await conn.close()
            return False
        except Exception:
            await self.release()
            raise

    async def release(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self.key})
                await conn.commit()
            except Exception:
                pass  # the connection is gone, and the lock with it
            finally:
                await conn.close()


class SqlRepositories:
    """`Repositories` backed by SQLAlchemy async: SQLite (development) or PostgreSQL."""

    def __init__(self, url: str, tenant_id: str = DEFAULT_TENANT) -> None:
        self.url = url
        self._uow = _UnitOfWork(url)
        self.users = SqlUserRepo(self._uow, tenant_id)
        self.sessions = SqlSessionRepo(self._uow, tenant_id)
        self.threads = SqlThreadRepo(self._uow, tenant_id)
        self.runs = SqlRunRepo(self._uow, tenant_id)
        self.events = SqlEventRepo(self._uow, tenant_id)
        self.inbox = SqlInboxRepo(self._uow, tenant_id)
        self.feedback = SqlFeedbackRepo(self._uow, tenant_id)
        self.agents = SqlAgentRepo(self._uow, tenant_id)
        self.mcp_servers = SqlMcpServerRepo(self._uow, tenant_id)
        self.plugins = SqlPluginRepo(self._uow, tenant_id)
        self.agent_additions = SqlAgentAdditionRepo(self._uow, tenant_id)
        self.skills = SqlSkillRepo(self._uow, tenant_id)
        self.model_providers = SqlModelProviderRepo(self._uow, tenant_id)
        self.usage = SqlUsageRepo(self._uow, tenant_id)
        self.credentials = SqlCredentialRepo(self._uow, tenant_id)
        self.oauth_flows = SqlOAuthFlowRepo(self._uow, tenant_id)
        self.oauth_clients = SqlOAuthClientRepo(self._uow, tenant_id)
        self.groups = SqlGroupRepo(self._uow, tenant_id)
        self.acl = SqlAclRepo(self._uow, tenant_id)
        self.shares = SqlShareRepo(self._uow, tenant_id)
        self.identity_tokens = SqlIdentityTokenRepo(self._uow, tenant_id)
        self.system = SqlSystemValueRepo(self._uow, tenant_id)
        self.schedules = SqlScheduleRepo(self._uow, tenant_id)
        self.tool_lists = SqlToolListRepo(self._uow, tenant_id)

    def transaction(self):  # -> AbstractAsyncContextManager[None]
        return self._uow.transaction()

    async def migrate(self) -> None:
        """Apply Alembic migrations up to head. On Postgres, processes starting together take turns (an
        advisory lock): one migrates, the others then find nothing to do."""
        if self._uow.engine.dialect.name == "sqlite":
            async with self._uow.engine.begin() as conn:
                await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            await asyncio.to_thread(upgrade_to_head, self.url)
            return
        async with self.startup_lock():
            await asyncio.to_thread(upgrade_to_head, self.url)

    @asynccontextmanager
    async def startup_lock(self) -> AsyncIterator[None]:
        """Held by one process at a time on Postgres (migrations, checkpoint tables); nothing on SQLite."""
        if self._uow.engine.dialect.name != "postgresql":
            yield
            return
        async with self._uow.engine.connect() as conn:
            # Try again until free instead of waiting in `pg_advisory_lock`: a waiting statement keeps a
            # transaction open, and the holder's `CREATE INDEX CONCURRENTLY` (checkpoint setup) waits for
            # every open transaction, so both would wait forever.
            while not await conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": STARTUP_LOCK}):
                await conn.commit()
                await asyncio.sleep(0.2)
            await conn.commit()
            try:
                yield
            finally:
                await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": STARTUP_LOCK})
                await conn.commit()

    def leader_lock(self, key: int) -> LeaderLock:
        return LeaderLock(self._uow.engine, key)

    async def pending_migrations(self) -> bool:
        """True when the database is behind the code's latest migration."""
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(_alembic_config(self.url)).get_current_head()
        async with self._uow.engine.connect() as conn:
            current = await conn.run_sync(lambda c: MigrationContext.configure(c).get_current_revision())
        return current != head

    async def close(self) -> None:
        await self._uow.engine.dispose()


def _alembic_config(url: str):
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def upgrade_to_head(url: str) -> None:
    from alembic import command

    command.upgrade(_alembic_config(url), "head")
