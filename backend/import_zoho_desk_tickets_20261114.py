"""TASK-006.29 (GO Philippe 2026-11-14 : « go pour l'import de ticket ») : reprise des tickets de Zoho Desk dans ERPCRM.

Lecture seule cote Zoho (cle Desk.tickets/basic/contacts/search.READ, /home/simpleip/.config/erpcrm/zoho_token_desk.json).

  venv/bin/python import_zoho_desk_tickets_20261114.py fetch            # telecharge tout dans ~/zoho_desk_cache (reprend ou il en etait)
  venv/bin/python import_zoho_desk_tickets_20261114.py import [--limit N] [--apply]

Chaque ticket Zoho devient un ticket ERPCRM numerote « Z-<n° Zoho> » (jamais importe deux fois) :
- compagnie : nom du compte Zoho = nom, nom legal ou ancien nom (former_infos) d'une compagnie ; sinon courriel du contact
  (core/mail_match.by_address). Introuvable = laisse de cote et liste a la fin (rien d'invente) ;
- contact : par courriel (meme regle) ; statut : Ferme facture -> facture, Ferme -> ferme (date de fermeture de Zoho),
  En attente -> en_attente_client, sinon ouvert ; non facturable ; tous assignes a Philippe ;
- demande = description ; conversations = messages (agent -> tech, client -> client), dates d'origine, texte sans les
  citations ; notes privees = messages tech « Note interne » ; temps saisi dans Zoho = periodes de chrono fermees
  (stop_source « zoho_import »). Pieces jointes : pas reprises (le lien vers le ticket Zoho est garde dans la description).
Aucun courriel n'est envoye (insertion directe, pas par les endpoints).
"""
import asyncio
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from html.parser import HTMLParser

CONF = '/home/simpleip/.config/erpcrm/'
CACHE = os.path.expanduser('~/zoho_desk_cache')
ORG = '730457042'
_tok = [None, 0.0]


# ── Zoho Desk (lecture) ─────────────────────────────────────────────────────

def token() -> str:
    if _tok[0] and time.time() - _tok[1] < 3000:
        return _tok[0]
    sc = json.load(open(CONF + 'zoho_selfclient.json'))
    tk = json.load(open(CONF + 'zoho_token_desk.json'))
    data = urllib.parse.urlencode({'refresh_token': tk['refresh_token'], 'client_id': sc['client_id'],
                                   'client_secret': sc['client_secret'], 'grant_type': 'refresh_token'}).encode()
    r = json.load(urllib.request.urlopen('https://accounts.zoho.com/oauth/v2/token', data, timeout=30))
    _tok[0], _tok[1] = r['access_token'], time.time()
    return _tok[0]


def get(path: str, **params):
    u = 'https://desk.zoho.com/api/v1/' + path + ('?' + urllib.parse.urlencode(params) if params else '')
    for i in range(6):
        try:
            q = urllib.request.Request(u, headers={'Authorization': 'Zoho-oauthtoken ' + token(), 'orgId': ORG})
            with urllib.request.urlopen(q, timeout=60) as r:
                b = r.read()
                return json.loads(b) if b else {}
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(5 * (i + 1)); continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(5 * (i + 1))
    raise RuntimeError(f'Zoho ne repond pas : {u}')


def paged(path: str, **params) -> list:
    out, start = [], 1
    while True:
        r = get(path, limit=100, **{'from': start}, **params)
        rows = r.get('data', [])
        out += rows
        if len(rows) < 100:
            return out
        start += 100


