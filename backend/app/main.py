import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.seed import seed_defaults
import app.models
from app.core import privileges   # verrou des privileges sur toutes les routes (TASK-007.4)
from app.core.audit import ActorMiddleware   # journal des actions (TASK-049) : les evenements s'inscrivent a l'import
from app.api.v1.endpoints import auth, companies, contacts, ref_data, logs, search, catalogue, invoices, payments, tickets, maintenance, equipment, telephony, purchase_orders, admin, portal, ecom, settings as settings_router, employees, tasks, tracking, devis, appointments, google_oauth, server as server_router, knowledge_graph, mailboxes as mailboxes_router, mail as mail_router, migration as migration_router, zeko as zeko_router, zeko_drops as zeko_drops_router, zeko_public as zeko_public_router, sales_reps as sales_reps_router, former_infos as former_infos_router, speech as speech_router, conversations as conversations_router
from app.api.v1.endpoints import sipv_events
from app.api.v1.endpoints import live as live_router                 # TASK-058
from app.api.v1.endpoints import assist as assist_router             # TASK-060
from app.api.v1.endpoints import reports as reports_router           # TASK-006.44
from app.api.v1.endpoints import mobile as mobile_router, mobile_expenses as mobile_expenses_router   # TASK-064 app mobile
from app.api.v1.endpoints import mobile_sip as mobile_sip_router      # TASK-064 point 2 : poste SIP de l'app
from app.core.mobile_receipts import run_mobile_receipt_poller          # TASK-064
from app.core.mobile_cra_sync import run_cra_rate_poller               # TASK-064 : taux ARC lu chaque nuit
from app.core import live_events                                    # TASK-058 : annonce des changements
from app.api.v1.endpoints import recurring_billing
from app.api.v1.endpoints import backup as backup_router
from app.api.v1.endpoints import bank
from app.api.v1.endpoints import taxes
from app.api.v1.endpoints import purchases
from app.api.v1.endpoints import barter
from app.api.v1.endpoints import journal
from app.api.v1.endpoints import privileges as privileges_router
from app.api.v1.endpoints import notifications as notifications_router
from app.services.imap_poller import run_poller
from app.core.ticket_client_text import run_poller as run_ticket_client_text   # TASK-006.25
from app.core.zeko_request import run_poller as run_zeko_request               # TASK-006.33
from app.core.sms_sync import run_sms_poller                                    # TASK-047.21
from app.core.voip_calls import run_voip_poller                                  # TASK-012.2
from app.services.reminder_poller import run_reminder_poller
from app.services.backup_poller import run_backup_poller
from app.services.cdr_report_poller import run_cdr_report_poller
from app.services.recurring_poller import run_recurring_poller
from app.services.bank_ai_poller import run_bank_ai_poller
from app.services.receipt_poller import run_receipt_poller
from app.services.interac_poller import run_interac_poller
from app.services.mail_sync import run_mail_sync
from app.core.background_leader import run_as_leader
from app.services.ticket_presence import run_presence_watcher
from app.core.zeko_payments import run_poller as run_zeko_payments
from app.core.zeko_drops import run_drop_poller
from app.core.conversations import run_conversation_poller
from app.core.voice_check import run_voice_check_poller
from app.core.mail_scan import run_mail_scan_poller
from app.core.vendor_mail import run_vendor_mail_poller


from app.core.ticket_rdv import run_refresher as run_ticket_rdv     # TASK-047.12
from app.core.alerts import run_alerts                               # TASK-047.12


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncSessionLocal() as db:
        await seed_defaults(db)
    from app.core import clock
    await clock.load()                      # fuseau horaire de l'entreprise avant tout poller
    clock_task = asyncio.create_task(clock.run_refresher())   # etat local : dans chaque processus
    live_task = asyncio.create_task(live_events.run_listener())  # TASK-058 : chaque processus relaie a ses ecrans
    # Taches de fond : un seul des deux services (8010 / 8011) les fait tourner -- voir background_leader
    leader_task = asyncio.create_task(run_as_leader([
        run_poller, run_reminder_poller, run_backup_poller, run_cdr_report_poller, run_recurring_poller,
        run_bank_ai_poller, run_receipt_poller, run_interac_poller, run_mail_sync, run_presence_watcher, run_zeko_payments, run_conversation_poller, run_voice_check_poller, run_drop_poller, run_mail_scan_poller, run_vendor_mail_poller,
        run_ticket_rdv, run_alerts, run_ticket_client_text, run_zeko_request, run_sms_poller, run_voip_poller, run_mobile_receipt_poller, run_cra_rate_poller,
    ]))
    try:
        yield
    finally:
        clock_task.cancel()
        leader_task.cancel()
        live_task.cancel()
        for t in (clock_task, leader_task, live_task):
            try:
                await t
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="Simple IP ERPCRM",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    lifespan=lifespan,
    dependencies=[Depends(privileges.guard)],
)


