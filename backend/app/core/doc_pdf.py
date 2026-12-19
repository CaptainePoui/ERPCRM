"""PDF a telecharger des devis et des ententes d'echange (troc) -- TASK-005.17, 2026-10-08.

Philippe : « je veux des pdf pour tout echange : facture, avoir, devis, entente (troc) ». Meme allure que le PDF de
facture (app/core/invoice_pdf.py : feuille de style, coordonnees du vendeur dans app_settings), qui reste inchange.
"""
from __future__ import annotations
import io
from html import escape

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.invoice_pdf import _CSS, _FMT, _DATE, _get_setting

_EXTRA_CSS = """
.facts { margin-bottom: 18px; }
.facts .total-row { width: 100%; }
.section-title { font-size: 10pt; color: #444; margin: 18px 0 8px; }
.muted { color: #888; }
"""


def _e(v) -> str:
    return escape(str(v or "")).replace("\n", "<br>")


async def _seller(db: AsyncSession) -> tuple[str, str]:
    """(nom, bloc HTML) du vendeur -- memes reglages que la facture."""
    from app.core.owner import seller_info          # fiche de la compagnie du proprietaire (TASK-002.5)
    info = await seller_info(db)
    name = info["name"]
    block = f"<strong>{_e(name)}</strong>"
    for key, prefix in (("address", ""), ("tps", "TPS # "), ("tvq", "TVQ # "), ("phone", ""), ("email", "")):
        if info[key]:
            block += f"<br>{prefix}{_e(info[key])}"
    return name, block


def _page(seller_block: str, title: str, number: str, body: str, footer: str) -> bytes:
    from weasyprint import HTML  # lazy import -- only loaded when needed
    html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="utf-8"><style>{_CSS}{_EXTRA_CSS}</style></head>
<body>
  <div class="header">
    <div class="seller">{seller_block}</div>
    <div class="doc-title"><h1>{title}</h1><div class="number">{_e(number)}</div></div>
  </div>
  {body}
  <div class="footer">{footer}</div>
