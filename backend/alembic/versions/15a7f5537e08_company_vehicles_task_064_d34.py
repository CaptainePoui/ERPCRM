"""company vehicles (TASK-064 D34)

Revision ID: 15a7f5537e08
Revises: b6570e194346
Create Date: 2026-12-10 12:54:05.923621

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '15a7f5537e08'
down_revision: Union[str, Sequence[str], None] = 'b6570e194346'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Additive : véhicules de compagnie, odomètre, liens au véhicule ; « Essence » réservée aux véhicules (D34)."""
    op.create_table(
        "company_vehicles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("plate", sa.String(20)),
        sa.Column("assigned_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), unique=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "vehicle_odometer",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("vehicle_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("company_vehicles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reading_date", sa.Date, nullable=False),
        sa.Column("km", sa.Integer, nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("vehicle_id", "reading_date", name="uq_vehicle_odometer_date"),
    )
    op.create_index("ix_vehicle_odometer_vehicle_id", "vehicle_odometer", ["vehicle_id"])
    op.add_column("mobile_trips", sa.Column("vehicle_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("company_vehicles.id", ondelete="SET NULL")))
    op.add_column("mobile_trips", sa.Column("km_corrected", sa.Float))
    op.create_index("ix_mobile_trips_vehicle_id", "mobile_trips", ["vehicle_id"])
    op.add_column("employee_expenses", sa.Column("vehicle_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("company_vehicles.id", ondelete="SET NULL")))
    op.add_column("employee_expense_categories", sa.Column("company_vehicle_only", sa.Boolean, nullable=False, server_default=sa.false()))
    # Philippe 2026-12-10 : « tu réserves la catégorie essence juste pour les employés qui ont les véhicules de compagnie »
    op.execute("UPDATE employee_expense_categories SET company_vehicle_only = true WHERE name = 'Essence'")


def downgrade() -> None:
    op.drop_column("employee_expense_categories", "company_vehicle_only")
    op.drop_column("employee_expenses", "vehicle_id")
    op.drop_index("ix_mobile_trips_vehicle_id", table_name="mobile_trips")
    op.drop_column("mobile_trips", "km_corrected")
    op.drop_column("mobile_trips", "vehicle_id")
    op.drop_index("ix_vehicle_odometer_vehicle_id", table_name="vehicle_odometer")
    op.drop_table("vehicle_odometer")
    op.drop_table("company_vehicles")
