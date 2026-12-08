"""Calcule tous les contenus du site et les écrit en JSON (contrat lu par le site Astro).

`construire` est pur (aucune écriture) ; `ecrire` remplace le dossier d'export d'un bloc,
pour ne jamais laisser le site avec un mélange d'ancienne et de nouvelle version.
"""
from __future__ import annotations

import json
import math
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import poisson

from . import backtest as bt
from . import cotes as cotes_mod
from . import historique as hist
from . import joueurs as joueurs_mod
from . import occasions as occ_mod
from . import predictions as journal_mod
from . import simulation as sim_mod
from .classement import classement, evolution_par_journee, vue_equipes
from .config import DOSSIER_EXPORT, Competition, charger_referentiel
from .modeles import dixon_coles as dc
from .modeles import indice_occasions as io_mod
from .modeles import metriques as mt
from .referentiel import Referentiel
from .stats_equipes import forme, series, stats_saison

NB_SAISONS_BACKTEST = 14
SOURCES = [
    {"nom": "football-data.co.uk", "url": "https://www.football-data.co.uk/",
     "usage": "Résultats, statistiques de match et cotes (source principale)"},
    {"nom": "openfootball", "url": "https://github.com/openfootball/football.json",
     "usage": "Calendrier de la saison en cours et contrôle croisé des scores", "licence": "CC0 (domaine public)"},
    {"nom": "football-data.org", "url": "https://www.football-data.org/",
     "usage": "Scores en quasi-direct, résultats du soir, buteurs et passeurs (« Football data provided by the Football-Data.org API »)"},
]


