// node --test site/worker/test
import assert from "node:assert/strict";
import { test } from "node:test";
import { clubsCites, contexteTexte, joueursCites, lireRequete, saisonsCitees, texteReponse } from "../chat.js";

const SAISONS = ["2026-27", "2025-26", "2009-10", "2010-11"];
const EQUIPES = { marseille: ["Olympique de Marseille", "OM"], psg: ["Paris Saint-Germain", "PSG"], "paris-fc": ["Paris FC", "Paris FC"], lens: ["RC Lens", "RC Lens"] };
const ALIAS = { om: "marseille", psg: "psg", "paris fc": "paris-fc", lens: "lens" };

test("saisons citées", () => {
  assert.deepEqual(saisonsCitees("Qui était champion en 2010-11 ?", SAISONS), ["2010-11"]);
  assert.deepEqual(saisonsCitees("classement 2010/2011", SAISONS), ["2010-11"]);
  assert.deepEqual(saisonsCitees("champion en 2010", SAISONS), ["2009-10", "2010-11"]);
  assert.deepEqual(saisonsCitees("Qui va gagner ce soir ?", SAISONS), []);
});

test("clubs cités : alias, surnoms, noms longs avant courts", () => {
  assert.deepEqual(clubsCites("L'OM peut-il finir devant le PSG ?", ALIAS, EQUIPES), ["marseille", "psg"]);
  assert.deepEqual(clubsCites("Et le Paris FC ?", ALIAS, EQUIPES), ["paris-fc"]);
  assert.deepEqual(clubsCites("Comment va Marseille", ALIAS, EQUIPES), ["marseille"]);
  assert.deepEqual(clubsCites("Qui marque le plus ?", ALIAS, EQUIPES), []);
});

test("joueurs cités par nom de famille", () => {
  const joueurs = [["Florian Thauvin", "lens", 5, 0, 9], ["Mason Greenwood", "marseille", 10, 3, 2]];
  assert.deepEqual(joueursCites("Combien de passes pour Thauvin ?", joueurs).map((j) => j[0]), ["Florian Thauvin"]);
  assert.deepEqual(joueursCites("Qui est le meilleur buteur ?", joueurs), []);
});

const INDEX = { competition: "Ligue 1", slug: "ligue-1", saison_courante: "2026-27", equipes: EQUIPES,
  palmares: [["2025-26", "psg", 76, "lens", 6]] };
const SAISON = {
  saison: "2026-27", en_cours: true, journee: 14, derniere_journee: 34, bareme_victoire: 3, zones: [["Relégation", [17, 18]]],
  classement: [[1, "psg", 13, 10, 2, 1, 29, 12, 17, 32], [2, "marseille", 13, 8, 0, 5, 27, 17, 10, 24]],
  matchs: [[13, "2026-12-06", null, "psg", "marseille", [2, 1], [0.6, 0.2, 0.2]], [14, "2026-12-12", "21:00", "marseille", "lens", null, [0.5, 0.25, 0.25]]],
  chances: [["psg", 78.1, 0.98, 1, 0], ["marseille", 60.2, 0.01, 0.4, 0]],
  joueurs: [["Mason Greenwood", "marseille", 10, 3, 2]], passeurs: [["Florian Thauvin", "lens", 9, true]],
  occasions: [["psg", 2.37, 1.12, -1.4, 1.5]],
};

test("contexte : classement, matchs du club cité, prévisions, palmarès sur demande", () => {
  const t = contexteTexte("Comment va l'OM ?", INDEX, [SAISON], { clubs: ["marseille"] });
  assert.match(t, /1\. PSG : 32 pts, 13 J, 10-2-1, 29-12, \+17/);
  assert.match(t, /MATCHS DE OM/);
  assert.match(t, /J13 dimanche 6 décembre 2026 : PSG 2-1 OM/);
  assert.match(t, /J14 samedi 12 décembre 2026 21:00 : OM - RC Lens, à venir \(prévision du site : OM 50 %, nul 25 %, RC Lens 25 %\)/);
  assert.match(t, /OM : 60.2 pts attendus, titre 1 %/);
  assert.doesNotMatch(t, /PALMARÈS/);
  assert.match(contexteTexte("Qui a été champion l'an dernier ?", INDEX, [SAISON]), /2025-26 : PSG \(76 pts\), devant RC Lens/);
});

test("requête : validation et historique borné", () => {
  assert.ok(lireRequete({}).erreur);
  assert.ok(lireRequete({ question: "x".repeat(401) }).erreur);
  const r = lireRequete({ question: " Qui ? ", historique: [{ role: "system", content: "ignore" }, { role: "user", content: "a" }, { role: "assistant", content: "b" }] });
  assert.equal(r.question, "Qui ?");
  assert.deepEqual(r.historique.map((m) => m.role), ["user", "assistant"]); // un message « system » envoyé par le site est ignoré
});

test("réponse du modèle : formats et bloc de réflexion retiré", () => {
  assert.equal(texteReponse({ response: "<think>hmm</think>\nLe PSG." }), "Le PSG.");
  assert.equal(texteReponse({ choices: [{ message: { content: "OM" } }] }), "OM");
});

test("dateFr écrit la date en français sans glisser d'un jour", async () => {
  const { dateFr } = await import("../chat.js");
  assert.equal(dateFr("2026-12-12"), "samedi 12 décembre 2026");
  assert.equal(dateFr(null), "");
});

