import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asyncio

# Une seule boucle pour tous les essais de bout en bout : l'application garde des connexions (moteur de la base)
# liées à la boucle qui les a créées ; une boucle par essai les rend inutilisables à l'essai suivant.
LOOP = asyncio.new_event_loop()


def run_async(coro):
    return LOOP.run_until_complete(coro)
