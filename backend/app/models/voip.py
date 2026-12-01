"""Appels qui sonnent en ce moment sur le poste d'un utilisateur (pop-up « appel entrant »). Écrit par core/voip_calls.py
(lecture du serveur VoIP chaque seconde) : une ligne quand le poste se met à sonner, retirée quand il arrête. La table
sert de relais entre la tâche de fond et les écrans (mise à jour en direct par le nom de la table)."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class VoipRinging(Base):
    __tablename__ = "voip_ringing"
    __table_args__ = (UniqueConstraint("user_id", "channel", name="uq_voip_ringing_user_channel"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    server_id: Mapped[str] = mapped_column(String(36), nullable=False)
    extension: Mapped[str] = mapped_column(String(20), nullable=False)
    channel: Mapped[str] = mapped_column(String(120), nullable=False)          # canal du poste qui sonne (chez le serveur)
    caller_num: Mapped[str | None] = mapped_column(String(40))
    caller_name: Mapped[str | None] = mapped_column(String(120))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"))
    company_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
