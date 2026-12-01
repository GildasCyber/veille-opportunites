# Cahier des charges — Crawler de veille d'opportunités

Dec 1, 2026 · @Codeur

## 1. Contexte et objectifs

Le crawler repère à la source, avant les sites relais, les opportunités tech accessibles à un jeune diplômé burkinabè, et l'alerte en moins d'une heure pour celles qui partent vite.

**Utilisateur.** , licence en informatique option sécurité, basé à Ouagadougou. Domaines visés : cybersécurité, IA, réseaux, cloud.

**Problème.** Certains programmes ferment en quelques jours : le Microsoft Datacenter Academy Skilling Bootcamp a clos ses candidatures plus tôt que prévu après plus de 60 000 inscriptions. D'autres reviennent chaque année à date fixe et se préparent des semaines à l'avance. Les sites relais publient avec plusieurs jours de retard.

**Objectifs mesurables**

| Objectif | Cible |
| --- | --- |
| Délai de détection d'une opportunité éclair (vitesse B) après sa publication sur la source | ≤ 60 min |
| Préavis avant l'ouverture prévue d'une opportunité récurrente (vitesse A) | ≥ 14 jours |
| Avance médiane sur les sites relais | ≥ 24 h |
| Part de fausses alertes dans les alertes immédiates | < 20 % |
| Coût de fonctionnement mensuel | 0 € |

**Hors périmètre.** Candidature automatique, scraping de LinkedIn ou X, contournement de captcha, de paywall ou de connexion.

## 2. Périmètre

