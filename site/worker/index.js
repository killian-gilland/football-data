// Worker du site : sert les fichiers statiques (dist d'Astro) et répond au chatbot sur POST /api/chat.
// Le modèle tourne sur Workers AI (offre gratuite : 10 000 neurones par jour ; au-delà, erreur jusqu'au
// lendemain, rien n'est facturé sur l'offre gratuite). Modèle réglable par la variable MODELE_CHAT.
import alias from "../../worker/src/alias.json";
import { clubsCites, consigne, contexteTexte, lireRequete, saisonsCitees, texteReponse } from "./chat.js";
import { etatLimite, messageLimite, noterQuestion, QUESTIONS_PAR_JOUR } from "./limite.js";

const MODELE = "@cf/mistralai/mistral-small-3.1-24b-instruct";
const SLUG = "ligue-1";
const memoire = new Map(); // données déjà lues par cette instance du Worker

async function lireDonnees(env, origine, chemin) {
  if (!memoire.has(chemin)) {
    const r = await env.ASSETS.fetch(new Request(`${origine}/donnees-chat/${SLUG}/${chemin}`));
    if (!r.ok) throw new Error(`données introuvables : ${chemin}`);
    memoire.set(chemin, await r.json());
  }
  return memoire.get(chemin);
}

const json = (corps, statut = 200) =>
  new Response(JSON.stringify(corps), { status: statut, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });

async function repondre(request, env) {
  let corps;
  try {
    corps = await request.json();
  } catch {
    return json({ erreur: "Requête illisible." }, 400);
  }
  const req = lireRequete(corps);
  if (req.erreur) return json({ erreur: req.erreur }, 400);

  // Limite réglable par la variable LIMITE_QUESTIONS (questions par visiteur et par jour)
  const max = Number(env.LIMITE_QUESTIONS) || QUESTIONS_PAR_JOUR;
  const limite = await etatLimite(env.LIMITES, request.headers.get("CF-Connecting-IP"), new Date(), max);
  if (!limite.ok) return json({ erreur: messageLimite(max) }, 429);

  const origine = new URL(request.url).origin;
  const index = await lireDonnees(env, origine, "index.json");
  const saisons = saisonsCitees(req.question, index.saisons);
  // Questions de suite (« et l'OM ? ») : on cherche aussi les clubs et saisons dans la dernière question posée
  const precedente = [...req.historique].reverse().find((m) => m.role === "user")?.content ?? "";
  const clubs = clubsCites(req.question, alias, index.equipes);
  const clubsSuite = clubs.length ? clubs : clubsCites(precedente, alias, index.equipes);
  const saisonsSuite = saisons.length ? saisons : saisonsCitees(precedente, index.saisons);
  const aLire = saisonsSuite.length ? saisonsSuite : [index.saison_courante];
  const donnees = await Promise.all(aLire.map((s) => lireDonnees(env, origine, `${s}.json`)));
  const contexte = contexteTexte(req.question, index, donnees, { clubs: clubsSuite, saisons: saisonsSuite });

  const modele = env.MODELE_CHAT || MODELE;
  const messages = [
    { role: "system", content: `${consigne(index)}\n\nDONNÉES (mises à jour le ${index.mis_a_jour ?? "?"}) :\n${contexte}` },
    ...req.historique,
    // Modèles Qwen3 : « /no_think » les fait répondre sans passage de réflexion (plus rapide, moins de neurones)
    { role: "user", content: /qwen3/.test(modele) ? `${req.question} /no_think` : req.question },
  ];
  try {
    const r = await env.AI.run(modele, { messages, max_tokens: 600, temperature: 0.2 });
    const reponse = texteReponse(r);
    await noterQuestion(env.LIMITES, limite); // comptée seulement une fois répondue
    // Nombre de jetons consommés (sert à suivre le coût en neurones), quand le modèle le donne
    return json({ reponse: reponse || "Je n'ai pas réussi à formuler de réponse. Reformule ta question ?", usage: r?.usage ?? null });
  } catch (e) {
    console.error("Workers AI :", e?.message ?? e);
    const quota = /limit|quota|neuron|429|4006/i.test(String(e?.message ?? e));
    return json({
      erreur: quota
        ? "Le chatbot a atteint son quota gratuit du jour. Il sera de retour demain."
        : "Le chatbot est momentanément indisponible. Réessaie dans un instant.",
    }, quota ? 429 : 503);
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/api/chat") {
      if (request.method !== "POST") return json({ erreur: "Utilisez POST." }, 405);
      try {
        return await repondre(request, env);
      } catch (e) {
        return json({ erreur: "Erreur interne du chatbot." }, 500);
      }
    }
    return env.ASSETS.fetch(request);
  },
};
