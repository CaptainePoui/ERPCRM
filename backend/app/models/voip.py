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


class VoipCallLog(Base):
    """Derniers appels reçus sur le poste d'un utilisateur (TASK-012.5) : une ligne par appel (pas par appareil qui
    sonne), écrite quand le poste se met à sonner. Sert à « Ajouter ce numéro à un contact » après l'appel. Le contact
    et la compagnie sont recalculés à la lecture (un numéro ajouté ensuite est reconnu tout de suite)."""
    __tablename__ = "voip_call_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    extension: Mapped[str] = mapped_column(String(20), nullable=False)
    caller_num: Mapped[str | None] = mapped_column(String(40))
    caller_name: Mapped[str | None] = mapped_column(String(120))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    # 2026-12-12 (Philippe : historique des appels sous le clavier de l'app, « voir ce que j'ai composé ») : « in » = reçu
    # (caller_num = qui appelait), « out » = fait par l'app (caller_num = le numéro composé), noté par le relais SIP
    direction: Mapped[str] = mapped_column(String(3), nullable=False, default="in", server_default="in")
