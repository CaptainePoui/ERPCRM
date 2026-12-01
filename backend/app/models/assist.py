"""Assistance a distance (TASK-060, 2026-11-16) : un groupe MeshCentral par compagnie cliente, et les sessions ponctuelles
ouvertes par un code donne au telephone par le technicien."""
import uuid
from datetime import datetime, timezone
from sqlalchemy import String, DateTime, ForeignKey, Boolean, BigInteger, Integer
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from app.core.database import Base


class AssistGroup(Base):
    """Groupe d'appareils MeshCentral d'une compagnie : jamais partage entre deux clients (isolation)."""
    __tablename__ = "assist_groups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, unique=True)
    mesh_id: Mapped[str] = mapped_column(String(200), nullable=False)          # mesh/assist/...
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class AssistSession(Base):
    """Session ponctuelle. Etapes : en_attente (code cree) -> code_entre -> autorise (le client accepte) -> lance (agent
    temporaire demarre) -> connecte (l'agent est vu par le serveur) -> terminee ; ou expiree / refusee."""
    __tablename__ = "assist_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    portal_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("portal_users.id", ondelete="SET NULL"))
    # TASK-060 (2026-11-17) : session ouverte depuis la fiche d'un contact ou un ticket
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="SET NULL"), index=True)
    # Enregistrement video demande par le technicien ou par le client (l'application Simple IP filme l'ecran)
    record_wanted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    record_by: Mapped[str | None] = mapped_column(String(10))                # tech | client
    code: Mapped[str] = mapped_column(String(6), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="en_attente")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    computer_name: Mapped[str | None] = mapped_column(String(255))
    node_id: Mapped[str | None] = mapped_column(String(200))                  # node/assist/...
    code_entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class AssistRecording(Base):
    """Video (MP4) d'une session, filmee par l'application Simple IP chez le client (avec le curseur de la souris) et
    envoyee par morceaux. Fichier : storage/assist_recordings/<id>.mp4. Statut : en_cours -> pret (ou echec)."""
    __tablename__ = "assist_recordings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assist_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    started_by: Mapped[str | None] = mapped_column(String(10))               # tech | client
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="en_cours")
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
