import uuid
import enum
from datetime import date, datetime, timezone
from sqlalchemy import String, Boolean, Date, DateTime, Integer, Text, Enum as SAEnum, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.core.database import Base


class UserRole(str, enum.Enum):
    admin = "admin"
    manager = "manager"
    tech = "tech"
    billing = "billing"
    readonly = "readonly"


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(SAEnum(UserRole), nullable=False, default=UserRole.readonly)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Blocage après des mauvais mots de passe (TASK-001.1, core/login_guard.py)
    failed_logins: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    lock_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    banned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Derniere presence d'un ecran ERPCRM ouvert (battement toutes les 30 s, TASK-006.5) : sans presence depuis
    # 5 min, ses chronos de ticket se mettent en pause a l'heure de cette derniere presence.
    presence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Chemin de navigation (TASK-054, 2026-10-21) : derniers ecrans visites, garde sur le serveur pour que « Retour »
    # ramene ou on etait meme apres un rafraichissement ou sur un autre appareil (JSON : [{"path": ...}, ...])
    nav_trail: Mapped[str | None] = mapped_column(Text)
    # Privileges (TASK-007.4, 2026-10-25) : son profil, et ses exceptions par section ({section: "aucun"|"voir"|"modifier"})
    privilege_profile_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("privilege_profiles.id", ondelete="SET NULL"), nullable=True)
    # Poste téléphonique (Admin → Utilisateurs) : son téléphone sonne -> pop-up « appel entrant » ; « appeler » fait sonner
    # ce poste puis compose le numéro. voip_server_id = serveur VoIP (Admin → Intégrations) ; vide = le premier UCM.
    voip_extension: Mapped[str | None] = mapped_column(String(20), nullable=True)
    voip_server_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    privilege_overrides: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")


class UserActivityDay(Base):
    """Utilisation par jour (Philippe 2026-12-10, petit tableau de bord de l'employé : « le nombre de fois qu'il est rentré
    dans le gestionnaire… le nombre de fois qu'il a pris son application »). channel : « erp » (écran ERPCRM ouvert,
    battement de présence) ou « app » (ouverture de l'app du cellulaire). hits = battements (erp) ou ouvertures (app)."""
    __tablename__ = "user_activity_days"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    channel: Mapped[str] = mapped_column(String(8), primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
