"""TASK-002.8 : Guimond Lavallee Inc. = ancien nom d'Audacie (Philippe 2026-10-15, rappele 2026-11-18 : « ce n'est pas deux
compagnies, c'est une compagnie qui a change de nom »). La 2e fiche « Guimond Lavallee Inc. » (venue de l'import) disparait :
tout ce qu'elle avait passe sur Audacie, et « Guimond Lavallee Inc. » devient un ancien nom d'Audacie.
  venv/bin/python rename_guimond_to_audacie_20261118.py           # apercu
  venv/bin/python rename_guimond_to_audacie_20261118.py --apply
"""
import asyncio
import json
import sys
from datetime import date

sys.path.insert(0, '.')
AUDACIE = 'b747b83c-7420-44d8-b226-7d37bafeb4a1'
GUIMOND = '2665a55c-1381-4771-a967-335dd3e05b2c'


async def main(apply: bool):
    from sqlalchemy import select, text, update
    from app.core.database import AsyncSessionLocal
    from app.core import merge
    from app.models.entity_log import EntityLog
    from app.models.former_info import FormerInfo
    async with AsyncSessionLocal() as db:
        # ses 2 numeros (chez ScopServ, aucun lien SIPV) passent a Audacie, sinon le regroupement refuse
        await db.execute(text("update dids set company_id = :a where company_id = :g and sipv_tenant_did_id is null"),
                         {"a": AUDACIE, "g": GUIMOND})
        print(json.dumps(await merge.company_preview(db, AUDACIE, GUIMOND), ensure_ascii=False, default=str))
        if not apply:
            await db.rollback()
            return
        await db.commit()
        keep = await merge.merge_companies(db, AUDACIE, GUIMOND, {}, None)    # commit fait ici
        # ancien nom date (1re facture sous ce nom) ; meme telephone ecrit autrement = pas une ancienne coordonnee
        rows = (await db.execute(select(FormerInfo).where(FormerInfo.entity_id == keep.id))).scalars().all()
        for f in rows:
            if f.kind == 'name' and f.value == 'Guimond Lavallée Inc.':
                f.valid_from = date(2020, 3, 24)
                f.note = ("Changement de nom : Guimond Lavallée Inc. est devenue Audacie (Philippe 2026-10-15). Dernière facture "
                          "sous l'ancien nom 2024-10-15, première sous Audacie 2025-09-03 ; date exacte du changement inconnue.")
            elif f.kind == 'phone' and f.value == '450-855-4646':
                await db.delete(f)
        await db.execute(update(EntityLog).where(EntityLog.entity_id == keep.id, EntityLog.action == 'merged',
                                                 EntityLog.description.like('Fusion avec Guimond Lavallée%'))
                         .values(field_name='Changement de nom',
                                 description=EntityLog.description.op('||')(' — ancien nom de la compagnie, pas une autre compagnie (Philippe).')))
        await db.commit()
        print('fait')


if __name__ == '__main__':
    asyncio.run(main('--apply' in sys.argv))
