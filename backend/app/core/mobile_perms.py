"""Permissions de l'app mobile (TASK-064, D3) — code pur, testé dans tests/test_mobile_perms.py.

Administrateur = rôle « admin » existant ; tout autre rôle = employé.
- Ticket : l'employé voit les tickets non assignés et ceux qui lui sont assignés ; l'administrateur voit tout.
- Dépense / déplacement / tracé : l'employé voit seulement les siens ; l'administrateur voit tout.
- Retrait, remboursement, paramètres : administrateur seulement.
"""
from __future__ import annotations

import uuid


def is_admin(user) -> bool:
    role = getattr(user, "role", None)
    return getattr(role, "value", role) == "admin"


def assignees_of(assigned_to_id, extra: set) -> set:
    """Assignés réels = table ticket_assignees ∪ tickets.assigned_to_id (D4)."""
    s = set(extra or ())
    if assigned_to_id:
        s.add(assigned_to_id)
    return s


def can_see_ticket(user, assignees: set) -> bool:
    return is_admin(user) or not assignees or user.id in assignees


def can_edit_ticket(user, assignees: set) -> bool:
    """Changer le statut, ajouter une note : même règle que voir (un ticket non assigné peut être pris en charge)."""
    return can_see_ticket(user, assignees)


def can_see_owned(user, owner_id: uuid.UUID) -> bool:
    return is_admin(user) or user.id == owner_id


def can_edit_expense(user, owner_id: uuid.UUID, status: str) -> bool:
    """L'employé corrige sa dépense tant qu'elle n'est ni remboursée ni retirée ; l'administrateur aussi, sauf remboursée
    (un changement ne touche jamais une dépense déjà remboursée)."""
    if status == "remboursee":
        return False
    if is_admin(user):
        return True
    return user.id == owner_id and status == "active"
