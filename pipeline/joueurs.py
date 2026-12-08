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

Passeurs : l'API ne connaît que les buteurs, et ne compte pas toujours les passes comme la LFP. Le haut du
classement des passeurs vient donc de Wikipédia (sources/wikipedia.py, recopie du classement officiel LFP) :
ses chiffres remplacent ceux de l'API pour les joueurs qu'il cite, et les passeurs qui n'ont pas marqué y sont
ajoutés (0 but). Au-delà de son top 10, les passes restent celles de l'API.

Source annexe, jamais bloquante : sans jeton ou si l'API échoue, on garde les fichiers déjà téléchargés.
La saison en cours est rafraîchie à chaque passage ; une saison terminée est téléchargée une seule fois.
Une saison refusée par l'offre gratuite est notée pour ne pas la redemander à chaque passage.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import difflib
import unicodedata

import requests

from .config import DOSSIER_CONFIG, DOSSIER_DONNEES, Competition, _lire_yaml, saison_precedente
from .sources import footballdata_org as fdo
from .sources import wikipedia as wp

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


def dossier_passeurs(comp: Competition, racine: Path = DOSSIER_DONNEES) -> Path:
    return racine / "brut" / comp.id / "wikipedia" / "passeurs"


def mettre_a_jour_passeurs(comp: Competition, saisons: list[str], hors_ligne: bool = False,
                           racine: Path = DOSSIER_DONNEES, telecharger=wp.telecharger,
                           ) -> tuple[dict[str, str], list[str]]:
    """Wikitexte du classement des passeurs de chaque saison ({saison: wikitexte}). La saison en cours est
    relue à chaque passage, une saison terminée une seule fois."""
    cfg = comp.sources.get("wikipedia_passeurs")
    if not cfg:
        return {}, []
    rep = dossier_passeurs(comp, racine)
    alertes, contenus = [], {}
    for s in saisons:
        chemin = rep / f"{s}.txt"
        if not hors_ligne and (s == comp.saison_courante or not chemin.exists()):
            titre = wp.titre_article(cfg["titre"], s)
            try:
                _ecrire(chemin, telecharger(titre).encode("utf-8"))
            except Exception as e:
                alertes.append(f"Passeurs {s} indisponibles sur Wikipédia ({e}).")
        if chemin.exists():
            contenus[s] = chemin.read_text(encoding="utf-8")
    return contenus, alertes


def _cle_nom(nom: str) -> tuple[str, ...]:
    """Nom comparable : sans accents ni casse, « Jr. » et ponctuation retirés."""
    s = unicodedata.normalize("NFKD", str(nom)).encode("ascii", "ignore").decode().lower()
    for c in "-.'’":
        s = s.replace(c, " ")
    return tuple(t for t in s.split() if t not in ("jr", "junior"))


def _retrouver(joueurs: list[dict], nom: str, equipe: str | None) -> dict | None:
    cle = _cle_nom(nom)
    memes = [j for j in joueurs if _cle_nom(j["nom"] or "") == cle]
    exact = [j for j in memes if j["equipe"] == equipe] or memes
    if len(exact) == 1:
        return exact[0]
    # Nom d'usage (« Endrick », « Vitinha ») ou prénom différent : même club et noms inclus l'un dans l'autre
    proches = [j for j in joueurs if j["equipe"] == equipe and equipe is not None and (
        set(cle) <= set(_cle_nom(j["nom"] or "")) or set(_cle_nom(j["nom"] or "")) <= set(cle)
        or _cle_nom(j["nom"] or "")[-1:] == cle[-1:])]
    if len(proches) == 1:
        return proches[0]
    # Translittérations (« Golovine » / « Golovin », « Mousa Al-Tamari » / « Musa Al-Taamari ») : nom proche
    # dans le même club, sans ambiguïté
    if equipe is None:
        return None
    scores = sorted(((difflib.SequenceMatcher(None, " ".join(cle), " ".join(_cle_nom(j["nom"] or ""))).ratio(), i)
                     for i, j in enumerate(joueurs) if j["equipe"] == equipe), reverse=True)
    if scores and scores[0][0] >= 0.8 and (len(scores) == 1 or scores[1][0] < 0.8):
        return joueurs[scores[0][1]]
    return None


