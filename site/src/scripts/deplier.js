// Boutons « Afficher plus » des classements de joueurs : 20 lignes de plus à chaque clic ; une fois tout affiché,
// « Afficher moins » revient au top 10. Le masquage se fait par position (n-ième ligne) et non ligne par ligne,
// pour rester juste après un tri (scripts/tri.js réordonne les lignes). Sans JavaScript, la règle
// .table-joueurs de global.css montre le top 10.
const DEPART = 10;
const PAQUET = 20;

for (const b of document.querySelectorAll("[data-deplier]")) {
  const t = document.getElementById(b.dataset.deplier);
  if (!t) continue;
  const total = t.tBodies[0]?.rows.length ?? 0;
  const regle = document.createElement("style");
  document.head.append(regle);
  let visibles = DEPART;
  const appliquer = () => {
    t.classList.add("tout"); // neutralise la règle fixe de global.css
    regle.textContent = visibles < total ? `#${t.id} tbody tr:nth-child(n + ${visibles + 1}) { display: none; }` : "";
    const tout = visibles >= total;
    b.textContent = tout ? "Afficher moins" : "Afficher plus";
    b.setAttribute("aria-expanded", String(tout));
  };
  b.addEventListener("click", () => {
    if (visibles >= total) {
      visibles = DEPART;
      appliquer();
      t.scrollIntoView({ block: "start", behavior: "smooth" });
    } else {
      visibles = Math.min(total, visibles + PAQUET);
      appliquer();
    }
  });
}
