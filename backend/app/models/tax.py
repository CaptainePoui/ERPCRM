import uuid
from decimal import Decimal
from datetime import datetime, date, timezone
from sqlalchemy import String, Text, Date, DateTime, Numeric, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from app.core.database import Base


class TaxAdjustment(Base):
    """Ajustement fiscal (TASK-043) : s'ajoute a la taxe nette de la periode qui contient sa date.
    Montants signes : negatif = reduit la taxe a remettre (ex. CTI/RTI saisis a la main tant que
    le module Depenses n'existe pas), positif = l'augmente."""
    __tablename__ = "tax_adjustments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    adjustment_date: Mapped[date] = mapped_column(Date, nullable=False)
    # cti_rti | creance_irrecouvrable | correction | autre
    category: Mapped[str] = mapped_column(String(30), nullable=False, default="autre")
    tps_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tvq_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    description: Mapped[str | None] = mapped_column(Text)
    # TASK-044.5 : « document découvert après coup » -> le document dont viennent ces taxes (compté une seule fois)
    doc_kind: Mapped[str | None] = mapped_column(String(20))      # bill | expense | vendor_credit
    doc_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class TaxPayment(Base):
    """Versement a Revenu Quebec (ou remboursement recu, montants negatifs) pour une periode de declaration."""
    __tablename__ = "tax_payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    tps_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tvq_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    method: Mapped[str | None] = mapped_column(String(50))
    reference: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    # TASK-043.1 : tps_tvq | impot_societe | das | autre ; amount = part qui paie ce qui etait du (impot,
    # retenues) ; penalty_amount = penalites et interets (versement au-dela du du -- non deductibles)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="tps_tvq", server_default="tps_tvq")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0")
    penalty_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0")
    bank_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("bank_transactions.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class TaxObligation(Base):
    """Montant reellement declare / cotise pour une periode (TASK-043.1) : TPS et TVQ d'un trimestre,
    impot d'une annee, retenues d'un mois. Sert a separer, dans un versement, ce qui paie le du et ce
    qui est penalites et interets. Saisi par Philippe depuis ses avis (Revenu Quebec, ARC)."""
    __tablename__ = "tax_obligations"
    __table_args__ = (UniqueConstraint("kind", "period_start", "period_end", name="uq_tax_obligations_period"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    tps_due: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tvq_due: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    amount_due: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))



class TaxDeclaration(Base):
    """Moment où une période a été déclarée (TASK-044.5) : un document d'achat daté dans cette période mais saisi APRÈS
    est « découvert après coup » ; ses taxes se réclament (ou se remettent) dans la période ouverte."""
    __tablename__ = "tax_declarations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    declared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    how: Mapped[str] = mapped_column(String(20), nullable=False, default="manuel")


class GovCredit(Base):
    """Credit au dossier chez le gouvernement (TASK-043.8, Philippe 2026-11-13 : « il me faut un credit pour que la balance
    marche, il faut debit et credit »). Un mouvement par ligne, par dossier (type + partie TPS/TVQ) :
      + : trop-paye garde par Revenu Quebec (part d'un retrait qui ne paie aucune periode) ;
      - : credit utilise sur une periode (un TaxPayment « Credit au dossier », tax_payment_id) ou rembourse par un depot.
    Solde du dossier = somme des montants. Supprimer le versement ou le paiement d'origine supprime le mouvement (CASCADE)."""
    __tablename__ = "gov_credit_entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)            # tps_tvq | impot_societe | das | autre
    part: Mapped[str | None] = mapped_column(String(5))                      # tps | tvq (seulement pour tps_tvq)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    bank_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("bank_transactions.id", ondelete="CASCADE"))
    tax_payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tax_payments.id", ondelete="CASCADE"))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