Chaque opportunité porte trois étiquettes indépendantes : son type, la famille de sa source et sa vitesse. La liste des sources et celle des mots-clés vivent dans la feuille de calcul [« Registre des sources »](https://claude.ai/artifact/D3YRyMqU3EfeCwDq2Qjxdp) (onglets « Registre » et « Mots-clés ») ; ajouter une source = ajouter une ligne, sans toucher au code.

**Émetteur d'abord.** Le crawler interroge l'émetteur au moment où il publie, par ordre de priorité : API et plateformes de recrutement (palier 0, délai de quelques minutes), détection de changement sur les pages sans flux (palier 1, quelques heures), messageries et réseaux dont les conditions l'autorisent (palier 2), puis recherche par mots-clés en filet (palier 3). Les sites relais ne déclenchent aucune alerte : ils servent seulement à découvrir de nouvelles sources.

**Types d'opportunités**

| Type | Exemples |
| --- | --- |
| Emploi | CDI, CDD, intérim, mission à distance, expatriation |
| Stage | Stage, alternance, stage de recherche |
| Formation / bootcamp | Bootcamp, académie, MOOC certifiant |
| Certification | Bon d'examen gratuit, certification offerte |
| Bourse d'études | Master, doctorat, échange |
| Fellowship / mentorat | GSoC, Outreachy, LFX, ICANN, ISOC |
| Compétition | CTF, hackathon, code, data, robotique |
| Conférence / événement | Bourse de voyage, salon, sommet |
| Visite / séminaire | Séminaires gouvernementaux (Chine, JICA, KOICA), voyages d'études |
| Bêta / accès anticipé | Testeurs d'API, programmes bêta, crédits gratuits |
| Bug bounty / red teaming | Nouveaux programmes, red teaming d'IA |
| Volontariat | UNV, volontariat en ligne |
| Accélérateur / financement | Google for Startups, Orange Fab, subventions |

**Familles de sources.** Géants tech américains · Nvidia · labos d'IA (Anthropic, OpenAI, DeepMind, Mistral, Hugging Face…) · éditeurs cyber · tech française, chinoise, japonaise et coréenne, européenne et britannique, indienne, africaine · cabinets de recrutement et d'intérim (UMO Intérim…) · organisations internationales (PNUD, UIT, UNESCO, UNV, Banque mondiale, BAD, UA, CEDEAO) · coopération bilatérale et ambassades · fondations · universités et organismes de bourses · État burkinabè (DGCOB, CampusFaso, FOSER) · plateformes de compétitions (Devpost, MLH, lablab.ai, CTFtime, Kaggle, Zindi) · bug bounty · open source · sites relais (découverte seulement, sans alerte) · personnes clés.

**Vitesses**

| Vitesse | Nature | Stratégie | Fréquence de vérification |
| --- | --- | --- | --- |
| A | Récurrente, calendrier prévisible | Anticiper : prédire la prochaine ouverture | 1 fois/jour, puis toutes les heures dans la fenêtre prévue |
| B | Éclair, remplissage rapide | Réagir : détecter le changement au plus tôt | Toutes les 15 à 60 min |
| C | Signal précurseur | Surveiller l'actualité, s'inscrire aux listes d'intérêt | 1 à 2 fois/jour |

**Recherche par mots-clés.** Le crawler ne se limite pas au registre. Il génère une matrice de requêtes (type × domaine × éligibilité × langue FR/EN), par exemple « bourse master informatique 2027 » ou « fully funded scholarship cybersecurity Africans », et l'interroge par roulement sur des sources gratuites : flux RSS de Google News, Google Alerts en RSS, recherche RSS des sites relais sous WordPress, GDELT, SearXNG si disponible. Google Alerts ne sert que pour des expressions rares (« fellowship » « Burkina »). Google Programmable Search et Bing sont écartés : l'API Custom Search est fermée aux nouveaux clients et s'arrête le 1er janvier 2027, celle de Bing a été retirée en 2025.

## 3. Exigences fonctionnelles

Le crawler est un pipeline en 7 étapes, plus deux modules d'arrière-plan ; le schéma est sur le [Whiteboard du projet](https://claude.ai/artifact/MtCMDVdSfZQEHoHp2s7qi9).

| ID | Étape | Exigence |
| --- | --- | --- |
| F1 | Registre | Charger les sources et les mots-clés depuis des fichiers CSV exportés de la feuille « Registre des sources ». Une source inactive (`actif = non`) est ignorée. |
| F2 | Ordonnanceur | Décider à chaque exécution quelles sources et quelles requêtes vérifier, selon leur vitesse, leur fréquence, la date de dernière vérification, la fenêtre d'ouverture prédite et la durée de vie (TTL) de la source : une source sans nouveauté depuis longtemps est vérifiée moins souvent, et une fiche non confirmée au-delà de son TTL expire sans repartir en alerte. |
| F3 | Collecteurs | Un module par méthode : `rss`, `api` (Greenhouse, Lever, Ashby, Workable, Recruitee, SmartRecruiters, Workday, ReliefWeb v2 avec appname approuvé, CTFtime, Kaggle, Zindi, RemoteOK, Remotive, HN Algolia, GitHub, Algora), `html`, `navigateur` (Playwright), `mail` (IMAP, y compris F5Bot et alertes mail des plateformes), `telegram` (Telethon, canaux publics), `reddit` (application OAuth), `motcle` (recherche). Ajouter une méthode ne modifie pas les autres. |
| F4 | Collecteurs | Utiliser les en-têtes ETag / If-Modified-Since quand le site les fournit, pour ne rien retélécharger inutilement. |
| F5 | Détection | Comparer uniquement la zone utile (sélecteur CSS ou XPath du registre) à la capture précédente, après normalisation (espaces, dates du jour, compteurs). Détecter en priorité les passages « fermé → ouvert ». |
| F6 | Extraction | Transformer un changement en fiche structurée (section 4). Règles d'abord ; IA seulement sur le texte libre des changements détectés, avec sortie JSON validée par un schéma. |
| F7 | Classement | Attribuer les trois étiquettes (type, famille, vitesse), le domaine et l'éligibilité. |
| F8 | Dédoublonnage | Fusionner une même opportunité vue sur plusieurs sources (URL normalisée, puis organisation + titre proches). Conserver la date de première détection et la source qui l'a vue en premier. |
| F9 | Score | Calculer le score et appliquer le filtre anti-arnaque (section 5). |
| F10 | Alertes | Envoyer selon le score : immédiat, résumé quotidien ou archive (section 6). |
| F11 | Prédiction | Pour chaque opportunité récurrente, enregistrer les dates de chaque édition, prédire la prochaine ouverture, resserrer la fréquence dans la fenêtre prévue et alerter 14 jours avant. |
| F12 | Découverte | Repérer les organisations citées par les sites relais et les recherches par mots-clés qui ne sont pas dans le registre, et les proposer comme sources candidates à valider. Inclut la découverte des identifiants ATS (requêtes site:boards.greenhouse.io, site:jobs.lever.co, site:\*.recruitee.com) et des sous-domaines careers. ou jobs. d'une organisation via crt.sh. |
| F13 | Santé des sources | Marquer une source « cassée » après 3 échecs consécutifs (erreur HTTP, sélecteur vide) et le signaler dans le résumé quotidien. |

## 4. Modèle de données

Sept tables SQLite ; les deux premières sont la configuration, importée depuis la feuille de calcul, les autres sont écrites par le crawler.

| Table | Rôle | Champs principaux |
| --- | --- | --- |
| `sources` | Registre des sources | id, organisation, famille, types, region, url, methode, selecteur, vitesse, frequence\_min, mots\_declencheurs, langue, priorite, actif, notes |
| `keywords` | Requêtes de recherche | id, requete, langue, type, domaine, actif |
| `snapshots` | Dernière capture de chaque source | source\_id, contenu\_normalise, empreinte (SHA-256), etag, last\_modified, verifie\_le, statut, echecs\_consecutifs |
| `opportunities` | Fiches structurées | voir ci-dessous |
| `editions` | Historique des éditions récurrentes | programme\_id, annee, ouverture, cloture, source\_url |
| `alerts` | Alertes envoyées | opportunity\_id, canal, niveau, envoyee\_le |
| `feedback` | Retours de l'utilisateur | opportunity\_id, action (postulé, ignoré, à préparer), le |

**Fiche d'opportunité (`opportunities`)**

| Champ | Contenu |
| --- | --- |
| id | Empreinte de l'URL normalisée |
| titre, organisation | Tels que publiés |
| type, famille, vitesse | Les trois étiquettes (section 2) |
| domaines | cyber, ia, reseaux, cloud, autre (plusieurs possibles) |
| eligibilite | Pays ou régions admis, à distance oui/non, âge max, diplôme requis |
| cout | gratuit, partiel, payant, inconnu |
| langue | fr, en, autre |
| ouverture, date\_limite, debut | Dates ISO, vides si inconnues |
| url, source\_id | Lien officiel et source qui l'a fournie |
| premiere\_detection, premiere\_source | Date et source de la première détection |
| score, drapeaux | Score 0–100 et alertes anti-arnaque |
| statut | nouveau, alerté, postulé, ignoré, expiré |

## 5. Filtrage, score et anti-arnaque

Chaque fiche reçoit un score sur 100 ; le seuil décide du canal d'alerte, et un drapeau d'arnaque l'exclut quel que soit son score.

| Critère | Points | Règle |
| --- | --- | --- |
| Éligibilité | 0 à 40 | 40 si le Burkina Faso, l'Afrique, l'EMEA, l'Afrique de l'Ouest, les pays en développement ou le monde entier sont admis, ou si c'est à distance sans restriction ; 20 si inconnue ; 0 si exclu |
| Domaine | 0 à 25 | 25 pour cyber, IA, réseaux ou cloud ; 10 pour l'informatique en général ; 0 sinon |
| Coût | 0 à 15 | 15 gratuit ou entièrement financé ; 8 partiel ; 4 inconnu ; 0 payant |
| Urgence | 0 à 20 | 20 si vitesse B ou date limite sous 7 jours ; 10 sous 30 jours ; 5 sinon |

| Score | Canal |
| --- | --- |
| ≥ 70 | Alerte Telegram immédiate |
| 40 à 69 | Résumé quotidien |
| < 40 | Archive (visible dans le tableau de bord) |

**Drapeaux anti-arnaque** (exclusion automatique, visible dans le tableau de bord avec la raison)

- Frais de dossier, d'inscription ou de « traitement » demandés pour une bourse ou un emploi.
- Contact uniquement par WhatsApp, Telegram ou numéro de téléphone, sans site officiel.
- Promesse de visa, d'admission ou de sélection garantie.
- Domaine qui imite une organisation connue (faute de frappe, sous-domaine trompeur).
- Date limite déjà passée ou édition d'une année antérieure republiée (marquée « périmée », pas « arnaque »).

Les poids et seuils sont dans un fichier de configuration, pour être ajustés avec les retours (table `feedback`).

## 6. Alertes et tableau de bord

Telegram est le canal principal : léger en données, notifications instantanées, gratuit.

| Niveau | Déclencheur | Contenu |
| --- | --- | --- |
| Immédiat | Score ≥ 70, ou passage « fermé → ouvert » d'une source B | Titre, organisation, type, date limite, score, raison du score, lien officiel |
| Préparation | 14 jours avant une ouverture prédite (F11) | Programme, fenêtre prévue, pièces à préparer si connues |
| Résumé quotidien | Chaque jour à 7 h, heure de Ouagadougou (UTC+0) | Fiches de score 40 à 69, dates limites sous 7 jours, sources cassées, sources candidates (F12) |
| Résumé hebdomadaire | Lundi à 7 h | Bilan de la semaine, avance mesurée sur les sites relais |

**Retours par Telegram.** Chaque alerte porte un identifiant court. L'utilisateur répond au bot avec `/postule <id>`, `/ignore <id>` ou `/prepare <id>` ; le crawler lit ces messages à chaque exécution (méthode `getUpdates` de l'API Telegram, sans serveur permanent) et les écrit dans `feedback`.