</body>
</html>"""
    buf = io.BytesIO()
    HTML(string=html).write_pdf(buf)
    return buf.getvalue()


_DEVIS_STATUS = {"brouillon": ("BROUILLON", "draft"), "envoye": ("ENVOYÉ", "open"), "accepte": ("ACCEPTÉ", "paid"),
                 "refuse": ("REFUSÉ", "late"), "expire": ("EXPIRÉ", "void")}


async def devis_html(devis_id, db: AsyncSession) -> str:
    """Le devis en HTML autonome (polices et images incluses) pour l'affichage a l'ecran, comme la facture."""
    return await generate_devis_pdf(devis_id, db, html_only=True)


async def generate_devis_pdf(devis_id, db: AsyncSession, html_only: bool = False):
    """PDF d'un devis, meme presentation que la facture (TASK-005.20) -- TASK-005.36, 2026-12-04 (Philippe : « une
    soumission normale avec les articles que j'ai… que ça apparaisse un devis, pas une liste ») : logo et vendeur,
    « DEVIS » + n°, « Préparé pour » avec l'adresse de facturation, # / Article & description / Quantité / Taux /
    Montant avec l'image de l'article et sa description sous son nom (texte après « — » de la ligne, sinon la
    description de l'article du catalogue). Retourne (bytes, nom de fichier), ou le HTML si html_only."""
    from weasyprint import HTML  # lazy import -- only loaded when needed
    from app.core.invoice_pdf import _CSS2, _SCREEN_CSS, _BRAND, _UPLOADS, _esc, _money, _thumb, _uri
    from app.core.owner import seller_info, billing_address, format_address
    from app.models.catalogue import CatalogueItem
    from app.models.devis import Devis, DevisLine
    d = (await db.execute(select(Devis).where(Devis.id == devis_id)
                          .options(selectinload(Devis.lines).selectinload(DevisLine.catalogue_item),
                                   selectinload(Devis.company)))).scalar_one_or_none()
    if not d:
        raise ValueError("Devis introuvable")
    info = await seller_info(db)

    logo = _BRAND / "invoice_logo.png"
    seller = (f'<img src="{_uri(logo, html_only)}">' if logo.is_file() else "") + f'<div class="name">{_esc(info["name"])}</div>'
    seller += '<div class="tag">La solution est Simple IP</div>'
    seller += '<div class="addr">' + "<br>".join(_esc(x) for x in [*(info["address"] or "").split("\n"), info["phone"], info["email"]] if x) + "</div>"
    label, cls = _DEVIS_STATUS.get(d.status, (d.status.upper(), "open"))

    bill = f'<div class="co">{_esc(d.company.name if d.company else "")}</div>'
    if d.company:
        addr = format_address(await billing_address(db, d.company.id))
        if addr:
            bill += "<p>" + _esc(addr).replace("\n", "<br>") + "</p>"
    dates = (f'<tr><td class="k">Date du devis</td><td class="v">{_DATE(d.issue_date)}</td></tr>'
             f'<tr><td class="k">Valide jusqu\'au</td><td class="v">{_DATE(d.valid_until)}</td></tr>')

    imgs = {k.strip().lower(): v for k, v in (await db.execute(select(CatalogueItem.name, CatalogueItem.image_url)
                                                               .where(CatalogueItem.image_url.is_not(None)))).all() if k}
    rows = ""
    for n, ln in enumerate(sorted(d.lines, key=lambda l: l.sort_order or 0), 1):
        name, _, desc = (ln.description or "").partition(" — ")
        if not desc.strip() and ln.catalogue_item and ln.catalogue_item.description:
            desc = ln.catalogue_item.description
        img = ""
        url = (ln.catalogue_item.image_url if ln.catalogue_item and ln.catalogue_item.image_url else imgs.get(name.strip().lower()))
        if url:
            f = _thumb(_UPLOADS / url.lstrip("/"))
            if f.is_file():
                img = f'<img src="{_uri(f, html_only)}">'
        nt = '<div class="nt">Non taxable</div>' if ln.is_taxable is False else ""
        rows += (f'<tr><td class="n">{n}</td><td><div class="item">{img}<div><div class="t">{_esc(name)}</div>'
                 f'<div class="d">{_esc(desc.strip()).replace(chr(10), "<br>")}</div>{nt}</div></div></td>'
                 f'<td class="r">{float(ln.qty):g}</td><td class="r">{_money(ln.unit_price)}</td><td class="r">{_money(ln.line_total)}</td></tr>')

    sums = f'<tr><td class="k">Sous-total</td><td>{_money(d.subtotal)}</td></tr>'
    if d.apply_tps:
        sums += f'<tr><td class="k">TPS {float(d.tps_rate):.4g}%</td><td>{_money(d.tps_amount)}</td></tr>'
    if d.apply_tvq:
        sums += f'<tr><td class="k">TVQ {float(d.tvq_rate):.4g}%</td><td>{_money(d.tvq_amount)}</td></tr>'
    sums += f'<tr class="total"><td class="k">Total</td><td>{_money(d.total)}</td></tr>'
    notes = f'<div class="notes"><span>Remarques</span><p>{_esc(d.notes)}</p></div>' if d.notes else ""
    from app.core.owner import bank_html               # TASK-005.42 : compte bancaire pour payer par virement / dépôt
    notes += await bank_html(db)
    footer = " · ".join(x for x in [f"TPS {info['tps']}" if info["tps"] else "", f"TVQ {info['tvq']}" if info["tvq"] else ""] if x)
    css = _CSS2
    for w in ("400", "600", "700"):
        css = css.replace(f"FONTS/Inter-{w}.woff2", _uri(_BRAND / "fonts" / f"Inter-{w}.woff2", html_only))
    if html_only:
        css += _SCREEN_CSS
    pagefoot = f'<div class="pagefoot"><div class="l1"><span>{_esc(footer)}</span><span class="pg"></span></div></div>'

    html = f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><style>{css}</style></head><body>
{pagefoot}
<div class="head">
<div class="top">
  <div class="seller">{seller}</div>
  <div class="doc"><h1>DEVIS</h1><div class="num">N° {_esc(d.number)}</div>
    <div><span class="pill {cls}">{label}</span></div></div>
</div>
<div class="meta">
  <div class="billto"><span>Préparé pour</span>{bill}</div>
  <div class="dates"><table>{dates}</table></div>
</div>
{'<div class="stamp">ACCEPTÉ</div>' if d.status == "accepte" else ""}
</div>
<table class="lines"><thead><tr><th>#</th><th>Article &amp; description</th><th class="r">Quantité</th><th class="r">Taux</th><th class="r">Montant</th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="sum"><table>{sums}</table></div>
{notes}
</body></html>"""
    if html_only:
        return html
    buf = io.BytesIO()
    HTML(string=html, base_url=str(_BRAND)).write_pdf(buf)
    return buf.getvalue(), f"devis-{d.number}.pdf"


async def generate_barter_pdf(barter_id, db: AsyncSession) -> tuple[bytes, str]:
    """PDF d'une entente d'echange (troc) : ce que la compagnie a donne, sa valeur hors taxes, ce que le credit a
    paye (factures, cycles de la facture periodique) et ce qui reste. Retourne (bytes, nom de fichier)."""
    from app.core import barter as bt
    from app.models.barter import BarterExchange
    from app.models.company import Company
    from app.models.invoice import Invoice
    from app.models.recurring_billing import CompanyRecurringBilling
    b = (await db.execute(select(BarterExchange).where(BarterExchange.id == barter_id))).scalar_one_or_none()
    if not b:
        raise ValueError("Échange introuvable")
    company = await db.get(Company, b.company_id)
    rb = await db.get(CompanyRecurringBilling, b.recurring_billing_id) if b.recurring_billing_id else None
    inv_ids = [a.invoice_id for a in b.applications if a.invoice_id]
    numbers = dict((await db.execute(select(Invoice.id, Invoice.number).where(Invoice.id.in_(inv_ids)))).all()) if inv_ids else {}
    seller_name, seller_block = await _seller(db)

    uses = ""
    for a in b.applications:
        if a.client_payment_id:
            what = f"Facture {_e(numbers.get(a.invoice_id, ''))} payée par l'échange"
            when = _DATE(a.cycle_start)
        elif a.invoice_id:
            what = f"Service du {_DATE(a.cycle_start)} au {_DATE(a.covered_until)} (facture {_e(numbers.get(a.invoice_id, ''))} au prorata)"
            when = _DATE(a.cycle_start)
        else:
            what = f"Service du {_DATE(a.cycle_start)} au {_DATE(a.covered_until)} couvert, aucune facture"
            when = _DATE(a.cycle_start)
        uses += f"<tr><td>{when}</td><td style=\"text-align:left\">{what}</td><td>{_FMT(a.amount)}</td></tr>"
    uses_html = f"""
  <h2 class="section-title">Utilisation du crédit</h2>
  <table>
    <thead><tr><th style="width:18%">Date</th><th style="width:62%">Description</th><th style="width:20%;text-align:right">Montant</th></tr></thead>
    <tbody>{uses}</tbody>
  </table>""" if uses else '<p class="muted" style="margin-bottom:16px">Le crédit n\'a pas encore servi.</p>'

    rb_line = f"<p>Crédit appliqué à : {_e(rb.name or 'Facture périodique')}</p>" if rb else ""
    files = "".join(f"<br>{_e(f.filename)}" for f in b.files)
    files_html = f'<div class="notes"><strong>Pièces justificatives</strong>{files}</div>' if files else ""
    notes = f'<div class="notes">{_e(b.notes)}</div>' if b.notes else ""
    number = f"Échange du {_DATE(b.exchange_date)}"

    body = f"""
  <div class="meta-grid">
    <div class="meta-block"><h3>Entente avec</h3><p><strong>{_e(company.name if company else '')}</strong></p>{rb_line}</div>
  </div>
  <div class="dates">
    <div class="date-item"><span>Date de l'échange</span><strong>{_DATE(b.exchange_date)}</strong></div>
  </div>
  <table>
    <thead><tr><th style="width:72%">Reçu de la compagnie</th><th style="width:28%;text-align:right">Valeur (hors taxes)</th></tr></thead>
    <tbody><tr><td>{_e(b.description)}</td><td>{_FMT(b.received_value)}</td></tr></tbody>
  </table>
  {uses_html}
  <div class="totals">
    <div class="total-row"><span>Crédit de l'échange</span><span>{_FMT(bt.credit_of(b))}</span></div>
    <div class="total-row"><span>Utilisé</span><span>{_FMT(bt.used_of(b))}</span></div>
    <div class="total-row grand"><span>Reste</span><span>{_FMT(bt.remaining_of(b))}</span></div>
  </div>
  {notes}
  {files_html}"""
    slug = "".join(c if c.isalnum() else "-" for c in (company.name if company else "echange")).strip("-")[:40]
    return (_page(seller_block, "Entente d'échange", number, body, f"{_e(seller_name)} &mdash; {_e(number)}"),
            f"echange-{slug}-{b.exchange_date.isoformat()}.pdf")
