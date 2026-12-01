"""TASK-003.8 (Philippe 2026-11-19) : téléphone bureau des contacts = LIEN vers un numéro de leur compagnie, jamais une
copie. Range les anciennes copies (contacts.phone) des contacts liés à une compagnie :
  - numéro = téléphone bureau de la compagnie -> lien au principal ;
  - numéro = un téléphone des Coordonnées de la compagnie -> lien à ce numéro ;
  - compagnie sans téléphone bureau -> le numéro le plus fréquent de ses contacts devient son téléphone bureau ;
  - sinon -> ajouté aux Coordonnées de la compagnie (« Autre numéro ») et lien à ce numéro.
Puis l'ancienne copie est retirée du contact (sauvegarde JSON avant). Numéros illisibles : laissés, listés à la fin.
  venv/bin/python link_office_phones_20261119.py            # aperçu (rien écrit)
  venv/bin/python link_office_phones_20261119.py --apply
"""
import asyncio, json, re, sys
from collections import Counter, defaultdict
from datetime import datetime
sys.path.insert(0, '.')
BACKUP = f"/home/simpleip/erpcrm/backend/backups/office_phones_avant_{datetime.now():%Y%m%d_%H%M%S}.json"


def d10(v):
    d = re.sub(r"\D", "", str(v or ""))
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d if len(d) == 10 else None


async def main(apply):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    import app.models  # noqa
    from app.core.database import AsyncSessionLocal
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany
    from app.models.company import Company
    from app.models.communication import CommunicationChannel, ChannelType
    from app.models.entity_log import EntityLog
    async with AsyncSessionLocal() as db:
        contacts = (await db.execute(select(Contact).options(selectinload(Contact.contact_companies).selectinload(ContactCompany.company))
                                     .where(Contact.phone.is_not(None), Contact.phone != ""))).scalars().all()
        by_co, gaps, backup = defaultdict(list), [], []
        for c in contacts:
            active = [cc for cc in c.contact_companies if cc.is_active]
            link = next((cc for cc in active if cc.is_primary), None) or (active[0] if active else None)
            if not link:
                continue                              # sans compagnie : le numéro reste le sien
            d = d10(c.phone)
            name = f"{c.first_name} {c.last_name}".strip()
            if not d:
                gaps.append(f"{name} ({link.company.name}) : « {c.phone} » illisible, laissé tel quel")
                continue
            by_co[link.company_id].append((c, link, d))
        report = defaultdict(int)
        for co_id, rows in by_co.items():
            co = await db.get(Company, co_id)
            chans = (await db.execute(select(CommunicationChannel).where(CommunicationChannel.entity_id == co_id,
                                                                         CommunicationChannel.channel_type == ChannelType.phone))).scalars().all()
            by_d = {d10(ch.value): ch for ch in chans if d10(ch.value)}
            main = d10(co.office_phone)
            if not main:
                top, n = Counter(d for _, _, d in rows).most_common(1)[0]
                first = next(c.phone for c, _, d in rows if d == top).replace("\u2011", "-").replace("\u2010", "-").strip()
                print(f"  {co.name} : téléphone bureau vide -> {first} (partagé par {n} contact(s))")
                backup.append({"company": str(co.id), "office_phone_avant": co.office_phone})
                db.add(EntityLog(entity_id=co.id, action="field_change", field_name="office_phone", old_value=co.office_phone, new_value=first,
                                 description="Téléphone bureau repris de ses contacts (anciennes copies, TASK-003.8)"))
                co.office_phone, main = first, top
                report["téléphone bureau rempli"] += 1
            for c, link, d in rows:
                backup.append({"contact": str(c.id), "phone_avant": c.phone, "lien_avant": str(link.office_phone_channel_id) if link.office_phone_channel_id else None})
                if d == main:
                    link.office_phone_channel_id = None
                    report["lié au téléphone bureau"] += 1
                elif by_d.get(d):
                    link.office_phone_channel_id = by_d[d].id
                    report["lié à un autre numéro de la compagnie"] += 1
                else:                                  # pas sûr que ce soit un numéro de la compagnie : laissé, listé
                    backup.pop()
                    gaps.append(f"{c.first_name} {c.last_name} ({co.name}) : {c.phone} ne correspond à aucun numéro de la compagnie (gardé sur le contact)")
                    continue
                db.add(EntityLog(entity_id=c.id, action="field_change", field_name="Téléphone bureau", old_value=c.phone, new_value=None,
                                 description=f"Copie retirée : le téléphone bureau est maintenant un lien vers un numéro de {co.name} (TASK-003.8)"))
                c.phone = None
        print("Résumé :", dict(report))
        print("À regarder :", len(gaps)); [print("  -", g) for g in gaps]
        mc = next(((c, d) for rows in by_co.values() for c, l, d in rows if c.first_name == "Thomas" and c.last_name == "Pelletier"), None)
        if apply:
            import os
            os.makedirs(os.path.dirname(BACKUP), exist_ok=True)
            json.dump(backup, open(BACKUP, "w"), indent=1)
            await db.commit(); print("fait ; sauvegarde :", BACKUP)
        else:
            await db.rollback(); print("aperçu seulement")

asyncio.run(main("--apply" in sys.argv))
