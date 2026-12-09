import uuid
from sqlalchemy import String, Text, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB, UUID
from app.core.database import Base


class Function(Base):
    __tablename__ = "functions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # TASK-002.18 : spécialisation du contact (pastille colorée) et onglets qu'elle apporte sur la fiche contact
    color: Mapped[str | None] = mapped_column(String(7))
    contact_tabs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    # TASK-017.4 : privilèges du portail que la pastille contact donne (invoices, devis, tickets, equipment, unlock, telephony)
    portal_perms: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")

    contact_company_functions: Mapped[list["ContactCompanyFunction"]] = relationship("ContactCompanyFunction", back_populates="function")
