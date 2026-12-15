from dataclasses import replace
from datetime import date

from pipeline import photos
from pipeline.config import charger_competitions


def _entite(qid, naissance=None, footballeur=True, image=None):
    claims = {}
    if naissance:
        claims["P569"] = [{"mainsnak": {"datavalue": {"value": {"time": f"+{naissance}T00:00:00Z"}}}}]
    if footballeur:
        claims["P106"] = [{"mainsnak": {"datavalue": {"value": {"id": photos.FOOTBALLEUR}}}}]
    if image:
        claims["P18"] = [{"mainsnak": {"datavalue": {"value": image}}}]
    return {"id": qid, "claims": claims}


def test_choisir_date_a_moitie_concordante_pour_un_footballeur_unique():
    # Même année (Archer : 21/07 contre 09/12/2001), même jour et mois (Baldé : 1995 contre 1997)
    assert photos.choisir([_entite("Q1", "2001-12-09")], "2001-07-21")["id"] == "Q1"
    assert photos.choisir([_entite("Q1", "1997-11-06")], "1995-11-06")["id"] == "Q1"
    # Rien en commun : refusé ; deux footballeurs : refusé
    assert photos.choisir([_entite("Q1", "1990-03-02")], "1995-11-06") is None
    assert photos.choisir([_entite("Q1", "1995-01-01"), _entite("Q2", "1995-02-02")], "1995-11-06") is None


def test_choisir_par_date_de_naissance():
    homonymes = [_entite("Q1", "1990-01-01"), _entite("Q2", "2000-04-18"), _entite("Q3", "2000-04-18", footballeur=False)]
    assert photos.choisir(homonymes, "2000-04-18")["id"] == "Q2"
    assert photos.choisir(homonymes, "1985-05-05") is None
    # Sans date : seulement si un seul footballeur
    assert photos.choisir(homonymes, None) is None
    assert photos.choisir([_entite("Q9"), _entite("Q8", footballeur=False)], None)["id"] == "Q9"
    # Fiche Wikidata sans date : acceptée seulement si c'est le seul footballeur trouvé
    assert photos.choisir([_entite("Q7"), _entite("Q6", footballeur=False)], "2000-04-18")["id"] == "Q7"
    assert photos.choisir([_entite("Q7"), _entite("Q5", "1990-01-01")], "2000-04-18") is None


def test_taille_standard_jamais_l_original():
    assert photos.taille_standard(3000) == 960
    assert photos.taille_standard(800) == 500   # photo étroite : taille standard juste en dessous
    assert photos.taille_standard(960) == 500
    assert photos.taille_standard(100) is None  # trop petite pour une vignette standard


def test_texte_auteur_commons():
    assert photos._texte('<a href="//commons.wikimedia.org/wiki/User:X">Jean&nbsp;Dupont</a>') == "Jean Dupont"
    assert photos._texte(None) is None


def _jpeg(l=300, h=500):
    from io import BytesIO
    from PIL import Image
    b = BytesIO()
    Image.new("RGB", (l, h), (200, 30, 30)).save(b, "JPEG")
    return b.getvalue()


def test_cadre_tete_carre_autour_du_visage_et_dans_l_image():
    # Visage de 100 px au milieu d'une photo en pied : carré de 200 px autour de la tête
    assert photos.cadre_tete(960, 1440, (430, 300, 100, 100)) == (380, 245, 580, 445)
    # Visage collé au bord haut-gauche : le carré est décalé pour rester dans l'image
    assert photos.cadre_tete(960, 1440, (0, 0, 100, 100)) == (0, 0, 200, 200)
    # Gros plan : le carré ne dépasse jamais l'image
    l, h, d, b = photos.cadre_tete(400, 300, (50, 20, 300, 300))
    assert d - l == b - h == 300 and l >= 0 and d <= 400


def test_pas_de_visage_pas_de_vignette():
    assert photos.vignette_tete(_jpeg(600, 900)) is None  # image unie : aucun visage


