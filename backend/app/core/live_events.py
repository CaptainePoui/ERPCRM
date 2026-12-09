"""Mise a jour en direct de l'ecran (TASK-058, 2026-11-13).

Philippe : « a chaque fois que le serveur change, que ce soit un ajout de photos, de documents, un courriel place, je veux
une espece de push pour mettre le GUI d'ERPCRM a jour ».

Fonctionnement :
  1. Chaque enregistrement de l'ORM (ecran, Zeko, courriels, banque, files d'attente...) note les tables qu'il a
     touchees ; apres le commit, ce processus les annonce sur le canal PostgreSQL ``erpcrm_changes`` (NOTIFY).
     Les annonces sont regroupees sur un court delai (une rafale d'enregistrements = une seule annonce).
  2. Chaque processus (8010 et 8011 : les taches de fond ne tournent que dans un des deux) ecoute ce canal (LISTEN) et
     relaie les noms de tables a ses ecrans branches sur ``GET /api/v1/events`` (flux d'evenements).
  3. L'ecran recharge les pages qui affichent ces tables (frontend ``services/live.js``).

Seuls des NOMS DE TABLES circulent, jamais de donnees : chaque page relit ses donnees par l'API, avec ses privileges.
Limite : une ecriture SQL brute (text("UPDATE ...")) n'est pas annoncee ; seules les ecritures par l'ORM le sont.
"""
import asyncio
import json
import logging

from sqlalchemy import event, inspect, text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

CHANNEL = "erpcrm_changes"
DEBOUNCE_S = 0.3
# telephony_locks n'est plus ignoré (TASK-063 étape 3) : la carte des appels doit voir tout de suite qu'un technicien a pris
# la main ; seuls les écrans qui écoutent cette table (la carte des appels) réagissent.
SKIP = {"entity_logs", "alembic_version", "zeko_invocations", "backup_run_logs", "cdr_report_run_logs", "email_opens"}

_pending: set[str] = set()
_flush_task: asyncio.Task | None = None
_subscribers: set[asyncio.Queue] = set()


# ── 1. Noter les tables touchees, annoncer apres le commit ───────────────────────────────────────────────────────────

def _note(session, table: str | None) -> None:
    if table and table not in SKIP:
        session.info.setdefault("live_tables", set()).add(table)


@event.listens_for(Session, "after_flush")
def _after_flush(session, flush_context):
    for obj in list(session.new) + list(session.deleted):
        _note(session, inspect(obj).mapper.persist_selectable.name)
    for obj in session.dirty:
        if session.is_modified(obj, include_collections=False):
            _note(session, inspect(obj).mapper.persist_selectable.name)


@event.listens_for(Session, "do_orm_execute")
def _bulk(state):
    if state.is_update or state.is_delete or state.is_insert:
        tbl = getattr(state.statement, "table", None)
        _note(state.session, getattr(tbl, "name", None))


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    tables = session.info.pop("live_tables", None)
    if tables:
        _queue(tables)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    session.info.pop("live_tables", None)


def _queue(tables: set[str]) -> None:
    global _flush_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:            # script hors du serveur : personne a prevenir
        return
    _pending.update(tables)
    if _flush_task is None or _flush_task.done():
        _flush_task = loop.create_task(_flush())


async def _flush() -> None:
    await asyncio.sleep(DEBOUNCE_S)
    tables = sorted(_pending)
    _pending.clear()
    if not tables:
        return
    from app.core.database import engine
    try:
        async with engine.connect() as conn:          # connexion simple (pas une Session) : n'est pas re-annoncee
            await conn.execute(text("SELECT pg_notify(:c, :p)"), {"c": CHANNEL, "p": json.dumps(tables)})
            await conn.commit()
    except Exception as e:                            # l'ecran se rattrapera au prochain changement ; ne casse rien
        log.warning("Annonce des changements non envoyee (%s) : %s", ", ".join(tables), e)


# ── 2. Ecouter le canal, relayer aux ecrans de ce processus ──────────────────────────────────────────────────────────

def _dsn() -> str:
    from app.core.config import settings
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


def _on_notify(_conn, _pid, _channel, payload: str) -> None:
    try:
        tables = json.loads(payload)
    except ValueError:
        return
    for q in list(_subscribers):
        if q.qsize() < 200:
            q.put_nowait(tables)


async def run_listener() -> None:
    """Dans CHAQUE processus (8010 et 8011) : chacun a ses propres ecrans branches."""
    import asyncpg
    delay = 2
    while True:
        conn = None
        try:
            conn = await asyncpg.connect(_dsn())
            await conn.add_listener(CHANNEL, _on_notify)
            delay = 2
            for q in list(_subscribers):              # reconnecte : ce qui a pu etre manque -> tout recharger
                q.put_nowait(["*"])
            while not conn.is_closed():
                await asyncio.sleep(15)
                await conn.execute("SELECT 1")        # connexion morte (coupure) -> on la refait
        except asyncio.CancelledError:
            if conn and not conn.is_closed():
                await conn.close()
            raise
        except Exception as e:
            log.warning("Ecoute des changements perdue, reprise dans %d s : %s", delay, e)
        finally:
            if conn and not conn.is_closed():
                try:
                    await conn.close()
                except Exception:
                    pass
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60)


def subscribe() -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers.add(q)
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _subscribers.discard(q)
