"""Ce que le client voit d'un message du technicien, réécrit par Zéko (TASK-006.25, GO de Philippe 2026-11-17).

Chaque message du technicien est réécrit UNE fois, en tâche de fond, dès qu'il est écrit (ou quand on prépare un courriel
pour un ancien ticket) : au moment d'envoyer, l'aperçu est déjà prêt. Le technicien relit et corrige dans l'aperçu ; ses
corrections servent d'exemples aux prochaines réécritures (« avec apprentissage ce serait cool »).

Philippe 2026-11-17 : Zéko ne parle jamais au client d'une autre IA que lui -- « je vais d'abord écrire à Claude… » devient
« le technicien … a fait des recherches ». Vérifié par le programme (FORBIDDEN), pas seulement demandé au modèle : un texte
qui en parle encore reste « erreur » et le courriel ne part pas tant que le technicien ne l'a pas corrigé.
"""
import asyncio
import logging
import re

from sqlalchemy import select, update

from app.core import ticket_attachments
from app.core.database import AsyncSessionLocal

log = logging.getLogger(__name__)

READY = ("pret", "vide")
NOTHING = "RIEN"
# « IA » / « AI » en majuscules seulement (sinon « j'ai » serait refusé)
FORBIDDEN = re.compile(r"(?i:\b(?:claude|chat\s*gpt|gpt|gemini|copilot|openai|anthropic|mistral|llama|z[ée]ko|intelligence artificielle)\b)|\b(?:IA|AI)\b")

PROMPT = """Tu réécris la note interne d'un technicien pour le client, dans le compte rendu de son ticket de soutien technique.

Règles :
- Français clair et poli, pour monsieur et madame tout le monde ; phrases courtes.
- Le nom du technicien est déjà écrit au-dessus de son texte : ne l'écris jamais et n'écris pas « Le technicien » ; commence directement par le verbe au passé composé, sans sujet : « A effectué… », « A vérifié… ». Les phrases suivantes commencent par « Il a… ».
- Seulement les faits de la note : ce qui a été fait, vérifié, trouvé, et le résultat. N'invente rien, n'ajoute aucune étape.
- Une phrase écrite DIRECTEMENT au client (« pour vous », « pour toi », « votre compagnie », « vous êtes », une question au client, une disponibilité ou une offre du technicien) : garde-la mot pour mot, au « je », sans la raccourcir ni la mettre au passé ; corrige seulement les fautes et les mots répétés. Les détails techniques autour, eux, sont réécrits comme d'habitude.
  Exemple : « Pour vous je je suis libre tout le temps » → « Pour vous, je suis libre tout le temps. »
- Une phrase adressée à l'assistant du technicien, pas au client (lui dire d'ouvrir un fichier, de créer un rendez-vous, le corriger ou lui expliquer quelque chose) : ne la reprends pas. Si la note ne contient que ça, réponds exactement : RIEN
  Exemples : « Oui oui tu peux ouvrir ce fichier » → RIEN ; « Non pas à 8 h demain, je ne comprends pas pourquoi tu dis ça » → RIEN
- Ne parle jamais d'un outil d'intelligence artificielle (Claude, ChatGPT, Gemini, Copilot ou autre), ni d'un assistant : une recherche ou une question posée à une IA devient « a fait des recherches ».
- Aucun mot de passe, aucune adresse IP, rien sur l'organisation interne (à qui le technicien écrit, ce qu'il fera avant ou après pour lui-même).
- Une note où le technicien consulte, écrit ou pose une question à une IA ou à quelqu'un pour avancer est du travail : écris qu'il a fait des recherches, et dans quel but.
  Exemple : « Je vais d'abord écrire à Claude pour lui dire où on est rendu, après je vais tester le bouton d'attente de réponse » → « A fait des recherches pour tester le bouton d'attente de réponse. »
- Si la note n'apprend rien au client (seulement « ok », un merci, une remarque sans aucune action), réponds exactement : RIEN
- Réponds seulement par le texte final, sans guillemets, sans titre, sans introduction.
{examples}
Ticket : {title}
Demande du client : {request}
{before}
Note du technicien à réécrire :
{note}"""


