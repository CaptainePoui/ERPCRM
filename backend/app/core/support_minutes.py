"""Minutes de support incluses avec les services de la facture récurrente (TASK-006.44, Philippe 2026-12-01).

Règle :
- chaque unité d'une ligne de facture récurrente dont l'article du catalogue a la case « donne des minutes de support »
  (catalogue_items.gives_support_minutes) donne N minutes par mois (Admin : support_minutes_per_service, 5) ;
  ex. ser130 × 44 postes = 44 services = 220 min ;
- le compteur repart chaque mois au jour de la facturation récurrente du client (même si elle est faite aux 6 mois :
  la quantité d'une récurrence de N mois porte les N mois, on la divise donc par N — voir TASK-021.3) ;
- seule une récurrence active, commencée, ni terminée ni en pause, donne des minutes ;
- un ticket facturable les grugent au moment où il est facturé, avant l'arrondi du temps (tickets._generate_invoice).
"""
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.recurring_billing import CompanyRecurringBilling, RecurringBillingLine
from app.models.support_minutes import TicketSupportMinutes

_MONTHS = {"mensuel": 1, "bimestriel": 2, "trimestriel": 3, "biannuel": 6, "annuel": 12}


@dataclass
class Allowance:
    company_id: uuid.UUID        # compagnie qui donne le mois (maison mère du groupe si elle a des minutes)
    services: float              # unités qui donnent des minutes (par mois), tout le groupe
    minutes: int                 # minutes du mois
    cycle_start: date
    cycle_end: date              # exclu : le mois suivant commence ce jour-là
    used_seconds: int = 0
    members: list = field(default_factory=list)     # compagnies qui partagent ces minutes (une seule si indépendante)
    names: dict = field(default_factory=dict)       # {compagnie: nom}

    @property
    def remaining_seconds(self) -> int:
        return max(0, self.minutes * 60 - self.used_seconds)

    @property
    def last_day(self) -> date:
        return self.cycle_end - timedelta(days=1)

    def out(self) -> dict:
        return {"services": round(self.services, 2), "allowance_minutes": self.minutes,
                "used_minutes": round(self.used_seconds / 60), "remaining_minutes": self.remaining_seconds // 60,
                "cycle_start": self.cycle_start, "cycle_end": self.cycle_end, "last_day": self.last_day,
                "shared_with": [{"id": m, "name": self.names.get(m, "?")} for m in self.members] if len(self.members) > 1 else []}


def monthly_cycle(anchor: date, on: date) -> tuple[date, date]:
    """Mois de la compagnie qui contient `on`, commencé au jour de `anchor` (jour 31 -> dernier jour des mois courts)."""
    k = (on.year - anchor.year) * 12 + (on.month - anchor.month)
    if anchor + relativedelta(months=k) > on:
        k -= 1
    return anchor + relativedelta(months=k), anchor + relativedelta(months=k + 1)


def _running(rb: CompanyRecurringBilling, on: date) -> bool:
    if not rb.is_active or rb.start_date > on or (rb.end_date and rb.end_date < on):
        return False
    if rb.pause_start and rb.pause_start <= on and (not rb.pause_end or on < rb.pause_end):
        return False
    return True


async def has_running_recurring(db: AsyncSession, company_id, on: date) -> bool:
    """TASK-006.80 : la compagnie a-t-elle une facture récurrente qui roule (active, commencée, ni terminée ni en pause) ?
    Oui -> son temps de ticket est facturé à la minute ; non -> au bloc avec tolérance (tickets._rate_info)."""
    rows = (await db.execute(select(CompanyRecurringBilling).where(CompanyRecurringBilling.company_id == company_id))).scalars().all()
    return any(_running(rb, on) for rb in rows)


async def per_service(db: AsyncSession) -> int:
    from app.api.v1.endpoints.settings import get_setting
    try:
        return max(0, int(await get_setting(db, "support_minutes_per_service") or 0))
    except ValueError:
        return 0


