"""TASK-064 app mobile : sessions, avis Loi 25, plusieurs employés par ticket, déplacements, points GPS, dépenses des
employés, catégories, taux ARC, bonus Simple IP, journal. Additive seulement (nouvelles tables) ; réversible.

Données : copie des assignés actuels (tickets.assigned_to_id) dans ticket_assignees ; catégories des reçus reliées aux
catégories comptables existantes (par nom) ; taux ARC 2025 (0,72 $ / 0,66 $, limite 5 000 km).

Revision ID: fbd9215c739e
Revises: 0f481ecd9162
Create Date: 2026-12-09 19:46:58.981875
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = 'fbd9215c739e'
down_revision: Union[str, Sequence[str], None] = '0f481ecd9162'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)
NOW = sa.text("now()")


def _id():
    return sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _fk(name, target, nullable=True, ondelete="SET NULL", **kw):
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable, **kw)


def upgrade() -> None:
    op.create_table(
        "mobile_sessions", _id(),
        _fk("user_id", "users.id", nullable=False, ondelete="CASCADE", index=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("device", sa.String(255)),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("revoked_at", TS), sa.Column("last_used_at", TS),
        sa.Column("created_at", TS, server_default=NOW),
    )
    op.create_table(
        "mobile_privacy_consents", _id(),
        _fk("user_id", "users.id", nullable=False, ondelete="CASCADE", index=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("accepted_at", TS, server_default=NOW),
        sa.UniqueConstraint("user_id", "version", name="uq_mobile_consent_user_version"),
    )
    op.create_table(
        "ticket_assignees", _id(),
        _fk("ticket_id", "tickets.id", nullable=False, ondelete="CASCADE", index=True),
        _fk("user_id", "users.id", nullable=False, ondelete="CASCADE", index=True),
        sa.Column("created_at", TS, server_default=NOW),
        sa.UniqueConstraint("ticket_id", "user_id", name="uq_ticket_assignee"),
    )
    op.create_table(
        "km_rates_cra",
        sa.Column("year", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("rate_tier1", sa.Numeric(6, 4), nullable=False),
        sa.Column("rate_tier2", sa.Numeric(6, 4), nullable=False),
        sa.Column("tier1_limit_km", sa.Integer, nullable=False, server_default="5000"),
        sa.Column("updated_at", TS, server_default=NOW),
    )
    op.create_table(
        "km_bonus", _id(),
        sa.Column("effective_date", sa.Date, nullable=False, unique=True),
        sa.Column("bonus_per_km", sa.Numeric(6, 4), nullable=False),
        sa.Column("created_at", TS, server_default=NOW),
    )
    op.create_table(
        "employee_expense_categories", _id(),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        _fk("accounting_category_id", "expense_categories.id"),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("created_at", TS, server_default=NOW),
    )
    op.create_table(
        "mobile_trips", _id(),
        _fk("user_id", "users.id", nullable=False, ondelete="CASCADE", index=True),
        _fk("company_id", "companies.id"), _fk("ticket_id", "tickets.id"),
        sa.Column("kind", sa.String(20), nullable=False, server_default="rapide"),
        sa.Column("status", sa.String(12), nullable=False, server_default="en_cours"),
        sa.Column("started_at", TS, nullable=False, server_default=NOW),
        sa.Column("ended_at", TS),
        sa.Column("start_lat", sa.Float), sa.Column("start_lon", sa.Float), sa.Column("start_label", sa.Text),
        sa.Column("dest_label", sa.Text), sa.Column("dest_lat", sa.Float), sa.Column("dest_lon", sa.Float),
        sa.Column("motive", sa.String(20)), sa.Column("motive_other", sa.Text), sa.Column("note", sa.Text),
        sa.Column("gps_km", sa.Float, nullable=False, server_default="0"),
        sa.Column("estimated_km", sa.Float, nullable=False, server_default="0"),
        sa.Column("gaps", JSONB, nullable=False, server_default="[]"),
        sa.Column("client_ref", sa.String(64), unique=True),
        sa.Column("created_at", TS, server_default=NOW), sa.Column("updated_at", TS, server_default=NOW),
    )
    op.create_table(
        "mobile_trip_points",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        _fk("trip_id", "mobile_trips.id", nullable=False, ondelete="CASCADE"),
        sa.Column("recorded_at", TS, nullable=False),
        sa.Column("lat", sa.Float, nullable=False), sa.Column("lon", sa.Float, nullable=False),
        sa.Column("accuracy", sa.Float), sa.Column("speed", sa.Float),
        sa.Column("estimated", sa.Boolean, nullable=False, server_default="false"),
        sa.UniqueConstraint("trip_id", "recorded_at", name="uq_trip_point_time"),
    )
    op.create_index("ix_trip_points_trip_time", "mobile_trip_points", ["trip_id", "recorded_at"])
    op.create_table(
        "employee_expenses", _id(),
        _fk("user_id", "users.id", nullable=False, ondelete="CASCADE", index=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="active", index=True),
        sa.Column("expense_date", sa.Date, nullable=False, index=True),
        _fk("company_id", "companies.id"), _fk("ticket_id", "tickets.id"),
        sa.Column("note", sa.Text),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("reimbursable", sa.Boolean, nullable=False, server_default="true"),
        _fk("trip_id", "mobile_trips.id", unique=True),
        sa.Column("km_gps", sa.Float), sa.Column("km_corrected", sa.Float),
        sa.Column("km_tier1", sa.Float), sa.Column("km_tier2", sa.Float),
        sa.Column("rate_year", sa.Integer),
        sa.Column("rate_cra_tier1", sa.Numeric(6, 4)), sa.Column("rate_cra_tier2", sa.Numeric(6, 4)),
        sa.Column("rate_bonus", sa.Numeric(6, 4)),
        sa.Column("rate_total_tier1", sa.Numeric(6, 4)), sa.Column("rate_total_tier2", sa.Numeric(6, 4)),
        sa.Column("rate_to_confirm", sa.Boolean, nullable=False, server_default="false"),
        _fk("category_id", "employee_expense_categories.id"),
        sa.Column("vendor", sa.String(255)),
        sa.Column("subtotal", sa.Numeric(12, 2)), sa.Column("tps", sa.Numeric(12, 2)), sa.Column("tvq", sa.Numeric(12, 2)),
        sa.Column("receipt_path", sa.Text), sa.Column("receipt_mime", sa.String(100)),
        sa.Column("read_status", sa.String(12)), sa.Column("read_result", JSONB), sa.Column("read_error", sa.Text),
        sa.Column("confirmed", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("removed_reason", sa.Text), sa.Column("removed_at", TS), _fk("removed_by", "users.id"),
        sa.Column("reimbursed_at", TS), _fk("reimbursed_by", "users.id"),
        _fk("accounting_expense_id", "expenses.id"),
        sa.Column("client_ref", sa.String(64), unique=True),
        sa.Column("created_at", TS, server_default=NOW), sa.Column("updated_at", TS, server_default=NOW),
    )
    op.create_table(
        "employee_expense_log", _id(),
        _fk("expense_id", "employee_expenses.id", ondelete="CASCADE", index=True),
        _fk("trip_id", "mobile_trips.id", ondelete="CASCADE", index=True),
        _fk("user_id", "users.id"),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("details", JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", TS, server_default=NOW, index=True),
    )

    # Données initiales
    op.execute("""INSERT INTO ticket_assignees (ticket_id, user_id)
                  SELECT id, assigned_to_id FROM tickets WHERE assigned_to_id IS NOT NULL""")
    for i, (name, acc) in enumerate([
        ("Repas / représentation client", "Repas et divertissements"),
        ("Matériel / quincaillerie", "Coût des marchandises vendues"),
        ("Outils", "Mobilier et équipement"),
        ("Essence", "Dépenses de carburant/kilométrage"),
        ("Stationnement", "Frais de déplacement"),
        ("Autre", "Autres frais"),
    ]):
        op.execute(sa.text(
            "INSERT INTO employee_expense_categories (name, accounting_category_id, sort_order) "
            "VALUES (:n, (SELECT id FROM expense_categories WHERE name = :a LIMIT 1), :o)").bindparams(n=name, a=acc, o=i))
    op.execute("INSERT INTO km_rates_cra (year, rate_tier1, rate_tier2, tier1_limit_km) VALUES (2025, 0.72, 0.66, 5000)")


def downgrade() -> None:
    for t in ("employee_expense_log", "employee_expenses", "mobile_trip_points", "mobile_trips",
              "employee_expense_categories", "km_bonus", "km_rates_cra", "ticket_assignees",
              "mobile_privacy_consents", "mobile_sessions"):
        op.drop_table(t)