**Tableau de bord.** Une page statique générée à chaque exécution et publiée sur GitHub Pages : liste filtrable par type, famille, domaine, vitesse, statut et score ; calendrier des dates limites ; état de santé des sources. Elle ne contient aucune donnée personnelle.

## 7. Exigences non fonctionnelles

La contrainte qui prime sur toutes les autres : zéro dépense, en développement comme en fonctionnement.

| ID | Exigence | Détail |
| --- | --- | --- |
| N1 | Coût zéro | Uniquement des services gratuits sans carte bancaire : GitHub (Actions, Pages, Secrets), Telegram, Gmail, offres gratuites d'IA. Aucune dépendance payante. |
| N2 | Exécution | GitHub Actions planifié sur un dépôt public (minutes gratuites illimitées). Un seul run à la fois (`concurrency`), durée cible < 5 min par run. |
| N3 | Activité du dépôt | GitHub désactive les tâches planifiées d'un dépôt public après 60 jours sans activité : le commit de la base à chaque run maintient le dépôt actif. |
| N4 | Respect des sites | Lire et respecter robots.txt ; au plus 1 requête toutes les 5 s par domaine ; User-Agent identifiant le projet avec un lien vers le dépôt ; pas de scraping de sites qui l'interdisent dans leurs conditions (LinkedIn, X). |
| N5 | IA sobre | Appels IA uniquement sur les changements détectés ; bascule automatique entre fournisseurs gratuits ; repli sur les règles si les quotas sont épuisés. Le pipeline fonctionne sans IA. |
| N6 | Fiabilité | 3 tentatives avec attente croissante par requête ; une source en erreur n'arrête jamais le run ; état de santé par source (F13). |
| N7 | Sécurité | Token Telegram, mot de passe d'application Gmail et clés d'API uniquement dans GitHub Secrets, jamais dans le code ni les logs. Aucune donnée personnelle dans le dépôt public. |
| N8 | Maintenabilité | Ajouter une source ou un mot-clé = une ligne dans la feuille, sans code. Ajouter une méthode de collecte = un module. Tests unitaires pour chaque collecteur et pour le score. |
| N9 | Langue | Code et noms techniques en anglais ; messages, alertes et tableau de bord en français. |
| N10 | Observabilité | Journal de chaque run (sources vérifiées, changements, alertes, erreurs) conservé dans les logs GitHub Actions. |