def appliquer_passeurs(joueurs: list[dict], lignes: list[dict], ref) -> dict:
    """Remplace les passes par celles du classement Wikipédia (sur place) et ajoute les passeurs sans but.

    Garde-fou : la LFP et l'API ne comptent pas pareil (écarts dans les deux sens). Mais si Wikipédia donne moins
    de passes que l'API pour au moins 3 joueurs et jamais plus, l'article est sans doute en retard sur les
    journées jouées : on n'y touche pas."""
    paires = []
    for l in lignes:
        equipe = ref.identifiant(l["club"]) or ref.identifiant(l["club_article"])
        paires.append((l, equipe, _retrouver(joueurs, l["nom"], equipe)))
    moins = sum(1 for l, _, j in paires if j and l["passes"] < j["passes"])
    plus = sum(1 for l, _, j in paires if j and l["passes"] > j["passes"])
    if moins >= 3 and plus == 0:
        return {"applique": False, "motif": f"en retard sur l'API ({moins} joueurs avec moins de passes)",
                "ajoutes": [], "modifies": []}
    ajoutes, modifies = [], []
    for rang, (l, equipe, j) in enumerate(paires, start=1):
        if j is None:
            j = {"id": None, "nom": l["nom"], "poste": None, "nationalite": None, "naissance": None,
                 "equipe": equipe, "equipe_nom": l["club"], "buts": 0, "passes": 0, "penalties": 0, "matchs": None}
            joueurs.append(j)
            ajoutes.append(l["nom"])
        elif j["passes"] != l["passes"]:
            modifies.append(f"{j['nom']} {j['passes']} -> {l['passes']}")
        j["passes"] = l["passes"]
        j["passes_officielles"] = True
        j["rang_passeur"] = rang  # ordre du classement officiel (départage LFP des égalités)
    joueurs.sort(key=ordre)
    return {"applique": True, "motif": None, "ajoutes": ajoutes, "modifies": modifies}


def ordre_passeurs(j: dict) -> tuple:
    """Passes ; à égalité, l'ordre du classement officiel (qui applique le départage LFP), puis les buts."""
    return (-j["passes"], j.get("rang_passeur") or 999, -j["buts"], j["nom"] or "")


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
               corrections: dict[str, list[dict]] | None = None, passeurs: dict[str, str] | None = None,
               titre_passeurs: str | None = None) -> dict | None:
    """Contenu de joueurs.json : saison en cours complète + meilleurs buteurs et passeurs des saisons passées.

    `passeurs` : wikitexte du classement des passeurs Wikipédia par saison ; `titre_passeurs` : modèle du titre
    de l'article (pour citer la source)."""
    if saison_courante not in contenus:
        return None
    corrections, passeurs = corrections or {}, passeurs or {}
    orphelines, bilans = [], {}

    def preparer(s: str) -> tuple[list[dict], list[str]]:
        js, inc = normaliser(contenus[s], ref)
        if s in passeurs:
            bilan = appliquer_passeurs(js, wp.lire(passeurs[s]), ref)
            if titre_passeurs:
                titre = wp.titre_article(titre_passeurs, s)
                bilan.update(titre=titre, url=wp.url_article(titre))
            bilans[s] = bilan
        orphelines.extend(corriger(js, corrections.get(s)))
        return js, inc

    courants, inconnus = preparer(saison_courante)
    historique = []
    for s in sorted((x for x in contenus if x != saison_courante), reverse=True):
        js, inc = preparer(s)
        inconnus += inc
        if not js:
            continue
        # Saison terminée : si le classement officiel est disponible, le podium des passeurs n'en sort pas (un
        # chiffre de l'API au-dessus du 10e officiel contredit ce classement, ex. 2025-26 Greenwood 8 chez l'API).
        officiels = [j for j in js if j.get("passes_officielles")]
        tri_passes = sorted(officiels or js, key=ordre_passeurs)
        historique.append({"saison": s, "buteurs": [j for j in js if j["buts"] > 0][:TOP_HISTORIQUE],
                           "passeurs": [j for j in tri_passes[:3] if j["passes"] > 0],
                           "source_passeurs": _source(bilans.get(s))})
    return {"saison": saison_courante, "joueurs": courants, "historique": historique,
            "source_passeurs": _source(bilans.get(saison_courante)), "bilan_passeurs": bilans,
            "equipes_non_reconnues": sorted(set(inconnus)), "corrections_sans_joueur": orphelines}


def _source(bilan: dict | None) -> dict | None:
    """Ce qu'il faut afficher pour citer la source des passes (None si Wikipédia n'a pas servi)."""
    if not bilan or not bilan["applique"] or "url" not in bilan:
        return None
    return {"titre": bilan["titre"], "url": bilan["url"]}
