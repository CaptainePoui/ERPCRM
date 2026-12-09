import uuid
from datetime import datetime, timezone
from sqlalchemy import String, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class TelephonyDraft(Base):
    """Brouillon du constructeur de configuration téléphonique -- TASK-063 étape 3.

    Une ligne par compagnie : la LISTE des changements proposés (jamais une copie de la configuration, qui vit dans
    SIPV). Rien ne change pour les appels avant « Appliquer » (SIPV vérifie les règles et écrit tout d'un coup).
    Un seul brouillon par compagnie, modifié par celui qui tient le verrou d'édition (TelephonyLock) ; un technicien
    qui prend le contrôle continue le même brouillon (Philippe, 2026-12-06).
    """
    __tablename__ = "telephony_drafts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, unique=True)
    # [{"op": "set"|"remove", "owner_kind", "owner_id", "slot", "target_type"?, "target_value"?}]
    edits: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    updated_by_type: Mapped[str | None] = mapped_column(String(10))   # "tech" | "client"
    updated_by_label: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
