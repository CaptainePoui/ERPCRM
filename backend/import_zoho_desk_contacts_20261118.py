"""Import des contacts de Zoho Desk dans leur compagnie (TASK-003.7, GO de Philippe 2026-11-18 : « fais les 182 »).

Lecture seule cote Zoho (cle Desk, meme acces que import_zoho_desk_tickets_20261114.py).
  venv/bin/python import_zoho_desk_contacts_20261118.py            # essai a blanc (rien n'est ecrit)
  venv/bin/python import_zoho_desk_contacts_20261118.py --apply    # une seule transaction

Seulement les contacts dont la compagnie ERPCRM est SURE (une seule compagnie possible) :
  nom du compte Zoho = nom / nom legal / ancien nom d'une compagnie ; sinon compte Zoho dont les tickets importes (Z-…)
  vont tous a la meme compagnie ; sinon les tickets du contact ; sinon son courriel deja connu (mail_match.by_address).
Deja dans ERPCRM (meme courriel) : rien n'est change sauf le lien a la compagnie s'il manque.
Meme nom ou meme telephone qu'un contact existant, sans meme courriel : laisse de cote et liste (a voir avec Philippe).
Relancable : un contact deja cree a le meme courriel, ou le meme nom s'il n'a pas de courriel. Aucun courriel envoye.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import import_zoho_desk_tickets_20261114 as Z  # noqa: E402  (token, get, paged, norm, CACHE)

CACHE_FILE = os.path.expanduser('~/zoho_desk_cache_contacts.json')

# Reponses de Philippe 2026-11-18 sur les 5 cas « a voir » (courriel Zoho -> decision)
#  nouveau : une autre personne du meme nom (« il y a deux Johanne Lebeau », « Mathieu Avenir » = nom de famille a venir)
#  (courriel du contact existant, lier) : la meme personne ; lier = aussi relier a la compagnie de Zoho
DECISIONS = {
    'jlebeau@kdocreativita.com': 'nouveau',
    'mathieu@cpdimension.com': 'nouveau',
    'sp.info@rdnetwork.ca': ('spaquin@scopserv.com', True),     # travaille pour ScopServ, sa compagnie = RDNetwork
    'cpaquet@nolegia.net': ('charles@nolegia.net', False),     # Nolegia fait le reseau de HRH (case Reseau deja remplie)
    'lmandeville@audacie.com': ('nom:Louis Mandeville', True),  # Guimond Lavallee = l'ancienne Audacie
}


def fetch() -> dict:
    if os.path.exists(CACHE_FILE) and '--refetch' not in sys.argv:
        return json.load(open(CACHE_FILE))
    d = {'contacts': Z.paged('contacts'), 'accounts': Z.paged('accounts')}
    json.dump(d, open(CACHE_FILE, 'w'))
    return d


def clean(v):
    v = (v or '').strip()
    return v or None


async def main(apply: bool):
    from sqlalchemy import select
    from app.core.database import AsyncSessionLocal
    from app.core import mail_match, duplicates
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany
    from app.models.entity import Entity, EntityType
    from app.models.entity_log import EntityLog
    from app.models.former_info import FormerInfo
    from app.models.ticket import Ticket

    D = fetch()
    accs = {a['id']: a['accountName'] for a in D['accounts']}
    async with AsyncSessionLocal() as db:
        names: dict = {}
        for cid, n, ln in (await db.execute(select(Company.id, Company.name, Company.legal_name))).all():
            for v in (n, ln):
                if v and Z.norm(v):
                    names.setdefault(Z.norm(v), set()).add(cid)
        for eid, v in (await db.execute(select(FormerInfo.entity_id, FormerInfo.value).where(FormerInfo.kind == 'name'))).all():
            if Z.norm(v):
                names.setdefault(Z.norm(v), set()).add(eid)
        conames = dict((await db.execute(select(Company.id, Company.name))).all())
        names = {k: {c for c in v if c in conames} for k, v in names.items()}

        # Compte Zoho / contact Zoho -> compagnie, appris des tickets deja importes (Z-<n°>)
        tick = {}
        for f in os.listdir(Z.CACHE):
            t = json.load(open(os.path.join(Z.CACHE, f)))['ticket']
            tick[str(t['ticketNumber'])] = (t.get('accountId'), t.get('contactId'))
        by_acc: dict = {}; by_contact: dict = {}
        for num, cid in (await db.execute(select(Ticket.number, Ticket.company_id).where(Ticket.number.like('Z-%')))).all():
            a, c = tick.get(num[2:], (None, None))
            if a and cid:
                by_acc.setdefault(a, set()).add(cid)
            if c and cid:
                by_contact.setdefault(c, set()).add(cid)

        report = {'crees': [], 'lien_ajoute': [], 'deja_lie': 0, 'a_voir': [], 'sans_compagnie': 0, 'doublon_zoho': 0}
        seen_mail = set()
        for c in D['contacts']:
            email = (c.get('email') or '').strip().lower() or None
            first, last = clean(c.get('firstName')) or '', clean(c.get('lastName')) or ''
            if not (first or last):
                continue
            # nos propres adresses et les contacts de test (PhilResto Norm103, skytest…) : jamais repris
            if (email and email.split('@')[-1] in ('simpleip.tel', 'simpleip.tech')) or 'test' in f"{first}{last}".lower() \
                    or f"{first} {last}".strip().lower() == "sky boby":
                report['test'] = report.get('test', 0) + 1
                continue
            an = accs.get(c.get('accountId'))
            co = how = None
            if an and len(names.get(Z.norm(an), ())) == 1:
                co, how = next(iter(names[Z.norm(an)])), 'nom'
            elif c.get('accountId') and len(by_acc.get(c['accountId'], ())) == 1:
                co, how = next(iter(by_acc[c['accountId']])), 'compte_tickets'
            elif len(by_contact.get(c['id'], ())) == 1:
                co, how = next(iter(by_contact[c['id']])), 'ses_tickets'
            elif email:
                x, _ = await mail_match.by_address(db, email)
                if x:
                    co, how = x, 'courriel'
            if not co:
                report['sans_compagnie'] += 1
                continue
            if email and email in seen_mail:
                report['doublon_zoho'] += 1
                continue
            if email:
                seen_mail.add(email)
            label = f"{first} {last}".strip() + (f" <{email}>" if email else '') + f" -> {conames[co]} ({how})"

            dec = DECISIONS.get(email or '')
            if isinstance(dec, tuple):
                key, link = dec
                q = select(Contact)
                if key.startswith('nom:'):
                    f_, l_ = key[4:].split(' ', 1)
                    q = q.where(Contact.first_name == f_, Contact.last_name == l_)
                else:
                    q = q.where((Contact.email.ilike(key)) | (Contact.email_other.ilike(key)))
                ex = (await db.execute(q)).scalars().all()
                if len(ex) != 1:
                    report['a_voir'].append(label + f' — décision de Philippe, mais {len(ex)} contact(s) trouvé(s) pour {key}')
                    continue
                ex = ex[0]
                if email not in {(ex.email or '').lower(), (ex.email_other or '').lower()}:
                    field = 'email' if not ex.email else 'email_other' if not ex.email_other else None
                    if field:
                        report['courriel_ajoute'] = report.get('courriel_ajoute', []) + [label]
                        if apply:
                            setattr(ex, field, email)
                            db.add(EntityLog(contact_id=ex.id, action='updated', field_name=field, new_value=email,
                                             description='Courriel repris de Zoho Desk'))
                if link and not (await db.execute(select(ContactCompany).where(ContactCompany.contact_id == ex.id,
                                                                               ContactCompany.company_id == co))).scalar_one_or_none():
                    report['lien_ajoute'].append(label)
                    if apply:
                        db.add(ContactCompany(contact_id=ex.id, company_id=co, email=email, is_primary=False))
                        db.add(EntityLog(entity_id=co, action='contact_linked',
                                         description=f"Contact « {ex.first_name} {ex.last_name} » lié (repris de Zoho Desk)"))
                        await db.flush()
                continue

            phones = (c.get('phone'), c.get('mobile'))
            found = await duplicates.similar_contacts(db, first, last, email, phones)
            same_mail = [f for f in found if 'même courriel' in f['raison']]
            # meme telephone seulement = le numero du bureau partage par les collegues : pas un doublon
            found = [f for f in found if not (f['raison'] == 'même téléphone' and conames[co] in f['compagnies'])]
            same_person = [f for f in found if 'même nom' in f['raison'] and conames[co] in f['compagnies']]
            if dec != 'nouveau' and not same_mail and len(same_person) == 1:
                # meme personne, meme compagnie, autre adresse (Joanie Juteau finances@ / comptable@) : 2e courriel
                ex = await db.get(Contact, same_person[0]['id'])
                if email and email not in {(ex.email or '').lower(), (ex.email_other or '').lower()}:
                    if not ex.email_other:
                        report['courriel_ajoute'] = report.get('courriel_ajoute', []) + [label]
                        if apply:
                            field = 'email' if not ex.email else 'email_other'
                            setattr(ex, field, email)
                            db.add(EntityLog(contact_id=ex.id, action='updated', field_name=field, new_value=email,
                                             description='2e courriel repris de Zoho Desk'))
                        continue
                    report['a_voir'].append(label + f" — même personne, déjà 2 courriels ({ex.email}, {ex.email_other})")
                    continue
                report['deja_lie'] += 1
                continue
            if dec == 'nouveau':
                found = same_mail          # une autre personne du meme nom, mais le meme courriel = deja cree
            if same_mail or found:
                if len(same_mail) == 1 or (len(found) == 1 and not email and 'même nom' in found[0]['raison']
                                           and conames[co] in found[0]['compagnies']):
                    ex_id = (same_mail or found)[0]['id']
                    linked = (await db.execute(select(ContactCompany).where(ContactCompany.contact_id == ex_id,
                                                                            ContactCompany.company_id == co))).scalar_one_or_none()
                    if linked:
                        report['deja_lie'] += 1
                    else:
                        report['lien_ajoute'].append(label)
                        if apply:
                            db.add(ContactCompany(contact_id=ex_id, company_id=co, email=email, is_primary=False))
                            db.add(EntityLog(entity_id=co, action='contact_linked',
                                             description=f"Contact « {first} {last} » lié (repris de Zoho Desk)"))
                    continue
                report['a_voir'].append(label + ' — ' + '; '.join(f"{f['nom']} ({f['raison']}, {f['compagnies'] or 'aucune compagnie'})" for f in found))
                continue

            report['crees'].append(label)
            if apply:
                ent = Entity(entity_type=EntityType.person)
                db.add(ent)
                await db.flush()
                db.add(Contact(id=ent.id, first_name=first, last_name=last, email=email,
                               phone=clean(c.get('phone')), mobile=clean(c.get('mobile'))))
                await db.flush()
                db.add(ContactCompany(contact_id=ent.id, company_id=co, email=email, is_primary=False))
                db.add(EntityLog(entity_id=co, action='contact_linked',
                                 description=f"Contact « {first} {last} » ajouté (repris de Zoho Desk)"))
                await db.flush()
        if apply:
            await db.commit()
        else:
            await db.rollback()

    print(f"{'ENREGISTRE' if apply else 'ESSAI A BLANC'} : {len(report['crees'])} crees, {len(report['lien_ajoute'])} liens ajoutes, "
          f"{report['deja_lie']} deja lies, {len(report['a_voir'])} a voir, {report['sans_compagnie']} sans compagnie sure, "
          f"{report['doublon_zoho']} en double dans Zoho, {report.get('test', 0)} de test ou a nous")
    for k in ('lien_ajoute', 'courriel_ajoute', 'a_voir', 'crees'):
        print(f"\n== {k} ==")
        for x in report.get(k, []):
            print('  ', x)


if __name__ == '__main__':
    asyncio.run(main('--apply' in sys.argv))
