---
name: verify-alcove
description: Prouver un lot Alcove en conduisant la vraie app comme un utilisateur, captures à l'appui. À utiliser avant de dire done, mergé ou déployé, et pour tout balayage de régression.
---

# Verify Alcove

Pas de preuve, pas de done. Un lot est prouvé en conduisant la vraie app
comme Guilhem le ferait, avec une preuve qu'il peut juger à l'œil :
captures de la vraie surface, vidéo courte pour les flux, sortie réelle.
Tests unitaires et prose d'agent sont des preuves d'appui, jamais la preuve.
Son verdict sur appareil réel bat tout résultat de labo.

## 1. Choisir la surface

Deux surfaces, dans cet ordre de préférence :

1. **Prod avec comptes dummy** (défaut pour un lot déployé). Prod :
   `https://app-alcove.codicam.fr`, conteneur `alcove-pad-1` sur node-01,
   app sur `127.0.0.1:18000`, Keycloak sur `127.0.0.1:18080` (node-01).
   On y accède par tunnels SSH depuis la machine de l'agent, jamais en
   exposant un port.
2. **Instance fraîche** (lot non déployé, migration, auth, suppression).
   `docker-compose.test.yml` donne Postgres `127.0.0.1:55432` et Redis
   `127.0.0.1:56379` épinglés ; les tests d'intégration s'en servent via
   `TEST_DATABASE_URL` / `TEST_REDIS_URL` et se sautent seuls sans elles.
   Ne jamais lancer un build docker local sur node-01 (voir AGENTS.md) :
   instance fraîche = CI ou stack de test déjà prévue, pas un build maison.

Jamais les identifiants de Guilhem. Comptes dummy autorisés : `test-01`
(admin) à `test-10`, créés le 2026-12-27. Leurs identifiants vivent dans
un fichier root mode 600 sur node-01 (`/srv/alcove/test-accounts-20261227.txt`) :
les lire par SSH `sudo -n cat`, les passer en variable d'environnement au
script de preuve, ne jamais les imprimer, logger, committer ni mettre
dans un rapport. Un mot de passe dummy affiché dans une sortie = rotation
immédiate des 10 comptes et révocation des sessions, incident clos seulement
après preuve.

## 2. Doctor : l'instance est-elle fraîche et la bonne ?

Avant de conduire quoi que ce soit, vérifier et noter :

- SHA déployé : `docker ps` sur node-01, image `alcove:sha-<sha>` du
  conteneur `alcove-pad-1`, comparé au SHA du lot. Prouver un autre SHA
  que celui du lot ne prouve rien.
- Santé : 13/13 conteneurs healthy, démo lecture seule (écriture = 403),
  disque node-01 sous 85 %.
- Tunnels ouverts : `curl http://127.0.0.1:18000/` et `:18080` répondent
  depuis la machine de l'agent. Sinon ouvrir :
  `ssh -L 18000:127.0.0.1:18000 -L 18080:127.0.0.1:18080 <node-01>`.
- Session dummy propre : login `test-02` (acteur) et `test-03` (étranger),
  `GET /api/users/me?slim=1` = 200 pour les deux, bibliothèque dummy sans
  reste d'une preuve précédente (pré-nettoyer par préfixe de stamp).
- Horloge : les dates relatives des captures doivent être celles du jour ;
  un contenu « récent » vieux de 3 jours signale une instance périmée.

Si le doctor échoue, le lot n'est pas prouvable : le dire, réparer la
surface ou attendre, ne pas conduire sur une instance douteuse.

## 3. Conduire comme un utilisateur

- Lire d'abord le fichier de zone concerné dans `features/` (un seul,
  pas tout le corpus), puis conduire chaque point d'entrée que le lot
  touche, plus les voisins qu'il peut casser.
- Harnais prouvé : Playwright (`playwright-core` + chromium headless shell)
  depuis la machine de l'agent, `host-resolver-rules` mappant
  `app-alcove.codicam.fr` et `auth-alcove.codicam.fr` sur `127.0.0.1`,
  login Keycloak par formulaire HTTP puis cookie `session_id` injecté
  dans le contexte navigateur, `localStorage` : `alcove_onboarded=1`,
  langue `fr`. Modèle vivant : les scripts `verify.mjs` des lots
  précédents dans les journaux de preuve du workspace de Guilhem.
