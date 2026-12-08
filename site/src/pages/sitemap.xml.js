// Sitemap généré au build : toutes les pages indexables (équipes, matchs, saisons…).
import { competitions, contexte, lire } from "../lib/donnees.js";

export function GET({ site }) {
  const urls = ["/", "/methodologie/"];
  for (const meta of competitions()) {
    const ctx = contexte(meta.competition.slug);
    const s = ctx.slug;
    urls.push(`/${s}/`, `/${s}/matchs/`, `/${s}/equipes/`, `/${s}/historique/`, `/${s}/comparateur/`, `/${s}/predictions/`, `/${s}/forces/`);
    if (ctx.lire("cotes.json")) urls.push(`/${s}/cotes/`);
    if (ctx.lire("joueurs.json")) urls.push(`/${s}/joueurs/buteurs/`, `/${s}/joueurs/passeurs/`);
    if (ctx.meta.occasions_disponibles) urls.push(`/${s}/occasions/`);
    for (const id of Object.keys(meta.equipes)) if (lire(meta.competition.id, `equipes/${id}.json`)) urls.push(`/${s}/equipes/${id}/`);
    for (const m of ctx.matchs) urls.push(`/${s}/matchs/${m.id}/`);
    // Saisons terminées : toutes leurs pages
    for (const sa of meta.saisons_archives ?? []) {
      const c = contexte(s, sa);
      urls.push(`/${s}/${sa}/`, `/${s}/${sa}/matchs/`, `/${s}/${sa}/equipes/`, `/${s}/${sa}/forces/`, `/${s}/${sa}/comparateur/`);
      if (c.meta.cotes_disponibles) urls.push(`/${s}/${sa}/cotes/`);
      if (c.lire("joueurs.json")) urls.push(`/${s}/${sa}/joueurs/buteurs/`, `/${s}/${sa}/joueurs/passeurs/`);
      if (c.meta.occasions_disponibles) urls.push(`/${s}/${sa}/occasions/`);
      for (const id of c.meta.equipes_saison) urls.push(`/${s}/${sa}/equipes/${id}/`);
      for (const m of c.matchs) urls.push(`/${s}/${sa}/matchs/${m.id}/`);
    }
  }
  const corps = urls.map((u) => `<url><loc>${new URL(u, site).href}</loc></url>`).join("");
  return new Response(`<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${corps}</urlset>`, {
    headers: { "Content-Type": "application/xml" },
  });
}
