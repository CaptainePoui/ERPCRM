"""Minutes de support incluses prises par un ticket (TASK-006.44).

Une ligne par facturation de ticket qui a utilisé des minutes incluses : combien, dans quel mois de la compagnie
(cycle mensuel qui commence le jour de sa facturation récurrente), et sur quelle facture (vide si tout le temps était
couvert : aucune facture). Sert au solde du mois et au rapport « Minutes incluses ».
"""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Integer
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TicketSupportMinutes(Base):
    __tablename__ = "ticket_support_minutes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    cycle_start: Mapped[date] = mapped_column(Date, nullable=False)
    cycle_end: Mapped[date] = mapped_column(Date, nullable=False)
    seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    allowance_minutes: Mapped[int] = mapped_column(Integer, nullable=False)     # minutes du mois au moment de la prise
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="SET NULL"))
    # Colonne de TASK-006.45, retirée le 2026-12-01 (mauvaise compréhension : le temps gratuit va sur la facture du
    # ticket, pas sur la facture mensuelle des services) ; jamais remplie, gardée vide.
    recurring_invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
