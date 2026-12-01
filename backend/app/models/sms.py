"""Textos envoyés et reçus (TASK-047.21, Philippe 2026-11-19 : « une place de texto un peu comme courriel… le fil des
textos quand je m'en vais dans les contacts »). Copie locale des messages du fournisseur (ScopChat) : lus toutes les
minutes par core/sms_sync.py, reliés au contact / à la compagnie par le numéro."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SmsMessage(Base):
    __tablename__ = "sms_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(30), nullable=False, default="scopchat")
    provider_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)     # id du message chez le fournisseur
    conversation_id: Mapped[str | None] = mapped_column(String(100), index=True)          # « interaction » ScopChat
    direction: Mapped[str] = mapped_column(String(3), nullable=False)                     # in / out
    number: Mapped[str] = mapped_column(String(20), nullable=False, index=True)           # l'autre personne, +1XXXXXXXXXX
    channel_number: Mapped[str | None] = mapped_column(String(20))                        # notre numéro
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    media_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    media: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))          # adresses des photos/fichiers chez le fournisseur (lues avec la connexion)
    status: Mapped[str | None] = mapped_column(String(30))
    sent_by: Mapped[str | None] = mapped_column(String(150))                              # qui l'a écrit (sortant)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))             # entrant lu dans ERPCRM
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
