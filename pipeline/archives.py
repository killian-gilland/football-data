"""Saisons terminées : toutes les pages du site rejouées sur chaque saison passée.

Pour une saison S, on reconstitue l'état du championnat à la fin de S, en ne gardant que les matchs
jusqu'à S (aucune donnée postérieure, sauf pour savoir qui est descendu), puis on appelle
`export.construire` en mode archive. On obtient les mêmes fichiers que pour la saison en cours
(classement, évolution, chances au fil des journées, matchs, équipes, puissance, comparateur, cotes,
joueurs), écrits sous `saisons/<S>/`.

Particularités :
- Probabilités des matchs : rétro-prédictions walk-forward (le modèle n'utilise que les matchs joués
  avant chacun d'eux). Elles n'ont pas été publiées à l'époque ; le site le dit.
- Journées : football-data.co.uk ne les donne pas pour les saisons passées. On les reconstitue d'après
  l'ordre des matchs de chaque équipe (approximatif autour des matchs reportés) ; le site le signale.
- Zones : les places européennes ont trop changé pour être codées sans source ; on retient le titre et
  la relégation, déduite des faits (clubs de S absents de la saison suivante).

Une saison terminée ne change plus : son résultat est mis en cache (donnees/cache/archives), avec une
empreinte du code, de la configuration et des données. Le cache n'est recalculé que si l'un d'eux change.
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import os
import pickle
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from . import backtest as bt
from .config import DOSSIER_CONFIG, DOSSIER_DONNEES, Competition, saison_suivante

VERSION = 1
RACINE_CODE = Path(__file__).resolve().parent


def reconstituer_journees(cur: pd.DataFrame) -> pd.Series:
    """Numéro de journée approximatif : le n-ième match d'une équipe compte pour la n-ième journée ;
    pour un match, on retient le plus grand des deux numéros (un match en retard rejoint la journée en cours)."""
    ordre = cur.sort_values(["date", "match_id"])
    compte: dict[str, int] = {}
    journees = {}
    for r in ordre.itertuples():
        a, b = compte.get(r.dom, 0) + 1, compte.get(r.ext, 0) + 1
        compte[r.dom], compte[r.ext] = a, b
        journees[r.Index] = float(max(a, b))
    return pd.Series(journees).reindex(cur.index)


def zones_deduites(matchs: pd.DataFrame, saison: str) -> list[dict]:
    """Places de relégation d'une saison passée : autant de places, en bas du classement, que de clubs
    absents la saison suivante (relégations sportives et administratives confondues)."""
    eq = set(matchs.loc[matchs["saison"] == saison, "dom"])
    suivants = set(matchs.loc[matchs["saison"] == saison_suivante(saison), "dom"])
    if not suivants:
        return []
    k = len(eq - suivants)
    n = len(eq)
    return [{"code": "relegation", "nom": "Relégation", "positions": list(range(n - k + 1, n + 1))}] if k else []


def preparer(comp: Competition, matchs: pd.DataFrame, saison: str) -> tuple[Competition, pd.DataFrame, bool]:
    """Compétition « figée » à la saison donnée et matchs jusqu'à cette saison (journées complétées si besoin)."""
    formats = copy.deepcopy(comp.formats)
    fmt_s = formats.setdefault("saisons", {}).setdefault(saison, {})
    if not fmt_s.get("zones"):
        fmt_s["zones"] = zones_deduites(matchs, saison)
    comp_s = dataclasses.replace(comp, saison_courante=saison, formats=formats)
    m = matchs[matchs["saison"] <= saison].copy()
    masque = m["saison"] == saison
    reconstituees = bool(m.loc[masque, "journee"].isna().all())
    if reconstituees:
        m.loc[masque, "journee"] = reconstituer_journees(m[masque])
    return comp_s, m, reconstituees