async def allowances(db: AsyncSession, on: date, company_id: uuid.UUID | None = None) -> dict[uuid.UUID, Allowance]:
    """{compagnie: minutes de son mois en cours}. Les compagnies d'une même famille (maison mère et succursales) qui
    ont la case « partager » (companies.support_minutes_shared, cochée par défaut) ont UN compteur commun : services
    additionnés, mois de la maison mère la plus haute du groupe qui a des minutes (sinon de la première récurrence),
    et chacun de leurs tickets prend dans ce compteur (TASK-006.46). Une compagnie décochée est indépendante.
    Le même objet Allowance est retourné pour chaque compagnie du groupe ; une compagnie sans minutes n'y est pas."""
    from app.models.company import Company
    n = await per_service(db)
    cos = {cid: (pid, shared, name) for cid, pid, shared, name in (await db.execute(
        select(Company.id, Company.parent_company_id, Company.support_minutes_shared, Company.name))).all()}

    def root(cid):
        seen = {cid}
        while cos.get(cid) and cos[cid][0] and cos[cid][0] not in seen and cos[cid][0] in cos:
            cid = cos[cid][0]
            seen.add(cid)
        return cid

    def depth(cid):
        d, seen = 0, {cid}
        while cos.get(cid) and cos[cid][0] and cos[cid][0] not in seen:
            cid = cos[cid][0]; seen.add(cid); d += 1
        return d

    def key(cid):
        return ("groupe", root(cid)) if cos.get(cid, (None, True))[1] else ("seule", cid)

    # 1) services et premier mois de chaque compagnie qui a une récurrence qui roule
    own: dict[uuid.UUID, list] = {}                     # {compagnie: [services, (start, end), start_date]}
    q = select(CompanyRecurringBilling).options(
        selectinload(CompanyRecurringBilling.lines).selectinload(RecurringBillingLine.catalogue_item))
    for rb in sorted((await db.execute(q)).scalars(), key=lambda r: r.start_date):
        if not _running(rb, on):
            continue
        services = sum(l.qty or 0 for l in rb.lines
                       if l.catalogue_item and l.catalogue_item.gives_support_minutes and not l.is_prorata_credit)
        services /= _MONTHS.get(rb.frequency, 1)
        if services <= 0:
            continue
        if rb.company_id in own:                        # plusieurs récurrences : on additionne, le mois est celui de la première
            own[rb.company_id][0] += services
        else:
            own[rb.company_id] = [services, monthly_cycle(rb.last_invoice_date or rb.start_date, on), rb.start_date]

    # 2) groupes
    pools: dict[tuple, Allowance] = {}
    for cid in sorted(own, key=lambda c: (depth(c), own[c][2])):      # la plus haute d'abord : elle donne le mois
        k = key(cid)
        services, (start, end), _sd = own[cid]
        a = pools.get(k)
        if a:
            a.services += services
        else:
            pools[k] = Allowance(cid, services, 0, start, end)
    for a in pools.values():
        a.minutes = round(a.services * n)
    pools = {k: a for k, a in pools.items() if a.minutes > 0}
    out: dict[uuid.UUID, Allowance] = {}
    for cid in cos:
        a = pools.get(key(cid))
        if a:
            a.members.append(cid)
            a.names[cid] = cos[cid][2]
            out[cid] = a
    for a in pools.values():
        a.members.sort(key=lambda m: (m != a.company_id, depth(m), (a.names.get(m) or "").lower()))

    # 3) minutes déjà prises ce mois-ci par les tickets du groupe
    if out:
        rows = (await db.execute(
            select(TicketSupportMinutes.company_id, TicketSupportMinutes.cycle_start, func.sum(TicketSupportMinutes.seconds))
            .where(TicketSupportMinutes.company_id.in_(list(out)))
            .group_by(TicketSupportMinutes.company_id, TicketSupportMinutes.cycle_start))).all()
        for cid, start, secs in rows:
            if out[cid].cycle_start == start:
                out[cid].used_seconds += int(secs or 0)
    if company_id:
        return {company_id: out[company_id]} if company_id in out else {}
    return out


async def allowance(db: AsyncSession, company_id: uuid.UUID, on: date) -> Allowance | None:
    return (await allowances(db, on, company_id)).get(company_id)


async def take(db: AsyncSession, ticket_id: uuid.UUID, company_id: uuid.UUID, seconds: int, on: date):
    """Prend jusqu'à `seconds` dans les minutes du mois de la compagnie. Retourne (secondes prises, Allowance après la
    prise, ligne enregistrée) ; (0, a, None) s'il n'y a rien à prendre."""
    a = await allowance(db, company_id, on)
    if not a or seconds <= 0 or a.remaining_seconds <= 0:
        return 0, a, None
    took = min(seconds, a.remaining_seconds)
    row = TicketSupportMinutes(ticket_id=ticket_id, company_id=company_id, cycle_start=a.cycle_start, cycle_end=a.cycle_end,
                               seconds=took, allowance_minutes=a.minutes)
    db.add(row)
    a.used_seconds += took
    return took, a, row

