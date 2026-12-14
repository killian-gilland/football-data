// Lecture des JSON produits par le pipeline Python (au moment du build uniquement).
import fs from "node:fs";
import path from "node:path";

const RACINE = path.join(process.cwd(), "src", "donnees");
const cache = new Map();

export function lire(cid, fichier) {
  const cle = `${cid}/${fichier}`;
  if (!cache.has(cle)) {
    const chemin = path.join(RACINE, cid, fichier);
    cache.set(cle, fs.existsSync(chemin) ? JSON.parse(fs.readFileSync(chemin, "utf-8")) : null);
  }
  return cache.get(cle);
}

/** Compétitions disponibles (un dossier par compétition dans src/donnees). */
export function competitions() {
  if (!fs.existsSync(RACINE)) return [];
  return fs
    .readdirSync(RACINE, { withFileTypes: true })
    .filter((d) => d.isDirectory() && !d.name.startsWith("."))
    .map((d) => lire(d.name, "meta.json"))
    .filter(Boolean);
}

export function parSlug(slug) {
  const meta = competitions().find((m) => m.competition.slug === slug);
  if (!meta) throw new Error(`Compétition inconnue : ${slug}`);
  return meta;
}

/** Contexte commun à toutes les pages d'une compétition. */
/** Saison codée dans un identifiant de match (« 2425-psg-om » -> « 2024-25 »). */
function saisonDuMatch(id) {
  const c = String(id).slice(0, 4);
  if (!/^\d{4}$/.test(c)) return null;
  const debut = (Number(c.slice(0, 2)) >= 90 ? 1900 : 2000) + Number(c.slice(0, 2));
  return `${debut}-${c.slice(2)}`;
}

/**
 * Contexte d'une page : saison en cours (saison = null) ou saison terminée (« 2024-25 »).
 * Les deux exposent la même interface ; ctx.archive dit si l'on est sur une saison passée.
 * Les fichiers d'une saison passée sont dans <compétition>/saisons/<saison>/.
 */
export function contexte(slug, saison = null) {
  const principal = parSlug(slug);
  const cid = principal.competition.id;
  const archive = !!saison && saison !== principal.saison;
  const dossier = archive ? `saisons/${saison}/` : "";
  const lireS = (f) => lire(cid, dossier + f);
  const metaSaison = archive ? lireS("meta.json") : principal;
  if (!metaSaison) throw new Error(`Saison inconnue : ${saison}`);
  // Noms, logos et couleurs : toujours ceux du référentiel courant (le même club garde le même nom partout)
  const meta = archive
    ? { ...metaSaison, equipes: { ...metaSaison.equipes, ...principal.equipes }, saisons_archives: principal.saisons_archives ?? [] }
    : principal;
  const prefixe = archive ? `/${slug}/${saison}` : `/${slug}`;
  const archives = new Set(principal.saisons_archives ?? []);
  const lienSaison = (s) => (s === principal.saison ? `/${slug}` : archives.has(s) ? `/${slug}/${s}` : null);
  // Photos des joueurs (Wikimedia Commons) : une table pour toute la compétition, toutes saisons confondues
  const photos = lire(cid, "photos.json") || {};
  const matchs = lireS("matchs.json") || [];
  const parId = Object.fromEntries(matchs.map((m) => [m.id, m]));
  const enjeux = archive ? {} : lireS("simulation.json")?.enjeux ?? {};
  // « Gros enjeu » : les 3 matchs les plus décisifs de chaque journée (importance d'au moins 10 points)
  const grosEnjeux = new Set();
  const parJournee = {};
  for (const m of matchs) if (enjeux[m.id]) (parJournee[m.journee] ??= []).push(m.id);
  for (const ids of Object.values(parJournee)) {
    ids.sort((a, b) => enjeux[b].importance - enjeux[a].importance);
    ids.slice(0, 3).filter((id) => enjeux[id].importance >= 0.1).forEach((id) => grosEnjeux.add(id));
  }
  return {
    meta,
    principal,
    cid,
    archive,
    saison: meta.saison,
    saisonEnCours: principal.saison,
    prefixe,
    enjeux,
    grosEnjeux,
    slug,
    matchs,
    parId,
    nom: (id) => meta.equipes[id]?.nom ?? id,
    court: (id) => meta.equipes[id]?.court ?? id,
    logo: (id) => meta.equipes[id]?.logo ?? null,
    /** Photo d'un joueur de joueurs.json ({src, auteur, licence, licence_url, page}) ou null. */
    photo: (j) => photos[j.id != null ? String(j.id) : `nom:${j.nom}`] ?? null,
    couleur: (id) => [meta.equipes[id]?.couleur, meta.equipes[id]?.couleur2].find(lisible) ?? null,
    /** Page de l'équipe pour cette saison. */
    lienEquipe: (id) => `${prefixe}/equipes/${id}/`,
    /** Page du club toutes saisons confondues (historique, confrontations). */
    lienClub: (id) => `/${slug}/equipes/${id}/`,
    /** Un match de n'importe quelle saison (les confrontations passées pointent vers leur saison). */
    lienMatch: (id) => {
      if (parId[id]) return `${prefixe}/matchs/${id}/`;
      const base = lienSaison(saisonDuMatch(id));
      return base ? `${base}/matchs/${id}/` : null;
    },
    lienSaison,
    lire: lireS,
    /** Fichiers communs à toutes les saisons (historique, backtest, journal). */
    lireGlobal: (f) => lire(cid, f),
  };
}

