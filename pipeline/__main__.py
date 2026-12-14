"""Point d'entrée : python -m pipeline [--competition fr-ligue1] [--hors-ligne]

Enchaînement : ingestion -> contrôles qualité -> (si OK) promotion de la version valide
-> calculs -> export JSON -> journal des prédictions.
En cas d'échec d'un contrôle bloquant : code de sortie 2, rien n'est modifié (ni données, ni site).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from . import archives, export, joueurs as joueurs_mod, logos as logos_mod, photos as photos_mod, predictions, stockage
from .config import DOSSIER_DONNEES, charger_competitions, charger_referentiel
from .ingestion import ErreurIngestion, ingerer
from .referentiel import Referentiel
from .qualite import controle_croise, controle_croise_org, controler, matrice_disponibilite
from .telechargement import ErreurSource


def executer(cid: str, hors_ligne: bool = False) -> int:
    comp = charger_competitions()[cid]
    t0 = time.time()
    print(f"== {comp.nom} {comp.saison_courante} ==")
    try:
        res = ingerer(comp, hors_ligne=hors_ligne)
    except (ErreurIngestion, ErreurSource) as e:
        print(f"ÉCHEC ingestion : {e}\nLa dernière version valide est conservée.")
        return 2
    for a in res.alertes:
        print(f"[alerte] {a}")
    precedent = stockage.charger_matchs(cid)
    rapport = controler(res.matchs, comp, precedent)
    controle_croise(res.matchs, res.calendrier_openfootball, rapport)
    controle_croise_org(res.matchs, res.resultats_org, rapport)
    print(rapport.resume() if not rapport.valide else
          "\n".join(l for l in rapport.resume().splitlines() if not l.startswith("[OK")) or "Contrôles qualité : tout est OK")
    if not rapport.valide:
        rejet = DOSSIER_DONNEES / "rejets" / cid
        rejet.mkdir(parents=True, exist_ok=True)
        res.matchs.to_csv(rejet / f"rejet_{datetime.now():%Y%m%d_%H%M%S}.csv", index=False)
        print("ÉCHEC des contrôles bloquants : rien n'est publié, la dernière version valide reste en ligne.")
        return 2
    rapport_dict = {**rapport.en_dict(), "disponibilite": matrice_disponibilite(res.matchs)}
    manifeste = stockage.promouvoir(cid, res.matchs, res.bruts, rapport_dict)
    print(f"Version validée : {manifeste['matchs_joues']} matchs joués, empreinte {manifeste['empreinte']}")

    maintenant = datetime.now(timezone.utc)
    journal = predictions.lire(cid)
    logos, alertes_logos = logos_mod.mettre_a_jour(comp, Referentiel(charger_referentiel(comp.referentiel_equipes)), hors_ligne)
    for a in alertes_logos:
        print(f"[alerte] {a}")
    print(f"Logos : {len(logos)} club(s)" if comp.logos else "Logos : désactivés")
    contenus_joueurs, alertes_joueurs = joueurs_mod.mettre_a_jour(comp, hors_ligne)
    for a in alertes_joueurs:
        print(f"[alerte] {a}")
    print(f"Buteurs : {len(contenus_joueurs)} saison(s) disponible(s)")
    contenus_passeurs, alertes_passeurs = joueurs_mod.mettre_a_jour_passeurs(comp, sorted(contenus_joueurs), hors_ligne)
    for a in alertes_passeurs:
        print(f"[alerte] {a}")
    sortie = export.construire(comp, res.matchs, rapport_dict, res.alertes, maintenant, journal, logos=logos,
                               contenus_joueurs=contenus_joueurs, contenus_passeurs=contenus_passeurs)
    for s, b in ((sortie.fichiers.get("joueurs.json") or {}).get("bilan_passeurs") or {}).items():
        if b["applique"]:
            print(f"Passeurs {s} (Wikipédia) : {len(b['modifies'])} corrigé(s), {len(b['ajoutes'])} ajouté(s)"
                  + (f" — ajoutés : {', '.join(b['ajoutes'])}" if b["ajoutes"] else ""))
        else:
            print(f"[alerte] Passeurs {s} : Wikipédia ignoré, {b['motif']}.")
    t_arch = time.time()
    fichiers_archives, bilan = archives.construire_toutes(comp, res.matchs, rapport_dict, sortie.partage,
                                                         logos, contenus_joueurs, contenus_passeurs)
    sortie.fichiers.update(fichiers_archives)
    sortie.fichiers["meta.json"]["saisons_archives"] = bilan["saisons"]
    print(f"Saisons passées : {len(bilan['saisons'])} ({len(bilan['calculees'])} recalculée(s), "
          f"{bilan['en_cache']} en cache) en {time.time() - t_arch:.0f} s")
    # Photos des joueurs de toutes les saisons affichées (table séparée : n'entre pas dans le cache des archives)
    tous_joueurs = [j for nom, f in sortie.fichiers.items() if nom.endswith("joueurs.json") and f
                    for j in f.get("joueurs", [])]
    photos, alertes_photos = photos_mod.mettre_a_jour(comp, tous_joueurs, hors_ligne)
    for a in alertes_photos:
        print(f"[alerte] {a}")
    if photos is not None:
        sortie.fichiers["photos.json"] = photos
        print(f"Photos : {len(photos)} joueur(s) sur {len({photos_mod.cle(j) for j in tous_joueurs})}")
    dossier = export.ecrire(cid, sortie.fichiers)
    ajoutees = predictions.enregistrer(cid, sortie.previsions, maintenant)
    print(f"Export : {len(sortie.fichiers)} fichiers dans {dossier}")
    print(f"Journal des prédictions : {ajoutees} nouvelle(s) entrée(s)")
    print(f"Terminé en {time.time() - t0:.0f} s")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pipeline de données football")
    ap.add_argument("--competition", action="append", help="identifiant (défaut : toutes les compétitions actives)")
    ap.add_argument("--hors-ligne", action="store_true", help="n'utilise que les fichiers bruts déjà présents")
    args = ap.parse_args(argv)
    comps = charger_competitions()
    cids = args.competition or [c for c, v in comps.items() if v.actif]
    codes = [executer(c, args.hors_ligne) for c in cids]
    return max(codes) if codes else 0


if __name__ == "__main__":
    sys.exit(main())
