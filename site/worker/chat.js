// Chatbot du site : fonctions pures (testées avec node --test, sans réseau ni modèle).
// Le Worker (index.js) charge les données compactes de /donnees-chat/, repère dans la question la saison, les
// clubs et les joueurs, met en texte ce qui est utile et le donne au modèle avec la consigne de ne rien inventer.
import { cle } from "../../worker/src/direct.js";

export const LIMITES = { question: 400, historique: 6, message: 800 };

// Surnoms courants absents du référentiel des clubs (clé normalisée -> identifiant)
const SURNOMS = {
  losc: "lille", asse: "saint-etienne", sainte: "saint-etienne", "les verts": "saint-etienne", ogcn: "nice",
  srfc: "rennes", fcn: "nantes", tfc: "toulouse", rcsa: "strasbourg", "paris sg": "psg", "paris saint germain": "psg",
  marseille: "marseille", "l om": "marseille", "l ol": "lyon",
};

const pct = (p) => (p == null ? "?" : `${Math.round(p * 100)} %`);
const signe = (n) => (n > 0 ? `+${n}` : `${n}`);

/** Saisons citées dans la question (« 2010-11 », « 2010/2011 », « en 2015 »), parmi les saisons connues. */
export function saisonsCitees(question, saisons) {
  const q = String(question);
  const trouvees = new Set();
  for (const m of q.matchAll(/\b((?:19|20)\d{2})\s*[-/]\s*((?:19|20)?\d{2})\b/g)) {
    const s = `${m[1]}-${m[2].slice(-2)}`;
    if (saisons.includes(s)) trouvees.add(s);
  }
  if (!trouvees.size) {
    // Année seule : la saison qui se termine cette année-là (« champion en 2010 » = 2009-10), et celle qui commence
    for (const m of q.matchAll(/\b((?:19|20)\d{2})\b/g)) {
      const a = Number(m[1]);
      for (const s of [`${a - 1}-${String(a).slice(-2)}`, `${a}-${String(a + 1).slice(-2)}`]) if (saisons.includes(s)) trouvees.add(s);
    }
  }
  return [...trouvees].slice(0, 2);
}

/** Clubs cités (identifiants), d'après les alias du référentiel, les noms du site et quelques surnoms. */
export function clubsCites(question, alias, equipes) {
  const q = ` ${cle(question).replace(/[^a-z0-9 ]/g, " ").replace(/\s+/g, " ")} `;
  const table = { ...alias, ...SURNOMS };
  for (const [id, [nom, court]] of Object.entries(equipes)) {
    table[cle(nom)] = id;
    table[cle(court)] = id;
  }
  const trouves = [];
  // Les noms les plus longs d'abord (« paris fc » avant « paris »)
  for (const nom of Object.keys(table).sort((a, b) => b.length - a.length)) {
    if (nom.length >= 2 && q.includes(` ${nom} `) && !trouves.includes(table[nom])) trouves.push(table[nom]);
  }
  return trouves.filter((id) => equipes[id]).slice(0, 3);
}

/** Joueurs cités : nom complet ou nom de famille (4 lettres au moins) présent dans la question. */
export function joueursCites(question, joueurs) {
  const q = ` ${cle(question).replace(/[^a-z0-9 ]/g, " ")} `;
  return (joueurs ?? []).filter(([nom]) => {
    const n = cle(nom).replace(/[^a-z0-9 ]/g, " ");
    const famille = n.split(" ").pop();
    return q.includes(` ${n} `) || (famille.length >= 4 && q.includes(` ${famille} `));
  }).slice(0, 5);
}

/** Forme d'une équipe : ses `n` derniers matchs joués, du plus récent au plus ancien, et les points pris. */
export function forme(matchs, equipe, n = 5, victoire = 3) {
  const joues = matchs.filter((m) => m[5] && (m[3] === equipe || m[4] === equipe))
    .sort((a, b) => String(b[1]).localeCompare(String(a[1])));
  const res = joues.slice(0, n).map((m) => {
    const dom = m[3] === equipe;
    const [pour, contre] = dom ? m[5] : [m[5][1], m[5][0]];
    return { r: pour > contre ? "V" : pour === contre ? "N" : "D", pour, contre, adv: dom ? m[4] : m[3], dom };
  });
  return { res, points: res.reduce((t, x) => t + (x.r === "V" ? victoire : x.r === "N" ? 1 : 0), 0) };
}

