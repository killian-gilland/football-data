import pandas as pd

from pipeline import archives, stockage
from pipeline.config import charger_competitions


def _match(date, dom, ext, mid):
    return {"match_id": mid, "date": pd.Timestamp(date), "dom": dom, "ext": ext}


def test_journees_reconstituees_avec_un_match_reporte():
    # 4 équipes ; le match A-B de la 1re journée est reporté et joué après la 2e journée.
    cur = pd.DataFrame([
        _match("2024-08-10", "c", "d", "m1"),
        _match("2024-08-17", "a", "c", "m2"), _match("2024-08-17", "b", "d", "m3"),
        _match("2024-08-21", "a", "b", "m4"),  # match en retard
        _match("2024-08-24", "a", "d", "m5"), _match("2024-08-24", "b", "c", "m6"),
    ])
    j = archives.reconstituer_journees(cur)
    # b-d : 1er match de b, 2e de d -> J2 ; le match en retard a-b est rattaché à la J2 (2e match des deux)
    assert list(j) == [1, 2, 2, 2, 3, 3]
    # Chaque équipe a joué au plus N matchs après la journée N : le classement par journée reste cohérent
    for n in (1, 2, 3):
        joues = cur[j <= n]
        nb = pd.concat([joues["dom"], joues["ext"]]).value_counts()
        assert (nb <= n).all()


def test_zones_deduites_des_clubs_descendus():
    m = stockage.charger_matchs("fr-ligue1")
    # 2024-25 : Montpellier, Saint-Étienne et Reims (battu en barrage) ne sont pas en 2025-26
    assert archives.zones_deduites(m, "2024-25") == [{"code": "relegation", "nom": "Relégation", "positions": [16, 17, 18]}]
    # Saison en cours : pas encore de saison suivante, rien à déduire
    assert archives.zones_deduites(m, "2026-27") == []


def test_preparer_ne_garde_que_le_passe():
    comp = charger_competitions()["fr-ligue1"]
    m = stockage.charger_matchs("fr-ligue1")
    comp_s, ms, reconstituees = archives.preparer(comp, m, "2010-11")
    assert comp_s.saison_courante == "2010-11" and ms["saison"].max() == "2010-11"
    assert reconstituees and ms.loc[ms["saison"] == "2010-11", "journee"].notna().all()
    assert comp.saison_courante != "2010-11"  # la compétition d'origine n'est pas modifiée
    assert "2010-11" not in comp.formats.get("saisons", {}) or not comp.formats["saisons"]["2010-11"].get("zones")


def test_cache_reutilise_si_rien_ne_change(tmp_path, monkeypatch):
    comp = charger_competitions()["fr-ligue1"]
    m = stockage.charger_matchs("fr-ligue1")
    appels = []
    monkeypatch.setattr(archives, "_construire_saison",
                        lambda args: (appels.append(args[2]) or (args[2], {"meta.json": {"saison": args[2]}})))
    partage = {"principal": "dixon_coles", "sigma": 0.0, "modele_io": None}
    f1, b1 = archives.construire_toutes(comp, m, {}, partage, racine=tmp_path, processus=1, saisons=["2001-02", "2002-03"])
    assert appels == ["2001-02", "2002-03"] and b1["en_cache"] == 0
    assert f1["saisons/2001-02/meta.json"] == {"saison": "2001-02"}
    appels.clear()
    _, b2 = archives.construire_toutes(comp, m, {}, partage, racine=tmp_path, processus=1, saisons=["2001-02", "2002-03"])
    assert appels == [] and b2["en_cache"] == 2
    # Un paramètre partagé qui change invalide le cache
    _, b3 = archives.construire_toutes(comp, m, {}, {**partage, "sigma": 0.1}, racine=tmp_path, processus=1, saisons=["2001-02"])
    assert appels == ["2001-02"] and b3["en_cache"] == 0
