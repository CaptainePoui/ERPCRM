"""Correction ponctuelle (TASK-047.31, GO de Philippe 2026-12-18 « fais les deux ») : apostrophes ’ et guillemets « » …
devenus des caractères de contrôle invisibles (carrés) dans les courriels annoncés « iso-8859-1 » mais écrits en
Windows-1252 (Outlook), et dans le ticket fait à partir d'un d'eux. Chaque caractère U+0080-U+009F redevient son
caractère Windows-1252 (correspondance exacte, un pour un) ; les 5 codes sans équivalent restent tels quels.
Sauvegarde avant : /home/simpleip/backups/avant_apostrophes_cp1252_20261218/. Essai à blanc par défaut ; --apply écrit."""
import asyncio
import re
import sys

from sqlalchemy import or_, select

import app.models  # noqa: F401
from app.core.database import AsyncSessionLocal
from app.models.mailbox import MailMessage
from app.models.ticket import Ticket

C1 = re.compile("[\u0080-\u009f]")


def fix(s: str | None) -> str | None:
    if not s:
        return s
    def one(m):
        try:
            return bytes([ord(m.group())]).decode("cp1252")
        except UnicodeDecodeError:
            return m.group()
    return C1.sub(one, s)


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        n = 0
        for model, cols in ((MailMessage, ("subject", "from_name", "body_text", "body_html")), (Ticket, ("title", "description"))):
            rows = (await db.execute(select(model).where(or_(*[getattr(model, c).op("~")("[\u0080-\u009f]") for c in cols])))).scalars().all()
            for r in rows:
                for c in cols:
                    old = getattr(r, c)
                    new = fix(old)
                    if new != old:
                        left = len(C1.findall(new or ""))
                        print(f"{model.__tablename__} {getattr(r, 'number', r.id)} {c}: {len(C1.findall(old))} corrigé(s), {left} restant(s)")
                        setattr(r, c, new)
                        n += 1
        if apply:
            await db.commit()
            print(f"Écrit : {n} champ(s).")
        else:
            await db.rollback()
            print(f"Essai à blanc : {n} champ(s) à corriger (--apply pour écrire).")


asyncio.run(main("--apply" in sys.argv))