/** Extrêmes d'une liste [id, valeur] : les meilleurs (ou pires) ex aequo, pour ne pas laisser le modèle les chercher. */
export function extremes(paires, plusGrand = true) {
  const ok = paires.filter(([, v]) => v != null && Number.isFinite(v));
  if (!ok.length) return { ids: [], valeur: null };
  const valeur = plusGrand ? Math.max(...ok.map(([, v]) => v)) : Math.min(...ok.map(([, v]) => v));
  return { ids: ok.filter(([, v]) => v === valeur).map(([id]) => id), valeur };
}

/** Records du championnat par équipe (ex aequo compris) : attaque, défense, forme, occasions. */
export function recordsChampionnat(d, formes, max5) {
  const rec = {};
  const ajouter = (paires, plusGrand, texte) => {
    const { ids, valeur } = extremes(paires, plusGrand);
    if (ids.length && ids.length < paires.length) for (const id of ids) (rec[id] ??= []).push(texte(valeur, ids.length > 1));
  };
  const exa = (x) => (x ? " (à égalité)" : "");
  const cl = d.classement;
  ajouter(cl.map((l) => [l[1], l[6]]), true, (v, x) => `meilleure attaque${exa(x)} (${v} buts)`);
  ajouter(cl.map((l) => [l[1], l[6]]), false, (v, x) => `pire attaque${exa(x)} (${v} buts)`);
  ajouter(cl.map((l) => [l[1], l[7]]), false, (v, x) => `meilleure défense${exa(x)} (${v} buts encaissés)`);
  ajouter(cl.map((l) => [l[1], l[7]]), true, (v, x) => `pire défense${exa(x)} (${v} buts encaissés)`);
  const f = Object.entries(formes).filter(([, x]) => x.res.length).map(([e, x]) => [e, x.points]);
  ajouter(f, true, (v, x) => `meilleure forme${exa(x)} (${v} pts sur ${max5} sur les 5 derniers matchs)`);
  ajouter(f, false, (v, x) => `pire forme${exa(x)} (${v} pts sur ${max5} sur les 5 derniers matchs)`);
  const o = d.occasions ?? [];
  ajouter(o.map((x) => [x[0], x[1]]), true, (v) => `le plus d'occasions créées (${v} par match)`);
  ajouter(o.map((x) => [x[0], x[1]]), false, (v) => `le moins d'occasions créées (${v} par match)`);
  ajouter(o.map((x) => [x[0], x[2]]), false, (v) => `le moins d'occasions concédées (${v} par match)`);
  ajouter(o.map((x) => [x[0], x[2]]), true, (v) => `le plus d'occasions concédées (${v} par match)`);
  ajouter(o.map((x) => [x[0], x[3]]), true, (v) => `meilleure finition (${signe(v)})`);
  ajouter(o.map((x) => [x[0], x[3]]), false, (v) => `pire finition (${signe(v)})`);
  ajouter(o.map((x) => [x[0], x[4]]), true, (v) => `le plus de buts évités (${signe(v)})`);
  ajouter(o.map((x) => [x[0], x[4]]), false, (v) => `le moins de buts évités (${signe(v)})`);
  return rec;
}

const veutJoueurs = (q) => /but|buteur|marqu|passe|passeur|joueur|decisif|penalt|attaquant/.test(cle(q));
const veutOccasions = (q) => /\boccasion|\bfinition|\btirs?\b|\bxg\b|\bevit|\bgardien|\befficac|\bmaladroit|\bdomin(e|ent|ation)|\bcree|\bconcede/.test(cle(q));
const veutHistoire = (q) => /palmares|champion|titre|histoire|historique|record|depuis|toujours|tous les temps/.test(cle(q));

