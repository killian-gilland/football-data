// Données compactes lues par le chatbot (Worker /api/chat), générées au build sous /donnees-chat/.
// Un fichier par saison + un index. Format en tableaux (pas d'objets) pour rester léger : le Worker les met
// en texte avant de les donner au modèle. Les identifiants d'équipes sont ceux du site ; les noms sont dans l'index.
import { competitions, contexte, lire } from "./donnees.js";

const arrondi = (x, d = 2) => (x == null ? null : Math.round(x * 10 ** d) / 10 ** d);

export function cheminsChat() {
  return competitions().flatMap((m) =>
    [m.saison, ...(m.saisons_archives ?? [])].map((saison) => ({ params: { competition: m.competition.slug, saison } })),
  );
}

export function indexChat(slug) {
  const ctx = contexte(slug);
  const { meta } = ctx;
  const hist = ctx.lireGlobal("historique.json");
  return {
    competition: meta.competition.nom,
    slug,
    saison_courante: meta.saison,
    saisons: [meta.saison, ...[...(meta.saisons_archives ?? [])].reverse()],
    mis_a_jour: meta.mis_a_jour,
    equipes: Object.fromEntries(Object.entries(meta.equipes).map(([id, e]) => [id, [e.nom, e.court]])),
    // [saison, champion, points, deuxième, écart]
    palmares: (hist?.palmares ?? []).map((p) => [p.saison, p.champion, p.pts, p.deuxieme, p.ecart]),
    // [équipe, saisons, J, G, N, P, BP, BC, points] depuis 1993-94
    all_time: (hist?.all_time ?? []).slice(0, 25).map((a) => [a.equipe, a.saisons, a.j, a.g, a.n, a.p, a.bp, a.bc, a.pts]),
  };
}

export function saisonChat(slug, saison) {
  const courante = contexte(slug).meta.saison;
  const ctx = saison === courante ? contexte(slug) : contexte(slug, saison);
  const { meta } = ctx;
  const cl = ctx.lire("classement.json");
  const matchs = ctx.lire("matchs.json") ?? [];
  const sim = ctx.archive ? null : ctx.lire("simulation.json");
  const occ = ctx.lire("occasions.json");
  const j = ctx.lire("joueurs.json");
  const passeurs = j
    ? j.joueurs.filter((x) => x.passes > 0)
        .sort((a, b) => b.passes - a.passes || (a.rang_passeur ?? 999) - (b.rang_passeur ?? 999) || b.buts - a.buts)
    : [];
  return {
    saison,
    en_cours: !ctx.archive,
    journee: meta.journee_courante ?? null,
    derniere_journee: meta.derniere_journee ?? null,
    bareme_victoire: meta.bareme?.victoire ?? 3,
    zones: (meta.zones ?? []).map((z) => [z.nom, z.positions]),
    // [rang, équipe, J, G, N, P, BP, BC, diff, pts]
    classement: (cl?.lignes ?? []).map((l) => [l.rang, l.equipe, l.j, l.g, l.n, l.p, l.bp, l.bc, l.diff, l.pts]),
    // [journée, date, heure, dom, ext, score ou null, probas 1N2 du modèle ou null]
    matchs: matchs.map((m) => [m.journee == null ? null : Math.round(m.journee), m.date, m.heure ?? null, m.dom, m.ext,
      m.score ?? null, m.prediction?.p ? m.prediction.p.map((p) => arrondi(p)) : null]),
    // [équipe, points attendus, titre, top 3 (Ligue des champions), relégation directe] (saison en cours)
    chances: sim
      ? sim.equipes.map((e) => [e.equipe, arrondi(e.points_attendus, 1), arrondi(e.titre), arrondi(e.zones?.c1),
          arrondi(e.zones?.relegation)])
      : null,
    // [nom, équipe, buts, penalties, passes] : tous les buteurs (et passeurs sans but) de la saison
    joueurs: j ? j.joueurs.map((x) => [x.nom, x.equipe, x.buts, x.penalties, x.passes]) : null,
    // [nom, équipe, passes, chiffre officiel LFP ?] : classement des passeurs (top 15)
    passeurs: passeurs.slice(0, 15).map((x) => [x.nom, x.equipe, x.passes, !!x.passes_officielles]),
    // [équipe, occasions créées/match, concédées/match, finition (buts - occasions), buts évités]
    occasions: occ ? occ.equipes.map((o) => [o.equipe, arrondi(o.io_pour_pm), arrondi(o.io_contre_pm), arrondi(o.finition, 1),
      arrondi(o.buts_evites, 1)]) : null,
  };
}
