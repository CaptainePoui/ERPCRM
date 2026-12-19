"""App mobile des employés (TASK-064, 2026-12-09) : sessions du téléphone, plusieurs employés par ticket,
déplacements (points GPS), dépenses des employés (kilométrage et reçus), taux ARC + bonus Simple IP, journal.
Voir DECISIONS_APP_MOBILE.md (D2, D4, D6-D9, D12)."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (Boolean, Date, DateTime, Float, ForeignKey, Integer, Numeric, String, Text,
                        UniqueConstraint, Index)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _now():
    return datetime.now(timezone.utc)


class MobileSession(Base):
    """Jeton de renouvellement d'un téléphone (haché). Renouvelé à chaque usage, révoqué à la déconnexion."""
    __tablename__ = "mobile_sessions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    device: Mapped[str | None] = mapped_column(String(255))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MobilePrivacyConsent(Base):
    """Loi 25 : l'employé a lu et accepté l'avis sur le GPS (une fois par version de l'avis)."""
    __tablename__ = "mobile_privacy_consents"
    __table_args__ = (UniqueConstraint("user_id", "version", name="uq_mobile_consent_user_version"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TicketAssignee(Base):
    """Plusieurs employés sur un ticket (D4). tickets.assigned_to_id reste en place pour le web : assignés réels =
    cette table ∪ assigned_to_id."""
    __tablename__ = "ticket_assignees"
    __table_args__ = (UniqueConstraint("ticket_id", "user_id", name="uq_ticket_assignee"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class KmRateCra(Base):
    """taux_km_arc : allocation raisonnable de l'ARC pour une année (2 paliers)."""
    __tablename__ = "km_rates_cra"
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    rate_tier1: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    rate_tier2: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    tier1_limit_km: Mapped[int] = mapped_column(Integer, nullable=False, default=5000, server_default="5000")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class KmBonus(Base):
    """bonus_km_simple_ip : bonus en $/km ajouté au taux ARC (aux deux paliers), à partir d'une date."""
    __tablename__ = "km_bonus"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    bonus_per_km: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EmployeeExpenseCategory(Base):
    """Catégorie d'un reçu d'employé, reliée à une catégorie comptable des Achats (utilisée au remboursement, D7/D9)."""
    __tablename__ = "employee_expense_categories"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    accounting_category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("expense_categories.id", ondelete="SET NULL"))
    # Seulement pour les employés qui ont un véhicule de compagnie (D34 : « Essence » ; le taux ARC couvre l'essence de l'auto perso)
    company_vehicle_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MobileTrip(Base):
    """Un déplacement démarré volontairement par l'employé (le GPS ne sert que pendant un déplacement)."""
    __tablename__ = "mobile_trips"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="rapide")      # ticket | client | rapide
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="en_cours")  # en_cours | termine
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    start_lat: Mapped[float | None] = mapped_column(Float)
    start_lon: Mapped[float | None] = mapped_column(Float)
    start_label: Mapped[str | None] = mapped_column(Text)
    dest_label: Mapped[str | None] = mapped_column(Text)
    dest_lat: Mapped[float | None] = mapped_column(Float)
    dest_lon: Mapped[float | None] = mapped_column(Float)
    dest_unit: Mapped[str | None] = mapped_column(Text)              # suite/bureau/local, montré à la navigation (TASK-064.6)
    motive: Mapped[str | None] = mapped_column(String(20))           # ticket_client | livraison | materiel | autre
    motive_other: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    gps_km: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    estimated_km: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")  # partie estimée (trous)
    gaps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")         # [{debut, fin, km}]
    client_ref: Mapped[str | None] = mapped_column(String(64), unique=True)   # identifiant créé sur le téléphone (hors-ligne)
    # Véhicule de compagnie (D34) : le déplacement est une ligne du registre du véhicule, sans dépense ni remboursement
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("company_vehicles.id", ondelete="SET NULL"), index=True)
    km_corrected: Mapped[float | None] = mapped_column(Float)                 # correction à la main (registre du véhicule)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    points: Mapped[list["MobileTripPoint"]] = relationship("MobileTripPoint", cascade="all, delete-orphan",
                                                          order_by="MobileTripPoint.recorded_at", lazy="noload")