## 8. Architecture technique

Un programme Python lancé par GitHub Actions, qui lit sa configuration en CSV, garde son état dans un fichier SQLite commité dans le dépôt, et publie ses résultats sur Telegram et GitHub Pages.

| Besoin | Choix |
| --- | --- |
| Langage | Python 3.12 |
| Requêtes HTTP | httpx (asynchrone, limites par domaine) |
| Analyse HTML | selectolax |
| Flux RSS/Atom | feedparser |
| Pages JavaScript | Playwright (Chromium sans interface) |
| Boîte mail | imaplib (bibliothèque standard) |
| Schémas et validation | Pydantic |
| Stockage | SQLite (bibliothèque standard) |
| Dédoublonnage flou | rapidfuzz |
| IA d'extraction | API gratuites (Gemini, Groq) via httpx, derrière une interface commune |
| Alertes | API Bot Telegram via httpx |
| Tableau de bord | Jinja2 → HTML statique → GitHub Pages |
| Qualité | pytest, ruff |

**Planification**

| Workflow | Fréquence | Travail |
| --- | --- | --- |
| `crawl.yml` | Toutes les 15 min | Sources B, lecture des retours Telegram, alertes immédiates |
| `daily.yml` | Chaque jour à 6 h 30 UTC | Sources A et C, mots-clés, prédiction, découverte, résumé quotidien |
| `pages.yml` | Après chaque run | Regénération et publication du tableau de bord |

