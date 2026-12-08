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
    # 9 buts chacun : départage au plus petit nombre de penalties (règle LFP), A (1) devant B (3) devant C (5)
    assert [j["nom"] for j in js] == ["Joueur A", "Joueur B", "Joueur C", "Joueur D"]
    assert js[0]["equipe"] == "marseille" and js[1]["equipe"] == "paris-fc"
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


def test_corrections_officielles_et_departage():
    # Cas réel 2024-25 : l'API compte 22 buts à Greenwood, le décompte officiel 21 ; à égalité avec
    # Dembélé, c'est Dembélé (1 penalty contre 7) qui est meilleur buteur.
    api = _reponse([_buteur("Mason Greenwood", "Olympique de Marseille", 22, 5, 7, 34),
                    _buteur("Ousmane Dembélé", "Paris Saint-Germain FC", 21, 7, 1, 30)])
    corr = {"2024-25": [{"joueur": "Mason Greenwood", "buts": 21}, {"joueur": "Inconnu", "buts": 3}]}
    sortie = joueurs.construire({"2026-27": COURANTE, "2024-25": api}, _ref(), "2026-27", corr)
    top = sortie["historique"][0]["buteurs"]
    assert [(j["nom"], j["buts"]) for j in top] == [("Ousmane Dembélé", 21), ("Mason Greenwood", 21)]
    assert top[1]["corrige"] is True
    assert sortie["corrections_sans_joueur"] == ["Inconnu"]


def test_fichier_de_corrections_lisible():
    corr = joueurs.charger_corrections("fr-ligue1")
    assert all("joueur" in c and "source" in c for cs in corr.values() for c in cs)


# Extrait réel (forme) de la section « Classement des passeurs » de Wikipédia
WIKITEXTE = """=== Classement des passeurs ===
{| class="wikitable" style="text-align: center;"
|+ Source : [https://ligue1.com Ligue 1].
! scope="col" | Rang
! scope="col" | Passeurs
! scope="col" | Club
! scope="col" | Passes
|- bgcolor="gold"
| {{1er}}
| align="left" | {{FRA-d}} [[Joueur B]]
| [[Paris Football Club|Paris FC]]
| 7
|-
| 2
| align="left" | {{VEN-d}} [[Cristian Cásseres Jr.]]
| [[Toulouse FC]]
| 6
|-
| 3 || align="left" | {{FRA-d}} [[Joueur A (footballeur)|Joueur A]] || [[Olympique de Marseille]] || 4
|}

==== Passeurs par journée ====
"""


def test_lire_le_classement_wikipedia():
    from pipeline.sources import wikipedia as wp
    lignes = wp.lire(WIKITEXTE)
    assert [(l["nom"], l["club"], l["passes"]) for l in lignes] == [
        ("Joueur B", "Paris FC", 7), ("Cristian Cásseres Jr.", "Toulouse FC", 6), ("Joueur A", "Olympique de Marseille", 4)]
    assert wp.titre_article("Championnat de France de football {debut}-{fin}", "2026-27") == \
        "Championnat de France de football 2026-2027"


def test_passeurs_wikipedia_corrigent_et_ajoutent_les_passeurs_sans_but():
    sortie = joueurs.construire({"2026-27": COURANTE}, _ref(), "2026-27", passeurs={"2026-27": WIKITEXTE},
                                titre_passeurs="Championnat de France de football {debut}-{fin}")
    par_nom = {j["nom"]: j for j in sortie["joueurs"]}
    assert par_nom["Joueur B"]["passes"] == 7 and par_nom["Joueur B"]["passes_officielles"]
    assert par_nom["Joueur A"]["passes"] == 4 and par_nom["Joueur A"]["buts"] == 9  # le reste ne bouge pas
    ajoute = par_nom["Cristian Cásseres Jr."]
    assert (ajoute["buts"], ajoute["passes"], ajoute["equipe"]) == (0, 6, "toulouse")
    assert sortie["joueurs"][-1]["nom"] == "Cristian Cásseres Jr."  # 0 but : en fin de classement des buteurs
    assert sortie["source_passeurs"]["url"].endswith("Championnat_de_France_de_football_2026-2027")
    assert sortie["bilan_passeurs"]["2026-27"]["ajoutes"] == ["Cristian Cásseres Jr."]


def test_passeurs_wikipedia_en_retard_ignores():
    api = _reponse([_buteur(f"Joueur {i}", "Paris FC", 5, 8) for i in range(4)])
    retard = "{|\n" + "".join(f"|-\n| {i+1}\n| [[Joueur {i}]]\n| [[Paris FC]]\n| 6\n" for i in range(4)) + "|}"
    sortie = joueurs.construire({"2026-27": api}, _ref(), "2026-27", passeurs={"2026-27": retard})
    assert all(j["passes"] == 8 for j in sortie["joueurs"])
    assert sortie["bilan_passeurs"]["2026-27"]["applique"] is False and sortie["source_passeurs"] is None


def test_podium_des_passeurs_passes_pris_dans_le_classement_officiel():
    # L'API donne 9 passes à « Autre », absent du classement officiel : il ne monte pas sur le podium historique.
    passee = _reponse([_buteur("Joueur B", "Paris FC", 3, 5), _buteur("Autre", "Paris FC", 3, 9),
                       _buteur("Joueur A", "Olympique de Marseille", 9, 4)])
    sortie = joueurs.construire({"2026-27": COURANTE, "2024-25": passee}, _ref(), "2026-27",
                                passeurs={"2024-25": WIKITEXTE})
    assert [j["nom"] for j in sortie["historique"][0]["passeurs"]] == ["Joueur B", "Cristian Cásseres Jr.", "Joueur A"]
