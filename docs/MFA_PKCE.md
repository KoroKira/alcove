# MFA (TOTP) et PKCE S256 — guide opérateur et utilisateur

Issue #257 (backlog Agent + Europe Compliant). Ce document décrit ce qui est
livré dans le repo, comment l'activer sur une instance, et ce qui reste une
décision explicite de l'opérateur. Il ne vaut pas promesse de conformité à
un référentiel quelconque : il décrit des mécanismes précis, vérifiables
dans le code et par les tests cités.

Rappel de modèle : Alcove n'est jamais proposé en SaaS public et aucun
compte n'est créé sur l'infrastructure de l'éditeur. Tout ce qui suit
s'applique à l'instance du client, qu'elle soit self-managed ou installée
/ infogérée chez le client. Les comptes, les facteurs MFA et les clés
restent la propriété du client.

## Ce qui est livré

### PKCE S256 + nonce sur le login web (et desktop)

- Le backend génère, pour chaque tentative de connexion, un
  `code_verifier` PKCE (RFC 7636) et un `nonce` OIDC. Seuls le challenge
  S256 et le nonce partent dans l'URL d'autorisation ; le verifier reste
  côté serveur, dans l'enregistrement d'état one-time (Redis, clé hachée,
  TTL 10 minutes, consommé une seule fois au callback).
- Le callback présente le `code_verifier` à l'échange de code et vérifie
  la signature, l'émetteur, l'audience et le `nonce` du jeton d'identité.
  Un callback sans verifier, ou avec un nonce qui ne correspond pas à la
  tentative, est refusé et renvoie vers l'écran de connexion.
- Le client desktop (Tauri) passe par le même `/api/auth/login`
  serveur : il bénéficie du même PKCE sans code spécifique.
- `scripts/setup.sh` crée le client OIDC des nouvelles installations
  avec l'attribut `pkce.code.challenge.method=S256` : Keycloak refuse
  alors toute autorisation sans challenge S256. Sur une installation
  existante, c'est `scripts/configure-keycloak-mfa.sh --apply` qui pose
  cet attribut (voir ordre d'activation ci-dessous).

### MFA TOTP activable, imposable aux admins

- La politique OTP est versionnée dans `deploy/keycloak/alcove-realm.json`
  et `deploy/keycloak/master-realm.json` (TOTP, HmacSHA1, 6 chiffres,
  période 30 s, code non réutilisable). `scripts/harden-keycloak-realm.sh`
  l'applique comme le reste du durcissement, en dry-run par défaut.
- `scripts/configure-keycloak-mfa.sh` (dry-run par défaut) gère ce qu'une
  fusion de realm ne peut pas exprimer sans risque :
  - actions requises `CONFIGURE_TOTP` et `CONFIGURE_RECOVERY_AUTHN_CODES`
    activées, jamais par défaut (personne n'est forcé à l'inscription) ;
  - formulaire « Recovery Authentication Code » du flow browser passé en
    `ALTERNATIVE` (il est désactivé dans le flow stock de Keycloak 26,
    donc les codes de récupération générés seraient inutilisables) ;
  - attribut PKCE S256 sur le client OIDC ;
  - rôle realm `admin` créé s'il est absent (les realms neufs ne l'ont
    pas, alors qu'Alcove s'en sert pour `is_admin`) ;
  - rapport, admin par admin, de qui a un facteur OTP et de qui ne l'a
    pas encore.
- `--apply --enforce-admins` assigne en plus l'action requise
  `CONFIGURE_TOTP` à chaque compte portant le rôle `admin` sans facteur
  OTP : sa prochaine connexion ne peut pas aboutir avant l'enrôlement.
  C'est le mécanisme d'imposition. Le script ne supprime jamais un
  facteur, ne touche jamais aux mots de passe, et refuse
  `--enforce-admins` sans `--apply`.

## Activer le MFA pour son propre compte (utilisateur)

1. Se connecter à Alcove, ouvrir le profil puis la console de compte
   Keycloak (lien « Compte » / `/api/auth/account`), ou aller sur
   `https://<domaine-auth>/realms/alcove/account/`.
2. Menu **Signing in** (Connexion) → **Authenticator application** →
   **Set up**. Scanner le QR code avec une application TOTP (FreeOTP,
   Google Authenticator, Microsoft Authenticator, ou équivalent), saisir
   le code à 6 chiffres, valider. Donner un nom reconnaissable à
   l'appareil.
3. Toujours dans **Signing in**, générer les **Recovery codes** et les
   conserver hors ligne (gestionnaire de mots de passe ou papier sous
   clé). Chaque code ne sert qu'une fois ; en régénérer invalide les
   anciens.
4. Se déconnecter et se reconnecter pour vérifier que le code TOTP est
   bien demandé après le mot de passe.

Un compte qui a enrôlé un facteur se le voit demander à chaque connexion
(flow conditionnel 2FA de Keycloak), qu'il soit admin ou non. L'activation
reste volontaire pour les comptes non-admin.

## Imposer le MFA aux admins (opérateur)

Ordre d'activation sur une instance existante, à ne pas inverser :

