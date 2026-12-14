import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from pipeline import export, predictions
from pipeline.modeles import dixon_coles as dc
from pipeline.simulation import simuler
from tests.conftest import faire_saison

FMT = {"points": {"victoire": 3, "nul": 1}, "departage": ["diff", "buts_pour"],
       "zones": [{"code": "titre", "positions": [1]}, {"code": "rel", "positions": [4]}]}


def _modele(equipes, attaque=None):
    n = len(equipes)
    return dc.ModeleDC(equipes=equipes, attaque=np.array(attaque or [0.0] * n), defense=np.zeros(n),
                       mu=0.2, gamma=0.2, rho=0.0)


def test_simulation_probabilites_coherentes():
    eq = ["a", "b", "c", "d"]
    m = faire_saison(eq, a_venir=6)
    res = simuler(m, _modele(eq, [0.6, 0.0, 0.0, -0.6]), FMT, n_sims=4000)
    pos = np.array([e["positions"] for e in res["equipes"]])
    np.testing.assert_allclose(pos.sum(axis=0), 1, atol=1e-9)  # chaque rang occupé une fois
    np.testing.assert_allclose(pos.sum(axis=1), 1, atol=1e-9)  # chaque équipe a un rang
    assert sum(e["titre"] for e in res["equipes"]) == pytest.approx(1)
    for e in res["equipes"]:
        assert e["points_attendus"] >= e["points_actuels"]


def test_simulation_saison_terminee_est_deterministe():
    eq = ["a", "b", "c", "d"]
    m = faire_saison(eq)
    res = simuler(m, _modele(eq), FMT, n_sims=500)
    assert res["matchs_restants"] == 0
    for e in res["equipes"]:
        assert max(e["positions"]) == pytest.approx(1.0)


def test_journal_ajout_seul_et_pas_de_prediction_le_jour_meme(tmp_path):
    t1 = datetime(2026, 11, 24, 6, 0, tzinfo=timezone.utc)
    prev = [{"match_id": "m1", "date": "2026-11-27", "modele": "x", "p": [0.5, 0.3, 0.2]},
            {"match_id": "m2", "date": "2026-11-24", "modele": "x", "p": [0.4, 0.3, 0.3]}]
    assert predictions.enregistrer("t", prev, t1, racine=tmp_path) == 1  # m2 est le jour même : refusé
    # Même prédiction : rien n'est ajouté
    assert predictions.enregistrer("t", prev, t1, racine=tmp_path) == 0
    # Nouvelle prédiction : ajoutée, l'ancienne reste
    prev[0]["p"] = [0.45, 0.3, 0.25]
    t2 = datetime(2026, 11, 25, 6, 0, tzinfo=timezone.utc)
    assert predictions.enregistrer("t", prev, t2, racine=tmp_path) == 1
    j = predictions.lire("t", racine=tmp_path)
    assert len(j) == 2 and j[0]["p"] == [0.5, 0.3, 0.2]
    assert predictions.retenues(j)["m1"]["p"] == [0.45, 0.3, 0.25]


def test_journal_ignore_une_prediction_horodatee_le_jour_du_match():
    j = [{"match_id": "m", "horodatage": "2026-11-26T06:00:00+00:00", "date_match": "2026-11-27", "p": [1, 0, 0]},
         {"match_id": "m", "horodatage": "2026-11-27T05:00:00+00:00", "date_match": "2026-11-27", "p": [0, 0, 1]}]
    assert predictions.retenues(j)["m"]["p"] == [1, 0, 0]


def test_export_propre_et_ecriture_atomique(tmp_path):
    data = {"x": np.float64(np.nan), "y": np.int64(3), "z": [np.float32(0.123456)], "d": pd.Timestamp("2026-01-02")}
    p = export.propre(data)
    assert p == {"x": None, "y": 3, "z": [0.1235], "d": "2026-01-02"}
    export.ecrire("c", {"a.json": {"v": 1}}, dossier=tmp_path)
    export.ecrire("c", {"b.json": {"v": 2}}, dossier=tmp_path)
    fichiers = sorted(f.name for f in (tmp_path / "c").iterdir())
    assert fichiers == ["b.json"]  # remplacement complet, pas de mélange
    assert json.loads((tmp_path / "c" / "b.json").read_text()) == {"v": 2}


def test_enjeux_coherents_avec_le_resultat():
    eq = ["a", "b", "c", "d"]
    m = faire_saison(eq, a_venir=4)
    suivi = m[m["statut"] == "a_venir"]["match_id"].iloc[0]
    res = simuler(m, _modele(eq, [0.2, 0.0, 0.0, -0.2]), FMT, n_sims=6000, suivis=[suivi])
    e = res["enjeux"][suivi]
    titre_dom = e["dom"]["titre"]          # [si victoire dom, si nul, si victoire ext]
    assert titre_dom[0] >= titre_dom[2]     # gagner ne peut pas faire baisser ses chances de titre
    assert e["dom"]["points"][0] > e["dom"]["points"][2]
    assert 0 <= e["importance"] <= 1