def propre(o):
    """Rend un objet sérialisable en JSON (types numpy, NaN -> null, dates -> texte)."""
    if isinstance(o, dict):
        return {str(k): propre(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [propre(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else round(f, 4)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.strftime("%Y-%m-%d")
    if o is pd.NaT:
        return None
    return o


def _num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


@dataclass
class Sortie:
    fichiers: dict[str, object]
    previsions: list[dict]
    # Paramètres réutilisés pour les saisons archivées (modèle retenu, sigma, indice d'occasions)
    partage: dict | None = None


def _points_attendus_poisson(l1: np.ndarray, l2: np.ndarray, bareme: dict) -> tuple[np.ndarray, np.ndarray]:
    k = np.arange(11)
    p1 = poisson.pmf(k[None, :], l1[:, None])
    p2 = poisson.pmf(k[None, :], l2[:, None])
    m = p1[:, :, None] * p2[:, None, :]
    v1 = np.tril(np.ones((11, 11)), -1)[None]
    nul = np.eye(11)[None]
    pv1, pn, pv2 = (m * v1).sum((1, 2)), (m * nul).sum((1, 2)), (m * v1.transpose(0, 2, 1)).sum((1, 2))
    return bareme["victoire"] * pv1 + bareme["nul"] * pn, bareme["victoire"] * pv2 + bareme["nul"] * pn


def construire(comp: Competition, matchs: pd.DataFrame, rapport: dict, alertes: list[str],
               maintenant: datetime | None = None, journal: list[dict] | None = None,
               logos: dict[str, str] | None = None, contenus_joueurs: dict[str, bytes] | None = None,
               archive: dict | None = None, contenus_passeurs: dict[str, str] | None = None) -> Sortie:
    """`archive` : mode « saison terminée » (voir pipeline/archives.py). Contient `pred` (rétro-prédictions
    walk-forward de la saison), `principal`, `sigma` et `modele_io`, calculés une fois pour toutes. Dans ce mode,
    on ne produit que les fichiers propres à la saison (ni journal, ni historique, ni backtest, ni accueil)."""
    maintenant = maintenant or datetime.now(timezone.utc)
    est_archive = archive is not None
    ref = Referentiel(charger_referentiel(comp.referentiel_equipes))
    s = comp.saison_courante
    fmt = comp.format_saison(s)
    bareme = fmt["points"]
    cur = matchs[matchs["saison"] == s].copy()
    joues_cur = cur[cur["statut"] == "joue"]
    a_venir = cur[cur["statut"] == "a_venir"].sort_values(["date", "match_id"])
    v_all = vue_equipes(matchs)
    v_cur = v_all[v_all["saison"] == s]
    table = classement(cur, fmt)
    equipes_cur = list(table["equipe"])
    enrichi = comp.enrichissements

    # ---------- Modèles : backtest walk-forward (saisons passées + saison en cours jouée) ----------
    saisons_dispo = sorted(matchs["saison"].unique())
    saisons_test = saisons_dispo[-(NB_SAISONS_BACKTEST + 1):]
    if est_archive:
        pred, principal, evaluation = archive["pred"], archive["principal"], None
    else:
        pred = bt.walk_forward(matchs, saisons_test)
        evaluation = bt.evaluer(pred[pred["saison"] != s])
        principal = evaluation["modele_principal"]
    pred_cur = pred[pred["saison"] == s].set_index("match_id") if len(pred) else pd.DataFrame()

    # ---------- Prévisions des matchs à venir ----------
    # Modèle ajusté au lendemain du dernier match joué : c'est aussi le dernier point de l'évolution par
    # journée (simulation.evolution_chances), la note affichée et sa courbe coïncident donc.
    derniere_date = joues_cur["date"].max() if len(joues_cur) else cur["date"].min()
    if len(joues_cur):
        date_ref = derniere_date + pd.Timedelta(days=1)
    else:
        date_ref = max(pd.Timestamp(maintenant.date()), cur["date"].min() + pd.Timedelta(days=1))
    ctx = bt.contexte_saison(matchs, s)
    modele_dc = dc.ajuster(matchs, date_ref, ctx.equipes, ctx.promus, ctx.relegues)
    note = {e: modele_dc.note(e) for e in equipes_cur}
    previsions = []
    if len(a_venir):
        p_sel = modele_dc.predire_1n2(a_venir["dom"].to_numpy(), a_venir["ext"].to_numpy())
        ld, le = modele_dc.lambdas(a_venir["dom"].to_numpy(), a_venir["ext"].to_numpy())
        for i, r in enumerate(a_venir.itertuples()):
            m = dc.matrice_scores(ld[i], le[i], modele_dc.rho)
            previsions.append({"match_id": r.match_id, "date": r.date.strftime("%Y-%m-%d"),
                               "modele": "dixon_coles", "p": [float(x) for x in p_sel[i]],
                               "scores": dc.scores_probables(m, 5), "lambda": [float(ld[i]), float(le[i])]})
    prev_par_id = {p["match_id"]: p for p in previsions}

    # ---------- Simulation Monte-Carlo ----------
    bt_sim = ({"sigma_retenu": archive["sigma"]} if est_archive
              else sim_mod.backtest_simulation(matchs, comp, [x for x in saisons_test if x != s]))
    # « Ce qui se joue » : suivi des matchs des deux prochaines journées
    suivis = []
    if len(a_venir) and a_venir["journee"].notna().any():
        j0 = a_venir["journee"].min()
        suivis = list(a_venir.loc[a_venir["journee"] <= j0 + 1, "match_id"])
    # Saison terminée : plus rien à simuler, la « simulation » se réduit au classement final.
    simulation = sim_mod.simuler(cur, modele_dc, fmt, n_sims=200 if est_archive else 10000,
                                 sigma=bt_sim["sigma_retenu"], suivis=suivis)
    chances = sim_mod.evolution_chances(matchs, comp, s, sigma=bt_sim["sigma_retenu"],
                                        n_sims=2000 if est_archive else 4000)

    # ---------- Forces : note Dixon-Coles (avec variation sur la dernière journée), attaque et défense ----------
    # Note = écart de buts attendu par match contre une équipe moyenne, terrain neutre.
    serie_note = {x["equipe"]: x["note"] for x in chances["equipes"]}
    forces = []
    for e in equipes_cur:
        sn = serie_note.get(e, [])
        forces.append({"equipe": e, **modele_dc.forces(e),
                       "note_avant": sn[-2] if len(sn) >= 2 and len(joues_cur) else None})
    forces.sort(key=lambda f: -f["note"])
    sim_par_eq = {e["equipe"]: e for e in simulation["equipes"]}

    # ---------- Indice d'occasions ----------
    saisons_stats = sorted(v_all.loc[v_all["tirs"].notna(), "saison"].unique())
    saisons_app = [x for x in saisons_stats if x != s]
    if est_archive:
        modele_io, io_validation = archive["modele_io"], None
    else:
        modele_io = io_mod.ajuster(v_all, saisons_app) if enrichi and saisons_app else None
        io_validation = io_mod.pouvoir_predictif(v_all, modele_io, saisons_app) if modele_io else None

    # ---------- Classement attendu ----------
    attendu = {e: {"equipe": e, "points": 0.0, "points_io": None, "points_marche": None, "points_modele": 0.0}
               for e in equipes_cur}
    for e in equipes_cur:
        attendu[e]["points"] = int(table.set_index("equipe").loc[e, "pts"])
    if modele_io is not None:
        st = joues_cur.dropna(subset=["tirs_dom", "cadres_dom", "tirs_ext", "cadres_ext"])
        if len(st):
            io_d = modele_io.io(st["tirs_dom"], st["cadres_dom"])
            io_e = modele_io.io(st["tirs_ext"], st["cadres_ext"])
            xd, xe = _points_attendus_poisson(io_d, io_e, bareme)
            for e in equipes_cur:
                attendu[e]["points_io"] = float(xd[(st["dom"] == e).to_numpy()].sum() + xe[(st["ext"] == e).to_numpy()].sum())
    if enrichi:
        for r in cotes_mod.equipes_vs_marche(cur, bareme):
            attendu[r["equipe"]]["points_marche"] = r["points_attendus_marche"]
    if principal and len(pred_cur):
        p = bt.probas(pred_cur.reset_index(), principal)
        pc = pred_cur.reset_index()
        xd = bareme["victoire"] * p[:, 0] + bareme["nul"] * p[:, 1]
        xe = bareme["victoire"] * p[:, 2] + bareme["nul"] * p[:, 1]
        for e in equipes_cur:
            attendu[e]["points_modele"] = float(xd[(pc["dom"] == e).to_numpy()].sum() + xe[(pc["ext"] == e).to_numpy()].sum())
    for a in attendu.values():
        a["ecart_io"] = a["points"] - a["points_io"] if a["points_io"] is not None else None
        a["ecart_marche"] = a["points"] - a["points_marche"] if a["points_marche"] is not None else None
        a["ecart_modele"] = a["points"] - a["points_modele"]

    # ---------- Calendrier restant ----------
    difficulte = {}
    for e in equipes_cur:
        lignes = []
        for r in a_venir[(a_venir["dom"] == e) | (a_venir["ext"] == e)].itertuples():
            dom = r.dom == e
            adv = r.ext if dom else r.dom
            pr = prev_par_id.get(r.match_id)
            pts_att = None
            if pr:
                pts_att = bareme["victoire"] * pr["p"][0 if dom else 2] + bareme["nul"] * pr["p"][1]
            lignes.append({"match_id": r.match_id, "date": r.date, "journee": _num(r.journee), "adversaire": adv,
                           "lieu": "domicile" if dom else "exterieur",
                           # note de l'adversaire là où il joue (à l'extérieur si l'équipe reçoit)
                           "note_adversaire": modele_dc.note(adv, "exterieur" if dom else "domicile"),
                           "points_attendus": pts_att, "p": pr["p"] if pr else None})
        difficulte[e] = {"matchs": lignes,
                         "indice": float(np.mean([l["note_adversaire"] for l in lignes])) if lignes else None,
                         "points_attendus": float(sum(l["points_attendus"] or 0 for l in lignes))}
    avec = sorted([e for e in equipes_cur if difficulte[e]["indice"] is not None],
                  key=lambda e: -difficulte[e]["indice"])
    for rang, e in enumerate(avec, 1):
        difficulte[e]["rang"] = rang  # 1 = calendrier le plus difficile

    # ---------- Journal (prédictions « en direct ») ----------
    journal = journal or []
    retenues = journal_mod.retenues(journal)

    # ---------- Matchs de la saison ----------
    def prediction_match(mid: str):
        # Match à venir : prévision du jour. Match joué : prédiction du journal si elle existe, sinon rétro-prédiction.
        if mid in retenues and mid not in prev_par_id:
            e = retenues[mid]
            return {"type": "direct", "horodatage": e["horodatage"], "modele": e["modele"], "p": e["p"],
                    "scores": e.get("scores", [])}
        if mid in prev_par_id:
            p = prev_par_id[mid]
            return {"type": "prevision", "modele": p["modele"], "p": p["p"], "scores": p["scores"],
                    "lambda": p["lambda"]}
        if mid in pred_cur.index and principal:
            r = pred_cur.loc[mid]
            m = dc.matrice_scores(r["lambda_dom"], r["lambda_ext"], modele_dc.rho)
            return {"type": "retro", "modele": principal,
                    "p": [float(r[f"p_{principal}_{i}"]) for i in mt.ISSUES],
                    "scores": dc.scores_probables(m, 3)}
        return None

    def h2h(dom: str, ext: str) -> dict:
        x = v_all[(v_all["equipe"] == dom) & (v_all["adversaire"] == ext)].sort_values("date")
        x = x[x["date"] < cur["date"].min()] if len(cur) else x
        return {"j": int(len(x)), "v_dom": int((x["resultat"] == "V").sum()), "n": int((x["resultat"] == "N").sum()),
                "v_ext": int((x["resultat"] == "D").sum()),
                "derniers": [{"match_id": m, "saison": sa, "date": d, "dom": dom if l == "domicile" else ext,
                              "ext": ext if l == "domicile" else dom,
                              "score": f"{int(bp)}-{int(bc)}" if l == "domicile" else f"{int(bc)}-{int(bp)}"}
                             for m, sa, d, l, bp, bc in zip(x["match_id"], x["saison"], x["date"], x["lieu"],
                                                            x["bp"], x["bc"])][-6:][::-1]}

    liste_matchs = []
    for r in cur.sort_values(["date", "match_id"]).itertuples():
        stats = None
        if enrichi and r.statut == "joue" and not pd.isna(r.tirs_dom):
            stats = {k: [_num(getattr(r, f"{k}_dom")), _num(getattr(r, f"{k}_ext"))]
                     for k in ("tirs", "cadres", "corners", "fautes", "jaunes", "rouges")}
            if modele_io is not None:
                stats["io"] = [float(modele_io.io([r.tirs_dom], [r.cadres_dom])[0]),
                               float(modele_io.io([r.tirs_ext], [r.cadres_ext])[0])]
        cote = None
        if enrichi and not pd.isna(r.cote_dom):
            cote = {"cotes": [r.cote_dom, r.cote_nul, r.cote_ext],
                    "p": mt.probas_cotes([r.cote_dom], [r.cote_nul], [r.cote_ext])[0].tolist()}
        liste_matchs.append({
            "id": r.match_id, "journee": _num(r.journee), "date": r.date, "heure": r.heure or None,
            "dom": r.dom, "ext": r.ext, "statut": r.statut,
            "score": [int(r.buts_dom), int(r.buts_ext)] if r.statut == "joue" else None,
            "mi_temps": [int(r.mt_dom), int(r.mt_ext)] if r.statut == "joue" and not pd.isna(r.mt_dom) else None,
            "stats": stats, "marche": cote, "prediction": prediction_match(r.match_id),
            "confrontations": h2h(r.dom, r.ext), "source": r.source,
        })

    # ---------- Journée courante et accueil ----------
    journee_courante = int(a_venir["journee"].min()) if len(a_venir) and a_venir["journee"].notna().any() else None
    derniere_journee = int(joues_cur["journee"].max()) if len(joues_cur) and joues_cur["journee"].notna().any() else None
    temps_forts = [] if est_archive else _temps_forts(table, v_cur, simulation, attendu, cur, ref, bareme, enrichi)

    # ---------- Équipes ----------
    # Archive : seules les équipes de la saison, sans l'historique toutes saisons (porté par la page du club).
    classements = {} if est_archive else hist.classements_saisons(matchs, comp)
    evolution = hist.evolution_par_equipe(classements) if classements else {}
    # Note de chaque équipe en fin de saison, toutes saisons (page du club ; inutile pour une saison archivée)
    note_fin_saison: dict[str, list[dict]] = {}
    for sa in ([] if est_archive else saisons_dispo):
        js = matchs[(matchs["saison"] == sa) & (matchs["statut"] == "joue")]
        if js.empty or sa == s:
            continue
        cs = bt.contexte_saison(matchs, sa)
        m_fin = dc.ajuster(matchs, js["date"].max() + pd.Timedelta(days=1), cs.equipes, cs.promus, cs.relegues)
        for e in cs.equipes:
            note_fin_saison.setdefault(e, []).append({"saison": sa, "note": round(m_fin.note(e), 3)})
    if not est_archive and len(joues_cur):
        for e in equipes_cur:
            note_fin_saison.setdefault(e, []).append({"saison": s, "note": round(note[e], 3), "en_cours": True})
    journees_note = chances["journees"]
    fichiers_equipes = {}
    toutes = sorted(set(matchs["dom"]) | set(matchs["ext"]))
    for e in (equipes_cur if est_archive else toutes):
        ve = v_all[v_all["equipe"] == e].sort_values("date")
        par_saison = []
        for sa, g in ([] if est_archive else ve.groupby("saison")):
            st = stats_saison(g, comp.format_saison(sa)["points"])
            rang = next((x["rang"] for x in evolution.get(e, []) if x["saison"] == sa), None)
            par_saison.append({"saison": sa, "rang": rang, **st})
        d = {
            "id": e, "nom": ref.nom(e), "court": ref.court(e), "en_cours": e in equipes_cur,
            "evolution": evolution.get(e, []),
            "note_fin_saison": note_fin_saison.get(e, []),
            "stats_par_saison": par_saison,
            "series_toutes_saisons": None if est_archive else series(list(ve["resultat"]))["record"],
            "confrontations": None if est_archive else hist.confrontations(matchs, e),
            "titres": [] if est_archive else [p["saison"] for p in hist.palmares(classements, s) if p["champion"] == e],
        }
        if e in equipes_cur:
            vc = v_cur[v_cur["equipe"] == e].sort_values("date")
            ligne = table.set_index("equipe").loc[e]
            d["saison_courante"] = {
                "saison": s, "rang": int(ligne["rang"]), "zone": ligne["zone"],
                "stats": stats_saison(vc, bareme) if len(vc) else None,
                "forme": forme(vc, bareme), "series": series(list(vc["resultat"])),
                "note": note[e],
                "note_rang": int(sorted(equipes_cur, key=lambda x: -note[x]).index(e) + 1),
                # 0 = avant la 1re journée
                "note_historique": [{"journee": j, "note": v} for j, v in zip(journees_note, serie_note.get(e, []))],
                "calendrier_restant": difficulte[e],
                "simulation": sim_par_eq.get(e),
                "attendu": attendu[e],
                "matchs": [m["id"] for m in liste_matchs if e in (m["dom"], m["ext"])],
            }
            if modele_io is not None:
                d["saison_courante"]["occasions"] = occ_mod.par_match(vc, modele_io)
            if modele_io is not None and len(vc.dropna(subset=["tirs"])):
                x = vc.dropna(subset=["tirs", "cadres", "tirs_contre", "cadres_contre"])
                d["saison_courante"]["io"] = {
                    "pour_par_match": float(modele_io.io(x["tirs"], x["cadres"]).mean()),
                    "contre_par_match": float(modele_io.io(x["tirs_contre"], x["cadres_contre"]).mean())}
        fichiers_equipes[f"equipes/{e}.json"] = d

    # ---------- Classement (avec forme, note de force, IO, simulation) ----------
    lignes = []
    for r in table.itertuples():
        eq = fichiers_equipes[f"equipes/{r.equipe}.json"]["saison_courante"]
        lignes.append({"rang": r.rang, "equipe": r.equipe, "j": r.j, "g": r.g, "n": r.n, "p": r.p, "bp": r.bp,
                       "bc": r.bc, "diff": r.diff, "pts": r.pts, "penalite": r.penalite, "zone": r.zone,
                       "forme": [x["resultat"] for x in eq["forme"]["derniers"]], "note": eq["note"],
                       "io": eq.get("io"), "points_attendus_fin": sim_par_eq[r.equipe]["points_attendus"]})

    # ---------- Comparateur (vecteur compact par équipe) ----------
    comparateur = []
    for e in equipes_cur:
        sc = fichiers_equipes[f"equipes/{e}.json"]["saison_courante"]
        st = sc["stats"] or {}
        g = st.get("general", {})
        j = max(g.get("j", 0), 1)
        comparateur.append({
            "equipe": e, "rang": sc["rang"], "pts": g.get("pts"), "ppm": (g.get("pts") or 0) / j,
            "bp_pm": (g.get("bp") or 0) / j, "bc_pm": (g.get("bc") or 0) / j,
            "dom": st.get("domicile"), "ext": st.get("exterieur"),
            "tirs": st.get("tirs"), "corners": st.get("corners"), "discipline": st.get("discipline"),
            "mi_temps": st.get("mi_temps"), "io": sc.get("io"), "note": sc["note"],
            "forme5": sc["forme"]["points_5_derniers"], "clean_sheets": st.get("clean_sheets"),
            "titre": sc["simulation"]["titre"] if sc["simulation"] else None,
        })

    # ---------- Historique ----------
    historique = None if est_archive else {
        "saisons": [{"saison": sa, "equipes": int(len(t)), "terminee": sa != s,
                     "note": comp.format_saison(sa).get("note"),
                     "bareme_victoire": comp.format_saison(sa)["points"]["victoire"],
                     "classement": t[["rang", "equipe", "j", "g", "n", "p", "bp", "bc", "diff", "pts"]].to_dict("records")}
                    for sa, t in sorted(classements.items())],
        "all_time": hist.all_time(matchs).to_dict("records"),
        "palmares": hist.palmares(classements, s),
        "records": {**hist.plus_gros_scores(matchs), "series": hist.series_records(matchs),
                    "saison": hist.records_saison(classements, s)},
    }

    # ---------- Cotes ----------
    cotes = None
    if enrichi:
        cotes = {"surprises_saison": cotes_mod.surprises(cur, 10),
                 "surprises_historiques": [] if est_archive else cotes_mod.surprises(matchs, 20),
                 "equipes": cotes_mod.equipes_vs_marche(cur, bareme),
                 "favoris_par_saison": [] if est_archive else cotes_mod.bilan_favoris(matchs)}
        if not cur["cote_dom"].notna().any():  # saisons sans cotes (avant 2000-01)
            cotes = None

    # ---------- Backtest / méthodologie ----------
    eval_cur = bt.evaluer(pred[pred["saison"] == s]) if len(pred) and (pred["saison"] == s).sum() > 20 else None
    backtest = None if est_archive else {
        "periode": [saisons_test[0], [x for x in saisons_test if x != s][-1]],
        "global": evaluation["global"], "par_saison": evaluation["par_saison"],
        "validation": evaluation["validation"], "calibration": evaluation["calibration"],
        "modele_principal": principal, "logos_actifs": bool(logos), "saison_en_cours": eval_cur["global"] if eval_cur else None,
        "simulation": bt_sim,
        "indice_occasions": {"coef_cadre": modele_io.coef_cadre, "coef_non_cadre": modele_io.coef_non_cadre,
                             "saisons": [saisons_app[0], saisons_app[-1]], "validation": io_validation}
        if modele_io else None,
        "parametres": {"dixon_coles": vars(dc.ParamsDC()),
                       "dixon_coles_courant": {"domicile": modele_dc.gamma, "rho": modele_dc.rho, "mu": modele_dc.mu}},
    }

    # ---------- Occasions (indice d'occasions par équipe et matchs remarquables) ----------
    occasions = occ_mod.construire(v_cur, modele_io)
    # Le comparateur reprend les indicateurs de la page Occasions (mêmes matchs, mêmes définitions)
    occ_par_eq = {o["equipe"]: o for o in occasions["equipes"]} if occasions else {}
    for c in comparateur:
        o = occ_par_eq.get(c["equipe"])
        c["occasions"] = None if o is None else {
            k: o[k] for k in ("io_diff_pm", "finition", "buts_evites", "part_des_tirs", "conversion_adverse")}

    # ---------- Joueurs (buteurs et passeurs) ----------
    joueurs = joueurs_mod.construire(contenus_joueurs or {}, ref, s, joueurs_mod.charger_corrections(comp.id),
                                     passeurs=contenus_passeurs,
                                     titre_passeurs=(comp.sources.get("wikipedia_passeurs") or {}).get("titre"))
    if joueurs is not None and est_archive:
        joueurs["historique"] = []  # les saisons passées sont sur leurs propres pages

    # ---------- Méta ----------
    logos = logos or {}
    equipes_meta = {e: {"nom": ref.nom(e), "court": ref.court(e), "logo": logos.get(e),
                        "couleur": ref.couleurs(e)[0], "couleur2": ref.couleurs(e)[1]} for e in toutes}
    meta = {
        "competition": {"id": comp.id, "nom": comp.nom, "slug": comp.slug, "pays": comp.pays},
        "saison": s, "mis_a_jour": maintenant.isoformat(timespec="minutes"),
        "derniere_date_match": derniere_date, "journee_courante": journee_courante,
        "derniere_journee": derniere_journee, "enrichissements": enrichi,
        "zones": fmt.get("zones", []), "note_format": fmt.get("note"), "bareme": bareme,
        "sources": SOURCES, "equipes": equipes_meta, "equipes_saison": equipes_cur,
        "modele_principal": principal, "joueurs_disponibles": joueurs is not None,
        "archive": est_archive, "cotes_disponibles": cotes is not None,
        "stats_disponibles": bool(cur["tirs_dom"].notna().any()),
        "occasions_disponibles": occasions is not None,
        "journees_reconstituees": bool(archive and archive.get("journees_reconstituees")),
        "qualite": {**rapport, "alertes_ingestion": alertes},
    }
    accueil = {"journee_courante": journee_courante, "derniere_journee": derniere_journee,
               "matchs_journee": [m["id"] for m in liste_matchs if journee_courante and m["journee"] == journee_courante],
               "derniers_resultats": [m["id"] for m in liste_matchs
                                      if derniere_journee and m["journee"] == derniere_journee and m["statut"] == "joue"],
               "temps_forts": temps_forts}

    fichiers = {"meta.json": meta, "classement.json": {"saison": s, "lignes": lignes, "attendu": sorted(
        attendu.values(), key=lambda a: -a["points"])}, "simulation.json": simulation, "matchs.json": liste_matchs,
        "comparateur.json": comparateur, "evolution.json": evolution_par_journee(cur, fmt),
        "chances.json": chances, "forces.json": {"equipes": forces, "avantage_domicile_buts": float(np.exp(modele_dc.gamma))},
        **fichiers_equipes}
    if not est_archive:
        fichiers.update({"accueil.json": accueil, "historique.json": historique, "backtest.json": backtest,
                         "predictions.json": journal_mod.evaluer(journal, matchs)})
    if cotes is not None:
        fichiers["cotes.json"] = cotes
    if joueurs is not None:
        fichiers["joueurs.json"] = joueurs
    if occasions is not None:
        fichiers["occasions.json"] = occasions
    partage = {"principal": principal, "sigma": bt_sim["sigma_retenu"], "modele_io": modele_io}
    return Sortie(fichiers={k: propre(v) for k, v in fichiers.items()}, previsions=previsions, partage=partage)


def _fr(x: float, signe: bool = False) -> str:
    """Nombre à une décimale au format français (virgule, vrai signe moins)."""
    s = f"{x:+.1f}" if signe else f"{x:.1f}"
    return s.replace(".", ",").replace("-", "−")


def _temps_forts(table, v_cur, simulation, attendu, cur, ref, bareme, enrichi) -> list[dict]:
    tf = []
    sim = sorted(simulation["equipes"], key=lambda e: -e["titre"])
    if sim and sim[0]["titre"] > 0:
        tf.append({"type": "titre", "equipe": sim[0]["equipe"],
                   "texte": f"{ref.court(sim[0]['equipe'])} : {sim[0]['titre'] * 100:.0f} % de chances de titre selon nos simulations."})
    risque = sorted(simulation["equipes"], key=lambda e: -e["zones"].get("relegation", 0))
    if risque and risque[0]["zones"].get("relegation", 0) > 0:
        e = risque[0]
        tf.append({"type": "relegation", "equipe": e["equipe"],
                   "texte": f"{ref.court(e['equipe'])} : {e['zones']['relegation'] * 100:.0f} % de risque de relégation directe."})
    meilleure = None
    for e, g in v_cur.sort_values("date").groupby("equipe"):
        s = series(list(g["resultat"]))["en_cours"]
        for k, lib in (("invincibilite", "sans défaite"), ("victoires", "victoires de suite"), ("sans_victoire", "sans victoire")):
            if s[k] >= 4 and (meilleure is None or s[k] > meilleure[1]):
                meilleure = (e, s[k], lib)
    if meilleure:
        tf.append({"type": "serie", "equipe": meilleure[0],
                   "texte": f"{ref.court(meilleure[0])} : {meilleure[1]} matchs {meilleure[2]} en championnat."})
    io = [a for a in attendu.values() if a.get("ecart_io") is not None]
    if io:
        sur = max(io, key=lambda a: a["ecart_io"])
        sous = min(io, key=lambda a: a["ecart_io"])
    if io and sur["ecart_io"] > 0 and sous["ecart_io"] < 0:
        tf.append({"type": "surperformance", "equipe": sur["equipe"],
                   "texte": f"{ref.court(sur['equipe'])} compte {_fr(sur['ecart_io'])} points de plus que ce que valent ses occasions."})
        tf.append({"type": "sousperformance", "equipe": sous["equipe"],
                   "texte": f"{ref.court(sous['equipe'])} compte {_fr(-sous['ecart_io'])} points de moins que ce que valent ses occasions."})
    if enrichi:
        sp = cotes_mod.surprises(cur, 1)
        if sp:
            x = sp[0]
            tf.append({"type": "surprise", "match_id": x["match_id"],
                       "texte": f"Plus grosse surprise de la saison : {ref.court(x['dom'])} {x['score']} {ref.court(x['ext'])} "
                                f"(résultat donné à {x['proba_marche'] * 100:.0f} % par les bookmakers)."})
    return tf


def ecrire(cid: str, fichiers: dict[str, object], dossier: Path = DOSSIER_EXPORT) -> Path:
    """Écrit dans un dossier temporaire puis remplace l'export de la compétition d'un bloc."""
    cible = dossier / cid
    tmp = dossier / f".tmp-{cid}"
    if tmp.exists():
        shutil.rmtree(tmp)
    for nom, contenu in fichiers.items():
        p = tmp / nom
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(contenu, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    ancien = dossier / f".ancien-{cid}"
    if ancien.exists():
        shutil.rmtree(ancien)
    if cible.exists():
        cible.rename(ancien)
    tmp.rename(cible)
    if ancien.exists():
        shutil.rmtree(ancien)
    return cible