# TASK-003.10 : courriel mal formé = 400 avec une phrase simple (l'écran l'affiche en fenêtre) ; le reste = 422 habituel
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from app.core import email_format


@app.exception_handler(RequestValidationError)
async def _validation_error(request, exc):
    for e in exc.errors():
        msg = str(e.get("msg", ""))
        if email_format.PREFIX in msg:
            return JSONResponse(status_code=400, content={"detail": msg[msg.index(email_format.PREFIX):]})
    return await request_validation_exception_handler(request, exc)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3010", f"http://{settings.ERPCRM_HOST}:3010"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(ActorMiddleware)


app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(live_router.router, prefix="/api/v1/events", tags=["live"])   # TASK-058 : mise a jour en direct
app.include_router(companies.router, prefix="/api/v1/companies", tags=["companies"])
app.include_router(contacts.router, prefix="/api/v1/contacts", tags=["contacts"])
app.include_router(ref_data.router, prefix="/api/v1/ref", tags=["ref"])
app.include_router(logs.router, prefix="/api/v1/entities", tags=["logs"])
app.include_router(journal.router, prefix="/api/v1/journal", tags=["journal"])
app.include_router(search.router, prefix="/api/v1/search", tags=["search"])
app.include_router(catalogue.router, prefix="/api/v1/catalogue", tags=["catalogue"])
app.include_router(invoices.router, prefix="/api/v1/invoices", tags=["invoices"])
app.include_router(recurring_billing.router, prefix="/api/v1", tags=["recurring-billing"])
app.include_router(payments.router, prefix="/api/v1/payments", tags=["payments"])
app.include_router(tickets.router, prefix="/api/v1/tickets", tags=["tickets"])
app.include_router(zeko_drops_router.router, prefix="/api/v1/zeko/drops", tags=["zeko"])   # TASK-006.9
app.include_router(zeko_router.router, prefix="/api/v1/zeko", tags=["zeko"])
app.include_router(zeko_public_router.router, prefix="/api/v1/public/zeko", tags=["zeko"])   # TASK-026.9, sans connexion
from app.api.v1.endpoints import devis_public as devis_public_router
from app.api.v1.endpoints import security as security_router
app.include_router(security_router.router, prefix="/api/v1/security", tags=["security"])   # TASK-017.2 (Administration)
app.include_router(devis_public_router.router, prefix="/api/v1/public/devis", tags=["devis"])   # TASK-005.40, sans connexion
app.include_router(maintenance.router, prefix="/api/v1/maintenance", tags=["maintenance"])
app.include_router(equipment.router, prefix="/api/v1/equipment", tags=["equipment"])
app.include_router(telephony.router, prefix="/api/v1/telephony", tags=["telephony"])
from app.api.v1.endpoints import telephony_builder  # TASK-063 : constructeur (brouillon, verrou, Appliquer)
app.include_router(telephony_builder.router, prefix="/api/v1/telephony", tags=["telephony"])
app.include_router(purchase_orders.router, prefix="/api/v1/purchase-orders", tags=["purchase-orders"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"])
app.include_router(portal.router, prefix="/api/v1/portal", tags=["portal"])
app.include_router(ecom.router, prefix="/api/v1/ecom", tags=["ecom"])
app.include_router(settings_router.router, prefix="/api/v1/settings", tags=["settings"])
app.include_router(mailboxes_router.router, prefix="/api/v1/mailboxes", tags=["mailboxes"])
from app.api.v1.endpoints import mail_rules as mail_rules_router
app.include_router(mail_rules_router.router, prefix="/api/v1/mail/rules", tags=["mail"])   # TASK-006.22, AVANT /mail/{id}
app.include_router(mail_router.router, prefix="/api/v1/mail", tags=["mail"])
from app.api.v1.endpoints import sms as sms_router                               # TASK-047.21
app.include_router(sms_router.router, prefix="/api/v1/sms", tags=["sms"])
from app.api.v1.endpoints import voip as voip_router                             # TASK-012.2
app.include_router(voip_router.router, prefix="/api/v1/voip", tags=["voip"])
app.include_router(employees.router, prefix="/api/v1/employees", tags=["employees"])
app.include_router(sales_reps_router.router, prefix="/api/v1/sales-reps", tags=["sales-reps"])
app.include_router(former_infos_router.router, prefix="/api/v1/former-infos", tags=["former-infos"])
app.include_router(speech_router.router, prefix="/api/v1/speech", tags=["speech"])
app.include_router(conversations_router.router, prefix="/api/v1/conversations", tags=["conversations"])
app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["tasks"])
app.include_router(sipv_events.router, prefix="/api/v1/sipv", tags=["sipv"])
app.include_router(tracking.router, prefix="/api/v1/track", tags=["tracking"])
app.include_router(devis.router, prefix="/api/v1/devis", tags=["devis"])
app.include_router(appointments.router, prefix="/api/v1/rdv", tags=["rdv"])
app.include_router(google_oauth.router, prefix="/api/v1/google-calendar", tags=["google-calendar"])
app.include_router(server_router.router, prefix="/api/v1/server", tags=["server"])
app.include_router(migration_router.router, prefix="/api/v1/migration", tags=["migration"])   # TASK-051
app.include_router(backup_router.router, prefix="/api/v1/backup", tags=["backup"])
app.include_router(knowledge_graph.router, prefix="/api/v1/knowledge-graph", tags=["knowledge-graph"])
from app.api.v1.endpoints import cerveau as cerveau_router                       # TASK-039.1 : vue 3D du deuxième cerveau (TASK-062)
app.include_router(cerveau_router.router, prefix="/api/v1/cerveau", tags=["cerveau"])
app.include_router(bank.router, prefix="/api/v1/bank", tags=["bank"])
app.include_router(taxes.router, prefix="/api/v1/taxes", tags=["taxes"])
app.include_router(purchases.router, prefix="/api/v1/purchases", tags=["purchases"])
app.include_router(barter.router, prefix="/api/v1/barter", tags=["barter"])
app.include_router(privileges_router.router, prefix="/api/v1/privileges", tags=["privileges"])
app.include_router(notifications_router.router, prefix="/api/v1/notifications", tags=["notifications"])
app.include_router(assist_router.router, prefix="/api/v1/assist", tags=["assist"])   # TASK-060 : assistance a distance
app.include_router(reports_router.router, prefix="/api/v1/reports", tags=["reports"])   # TASK-006.44 : rapports
app.include_router(mobile_router.router, prefix="/api/v1/mobile", tags=["mobile"])   # TASK-064 : app mobile
app.include_router(mobile_expenses_router.router, prefix="/api/v1/mobile", tags=["mobile"])
app.include_router(mobile_sip_router.router, prefix="/api/v1/mobile", tags=["mobile"])
app.mount("/uploads", StaticFiles(directory="/home/simpleip/erpcrm/backend/uploads"), name="uploads")
# Meme dossier sous /api (2026-10-09) : passe par le meme chemin que l'API (portail.simpleip.tel -> /api), donc les photos
# du catalogue et des installations s'affichent aussi hors du bureau (avant : adresse interne 192.168.1.9 seulement).
app.mount("/api/uploads", StaticFiles(directory="/home/simpleip/erpcrm/backend/uploads"), name="api_uploads")


@app.get("/api/health")
async def health():
    return {"status": "ok", "project": "Simple IP ERPCRM", "env": settings.ENVIRONMENT}