def test_evolution_des_chances_une_valeur_par_journee(comp_test):
    from pipeline.simulation import evolution_chances
    s1 = faire_saison(["a", "b", "c", "d"], saison="2023-24", graine=1)
    s2 = faire_saison(["a", "b", "c", "d"], saison="2024-25", graine=2, a_venir=4)
    m = pd.concat([s1, s2], ignore_index=True)
    evo = evolution_chances(m, comp_test, "2024-25", n_sims=500)
    assert evo["journees"][0] == 0                     # pronostic d'avant-saison
    for e in evo["equipes"]:
        assert len(e["titre"]) == len(evo["journees"]) == len(e["note"])  # note de force après chaque journée
    total = [sum(e["titre"][k] for e in evo["equipes"]) for k in range(len(evo["journees"]))]
    np.testing.assert_allclose(total, 1, atol=1e-9)    # un seul champion par saison simulée


def test_periodes_des_modeles_du_journal():
    from pipeline import predictions
    j = [{"modele": "ensemble", "horodatage": "2026-11-24T21:00:00+00:00"},
         {"modele": "ensemble", "horodatage": "2026-11-30T21:00:00+00:00"},
         {"modele": "dixon_coles", "horodatage": "2026-12-01T21:00:00+00:00"}]
    assert predictions.periodes_modeles(j) == [{"modele": "ensemble", "depuis": "2026-11-24T21:00:00+00:00"},
                                               {"modele": "dixon_coles", "depuis": "2026-12-01T21:00:00+00:00"}]


def test_occasions_finition_et_buts_evites():
    from pipeline import occasions
    from pipeline.classement import vue_equipes
    from pipeline.modeles.indice_occasions import ModeleIO
    m = faire_saison(["a", "b", "c", "d"], saison="2024-25", graine=5)
    m[["tirs_dom", "cadres_dom", "tirs_ext", "cadres_ext"]] = [10, 4, 6, 2]
    mod = ModeleIO(coef_cadre=0.3, coef_non_cadre=0.02, saisons_apprentissage=[])
    o = occasions.construire(vue_equipes(m), mod)
    io_dom, io_ext = 0.3 * 4 + 0.02 * 6, 0.3 * 2 + 0.02 * 4
    for e in o["equipes"]:
        assert e["io_pour"] == pytest.approx(io_dom * e["matchs"] / 2 + io_ext * e["matchs"] / 2)
        assert e["finition"] == pytest.approx(e["bp"] - e["io_pour"])
        assert e["buts_evites"] == pytest.approx(e["io_contre"] - e["bc"])
    # Une « victoire heureuse » est une victoire avec moins d'occasions que l'adversaire
    assert all(x["resultat"] == "V" and x["io_pour"] < x["io_contre"] for x in o["victoires_heureuses"])
    assert sum(e["matchs"] for e in o["equipes"]) == 2 * o["championnat"]["matchs"]
    # Sans modèle d'occasions (saisons sans tirs), pas de fichier
    assert occasions.construire(vue_equipes(m), None) is None


def test_buts_attendus_retrouves_depuis_des_probabilites():
    p = dc.probas_1n2(dc.matrice_scores(1.7, 1.47, -0.02))
    ld, le = dc.lambdas_depuis_probas(p, -0.02)
    assert ld == pytest.approx(1.7, abs=0.01) and le == pytest.approx(1.47, abs=0.01)
    # Des probabilités de cotes (favori net à l'extérieur) : la grille recalculée les redonne
    cotes = np.array([0.2, 0.25, 0.55])
    ld, le = dc.lambdas_depuis_probas(cotes, 0.0)
    np.testing.assert_allclose(dc.probas_1n2(dc.matrice_scores(ld, le, 0.0)), cotes, atol=0.01)
    assert le > ld


def test_simulation_utilise_les_buts_attendus_imposes():
    eq = ["a", "b", "c", "d"]
    m = faire_saison(eq, a_venir=6)
    restants = m[m["statut"] == "a_venir"]
    # Tous les matchs restants : l'équipe « d » écrase son adversaire, quel que soit le modèle
    imposes = {r.match_id: ((6.0, 0.05) if r.dom == "d" else (0.05, 6.0)) for r in restants.itertuples()
               if "d" in (r.dom, r.ext)}
    sans = {e["equipe"]: e for e in simuler(m, _modele(eq), FMT, n_sims=2000)["equipes"]}
    avec = {e["equipe"]: e for e in simuler(m, _modele(eq), FMT, n_sims=2000, lambdas_imposes=imposes)["equipes"]}
    assert avec["d"]["points_attendus"] > sans["d"]["points_attendus"] + 1


def test_journal_garde_la_prevision_du_modele_quand_les_cotes_sont_affichees(tmp_path):
    t = datetime(2026, 12, 10, 8, tzinfo=timezone.utc)
    prev = [{"match_id": "m1", "date": "2026-12-12", "modele": "dixon_coles", "p": [0.6, 0.25, 0.15],
             "p_modele": [0.5, 0.3, 0.2], "source": "cotes", "scores": []}]
    assert predictions.enregistrer("t", prev, t, racine=tmp_path) == 1
    journal = predictions.lire("t", racine=tmp_path)
    assert journal[0]["p"] == [0.6, 0.25, 0.15] and journal[0]["p_modele"] == [0.5, 0.3, 0.2]
    matchs = pd.DataFrame([{"match_id": "m1", "statut": "joue", "buts_dom": 2, "buts_ext": 0,
                            "cote_dom": 1.6, "cote_nul": 4.0, "cote_ext": 6.0}])
    ev = predictions.evaluer(journal, matchs)
    assert ev["liste"][0]["p"] == [0.5, 0.3, 0.2]  # c'est notre modèle qui est évalué
