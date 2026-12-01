import numpy as np
import pandas as pd
import pytest

from pipeline.modeles import dixon_coles as dc
from pipeline.modeles import metriques as mt
from tests.conftest import faire_saison


def test_rps_valeurs_connues():
    y = np.array([0])
    assert mt.rps(np.array([[1.0, 0, 0]]), y)[0] == 0
    # Tout sur l'extérieur alors que le domicile gagne : pire cas = 1
    assert mt.rps(np.array([[0, 0, 1.0]]), y)[0] == pytest.approx(1.0)
    # RPS punit moins une erreur « proche » (nul) qu'une erreur lointaine
    assert mt.rps(np.array([[0, 1.0, 0]]), y)[0] < mt.rps(np.array([[0, 0, 1.0]]), y)[0]


def test_log_loss_et_brier():
    p = np.array([[0.5, 0.3, 0.2]])
    assert mt.log_loss(p, np.array([0]))[0] == pytest.approx(-np.log(0.5))
    assert mt.brier(p, np.array([0]))[0] == pytest.approx(0.25 + 0.09 + 0.04)


def test_probas_cotes_retirent_la_marge():
    p = mt.probas_cotes([2.0], [3.0], [4.0])
    assert p.sum() == pytest.approx(1.0)
    assert p[0, 0] > p[0, 1] > p[0, 2]


def test_matrice_scores_normalisee_et_rho():
    m = dc.matrice_scores(1.4, 1.1, -0.1)
    assert m.sum() == pytest.approx(1.0)
    m0 = dc.matrice_scores(1.4, 1.1, 0.0)
    assert m[0, 0] > m0[0, 0]  # rho négatif : plus de 0-0


def _ligue_simulee(forces, saisons=3, graine=1):
    rng = np.random.default_rng(graine)
    blocs = []
    for k in range(saisons):
        s = f"{2020 + k}-{str(2021 + k)[2:]}"
        m = faire_saison(list(forces), saison=s, graine=graine + k)
        for i, r in m.iterrows():
            m.at[i, "buts_dom"] = rng.poisson(np.exp(0.1 + 0.25 + forces[r["dom"]][0] + forces[r["ext"]][1]))
            m.at[i, "buts_ext"] = rng.poisson(np.exp(0.1 + forces[r["ext"]][0] + forces[r["dom"]][1]))
        blocs.append(m)
    return pd.concat(blocs, ignore_index=True)


def test_dixon_coles_retrouve_l_ordre_des_forces_et_l_avantage_domicile():
    forces = {"fort": (0.5, -0.4), "moyen": (0.0, 0.0), "faible": (-0.5, 0.4), "moyen2": (0.05, 0.05)}
    m = _ligue_simulee(forces, saisons=3)
    mod = dc.ajuster(m, pd.Timestamp("2024-01-01"), list(forces), params=dc.ParamsDC(ridge=0.5))
    a = dict(zip(mod.equipes, mod.attaque))
    assert a["fort"] > a["moyen"] > a["faible"]
    assert 0.05 < mod.gamma < 0.5
    p = mod.predire_1n2(["fort"], ["faible"])[0]
    assert p[0] > 0.6 and p.sum() == pytest.approx(1.0)


def test_dixon_coles_sans_fuite_du_futur():
    """Modifier les matchs postérieurs à la date de référence ne doit rien changer."""
    forces = {"a": (0.3, -0.2), "b": (0.0, 0.0), "c": (-0.3, 0.2)}
    m = _ligue_simulee(forces, saisons=2)
    date_ref = pd.Timestamp("2021-10-01")
    m1 = dc.ajuster(m, date_ref, list(forces))
    m_alt = m.copy()
    futur = m_alt["date"] >= date_ref
    m_alt.loc[futur, "buts_dom"] = 9
    m2 = dc.ajuster(m_alt, date_ref, list(forces))
    np.testing.assert_allclose(m1.attaque, m2.attaque)
    assert m1.rho == m2.rho


def test_note_de_force_ecart_de_buts_contre_une_equipe_moyenne():
    m = dc.ModeleDC(equipes=["fort", "moyen", "faible"], attaque=np.array([0.4, 0.0, -0.3]),
                    defense=np.array([-0.3, 0.0, 0.2]), mu=0.2, gamma=0.25)
    f = m.forces("fort")
    neutre = 0.2 + 0.25 / 2
    assert f["buts_pour"] == pytest.approx(np.exp(neutre + 0.4))
    assert f["buts_contre"] == pytest.approx(np.exp(neutre - 0.3))
    assert f["note"] == pytest.approx(f["buts_pour"] - f["buts_contre"])
    assert m.note("moyen") == pytest.approx(0.0)  # équipe moyenne contre équipe moyenne, terrain neutre
    assert m.note("fort") > m.note("moyen") > m.note("faible")
    # Recevoir aide, se déplacer pénalise ; le terrain neutre est entre les deux
    assert m.note("faible", "domicile") > m.note("faible") > m.note("faible", "exterieur")


def test_note_coherente_avec_les_buts_attendus_d_un_match():
    m = dc.ModeleDC(equipes=["a", "b"], attaque=np.array([0.1, -0.2]), defense=np.array([0.05, 0.1]),
                    mu=0.15, gamma=0.3)
    # Contre une équipe moyenne, les buts attendus sont ceux de lambdas() avec un adversaire à attaque/défense nulles
    moy = dc.ModeleDC(equipes=["a", "moy"], attaque=np.array([0.1, 0.0]), defense=np.array([0.05, 0.0]),
                      mu=0.15, gamma=0.3)
    ld, le = moy.lambdas(["a"], ["moy"])
    assert m.note("a", "domicile") == pytest.approx(float(ld[0] - le[0]))
