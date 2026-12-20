# Échantillonnage du substitut du laboratoire

Le sous-échantillonnage régulier peut toujours retenir la même parité. Avec 767 observations et une limite de 384, il ne conserve que les indices pairs. Le banc synthétique V2 reproduit un refus pour diversité insuffisante sur trois mondes construits avec cette alternance. Le candidat choisit un indice par intervalle temporel avec un hachage déterministe indépendant des résultats.

## Mesures exploratoires

Deux journaux historiques, 512 observations d’apprentissage et 96 suivantes par journal, normalisation ajustée sur le préfixe d’apprentissage. Les deux méthodes utilisent le même substitut et le même budget maximal de 384 observations.

| SHA-256 du journal | Erreur absolue moyenne, méthode actuelle | Candidat stratifié |
| --- | ---: | ---: |
| `b88f41a16b6234663a26089a4d51c40c7db932871d36f53f5fe0d473c3356e58` | 3,737823 | 3,557909 |
| `289b9042d72435e1afbd1f2ff26c92b62413cd7e3b8dc3e0369f6099494ce1bc` | 5,586070 | 5,562490 |

Les mesures portent sur des notes historiques de recherche, sans garantie d’indépendance. Les observations sans note exploitable sont exclues et comptées dans les rapports. La précision prédictive ne mesure pas un gain économique. Le candidat reste expérimental. Aucune modification du substitut utilisé par le laboratoire n’a été faite.

Rapport principal `RESEARCH_CODEX_ECHANTILLONNAGE_20261215_V2.json`, SHA-256 `c64cbe0e77674f1bcb4479d8078741c4db12764bfa52dbe61dd74340e5f83c12`. Second rapport local `runtime/codex_research/CODEX_ECHANTILLONNAGE_c7d71dd7.json`, SHA-256 `cfb35a30e4aea706ac372369d7862d75e11ffef9f973cc42eef2bf15083d2791`.

Pour reproduire, définir `PYTHONPATH` sur `src`, `tools` et la racine du dépôt, puis `OPENBLAS_NUM_THREADS=1` et `OMP_NUM_THREADS=1`. Exécuter `python tools/codex_banc_echantillonnage.py --journal <TRIALS.jsonl> --sortie <nouveau rapport.json>`. Le journal doit contenir au moins 608 essais valides et ordonnés. Le rapport sans `--journal` contient uniquement le banc synthétique.
