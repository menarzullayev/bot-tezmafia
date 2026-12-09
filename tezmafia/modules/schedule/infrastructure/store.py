from __future__ import annotations

import logging

from sqlalchemy import select, text

from tezmafia.shared.infrastructure.db_dialect import _rowcount
from tezmafia.shared.infrastructure.db_models import Schedule, ScheduleSub
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class ScheduleStore(StoreBase):
    async def create_schedule(self, chat_id: int, at: float, created_by: int, name: str) -> int:
        async with self.session() as s:
            await s.execute(
                text(
                    "UPDATE schedules SET state = 'cancelled' WHERE chat_id = :c AND state IN ('pending', 'notified')"
                ),
                {"c": chat_id},
            )
            row = Schedule(chat_id=chat_id, at=at, created_by=created_by, creator_name=name[:128], state="pending")
            s.add(row)
            await s.commit()
            return row.id

    async def cancel_schedule(self, chat_id: int) -> bool:
        async with self.session() as s:
            res = await s.execute(
                text(
                    "UPDATE schedules SET state = 'cancelled' WHERE chat_id = :c AND state IN ('pending', 'notified')"
                ),
                {"c": chat_id},
            )
            await s.commit()
            return bool(_rowcount(res))

    async def subscribe(self, schedule_id: int, user_id: int) -> bool:
        async with self.session() as s:
            row = await s.get(Schedule, schedule_id)
            if not row or row.state not in ("pending", "notified"):
                return False
            await s.execute(
                text("INSERT OR IGNORE INTO schedule_subs (schedule_id, user_id) VALUES (:s, :u)"),
                {"s": schedule_id, "u": user_id},
            )
            await s.commit()
        return True

    async def open_schedules(self) -> list[Schedule]:
        async with self.session() as s:
            q = await s.execute(select(Schedule).where(Schedule.state.in_(("pending", "notified"))))
            return list(q.scalars())

    async def set_schedule_state(self, schedule_id: int, state: str) -> None:
        async with self.session() as s:
            await s.execute(text("UPDATE schedules SET state = :st WHERE id = :i"), {"st": state, "i": schedule_id})
            await s.commit()

    async def schedule_subscribers(self, schedule_id: int) -> list[int]:
        async with self.session() as s:
            q = await s.execute(select(ScheduleSub.user_id).where(ScheduleSub.schedule_id == schedule_id))
            return list(q.scalars())
