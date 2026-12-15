"""Photos des joueurs, recadrées sur la tête (interrupteur `photos` dans config/competitions.yaml).

Source : Wikimedia Commons (licences libres : CC0, CC BY, CC BY-SA), reliée aux joueurs par Wikidata (propriété
P18 « image »). Les photos officielles (LFP, clubs, agences) ne sont pas réutilisables.

Trois étapes à chaque passage :
1. Recherche : chaque joueur pas encore connu est cherché sur Wikidata par son nom ; parmi les candidats, on ne
   retient que celui dont la date de naissance (P569) est celle donnée par football-data.org (sans date connue :
   un candidat unique décrit comme footballeur). Un joueur sans photo est recherché à nouveau après
   JOURS_AVANT_RECHERCHE jours.
2. Téléchargement : la photo est prise en grand (LARGEUR px), le visage est détecté (OpenCV) et la vignette est
   un carré de COTE px autour de la tête. Pas de visage détecté : pas de photo (le site affiche les initiales),
   jamais une photo en pied.
3. Publication : les vignettes sont copiées dans site/public/photos/<cid>/ (servies par le site lui-même, aucun
   visiteur ne se connecte à Wikimedia) et la table photos.json est renvoyée au pipeline.

Cache versionné (la CI ne refait que ce qui manque) : donnees/brut/<cid>/wikidata/photos.json (correspondance,
auteur, licence) et donnees/photos/<cid>/ (vignettes). Changer RECADRAGE fait refaire toutes les vignettes.
Le site lit photos.json ({clé joueur: {src, auteur, licence, licence_url, page}}) ; clé = identifiant
football-data.org, ou « nom:<nom> » pour un passeur sans identifiant. Source annexe, jamais bloquante.
Interrupteur sur false : vignettes retirées du site, plus de photos.json.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import time
import unicodedata
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageOps

from .config import DOSSIER_CONFIG, DOSSIER_DONNEES, RACINE, Competition, _lire_yaml

WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
ENTETES = {"User-Agent": "ligue1-data/1.0 (site de statistiques open data ; photos libres des joueurs)"}
FOOTBALLEUR = "Q937857"      # occupation « joueur de football » (P106)
LARGEUR = 960                # photo demandée à Commons : assez grande pour trouver le visage sur une photo en pied
TAILLES_STANDARD = (120, 250, 330, 500, 960)  # vignettes standard de Wikimedia (https://w.wiki/GHai)
COTE = 128                   # vignette : carré de 128 px (affichée au plus en 64 px, x2 haute densité)
MARGE = 2.0                  # côté du carré = MARGE x largeur du visage (tête, cheveux, haut du cou)
RECADRAGE = "tete-3"         # version du recadrage : la changer refait toutes les vignettes
SECOURS = "secours-1"        # version de la détection de secours : la changer la retente sur les photos sans visage
MAX_RECHERCHES = 300         # joueurs cherchés par passage (le reste au passage suivant)
JOURS_AVANT_RECHERCHE = 30   # un joueur sans photo est recherché à nouveau après ce délai
PAUSE = 1.0                  # entre deux appels : Wikimedia limite les clients trop pressés (erreur 429)
ERREURS_MAX = 5              # erreurs d'affilée avant d'abandonner le passage
DOSSIER_PUBLIC = RACINE / "site" / "public" / "photos"


def cle(j: dict) -> str:
    return str(j["id"]) if j.get("id") is not None else f"nom:{j['nom']}"


def _fichier_local(k: str) -> str:
    """Nom de fichier sûr pour une clé de joueur."""
    s = unicodedata.normalize("NFKD", k).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") + ".jpg"


def _get(url: str, dormir=time.sleep, **params) -> dict:
    """Appel d'API Wikimedia, avec nouvel essai sur coupure réseau et sur refus temporaire (429)."""
    params["format"] = "json"
    for essai in range(4):
        try:
            r = requests.get(url, params=params, headers=ENTETES, timeout=30)
        except requests.ConnectionError:
            if essai == 3:
                raise
            dormir(5 * (essai + 1))
            continue
        if r.status_code == 429:
            dormir(15 * (essai + 1))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Wikimedia refuse les requêtes (429)")


# ---------- Wikidata : quel élément est le joueur ----------

