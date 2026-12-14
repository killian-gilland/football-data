// Index des données du chatbot : saisons, noms des équipes, palmarès (lu par le Worker /api/chat).
import { competitions } from "../../../lib/donnees.js";
import { indexChat } from "../../../lib/chat.js";

export function getStaticPaths() {
  return competitions().map((m) => ({ params: { competition: m.competition.slug } }));
}

export function GET({ params }) {
  return new Response(JSON.stringify(indexChat(params.competition)), { headers: { "Content-Type": "application/json" } });
}
