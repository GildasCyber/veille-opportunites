# Sécurité

Ce dépôt est public. Il ne contient aucun secret : les jetons (Telegram, clés d'IA, flux
Google Alerts) sont dans GitHub Secrets et sont masqués dans les journaux.

## Signaler une faille

Merci de **ne pas** ouvrir d'issue publique. Utilise le bouton « Report a vulnerability »
de l'onglet *Security* du dépôt (signalement privé). Réponse sous quelques jours.

## Ce qui est en place

- Aucun secret dans le code ; chaque secret est lu depuis l'environnement et masqué dans
  les journaux (`crawler/logsafe.py`).
- Workflows avec le minimum de droits ; seul `daily` peut écrire dans le dépôt.
- Le bot Telegram n'écoute que le chat configuré (`TELEGRAM_CHAT_ID`).
- Le tableau de bord n'affiche le contenu des sites que comme du texte, n'accepte que des
  liens `http(s)` et interdit tout chargement externe (Content-Security-Policy).
- Dependabot propose les mises à jour des actions et des dépendances.