def empreinte(comp: Competition, matchs: pd.DataFrame, saison: str, partage: dict, logos: dict,
              contenu_joueurs: bytes | None, contenu_passeurs: str | None = None) -> str:
    h = hashlib.sha256()
    h.update(f"v{VERSION}|{saison}|{partage['principal']}|{partage['sigma']}".encode())
    io = partage.get("modele_io")
    if io is not None:
        h.update(f"{io.coef_cadre:.6f}|{io.coef_non_cadre:.6f}".encode())
    for f in sorted(RACINE_CODE.rglob("*.py")):
        h.update(f.read_bytes())
    for f in sorted(DOSSIER_CONFIG.rglob("*.yaml")):
        h.update(f.read_bytes())
    jusque = matchs[matchs["saison"] <= saison_suivante(saison)]
    h.update(pd.util.hash_pandas_object(jusque.astype(str), index=False).values.tobytes())
    h.update(json.dumps(logos, sort_keys=True).encode())
    h.update(contenu_joueurs or b"")
    h.update((contenu_passeurs or "").encode("utf-8"))
    return h.hexdigest()


def _construire_saison(args) -> tuple[str, dict]:
    """Calcul d'une saison (fonction de premier niveau pour pouvoir tourner dans un processus à part)."""
    from . import export
    comp, matchs, saison, rapport, maintenant, partage, logos, contenu_joueurs, contenu_passeurs = args
    comp_s, m, reconstituees = preparer(comp, matchs, saison)
    try:
        pred = bt.walk_forward(m, [saison])
    except Exception:  # première saison des données : aucun historique pour prédire
        pred = pd.DataFrame({"saison": pd.Series(dtype=str)})
    archive = {"pred": pred, "principal": partage["principal"], "sigma": partage["sigma"],
               "modele_io": partage["modele_io"], "journees_reconstituees": reconstituees}
    fin = m.loc[m["saison"] == saison, "date"].max()
    sortie = export.construire(comp_s, m, rapport, [], maintenant=fin.to_pydatetime(), logos=logos,
                               contenus_joueurs={saison: contenu_joueurs} if contenu_joueurs else None,
                               contenus_passeurs={saison: contenu_passeurs} if contenu_passeurs else None,
                               archive=archive)
    return saison, sortie.fichiers


def construire_toutes(comp: Competition, matchs: pd.DataFrame, rapport: dict, partage: dict,
                      logos: dict | None = None, contenus_joueurs: dict[str, bytes] | None = None,
                      contenus_passeurs: dict[str, str] | None = None, racine: Path = DOSSIER_DONNEES, processus: int | None = None,
                      saisons: list[str] | None = None) -> tuple[dict[str, object], dict]:
    """Fichiers de toutes les saisons terminées, préfixés par saisons/<saison>/. Renvoie aussi un bilan."""
    logos = logos or {}
    contenus_joueurs = contenus_joueurs or {}
    contenus_passeurs = contenus_passeurs or {}
    cache = racine / "cache" / "archives" / comp.id
    cache.mkdir(parents=True, exist_ok=True)
    saisons = saisons or [s for s in sorted(matchs["saison"].unique()) if s != comp.saison_courante]
    resultats, a_calculer, cles = {}, [], {}
    for s in saisons:
        cle = empreinte(comp, matchs, s, partage, logos, contenus_joueurs.get(s), contenus_passeurs.get(s))
        cles[s] = cle
        f = cache / f"{s}.pickle"
        if f.exists():
            try:
                with open(f, "rb") as fh:
                    contenu = pickle.load(fh)
                if contenu.get("empreinte") == cle:
                    resultats[s] = contenu["fichiers"]
                    continue
            except Exception:
                pass
        a_calculer.append(s)
    if a_calculer:
        taches = [(comp, matchs, s, rapport, None, partage, logos, contenus_joueurs.get(s), contenus_passeurs.get(s))
                  for s in a_calculer]
        n = processus if processus is not None else min(len(taches), os.cpu_count() or 1)
        if n > 1:
            with ProcessPoolExecutor(max_workers=n) as ex:
                calcules = list(ex.map(_construire_saison, taches))
        else:
            calcules = [_construire_saison(t) for t in taches]
        for s, fichiers in calcules:
            resultats[s] = fichiers
            tmp = cache / f"{s}.pickle.tmp"
            with open(tmp, "wb") as fh:
                pickle.dump({"empreinte": cles[s], "fichiers": fichiers}, fh)
            tmp.replace(cache / f"{s}.pickle")
    fichiers = {f"saisons/{s}/{nom}": contenu for s in sorted(resultats) for nom, contenu in resultats[s].items()}
    return fichiers, {"saisons": sorted(resultats), "calculees": a_calculer, "en_cache": len(saisons) - len(a_calculer)}
