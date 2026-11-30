import json

import requests

from pipeline import joueurs
from pipeline.config import charger_competitions, charger_referentiel
from pipeline.referentiel import Referentiel


def _reponse(scorers):
    return json.dumps({"season": {"startDate": "2026-08-22"}, "scorers": scorers}).encode()


def _buteur(nom, equipe, buts, passes, pen=0, matchs=12):
    return {"player": {"id": hash(nom) % 10000, "name": nom, "position": "Offence", "nationality": "France"},
            "team": {"name": equipe, "shortName": equipe, "tla": equipe[:3].upper()},
            "goals": buts, "assists": passes, "penalties": pen, "playedMatches": matchs}


COURANTE = _reponse([
    _buteur("Joueur B", "Paris FC", 9, 5, 3),
    _buteur("Joueur A", "Olympique de Marseille", 9, 4, 1),
    _buteur("Joueur C", "Stade Rennais FC 1901", 9, None, 5, 9),
    _buteur("Joueur D", "Club Fantôme", 2, 0),
])


def _ref():
    return Referentiel(charger_referentiel("fr"))


def test_normaliser_identifie_les_clubs_et_trie():
    js, inconnus = joueurs.normaliser(COURANTE, _ref())
    assert [j["nom"] for j in js] == ["Joueur B", "Joueur A", "Joueur C", "Joueur D"]  # buts, puis passes
    assert js[0]["equipe"] == "paris-fc" and js[1]["equipe"] == "marseille"
    assert js[2]["passes"] == 0  # passes absentes = 0
    assert js[3]["equipe"] is None and js[3]["equipe_nom"] == "Club Fantôme"
    assert inconnus == ["Club Fantôme"]


class _Erreur(requests.HTTPError):
    def __init__(self, code):
        super().__init__(f"{code}")
        self.response = type("R", (), {"status_code": code})()


def test_mettre_a_jour_cache_et_refus(tmp_path):
    comp = charger_competitions()["fr-ligue1"]
    appels = []

    def faux(code, saison, cle):
        appels.append(saison)
        if saison == "2016-17":
            raise _Erreur(403)
        return COURANTE

    contenus, alertes = joueurs.mettre_a_jour(comp, racine=tmp_path, telecharger=faux, dormir=lambda s: None, cle="x")
    assert appels[0] == comp.saison_courante and len(appels) == joueurs.NB_SAISONS_PASSEES + 1
    assert "2016-17" not in contenus and comp.saison_courante in contenus and not alertes

    # Second passage : seule la saison en cours est redemandée (passées en cache, refusée mémorisée).
    appels.clear()
    contenus2, _ = joueurs.mettre_a_jour(comp, racine=tmp_path, telecharger=faux, dormir=lambda s: None, cle="x")
    assert appels == [comp.saison_courante]
    assert set(contenus2) == set(contenus)


def test_mettre_a_jour_sans_jeton_garde_le_cache(tmp_path):
    comp = charger_competitions()["fr-ligue1"]
    chemin = joueurs.dossier(comp, tmp_path) / f"{comp.saison_courante}.json"
    chemin.parent.mkdir(parents=True)
    chemin.write_bytes(COURANTE)

    def interdit(*a):
        raise AssertionError("aucun appel sans jeton")

    contenus, alertes = joueurs.mettre_a_jour(comp, racine=tmp_path, telecharger=interdit, dormir=lambda s: None, cle="")
    assert list(contenus) == [comp.saison_courante] and not alertes


def test_construire_historique():
    passee = _reponse([_buteur("Ancien", "Paris Saint-Germain FC", 21, 7), _buteur("Autre", "Paris FC", 3, 9)])
    sortie = joueurs.construire({"2026-27": COURANTE, "2024-25": passee}, _ref(), "2026-27")
    assert sortie["saison"] == "2026-27" and len(sortie["joueurs"]) == 4
    h = sortie["historique"][0]
    assert h["saison"] == "2024-25" and h["buteurs"][0]["nom"] == "Ancien"
    assert h["passeurs"][0]["nom"] == "Autre"
    assert joueurs.construire({}, _ref(), "2026-27") is None
