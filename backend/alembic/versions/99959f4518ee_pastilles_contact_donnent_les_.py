"""pastilles contact donnent les privileges du portail, president (TASK-017.4)

Revision ID: 99959f4518ee
Revises: 8dc57504dd9c
Create Date: 2026-12-04 13:39:53.854062

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '99959f4518ee'
down_revision: Union[str, Sequence[str], None] = '8dc57504dd9c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ALL = ["invoices", "devis", "tickets", "equipment", "unlock", "telephony"]
DEFAULTS = {        # tableau validé par Philippe le 2026-12-04 (« créer ticket pour tout le monde… le reste c'est bon »)
    "président": ALL, "proprietaire": ALL,
    "associé": ["invoices", "devis", "tickets", "equipment"],
    "direction": ["invoices", "devis", "tickets", "equipment", "unlock"],
    "administration": ["invoices", "devis", "tickets", "unlock"],
    "gestionnaire": ["tickets", "equipment", "unlock", "telephony"],
    "comptes payables": ["invoices"], "facturation": ["invoices"], "comptes a recevoir": ["invoices"],
    "achats": ["invoices", "devis"],
    "responsable telephonie": ["tickets", "telephony"], "responsable 911": ["tickets"],
    "responsable informatique": ["tickets", "equipment"], "TI": ["tickets", "equipment"], "reseau": ["tickets", "equipment"],
    "technique": ["tickets", "equipment"], "reception": ["tickets"], "securite": ["tickets"], "autre": [],
}


def upgrade() -> None:
    """TASK-017.4 : les privilèges du portail viennent des pastilles contact (une seule source) ; pastille « président »
    (comme propriétaire, sans être propriétaire). Créer des tickets et « Mon poste » (si le contact a un poste) sont donnés
    à tous, hors pastilles."""
    import json
    from sqlalchemy.dialects.postgresql import JSONB
    op.add_column("functions", sa.Column("portal_perms", JSONB(), nullable=False, server_default="[]"))
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT 1 FROM functions WHERE lower(name) = 'président'")).first():
        conn.execute(sa.text("INSERT INTO functions (id, name, is_active, color, contact_tabs, portal_perms) "
                             "SELECT gen_random_uuid(), 'président', true, color, contact_tabs, '[]' FROM functions WHERE name = 'proprietaire'"))
    for name, perms in DEFAULTS.items():
        conn.execute(sa.text("UPDATE functions SET portal_perms = CAST(:p AS jsonb) WHERE name = :n"), {"p": json.dumps(perms), "n": name})


def downgrade() -> None:
    conn = op.get_bind()
    # « président » retirée seulement si personne ne la porte
    conn.execute(sa.text("DELETE FROM functions WHERE name = 'président' AND id NOT IN (SELECT function_id FROM contact_company_functions)"))
    op.drop_column("functions", "portal_perms")