def _date_naissance(entite: dict) -> str | None:
    for c in entite.get("claims", {}).get("P569", []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("time")
        if v:
            return v.lstrip("+")[:10]
    return None


def _est_footballeur(entite: dict) -> bool:
    return any(c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id") == FOOTBALLEUR
               for c in entite.get("claims", {}).get("P106", []))


def choisir(candidats: list[dict], naissance: str | None) -> dict | None:
    """Entité Wikidata du joueur parmi les candidats (entités complètes), ou None si incertain.

    Avec une date de naissance connue : le seul footballeur né ce jour-là ; à défaut, le seul footballeur trouvé
    s'il n'a pas de date sur Wikidata (fiche incomplète) ou si sa date concorde à moitié (même année, ou même jour
    et même mois). Sans date connue : le seul footballeur trouvé."""
    foot = [e for e in candidats if _est_footballeur(e)]
    if naissance:
        memes = [e for e in foot if _date_naissance(e) == naissance[:10]]
        if memes:
            return memes[0] if len(memes) == 1 else None
        if len(foot) != 1:
            return None
        d = _date_naissance(foot[0])
        # Seul footballeur trouvé, date à moitié concordante : les deux sources se trompent parfois d'un chiffre
        # (football-data.org : Archer 21/07/2001 contre 09/12/2001 ; Wikidata : année seule pour Doumbia, 1997 au
        # lieu de 1995 pour Baldé). Même année, ou même jour et même mois : on l'accepte.
        if d is None or d[:4] == naissance[:4] or d[5:10] == naissance[5:10]:
            return foot[0]
        return None
    return foot[0] if len(foot) == 1 else None


def chercher(j: dict, get=_get) -> dict:
    """Entrée de cache pour un joueur : {qid, fichier} ou {absent: True}."""
    res = get(WIKIDATA, action="wbsearchentities", search=j["nom"], language="fr", uselang="fr",
              type="item", limit=7).get("search", [])
    ids = [r["id"] for r in res]
    if not ids:
        return {"absent": True}
    entites = get(WIKIDATA, action="wbgetentities", ids="|".join(ids), props="claims").get("entities", {})
    e = choisir([entites[i] for i in ids if i in entites], j.get("naissance"))
    if e is None:
        return {"absent": True}
    p18 = e.get("claims", {}).get("P18")
    if not p18:
        return {"qid": e["id"], "absent": True}
    return {"qid": e["id"], "fichier": p18[0]["mainsnak"]["datavalue"]["value"]}


# ---------- Commons : adresse de la photo et crédits ----------

def _texte(valeur: str | None) -> str | None:
    """Champ HTML de Commons (auteur) -> texte simple."""
    if not valeur:
        return None
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", valeur)).split()) or None


def taille_standard(largeur_originale: int | None) -> int | None:
    """Largeur de vignette à demander : LARGEUR, ou la plus grande taille standard plus petite que l'original
    (Wikimedia refuse les demandes trop nombreuses d'originaux ou de tailles non standard)."""
    if not largeur_originale or largeur_originale > LARGEUR:
        return LARGEUR
    plus_petites = [t for t in TAILLES_STANDARD if t < largeur_originale]
    return max(plus_petites) if plus_petites else None


def infos_commons(fichiers: list[str], get=_get) -> dict[str, dict]:
    """{fichier: {url, auteur, licence, licence_url, page}} pour au plus 50 fichiers. L'adresse est toujours une
    vignette de taille standard (jamais l'original)."""
    def requete(titres: list[str], largeur: int) -> dict:
        return get(COMMONS, action="query", titles="|".join("File:" + f for f in titres), prop="imageinfo",
                   iiprop="url|size|extmetadata", iiurlwidth=largeur,
                   iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl")

    def lire(res: dict) -> dict[str, dict]:
        normalises = {n["to"]: n["from"] for n in res.get("query", {}).get("normalized", [])}
        return {normalises.get(p["title"], p["title"]).removeprefix("File:"): (p.get("imageinfo") or [{}])[0]
                for p in res.get("query", {}).get("pages", {}).values()}

    brut = lire(requete(fichiers, LARGEUR))
    # Photos plus étroites que LARGEUR : Commons renvoie l'original ; on redemande une taille standard
    par_taille: dict[int, list[str]] = {}
    for f, ii in brut.items():
        if ii.get("width") and ii["width"] <= LARGEUR:
            t = taille_standard(ii["width"])
            if t:
                par_taille.setdefault(t, []).append(f)
            else:
                brut[f] = {}
    for t, titres in par_taille.items():
        for f, ii in lire(requete(titres, t)).items():
            brut[f] = ii
    infos = {}
    for f, ii in brut.items():
        if not ii.get("thumburl") or ii.get("thumburl") == ii.get("url"):
            continue
        em = ii.get("extmetadata", {})
        infos[f] = {"url": ii["thumburl"], "page": ii.get("descriptionurl"),
                    "auteur": _texte(em.get("Artist", {}).get("value")),
                    "licence": em.get("LicenseShortName", {}).get("value"),
                    "licence_url": em.get("LicenseUrl", {}).get("value")}
    return infos


# ---------- Image : vignette centrée sur la tête ----------

_detecteurs = None


def _visages(gris: np.ndarray, largeur: int) -> list:
    """Visages détectés (x, y, l, h) : de face, ou de profil s'il n'y en a aucun de face. Un visage n'est retenu
    que si l'on y trouve au moins un œil (avec ou sans lunettes) dans ses 70 % du haut : élimine les faux visages
    (texte, écussons, logos de maillot, mains). Réglage vérifié sur 50 photos réelles : 39 têtes gardées sur 39,
    5 faux visages écartés sur 5."""
    global _detecteurs
    import cv2
    if _detecteurs is None:
        _detecteurs = {n: cv2.CascadeClassifier(cv2.data.haarcascades + f) for n, f in (
            ("face", "haarcascade_frontalface_default.xml"), ("profil", "haarcascade_profileface.xml"),
            ("oeil", "haarcascade_eye.xml"), ("oeil_lunettes", "haarcascade_eye_tree_eyeglasses.xml"))}
    trouves = []
    for n in ("face", "profil"):
        trouves = _detecteurs[n].detectMultiScale(gris, scaleFactor=1.1, minNeighbors=6,
                                                   minSize=(max(24, largeur // 30),) * 2)
        if len(trouves):
            break

    def un_oeil(x, y, l, h) -> bool:
        haut = gris[y:y + int(h * 0.7), x:x + l]
        return any(len(_detecteurs[o].detectMultiScale(haut, scaleFactor=1.05, minNeighbors=1,
                                                        minSize=(max(6, l // 18),) * 2))
                   for o in ("oeil", "oeil_lunettes"))

    return [b for b in (tuple(int(v) for v in t) for t in trouves) if un_oeil(*b)]


def _visages_secours(gris: np.ndarray, largeur: int) -> list:
    """Détection de secours, quand _visages ne trouve rien : contraste égalisé (CLAHE, aide sur les photos sombres
    et les peaux foncées), détecteur « alt2 », profil des deux côtés, puis détecteur par défaut avec deux yeux.
    Essai sur 130 photos sans visage détecté : 40 têtes justes et 4 erreurs (maillot, short, enfant au premier
    plan). Moins sûre que _visages : ses vignettes ne sont publiées qu'après vérification à l'œil
    (config/corrections/photos_secours.yaml)."""
    import cv2
    _visages(gris[:1, :1], 1)  # charge les détecteurs communs
    if "alt2" not in _detecteurs:
        _detecteurs["alt2"] = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml")
    g = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gris)
    mini = (max(24, largeur // 40),) * 2

    def yeux(x, y, l, h) -> int:
        haut = g[y:y + int(h * 0.7), x:x + l]
        return max(len(_detecteurs[o].detectMultiScale(haut, scaleFactor=1.05, minNeighbors=1,
                                                       minSize=(max(6, l // 18),) * 2))
                   for o in ("oeil", "oeil_lunettes"))

    for n, miroir, yeux_min in (("alt2", False, 1), ("profil", False, 1), ("profil", True, 1), ("face", False, 2)):
        img = cv2.flip(g, 1) if miroir else g
        boites = []
        for x, y, l, h in _detecteurs[n].detectMultiScale(img, scaleFactor=1.08, minNeighbors=5, minSize=mini):
            x, y, l, h = int(x), int(y), int(l), int(h)
            if miroir:
                x = img.shape[1] - x - l
            if yeux(x, y, l, h) >= yeux_min:
                boites.append((x, y, l, h))
        if boites:
            return boites
    return []


def cadre_tete(largeur: int, hauteur: int, visage: tuple) -> tuple[int, int, int, int]:
    """Carré autour du visage (x, y, l, h), décalé pour rester dans l'image."""
    x, y, l, h = visage
    cote = min(l * MARGE, largeur, hauteur)
    cx, cy = x + l / 2, y + h * 0.45  # un peu au-dessus du centre du visage : les cheveux plutôt que le torse
    gauche = min(max(0.0, cx - cote / 2), largeur - cote)
    haut = min(max(0.0, cy - cote / 2), hauteur - cote)
    return round(gauche), round(haut), round(gauche + cote), round(haut + cote)


def vignette_tete(contenu: bytes, detecter=None) -> bytes | None:
    """Vignette JPEG carrée de la tête (le plus grand visage), ou None si aucun visage n'est trouvé."""
    im = ImageOps.exif_transpose(Image.open(BytesIO(contenu))).convert("RGB")
    visages = (detecter or _visages)(np.array(im.convert("L")), im.width)
    if not visages:
        return None
    im = im.crop(cadre_tete(im.width, im.height, max(visages, key=lambda b: b[2] * b[3])))
    out = BytesIO()
    im.resize((COTE, COTE), Image.LANCZOS).save(out, "JPEG", quality=82, optimize=True, progressive=True)
    return out.getvalue()


# ---------- Les trois étapes ----------

def _rechercher(cache: dict, joueurs: list[dict], get, dormir, aujourd_hui: date, sauver) -> list[str]:
    limite = str(aujourd_hui - timedelta(days=JOURS_AVANT_RECHERCHE))
    a_chercher = [j for k, j in {cle(j): j for j in joueurs if j.get("nom")}.items()
                  if k not in cache or (cache[k].get("absent") and cache[k].get("verifie", "") < limite)]
    alertes, erreurs = [], 0
    for n, j in enumerate(a_chercher[:MAX_RECHERCHES], start=1):
        try:
            cache[cle(j)] = {**chercher(j, get), "nom": j["nom"], "verifie": str(aujourd_hui)}
            erreurs = 0
        except Exception as e:
            erreurs += 1
            if erreurs >= ERREURS_MAX:
                alertes.append(f"Photos : Wikidata injoignable ({e}), recherche reprise au prochain passage.")
                break
        if n % 25 == 0:
            sauver()  # une interruption ne fait pas tout perdre
        dormir(PAUSE)
    if len(a_chercher) > MAX_RECHERCHES:
        alertes.append(f"Photos : {len(a_chercher) - MAX_RECHERCHES} joueur(s) restent à chercher au prochain passage.")
    return alertes


def _telecharger(cache: dict, rep: Path, get, telecharger, dormir, sauver) -> list[str]:
    a_faire = [k for k, c in cache.items() if c.get("fichier") and (
        c.get("recadrage") != RECADRAGE or (c.get("sans_visage") and c.get("secours") != SECOURS))]
    alertes, erreurs = [], 0
    for i in range(0, len(a_faire), 50):
        lot = a_faire[i:i + 50]
        try:
            infos = infos_commons([cache[k]["fichier"] for k in lot], get)
        except Exception as e:
            return alertes + [f"Photos : Commons injoignable ({e}), téléchargement repris au prochain passage."]
        for k in lot:
            c = cache[k]
            info = infos.get(c["fichier"].replace("_", " ")) or infos.get(c["fichier"])
            if not info:
                continue
            try:
                r = telecharger(info["url"])
                r.raise_for_status()
                if not r.headers.get("Content-Type", "").startswith("image/"):
                    raise ValueError(f"réponse {r.headers.get('Content-Type')}")
                v = vignette_tete(r.content)
                par_secours = False
                if v is None:
                    v = vignette_tete(r.content, detecter=_visages_secours)
                    par_secours = v is not None
                erreurs = 0
            except Exception as e:
                erreurs += 1
                if erreurs >= ERREURS_MAX:
                    return alertes + [f"Photos : téléchargements refusés ({e}), repris au prochain passage."]
                dormir(PAUSE)
                continue
            (rep / _fichier_local(k)).unlink(missing_ok=True)
            if v is not None:
                rep.mkdir(parents=True, exist_ok=True)
                (rep / _fichier_local(k)).write_bytes(v)
            c.update({x: info[x] for x in ("auteur", "licence", "licence_url", "page")},
                     recadrage=RECADRAGE, secours=SECOURS, sans_visage=v is None, par_secours=par_secours)
            sauver()
            dormir(PAUSE)
    return alertes


def exclusions(cid: str, dossier: Path = DOSSIER_CONFIG) -> set[str]:
    """Joueurs dont la photo ne doit jamais s'afficher (config/corrections/photos.yaml)."""
    chemin = dossier / "corrections" / "photos.yaml"
    return set((_lire_yaml(chemin).get(cid) or {}).keys()) if chemin.exists() else set()


def validees_secours(cid: str, dossier: Path = DOSSIER_CONFIG) -> set[str]:
    """Vignettes de la détection de secours vérifiées à l'œil (config/corrections/photos_secours.yaml)."""
    chemin = dossier / "corrections" / "photos_secours.yaml"
    return set((_lire_yaml(chemin).get(cid) or {}).keys()) if chemin.exists() else set()


def a_valider(cache: dict, cid: str, rep: Path) -> list[dict]:
    """Vignettes trouvées par la détection de secours qui attendent une vérification à l'œil (ni validées ni
    exclues). Écrites dans a_valider.json : le workflow en fait une issue GitHub."""
    exclus, validees = exclusions(cid), validees_secours(cid)
    return [{"cle": k, "nom": c.get("nom"), "fichier": _fichier_local(k), "page": c.get("page")}
            for k, c in sorted(cache.items(), key=lambda x: x[1].get("nom") or "")
            if c.get("par_secours") and not c.get("sans_visage") and k not in exclus and k not in validees
            and (rep / _fichier_local(k)).exists()]


def _publier(cache: dict, rep: Path, pub: Path, cid: str) -> dict[str, dict]:
    exclus = exclusions(cid)
    validees = validees_secours(cid)
    if pub.exists():
        shutil.rmtree(pub)
    pub.mkdir(parents=True, exist_ok=True)
    photos = {}
    for k, c in cache.items():
        local = rep / _fichier_local(k)
        if (c.get("recadrage") == RECADRAGE and not c.get("sans_visage") and c.get("licence") and local.exists()
                and k not in exclus and (not c.get("par_secours") or k in validees)):
            shutil.copyfile(local, pub / local.name)
            photos[k] = {"src": f"/photos/{cid}/{local.name}", "auteur": c.get("auteur"), "licence": c["licence"],
                         "licence_url": c.get("licence_url"), "page": c.get("page")}
    return photos


def mettre_a_jour(comp: Competition, joueurs: list[dict], hors_ligne: bool = False,
                  racine: Path = DOSSIER_DONNEES, public: Path = DOSSIER_PUBLIC,
                  get=_get, telecharger=None, dormir=time.sleep, aujourd_hui: date | None = None,
                  ) -> tuple[dict[str, dict] | None, list[str]]:
    """Renvoie ({clé joueur: photo pour le site} ou None si l'interrupteur est coupé, alertes)."""
    pub = public / comp.id
    if not getattr(comp, "photos", False):
        if pub.exists():
            shutil.rmtree(pub)
        return None, []
    f_cache = racine / "brut" / comp.id / "wikidata" / "photos.json"
    rep = racine / "photos" / comp.id
    cache = json.loads(f_cache.read_text(encoding="utf-8")) if f_cache.exists() else {}

    def sauver():
        f_cache.parent.mkdir(parents=True, exist_ok=True)
        f_cache.write_text(json.dumps(dict(sorted(cache.items())), ensure_ascii=False, indent=1), encoding="utf-8")

    alertes = []
    if not hors_ligne:
        telecharger = telecharger or (lambda url: requests.get(url, headers=ENTETES, timeout=30))
        alertes += _rechercher(cache, joueurs, get, dormir, aujourd_hui or date.today(), sauver)
        alertes += _telecharger(cache, rep, get, telecharger, dormir, sauver)
        sauver()
    attente = a_valider(cache, comp.id, rep)
    if rep.exists() or attente:
        rep.mkdir(parents=True, exist_ok=True)
        (rep / "a_valider.json").write_text(json.dumps(attente, ensure_ascii=False, indent=1), encoding="utf-8")
    if attente:
        alertes.append(f"Photos : {len(attente)} vignette(s) de la détection de secours à vérifier "
                       "(config/corrections/photos_secours.yaml).")
    return _publier(cache, rep, pub, comp.id), alertes
