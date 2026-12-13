"""TASK-064 : permissions de l'app mobile."""
import uuid
from types import SimpleNamespace as N

from app.core.mobile_perms import assignees_of, can_edit_expense, can_see_owned, can_see_ticket, is_admin

ADMIN = N(id=uuid.uuid4(), role=N(value="admin"))
TECH = N(id=uuid.uuid4(), role=N(value="tech"))
OTHER = N(id=uuid.uuid4(), role="tech")


def test_roles():
    assert is_admin(ADMIN) and not is_admin(TECH) and not is_admin(OTHER)
    assert not is_admin(N(id=1, role="manager"))      # seul « admin » est administrateur


def test_ticket_visibility():
    assert can_see_ticket(TECH, set())                       # non assigné
    assert can_see_ticket(TECH, {TECH.id, OTHER.id})         # plusieurs assignés dont lui
    assert not can_see_ticket(TECH, {OTHER.id})              # assigné à un autre
    assert can_see_ticket(ADMIN, {OTHER.id})                 # l'administrateur voit tout


def test_assignees_union_with_legacy_field():
    assert assignees_of(OTHER.id, {TECH.id}) == {TECH.id, OTHER.id}
    assert assignees_of(None, set()) == set()


def test_owned_data():
    assert can_see_owned(TECH, TECH.id) and not can_see_owned(TECH, OTHER.id) and can_see_owned(ADMIN, OTHER.id)


def test_expense_edit_rules():
    assert can_edit_expense(TECH, TECH.id, "active")
    assert not can_edit_expense(TECH, TECH.id, "retiree")
    assert not can_edit_expense(TECH, TECH.id, "remboursee")
    assert not can_edit_expense(TECH, OTHER.id, "active")
    assert can_edit_expense(ADMIN, OTHER.id, "retiree")
    assert not can_edit_expense(ADMIN, OTHER.id, "remboursee")
