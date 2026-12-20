# Revue des changements de Claude — 15 décembre 2026

État local examiné à partir de `d2ecbe25f00872287012fac79b33827c90bd432a`. Les fichiers modifiés en parallèle ont été conservés.

## Changements examinés

- `copy_vault_executable.py` et `copy_vault_v21_settlement.py` distinguent une réception locale d'une réception externe pour le forward. Le règlement ajoute un motif bloquant si des signaux non locaux sont présents dans la fenêtre. Les tests ciblés couvrent notamment un ancien signal externe portant un indicateur causal positif.
- `labo_cerveau.py` lie le cache au SHA-256 du journal et des lecteurs et contrôle l'empreinte de l'extrait. Le contrôle porte sur l'intégrité de l'extrait, sans authentifier son auteur. Le hachage du journal reste nécessaire à chaque vérification.
- `copy_vault_labo_substitut.py` borne le noyau dense à 384 observations. Son échantillonnage régulier peut ne retenir qu'une parité sur une série alternée. Le banc et les mesures historiques figurent dans `RESEARCH_CODEX_ECHANTILLONNAGE_20261215_BILAN.md`. Le candidat stratifié reste expérimental et n'est pas branché dans le laboratoire.

## Validation et limites

Les 13 tests ciblés de provenance, cache, substitut et études Codex ont passé. Les 35 tests du plan de collecte et de couverture ont également passé, ainsi que Ruff et la vérification des espaces du fichier modifié. Ces résultats ne constituent pas une validation complète du laboratoire ni une preuve de rentabilité.

Une correction indépendante du plan de collecte expose désormais les motifs de refus liés aux interruptions L2 et au funding. Les comptes sont des refus par essai et peuvent compter plusieurs fois le même signal. La collecte et les processus actifs n'ont pas été relancés.
