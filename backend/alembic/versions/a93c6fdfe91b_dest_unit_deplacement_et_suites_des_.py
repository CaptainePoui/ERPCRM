"""dest_unit deplacement et suites des adresses

Revision ID: a93c6fdfe91b
Revises: acb4e1226fc9
Create Date: 2026-12-19 11:51:01.370586

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a93c6fdfe91b'
down_revision: Union[str, Sequence[str], None] = 'acb4e1226fc9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# TASK-064.6 (Philippe 2026-12-19) : la suite/bureau/local vit dans street_2, jamais envoyée à la carte ;
# le déplacement la garde (dest_unit) pour l'afficher sur l'écran de navigation.
# 8 adresses avaient la suite dans la ligne principale : déplacée dans street_2 (avant -> après, liste fixe).
MOVES = [
    ("022a8100-a2a0-410f-b1c8-1e22c5b873a3", "7055 Taschereau Blvd bureau, #500", "7055 Taschereau Blvd", "Bureau 500"),
    ("422fd034-8c86-4919-885c-319649f8fac3", "4740 rue Wellington #302", "4740 rue Wellington", "#302"),
    ("f17b9241-ccb6-4425-afb3-24525d4e8f62", "370 Boul. Sir-Wilfrid-LaurierSuite 204", "370 Boul. Sir-Wilfrid-Laurier", "Suite 204"),
    ("e2489e90-3116-4e6b-bd29-64193419984d", "37 PLACE BOURGET SUD, BUREAU 301", "37 PLACE BOURGET SUD", "BUREAU 301"),
    ("af398ba6-d299-4699-97f4-53295920b697", "5 rue Industrielle, bureau 131", "5 rue Industrielle", "bureau 131"),
    ("fdd5ad9a-82c2-4088-bd5e-ab133954669f", "577, rue Notre-Dame, local 270", "577, rue Notre-Dame", "local 270"),
    ("863981a2-fbab-40ee-9d65-08370a29fab0", "2 RUE Labelle # 11", "2 RUE Labelle", "#11"),
    ("1cd57389-0bac-4c3f-a6d8-bfac9197ed75", "7290, rue Hutchison, suite 2", "7290, rue Hutchison", "suite 2"),
]


def upgrade() -> None:
    op.add_column("mobile_trips", sa.Column("dest_unit", sa.Text(), nullable=True))
    for aid, old, new, unit in MOVES:
        op.execute(sa.text("UPDATE addresses SET street_1=:new, street_2=:unit WHERE id=:id AND street_1=:old AND street_2 IS NULL")
                   .bindparams(new=new, unit=unit, id=aid, old=old))


def downgrade() -> None:
    for aid, old, new, unit in MOVES:
        op.execute(sa.text("UPDATE addresses SET street_1=:old, street_2=NULL WHERE id=:id AND street_1=:new AND street_2=:unit")
                   .bindparams(new=new, unit=unit, id=aid, old=old))
    op.drop_column("mobile_trips", "dest_unit")
