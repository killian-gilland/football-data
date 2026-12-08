"""Classement des passeurs décisifs depuis Wikipédia en français (licence CC BY-SA 4.0).

Pourquoi : l'offre gratuite de football-data.org ne liste que des buteurs (un passeur qui n'a pas marqué n'y
existe pas) et ne compte pas toujours les passes comme la LFP. L'article de saison de Wikipédia
(« Championnat de France de football 2026-2027 ») tient un « Classement des passeurs » (top 10 environ)
recopié du classement officiel de la LFP. Le classement de la LFP lui-même n'est pas réutilisable :
les conditions d'utilisation de ligue1.com l'interdisent sans accord écrit.

Lecture par l'API officielle de MediaWiki (pas de scraping de page) : deux appels par saison, la liste des
sections puis le wikitexte de la section. Source annexe, jamais bloquante.

Format attendu d'une ligne du tableau (wikitexte) :
    |- bgcolor="gold"
    | {{1er}}                                   (ou « 1 »)
    | align="left" | {{FRA-d}} [[Florian Thauvin]]
    | [[Racing Club de Lens|RC Lens]]
    | 9
"""
from __future__ import annotations

import re
import urllib.parse

import requests

API = "https://fr.wikipedia.org/w/api.php"
ARTICLE = "https://fr.wikipedia.org/wiki/{titre}"
ENTETES = {"User-Agent": "ligue1-data/1.0 (site de statistiques open data ; lecture du classement des passeurs)"}
SECTION = "classement des passeurs"

_LIEN = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_ENTIER = re.compile(r"^\d+$")


def titre_article(modele: str, saison: str) -> str:
    """« Championnat de France de football {debut}-{fin} » + « 2026-27 » -> « … 2026-2027 »."""
    debut = int(saison[:4])
    return modele.format(debut=debut, fin=debut + 1)


def url_article(titre: str) -> str:
    return ARTICLE.format(titre=urllib.parse.quote(titre.replace(" ", "_")))


def _api(timeout: float, **params) -> dict:
    r = requests.get(API, params={**params, "format": "json", "redirects": 1}, headers=ENTETES, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise ValueError(data["error"].get("info", "erreur de l'API Wikipédia"))
    return data


def telecharger(titre: str, timeout: float = 30.0) -> str:
    """Wikitexte de la section « Classement des passeurs » de l'article (ValueError si absente)."""
    sections = _api(timeout, action="parse", page=titre, prop="sections")["parse"]["sections"]
    index = next((s["index"] for s in sections if s["line"].strip().lower() == SECTION), None)
    if index is None:
        raise ValueError(f"pas de section « Classement des passeurs » dans « {titre} »")
    return _api(timeout, action="parse", page=titre, prop="wikitext", section=index)["parse"]["wikitext"]["*"]


def _sans_attributs(cellule: str) -> str:
    """« align="left" | contenu » -> « contenu » (le « | » d'attributs est hors liens [[…]] et modèles {{…}})."""
    profondeur = 0
    for i, c in enumerate(cellule):
        if cellule.startswith(("[[", "{{"), i):
            profondeur += 1
        elif cellule.startswith(("]]", "}}"), i):
            profondeur -= 1
        elif c == "|" and profondeur == 0:
            return cellule[i + 1:] if "=" in cellule[:i] else cellule
    return cellule


def _cellules(ligne: str) -> list[str]:
    """Cellules d'une ligne de tableau (une par ligne « | … » ou plusieurs séparées par « || »)."""
    return [_sans_attributs(c.strip()).strip() for c in ligne.split("||")]


def lire(wikitexte: str) -> list[dict]:
    """Lignes {nom, club, passes} du premier tableau de la section, dans l'ordre de l'article."""
    debut = wikitexte.find("{|")
    fin = wikitexte.find("|}", debut)
    if debut < 0 or fin < 0:
        return []
    lignes, courante = [], []
    for brut in wikitexte[debut:fin].splitlines()[1:]:
        brut = brut.strip()
        if brut.startswith("|-"):
            lignes.append(courante)
            courante = []
        elif brut.startswith("|") and not brut.startswith("|+"):
            courante += _cellules(brut[1:])
    lignes.append(courante)
    res = []
    for cellules in lignes:
        liens = [(m, c) for c in cellules for m in _LIEN.finditer(c)]
        entiers = [c for c in cellules if _ENTIER.match(c)]
        if len(liens) < 2 or not entiers:
            continue  # ligne d'en-tête ou ligne mal formée
        (joueur, _), (club, _) = liens[0], liens[1]
        res.append({"nom": (joueur.group(2) or joueur.group(1)).strip(),
                    "club": (club.group(2) or club.group(1)).strip(),
                    "club_article": club.group(1).strip(),
                    "passes": int(entiers[-1])})
    return res