async def _examples(db) -> str:
    """Les 5 dernières corrections du technicien : note -> texte final (il a changé ce que Zéko avait écrit)."""
    from app.models.ticket import TicketMessage
    rows = (await db.execute(
        select(TicketMessage).where(TicketMessage.client_text_ai.is_not(None), TicketMessage.client_text.is_not(None),
                                    TicketMessage.client_text != TicketMessage.client_text_ai)
        .order_by(TicketMessage.updated_at.desc()).limit(5))).scalars().all()
    if not rows:
        return ""
    ex = "\n".join(f"- Note : {ticket_attachments.strip_markers(m.body)[:600]}\n  Texte attendu : {m.client_text[:600]}" for m in rows)
    return f"\nExemples corrigés par le technicien (suis ce style) :\n{ex}\n"


async def rewrite(message_id) -> str:
    """Réécrit un message ; retourne l'état final (pret, vide, erreur)."""
    from app.core import zeko
    from app.models.ticket import Ticket, TicketMessage
    async with AsyncSessionLocal() as db:
        m = await db.get(TicketMessage, message_id)
        if not m or m.client_text_state != "a_faire":
            return m.client_text_state if m else "absent"
        t = await db.get(Ticket, m.ticket_id)
        body = ticket_attachments.strip_markers(m.body)
        if not body:
            m.client_text_state, m.client_text, m.client_text_ai = "vide", "", ""
            await db.commit()
            return "vide"
        msgs = (await db.execute(select(TicketMessage).where(TicketMessage.ticket_id == m.ticket_id,
                                                             TicketMessage.created_at < m.created_at)
                                 .order_by(TicketMessage.created_at.desc()).limit(4))).scalars().all()
        before = "\n".join(f"- {'Client' if x.author_kind == 'client' else 'Technicien'} : {(x.client_text if x.client_text_state == 'pret' else ticket_attachments.strip_markers(x.body))[:400]}"
                           for x in reversed(msgs) if x.author_kind in ("tech", "client"))
        prompt = PROMPT.format(examples=await _examples(db), title=t.title,
                               request=(t.description or "")[:800], before=f"Messages juste avant :\n{before}\n" if before else "",
                               note=body)
        msg_id = m.id
    try:
        model = (await zeko.config())["model_chat"]   # modèle de conversation : ~15 s (celui des tâches : 2 min et plus)
        text = (await zeko.complete([{"role": "user", "content": prompt}], purpose="ticket_client", model=model)).strip().strip('"«» ')
        if FORBIDDEN.search(text) and text != NOTHING:          # une seule relance, puis le technicien corrige
            text = (await zeko.complete([{"role": "user", "content": prompt},
                                         {"role": "assistant", "content": text},
                                         {"role": "user", "content": "Ton texte parle encore d'une IA ou d'un assistant. Réécris-le sans en parler du tout."}],
                                        purpose="ticket_client", model=model)).strip().strip('"«» ')
        state = "vide" if text == NOTHING else "erreur" if FORBIDDEN.search(text) or not text else "pret"
    except Exception as e:                       # Zéko éteint ou en panne : le technicien écrit lui-même dans l'aperçu
        log.warning("Texte client du message %s : %s", msg_id, e)
        text, state = "", "erreur"
    async with AsyncSessionLocal() as db:
        # le message a pu être modifié pendant la réécriture (état remis à a_faire) : on ne l'écrase pas
        res = await db.execute(update(TicketMessage).where(TicketMessage.id == msg_id, TicketMessage.client_text_state == "a_faire")
                               .values(client_text_ai=None if state == "erreur" and not text else (text if text != NOTHING else ""),
                                       client_text=text if state == "pret" else "" if state == "vide" else None,
                                       client_text_state=state))
        await db.commit()
        return state if res.rowcount else "a_faire"


async def queue_ticket(db, ticket) -> int:
    """Met « à faire » les messages du technicien de ce ticket qui n'ont jamais eu de texte client (anciens tickets)."""
    from app.models.ticket import TicketMessage
    ids = [m.id for m in ticket.messages if m.author_kind == "tech" and m.client_text_state is None]
    if ids:
        await db.execute(update(TicketMessage).where(TicketMessage.id.in_(ids)).values(client_text_state="a_faire"))
    return len(ids)


