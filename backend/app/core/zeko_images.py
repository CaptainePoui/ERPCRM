"""Images collees, glissees ou choisies dans la conversation avec Zeko (TASK-006.18, Philippe 2026-11-01 : « je ne peux
pas copier cette image dans Zéko, il me semblait que j'allais pouvoir une fois avec ma carte GPU »).

Fichier dans storage/zeko_images/<id>.jpg|png (hors du dossier public, inclus dans la sauvegarde) ; lu seulement par
l'API avec le jeton, par la personne qui a acces a la conversation. Une grande image est reduite (MAX_SIDE) avant
d'etre gardee : le modele visuel n'en voit pas plus et la conversation reste legere.
"""
import base64
import io
import re
import uuid
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / "storage" / "zeko_images"
MAX_BYTES = 15 * 1024 * 1024          # avant reduction
MAX_PER_MESSAGE = 4
MAX_SIDE = 1600
_DATA_URL = re.compile(r"^data:(image/(?:png|jpeg|webp|gif));base64,(.+)$", re.S)
MEDIA = {".jpg": "image/jpeg", ".png": "image/png"}


def save(data_url: str) -> str:
    """Ecrit l'image (adresse data: du navigateur) et renvoie son nom de fichier. ValueError si ce n'est pas une image."""
    from PIL import Image, ImageOps
    m = _DATA_URL.match(data_url or "")
    if not m:
        raise ValueError("Seules les images (PNG, JPEG, WebP, GIF) sont acceptées")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except ValueError:
        raise ValueError("Image illisible")
    if len(raw) > MAX_BYTES:
        raise ValueError("Image trop grosse (15 Mo maximum)")
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        raise ValueError("Image illisible")
    img = ImageOps.exif_transpose(img)                 # photo de cellulaire : dans le bon sens
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    keep_alpha = img.mode in ("RGBA", "LA", "P") and m.group(1) != "image/jpeg"
    out = io.BytesIO()
    if keep_alpha:                                      # capture d'écran avec transparence : PNG
        img.convert("RGBA").save(out, "PNG", optimize=True)
        ext = ".png"
    else:
        img.convert("RGB").save(out, "JPEG", quality=88)
        ext = ".jpg"
    DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4()}{ext}"
    (DIR / name).write_bytes(out.getvalue())
    return name


def path_of(name: str) -> Path:
    return DIR / Path(name).name                        # jamais de chemin fourni de l'exterieur


MODEL_SIDE = 1024       # TASK-006.27 : 2 images a 1 600 px = memoire du modele pleine (2026-11-12) ; 1 024 px = lues justes


def data_url(name: str) -> str | None:
    """L'image telle qu'envoyee au modele (format OpenAI image_url), reduite a MODEL_SIDE ; None si le fichier n'existe plus."""
    from PIL import Image
    p = path_of(name)
    if not p.exists():
        return None
    img = Image.open(p)
    if max(img.size) <= MODEL_SIDE:
        return f"data:{MEDIA.get(p.suffix, 'image/jpeg')};base64,{base64.b64encode(p.read_bytes()).decode()}"
    img.thumbnail((MODEL_SIDE, MODEL_SIDE))
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=88)
    return f"data:image/jpeg;base64,{base64.b64encode(out.getvalue()).decode()}"


def remove(names) -> None:
    for n in names or []:
        try:
            path_of(n).unlink()
        except FileNotFoundError:
            pass


# ── TASK-006.28 : photos d'une facture envoyees dans la conversation -> file des recus ─────────────────────────────────
INVOICE_WORDS = re.compile(r"(?i)\b(factures?|re[çc]us?|achats?|d[ée]penses?|invoices?|receipts?|bills?)\b")


def _pil_from_data_url(data_url: str):
    from PIL import Image, ImageOps
    m = _DATA_URL.match(data_url or "")
    if not m:
        return None
    img = Image.open(io.BytesIO(base64.b64decode(m.group(2), validate=False)))
    img.load()
    return ImageOps.exif_transpose(img)


def to_pdf(images) -> bytes:
    """Les images (PIL) d'UNE facture -> un seul PDF, une page par image, dans l'ordre (« les deux parties de facture
    d'un achat ») : la file des recus lit alors la facture en entier. Pleine resolution (au plus 3000 px) pour la lecture."""
    pages = []
    for img in images:
        img = img.convert("RGB")
        img.thumbnail((3000, 3000))
        pages.append(img)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=200)
    return out.getvalue()


def pdf_from_data_urls(urls: list[str]) -> bytes | None:
    imgs = [i for i in (_pil_from_data_url(u) for u in urls) if i is not None]
    return to_pdf(imgs) if imgs else None


def pdf_from_names(names: list[str]) -> bytes | None:
    from PIL import Image
    imgs = [Image.open(path_of(n)) for n in names if path_of(n).exists()]
    return to_pdf(imgs) if imgs else None


async def queue_receipt(db, raw: bytes, title: str, user_id) -> tuple[str, str | None]:
    """Met le PDF dans la file des recus d'Achats › Depenses (meme file qu'un depot). (texte pour Zeko, id du recu)."""
    import hashlib
    from sqlalchemy import select
    from app.api.v1.endpoints.purchases import _store_receipt
    from app.models.purchases import ReceiptDocument
    sha = hashlib.sha256(raw).hexdigest()
    if (await db.execute(select(ReceiptDocument.id).where(ReceiptDocument.sha256 == sha, ReceiptDocument.status != "failed"))).first():
        return "ces images sont déjà dans la file des reçus d'Achats › Dépenses", None
    safe = re.sub(r"[^\w\- ]+", "", title or "")[:60].strip() or "Facture"
    d = _store_receipt(raw, f"{safe} (photos Zéko).pdf", "photos envoyées dans la conversation avec Zéko", user_id)
    d.mime = "application/pdf"
    db.add(d)
    await db.commit()
    return "les images ont été mises ensemble en un seul document et envoyées dans la file des reçus d'Achats › Dépenses", str(d.id)
