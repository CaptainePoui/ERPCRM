import aiosmtplib
from datetime import datetime, timezone
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from jinja2 import Environment, BaseLoader
from app.core.config import settings


_TICKET_ENTRY_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 620px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #0f3460; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .header .sub { font-size: 13px; opacity: .8; margin-top: 4px; }
  .body { padding: 24px 28px; }
  .label { font-size: 11px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin-bottom: 4px; }
  .value { font-size: 15px; margin-bottom: 16px; }
  .note-box { background: #f5f7fa; border-left: 4px solid #0f3460; padding: 12px 16px; border-radius: 0 4px 4px 0; font-size: 14px; line-height: 1.6; margin-bottom: 16px; }
  .time-chip { display: inline-block; background: #d5f5e3; color: #1e8449; padding: 4px 12px; border-radius: 20px; font-size: 13px; font-weight: bold; margin-bottom: 20px; }
  .footer { background: #f0f4f8; padding: 14px 28px; font-size: 12px; color: #888; }
  .badge { display: inline-block; padding: 3px 10px; border-radius: 12px; font-size: 12px; font-weight: 600; }
  .badge-urgente { background: #fce4e4; color: #c0392b; }
  .badge-normal { background: #d6eaf8; color: #1a5276; }
  .badge-faible { background: #eee; color: #666; }
  .badge-critique { background: #7d3c98; color: #fff; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>Mise à jour — Ticket #{{ ticket_id_short }}</h2>
    <div class="sub">{{ ticket_title }}</div>
  </div>
  <div class="body">
    <div class="label">Compagnie</div>
    <div class="value">{{ company_name }}{% if contact_name %} · {{ contact_name }}{% endif %}</div>

    <div class="label">Statut</div>
    <div class="value"><span class="badge badge-{{ priority }}">{{ priority|upper }}</span> &nbsp; {{ status }}</div>

    <div class="label">Note ajoutée par {{ tech_name }}</div>
    <div class="note-box">{{ description }}</div>

    {% if duration_minutes > 0 %}
    <div class="label">Temps travaillé (cette intervention)</div>
    <div class="time-chip">{{ hours }}h {{ mins }}min{% if is_billable %} · Facturable{% else %} · Non facturable{% endif %}</div>
    {% endif %}

    {% if total_minutes > 0 %}
    <div class="label">Total temps accumulé sur ce ticket</div>
    <div class="value">{{ total_hours }}h {{ total_mins }}min</div>
    {% endif %}
  </div>
  <div class="footer">
    Cet email a été envoyé automatiquement par Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""

_TICKET_OPEN_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 620px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #184FA0; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .header .sub { font-size: 13px; opacity: .8; margin-top: 4px; }
  .body { padding: 24px 28px; }
  .label { font-size: 11px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin-bottom: 4px; }
  .value { font-size: 15px; margin-bottom: 16px; }
  .desc-box { background: #f5f7fa; border-left: 4px solid #184FA0; padding: 12px 16px; border-radius: 0 4px 4px 0; font-size: 14px; line-height: 1.6; margin-bottom: 20px; }
  .portal-btn { display: inline-block; background: #184FA0; color: #fff; padding: 12px 24px; border-radius: 6px; text-decoration: none; font-size: 15px; font-weight: 600; margin: 8px 0 16px; }
  .note-box { background: #FEF9C3; border: 1px solid #FDE68A; border-radius: 6px; padding: 10px 14px; font-size: 13px; color: #78350F; margin-bottom: 16px; }
  .footer { background: #f0f4f8; padding: 14px 28px; font-size: 12px; color: #888; }
  .badge { display: inline-block; padding: 3px 10px; border-radius: 12px; font-size: 12px; font-weight: 600; }
  .badge-urgente { background: #fce4e4; color: #c0392b; }
  .badge-urgent { background: #fce4e4; color: #c0392b; }
  .badge-normal { background: #d6eaf8; color: #1a5276; }
  .badge-faible { background: #eee; color: #666; }
  .badge-critique { background: #7d3c98; color: #fff; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>Nouveau ticket ouvert — #{{ ticket_id_short }}</h2>
    <div class="sub">{{ ticket_title }}</div>
  </div>
  <div class="body">
    <div class="label">Compagnie</div>
    <div class="value">{{ company_name }}{% if contact_name %} · {{ contact_name }}{% endif %}</div>

    <div class="label">Priorité</div>
    <div class="value"><span class="badge badge-{{ priority }}">{{ priority|upper }}</span></div>

    {% if description %}
    <div class="label">Description</div>
    <div class="desc-box">{{ description }}</div>
    {% endif %}

    {% if portal_url %}
    <div class="label">Portail client</div>
    <a href="{{ portal_url }}" class="portal-btn">Accéder à votre portail →</a>
    <div class="note-box">
      💡 Si vous n'avez pas encore de compte, contactez votre gestionnaire pour obtenir vos accès.
    </div>
    {% endif %}
  </div>
  <div class="footer">
    Cet email a été envoyé automatiquement par Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""

_TICKET_SUMMARY_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  /* TASK-006.32 : s'adapte à la fenêtre (étroit sur un cellulaire, large sur un grand écran) */
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { width: 94%; max-width: 1000px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: {{ color }}; color: #fff; padding: 22px 32px; }
  .header h2 { margin: 0; font-size: 22px; }
  .header .sub { font-size: 15px; opacity: .85; margin-top: 6px; }
  .body { padding: 26px 32px; font-size: 16px; line-height: 1.55; }
  .intro { font-size: 17px; margin-bottom: 18px; }
  .meta { color: #555; margin-bottom: 18px; }
  .total { display: inline-block; background: #f0f4f8; border-radius: 6px; padding: 10px 16px; margin-bottom: 22px; color: {{ color }}; }
  .total b { font-size: 20px; }
  .h { font-size: 13px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin: 8px 0 12px; }
  /* TASK-006.78 (Philippe 2026-12-16) : comme des textos -- le client à gauche, nous à droite, le plus récent en haut */
  .e { border-left: 4px solid #94a3b8; background: #f1f5f9; border-radius: 0 10px 10px 0; padding: 12px 16px; }
  .e.tech { border-left: none; border-right: 4px solid {{ color }}; background: #eef4fc; border-radius: 10px 0 0 10px; }
  .gap { width: 22%; }
  .e .who { font-size: 14px; color: #555; margin-bottom: 6px; }
  .e .who b { color: #222; }
  .e .txt { white-space: pre-wrap; word-break: break-word; }
  .footer { background: #f0f4f8; padding: 16px 32px; font-size: 13px; color: #888; }
  @media (max-width: 600px) {
    .wrap { width: 100%; margin: 0; border-radius: 0; }
    .header, .body, .footer { padding-left: 16px; padding-right: 16px; }
    .body { font-size: 15px; }
    .gap { width: 8%; }
  }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>{{ heading }} — #{{ ticket_id_short }}</h2>
    <div class="sub">{{ ticket_title|e }}</div>
  </div>
  <div class="body">
    <div class="intro">{{ intro }}</div>
    <div class="meta">{{ company_name|e }}{% if contact_name %} · {{ contact_name|e }}{% endif %}</div>
    <div class="total">Temps total travaillé : <b>{{ total_hours }} h {{ "%02d"|format(total_mins) }}</b></div>
    {% for g in gifts %}
    <div class="total" style="color:#047857">🎁 Temps offert par {{ g.who|e }} : <b>{{ g.label }}</b>{% if g.reason %} — {{ g.reason|e }}{% endif %}</div>
    {% endfor %}

    <div class="h">Toute l'histoire du ticket — la plus récente en haut</div>
    {% for e in entries|reverse %}
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:12px"><tr>
      {% if e.kind == 'tech' %}<td class="gap"></td>{% endif %}
      <td class="e {{ e.kind }}">
        <div class="who"><b>{{ e.who|e }}</b> · {{ e.when }}</div>
        <div class="txt">{% if e.parts %}{% for p in e.parts %}{% if not loop.first %}<br><br>{% endif %}<span data-msg="{{ p.id|e }}">{{ p.text|e }}</span>{% endfor %}{% else %}{{ e.text|e }}{% endif %}</div>
      </td>
      {% if e.kind != 'tech' %}<td class="gap"></td>{% endif %}
    </tr></table>
    {% endfor %}
  </div>
  <div class="footer">
    Pour nous répondre, répondez simplement à ce courriel. · Merci de nous avoir fait confiance · Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""


_INVOICE_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 620px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #1F5AA6; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .header .sub { font-size: 13px; opacity: .8; margin-top: 4px; }
  .body { padding: 24px 28px; }
  .label { font-size: 11px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin-bottom: 4px; }
  .value { font-size: 15px; margin-bottom: 16px; }
  .summary-table { width: 100%; border-collapse: collapse; margin-bottom: 20px; }
  .summary-table th { text-align: left; padding: 6px 10px; background: #f0f4f8; font-size: 12px; text-transform: uppercase; color: #555; }
  .summary-table td { padding: 8px 10px; border-top: 1px solid #f0f4f8; font-size: 13px; vertical-align: top; }
  .summary-table td.num { text-align: right; }
  .total-box { background: #EFF6FF; border-radius: 6px; padding: 14px 18px; display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
  .total-box .lbl { font-size: 13px; color: #1F5AA6; }
  .total-box .val { font-size: 20px; font-weight: bold; color: #1F5AA6; }
  .footer { background: #f0f4f8; padding: 14px 28px; font-size: 12px; color: #888; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>Facture #{% if doc_url %}<a href="{{ doc_url }}" style="color:#fff">{{ invoice_number }}</a>{% else %}{{ invoice_number }}{% endif %}</h2>
    <div class="sub">{{ company_name }}</div>
  </div>
  <div class="body">
    <div class="label">Échéance</div>
    <div class="value">{{ due_date }}</div>

    <table class="summary-table">
      <thead><tr><th>Description</th><th>Qté</th><th>Prix</th><th>Total</th></tr></thead>
      <tbody>
        {% for l in lines %}
        <tr>
          <td>{{ l.description }}</td>
          <td class="num">{{ l.qty }}</td>
          <td class="num">{{ '%.2f'|format(l.unit_price) }} $</td>
          <td class="num">{{ '%.2f'|format(l.line_total) }} $</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>

    <div class="total-box">
      <div class="lbl">Total</div>
      <div class="val">{{ '%.2f'|format(total) }} $</div>
    </div>
  </div>
  <div class="footer">
    Merci de nous avoir fait confiance · Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""


_DEVIS_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 620px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #7C3AED; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .header .sub { font-size: 13px; opacity: .8; margin-top: 4px; }
  .body { padding: 24px 28px; }
  .label { font-size: 11px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin-bottom: 4px; }
  .value { font-size: 15px; margin-bottom: 16px; }
  .summary-table { width: 100%; border-collapse: collapse; margin-bottom: 20px; }
  .summary-table th { text-align: left; padding: 6px 10px; background: #f0f4f8; font-size: 12px; text-transform: uppercase; color: #555; }
  .summary-table td { padding: 8px 10px; border-top: 1px solid #f0f4f8; font-size: 13px; vertical-align: top; }
  .summary-table td.num { text-align: right; }
  .total-box { background: #F5F3FF; border-radius: 6px; padding: 14px 18px; display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
  .total-box .lbl { font-size: 13px; color: #7C3AED; }
  .total-box .val { font-size: 20px; font-weight: bold; color: #7C3AED; }
  .footer { background: #f0f4f8; padding: 14px 28px; font-size: 12px; color: #888; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>Devis #{% if doc_url %}<a href="{{ doc_url }}" style="color:#fff">{{ devis_number }}</a>{% else %}{{ devis_number }}{% endif %}</h2>
    <div class="sub">{{ company_name }}</div>
  </div>
  <div class="body">
    <div class="label">Valide jusqu'au</div>
    <div class="value">{{ valid_until }}</div>

    <table class="summary-table">
      <thead><tr><th>Description</th><th>Qté</th><th>Prix</th><th>Total</th></tr></thead>
      <tbody>
        {% for l in lines %}
        <tr>
          <td>{{ l.description }}</td>
          <td class="num">{{ l.qty }}</td>
          <td class="num">{{ '%.2f'|format(l.unit_price) }} $</td>
          <td class="num">{{ '%.2f'|format(l.line_total) }} $</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>

    <div class="total-box">
      <div class="lbl">Total</div>
      <div class="val">{{ '%.2f'|format(total) }} $</div>
    </div>
    {% if response_url %}
    <!-- TASK-005.40 : réponse en un clic (page de confirmation, lien signé pour cette adresse) -->
    <table role="presentation" cellspacing="0" cellpadding="0" style="margin: 8px auto 14px;"><tr>
      <td style="padding: 0 6px;"><a href="{{ response_url }}?choix=accepter" style="display:inline-block;background:#059669;color:#ffffff;text-decoration:none;font-weight:bold;font-size:15px;padding:12px 26px;border-radius:6px;">✓ Accepter le devis</a></td>
      <td style="padding: 0 6px;"><a href="{{ response_url }}?choix=refuser" style="display:inline-block;background:#ffffff;color:#b91c1c;text-decoration:none;font-weight:bold;font-size:15px;padding:11px 24px;border-radius:6px;border:1px solid #b91c1c;">✕ Refuser le devis</a></td>
    </tr></table>
    {% endif %}
    <p style="font-size: 13px; color: #555; text-align: center; margin: 4px 0 0;">Répondez à ce courriel pour toute question ou pour mieux cibler le devis.</p>
  </div>
  <div class="footer">
    Merci de votre intérêt · Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""


_TASK_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 620px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #1F5AA6; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .header .sub { font-size: 13px; opacity: .8; margin-top: 4px; }
  .body { padding: 24px 28px; }
  .label { font-size: 11px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin-bottom: 4px; }
  .value { font-size: 15px; margin-bottom: 16px; }
  .desc-box { background: #f5f7fa; border-left: 4px solid #1F5AA6; padding: 12px 16px; border-radius: 0 4px 4px 0; font-size: 14px; line-height: 1.6; margin-bottom: 16px; }
  .footer { background: #f0f4f8; padding: 14px 28px; font-size: 12px; color: #888; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>Rendez-vous — {{ title }}</h2>
    {% if company_name %}<div class="sub">{{ company_name }}</div>{% endif %}
  </div>
  <div class="body">
    <div class="label">Date</div>
    <div class="value">{{ due_date }}{% if due_time %} à {{ due_time }}{% endif %}</div>

    {% if description %}
    <div class="label">Détails</div>
    <div class="desc-box">{{ description }}</div>
    {% endif %}
  </div>
  <div class="footer">
    Cet email a été envoyé automatiquement par Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""


_RDV_CONFIRM_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 620px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #1F5AA6; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .body { padding: 24px 28px; }
  .label { font-size: 11px; text-transform: uppercase; color: #888; letter-spacing: .05em; margin-bottom: 4px; }
  .value { font-size: 15px; margin-bottom: 16px; }
  .footer { background: #f0f4f8; padding: 14px 28px; font-size: 12px; color: #888; }
  a.cal { display: inline-block; margin: 0 6px 8px 0; padding: 7px 12px; border: 1px solid #1F5AA6; border-radius: 6px;
          color: #1F5AA6; text-decoration: none; font-size: 13px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h2>{% if moved %}Rendez-vous déplacé{% else %}Rendez-vous confirmé{% endif %} — {{ label }}</h2>
  </div>
  <div class="body">
    {% if moved %}
    <div class="value">Votre rendez-vous a été déplacé. Si votre agenda ne s'est pas mis à jour tout seul, ajoutez la nouvelle date
      avec un des boutons ci-dessous et supprimez l'ancienne.</div>
    {% endif %}
    <div class="label">{% if moved %}Nouvelle date et heure{% else %}Date et heure{% endif %}</div>
    <div class="value">{{ date_label }} à {{ time }} ({{ duration_label }})</div>
    {% if moved and old_label %}
    <div class="label">Ancienne date</div>
    <div class="value" style="color:#888;text-decoration:line-through">{{ old_label }}</div>
    {% endif %}
    {% if address %}
    <div class="label">Adresse de la visite</div>
    <div class="value">{{ address }}</div>
    {% endif %}
    {% if description %}
    <div class="label">Description</div>
    <div class="value">{{ description }}</div>
    {% endif %}
    <div class="label">Ajouter à mon agenda</div>
    <div class="value">
      <a class="cal" href="{{ links.google }}">Google Agenda</a>
      <a class="cal" href="{{ links.ics }}">Outlook / autre agenda</a>
    </div>
  </div>
  <div class="footer">
    Simple IP · support@simpleip.tel
  </div>
</div>
</body>
</html>
"""


def _tracking_pixel(entity_type: str, entity_id) -> str:
    """Pixel invisible (suivi d'ouverture style Zoho) -- l'URL doit etre absolue et
    joignable depuis Internet (PUBLIC_BASE_URL, Nginx+Let's Encrypt), pas juste le
    LAN, sinon le client courriel du destinataire ne pourra jamais la charger."""
    return f'<img src="{settings.PUBLIC_BASE_URL}/api/v1/track/{entity_type}/{entity_id}.png" width="1" height="1" style="display:none" alt="" />'


def _ics_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


def build_ics_invite(
    uid: str,
    start_utc: datetime,
    end_utc: datetime,
    summary: str,
    description: str,
    location: str | None,
    attendee_email: str | None,
    attendee_name: str,
    sequence: int = 0,
    method: str = "REQUEST",
) -> str:
    """Invitation calendrier standard (RFC 5545) -- comme Zoho/Google Calendar,
    fonctionne avec n'importe quel client courriel (Gmail, Outlook, Apple Mail),
    independamment de toute synchro Google Calendar cote serveur."""
    def fmt(dt: datetime) -> str:
        return dt.strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Simple IP//RDV//FR",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{uid}@simpleip.tel",
        f"DTSTAMP:{fmt(datetime.now(timezone.utc))}",
        f"DTSTART:{fmt(start_utc)}",
        f"DTEND:{fmt(end_utc)}",
        f"SUMMARY:{_ics_escape(summary)}",
        f"DESCRIPTION:{_ics_escape(description)}",
    ]
    if location:
        lines.append(f"LOCATION:{_ics_escape(location)}")
    lines += [
        f"ORGANIZER;CN=Simple IP:mailto:{settings.SMTP_FROM}",
    ]
    if attendee_email:
        lines.append(f"ATTENDEE;CN={_ics_escape(attendee_name)};ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{attendee_email}")
    lines += [
        "STATUS:CONFIRMED",
        f"SEQUENCE:{sequence}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def _html_part(html_body: str, images: list[tuple[str, bytes, str]]):
    """Corps HTML ; avec images integrees (signature, TASK-007.1) : multipart/related qui les porte."""
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    if not images:
        return alt
    rel = MIMEMultipart("related")
    rel.attach(alt)
    for cid, content, subtype in images:
        img = MIMEImage(content, _subtype=subtype)
        img.add_header("Content-ID", f"<{cid}>")
        img.add_header("Content-Disposition", "inline")
        rel.attach(img)
    return rel


async def _send(to_email: str, subject: str, html_body: str, tracking_entity_type: str | None = None, tracking_entity_id=None, ics_content: str | None = None, attachment: tuple[str, bytes, str] | None = None, signature: str | None = None, function: str | None = None, cc: list[str] | None = None, automatic: bool = False, headers: dict | None = None) -> bool:
    """Send email. Returns True on success, False if SMTP not configured or on error.
    attachment: (filename, content_bytes, mime_subtype) -- ex: ("rapport.csv", b"...", "csv").
    signature: HTML de la signature de l'employe (courriels de communication seulement, core/signature.py).
    function: « tickets », « invoices », « devis » -- part de la boite de courriel qui a cette fonction (Administration
    -> Integrations, core/mailboxes.py) ; sinon de l'adresse habituelle (configuration du serveur)."""
    if not settings.SMTP_HOST:
        return False
    images = []
    if signature:
        from app.core.signature import add_to_email
        html_body, images = add_to_email(html_body, signature)
    if tracking_entity_type and tracking_entity_id:
        html_body = html_body + _tracking_pixel(tracking_entity_type, tracking_entity_id)
    if ics_content or attachment:
        msg = MIMEMultipart("mixed")
        msg.attach(_html_part(html_body, images))
        if ics_content:
            ics_part = MIMEText(ics_content, "calendar; method=REQUEST", "utf-8")
            ics_part.add_header("Content-Disposition", "attachment", filename="invite.ics")
            msg.attach(ics_part)
        if attachment:
            filename, content, subtype = attachment
            part = MIMEBase("application", subtype)
            part.set_payload(content)
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=filename)
            msg.attach(part)
    elif images:
        msg = _html_part(html_body, images)
    else:
        msg = MIMEMultipart("alternative")
        msg.attach(MIMEText(html_body, "html", "utf-8"))
    msg["Subject"] = subject
    from app.core.mailboxes import sender_for
    try:
        box = await sender_for(function)
    except Exception:       # boite illisible (mot de passe) : le courriel part quand meme, de l'adresse habituelle
        box = None
    if box:
        msg["From"] = f"{box['from_name']} <{box['from']}>"
    else:
        msg["From"] = f"{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM}>"
    msg["To"] = to_email
    if cc:                      # TASK-015.21 : les autres contacts du ticket (aiosmtplib envoie aussi aux adresses du Cc)
        msg["Cc"] = ", ".join(cc)
    if automatic:
        # TASK-006.70 (Philippe 2026-12-15, boucle avec le système de billets de ScopServ) : courriel envoyé par le
        # programme -- les systèmes de billets et réponses d'absence ne doivent pas y répondre (RFC 3834, Exchange)
        msg["Auto-Submitted"] = "auto-generated"
        msg["X-Auto-Response-Suppress"] = "All"
    for k, v in (headers or {}).items():        # TASK-006.71 : In-Reply-To / References vers leur système de billets
        if v:
            msg[k] = v
    try:
        port = box["port"] if box else settings.SMTP_PORT
        use_tls = port == 465
        await aiosmtplib.send(
            msg,
            hostname=box["host"] if box else settings.SMTP_HOST,
            port=port,
            username=box["user"] if box else settings.SMTP_USER,
            password=box["password"] if box else settings.SMTP_PASSWORD,
            use_tls=use_tls,
            start_tls=(True if box else settings.SMTP_STARTTLS) and not use_tls,
        )
        return True
    except Exception:
        return False


def _render(template_str: str, ctx: dict) -> str:
    env = Environment(loader=BaseLoader())
    return env.from_string(template_str).render(**ctx)


async def send_ticket_open_email(
    to_email: str,
    ticket_id: str,
    ticket_title: str,
    company_name: str,
    contact_name: str | None,
    priority: str,
    description: str | None,
    portal_url: str,
    signature: str | None = None,
    ticket_number: str | None = None,
    cc: list[str] | None = None,
) -> bool:
    ctx = dict(
        ticket_id_short=ticket_number or ticket_id[:8].upper(),
        ticket_title=ticket_title,
        company_name=company_name,
        contact_name=contact_name,
        priority=priority,
        description=description,
        portal_url=portal_url,
    )
    html = _render(_TICKET_OPEN_TMPL, ctx)
    subject = f"[Ticket #{ticket_number or ticket_id[:8].upper()}] Ticket ouvert — {ticket_title}"
    return await _send(to_email, subject, html, tracking_entity_type="ticket", tracking_entity_id=ticket_id, signature=signature, function="tickets", cc=cc,
                       automatic=True)


async def send_ticket_entry_email(
    to_email: str,
    ticket_id: str,
    ticket_title: str,
    company_name: str,
    contact_name: str | None,
    status: str,
    priority: str,
    tech_name: str,
    description: str,
    duration_minutes: int,
    is_billable: bool,
    total_minutes: int,
    ticket_number: str | None = None,
) -> bool:
    ctx = dict(
        ticket_id_short=ticket_number or ticket_id[:8].upper(),
        ticket_title=ticket_title,
        company_name=company_name,
        contact_name=contact_name,
        status=status,
        priority=priority,
        tech_name=tech_name,
        description=description,
        duration_minutes=duration_minutes,
        hours=duration_minutes // 60,
        mins=duration_minutes % 60,
        is_billable=is_billable,
        total_minutes=total_minutes,
        total_hours=total_minutes // 60,
        total_mins=total_minutes % 60,
    )
    html = _render(_TICKET_ENTRY_TMPL, ctx)
    subject = f"[Ticket #{ticket_number or ticket_id[:8].upper()}] Mise à jour — {ticket_title}"
    return await _send(to_email, subject, html, tracking_entity_type="ticket", tracking_entity_id=ticket_id, function="tickets")


# TASK-006.30 : un modèle par bouton du ticket (même gabarit, titre/sujet/couleur/phrase propres à chacun).
# Le sujet garde EXACTEMENT « [Ticket #XXX] » au début : services/imap_poller.py s'en sert pour rattacher la
# réponse du client au ticket (« [Ticket fermé #...] » ne matchait jamais, ancien bug).
# Philippe 2026-11-17 : une seule couleur pour les courriels du ticket, le bleu du logo Simple IP (mesuré sur
# storage/branding/invoice_logo.png, médiane des pixels bleus) -- pas une couleur par type de courriel.
TICKET_BLUE = "#194FA5"
TICKET_SUMMARY_KINDS = {
    "attente": {"heading": "Ticket en attente de votre réponse", "subject": "En attente de votre réponse", "color": TICKET_BLUE,
                "intro": "Nous avons besoin de votre réponse pour continuer. Répondez simplement à ce courriel."},
    "suivi":   {"heading": "Suivi de votre ticket", "subject": "Suivi", "color": TICKET_BLUE,
                "intro": "Voici où nous en sommes dans votre ticket."},
    "ferme":   {"heading": "Ticket fermé", "subject": "Ticket fermé", "color": TICKET_BLUE,
                "intro": "Votre ticket est maintenant fermé. Si le problème revient, répondez simplement à ce courriel."},
}


async def send_ticket_summary_email(
    kind: str,
    to_email: str,
    ticket_id: str,
    ticket_title: str,
    company_name: str,
    contact_name: str | None,
    total_minutes: int,
    entries: list[dict],
    signature: str | None = None,
    ticket_number: str | None = None,
    cc: list[str] | None = None,
    gifts: list[dict] | None = None,
    ext_label: str | None = None,
    headers: dict | None = None,
) -> bool:
    subject, html = render_ticket_summary(kind, ticket_id, ticket_title, company_name, contact_name, total_minutes, entries, ticket_number, gifts)
    subject = with_ext_label(subject, ext_label)
    return await _send(to_email, subject, html, tracking_entity_type="ticket", tracking_entity_id=ticket_id, signature=signature, function="tickets", cc=cc,
                       headers=headers)


def with_ext_label(subject: str, ext_label: str | None) -> str:
    """TASK-006.71 : « [Ticket #Ticket-11060] Billet #12403 — … » -- leur système range notre courriel dans leur billet."""
    return subject.replace("] ", f"] {ext_label} — ", 1) if ext_label else subject


def render_ticket_summary(kind: str, ticket_id: str, ticket_title: str, company_name: str, contact_name: str | None,
                          total_minutes: int, entries: list[dict], ticket_number: str | None = None,
                          gifts: list[dict] | None = None) -> tuple[str, str]:
    """Sujet et HTML du courriel du ticket au client -- le même pour l'envoi et pour l'aperçu (TASK-006.37)."""
    k = TICKET_SUMMARY_KINDS[kind]
    ctx = dict(
        ticket_id_short=ticket_number or ticket_id[:8].upper(),
        ticket_title=ticket_title,
        company_name=company_name,
        contact_name=contact_name,
        total_minutes=total_minutes,
        total_hours=total_minutes // 60,
        total_mins=total_minutes % 60,
        entries=entries,       # TASK-006.32 : toute l'histoire {kind: tech|client, who, when, text}, sans les messages de Zéko
        heading=k["heading"], intro=k["intro"], color=k["color"],
        gifts=gifts or [],     # TASK-006.53 : temps offert et par qui (courriel « Ticket fermé »)
    )
    html = _render(_TICKET_SUMMARY_TMPL, ctx)
    subject = f"[Ticket #{ticket_number or ticket_id[:8].upper()}] {ticket_title} — {k['subject']}"
    return subject, html


async def send_invoice_email(
    to_email: str,
    invoice_id: str,
    invoice_number: str,
    company_name: str,
    due_date: str,
    lines: list[dict],
    total: float,
    pdf: tuple[bytes, str] | None = None,
) -> bool:
    from app.core.devis_flow import public_url
    ctx = dict(
        doc_url=public_url(f"/portal?facture={invoice_id}"),     # TASK-017.2 : le n° mène à la facture au portail
        invoice_number=invoice_number,
        company_name=company_name,
        due_date=due_date,
        lines=lines,
        total=total,
    )
    html = _render(_INVOICE_TMPL, ctx)
    subject = f"Facture #{invoice_number} — {company_name}"
    attachment = (pdf[1], pdf[0], "pdf") if pdf else None       # TASK-005.36 : la facture elle-meme jointe
    return await _send(to_email, subject, html, tracking_entity_type="invoice", tracking_entity_id=invoice_id, function="invoices",
                       attachment=attachment)


async def send_devis_email(
    to_email: str,
    devis_id: str,
    devis_number: str,
    company_name: str,
    valid_until: str,
    lines: list[dict],
    total: float,
    pdf: tuple[bytes, str] | None = None,
    response_url: str | None = None,
) -> bool:
    from app.core.devis_flow import public_url
    ctx = dict(
        doc_url=public_url(f"/portal?devis={devis_id}"),         # TASK-017.2 : le n° mène au devis au portail
        devis_number=devis_number,
        company_name=company_name,
        valid_until=valid_until,
        lines=[{**l, "description": str(l["description"]).partition(" — ")[0]} for l in lines],   # nom de l'article (le PDF a le détail)
        total=total,
        response_url=response_url,
    )
    html = _render(_DEVIS_TMPL, ctx)
    subject = f"Devis #{devis_number} — {company_name}"
    attachment = (pdf[1], pdf[0], "pdf") if pdf else None       # TASK-005.36 : (contenu, nom) -> (nom, contenu, type)
    return await _send(to_email, subject, html, tracking_entity_type="devis", tracking_entity_id=devis_id, function="devis",
                       attachment=attachment)


async def send_task_email(
    to_email: str,
    task_id: str,
    title: str,
    company_name: str | None,
    due_date: str | None,
    due_time: str | None,
    description: str | None,
    signature: str | None = None,
) -> bool:
    ctx = dict(
        title=title,
        company_name=company_name,
        due_date=due_date or "—",
        due_time=due_time,
        description=description,
    )
    html = _render(_TASK_TMPL, ctx)
    subject = f"Rendez-vous — {title}"
    return await _send(to_email, subject, html, tracking_entity_type="task", tracking_entity_id=task_id, signature=signature)


async def send_task_reminder_email(
    to_email: str,
    task_id: str,
    title: str,
    company_name: str | None,
    due_date: str | None,
    due_time: str | None,
    description: str | None,
) -> bool:
    ctx = dict(
        title=title,
        company_name=company_name,
        due_date=due_date or "—",
        due_time=due_time,
        description=description,
    )
    html = _render(_TASK_TMPL, ctx)
    subject = f"Rappel — {title}"
    return await _send(to_email, subject, html, tracking_entity_type="task", tracking_entity_id=task_id)


_ICS_KEY_SUFFIX = "|rdv-ics"     # cle distincte : ce lien ne peut jamais servir de jeton de connexion


def rdv_sequence() -> int:
    """Numero de version de l'invitation (RFC 5545 SEQUENCE) : toujours plus grand a chaque changement, sans rien
    garder en base -- minutes depuis 2026-01-01. La 1re invitation est 0, chaque deplacement la remplace."""
    return int((datetime.now(timezone.utc) - datetime(2026, 1, 1, tzinfo=timezone.utc)).total_seconds() // 60)


def rdv_ics_token(uid: str, start_utc: datetime, end_utc: datetime, summary: str, description: str,
                  location: str | None, sequence: int) -> str:
    from datetime import timedelta
    from jose import jwt
    return jwt.encode({"u": uid, "s": start_utc.isoformat(), "e": end_utc.isoformat(), "t": summary,
                       "d": description or "", "l": location or "", "q": sequence,
                       "exp": end_utc + timedelta(days=60)},
                      settings.SECRET_KEY + _ICS_KEY_SUFFIX, algorithm=settings.ALGORITHM)


def rdv_ics_from_token(token: str) -> str | None:
    """Invitation a ouvrir dans Outlook de bureau / Apple Calendar (lien public du courriel). Meme UID que la piece
    jointe : ouvrir celle d'un deplacement remplace l'ancien RDV au lieu d'en creer un 2e."""
    from jose import JWTError, jwt
    try:
        d = jwt.decode(token, settings.SECRET_KEY + _ICS_KEY_SUFFIX, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    return build_ics_invite(uid=d["u"], start_utc=datetime.fromisoformat(d["s"]), end_utc=datetime.fromisoformat(d["e"]),
                            summary=d["t"], description=d["d"], location=d["l"] or None, attendee_email=None,
                            attendee_name="", sequence=d["q"], method="PUBLISH")


def rdv_calendar_links(uid: str, start_utc: datetime, end_utc: datetime, summary: str, description: str,
                       location: str | None, sequence: int) -> dict:
    """Liens « Ajouter a mon agenda » du courriel (Philippe 2026-11-18 / 19 : Google Agenda, Outlook / autre agenda)."""
    from urllib.parse import urlencode
    g = lambda dt: dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    google = "https://calendar.google.com/calendar/render?" + urlencode({
        "action": "TEMPLATE", "text": summary, "dates": f"{g(start_utc)}/{g(end_utc)}",
        "details": description or "", "location": location or ""})
    token = rdv_ics_token(uid, start_utc, end_utc, summary, description, location, sequence)
    # « Outlook / autre agenda » : le fichier s'ouvre dans tout agenda (Outlook Windows / en ligne, Apple…) ;
    # 2 boutons seulement (Philippe 2026-11-19 : « ça fait beaucoup de boutons »)
    return {"google": google, "ics": f"{settings.PUBLIC_BASE_URL}/api/v1/track/rdv/{token}.ics"}


async def send_rdv_confirmation_email(
    to_email: str,
    appointment_id: str,
    label: str,
    date_label: str,
    time: str,
    duration_label: str,
    address: str | None,
    description: str,
    attendee_name: str,
    start_utc: datetime,
    end_utc: datetime,
    moved: bool = False,
    old_label: str | None = None,
) -> bool:
    """Confirmation, ou « Rendez-vous déplacé » (moved) : meme UID (appointment_id) et SEQUENCE plus grande, donc
    Gmail / Outlook deplacent le RDV deja dans l'agenda au lieu d'en ajouter un 2e."""
    summary = f"{label} — Simple IP"
    sequence = rdv_sequence() if moved else 0
    ctx = dict(
        label=label,
        date_label=date_label,
        time=time,
        duration_label=duration_label,
        address=address,
        description=description,
        moved=moved,
        old_label=old_label,
        links=rdv_calendar_links(appointment_id, start_utc, end_utc, summary, description, address, sequence),
    )
    html = _render(_RDV_CONFIRM_TMPL, ctx)
    subject = f"Rendez-vous {'déplacé' if moved else 'confirmé'} — {label}"
    ics = build_ics_invite(
        uid=appointment_id,
        start_utc=start_utc,
        end_utc=end_utc,
        summary=summary,
        description=description,
        location=address,
        attendee_email=to_email,
        attendee_name=attendee_name,
        sequence=sequence,
    )
    return await _send(to_email, subject, html, tracking_entity_type="ticket", tracking_entity_id=appointment_id, ics_content=ics)


# ── Rapport CDR programme (TASK-032.2) ──────────────────────────────────────

_CDR_REPORT_TMPL = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<style>
  body { font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0; background: #f5f7fa; }
  .wrap { max-width: 560px; margin: 20px auto; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px #0001; }
  .header { background: #0f3460; color: #fff; padding: 20px 28px; }
  .header h2 { margin: 0; font-size: 18px; }
  .body { padding: 24px 28px; font-size: 14px; line-height: 1.5; }
  .footer { padding: 16px 28px; font-size: 11px; color: #999; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header"><h2>{{ report_name }}</h2></div>
  <div class="body">
    <p>Rapport d'appels pour {{ company_name }}, période du {{ period_from }} au {{ period_to }}.</p>
    <p>{{ call_count }} appel(s){{ filter_label }}.</p>
    <p>Le détail est en pièce jointe (fichier CSV).</p>
  </div>
  <div class="footer">Simple IP — rapport envoyé automatiquement</div>
</div>
</body>
</html>
"""


async def send_cdr_report_email(
    to_email: str,
    report_name: str,
    company_name: str,
    period_from: str,
    period_to: str,
    call_count: int,
    filter_label: str,
    csv_bytes: bytes,
    csv_filename: str,
) -> bool:
    ctx = dict(report_name=report_name, company_name=company_name, period_from=period_from, period_to=period_to, call_count=call_count, filter_label=filter_label)
    html = _render(_CDR_REPORT_TMPL, ctx)
    subject = f"{report_name} — {company_name}"
    return await _send(to_email, subject, html, attachment=(csv_filename, csv_bytes, "csv"))
