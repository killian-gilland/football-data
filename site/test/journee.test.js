// node --test site/test/journee.test.js
import assert from "node:assert/strict";
import { test } from "node:test";
import { bilanJournee, classementApres, journeesDe } from "../src/lib/journee.js";

const m = (id, dom, ext, score, p, journee = 14) => ({ id, journee, dom, ext, statut: score ? "joue" : "a_venir", score, prediction: p ? { p } : null });

test("journeesDe : numéros arrondis, triés, sans doublon ni zéro", () => {
  assert.deepEqual(journeesDe([m("a", 1, 2, null, null, 2.0), m("b", 1, 2, null, null, 1), m("c", 1, 2, null, null, 2), m("d", 1, 2, null, null, null)]), [1, 2]);
});

test("bilanJournee : buts, issues, plus large succès, prévisions justes et surprise", () => {
  const joues = [
    m("1", "psg", "nice", [4, 0], [0.7, 0.2, 0.1]),   // favori gagne
    m("2", "lens", "lyon", [1, 1], [0.4, 0.3, 0.3]),  // nul : favori faux
    m("3", "brest", "om", [2, 1], [0.15, 0.25, 0.6]), // surprise : 15 %
  ];
  const b = bilanJournee(joues, [...joues, m("4", "a", "b", [0, 0], null)], (x) => x.toUpperCase());
  assert.equal(b.buts, 9);
  assert.equal(b.moyenne, 3);
  assert.equal(b.moyenneSaison, 9 / 4);
  assert.deepEqual([b.victoiresDom, b.nuls, b.victoiresExt], [2, 1, 0]);
  assert.equal(b.large.id, "1");
  assert.equal(b.prevus, 3);
  assert.equal(b.justes, 1);
  assert.equal(b.surprise.m.id, "3");
  assert.equal(b.surprise.issue, "la victoire de BREST");
});

test("bilanJournee : pas de « surprise » quand toutes les issues étaient assez probables", () => {
  const b = bilanJournee([m("1", "a", "b", [1, 1], [0.35, 0.32, 0.33])], []);
  assert.equal(b.surprise, null);
});

test("classementApres : lit la bonne colonne d'evolution.json et trie par rang", () => {
  const evolution = { journees: [1, 2], equipes: [
    { equipe: "a", rangs: [2, 1], points: [1, 4] },
    { equipe: "b", rangs: [1, 2], points: [3, 3] },
  ] };
  const c = classementApres(evolution, 2);
  assert.deepEqual(c.lignes.map((l) => l.equipe), ["a", "b"]);
  assert.equal(c.rangDe.b.points, 3);
  assert.equal(classementApres(evolution, 3), null);
  assert.equal(classementApres(null, 1), null);
});
