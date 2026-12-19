import uuid
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import String, Text, Boolean, DateTime, Integer, ForeignKey, UniqueConstraint, Numeric
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.core.database import Base

TICKET_STATUSES = ["ouvert", "en_cours", "en_attente", "en_attente_client", "facture", "ferme"]


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    # Numero lisible du ticket (Numerotation des documents, type « ticket » ; 11000, 11001… depuis 2026-10-18)
    number: Mapped[str | None] = mapped_column(String(30), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    priority: Mapped[str] = mapped_column(String(20), default="normal")  # faible normal urgent critique
    status: Mapped[str] = mapped_column(String(20), default="ouvert")    # ouvert en_cours en_attente en_attente_client facture ferme

    invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)
    # TASK-006.30 : le technicien qui a cliqué « En attente d'une réponse », et l'heure où le client a répondu
    # (cloche de ce technicien jusqu'à ce qu'il ouvre le ticket)
    waiting_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    client_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # TASK-006.74 : heure du « En attente d'une réponse » ; sans réponse du client après N jours, la cloche le rappelle
    waiting_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # TASK-006.25 : bouton cliqué (attente / suivi / ferme) qui attend que Zéko ait écrit le texte du client ; le courriel
    # part et l'état change tout seuls ensuite (Philippe : « je ne veux pas avoir à cliquer plusieurs fois »)
    pending_summary_kind: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    pending_summary_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    pending_summary_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # TASK-006.33 : demande du client que Zeko regle (core/zeko_request.py) : {etat, action, valeurs, question, resultat...}
    zeko_request: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    is_billable: Mapped[bool] = mapped_column(Boolean, default=False)
    # TASK-006.72 : nouveau ticket ouvert par une réponse à un vieux ticket (fermé depuis plus de N jours, ou facturé),
    # ou séparé à la main d'un ticket ; « Ramener dans le Ticket-… » le refond dans celui-ci
    follows_ticket_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="SET NULL"), nullable=True, index=True)
    # TASK-006.58 : bouton PR actif -> les nouvelles périodes de chrono sont du temps PR (non facturable)
    pr_mode: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    # Service facture, choisi une fois pour tout le ticket (TASK-006.5, 2026-10-17) -- plus de service par note.
    catalogue_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True)
    # Temps deja facture (secondes) : un ticket rouvert ne facture que le temps ajoute depuis.
    invoiced_seconds: Mapped[int] = mapped_column(Integer, default=0)
    # TASK-006.48 : temps offert déjà montré sur une facture du ticket (un ticket rouvert ne remontre pas l'ancien cadeau)
    invoiced_offered_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # TASK-006.61 : temps RP déjà montré (à 0 $) sur une facture du ticket
    invoiced_pr_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # Brouillon du message en cours, garde cote serveur (survit a un rechargement, suit l'appareil).
    draft_message: Mapped[str | None] = mapped_column(Text)

    # Lien vers le RDV Google Calendar qui a cree ce ticket automatiquement (TASK-015.15).
    # Plus lu ni ecrit depuis TASK-015.21 (2026-11-20) : les RDV d'un ticket vivent dans `appointments` (ticket_id),
    # plusieurs par ticket ; la migration y a recopie celui-ci. Colonne gardee pour la trace.
    google_calendar_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # TASK-047.12 : heure du RDV (Google Agenda) ; la cloche ignore le ticket tant qu'elle n'est pas passée
    # Heure du prochain RDV a venir du ticket (sinon du dernier passe) : recalculee par core/ticket_appointments.py
    rdv_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    google_calendar_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    company: Mapped["Company"] = relationship("Company")
    contact: Mapped["Contact | None"] = relationship("Contact")
    assigned_to: Mapped["User | None"] = relationship("User", foreign_keys=[assigned_to_id])
    catalogue_item: Mapped["CatalogueItem | None"] = relationship("CatalogueItem")
    messages: Mapped[list["TicketMessage"]] = relationship("TicketMessage", back_populates="ticket", cascade="all, delete-orphan", order_by="TicketMessage.created_at")
    periods: Mapped[list["TicketTimePeriod"]] = relationship("TicketTimePeriod", back_populates="ticket", cascade="all, delete-orphan", order_by="TicketTimePeriod.started_at")
    adjustments: Mapped[list["TicketTimeAdjustment"]] = relationship("TicketTimeAdjustment", back_populates="ticket", cascade="all, delete-orphan", order_by="TicketTimeAdjustment.created_at")
    extra_lines: Mapped[list["TicketLine"]] = relationship("TicketLine", back_populates="ticket", cascade="all, delete-orphan", order_by="TicketLine.sort_order")
    external_refs: Mapped[list["TicketExternalRef"]] = relationship("TicketExternalRef", cascade="all, delete-orphan", order_by="TicketExternalRef.created_at")
    # TASK-015.21 : les autres personnes qui suivent le ticket (le contact principal reste contact_id)
    followers: Mapped[list["TicketContact"]] = relationship("TicketContact", back_populates="ticket", cascade="all, delete-orphan", order_by="TicketContact.created_at")


