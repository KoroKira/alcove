# Checklist de soumission — stores d'extensions (#66)

État : **rien n'est soumis**. Cette checklist prépare une soumission
manuelle par Guilhem quand il la décidera ; aucun compte développeur,
aucun envoi automatique, aucun secret dans le dépôt.

## Commun aux deux stores

- [ ] `./package.sh` produit `dist/alcove-capture-<version>-chrome.zip`
      et `-firefox.zip` ; vérifier que le zip ne contient que
      `manifest.json`, `popup.html/css/js`, `clipper-core.js`, `icons/`
      (pas de tests, pas de docs, aucun secret, aucun code distant —
      tout le JS est embarqué, CSP par défaut MV3).
- [ ] Version du manifest incrémentée à chaque soumission (0.2.0
      actuellement) ; même version sur les deux stores.
- [ ] Icônes 16/48/128 présentes (`icons/`) ; prévoir en plus les
      visuels store : capture du popup (sélection, page, écran,
      destination), tuile promo Chrome 440×280, captures 1280×800 ou
      640×400. DA violette #534AB7 mate, aucun néon/gradient.
- [ ] Description courte + longue (FR et EN), catégorie « Productivité »,
      site `https://alcove.codicam.fr`, email de support.
- [ ] Politique de confidentialité publiée (URL stable) décrivant :
      aucune collecte par l'éditeur ; le contenu clippé (sélection,
      texte de page, capture d'écran, URL, titre) n'est envoyé qu'à
      l'instance Alcove configurée par l'utilisateur, avec son token ;
      instance et token stockés localement (`storage`) ; pas
      d'analytics, pas de tiers.
- [ ] Compte/instance de test pour les reviewers : instance de démo
      jetable + token `capture:write` créé pour la review, avec les
      étapes de test écrites (installer, coller URL + token, clipper
      sélection/page/écran, choisir une destination). Ne jamais donner
      un token de production ni le mot de passe de Guilhem.
- [ ] Justifications de permissions prêtes (texte ci-dessous).

## Justifications de permissions (à coller dans les formulaires)

- `activeTab` : lire le titre, l'URL et la sélection de l'onglet actif
  quand l'utilisateur ouvre le popup, et capturer l'onglet visible
  (`tabs.captureVisibleTab`) quand il choisit le mode Écran. Aucun accès
  aux autres onglets, aucun accès en arrière-plan.
- `scripting` : injecter, à la demande, le collecteur de texte nettoyé
  et la lecture de sélection dans l'onglet actif uniquement.
- `storage` : conserver localement l'URL d'instance, le token API, le
  dernier mode et la dernière destination.
- `optional_host_permissions` (`https://*/*`, `http://*/*`) : l'instance
  Alcove est auto-hébergée, son origine est inconnue à l'avance ;
  l'accès n'est demandé que pour l'origine exacte saisie par
  l'utilisateur, au clic sur « Enregistrer », et ne sert qu'aux appels
  API vers cette instance. Aucun accès hôte par défaut.

## Chrome Web Store

- [ ] Compte développeur Chrome Web Store (frais unique, identité) —
      à créer par Guilhem.
- [ ] Fiche : nom « Alcove Capture », description, captures, tuile
      promo, catégorie Productivité, langue FR (+ EN).
- [ ] Onglet Confidentialité : objectif unique (« clipper du contenu web
      dans son instance Alcove »), justifications de permissions
      ci-dessus, déclaration d'utilisation des données (contenu de site
      web et activité de navigation envoyés uniquement au serveur
      configuré par l'utilisateur ; pas de vente, pas d'usage hors
      objectif, pas de transfert à des tiers), URL de politique de
      confidentialité.
- [ ] Instructions de test pour le reviewer (instance + token de démo).
- [ ] Soumettre en « non répertorié » d'abord si on veut un test réel
      avant publication publique ; décider explicitement avant de
      passer en public.

## Firefox Add-ons (AMO)

- [ ] Compte AMO — à créer par Guilhem. L'ID gecko est déjà fixé dans
      le manifest (`alcove-capture@codicam.fr`, min 115).
- [ ] Déclaration de collecte de données AMO (exigée pour les nouvelles
      extensions) : déclarer le contenu de site web transmis au serveur
      configuré par l'utilisateur ; vérifier le champ
      `browser_specific_settings.gecko.data_collection_permissions`
      attendu au moment de la soumission et l'ajouter si AMO l'exige.
- [ ] Code source : l'extension est du JS non minifié sans build ;
      joindre le dépôt/zip source si AMO le demande, avec la note
      « aucun build, fichiers tels quels ».
- [ ] Fiche AMO : description, captures, catégories, politique de
      confidentialité (même URL que Chrome), notes de version.
- [ ] Choisir « répertorié » vs auto-distribution signée ; la signature
      AMO est requise dans les deux cas pour une installation durable
      (le chargement temporaire actuel ne survit pas au redémarrage).

## Avant chaque mise à jour

- [ ] `node --test extensions/browser/clipper-core.test.mjs` vert.
- [ ] Test manuel Chromium (extension chargée) : sélection, page,
      écran, destination existante, token invalide, instance injoignable.
- [ ] Test manuel Firefox : mêmes parcours (capture d'écran incluse).
- [ ] Bump de version + notes de version FR/EN.
- [ ] Aucun secret, aucun token de test réel dans le zip ni la fiche.
