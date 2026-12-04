// Module 21 étape 3, décision 7 — petit scoreur flou/sous-chaîne écrit à la main (pas de
// dépendance npm). `query` doit être une sous-séquence de `text` (ordre des caractères respecté,
// pas forcément contigus) ; plus les caractères matchés sont contigus ou en début de chaîne,
// plus le score est élevé.
export function fuzzyScore(query, text) {
  if (!query) return 0;
  const q = query.toLowerCase();
  const t = text.toLowerCase();
  let qi = 0;
  let score = 0;
  let consecutive = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti++) {
    if (t[ti] === q[qi]) {
      consecutive += 1;
      score += 1 + consecutive;
      if (ti === 0) score += 3;
      qi += 1;
    } else {
      consecutive = 0;
    }
  }
  return qi === q.length ? score : null;
}

// Filtre + trie une liste d'éléments par score décroissant ; `getText` extrait le texte à
// comparer de chaque élément. Sans requête, renvoie la liste telle quelle (score 0 partout).
export function fuzzyFilter(query, items, getText) {
  if (!query) return items.map((item) => ({ item, score: 0 }));
  const scored = [];
  for (const item of items) {
    const score = fuzzyScore(query, getText(item));
    if (score != null) scored.push({ item, score });
  }
  return scored.sort((a, b) => b.score - a.score);
}