class TicketContact(Base):
    """TASK-015.21 (Philippe 2026-11-20) : un contact de plus sur le ticket (Victor en plus de Joanne) ; il recoit les
    courriels du ticket en copie et sa reponse entre dans le meme ticket."""
    __tablename__ = "ticket_contacts"
    __table_args__ = (UniqueConstraint("ticket_id", "contact_id", name="uq_ticket_contact"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="followers")
    contact: Mapped["Contact"] = relationship("Contact")


class TicketMessage(Base):
    """Un message de la conversation du ticket (TASK-006.5) : texte libre + images, horodate, sans temps attache.
    author_kind : tech (utilisateur ERPCRM), client (reponse courriel), systeme (evenement)."""
    __tablename__ = "ticket_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    author_kind: Mapped[str] = mapped_column(String(20), default="tech")
    # TASK-015.21 : quel contact du ticket a ecrit (reponse courriel) -- plusieurs contacts peuvent repondre
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text, default="")
    # TASK-006.25 : ce que le client voit d'un message du technicien, réécrit par Zéko (client_text_ai) puis relu ou
    # corrigé par le technicien (client_text). État : a_faire, pret, vide (rien pour le client), erreur ; NULL = jamais demandé.
    client_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_text_ai: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_text_state: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    # TASK-006.72 : cette réponse du client a rouvert le ticket ; son état d'avant (ferme, facture) pour le remettre
    # si le message est sorti dans un nouveau ticket
    reopened_from: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # TASK-006.77 : réponse reçue par courriel -> le courriel gardé dans la boîte des tickets (ses pièces jointes)
    mail_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("mail_messages.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="messages")
    user: Mapped["User | None"] = relationship("User")
    contact: Mapped["Contact | None"] = relationship("Contact")
    attachments: Mapped[list["TicketAttachment"]] = relationship("TicketAttachment", back_populates="message", cascade="all, delete-orphan", order_by="TicketAttachment.created_at")


class TicketAttachment(Base):
    """Image (ou fichier) collee dans un message ; fichier dans storage/ticket_attachments/<id>.<ext>."""
    __tablename__ = "ticket_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ticket_messages.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    original_name: Mapped[str | None] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    message: Mapped["TicketMessage"] = relationship("TicketMessage", back_populates="attachments")


class TicketTimePeriod(Base):
    """Une periode de chrono d'un technicien sur un ticket (heures ecrites par le serveur seulement).
    En cours tant que ended_at est NULL. Plusieurs tickets peuvent tourner en meme temps (choix du technicien)."""
    __tablename__ = "ticket_time_periods"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Pourquoi elle s'est arretee : pause, fermeture, autre_ticket (pause choisie au demarrage d'un autre), attente_client
    stop_source: Mapped[str | None] = mapped_column(String(30))
    # TASK-006.58 : « travail » ou « pr » (relations publiques : questions, prévente — jamais facturé, compté pour les statistiques)
    kind: Mapped[str] = mapped_column(String(10), default="travail", server_default="travail", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="periods")
    user: Mapped["User | None"] = relationship("User")


class TicketTimeAdjustment(Base):
    """Trace de chaque correction du temps total (clic sur le chrono) ou de temps offert : avant/apres, qui, quand, pourquoi.
    kind : correction (change le temps du ticket) | offert (temps retire de la facture, le temps travaille reste)."""
    __tablename__ = "ticket_time_adjustments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="correction")
    before_seconds: Mapped[int] = mapped_column(Integer, default=0)
    after_seconds: Mapped[int] = mapped_column(Integer, default=0)
    delta_seconds: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="adjustments")
    user: Mapped["User | None"] = relationship("User")


class TicketLine(Base):
    """TASK-006.62 (Philippe 2026-12-15 : « je veux pouvoir indiquer où inscrire d'autres affaires … des droits d'auteur de
    parole à inscrire dedans ») : article ajouté au ticket (catalogue ou libre), mis sur la facture à la fermeture avec le
    temps. invoice_id vide = pas encore facturé (modifiable) ; rempli = déjà sur cette facture (on le change là)."""
    __tablename__ = "ticket_lines"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    catalogue_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    qty: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("1"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="extra_lines")


class TicketExternalRef(Base):
    """TASK-006.71 (Philippe 2026-12-15) : billet ouvert pour CE ticket dans le système de billets d'un autre (ScopServ :
    « Billet #12403 », Zoho Desk). Leurs courriels avec « #12403 » entrent dans ce ticket ; nos courriels du ticket
    portent leur numéro, leur répondent (In-Reply-To) et vont aussi à leur adresse. Un numéro par domaine."""
    __tablename__ = "ticket_external_refs"
    __table_args__ = (UniqueConstraint("domain", "ref", name="uq_ticket_external_refs_domain_ref"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(255), nullable=False)        # scopserv.com
    ref: Mapped[str] = mapped_column(String(50), nullable=False)            # 12403
    label: Mapped[str] = mapped_column(String(100), nullable=False)         # Billet #12403
    address: Mapped[str | None] = mapped_column(String(255))                # service@scopserv.com (leur système)
    message_id: Mapped[str | None] = mapped_column(String(500))             # leur accusé : nos réponses y répondent
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
