"""Deuxième cerveau — alimentation de la vue 3D (TASK-039.1, remplace l'affichage Graphiti ; carte : TASK-062).

Lit en LECTURE SEULE la carte SQLite publiée par /home/simpleip/cerveau (settings.CERVEAU_DB). La carte est
publiée d'un coup (os.replace) : on lit toujours une version complète, et chaque construction est visible dès
qu'elle est publiée (la vue « live » relit toutes les quelques secondes).

Niveau « architecture » : projets, serveurs, services, dossiers, modules, scripts, écrans, tables, réglages
d'interconnexion, règles, guides, décisions ; les relations fines (appels de fonctions, écritures de colonnes,
appels d'écrans vers les routes) sont regroupées au niveau de leur module, avec un poids.
Niveau « détail » : en plus, fonctions et routes, limité par `limite`.
"""
import json
import os
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query
from app.core.config import settings
from app.api.v1.endpoints.admin import require_admin
from app.models.user import User

router = APIRouter()

ARCHI = ("project", "server", "service", "dir", "module", "script", "screen", "component", "table", "setting",
         "rule", "guide", "decision", "project_note", "component_note", "interconnexion", "action", "path", "domain", "concept")
DETAIL = ARCHI + ("function", "route")


def _connect():
    p = settings.CERVEAU_DB
    if not os.path.exists(p):
        raise HTTPException(status_code=503, detail="Carte du deuxième cerveau introuvable (pas encore construite)")
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)


def _owner_map(c):
    """Chaque nœud fin (fonction, route, modèle, colonne) -> son représentant au niveau architecture."""
    mod_by_file = {f: n for n, f in c.execute("select n,file from nodes where type in ('module','script','screen','component')")}
    table_of_col = {a: b for a, b in c.execute("select src,dst from edges where type='COLUMN_OF'")}
    table_of_model = {a: b for a, b in c.execute("select src,dst from edges where type='MAPS_TABLE'")}
    route_handler = {a: b for a, b in c.execute("select src,dst from edges where type='HANDLED_BY'")}
    own = {}
    for n, t, f in c.execute("select n,type,file from nodes"):
        if t == "column": own[n] = table_of_col.get(n)
        elif t == "model": own[n] = table_of_model.get(n)
        elif t in ("function", "class"): own[n] = mod_by_file.get(f)
        elif t == "route": own[n] = mod_by_file.get(f)
        else: own[n] = n
    for r, h in route_handler.items():
        own[r] = own.get(h, own.get(r))
    return own


@router.get("/graph")
def get_brain_graph(niveau: str = Query("architecture", pattern="^(architecture|detail)$"),
                    limite: int = Query(4000, ge=50, le=8000),
                    _: User = Depends(require_admin)):
    c = _connect()
    try:
        keep = ARCHI if niveau == "architecture" else DETAIL
        rows = c.execute(f"select n,id,type,name,file,line,projet,statut from nodes where type in ({','.join('?' * len(keep))})", keep).fetchall()
        nodes = {r[0]: dict(id=r[1], label=r[3] or r[1], type=r[2], file=r[4], line=r[5], projet=r[6], statut=r[7]) for r in rows}
        own = _owner_map(c) if niveau == "architecture" else {n: n for n in nodes}
        if niveau == "detail" and len(nodes) > limite:
            deg = dict(c.execute("select src, count(*) from edges group by src").fetchall())
            ordered = sorted(nodes, key=lambda n: (nodes[n]["type"] not in ARCHI, -deg.get(n, 0)))
            nodes = {n: nodes[n] for n in ordered[:limite]}
        agg = {}
        for s, t, d, st in c.execute("select src,type,dst,statut from edges where type not in ('DEFINES','MENTIONS','ABOUT_TASK','INJECTS','SOURCE')"):
            a = own.get(s, s) if niveau == "architecture" else s
            b = own.get(d, d) if niveau == "architecture" else d
            if a is None or b is None or a == b or a not in nodes or b not in nodes:
                continue
            if t == "CALLS_API" and niveau == "architecture": t = "APPELLE_API"
            k = (a, b, t)
            cur = agg.setdefault(k, {"n": 0, "statut": st})
            cur["n"] += 1
            if st == "à_valider": cur["statut"] = st
        pair = {}
        for (a, b, t), v in agg.items():                       # une paire = un lien, avec ses types et son poids
            cur = pair.setdefault((a, b), {"types": {}, "statut": "calculé"})
            cur["types"][t] = cur["types"].get(t, 0) + v["n"]
            if v["statut"] == "à_valider" or (v["statut"] == "vérifié" and cur["statut"] == "calculé"): cur["statut"] = v["statut"]
        PRIO = ("CONNECTS_TO", "APPLIES_TO", "APPELLE_API", "WRITES", "CALLS", "READS", "USES_MODEL", "USES_SETTING", "IMPORTS")
        links = []
        for (a, b), v in pair.items():
            main = next((t for t in PRIO if t in v["types"]), max(v["types"], key=v["types"].get))
            links.append(dict(source=nodes[a]["id"], target=nodes[b]["id"], type=main, types=v["types"], poids=sum(v["types"].values()), statut=v["statut"]))
        used = {l["source"] for l in links} | {l["target"] for l in links}
        out = [v for v in nodes.values() if v["id"] in used or v["type"] in ("project", "server", "rule", "guide", "decision", "domain", "concept")]
        return {"niveau": niveau, "nodes": out, "links": links}
    finally:
        c.close()


@router.get("/etat")
def get_brain_state(_: User = Depends(require_admin)):
    """État de la dernière construction (journal) : couverture, statuts, anomalies, volume, structure."""
    p = os.path.join(os.path.dirname(settings.CERVEAU_DB), "journal", "dernier.json")
    if not os.path.exists(p):
        raise HTTPException(status_code=503, detail="Aucune construction enregistrée")
    with open(p, encoding="utf-8") as f:
        j = json.load(f)
    c = _connect()
    try:
        anomalies = [dict(code=a, cible=b, detail=d) for a, b, d in c.execute("select code,cible,detail from anomalies limit 200")]
    finally:
        c.close()
    keep = ("date", "duree_s", "noeuds", "relations", "noeuds_par_type", "noeuds_par_statut", "relations_par_statut",
            "connaissances_redigees", "couverture", "anomalies", "volume", "comparaison", "fichiers_modifies_non_commites", "structure")
    out = {k: j.get(k) for k in keep}
    out["volume"] = {k: v for k, v in (j.get("volume") or {}).items() if k != "par_table"}
    out["liste_anomalies"] = anomalies
    return out
