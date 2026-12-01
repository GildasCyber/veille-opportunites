# Veille Opportunités — Crawler

Un crawler **gratuit** qui surveille directement à la source les bourses, bootcamps, stages,
emplois, compétitions et conférences tech (cybersécurité, IA, réseaux, cloud) accessibles
depuis le Burkina Faso, et qui alerte sur **Telegram** avant les sites relais.

Il tourne sur GitHub Actions, garde son état dans un fichier SQLite (`data/veille.db`) et ne
coûte rien. Le cahier des charges complet est dans
[`docs/cahier-des-charges.md`](docs/cahier-des-charges.md).

## Comment ça marche (v0)

1. **Registre** : les sources et mots-clés sont lus dans `config/sources.csv` et
   `config/keywords.csv` (une ligne = une source).
2. **Collecte** : chaque source due est téléchargée selon sa méthode (`rss`, `html`, `api`),
   en respectant `robots.txt` et 1 requête / 5 s par domaine.
3. **Détection** : on compare la zone utile de la page à la capture précédente.
4. **Alerte** : chaque changement d'une source surveillée part sur Telegram.

## Exécution sur GitHub Actions

| Workflow | Quand | Travail |
| --- | --- | --- |
| `crawl` | toutes les 15 min | sources B, alertes immédiates |
| `daily` | chaque jour à 6 h 31 UTC | sources A et C, commit quotidien de la base |
| `probe` | PR qui modifie `sources.csv` | test des sources, sans alerte |
| `ci` | chaque push et PR | ruff et pytest |

Le planning de GitHub peut prendre des heures de retard. `crawl` se relance donc lui-même
13 min après chaque run (et `daily` relance la chaîne si elle s'est arrêtée). Pour couper
cette relance : crée la variable de dépôt `CRAWL_CHAIN` avec la valeur `off`.

## Ajouter une source

Ajoute une ligne dans `config/sources.csv` (ou dans la feuille « Registre des sources », puis
exporte l'onglet en CSV). Colonnes importantes :

| Colonne | Rôle |
| --- | --- |
| `methode` | `rss`, `html`, `api` (v0) |
| `vitesse` | `A` récurrente, `B` éclair, `C` signal précurseur |
| `frequence_min` | intervalle minimal entre deux vérifications, en minutes |
| `priorite` | version qui surveille la source (`v0`, `v1`, `v2`) |
| `actif` | `oui` ou `non` |
| `selecteur` | sélecteur CSS de la zone utile (vide = zone par défaut) |
| `mots_declencheurs` | mots séparés par `;` qui signalent une ouverture |

## Tester une source avant de l'ajouter

```bash
python -m crawler.main probe --source dgcob          # une source précise
python -m crawler.main probe --priority v1           # toutes les sources v1
```

La commande lit robots.txt, télécharge la page, extrait la zone utile et en affiche un
aperçu, sans rien enregistrer ni alerter. Le workflow `probe` fait la même chose sur GitHub
dès qu'une pull request modifie `config/sources.csv`.

Pour une source « liste » (`rss`, `api`), `mots_declencheurs` sert de **filtre** : seuls les
éléments qui contiennent l'un des mots sont suivis. Pour une page (`html`), un mot qui
apparaît signale une **ouverture probable**.

## Développement

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && pytest
python -m crawler.main --help
```

## Secrets

Aucun secret n'est stocké dans ce dépôt. Les valeurs sensibles sont lues depuis les variables
d'environnement, alimentées par **GitHub Secrets** :

| Secret | Contenu |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | token du bot donné par @BotFather |
| `TELEGRAM_CHAT_ID` | identifiant de la conversation qui reçoit les alertes |

Sans ces deux variables, le crawler fonctionne en **mode simulation** : les alertes sont
écrites dans le journal au lieu de partir sur Telegram. Les valeurs des secrets sont
masquées (`***`) dans toutes les lignes du journal, et un test vérifie qu'aucun token n'est
présent dans les fichiers du dépôt.

## Respect des sites

Le crawler lit et respecte `robots.txt`, n'envoie jamais plus d'une requête toutes les 5 s au
même domaine, s'identifie par un User-Agent qui pointe vers ce dépôt, et ne touche pas aux
sites qui l'interdisent (LinkedIn, X).
