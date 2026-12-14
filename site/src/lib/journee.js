// Calculs de la page « Journée » (fonctions pures, testées avec node --test).

/** Numéros de journée présents dans les matchs, dans l'ordre. */
export function journeesDe(matchs) {
  return [...new Set(matchs.map((m) => Math.round(m.journee ?? 0)).filter((j) => j > 0))].sort((a, b) => a - b);
}

const issueDe = (m) => (m.score[0] > m.score[1] ? 0 : m.score[0] === m.score[1] ? 1 : 2);

/**
 * Bilan des matchs joués d'une journée : buts, issues, plus large succès, réussite des prévisions, surprise.
 * `tousJoues` : tous les matchs joués de la saison (pour la moyenne de buts de la saison).
 */
export function bilanJournee(joues, tousJoues, court = (x) => x) {
  const buts = joues.reduce((t, m) => t + m.score[0] + m.score[1], 0);
  const butsSaison = tousJoues.reduce((t, m) => t + m.score[0] + m.score[1], 0);
  const issues = joues.map(issueDe);
  const large = [...joues].sort((a, b) =>
    Math.abs(b.score[0] - b.score[1]) - Math.abs(a.score[0] - a.score[1]) || (b.score[0] + b.score[1]) - (a.score[0] + a.score[1]))[0];
  const avecPred = joues.filter((m) => m.prediction?.p?.length === 3);
  let justes = 0;
  let surprise = null;
  for (const m of avecPred) {
    const p = m.prediction.p;
    const i = issueDe(m);
    if (p.indexOf(Math.max(...p)) === i) justes++;
    if (!surprise || p[i] < surprise.p) surprise = { m, p: p[i], i };
  }
  // Une « surprise » seulement si l'issue était vraiment peu probable
  if (surprise && surprise.p >= 0.3) surprise = null;
  if (surprise) {
    surprise.issue = surprise.i === 1 ? "un match nul" : `la victoire ${surprise.i === 0 ? "de " + court(surprise.m.dom) : "de " + court(surprise.m.ext)}`;
  }
  return {
    n: joues.length,
    buts,
    moyenne: joues.length ? buts / joues.length : null,
    moyenneSaison: tousJoues.length ? butsSaison / tousJoues.length : null,
    victoiresDom: issues.filter((i) => i === 0).length,
    nuls: issues.filter((i) => i === 1).length,
    victoiresExt: issues.filter((i) => i === 2).length,
    large: large && large.score[0] !== large.score[1] ? large : null,
    prevus: avecPred.length,
    justes,
    surprise,
  };
}

/**
 * Classement après la journée `j`, lu dans evolution.json (rangs et points calculés par le pipeline, avec les
 * vrais critères de départage). Renvoie { lignes: [{rang, equipe, points}], rangDe } ou null.
 */
export function classementApres(evolution, j) {
  if (!evolution || j == null) return null;
  const k = evolution.journees.indexOf(j);
  if (k < 0) return null;
  const lignes = evolution.equipes
    .filter((e) => e.rangs[k] != null)
    .map((e) => ({ rang: e.rangs[k], equipe: e.equipe, points: e.points[k] }))
    .sort((a, b) => a.rang - b.rang);
  return { lignes, rangDe: Object.fromEntries(lignes.map((l) => [l.equipe, l])) };
}
