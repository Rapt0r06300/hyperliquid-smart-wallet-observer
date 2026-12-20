# Sélection des observations du substitut

## Résultat

Le tirage temporel de graine 0 et la sélection privilégiant les configurations distinctes restent expérimentaux. La réplication sur des préfixes supplémentaires ne montre pas de gain stable. Le substitut du laboratoire reste inchangé.

La réplication étendue a examiné neuf journaux de moins de 128 Mio. Deux seulement contenaient les 608 observations valides nécessaires au premier essai. Les autres sont déclarés non mesurables. Le journal de 1 Gio dépasse le budget de lecture prévu.

## Comparaison de la diversité

Les erreurs absolues moyennes portent sur les 96 observations suivant chaque préfixe, avec normalisation ajustée sur le préfixe seul. Les fenêtres sont corrélées et ont déjà servi au développement. Les valeurs sont des erreurs de prédiction de notes, sans mesure de PnL.

| Journal SHA-256, début | Préfixe | Régulier | Temporel | Diversité |
| --- | ---: | ---: | ---: | ---: |
| b88f41a16b62 | 512 | 3,737823 | 3,557909 | 3,804582 |
| b88f41a16b62 | 768 | insuffisant | insuffisant | insuffisant |
| 289b9042d724 | 512 | 5,586070 | 5,562490 | 5,502228 |
| 289b9042d724 | 768 | 6,488664 | 6,771855 | 6,442806 |

Sur la dernière fenêtre, les trois graines temporelles ont donné 6,771855, 6,451937 et 7,087837. La variabilité interdit de déduire une amélioration générale à partir du premier essai.

## Reproduction

Les préétudes sont dans `RESEARCH_CODEX_REPLICATION_ETENDUE_20261215_MANIFEST.json`, `RESEARCH_CODEX_ECHANTILLONNAGE_FENETRES_20261215.json` et `RESEARCH_CODEX_DIVERSITE_20261215_PREDECLARATION.json`. Les rapports locaux sous `runtime/codex_research/` portent les noms `CODEX_REPLICATION_ETENDUE_20261215_V2.json`, `CODEX_ECHANTILLONNAGE_FENETRES_20261215_V2.json` et `CODEX_ECHANTILLONNAGE_DIVERSITE_20261215.json`.

Leurs SHA-256 respectifs sont `85d0270215b5569f2a38473b1ea262e7a974c1c2cd571abb07422cd2fa97bf2e`, `3375e0b462e366834141c1d46f503fc1d395737efacd9b798e2cece82b9a2f52` et `6f12657d804ee6470995641a7fb9a8b564e8943751da992c989771190de57783`.

Pour reproduire, définir `PYTHONPATH` sur `src`, `tools` et la racine, puis `OPENBLAS_NUM_THREADS=1` et `OMP_NUM_THREADS=1`. Exécuter `python tools/codex_echantillonnage_diversite.py --predeclaration docs/quant/RESEARCH_CODEX_DIVERSITE_20261215_PREDECLARATION.json --sortie <nouveau-fichier.json>`. Les journaux doivent correspondre aux empreintes du manifeste.
