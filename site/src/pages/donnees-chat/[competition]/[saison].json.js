// Données compactes d'une saison pour le chatbot (lu par le Worker /api/chat).
import { cheminsChat, saisonChat } from "../../../lib/chat.js";

export function getStaticPaths() {
  return cheminsChat();
}

export function GET({ params }) {
  return new Response(JSON.stringify(saisonChat(params.competition, params.saison)), { headers: { "Content-Type": "application/json" } });
}
