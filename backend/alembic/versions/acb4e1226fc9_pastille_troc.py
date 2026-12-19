"""pastille troc -- TASK-005.41 : pastille système « troc » (toutes les factures de la compagnie en troc)

Revision ID: acb4e1226fc9
Revises: e584eed42d27
Create Date: 2026-12-16 18:12:33.978028

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'acb4e1226fc9'
down_revision: Union[str, Sequence[str], None] = 'e584eed42d27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("""
        insert into statuses (id, name, description, color, is_system, is_active, company_tabs, contact_tabs, applies_to, choice_menu, choices)
        select gen_random_uuid(), 'troc', 'Toutes les factures de la compagnie sont réglées en troc : jamais en retard, comptées dans Troc', '#A855F7', true, true, '[]'::jsonb, '[]'::jsonb, 'companies', false, '[]'::jsonb
        where not exists (select 1 from statuses where lower(name) = 'troc')
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("delete from statuses where name = 'troc' and is_system")
