import uuid
from sqlalchemy import Boolean, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from app.core.database import Base


class ContactCompany(Base):
    __tablename__ = "contact_companies"
    __table_args__ = (UniqueConstraint("contact_id", "company_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Téléphone bureau du contact = LIEN vers un numéro de la compagnie (Philippe 2026-11-19 : « je ne veux pas de copie,
    # je veux des liens ; s'il y en a plusieurs c'est un menu déroulant ») : vide = son « Téléphone bureau » principal,
    # sinon un numéro de ses Coordonnées (communication_channels, type phone).
    office_phone_channel_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("communication_channels.id", ondelete="SET NULL"), nullable=True)

    contact: Mapped["Contact"] = relationship("Contact", back_populates="contact_companies")
    company: Mapped["Company"] = relationship("Company", back_populates="contact_companies")
    office_phone_channel: Mapped["CommunicationChannel | None"] = relationship("CommunicationChannel")
    functions: Mapped[list["ContactCompanyFunction"]] = relationship("ContactCompanyFunction", back_populates="contact_company", cascade="all, delete-orphan")


class ContactCompanyFunction(Base):
    __tablename__ = "contact_company_functions"
    __table_args__ = (UniqueConstraint("contact_company_id", "function_id"),)

    contact_company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contact_companies.id", ondelete="CASCADE"), primary_key=True)
    function_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("functions.id", ondelete="CASCADE"), primary_key=True)

    contact_company: Mapped["ContactCompany"] = relationship("ContactCompany", back_populates="functions")
    function: Mapped["Function"] = relationship("Function", back_populates="contact_company_functions")