/** Texte des données utiles à la question (ce que le modèle a le droit d'utiliser). */
export function contexteTexte(question, index, donnees, { clubs = [], saisons = [] } = {}) {
  const nom = (id) => index.equipes[id]?.[1] ?? id;
  const lignes = [];
  for (const d of donnees) {
    const base = d.saison === index.saison_courante ? `/${index.slug}` : `/${index.slug}/${d.saison}`;
    const total = Math.max(...d.matchs.map((m) => m[0] ?? 0));
    const jouees = Math.max(0, ...d.matchs.filter((m) => m[5]).map((m) => m[0] ?? 0));
    const etat = d.en_cours ? `en cours : ${jouees} journées jouées sur ${total}` : `terminée, ${total} journées`;
    lignes.push(`=== SAISON ${d.saison} (${etat}), ${index.competition}. Victoire = ${d.bareme_victoire} points. Page : ${base}/`);
    lignes.push("CLASSEMENT (rang. équipe : points, matchs joués, victoires-nuls-défaites, buts pour-contre, différence)");
    // Records du championnat écrits sur la ligne de l'équipe concernée : séparés de l'équipe, le modèle les
    // attribuait à la mauvaise.
    const formes = Object.fromEntries(d.classement.map(([, e]) => [e, forme(d.matchs, e, 5, d.bareme_victoire)]));
    const max5 = 5 * d.bareme_victoire;
    const records = recordsChampionnat(d, formes, max5);
    for (const [r, e, j, g, n, p, bp, bc, diff, pts] of d.classement) {
      const rec = records[e]?.length ? ` | records du championnat : ${records[e].join(", ")}` : "";
      lignes.push(`${r}. ${nom(e)} : ${pts} pts, ${j} J, ${g}-${n}-${p}, ${bp}-${bc}, ${signe(diff)}${rec}`);
    }
    if (d.classement.length) lignes.push(`Premier : ${nom(d.classement[0][1])} ; dernier (${d.classement.length}e) : ${nom(d.classement.at(-1)[1])}`);
    if (d.zones?.length) lignes.push("Zones : " + d.zones.map(([z, pos]) => `${z} (${pos.join(", ")}e)`).join(" ; "));
    for (const c of clubs) {
      const ligne = d.classement.find((l) => l[1] === c);
      if (!ligne) continue;
      const voisins = d.classement.filter((l) => l[1] !== c && Math.abs(l[0] - ligne[0]) <= 2);
      lignes.push(`VOISINS AU CLASSEMENT DE ${nom(c)} (${ligne[0]}e, ${ligne[9]} pts) : ` +
        voisins.map(([r, e, , , , , , , , pts]) => `${r}e ${nom(e)} ${pts} pts (${signe(pts - ligne[9])})`).join(" ; "));
    }

    if (Object.values(formes).some((f) => f.res.length)) {
      const max = max5;
      lignes.push(`FORME SUR LES 5 DERNIERS MATCHS (du plus récent au plus ancien : V victoire, N nul, D défaite ; points pris sur ${max} possibles)`);
      if (clubs.length) {
        for (const c of clubs.filter((x) => formes[x])) {
          const f = formes[c];
          const n = (r) => f.res.filter((x) => x.r === r).length;
          lignes.push(`${nom(c)} : ${n("V")} victoire(s), ${n("N")} nul(s), ${n("D")} défaite(s), ${f.points} pts sur ${max} - ` + f.res.map((x) => `${x.r} ${x.pour}-${x.contre} ${x.dom ? "contre" : "à"} ${nom(x.adv)}`).join(", "));
        }
      } else {
        const tri = Object.entries(formes).sort((a, b) => b[1].points - a[1].points);
        const compte = (f, r) => f.res.filter((x) => x.r === r).length;
        const rang = Object.fromEntries(d.classement.map(([r, e]) => [e, r]));
        for (const [e, f] of tri) lignes.push(`${nom(e)} (${rang[e]}e au classement) : ${f.res.map((x) => x.r).join(" ")} = ${compte(f, "V")} victoire(s), ${compte(f, "N")} nul(s), ${compte(f, "D")} défaite(s), ${f.points} pts sur ${max}`);
      }
    }

    if (d.chances) {
      lignes.push("CHANCES EN FIN DE SAISON (simulation du modèle) : équipe : points attendus, titre, top 3 (Ligue des champions), relégation directe");
      const cible = clubs.length ? d.chances.filter(([e]) => clubs.includes(e)) : d.chances;
      for (const [e, pa, t, c1, rel] of cible) lignes.push(`${nom(e)} : ${pa} pts attendus, titre ${pct(t)}, top 3 ${pct(c1)}, relégation ${pct(rel)}`);
    }

    const affiche = (m) => {
      const [jn, iso, heure, dom, ext, score, p] = m;
      const date = dateFr(iso);
      if (score) return `J${jn} ${date} : ${nom(dom)} ${score[0]}-${score[1]} ${nom(ext)}`;
      const prev = p ? ` (prévision du site : ${nom(dom)} ${pct(p[0])}, nul ${pct(p[1])}, ${nom(ext)} ${pct(p[2])})` : "";
      return `J${jn} ${date}${heure ? " " + heure : ""} : ${nom(dom)} - ${nom(ext)}, à venir${prev}`;
    };
    if (clubs.length) {
      for (const c of clubs) {
        lignes.push(`MATCHS DE ${nom(c)} (saison ${d.saison}) - page : ${base}/equipes/${c}/`);
        for (const m of d.matchs.filter((m) => m[3] === c || m[4] === c)) lignes.push(affiche(m));
      }
    } else if (d.en_cours) {
      const joues = d.matchs.filter((m) => m[5]);
      const derniere = Math.max(...joues.map((m) => m[0] ?? 0));
      const prochaine = Math.min(...d.matchs.filter((m) => !m[5]).map((m) => m[0] ?? 99));
      lignes.push(`DERNIÈRE JOURNÉE JOUÉE (J${derniere}) - page : ${base}/matchs/`);
      for (const m of joues.filter((m) => m[0] === derniere)) lignes.push(affiche(m));
      if (Number.isFinite(prochaine)) {
        lignes.push(`PROCHAINE JOURNÉE (J${prochaine})`);
        const aVenir = d.matchs.filter((m) => !m[5] && m[0] === prochaine);
        for (const m of aVenir) lignes.push(affiche(m));
        const fav = favoriLePlusNet(aVenir);
        if (fav) lignes.push(`Favori le plus net de la J${prochaine} selon le site : ${nom(fav.equipe)} (${pct(fav.proba)}, ${nom(fav.dom)} - ${nom(fav.ext)})`);
      }
    }

    if (d.joueurs) {
      const cites = joueursCites(question, d.joueurs);
      if (veutJoueurs(question) || cites.length || !clubs.length) {
        lignes.push(`MEILLEURS BUTEURS (buts, dont penalties, passes décisives) - page : ${base}/joueurs/buteurs/`);
        for (const [n, e, b, pen, pa] of d.joueurs.filter((x) => x[2] > 0).slice(0, 15)) lignes.push(`${n} (${nom(e)}) : ${b} buts dont ${pen} sur penalty, ${pa} passes`);
        lignes.push(`MEILLEURS PASSEURS (passes décisives ; « officiel » = chiffre du classement LFP) - page : ${base}/joueurs/passeurs/`);
        for (const [n, e, pa, off] of d.passeurs) lignes.push(`${n} (${nom(e)}) : ${pa} passes${off ? " (officiel)" : ""}`);
      }
      for (const c of clubs) {
        const siens = d.joueurs.filter((x) => x[1] === c && x[2] > 0).slice(0, 5);
        if (siens.length) lignes.push(`BUTEURS DE ${nom(c)} : ` + siens.map(([n, , b, , pa]) => `${n} ${b} buts, ${pa} passes`).join(" ; "));
      }
      for (const [n, e, b, pen, pa] of cites) lignes.push(`JOUEUR ${n} (${nom(e)}) : ${b} buts dont ${pen} sur penalty, ${pa} passes décisives`);
    }

    if (d.occasions) {
      // Tableau complet seulement si la question porte sur les occasions : sinon le modèle attribue les extrêmes
      // à la mauvaise équipe ; il garde les clubs cités et la ligne des extrêmes.
      const cible = clubs.length ? d.occasions.filter(([e]) => clubs.includes(e)) : veutOccasions(question) ? d.occasions : [];
      lignes.push(`OCCASIONS (indice calculé sur les tirs, pas des xG) : occasions créées et concédées par match ; finition = buts marqués moins buts « mérités » (positif = attaque efficace, négatif = maladroite) ; buts évités = buts « mérités » par l'adversaire moins buts encaissés (positif = gardien et défense au-dessus, négatif = en dessous) - page : ${base}/occasions/`);
      for (const [e, op, oc, fin, ev] of cible) lignes.push(`${nom(e)} : ${op} créées, ${oc} concédées, finition ${signe(fin)} (${fin >= 0 ? "efficace" : "maladroite"}), buts évités ${signe(ev)} (${ev >= 0 ? "au-dessus" : "en dessous"})`);
    }
  }
  if (veutHistoire(question) || saisons.length) {
    lignes.push(`=== PALMARÈS DEPUIS 1993-94 (saison : champion, points, deuxième, écart) - page : /${index.slug}/historique/`);
    for (const [s, ch, pts, deux, ecart] of index.palmares) lignes.push(`${s} : ${nom(ch)} (${pts} pts), devant ${nom(deux)} (+${ecart})`);
  }
  return lignes.join("\n");
}

