"""TASK-006.61 : minutes RP d'un ticket montrées sur la facture (article « Relations publiques (RP) » à 0 $)

Revision ID: b00d3020388d
Revises: 6d7ffdaf8035
Create Date: 2026-12-15

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b00d3020388d'
down_revision: Union[str, Sequence[str], None] = '6d7ffdaf8035'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ITEM_ID = '6fdbcafa-1d49-4a0e-81ab-7722fae1e5b9'
NAME = 'Relations publiques (RP)'
DESCRIPTION = ("Chez Simple IP, le temps passé à répondre à vos questions, à vous conseiller et à vous aider à choisir "
               "la bonne solution vous est offert. Un client bien informé fait de meilleurs choix, et une bonne relation "
               "commence par une bonne conversation. Ces minutes sont indiquées pour que vous sachiez qu'on les a prises "
               "avec plaisir : elles ne vous sont pas facturées.")


def upgrade() -> None:
    op.add_column('tickets', sa.Column('invoiced_pr_seconds', sa.Integer(), server_default='0', nullable=False))
    op.get_bind().execute(sa.text(
        "INSERT INTO catalogue_items (id, name, type, price, currency, is_active, description, gives_support_minutes, created_at) "
        "VALUES (:id, :name, 'service', 0, 'CAD', true, :descr, false, now())"), {'id': ITEM_ID, 'name': NAME, 'descr': DESCRIPTION})
    op.execute(f"INSERT INTO app_settings (key, value, description) VALUES ('pr_catalogue_item_id', '{ITEM_ID}', "
               "'Article des minutes RP montrées à 0 $ sur la facture d''un ticket (TASK-006.61)')")


def downgrade() -> None:
    op.execute("DELETE FROM app_settings WHERE key = 'pr_catalogue_item_id'")
    op.execute(f"DELETE FROM catalogue_items WHERE id = '{ITEM_ID}'")
    op.drop_column('tickets', 'invoiced_pr_seconds')
