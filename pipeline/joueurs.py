"""Stats individuelles : buteurs et passeurs, via l'API football-data.org (offre gratuite).

Endpoint v4 : GET /v4/competitions/{code}/scorers?season={année de début}&limit={n}
-> {"season": {"startDate"}, "scorers": [{"player": {"id", "name", "position", "nationality", "dateOfBirth"},
                                          "team": {"name", "shortName", "tla"},
                                          "goals", "assists", "penalties", "playedMatches"}]}

Départage (règle LFP du meilleur buteur) : à nombre de buts égal, celui qui a marqué le moins de penalties
passe devant. Les écarts connus entre l'API et le décompte officiel sont corrigés à la main dans
config/corrections/joueurs.yaml (chaque correction cite sa source).

Limite connue : l'API ne liste que des buteurs. Un joueur qui a fait des passes décisives sans marquer
n'y figure pas ; le classement des passeurs est donc celui des passeurs *parmi les buteurs*.

Source annexe, jamais bloquante : sans jeton ou si l'API échoue, on garde les fichiers déjà téléchargés.
La saison en cours est rafraîchie à chaque passage ; une saison terminée est téléchargée une seule fois.
Une saison refusée par l'offre gratuite est notée pour ne pas la redemander à chaque passage.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from .config import DOSSIER_CONFIG, DOSSIER_DONNEES, Competition, _lire_yaml, saison_precedente
from .sources import footballdata_org as fdo

URL = "https://api.football-data.org/v4/competitions/{code}/scorers?season={annee}&limit={limite}"
LIMITE = 300            # assez pour couvrir tous les buteurs d'une saison de Ligue 1
NB_SAISONS_PASSEES = 10
PAUSE = 7.0             # offre gratuite : 10 appels par minute, partagés avec les autres appels
TOP_HISTORIQUE = 5


def telecharger(code: str, saison: str, cle: str, timeout: float = 30.0) -> bytes:
    r = requests.get(URL.format(code=code, annee=saison[:4], limite=LIMITE),
                     headers={"X-Auth-Token": cle}, timeout=timeout)
    r.raise_for_status()
    return r.content


def dossier(comp: Competition, racine: Path = DOSSIER_DONNEES) -> Path:
    return racine / "brut" / comp.id / "football-data-org" / "buteurs"


def _ecrire(chemin: Path, contenu: bytes) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    tmp.write_bytes(contenu)
    tmp.replace(chemin)


def _statut_http(e: Exception) -> int | None:
    rep = getattr(e, "response", None)
    return getattr(rep, "status_code", None)


def mettre_a_jour(comp: Competition, hors_ligne: bool = False, racine: Path = DOSSIER_DONNEES,
                  telecharger=telecharger, dormir=time.sleep, cle: str | None = None,
                  ) -> tuple[dict[str, bytes], list[str]]:
    """Télécharge ce qui manque et renvoie {saison: contenu brut} pour toutes les saisons disponibles."""
    cfg = comp.sources.get("football_data_org")
    if not cfg:
        return {}, []
    rep = dossier(comp, racine)
    f_refus = rep / "indisponibles.json"
    refus = set(json.loads(f_refus.read_text(encoding="utf-8"))) if f_refus.exists() else set()
    saisons = [comp.saison_courante]
    for _ in range(NB_SAISONS_PASSEES):
        saisons.append(saison_precedente(saisons[-1]))
    cle = cle if cle is not None else fdo.jeton()
    alertes, appels, contenus = [], 0, {}
    for i, s in enumerate(saisons):
        chemin = rep / f"{s}.json"
        courante = i == 0
        a_telecharger = courante or (not chemin.exists() and s not in refus)
        if cle and not hors_ligne and a_telecharger:
            for essai in (1, 2):
                dormir(PAUSE if appels else 0)
                appels += 1
                try:
                    _ecrire(chemin, telecharger(cfg["code"], s, cle))
                    break
                except Exception as e:
                    code = _statut_http(e)
                    if code == 429 and essai == 1:  # quota de la minute atteint : on attend et on réessaie une fois
                        dormir(61)
                        continue
                    if code in (403, 404) and not courante:
                        refus.add(s)
                    else:
                        alertes.append(f"Buteurs {s} indisponibles sur football-data.org ({e}).")
                    break
        if chemin.exists():
            contenus[s] = chemin.read_bytes()
    if refus:
        _ecrire(f_refus, json.dumps(sorted(refus), ensure_ascii=False).encode("utf-8"))
    return contenus, alertes


def ordre(j: dict) -> tuple:
    """Ordre du classement des buteurs : buts, puis le moins de penalties (règle LFP), puis passes."""
    return (-j["buts"], j["penalties"], -j["passes"], j["nom"] or "")


def charger_corrections(cid: str, dossier: Path = DOSSIER_CONFIG) -> dict[str, list[dict]]:
    chemin = dossier / "corrections" / "joueurs.yaml"
    return (_lire_yaml(chemin).get(cid) or {}) if chemin.exists() else {}


def corriger(joueurs: list[dict], corrections: list[dict]) -> list[str]:
    """Applique les corrections (sur place) ; renvoie celles qui ne trouvent pas leur joueur."""
    orphelines = []
    for c in corrections or []:
        cible = next((j for j in joueurs if j["nom"] == c["joueur"]), None)
        if cible is None:
            orphelines.append(c["joueur"])
            continue
        for champ in ("buts", "passes", "penalties"):
            if champ in c:
                cible[champ] = int(c[champ])
        cible["corrige"] = True
    joueurs.sort(key=ordre)
    return orphelines


def normaliser(contenu: bytes, ref) -> tuple[list[dict], list[str]]:
    """Liste des joueurs (identifiants d'équipes du référentiel) et noms d'équipes non reconnus."""
    data = json.loads(contenu.decode("utf-8"))
    joueurs, inconnus = [], set()
    for x in data.get("scorers") or []:
        p, t = x.get("player") or {}, x.get("team") or {}
        noms = [n for n in (t.get("name"), t.get("shortName"), t.get("tla")) if n]
        equipe = next((eid for eid in map(ref.identifiant, noms) if eid), None)
        if equipe is None and noms:
            inconnus.add(noms[0])
        buts = int(x.get("goals") or 0)
        matchs = x.get("playedMatches")
        joueurs.append({
            "id": p.get("id"), "nom": p.get("name"), "poste": p.get("position") or p.get("section"),
            "nationalite": p.get("nationality"), "naissance": p.get("dateOfBirth"),
            "equipe": equipe, "equipe_nom": t.get("shortName") or t.get("name"),
            "buts": buts, "passes": int(x.get("assists") or 0), "penalties": int(x.get("penalties") or 0),
            "matchs": int(matchs) if matchs else None,
        })
    joueurs.sort(key=ordre)
    return joueurs, sorted(inconnus)


def construire(contenus: dict[str, bytes], ref, saison_courante: str,
               corrections: dict[str, list[dict]] | None = None) -> dict | None:
    """Contenu de joueurs.json : saison en cours complète + meilleurs buteurs et passeurs des saisons passées."""
    if saison_courante not in contenus:
        return None
    corrections = corrections or {}
    orphelines = []
    courants, inconnus = normaliser(contenus[saison_courante], ref)
    orphelines += corriger(courants, corrections.get(saison_courante))
    historique = []
    for s in sorted((x for x in contenus if x != saison_courante), reverse=True):
        js, inc = normaliser(contenus[s], ref)
        orphelines += corriger(js, corrections.get(s))
        inconnus += inc
        if not js:
            continue
        passeurs = sorted(js, key=lambda j: (-j["passes"], -j["buts"]))
        historique.append({"saison": s, "buteurs": js[:TOP_HISTORIQUE],
                           "passeurs": [j for j in passeurs[:3] if j["passes"] > 0]})
    return {"saison": saison_courante, "joueurs": courants, "historique": historique,
            "equipes_non_reconnues": sorted(set(inconnus)), "corrections_sans_joueur": orphelines}
