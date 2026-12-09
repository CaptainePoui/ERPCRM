"""Devis -> facture, et reponse du client au devis -- TASK-005.39 / 005.40 (Philippe, 2026-12-04).

« un bouton pour, du devis, créer la facture » ; « dans le courriel d'envoi, le bouton accepter le devis (crée une facture du
devis et l'envoie au client, ça m'envoie un courriel de confirmation et me le met dans la cloche, et ça me fait un ticket au
client mais pas envoyé au client : il va être envoyé au suivi, à la demande de réponse ou à la fermeture) & refuser le devis ».

Le lien du courriel est signe (HMAC de SECRET_KEY) pour CE devis et l'adresse a qui il a ete envoye : personne ne peut
fabriquer le lien d'un autre devis, et la facture part a la personne qui a recu le devis. Le clic ouvre une page de
confirmation (un antivirus de courriel qui ouvre les liens n'accepte jamais rien tout seul).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings

log = logging.getLogger(__name__)


# ── Lien signé du courriel ────────────────────────────────────────────────────

def _sig(devis_id: str, email: str) -> str:
    msg = f"devis:{devis_id}:{email.strip().lower()}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()[:32]


def make_token(devis_id, email: str) -> str:
    """Jeton du lien Accepter / Refuser : <id>.<adresse en base64>.<signature>."""
    e = base64.urlsafe_b64encode(email.strip().lower().encode()).decode().rstrip("=")
    return f"{uuid.UUID(str(devis_id)).hex}.{e}.{_sig(str(uuid.UUID(str(devis_id))), email)}"


def read_token(token: str) -> tuple[uuid.UUID, str] | None:
    """(id du devis, adresse) si le jeton est authentique, sinon None."""
    try:
        hid, e, sig = token.split(".")
        did = uuid.UUID(hex=hid)
        email = base64.urlsafe_b64decode(e + "=" * (-len(e) % 4)).decode()
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    if not hmac.compare_digest(sig, _sig(str(did), email)):
        return None
    return did, email


def public_url(path: str) -> str:
    return settings.PUBLIC_BASE_URL.rstrip("/") + path


def response_link(devis_id, email: str) -> str:
    return public_url(f"/devis-reponse/{make_token(devis_id, email)}")


# ── Devis -> facture ──────────────────────────────────────────────────────────

async def load(db: AsyncSession, devis_id):
    from app.models.devis import Devis
    return (await db.execute(select(Devis).where(Devis.id == devis_id)
                             .options(selectinload(Devis.lines), selectinload(Devis.company))
                             .execution_options(populate_existing=True))).scalar_one_or_none()


async def create_invoice(db: AsyncSession, d) -> "Invoice":
    """Facture brouillon avec les lignes du devis (articles, descriptions, prix, taxes du devis) ; le devis devient
    « accepté » et pointe vers elle. Deja faite -> la meme facture. Ne fait pas le commit. ValueError si impossible."""
    from app.api.v1.endpoints.invoices import _get_inv, _next_number, _recalc
    from app.api.v1.endpoints.settings import payment_terms_days
    from app.core import clock
    from app.models.invoice import Invoice, InvoiceLine
    if d.invoice_id:
        return await _get_inv(d.invoice_id, db)
    if d.status in ("refuse", "expire"):
        raise ValueError("Ce devis est refusé ou expiré : remets-le en brouillon avant d'en faire une facture")
    if not d.lines:
        raise ValueError("Ce devis n'a aucune ligne")
    if d.company and d.company.is_owner:                  # TASK-002.5 : jamais facturée
        from app.core.owner import NOT_BILLED
        raise ValueError(NOT_BILLED)
    today = clock.today()
    inv = Invoice(
        transmission_status="non_transmise",
        number=await _next_number(db),
        company_id=d.company_id,
        issue_date=today,
        due_date=today + timedelta(days=await payment_terms_days(db)),
        notes=d.notes,
        apply_tps=d.apply_tps, apply_tvq=d.apply_tvq,
        tps_rate=Decimal(str(d.tps_rate)), tvq_rate=Decimal(str(d.tvq_rate)),
        is_recurring=False,
    )
    db.add(inv)
    await db.flush()
    for i, ln in enumerate(sorted(d.lines, key=lambda l: l.sort_order or 0)):
        db.add(InvoiceLine(invoice_id=inv.id, catalogue_item_id=ln.catalogue_item_id, description=ln.description,
                           qty=ln.qty, unit_price=ln.unit_price, line_total=ln.line_total,
                           is_taxable=ln.is_taxable, sort_order=i))
    await db.flush()
    from app.core.client_status import ensure_client_status
    await ensure_client_status(db, inv.company_id)       # TASK-002.21 : une facture = la pastille « client »
    inv = await _get_inv(inv.id, db)
    _recalc(inv)
    d.invoice_id = inv.id
    d.status = "accepte"
    await db.flush()
    return inv


# ── Réponse du client ─────────────────────────────────────────────────────────

def answerable(d) -> str | None:
    """Pourquoi ce devis ne peut plus recevoir de réponse (texte pour le client), sinon None."""
    from app.core import clock
    if d.responded_at or d.status == "accepte":
        return "Ce devis a déjà été accepté. Merci !" if d.status == "accepte" else "Vous avez déjà répondu à ce devis. Merci !"
    if d.status == "refuse":
        return "Ce devis a été refusé."
    if d.status == "expire" or (d.valid_until and clock.today() > d.valid_until):
        return f"Ce devis était valide jusqu'au {d.valid_until:%Y-%m-%d}. Répondez au courriel pour en recevoir un nouveau."
    if d.status != "envoye":
        return "Ce devis n'est pas disponible."
    return None


async def _owner_emails(db: AsyncSession) -> list[str]:
    from app.models.user import User, UserRole
    rows = (await db.execute(select(User.email).where(User.role == UserRole.admin, User.is_active.is_(True)))).scalars().all()
    return [e for e in rows if e]


async def _notify_owner(db: AsyncSession, subject: str, html: str) -> None:
    from app.core.email import _send
    for to in await _owner_emails(db):
        try:
            await _send(to, subject, html)
        except Exception as e:                           # l'avis ne bloque jamais la réponse du client
            log.warning("Avis devis à %s pas parti : %s", to, e)


def _money(v) -> str:
    return f"{Decimal(str(v)):.2f} $"


async def accept(db: AsyncSession, d, email: str, ip: str | None) -> dict:
    """Le client accepte : facture créée et envoyée à l'adresse qui a reçu le devis, ticket créé (rien envoyé au client),
    avis par courriel au propriétaire, cloche. Fait le commit."""
    from app.api.v1.endpoints.invoices import email_invoice, _get_inv
    from app.core.numbering import assign_ticket_number
    from app.core import mail_match
    from app.models.ticket import Ticket
    why = answerable(d)
    if why:
        raise ValueError(why)
    inv = await create_invoice(db, d)
    d.responded_at, d.response_by, d.response_ip, d.bell_seen_at = datetime.now(timezone.utc), email[:255], (ip or "")[:64], None
    _c, contact_id = await mail_match.by_address(db, email)
    lines = "\n".join(f"- {ln.description.partition(' — ')[0]} × {float(ln.qty):g}" for ln in sorted(d.lines, key=lambda l: l.sort_order or 0))
    t = Ticket(company_id=d.company_id, contact_id=contact_id, title=f"Devis {d.number} accepté — à réaliser"[:255],
               description=f"Devis {d.number} accepté par {email} le {datetime.now(timezone.utc):%Y-%m-%d}.\n"
                           f"Facture {inv.number} créée et envoyée.\n\n{lines}",
               priority="normal", status="ouvert")
    db.add(t)
    await assign_ticket_number(db, t)
    await db.flush()
    sent, err = True, None
    try:
        await email_invoice(db, await _get_inv(inv.id, db), email)
    except Exception as e:                               # la facture reste en brouillon : Philippe l'enverra
        sent, err = False, str(e)
        log.warning("Facture %s du devis %s pas envoyée : %s", inv.number, d.number, e)
    await db.commit()
    co = escape(d.company.name if d.company else "")
    await _notify_owner(db, f"Devis {d.number} accepté — {d.company.name if d.company else ''}",
                        f"<p><strong>{co}</strong> a accepté le devis <strong>{escape(d.number)}</strong> "
                        f"({_money(d.total)}), par {escape(email)}.</p>"
                        f"<p>Facture <strong>{escape(inv.number)}</strong> créée"
                        f"{' et envoyée au client' if sent else ' mais PAS envoyée (' + escape(err or '') + ') : elle est restée en brouillon'}.</p>"
                        f"<p>Ticket <strong>{escape(t.number or '')}</strong> créé (rien n'a été envoyé au client).</p>"
                        f"<p><a href=\"{public_url('/devis/' + str(d.id))}\">Ouvrir le devis dans ERPCRM</a></p>")
    return {"invoice_number": inv.number, "invoice_sent": sent, "ticket_number": t.number}


async def refuse(db: AsyncSession, d, email: str, ip: str | None, reason: str | None) -> None:
    """Le client refuse : devis « refusé », raison gardée, avis au propriétaire, cloche. Fait le commit."""
    why = answerable(d)
    if why:
        raise ValueError(why)
    d.status = "refuse"
    d.responded_at, d.response_by, d.response_ip, d.bell_seen_at = datetime.now(timezone.utc), email[:255], (ip or "")[:64], None
    d.refusal_reason = (reason or "").strip()[:2000] or None
    await db.commit()
    co = escape(d.company.name if d.company else "")
    await _notify_owner(db, f"Devis {d.number} refusé — {d.company.name if d.company else ''}",
                        f"<p><strong>{co}</strong> a refusé le devis <strong>{escape(d.number)}</strong> ({_money(d.total)}), "
                        f"par {escape(email)}.</p>"
                        + (f"<p>Raison : {escape(d.refusal_reason)}</p>" if d.refusal_reason else "<p>Aucune raison donnée.</p>")
                        + f"<p><a href=\"{public_url('/devis/' + str(d.id))}\">Ouvrir le devis dans ERPCRM</a></p>")