def fetch():
    os.makedirs(CACHE, exist_ok=True)
    dep = get('departments')['data'][0]['id']
    listing = paged('tickets') + paged('tickets/archivedTickets', departmentId=dep)
    ids = list(dict.fromkeys(t['id'] for t in listing))
    print(f'{len(ids)} tickets dans Zoho (actifs + archives)')
    accounts: dict = {}
    for n, tid in enumerate(ids, 1):
        path = os.path.join(CACHE, f'{tid}.json')
        if os.path.exists(path):
            continue
        t = get(f'tickets/{tid}', include='contacts,assignee')
        threads = []
        for th in paged(f'tickets/{tid}/threads'):
            full = get(f"tickets/{tid}/threads/{th['id']}")
            threads.append({**th, 'content': full.get('content'), 'contentType': full.get('contentType'),
                            'fromEmailAddress': full.get('fromEmailAddress')})
        comments = paged(f'tickets/{tid}/comments')
        times = paged(f'tickets/{tid}/timeEntry')
        acc = t.get('accountId')
        if acc and acc not in accounts:
            accounts[acc] = get(f'accounts/{acc}').get('accountName')
        json.dump({'ticket': t, 'threads': threads, 'comments': comments, 'time': times,
                   'account_name': accounts.get(acc)}, open(path + '.tmp', 'w'), ensure_ascii=False)
        os.replace(path + '.tmp', path)
        if n % 25 == 0:
            print(f'  {n}/{len(ids)}', flush=True)
    print('Telechargement termine :', CACHE)


# ── Texte ───────────────────────────────────────────────────────────────────

class _Text(HTMLParser):
    BLOCK = {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'table'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('blockquote', 'style', 'script', 'head'):
            self.skip += 1
        elif tag in self.BLOCK and not self.skip:
            self.out.append('\n')

    def handle_endtag(self, tag):
        if tag in ('blockquote', 'style', 'script', 'head'):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK and not self.skip:
            self.out.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


_QUOTE = re.compile(r'^[-\s>]*(Le .{5,160} a écrit\s*:?|On .{5,160} wrote\s*:?|-{2,}\s*(Original Message|Message d\'origine)|De\s*:\s.+|From\s*:\s.+|_{8,})[\s-]*$',
                    re.I | re.M)


def to_text(content: str | None, kind: str | None = 'text/html') -> str:
    if not content:
        return ''
    if kind and 'html' in kind or '<' in content:
        p = _Text(); p.feed(content); s = ''.join(p.out)
    else:
        s = html.unescape(content)
    s = s.replace('\xa0', ' ')
    m = _QUOTE.search(s)                 # citation de l'ancien courriel : coupee
    if m and m.start() > 0:
        s = s[:m.start()]
    lines = [ln.rstrip() for ln in s.splitlines()]
    s = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()
    return s


def norm(t: str | None) -> str:
    t = unicodedata.normalize('NFKD', (t or '').lower())
    t = ''.join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r'\b(inc|incorporee|ltee|limitee|ltd|llc|enr|senc|s e n c r l|corp|corporation|cie)\b', ' ', re.sub(r'[^a-z0-9]+', ' ', t))
    return ''.join(t.split())


def ts(v: str | None):
    return datetime.fromisoformat(v.replace('Z', '+00:00')) if v else None


# ── Import ──────────────────────────────────────────────────────────────────