_SIG_START = re.compile(r"^\s*(--\s*|_{3,}|envoyé de mon .*|sent from my .*)$", re.IGNORECASE)
# 2026-11-23 (TASK-006.38) : une signature longue est coupée seulement si elle contient une mention légale (les
# coordonnées seules ne suffisent pas : une liste d'employés ou de prix y ressemble) ; un trait « ------ » suivi d'une
# mention légale marque aussi le début ; la note interne « (Repris de Zoho Desk…) » n'est jamais montrée au client
_SIG_TAIL = re.compile(r"confidenti|privil[eè]g|disclaimer|veuillez noter|please note|destinataire|recipient", re.IGNORECASE)
_SEPARATOR = re.compile(r"^\s*[-_=]{3,}\s*$")
_ZOHO_NOTE = re.compile(r"^\s*\(Repris de Zoho Desk, ticket .*\)\s*$")


def strip_signature(text: str, names: list[str]) -> str:
    """Retire la signature d'une réponse du client dans le courriel (Philippe 2026-11-17) : à partir d'une ligne qui est
    exactement son nom (ou « -- », « Envoyé de mon iPhone »…), si ce qui suit est court (une signature, pas un message)."""
    lines = [x for x in (text or "").split("\n") if not _ZOHO_NOTE.match(x)]
    wanted = {n.strip().lower() for n in names if n and n.strip()}
    for i, line in enumerate(lines):
        if i == 0:
            continue
        rest = [x for x in lines[i + 1:] if x.strip()]
        legal = bool(_SIG_TAIL.search("\n".join(rest)))
        is_name = line.strip().lower() in wanted
        if is_name and any(x.strip().lower() in wanted for x in rest):
            continue        # son nom revient plus bas : ici c'est du contenu (liste d'employés), la signature est après
        if is_name or _SIG_START.match(line) or (_SEPARATOR.match(line) and legal):
            if len(rest) <= 10 or legal:
                kept = lines[:i]
                while kept and (not kept[-1].strip() or _SEPARATOR.match(kept[-1])):   # trait « ------ » avant le nom
                    kept.pop()
                return "\n".join(kept).rstrip()
    return "\n".join(lines).rstrip()


def blocking(entries_msgs) -> list:
    """Messages du technicien qui empêchent l'envoi (pas encore prêts, ou à corriger)."""
    return [m for m in entries_msgs if m.author_kind == "tech" and ticket_attachments.strip_markers(m.body)
            and m.client_text_state not in READY]


async def send_pending() -> int:
    """Les boutons cliqués qui attendaient Zéko : texte prêt -> courriel envoyé et état changé ; texte impossible
    (Zéko en panne, parle encore d'une IA) ou courriel refusé -> erreur montrée sur le ticket, rien n'est envoyé."""
    from app.api.v1.endpoints import tickets as T
    from app.models.ticket import Ticket
    done = 0
    async with AsyncSessionLocal() as db:
        ids = (await db.execute(select(Ticket.id).where(Ticket.pending_summary_kind.is_not(None),
                                                        Ticket.pending_summary_error.is_(None)))).scalars().all()
    for tid in ids:
        async with AsyncSessionLocal() as db:
            t = await T._get_ticket(tid, db)
            if not t.pending_summary_kind or t.pending_summary_error:
                continue
            waiting = blocking(t.messages)
            if any(m.client_text_state == "a_faire" for m in waiting):
                continue                                    # Zéko écrit encore
            if any(m.client_text_state is None for m in waiting):
                await queue_ticket(db, t)
                await db.commit()
                continue
            if waiting:
                t.pending_summary_error = (f"Zéko n'a pas pu écrire le texte du client pour {len(waiting)} message(s) : "
                                           "corrige-le ci-dessous, le courriel partira ensuite")
                await db.commit()
                continue
            try:
                await T.apply_summary(t, t.pending_summary_kind, db, t.pending_summary_user_id)
                done += 1
            except Exception as e:
                await db.rollback()
                t = await T._get_ticket(tid, db)
                t.pending_summary_error = str(e)[:500]
                await db.commit()
    return done


async def run_poller():
    """Réécrit les messages « à faire », le plus ancien d'abord ; un à la fois (le modèle local est en file, TASK-006.27)."""
    from app.models.ticket import TicketMessage
    await asyncio.sleep(20)
    while True:
        done = False
        try:
            async with AsyncSessionLocal() as db:
                mid = (await db.execute(select(TicketMessage.id).where(TicketMessage.client_text_state == "a_faire")
                                        .order_by(TicketMessage.created_at).limit(1))).scalar()
            if mid:
                await rewrite(mid)
                done = True
            if await send_pending():
                done = True
        except Exception:
            log.exception("Texte client des tickets")
        await asyncio.sleep(1 if done else 5)
