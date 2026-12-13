"""fusion pastille facturation dans comptes payables task_002_23

Philippe 2026-12-10 : « Oui, fais les deux : devis à Achats et fusion ». « Facturation » et « Comptes payables » avaient
le même effet (le contact qui reçoit les factures) ; seule « Comptes payables » reste. Chaque contact qui avait
« Facturation » reçoit « Comptes payables » (s'il ne l'a pas déjà) dans la même compagnie, puis « Facturation » est
désactivée (plus offerte, rien d'effacé). Les liens déplacés sont notés dans app_settings pour que le retour arrière
remette exactement ce qui était là.

Revision ID: 0cbecd08ac28
Revises: d9f4801c9efb
Create Date: 2026-12-10 18:48:24.494038

"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0cbecd08ac28'
down_revision: Union[str, Sequence[str], None] = 'd9f4801c9efb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KEY = "fusion_facturation_task_002_23"


def _fid(conn, name):
    return conn.execute(sa.text("select id from functions where lower(name) = :n"), {"n": name}).scalar()


def upgrade() -> None:
    conn = op.get_bind()
    fact, cp = _fid(conn, "facturation"), _fid(conn, "comptes payables")
    if not fact or not cp:
        return
    rows = conn.execute(sa.text("select contact_company_id from contact_company_functions where function_id = :f"), {"f": fact}).scalars().all()
    moved = []
    for cc in rows:
        had_cp = conn.execute(sa.text("select 1 from contact_company_functions where contact_company_id = :c and function_id = :f"),
                              {"c": cc, "f": cp}).first() is not None
        if not had_cp:
            conn.execute(sa.text("insert into contact_company_functions (contact_company_id, function_id) values (:c, :f)"),
                         {"c": cc, "f": cp})
        conn.execute(sa.text("delete from contact_company_functions where contact_company_id = :c and function_id = :f"), {"c": cc, "f": fact})
        moved.append({"cc": str(cc), "added_cp": not had_cp})
    conn.execute(sa.text("update functions set is_active = false where id = :f"), {"f": fact})
    conn.execute(sa.text("delete from app_settings where key = :k"), {"k": KEY})
    conn.execute(sa.text("insert into app_settings (key, value, description) values (:k, :v, :d)"),
                 {"k": KEY, "v": json.dumps(moved), "d": "Fusion Facturation -> Comptes payables (TASK-002.23) : liens déplacés, pour le retour arrière"})


def downgrade() -> None:
    conn = op.get_bind()
    fact, cp = _fid(conn, "facturation"), _fid(conn, "comptes payables")
    if not fact:
        return
    conn.execute(sa.text("update functions set is_active = true where id = :f"), {"f": fact})
    raw = conn.execute(sa.text("select value from app_settings where key = :k"), {"k": KEY}).scalar()
    for m in json.loads(raw or "[]"):
        if not conn.execute(sa.text("select 1 from contact_companies where id = :c"), {"c": m["cc"]}).first():
            continue
        if not conn.execute(sa.text("select 1 from contact_company_functions where contact_company_id = :c and function_id = :f"),
                            {"c": m["cc"], "f": fact}).first():
            conn.execute(sa.text("insert into contact_company_functions (contact_company_id, function_id) values (:c, :f)"),
                         {"c": m["cc"], "f": fact})
        if m["added_cp"] and cp:
            conn.execute(sa.text("delete from contact_company_functions where contact_company_id = :c and function_id = :f"),
                         {"c": m["cc"], "f": cp})
    conn.execute(sa.text("delete from app_settings where key = :k"), {"k": KEY})