async def do_import(limit: int | None, apply: bool):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from sqlalchemy import select, func
    from app.core.database import AsyncSessionLocal
    from app.core import mail_match
    from app.models.company import Company
    from app.models.former_info import FormerInfo
    from app.models.ticket import Ticket, TicketMessage, TicketTimePeriod
    from app.models.user import User

    files = sorted(f for f in os.listdir(CACHE) if f.endswith('.json'))
    data = [json.load(open(os.path.join(CACHE, f))) for f in files]
    data.sort(key=lambda d: int(d['ticket']['ticketNumber']))
    async with AsyncSessionLocal() as db:
        names: dict = {}
        for cid, n, ln, active in (await db.execute(select(Company.id, Company.name, Company.legal_name, Company.is_active))).all():
            for v in (n, ln):
                if v and norm(v):
                    names.setdefault(norm(v), []).append((cid, active))
        for eid, v in (await db.execute(select(FormerInfo.entity_id, FormerInfo.value).where(FormerInfo.kind == 'name'))).all():
            if norm(v):
                names.setdefault(norm(v), []).append((eid, True))
        users = {u.email.lower(): u.id for u in (await db.execute(select(User))).scalars().all() if u.email}
        philippe = users.get('philippe@simpleip.tel')
        existing = set((await db.execute(select(Ticket.number).where(Ticket.number.like('Z-%')))).scalars().all())
        report = {'importes': 0, 'deja': 0, 'sans_compagnie': [], 'par_nom': 0, 'par_courriel': 0, 'par_compte': 0, 'par_domaine': 0,
                  'par_nom_proche': 0, 'messages': 0, 'notes': 0, 'periodes': 0, 'statuts': {}}

        # 1re passe : nom exact (nom, nom legal, ancien nom) puis courriel connu du contact
        match: dict = {}
        for d in data:
            t = d['ticket']
            contact = t.get('contact') or {}
            email = (contact.get('email') or t.get('email') or '').strip().lower()
            company_id = contact_id = None; how = None
            cands = list(dict.fromkeys(cid for cid, _a in names.get(norm(d.get('account_name')), []))) if d.get('account_name') else []
            if len(cands) == 1:
                company_id, how = cands[0], 'par_nom'
            if email:
                c_co, contact_id = await mail_match.by_address(db, email)
                if not company_id and c_co:
                    company_id, how = c_co, 'par_courriel'
            match[t['id']] = [company_id, contact_id, how, email]
        # Compte Zoho -> compagnie, appris des tickets deja reconnus du meme compte (seulement s'ils sont tous d'accord)
        by_acc: dict = {}
        for d in data:
            acc, m = d['ticket'].get('accountId'), match[d['ticket']['id']]
            if acc and m[0]:
                by_acc.setdefault(acc, set()).add(m[0])
        PUBLIC = {'hotmail.com', 'gmail.com', 'icloud.com', 'yahoo.com', 'yahoo.ca', 'outlook.com', 'live.com', 'videotron.ca', 'bell.net', 'sympatico.ca'}
        import difflib
        keys = list(names)
        for d in data:
            t = d['ticket']; m = match[t['id']]
            if m[0]:
                continue
            acc = t.get('accountId')
            if acc and len(by_acc.get(acc, ())) == 1:
                m[0], m[2] = next(iter(by_acc[acc])), 'par_compte'; continue
            dom = m[3].split('@')[-1] if '@' in m[3] else ''
            if dom and dom not in PUBLIC:
                c = await mail_match.by_domain(db, dom)
                if c:
                    m[0], m[2] = c, 'par_domaine'; continue
            an = norm(d.get('account_name'))
            if len(an) >= 3:                # nom tres proche (« PISCINES ET SPAS POSEIDON » / « Piscine et Spa Paseidon ») ou qui commence pareil
                pre = {cid for k in keys if len(k) >= 3 and (an.startswith(k) or k.startswith(an)) for cid, _a in names[k]}
                if len(pre) == 1:
                    m[0], m[2] = next(iter(pre)), 'par_nom_proche'; continue
                sc = sorted(((difflib.SequenceMatcher(None, an, k).ratio(), k) for k in keys), reverse=True)[:2]
                if sc and sc[0][0] >= 0.85 and (len(sc) < 2 or sc[1][0] < sc[0][0] - 0.05):
                    ids = {cid for cid, _a in names[sc[0][1]]}
                    if len(ids) == 1:
                        m[0], m[2] = next(iter(ids)), 'par_nom_proche'
        for d in data:                      # meme compte Zoho : les tickets reconnus a la 2e passe aident ceux qui restent
            acc, m = d['ticket'].get('accountId'), match[d['ticket']['id']]
            if acc and m[0]:
                by_acc.setdefault(acc, set()).add(m[0])
        for d in data:
            acc, m = d['ticket'].get('accountId'), match[d['ticket']['id']]
            if not m[0] and acc and len(by_acc.get(acc, ())) == 1:
                m[0], m[2] = next(iter(by_acc[acc])), 'par_compte'

        if '--show-matches' in sys.argv:
            conames = dict((await db.execute(select(Company.id, Company.name))).all())
            seen = {}
            for d in data:
                m = match[d['ticket']['id']]
                if m[0] and m[2] not in ('par_nom',):
                    k = (d.get('account_name') or '—', m[3].split('@')[-1] if '@' in m[3] else '', conames.get(m[0]), m[2])
                    seen[k] = seen.get(k, 0) + 1
            for k, n in sorted(seen.items(), key=lambda x: (x[0][3], x[0][2] or '')):
                print(f'  {n:3} {k[3]:15} {k[0][:40]:40} @{k[1]:28} -> {k[2]}')
        done = 0
        for d in data:
            t = d['ticket']
            number = f"Z-{t['ticketNumber']}"
            if number in existing:
                report['deja'] += 1; continue
            if limit and done >= limit:
                break
            company_id, contact_id, how, email = match[t['id']]
            if how:
                report[how] += 1
            if not company_id:
                report['sans_compagnie'].append(f"{number} · compte « {d.get('account_name') or '—'} » · {email or 'sans courriel'} · {t.get('subject')}")
                continue
            st_type = t.get('statusType')
            # Statuts ERPCRM : « Fermé facturé » de Zoho = facture (deja facture), autre fermeture = ferme
            status = ('facture' if 'factur' in (t.get('status') or '').lower() else 'ferme') if st_type == 'Closed' \
                else 'en_attente_client' if st_type == 'On Hold' else 'ouvert'
            report['statuts'][f"{t.get('status')} -> {status}"] = report['statuts'].get(f"{t.get('status')} -> {status}", 0) + 1
            assigned = philippe          # Philippe 2026-11-14 : « assigne tous les tickets a Philippe »
            desc = to_text(t.get('description'))
            link = t.get('webUrl')
            ticket = Ticket(company_id=company_id, contact_id=contact_id, assigned_to_id=assigned, number=number,
                            title=(t.get('subject') or f'Ticket Zoho {t["ticketNumber"]}')[:255],
                            description=(desc + (f'\n\n(Repris de Zoho Desk, ticket {t["ticketNumber"]} : {link})' if link else '')).strip(),
                            priority='urgent' if (t.get('priority') or '').lower() in ('high', 'haute', 'urgent') else 'normal',
                            status=status, is_billable=False, created_at=ts(t.get('createdTime')),
                            updated_at=ts(t.get('modifiedTime')) or ts(t.get('createdTime')),
                            closed_at=ts(t.get('closedTime')) if status in ('ferme', 'facture') else None)
            db.add(ticket)
            await db.flush()
            dn = norm(desc)
            for th in sorted(d['threads'], key=lambda x: x.get('createdTime') or ''):
                body = to_text(th.get('content'), th.get('contentType'))
                if not body or (dn and norm(body) == dn):         # la demande elle-meme : deja la description
                    continue
                a = th.get('author') or {}
                is_agent = a.get('type') == 'AGENT'
                db.add(TicketMessage(ticket_id=ticket.id, author_kind='tech' if is_agent else 'client',
                                     user_id=(users.get((a.get('email') or '').lower()) or philippe) if is_agent else None,
                                     body=body, created_at=ts(th.get('createdTime')), updated_at=ts(th.get('createdTime'))))
                report['messages'] += 1
            for c in d['comments']:
                body = to_text(c.get('content'), 'text/html')
                if body:
                    db.add(TicketMessage(ticket_id=ticket.id, author_kind='tech', user_id=philippe, body='Note interne : ' + body,
                                         created_at=ts(c.get('commentedTime')), updated_at=ts(c.get('commentedTime'))))
                    report['notes'] += 1
            for te in d['time']:
                secs = int(te.get('hoursSpent') or 0) * 3600 + int(te.get('minutesSpent') or 0) * 60 + int(te.get('secondsSpent') or 0)
                start = ts(te.get('executedTime') or te.get('createdTime'))
                if secs > 0 and start:
                    db.add(TicketTimePeriod(ticket_id=ticket.id, user_id=philippe, started_at=start, ended_at=start + timedelta(seconds=secs),
                                            stop_source='zoho_import'))
                    report['periodes'] += 1
            report['importes'] += 1
            done += 1
        print(json.dumps({k: v for k, v in report.items() if k != 'sans_compagnie'}, ensure_ascii=False, indent=1))
        print(f"Sans compagnie ({len(report['sans_compagnie'])}) :")
        for x in report['sans_compagnie']:
            print('  -', x)
        if apply:
            await db.commit(); print('ENREGISTRE')
        else:
            await db.rollback(); print('ESSAI SEULEMENT (rien enregistre) : ajouter --apply')


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'fetch':
        fetch()
    elif cmd == 'import':
        lim = int(sys.argv[sys.argv.index('--limit') + 1]) if '--limit' in sys.argv else None
        asyncio.run(do_import(lim, '--apply' in sys.argv))
    else:
        print(__doc__)
