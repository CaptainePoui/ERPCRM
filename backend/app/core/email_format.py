"""TASK-003.10 : un courriel enregistré doit avoir la forme quelquechose@domaine.extension (Philippe 2026-12-15 :
« pas besoin de vérifier là, juste le fait d'avoir un a commercial et un point quelque chose ; sinon un petit pop-up
quand j'essaie de sauver : impossible courriel invalide »). Seulement la forme : l'adresse n'est pas essayée.

Les schémas appellent `valid` (validateur pydantic) ; l'erreur sort en 400 avec un texte simple (main.py), que
l'écran affiche en fenêtre (services/api.js)."""
import re

_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]+$")
PREFIX = "Impossible : courriel invalide"


def message(value: str) -> str:
    return f"{PREFIX} « {value} » (il faut un @ et un .quelque chose, ex. nom@compagnie.com)"


def valid(value: str | None) -> str | None:
    """Vide = permis (on efface le courriel) ; sinon la forme est exigée. Les espaces autour sont retirés."""
    if value is None:
        return None
    v = value.strip()
    if v and not _SHAPE.match(v):
        raise ValueError(message(v))
    return v