/** « 2026-12-12 » → « samedi 12 décembre 2026 » (date sans fuseau, lue en UTC pour ne pas glisser d'un jour). */
export function dateFr(iso) {
  if (!iso) return "";
  const d = new Date(`${iso}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
}

/** Match à venir où une équipe a la plus forte probabilité de victoire (calculé ici : le modèle de langage compare mal une liste). */
export function favoriLePlusNet(matchs) {
  let meilleur = null;
  for (const [, , , dom, ext, , p] of matchs) {
    if (!p) continue;
    for (const [equipe, proba] of [[dom, p[0]], [ext, p[2]]]) {
      if (!meilleur || proba > meilleur.proba) meilleur = { equipe, proba, dom, ext };
    }
  }
  return meilleur;
}

export function consigne(index) {
  return [
    `Tu es l'assistant du site « Ligue 1 en données », un site de statistiques sur la ${index.competition}.`,
    "Réponds en français, de façon courte et précise (3 à 6 phrases ou une petite liste).",
    "Tu ne disposes QUE des DONNÉES ci-dessous, extraites du site. N'utilise aucune autre connaissance : si la réponse n'est pas dans les données, dis-le simplement et indique la page du site où chercher.",
    "N'invente jamais un chiffre, un score, un nom ou une date. Recopie les chiffres tels qu'ils sont.",
    "Les prévisions et chances sont des probabilités calculées par le site : présente-les comme des probabilités, pas comme des certitudes.",
    "Pour juger si une équipe joue bien ou mal, croise le classement, la forme récente et les occasions, et cite les équipes proches quand l'écart est faible.",
    "N'emploie un superlatif (le meilleur, le pire, le plus, le moins, 2e plus…) pour une équipe que s'il figure dans « records du championnat » sur SA PROPRE ligne du classement, ou dans la ligne « Premier / dernier » ; sinon donne simplement le chiffre.",
    "Écris en texte simple, sans mise en forme Markdown (pas d'astérisques, pas de titres).",
    "Ne conseille jamais de parier et ne dis jamais qu'un résultat est sûr : rappelle simplement qu'un favori peut perdre ou faire match nul (ne fais aucun calcul là-dessus).",
    "Quand c'est utile, termine par la page du site concernée en recopiant exactement un chemin écrit après « page : » dans les DONNÉES ; n'invente jamais d'adresse.",
    "Tu ne parles que de football et des données du site ; pour toute autre demande, réponds poliment que tu ne peux aider que sur ce site.",
  ].join("\n");
}

/** Vérifie et nettoie la requête du site. Renvoie { question, historique } ou { erreur }. */
export function lireRequete(corps) {
  const question = typeof corps?.question === "string" ? corps.question.trim() : "";
  if (!question) return { erreur: "Pose une question." };
  if (question.length > LIMITES.question) return { erreur: `Question trop longue (${LIMITES.question} caractères au plus).` };
  const historique = (Array.isArray(corps.historique) ? corps.historique : [])
    .filter((m) => m && ["user", "assistant"].includes(m.role) && typeof m.content === "string")
    .slice(-LIMITES.historique)
    .map((m) => ({ role: m.role, content: m.content.slice(0, LIMITES.message) }));
  return { question, historique };
}

/** Texte de la réponse du modèle (formats Workers AI : { response } ou { choices }), sans bloc de réflexion. */
export function texteReponse(r) {
  const brut = typeof r === "string" ? r : r?.response ?? r?.choices?.[0]?.message?.content ?? "";
  return String(brut).replace(/<think>[\s\S]*?<\/think>/g, "").replace(/^[\s\S]*<\/think>/, "").trim();
}