/** Chemins des pages de saisons passées : [{ competition, saison }]. */
export function cheminsSaisons() {
  return competitions().flatMap((m) => (m.saisons_archives ?? []).map((s) => ({ params: { competition: m.competition.slug, saison: s } })));
}

export function chemins() {
  return competitions().map((m) => ({ params: { competition: m.competition.slug } }));
}

// ---------- Formatage (français) ----------
const nf = (d) => new Intl.NumberFormat("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
export const fmt = {
  num: (x, d = 1) => (x == null ? "—" : nf(d).format(x)),
  ent: (x) => (x == null ? "—" : nf(0).format(x)),
  pct: (x, d = 0) => {
    if (x == null) return "—";
    if (x > 0 && x < 0.005 && d === 0) return "< 1 %";
    if (x < 1 && x > 0.995 && d === 0) return "> 99 %";
    return `${nf(d).format(x * 100)} %`;
  },
  signe: (x, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${nf(d).format(Math.abs(x))}`),
  date: (iso) =>
    iso ? new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }) : "—",
  dateLongue: (iso) =>
    iso
      ? new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" })
      : "—",
  majuscule: (s) => (s ? s[0].toUpperCase() + s.slice(1) : s),
  /** « 1re », « 2e », « 14e » (journées). */
  ordinal: (n) => (n === 1 ? "1re" : `${n}e`),
};

export const LIBELLES_ZONES = {
  c1: "Ligue des champions",
  c1q: "Ligue des champions (qualif.)",
  c3: "Ligue Europa",
  c4: "Ligue Conférence",
  barrage: "Barrage",
  relegation: "Relégation",
};

export const LIBELLES_MODELES = {
  dixon_coles: "Dixon-Coles",
  // Modèle des prédictions publiées jusqu'au 1er décembre 2026 (journal public)
  ensemble: "Moyenne Elo + Dixon-Coles",
  naif: "Référence naïve",
  marche: "Bookmakers (avant-match)",
  cloture: "Bookmakers (clôture)",
};

// ---------- « Ce qui se joue » ----------
export const LIBELLES_GROUPES = {
  titre: "chances de titre",
  c1: "chances de Ligue des champions",
  europe: "chances de coupe d'Europe",
  danger: "risque de zone rouge (barrage ou relégation)",
  relegation: "risque de relégation directe",
};
export const LIBELLES_GROUPES_COURTS = {
  titre: "Titre", c1: "Ligue des champions", europe: "Coupe d'Europe", danger: "Zone rouge", relegation: "Relégation directe",
};

/** Le plus gros écart en jeu pour un match : quelle équipe, quel objectif, entre victoire et défaite. */
export function principalEnjeu(e, m) {
  if (!e) return null;
  let meilleur = null;
  for (const cote of ["dom", "ext"]) {
    for (const [g, vals] of Object.entries(e[cote])) {
      if (g === "points" || !vals) continue;
      const [v, n, d] = cote === "dom" ? vals : [vals[2], vals[1], vals[0]];
      if (v == null || d == null) continue;
      const ecart = Math.abs(v - d);
      if (!meilleur || ecart > meilleur.ecart) meilleur = { cote, equipe: m[cote], groupe: g, victoire: v, nul: n, defaite: d, ecart };
    }
  }
  return meilleur;
}

export function phraseEnjeu(p, court) {
  if (!p) return "";
  const lib = LIBELLES_GROUPES[p.groupe];
  return `${court(p.equipe)} : ${lib} de ${fmt.pct(p.victoire)} en cas de victoire, ${fmt.pct(p.defaite)} en cas de défaite.`;
}

// ---------- Couleurs des clubs ----------
const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
function luminance(h) {
  const [r, g, b] = rgb(h).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
// Une couleur trop claire (blanc, gris clair) ou trop sombre (noir) disparaît sur l'un des deux thèmes : on l'écarte.
const lisible = (h) => !!h && luminance(h) > 0.03 && luminance(h) < 0.6;
