"""Compteur d'utilisation par jour (TASK-007.6, tableau de bord de l'employé). « erp » : un écran ERPCRM ouvert (le
battement de présence, toutes les 30 s) ; « app » : une ouverture de l'app du cellulaire. Hors du journal des
modifications (audit.SKIP_TABLES) : c'est de la mesure, pas une modification."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert


async def touch(db, user_id, channel: str) -> None:
    """+1 pour aujourd'hui (heure de l'entreprise). Ne fait pas le commit."""
    from app.core import clock
    from app.models.user import UserActivityDay
    now = datetime.now(timezone.utc)
    stmt = pg_insert(UserActivityDay).values(user_id=user_id, day=clock.today(), channel=channel, hits=1, last_at=now)
    stmt = stmt.on_conflict_do_update(index_elements=["user_id", "day", "channel"],
                                      set_={"hits": UserActivityDay.hits + 1, "last_at": now})
    await db.execute(stmt)