1. **Déployer d'abord le backend** qui envoie le challenge PKCE. Poser
   l'attribut PKCE sur le client avant ce déploiement refuserait toutes
   les connexions.
2. Appliquer le durcissement realm (politique OTP incluse) :
   `scripts/harden-keycloak-realm.sh` en dry-run, lire le diff, puis
   `--apply`.
3. `scripts/configure-keycloak-mfa.sh` en dry-run : lire le rapport
   (actions requises, flow, client, rôle `admin`, état OTP de chaque
   admin). Puis `--apply`. Tester une connexion réelle complète
   (web et, si utilisé, desktop).
4. Prévenir chaque admin, vérifier qu'il a son application TOTP et un
   endroit où ranger ses codes de récupération. Puis seulement
   `--apply --enforce-admins`. À sa prochaine connexion, chaque admin
   sans facteur devra enrôler son TOTP avant d'atteindre Alcove ; un
   admin déjà enrôlé n'est pas dérangé.
5. Vérifier dans la console Keycloak (Users → compte → Credentials) que
   chaque admin a bien un credential `otp`, et générer ses codes de
   récupération.

Le compte administrateur bootstrap du realm `master` mérite le même
traitement, mais séparément et en connaissance de cause : perdre son
facteur sans code de récupération verrouille toute l'instance. Le script
peut cibler ce realm (`--realm master --skip-client`), l'imposition y
reste une décision explicite de l'opérateur, jamais un effet de bord.

## Perte du facteur (téléphone perdu, application effacée)

La récupération ne doit pas devenir un contournement du MFA. Procédure :

1. **Code de récupération d'abord** : à l'écran OTP, choisir l'option de
   code de récupération et saisir un code non utilisé. Se reconnecter
   ensuite normalement, ré-enrôler un nouveau facteur et régénérer les
   codes (les anciens sont à considérer comme compromis si l'appareil a
   été perdu).
2. **Sans code de récupération**, seul un opérateur peut réinitialiser,
   après vérification d'identité par un canal indépendant (appel ou
   présence, jamais un simple email « c'est moi ») :
   - console Keycloak → Users → compte → Credentials → supprimer le
     credential `otp` perdu **et** le credential `recovery-authn-codes`
     (les codes de récupération restent un facteur valide tant qu'ils
     existent ; les laisser en place garderait une porte ouverte sur
     l'appareil perdu) ;
   - dans le même geste, réassigner l'action requise `CONFIGURE_TOTP`
     (onglet Required actions du compte, ou relancer
     `configure-keycloak-mfa.sh --apply --enforce-admins` pour un admin)
     pour que la prochaine connexion force un nouvel enrôlement au lieu
     d'ouvrir un accès mot-de-passe-seul ;
   - fermer les sessions actives du compte (onglet Sessions) ;
   - noter l'opération (qui, quand, canal de vérification) : les
     événements admin de Keycloak journalisent déjà l'action.
   Ne jamais supprimer le facteur sans réimposer l'enrôlement pour un
   admin, et ne jamais transmettre de mot de passe temporaire dans le
   même canal que la demande de réinitialisation.
3. Si c'est le **seul** admin et qu'aucun autre opérateur n'a accès à la
   console : il n'y a pas de porte dérobée dans Alcove. La récupération
   passe par l'accès hôte du client (console Keycloak via le compte
   bootstrap `master`, lui-même protégé par son propre facteur et ses
   codes de récupération). D'où la règle : au moins deux comptes admin
   enrôlés, ou les codes de récupération du bootstrap conservés hors
   ligne, avant d'imposer le MFA.

## Vérification et preuves

- Tests unitaires : `src/backend/tests/test_pkce_login.py` (vecteur
  RFC 7636, forme du verifier, URL d'autorisation sans verifier, refus
  de callback sans PKCE, nonce accepté/rejeté sur jeton signé RS256),
  `test_oidc_state.py`, gardes statiques dans
  `test_security_hardening_config.py` (politique OTP versionnée, PKCE
  dans `setup.sh`, script MFA dry-run et sans suppression de credential).
- Preuve bout en bout sur Keycloak isolé jetable (jamais le realm de
  production) : enrôlement TOTP forcé pour un admin, refus sans code,
  connexion avec code, connexion par code de récupération, refus PKCE
  sans challenge et avec mauvais verifier. Le compte rendu daté est
  dans la PR qui livre ce document ; à refaire après toute montée de
  version majeure de Keycloak.

## Limites connues

- TOTP reste un facteur phishable en temps réel ; WebAuthn/passkeys sont
  disponibles dans Keycloak (actions requises présentes) mais leur
  imposition n'est pas livrée ici.
- L'imposition couvre les comptes portant le rôle realm `admin` au
  moment où `--enforce-admins` tourne : un admin créé ensuite doit être
  enrôlé (relancer le script, il est idempotent, ou assigner l'action
  requise à la création du compte).
- Le MFA protège la connexion Keycloak ; il ne remplace ni les
  sauvegardes, ni la protection de la console d'administration, ni la
  revue des sessions.