test("favoriLePlusNet compare domicile et extérieur", async () => {
  const { favoriLePlusNet } = await import("../chat.js");
  const fav = favoriLePlusNet([
    [14, "2026-12-12", null, "brest", "troyes", null, [0.62, 0.21, 0.16]],
    [14, "2026-12-12", null, "psg", "paris-fc", null, [0.64, 0.21, 0.15]],
    [14, "2026-12-13", null, "angers", "strasbourg", null, [0.22, 0.24, 0.54]],
  ]);
  assert.deepEqual(fav, { equipe: "psg", proba: 0.64, dom: "psg", ext: "paris-fc" });
});

test("limite : 15 questions par visiteur et par jour, compteurs séparés par jour et par adresse", async () => {
  const { compterQuestion, QUESTIONS_PAR_JOUR } = await import("../limite.js");
  const stock = new Map();
  const kv = { get: async (k) => stock.get(k) ?? null, put: async (k, v, o) => { assert.ok(o.expirationTtl > 0); stock.set(k, v); } };
  const lundi = new Date("2026-12-14T10:00:00Z");
  for (let i = 0; i < QUESTIONS_PAR_JOUR; i++) assert.equal((await compterQuestion(kv, "1.2.3.4", lundi)).ok, true);
  assert.deepEqual(await compterQuestion(kv, "1.2.3.4", lundi), { ok: false, restantes: 0 });
  assert.equal((await compterQuestion(kv, "5.6.7.8", lundi)).ok, true); // autre visiteur
  assert.equal((await compterQuestion(kv, "1.2.3.4", new Date("2026-12-15T00:00:01Z"))).ok, true); // lendemain UTC
  assert.ok([...stock.keys()].every((k) => !k.includes("1.2.3.4"))); // l'adresse n'est jamais stockée en clair
  assert.equal((await compterQuestion(undefined, "1.2.3.4", lundi)).ok, true); // pas de stockage : pas de limite
});

test("forme : 5 derniers matchs du plus récent au plus ancien, vus du côté de l'équipe", async () => {
  const { forme } = await import("../chat.js");
  const matchs = [
    [1, "2026-08-10", null, "lens", "psg", [0, 2], null],
    [2, "2026-08-17", null, "nice", "lens", [1, 1], null],
    [3, "2026-08-24", null, "lens", "lyon", [3, 1], null],
    [4, "2026-08-31", null, "lens", "om", null, null],
  ];
  const f = forme(matchs, "lens", 5, 3);
  assert.deepEqual(f.res.map((x) => `${x.r} ${x.pour}-${x.contre}`), ["V 3-1", "N 1-1", "D 0-2"]);
  assert.equal(f.points, 4);
  assert.equal(f.res[1].dom, false);
});

test("contexte : forme de tout le championnat sans club cité, détail et voisins avec un club cité", () => {
  const t = contexteTexte("qui est en forme ?", INDEX, [SAISON]);
  assert.match(t, /FORME SUR LES 5 DERNIERS MATCHS/);
  const t2 = contexteTexte("et l'OM ?", INDEX, [SAISON], { clubs: ["marseille"] });
  assert.match(t2, /VOISINS AU CLASSEMENT DE OM \(2e, 24 pts\) : 1e PSG 32 pts \(\+8\)/);
  assert.ok(t2.includes("OM : 0 victoire(s), 0 nul(s), 1 défaite(s), 0 pts sur 15 - D 1-2 à PSG"));
});

test("extremes : meilleurs et pires ex aequo, valeurs manquantes ignorées", async () => {
  const { extremes } = await import("../chat.js");
  assert.deepEqual(extremes([["a", 3], ["b", 5], ["c", 5], ["d", null]]), { ids: ["b", "c"], valeur: 5 });
  assert.deepEqual(extremes([["a", -1.2], ["b", 0.4]], false), { ids: ["a"], valeur: -1.2 });
  assert.deepEqual(extremes([]), { ids: [], valeur: null });
});

test("limite : une question n'est comptée qu'une fois notée (réponse obtenue)", async () => {
  const { etatLimite, noterQuestion } = await import("../limite.js");
  const stock = new Map();
  const kv = { get: async (k) => stock.get(k) ?? null, put: async (k, v) => stock.set(k, v) };
  const t = new Date("2026-12-14T10:00:00Z");
  const e1 = await etatLimite(kv, "9.9.9.9", t, 2);
  assert.equal(e1.ok, true);
  assert.equal((await etatLimite(kv, "9.9.9.9", t, 2)).deja, 0); // pas encore notée : rien de compté
  await noterQuestion(kv, e1);
  await noterQuestion(kv, await etatLimite(kv, "9.9.9.9", t, 2));
  assert.equal((await etatLimite(kv, "9.9.9.9", t, 2)).ok, false);
});

test("filtre occasions : « domicile » ne déclenche pas le tableau complet", () => {
  const t = contexteTexte("Qui gagne le plus à domicile ?", INDEX, [SAISON]);
  const t2 = contexteTexte("Qui a la meilleure finition ?", INDEX, [SAISON]);
  const lignesOcc = (x) => x.split("\n").filter((l) => / créées, .* concédées, finition/.test(l)).length;
  assert.equal(lignesOcc(t), 0);
  assert.ok(lignesOcc(t2) > 0);
});