class MobileTripPoint(Base):
    __tablename__ = "mobile_trip_points"
    __table_args__ = (UniqueConstraint("trip_id", "recorded_at", name="uq_trip_point_time"),
                      Index("ix_trip_points_trip_time", "trip_id", "recorded_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trip_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("mobile_trips.id", ondelete="CASCADE"), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)
    accuracy: Mapped[float | None] = mapped_column(Float)
    speed: Mapped[float | None] = mapped_column(Float)          # m/s, donné par le téléphone
    estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class EmployeeExpense(Base):
    """Dépense d'un employé : kilométrage (d'un déplacement) ou reçu. Jamais refacturée au client ; le lien
    client/ticket sert au suivi interne seulement. Statut : active | retiree | remboursee ; seule une retirée peut être
    supprimée pour de bon par l'administrateur (DELETE /mobile/admin/expenses/{id}, 2026-12-11)."""
    __tablename__ = "employee_expenses"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("company_vehicles.id", ondelete="SET NULL"))  # essence d'un véhicule (D34)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)                    # km | recu
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="active", index=True)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))   # total de la dépense
    reimbursable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # False = carte de l'entreprise
    # --- kilométrage
    trip_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("mobile_trips.id", ondelete="SET NULL"), unique=True)
    km_gps: Mapped[float | None] = mapped_column(Float)
    km_corrected: Mapped[float | None] = mapped_column(Float)          # correction à la main (le GPS reste gardé)
    km_tier1: Mapped[float | None] = mapped_column(Float)              # km comptés au palier 1 / 2
    km_tier2: Mapped[float | None] = mapped_column(Float)
    rate_year: Mapped[int | None] = mapped_column(Integer)
    rate_cra_tier1: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    rate_cra_tier2: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    rate_bonus: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    rate_total_tier1: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    rate_total_tier2: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    rate_to_confirm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # --- reçu
    category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_expense_categories.id", ondelete="SET NULL"))
    vendor: Mapped[str | None] = mapped_column(String(255))
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    tps: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    tvq: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    receipt_path: Mapped[str | None] = mapped_column(Text)              # backend/storage/mobile_receipts (jamais public)
    receipt_mime: Mapped[str | None] = mapped_column(String(100))
    read_status: Mapped[str | None] = mapped_column(String(12))         # a_lire | lecture | lu | echec | manuel
    read_result: Mapped[dict | None] = mapped_column(JSONB)              # lecture de Zéko (champs, champs non lus, vérifications)
    read_error: Mapped[str | None] = mapped_column(Text)
    confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")  # reçu vérifié par l'employé
    # --- retrait / remboursement
    removed_reason: Mapped[str | None] = mapped_column(Text)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    reimbursed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reimbursed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    accounting_expense_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("expenses.id", ondelete="SET NULL"))
    client_ref: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    category: Mapped["EmployeeExpenseCategory | None"] = relationship("EmployeeExpenseCategory", lazy="selectin")


class EmployeeExpenseLog(Base):
    """Journal : qui, quand, quoi (création, correction, retrait, annulation, remboursement, recalcul)."""
    __tablename__ = "employee_expense_log"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    expense_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_expenses.id", ondelete="CASCADE"), index=True)
    trip_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("mobile_trips.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class CompanyVehicle(Base):
    """Véhicule de compagnie (D34, Philippe 2026-12-10). Confié à un employé : ses déplacements vont au registre du
    véhicule (km d'affaires, pas de remboursement au km) et il peut entrer l'essence en reçu."""
    __tablename__ = "company_vehicles"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    plate: Mapped[str | None] = mapped_column(String(20))
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class VehicleOdometer(Base):
    """Relevé de l'odomètre (au début de chaque mois) : km totaux - km d'affaires = km personnels (avantage imposable)."""
    __tablename__ = "vehicle_odometer"
    __table_args__ = (UniqueConstraint("vehicle_id", "reading_date", name="uq_vehicle_odometer_date"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vehicle_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("company_vehicles.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    reading_date: Mapped[date] = mapped_column(Date, nullable=False)
    km: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MobileSipAccount(Base):
    """Poste SIP de l'app mobile (TASK-064 point 2) : le poste et son mot de passe SIP (chiffré, core/crypto), entrés par
    l'administrateur dans ERPCRM (Admin › Utilisateurs). Le téléphone s'enregistre au serveur VoIP par le relais WebSocket d'ERPCRM (/mobile/sip-ws)."""
    __tablename__ = "mobile_sip_accounts"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    extension: Mapped[str] = mapped_column(String(20), nullable=False)
    password_enc: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