class _Rep:
    def __init__(self, contenu=None, type_="image/jpeg"):
        self.content, self.headers = contenu or _jpeg(), {"Content-Type": type_}

    def raise_for_status(self):
        pass


def _faux_get(appels):
    def get(url, **p):
        appels.append(p.get("action"))
        if p["action"] == "wbsearchentities":
            return {"search": [{"id": "Q1"}, {"id": "Q2"}]} if p["search"] == "Joueur A" else {"search": []}
        if p["action"] == "wbgetentities":
            return {"entities": {"Q1": _entite("Q1", "1999-01-01"),
                                 "Q2": _entite("Q2", "2000-04-18", image="Joueur A.jpg")}}
        return {"query": {"pages": {"1": {"title": "File:Joueur A.jpg", "imageinfo": [{
            "thumburl": "https://upload.wikimedia.org/thumb/x.jpg/960px-x.jpg", "url": "https://upload.wikimedia.org/x.jpg", "width": 3000, "descriptionurl": "https://commons.wikimedia.org/wiki/File:Joueur_A.jpg",
            "extmetadata": {"Artist": {"value": "<b>Auteur</b>"}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]}}}}
    return get


def test_mettre_a_jour_cache_vignettes_et_table(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "vignette_tete", lambda contenu, detecter=None: b"vignette")
    comp = charger_competitions()["fr-ligue1"]
    joueurs = [{"id": 7, "nom": "Joueur A", "naissance": "2000-04-18"}, {"id": None, "nom": "Inconnu"}]
    appels = []
    table, alertes = photos.mettre_a_jour(comp, joueurs, racine=tmp_path / "donnees", public=tmp_path / "public",
                                          get=_faux_get(appels), telecharger=lambda url: _Rep(), dormir=lambda s: None,
                                          aujourd_hui=date(2026, 12, 8))
    assert alertes == []
    assert table == {"7": {"src": "/photos/fr-ligue1/7.jpg", "auteur": "Auteur", "licence": "CC BY-SA 4.0",
                           "licence_url": None, "page": "https://commons.wikimedia.org/wiki/File:Joueur_A.jpg"}}
    assert (tmp_path / "public" / "fr-ligue1" / "7.jpg").exists()
    # Second passage : tout est en cache, aucune requête
    appels.clear()
    table2, _ = photos.mettre_a_jour(comp, joueurs, racine=tmp_path / "donnees", public=tmp_path / "public",
                                     get=_faux_get(appels), telecharger=lambda url: _Rep(), dormir=lambda s: None,
                                     aujourd_hui=date(2026, 12, 9))
    assert appels == [] and table2 == table
    # Après 30 jours, le joueur sans photo est recherché à nouveau
    photos.mettre_a_jour(comp, joueurs, racine=tmp_path / "donnees", public=tmp_path / "public",
                         get=_faux_get(appels), telecharger=lambda url: _Rep(), dormir=lambda s: None,
                         aujourd_hui=date(2027, 1, 20))
    assert appels == ["wbsearchentities"]


def test_interrupteur_coupe_retire_les_photos(tmp_path):
    comp = replace(charger_competitions()["fr-ligue1"], photos=False)
    (tmp_path / "public" / "fr-ligue1").mkdir(parents=True)
    table, _ = photos.mettre_a_jour(comp, [], racine=tmp_path, public=tmp_path / "public")
    assert table is None and not (tmp_path / "public" / "fr-ligue1").exists()


def test_sans_visage_pas_de_photo_publiee(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "vignette_tete", lambda contenu, detecter=None: None)
    comp = charger_competitions()["fr-ligue1"]
    table, _ = photos.mettre_a_jour(comp, [{"id": 7, "nom": "Joueur A", "naissance": "2000-04-18"}],
                                    racine=tmp_path / "donnees", public=tmp_path / "public", get=_faux_get([]),
                                    telecharger=lambda url: _Rep(), dormir=lambda s: None, aujourd_hui=date(2026, 12, 8))
    assert table == {}
    import json
    entree = json.loads((tmp_path / "donnees/brut/fr-ligue1/wikidata/photos.json").read_text(encoding="utf-8"))["7"]
    assert entree["sans_visage"] is True and entree["recadrage"] == photos.RECADRAGE


def test_fichier_d_exclusions_lisible():
    assert "98299" in photos.exclusions("fr-ligue1")


def test_detection_de_secours_publiee_seulement_si_validee(tmp_path, monkeypatch):
    # Aucun visage par la détection normale, un visage par celle de secours
    monkeypatch.setattr(photos, "vignette_tete", lambda contenu, detecter=None: b"tete" if detecter else None)
    comp = charger_competitions()["fr-ligue1"]
    args = dict(racine=tmp_path / "donnees", public=tmp_path / "public", get=_faux_get([]),
                telecharger=lambda url: _Rep(), dormir=lambda s: None, aujourd_hui=date(2026, 12, 8))
    monkeypatch.setattr(photos, "validees_secours", lambda cid: set())
    table, _ = photos.mettre_a_jour(comp, [{"id": 7, "nom": "Joueur A", "naissance": "2000-04-18"}], **args)
    assert table == {}  # trouvée en secours mais pas encore vérifiée : pas publiée
    import json
    entree = json.loads((tmp_path / "donnees/brut/fr-ligue1/wikidata/photos.json").read_text(encoding="utf-8"))["7"]
    assert entree["par_secours"] is True and entree["sans_visage"] is False and entree["secours"] == photos.SECOURS
    monkeypatch.setattr(photos, "validees_secours", lambda cid: {"7"})
    table, _ = photos.mettre_a_jour(comp, [{"id": 7, "nom": "Joueur A", "naissance": "2000-04-18"}], **args)
    assert list(table) == ["7"]


def test_ancienne_photo_sans_visage_retentee_avec_le_secours(tmp_path, monkeypatch):
    import json
    cache = tmp_path / "donnees/brut/fr-ligue1/wikidata/photos.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"7": {"qid": "Q2", "fichier": "Joueur A.jpg", "nom": "Joueur A", "verifie": "2026-12-08",
                                       "recadrage": photos.RECADRAGE, "sans_visage": True}}), encoding="utf-8")
    vus = []
    monkeypatch.setattr(photos, "vignette_tete", lambda contenu, detecter=None: vus.append(detecter) or None)
    comp = charger_competitions()["fr-ligue1"]
    photos.mettre_a_jour(comp, [], racine=tmp_path / "donnees", public=tmp_path / "public", get=_faux_get([]),
                         telecharger=lambda url: _Rep(), dormir=lambda s: None, aujourd_hui=date(2026, 12, 8))
    assert vus and vus[-1] is photos._visages_secours
    assert json.loads(cache.read_text(encoding="utf-8"))["7"]["secours"] == photos.SECOURS


def test_detection_de_secours_sur_image_unie():
    import numpy as np
    assert photos._visages_secours(np.full((300, 200), 128, dtype=np.uint8), 200) == []


def test_a_valider_liste_les_vignettes_de_secours_en_attente(tmp_path, monkeypatch):
    rep = tmp_path
    for k in ("1", "2", "3", "4"):
        (rep / photos._fichier_local(k)).write_bytes(b"x")
    cache = {"1": {"nom": "Bruno", "par_secours": True, "page": "p1"},
             "2": {"nom": "Alice", "par_secours": True},
             "3": {"nom": "Validé", "par_secours": True},
             "4": {"nom": "Normal", "par_secours": False}}
    monkeypatch.setattr(photos, "validees_secours", lambda cid: {"3"})
    monkeypatch.setattr(photos, "exclusions", lambda cid: set())
    assert [x["nom"] for x in photos.a_valider(cache, "fr-ligue1", rep)] == ["Alice", "Bruno"]