**Arborescence du dépôt**

```
veille-opportunites/
├── .github/workflows/      crawl.yml, daily.yml, pages.yml
├── config/
│   ├── sources.csv         export de l'onglet « Registre »
│   ├── keywords.csv        export de l'onglet « Mots-clés »
│   └── settings.yaml       poids du score, seuils, fréquences
├── crawler/
│   ├── main.py             point d'entrée (CLI)
│   ├── scheduler.py
│   ├── collectors/         rss.py, api/, html.py, browser.py, mail.py, keyword.py
│   ├── detect.py
│   ├── extract.py          règles + IA
│   ├── classify.py, dedup.py, score.py
│   ├── predict.py, discover.py
│   ├── notify/             telegram.py, digest.py
│   ├── storage.py          SQLite
│   └── dashboard/          génération de la page statique
├── data/veille.db
├── tests/
├── docs/cahier-des-charges.md
├── CLAUDE.md
├── pyproject.toml
└── README.md
```

## 9. Plan de livraison et critères d'acceptation

Trois versions ; chacune est utilisable seule, et la v0 doit envoyer de vraies alertes dès la fin de sa deuxième semaine.

**v0 — alertes de base (environ 2 semaines)**

- [ ] Dépôt, `pyproject.toml`, `CLAUDE.md`, tests et lint configurés
- [ ] Import de `sources.csv` et `keywords.csv` dans SQLite (F1)
- [ ] Collecteurs `rss`, `api` (Greenhouse, Lever) et `html` (F3, F4)
- [ ] Détection de changements sur la zone utile (F5)
- [ ] Alerte Telegram brute pour chaque changement d'une source B (F10)
- [ ] Workflows `crawl.yml` et `daily.yml`, secrets dans GitHub Secrets (N2, N7)
- [ ] Les sources marquées `v0` dans la feuille sont surveillées

Acceptée quand : une modification faite sur une page de test est reçue sur Telegram en moins de 30 min, sans action manuelle, pendant 7 jours sans run en échec.

**v1 — fiches, score et mots-clés**

- [ ] Collecteur `motcle` (Google News RSS, Google Alerts RSS, recherche RSS WordPress) et collecteurs Workable, Recruitee, ReliefWeb, RemoteOK, Remotive, HN Algolia, GitHub et Algora
- [ ] Extraction règles + IA avec schéma Pydantic (F6), classement (F7)
- [ ] Dédoublonnage avec première détection (F8)
- [ ] Score et drapeaux anti-arnaque (F9, section 5)
- [ ] Trois niveaux d'alerte et résumé quotidien (section 6)
- [ ] Retours `/postule`, `/ignore`, `/prepare`

Acceptée quand : sur une semaine, moins de 20 % des alertes immédiates sont marquées `/ignore`, et aucune opportunité n'est alertée deux fois.

**v2 — anticipation et autonomie**

- [ ] Collecteurs `navigateur` (Playwright) et `mail` (IMAP), plus les collecteurs telegram et reddit
- [ ] Prédiction des éditions et alertes de préparation (F11)
- [ ] Découverte de sources candidates (F12)
- [ ] Santé des sources (F13)
- [ ] Tableau de bord GitHub Pages

Acceptée quand : au moins une alerte de préparation arrive 14 jours avant une ouverture réelle, et le résumé hebdomadaire affiche l'avance médiane sur les sites relais.

## 10. Annexe : démarrer le projet

Avant la première session, place ce cahier des charges (export Markdown) dans `docs/cahier-des-charges.md` et les deux onglets de la feuille (export CSV) dans `config/sources.csv` et `config/keywords.csv`.