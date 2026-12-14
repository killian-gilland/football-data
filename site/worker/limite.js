// Limite de questions par visiteur et par jour, pour qu'un seul visiteur ne vide pas le quota gratuit de
// Workers AI (environ 90 questions par jour pour tout le site). Compteurs dans Workers KV, sous une clé
// tirée de l'adresse IP hachée (l'adresse elle-même n'est jamais stockée), effacés automatiquement après 2 jours.
// Le jour est celui de Workers AI : son quota repart à minuit UTC.

export const QUESTIONS_PAR_JOUR = 15;

async function hacher(texte) {
  const octets = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(texte));
  return [...new Uint8Array(octets)].slice(0, 16).map((o) => o.toString(16).padStart(2, "0")).join("");
}

/**
 * Où en est le visiteur : { ok, restantes, cle, deja }. Ne compte rien : la question n'est comptée (noterQuestion)
 * qu'une fois la réponse obtenue, pour qu'une panne ou le quota global ne coûtent rien au visiteur.
 * Sans stockage (KV absent, par exemple en local) ou sans adresse, la question passe toujours.
 * Le compteur n'est pas atomique (KV) : une rafale de requêtes simultanées peut le dépasser un peu, ce qui
 * reste acceptable pour une limite de confort.
 */
export async function etatLimite(kv, ip, maintenant = new Date(), max = QUESTIONS_PAR_JOUR) {
  if (!kv || !ip) return { ok: true, restantes: null, cle: null, deja: 0 };
  const jour = maintenant.toISOString().slice(0, 10);
  const cle = `q:${jour}:${await hacher(`${jour}|${ip}`)}`;
  const deja = Number(await kv.get(cle)) || 0;
  return { ok: deja < max, restantes: Math.max(0, max - deja), cle, deja };
}

/** Compte une question répondue (après etatLimite). */
export async function noterQuestion(kv, etat) {
  if (!kv || !etat?.cle) return;
  await kv.put(etat.cle, String(etat.deja + 1), { expirationTtl: 2 * 24 * 3600 });
}

/** Vérifie puis compte tout de suite (pratique pour les tests et les usages simples). */
export async function compterQuestion(kv, ip, maintenant = new Date(), max = QUESTIONS_PAR_JOUR) {
  const etat = await etatLimite(kv, ip, maintenant, max);
  if (!etat.ok) return { ok: false, restantes: 0 };
  await noterQuestion(kv, etat);
  return { ok: true, restantes: etat.restantes == null ? null : etat.restantes - 1 };
}

export const messageLimite = (max = QUESTIONS_PAR_JOUR) =>
  `Tu as posé tes ${max} questions du jour. Le chatbot sera de nouveau disponible pour toi demain (dans la nuit, à minuit UTC).`;
