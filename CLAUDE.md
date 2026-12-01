# CLAUDE.md — règles du projet

Crawler de veille d'opportunités tech (bourses, bootcamps, stages, emplois, compétitions,
conférences) accessibles depuis le Burkina Faso, avec alertes Telegram.
**La référence pour toute décision est `docs/cahier-des-charges.md`.**

## Contraintes non négociables

- **Zéro dépense** : uniquement GitHub (Actions, Pages, Secrets) sur dépôt public, Telegram,
  Gmail et des offres gratuites d'IA sans carte bancaire. Aucune dépendance payante.
- **Respect des sites** : lire et respecter `robots.txt` ; au plus 1 requête toutes les 5 s par
  domaine ; User-Agent qui identifie le projet. Pas de scraping de LinkedIn ou X, aucun
  contournement de captcha, de paywall ou de connexion.
- **Aucun secret ni donnée personnelle dans le dépôt** : tokens et mots de passe uniquement
  dans GitHub Secrets, lus depuis les variables d'environnement, jamais écrits dans les logs.
- **Le pipeline fonctionne sans IA** ; l'IA n'est appelée que sur les changements détectés.

## Conventions

- Python 3.12. Code, noms de fonctions et de variables en anglais ; messages, alertes,
  journaux destinés à l'utilisateur et tableau de bord en français.
- Ajouter une source ou un mot-clé = une ligne dans `config/sources.csv` ou
  `config/keywords.csv`, **jamais** une modification du code.
- Ajouter une méthode de collecte = un nouveau module dans `crawler/collectors/`, sans toucher
  aux autres.
- Chaque module a ses tests (pytest). Les tests n'appellent jamais Internet : réponses HTTP
  simulées (`httpx.MockTransport`) et fichiers d'exemple dans `tests/fixtures/`.
- `ruff check .` et `pytest` doivent passer avant chaque commit.
- Petits incréments : une fonctionnalité du cahier des charges (F1, F2…) par étape et par
  commit, testée avant de passer à la suivante.
- Expliquer en français, simplement, ce qui est fait et pourquoi.
- Avant toute action irréversible (suppression, push forcé, changement de structure),
  demander à l'utilisateur.

## Commandes utiles

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && pytest
python -m crawler.main --help
```

## Carte du code

- `config/` : registre des sources, mots-clés, réglages (`settings.yaml`).
- `crawler/main.py` : point d'entrée ; `crawler/storage.py` : SQLite (`data/veille.db`).
- `crawler/collectors/` : un module par méthode (`rss`, `html`, `api/…`).
- `crawler/detect.py` : zone utile, normalisation, empreinte, comparaison.
- `crawler/notify/` : alertes Telegram.
