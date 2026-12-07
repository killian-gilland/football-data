"""Statistiques d'occasions d'une saison, à partir de l'indice d'occasions (IO, voir modeles/indice_occasions).

L'IO estime les buts « mérités » d'après les seuls tirs cadrés et non cadrés : ce n'est pas un xG (ni position
ni type de tir). On n'utilise que les matchs dont les tirs sont renseignés, buts compris, pour que buts et
occasions portent sur les mêmes matchs.
"""
from __future__ import annotations

import pandas as pd

from .modeles.indice_occasions import ModeleIO

N_MATCHS_REMARQUABLES = 8


def avec_io(v: pd.DataFrame, modele: ModeleIO) -> pd.DataFrame:
    """Lignes (match, équipe) dont les tirs des deux équipes sont connus, avec l'IO pour et contre."""
    x = v.dropna(subset=["tirs", "cadres", "tirs_contre", "cadres_contre"]).copy()
    x["io_pour"] = modele.io(x["tirs"], x["cadres"])
    x["io_contre"] = modele.io(x["tirs_contre"], x["cadres_contre"])
    return x


def _equipe(e: str, g: pd.DataFrame) -> dict:
    j = len(g)
    tirs, cadres = float(g["tirs"].sum()), float(g["cadres"].sum())
    tirs_c, cadres_c = float(g["tirs_contre"].sum()), float(g["cadres_contre"].sum())
    io_p, io_c = float(g["io_pour"].sum()), float(g["io_contre"].sum())
    bp, bc = int(g["bp"].sum()), int(g["bc"].sum())
    mt = g.dropna(subset=["mt_bp", "mt_bc"])
    return {
        "equipe": e, "matchs": j,
        "bp": bp, "bc": bc, "io_pour": io_p, "io_contre": io_c,
        "io_pour_pm": io_p / j, "io_contre_pm": io_c / j, "io_diff_pm": (io_p - io_c) / j,
        # Finition : buts marqués au-delà (ou en deçà) des occasions. Défense : buts évités par rapport aux
        # occasions concédées (gardien, défenseurs, maladresse adverse).
        "finition": bp - io_p, "buts_evites": io_c - bc,
        "tirs_pm": tirs / j, "cadres_pm": cadres / j, "tirs_contre_pm": tirs_c / j, "cadres_contre_pm": cadres_c / j,
        "precision": cadres / tirs if tirs else None,
        "conversion": bp / cadres if cadres else None,
        "conversion_adverse": bc / cadres_c if cadres_c else None,
        "part_des_tirs": tirs / (tirs + tirs_c) if tirs + tirs_c else None,
        "mi_temps": {"bp_1": int(mt["mt_bp"].sum()), "bc_1": int(mt["mt_bc"].sum()),
                     "bp_2": int((mt["bp"] - mt["mt_bp"]).sum()), "bc_2": int((mt["bc"] - mt["mt_bc"]).sum())}
        if len(mt) else None,
    }


def _match(r) -> dict:
    return {"match_id": r.match_id, "date": r.date, "journee": None if pd.isna(r.journee) else int(r.journee),
            "equipe": r.equipe, "adversaire": r.adversaire, "lieu": r.lieu,
            "score": f"{int(r.bp)}-{int(r.bc)}", "resultat": r.resultat,
            "io_pour": float(r.io_pour), "io_contre": float(r.io_contre)}


def construire(v_saison: pd.DataFrame, modele: ModeleIO | None) -> dict | None:
    """Fichier occasions.json de la saison : équipes, matchs remarquables, repères du championnat."""
    if modele is None:
        return None
    x = avec_io(v_saison, modele)
    if x.empty:
        return None
    equipes = sorted((_equipe(e, g) for e, g in x.groupby("equipe")), key=lambda d: -d["io_diff_pm"])
    x["ecart_io"] = x["io_pour"] - x["io_contre"]
    # Chaque match apparaît deux fois (une ligne par équipe) : on garde le point de vue du vainqueur ou du dominant.
    victoires = x[x["resultat"] == "V"].sort_values(["ecart_io", "date"])
    dominations = x[x["ecart_io"] > 0].sort_values(["ecart_io", "date"], ascending=[False, True])
    n_matchs = len(x) / 2
    return {
        "equipes": equipes,
        "victoires_heureuses": [_match(r) for r in victoires.head(N_MATCHS_REMARQUABLES).itertuples()
                                if r.ecart_io < 0],
        "dominations": [_match(r) for r in dominations.head(N_MATCHS_REMARQUABLES).itertuples()],
        "championnat": {
            "matchs": int(n_matchs),
            "buts_par_match": float(x["bp"].sum() / n_matchs),
            "io_par_match": float(x["io_pour"].sum() / n_matchs),
            "tirs_par_match": float(x["tirs"].sum() / n_matchs),
            "conversion": float(x["bp"].sum() / x["cadres"].sum()) if x["cadres"].sum() else None,
        },
        "modele": {"coef_cadre": modele.coef_cadre, "coef_non_cadre": modele.coef_non_cadre},
    }


def par_match(v_equipe: pd.DataFrame, modele: ModeleIO | None) -> list[dict]:
    """Buts et occasions match par match d'une équipe (ordre chronologique), pour les courbes cumulées."""
    if modele is None:
        return []
    x = avec_io(v_equipe, modele).sort_values("date")
    return [{"match_id": r.match_id, "journee": None if pd.isna(r.journee) else int(r.journee),
             "adversaire": r.adversaire, "bp": int(r.bp), "bc": int(r.bc),
             "io_pour": round(float(r.io_pour), 3), "io_contre": round(float(r.io_contre), 3)}
            for r in x.itertuples()]