- L'API sert à semer et à vérifier l'état, l'UI sert à prouver. Un check
  qui ne passe que par l'API ne prouve pas que l'utilisateur voit la chose.
  Au moins un passage UI complet par lot : cliquer, taper, voir le résultat.
- Données à échelle réelle quand le lot touche listes, recherche ou perf :
  semer des centaines de pads dummy bornés, pas trois. Rien de
  proportionnel à la taille de bibliothèque ne doit passer.
- Étranger systématique : `test-03` ne voit ni le pad, ni son titre, ni
  son existence (404, résultats vides). Viewer : voit, ne modifie pas (403).
- Stamp unique par run dans chaque objet créé (`preuve-<lot>-<stamp>`) :
  c'est ce qui rend le nettoyage et l'audit possibles.

## 4. Capturer la preuve

- Desktop 1280×900 et mobile 390×844 minimum, 360 si le lot touche le
  mobile. Nommer `captures/<zone>-<desktop-1280|mobile-390>-<date>.png`.
- Lire chaque capture à l'œil avant de la joindre : violet `#534AB7` matte,
  zéro débordement, texte lisible, pas de squelette de chargement pris
  pour un état final. Une capture qu'on n'a pas regardée n'est pas une preuve.
- Flux = vidéo courte ou série de captures avant/après. État = capture.
- Checks chiffrés en JSON à côté des captures (`verify-results.json`),
  un check par affirmation du rapport. Le rapport ne dit que ce que les
  checks et les captures montrent.

## 5. Nettoyer

- Purger tout objet dummy créé : pads (archive confirmée ou DELETE),
  cartes, sources, conversations, tokens API créés pour la preuve.
  Compter purgés/total et l'écrire dans le rapport ; un reste non purgé
  est un échec de preuve, pas un détail.
- Fermer tunnels et navigateur. Ne rien laisser tourner sur node-01.
- Si la purge échoue, le dire avec les ids restants : Guilhem ne doit
  jamais découvrir un reste dummy dans sa bibliothèque.

## 6. Rapporter

Langage produit : ce qu'il peut voir ou faire maintenant, ce qui reste,
santé en une demi-phrase. Captures jointes au même message. Dire
platement ce qui n'a pas été conduit et ce qui reste non vérifié
(appareil réel, lecteur d'écran, voix, iOS…). Si la preuve échoue, le lot
n'est pas done : corriger, reconduire, recapturer. Ne jamais livrer le
compte rendu à la place de la preuve.

## Carte des fonctions

`features/INDEX.md` donne l'ordre de balayage pour une régression
complète. Chaque fichier de zone répond aux mêmes quatre questions :
quoi existe, comment l'utilisateur y arrive, comment l'agent le conduit,
ce qui ment d'habitude. La carte se maintient comme du code : une UI qui
change met à jour son fichier de zone dans la même PR, sinon la carte
ment et la prochaine preuve conduit à côté.

## Pièges mesurés le 2026-12-30 (test #469, 21/21 après corrections)

- Le navigateur headless hérite des variables proxy de l'environnement de
  l'agent : purger `http_proxy`/`https_proxy` (et majuscules) dans le
  script avant lancement, plus `--no-proxy-server`, sinon
  `ERR_TUNNEL_CONNECTION_FAILED`. Le helper qui lit les identifiants dummy
  par SSH, lui, a besoin du proxy : ne pas purger dans le processus parent.
- Conduire en `http://127.0.0.1:18000` casse toutes les écritures cookie :
  garde CSRF, `Origin` doit être l'origine publique. Conduire sur le vrai
  domaine : tunnels SSH 18000/18080, terminateur TLS local auto-signé sur
  443 pour `app-alcove.codicam.fr` et `auth-alcove.codicam.fr` vers les
  tunnels, `host-resolver-rules` MAP des deux domaines sur 127.0.0.1,
  `--ignore-certificate-errors`. Réécrire l'en-tête Origin par interception
  ne marche pas, Chromium le protège.
- Créer un pad par API v1 n'accepte pas `tags` (422 extra_forbidden) :
  créer, puis `PATCH /api/v1/pads/{id}` avec `If-Match: "<updated_at>"`.
- Mobile émulé : cliquer le titre d'une carte sélectionne le texte et
  n'ouvre rien. Chercher le pad, puis `touchscreen.tap` au centre de la
  carte. Un check mobile qui ne voit que le dashboard ne prouve pas le pad.
