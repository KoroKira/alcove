# Hébergement tiers qualifié : option pour le client, jamais un SaaS du mainteneur

Statut : brouillon de travail daté du 2026-12-18, à faire relire par un
juriste en droit du numérique et/ou un DPO avant tout usage contractuel ou
commercial. Ce document n'est pas un avis juridique, pas une garantie et
pas une promesse de conformité. Il prépare une conversation avec le client ;
il ne la remplace pas.

Référence produit : `main` à `f05b1c0` (2026-12-18). Sources externes
vérifiées le 2026-12-18 (voir « Sources officielles » en fin de document).
Les statuts de qualification évoluent : revérifier au catalogue ANSSI
avant tout devis, toute réponse à un appel d'offres et tout contrat.

## 1. Le modèle, sans ambiguïté

- **Jamais de SaaS public** : aucun compte client n'est créé sur
  l'infrastructure du mainteneur d'Alcove. L'instance du mainteneur est
  personnelle, avec démo en lecture seule et invitations ; ce n'est pas
  l'offre commerciale hébergée.
- **Self-managed** : le client installe et exploite Alcove seul,
  gratuitement, sous licence MIT, où il veut.
- **Installation clé en main** : le mainteneur installe, configure, migre
  et forme, sur l'infrastructure du client ou chez l'hébergeur choisi par
  le client.
- **Infogérance / support** : le mainteneur exploite une instance qui
  reste chez le client, avec accès technique révocable et journalisé ;
  le client reste propriétaire de l'infrastructure, des comptes, des
  sauvegardes et des clés.

Quand le client n'a pas d'infrastructure adaptée, ou quand son cadre
l'exige (données sensibles, secteur régulé, doctrine interne), une option
supplémentaire peut lui être proposée : **louer lui-même** une offre
d'hébergement tierce, y compris une offre qualifiée SecNumCloud par
l'ANSSI, et y faire installer Alcove. C'est l'objet de ce document.

## 2. Ce que SecNumCloud qualifie, et ce qu'il ne qualifie pas

SecNumCloud est la qualification délivrée par l'ANSSI à un **service
d'informatique en nuage précis** (IaaS, PaaS, CaaS ou SaaS), dans un
périmètre écrit, après évaluation par un centre agréé, sur la base du
référentiel d'exigences SecNumCloud v3.2. L'ANSSI publie la liste des
prestataires en cours de qualification et renvoie à son catalogue des
produits et services qualifiés, mis à jour au moins une fois par mois,
qui donne pour chaque service la décision et ses dates de validité.

Limites à écrire noir sur blanc, dans tout devis et tout échange :

1. **Aucun transfert de qualification à Alcove.** Héberger Alcove sur une
   offre qualifiée ne rend pas Alcove qualifié, certifié ou homologué.
   Alcove, logiciel auto-hébergé sous licence MIT, n'a fait l'objet
   d'aucune évaluation SecNumCloud à la date de ce document. La
   qualification couvre le service de l'hébergeur, pas l'application que
   le client y dépose, ni sa configuration, ni ses données.
2. **Le périmètre est celui de l'offre nommée, pas de l'hébergeur.**
   Un même hébergeur vend des offres qualifiées et des offres qui ne le
   sont pas, parfois sur le même compte. Seul le service exact nommé
   dans la décision ANSSI est dans le périmètre ; tout service voisin
   (Kubernetes managé, base managée, IA managée, stockage d'une autre
   gamme) est hors périmètre tant qu'il n'est pas nommé.
3. **Une qualification a une date de fin.** Elle est délivrée pour une
   durée limitée, avec surveillance ; un renouvellement n'est jamais
   garanti. Le contrat client-hébergeur doit prévoir ce qui se passe si
   la qualification n'est pas renouvelée ou est retirée.
4. **« En cours de qualification » ne vaut pas qualification.** Un
   prestataire listé par l'ANSSI parmi les projets en cours n'est pas
   qualifié tant que la décision n'est pas publiée au catalogue.
5. **SecNumCloud ne remplace pas le reste** : analyse RGPD du client
   (rôles, registre, AIPD si nécessaire), homologation éventuelle de son
   système d'information, exigences sectorielles (par exemple HDS pour
   des données de santé, qui est une certification distincte), politique
   de sauvegarde et de sortie. L'hébergeur qualifié facilite certains de
   ces dossiers, il ne les clôt pas.
6. **Aucune promesse du mainteneur** : pas d'astreinte 24/7, pas de
   pénalités de disponibilité, pas de promesse SecNumCloud ou HDS au
   nom d'Alcove, pas de fourniture de modèles IA (le client choisit et
   paie son fournisseur, ou tourne en local).

## 3. Qui contracte avec qui

```text
Client ──contrat d'hébergement──> Hébergeur tiers (compte, facture,
│                                  données et clés au nom du client)
│
└──contrat d'installation / infogérance──> Mainteneur d'Alcove
     (prestation sur l'instance du client, accès révocable et journalisé)
```

- Le contrat d'hébergement est **entre le client et l'hébergeur**,
  jamais un SaaS du mainteneur : le compte, la facturation, les
  identifiants d'administration cloud et les sauvegardes appartiennent
  au client dès le premier jour.
- Le mainteneur n'avance pas les frais d'hébergement, ne revend pas
  l'offre de l'hébergeur et ne perçoit pas de commission à ce titre à la
  date de ce document ; si cela changeait un jour, ce serait écrit dans
  le devis avant signature.
- Le choix de l'hébergeur appartient au client. La liste ci-dessous est
  un point de départ documenté, pas une recommandation exclusive : le
  client peut imposer son hébergeur, son marché public ou son accord
  cadre.
- En fin de prestation, le mainteneur restitue et révoque ses accès ;
  l'instance, les données et le contrat d'hébergement restent chez le
  client, qui peut continuer seul (voir
  [SORTIE-EXPORT.md](SORTIE-EXPORT.md)).

## 4. Offres qualifiées nommées, état vérifié le 2026-12-18

Périmètre retenu : offres IaaS/PaaS sur lesquelles une instance Alcove
(VM Linux ou conteneurs) peut techniquement tourner. Les offres SaaS
qualifiées d'autres éditeurs (bureautique, éducation, etc.) ne sont pas
des hébergements pour Alcove et ne sont pas listées ici. Le catalogue
ANSSI reste la seule source qui fait foi ; les dates ci-dessous sont
celles publiées par l'ANSSI ou par l'hébergeur à la date de vérification
et doivent être reconfirmées avant engagement.

| Hébergeur | Offre qualifiée nommée | Type | État daté à revérifier |
| --- | --- | --- | --- |
| OVHcloud | SNC Cloud Platform | IaaS (cloud public à l'usage) | Qualification annoncée par OVHcloud le 2026-09-01 ; troisième offre qualifiée de l'hébergeur. |
| OVHcloud | Bare Metal Pod | IaaS (serveurs dédiés isolés) | Qualifiée depuis le 2025-03-24, validité annoncée jusqu'au 2028-03-24. |
| OVHcloud | Hosted Private Cloud powered by VMware | IaaS (cloud privé hébergé) | Qualifiée depuis le 2023-12-28, validité annoncée jusqu'au 2026-12-29 : échéance imminente à la date de ce document, renouvellement à vérifier avant tout choix. |
| Outscale (Dassault Systèmes) | IaaS Cloud on Demand | IaaS | Offre IaaS qualifiée de longue date ; renouvellement annoncé fin 2026, dates exactes à reconfirmer au catalogue ANSSI. |
| Cloud Temple | IaaS Secure Temple | IaaS | Qualification SecNumCloud v3.2, validité publiée par l'hébergeur jusqu'au 2028-05-30. |
| Cloud Temple | PaaS OpenShift | PaaS | Qualification SecNumCloud v3.2, validité publiée par l'hébergeur jusqu'au 2028-05-30. |
| Numspot | Plateforme de services cloud (offre IaaS) | IaaS | Qualification annoncée par Numspot le 2026-09-01 pour l'IaaS ; la partie PaaS est annoncée en cours de qualification, donc hors périmètre à ce jour. |
| Orange Business | Cloud Avenue SecNum | IaaS | Qualification annoncée le 2025-07-16, hébergée au datacenter Orange de Grenoble selon l'hébergeur. |
| Orange Business | Cloud Avenue SecNum Dynamic | IaaS | Qualification annoncée le 2026-10-07, environnements dédiés sur deux datacenters en France selon l'hébergeur. |

Autres prestataires dont des offres IaaS figurent au catalogue ANSSI à
la date de vérification, non évalués ici pour l'adéquation à Alcove :
Cegedim (CegNumCloud Secured IaaS), Ecritel (Ecritel Secure Cloud),
Free Pro (Dedicated Secure Cloud), Magellan (Magellan Cloud Services –
Secured Services), Thales Cloud Sécurisé / S3NS (Cloud de confiance
S3NS), Worldline (Worldline Cloud Services – Secured IaaS). Leur
présence dans cette phrase ne vaut ni recommandation ni évaluation ;
toute shortlist client repart du catalogue ANSSI du moment.

Points de vigilance par construction, valables pour toutes ces offres :

- **Coût et modèle de consommation** : plusieurs offres qualifiées sont
  des environnements dédiés ou réservés, dimensionnés à l'avance, avec
  un ticket d'entrée très supérieur à une VM de cloud public ordinaire.
  Le budget hébergement est celui du client, à chiffrer par l'hébergeur
  avant décision ; ce document ne donne aucun prix.
- **Services managés voisins hors périmètre** : base de données
  managée, Kubernetes managé ou API d'IA du même hébergeur ne sont dans
  le périmètre que s'ils sont nommés dans la décision. Par défaut,
  Alcove tourne en conteneurs sur une VM du périmètre qualifié, avec
  son PostgreSQL et son Keycloak dans la même VM ou le même réseau
  privé, plutôt que de dépendre d'un service managé hors périmètre.
- **Région et localisation** : vérifier par écrit où sont physiquement
  la VM, les sauvegardes et les journaux, et qui peut y accéder pour
  l'exploitation de l'hébergeur.
- **Réversibilité** : clause de récupération des données, formats
  d'export, délai et coût de sortie, à lire dans le contrat de
  l'hébergeur avant signature (voir [SORTIE-EXPORT.md](SORTIE-EXPORT.md)).

## 5. Hébergeurs UE sans qualification SecNumCloud, à ne pas confondre

Quand le cadre du client n'exige pas SecNumCloud, un hébergeur européen
ordinaire peut suffire. Ces exemples sont nommés pour éviter toute
confusion de vocabulaire, pas comme un classement :

| Hébergeur | Situation à la date de vérification |
| --- | --- |
| Scaleway (France) | **Pas qualifié SecNumCloud** au 2026-12-18 : l'ANSSI liste « Scaleway SecNumCloud (IaaS, PaaS) » parmi les projets en cours de qualification, et Scaleway écrit lui-même que la qualification n'est pas encore délivrée. Ne jamais le présenter comme qualifié avant publication de la décision. |
| Hetzner (Allemagne) | Pas de qualification SecNumCloud. L'hébergeur publie une certification ISO/IEC 27001:2022 couvrant ses datacenters de Nuremberg et Falkenstein (Allemagne) et Helsinki (Finlande), et une attestation BSI C5 Type 2 pour ses services cloud européens. Choisir explicitement une région UE ; l'hébergeur vend aussi des régions hors UE. |
| OVHcloud Public Cloud (gamme standard) | Hors périmètre qualifié : seules les trois offres nommées au §4 le sont. Une VM Public Cloud standard, même en France et sur le même compte qu'une offre qualifiée, n'est pas dans le périmètre SecNumCloud. |

Dans les trois cas, le contrat reste entre le client et l'hébergeur, et
aucune de ces options ne transforme Alcove en service qualifié.

## 6. Procédure d'installation générique chez un hébergeur tiers

**État de preuve, écrit franchement : à la date du 2026-12-18, Alcove
n'a été installé et testé chez aucun des hébergeurs nommés ci-dessus.**
Aucun compte n'existe chez eux au nom du mainteneur. La procédure
ci-dessous est la procédure générique d'installation sur VM Linux,
déjà éprouvée sur VM vierge hors hébergeur qualifié (voir
[docs/INSTALL_CLIENT.md](../INSTALL_CLIENT.md) et
[SETUP.md](../../SETUP.md)) ; elle devra être rejouée et datée chez
l'hébergeur retenu, avec le client, avant toute promesse de délai ou de
résultat sur cette cible précise.

1. Le client ouvre le compte chez l'hébergeur à son nom, choisit l'offre
   nommée et la région, et fournit un accès technique borné et
   révocable pour l'installation (jamais ses identifiants personnels).
2. Provisionner une VM Linux (ou l'équivalent PaaS) dans le périmètre
   de l'offre choisie, avec stockage persistant chiffré au repos selon
   les options de l'offre, et réseau privé pour les services internes.
3. Le client fournit les noms DNS (instance Alcove et authentification)
   et décide de l'autorité de certification ; aucun DNS du mainteneur
   n'est utilisé pour une instance client.
4. Installer Alcove par la procédure reproductible du dépôt
   (`scripts/install.sh`, voir [docs/INSTALL_CLIENT.md](../INSTALL_CLIENT.md)) :
   conteneurs, PostgreSQL, Keycloak, HTTPS automatique, compte admin
   initial remis au client, sauvegarde initiale vérifiée.
5. Configurer les sauvegardes vers un stockage appartenant au client,
   idéalement hors de la seule VM, et prouver une restauration avant la
   mise en service (voir [docs/BACKUPS.md](../BACKUPS.md)).
6. Durcir selon [docs/SECURITY_HARDENING.md](../SECURITY_HARDENING.md) :
   console d'administration restreinte, aucun port de base de données
   public, mises à jour et supervision selon
   [docs/SUPERVISION.md](../SUPERVISION.md).
7. Le client choisit son fournisseur IA ou le mode local ; les clés
   restent les siennes. Aucun modèle n'est fourni par le mainteneur.
8. Recette avec le client : connexion, création d'un espace, export
   complet, restauration d'essai, puis révocation ou réduction des
   accès d'installation selon le contrat (installation seule ou
   infogérance).

Ce qui peut différer chez un hébergeur qualifié, à découvrir lors du
premier déploiement réel et à documenter alors : accès réseau
d'administration restreints, images de VM imposées, absence d'accès
Internet sortant libre, procédure d'homologation du client, délais de
provisionnement. Tant que ce premier déploiement n'a pas eu lieu, tout
chiffrage de délai sur cible qualifiée est une estimation à présenter
comme telle.

## 7. Questions à poser à l'hébergeur, par écrit, avant signature

1. Nom exact de l'offre et référence de la décision ANSSI, dates de
   début et de fin de validité, périmètre exact (services, régions,
   options incluses et exclues).
2. Où sont les données, les sauvegardes et les journaux ; qui peut y
   accéder, depuis quels pays, pour quelles opérations.
3. Sous-traitants de l'hébergeur dans le périmètre, et procédure
   d'information en cas de changement.
4. Accord de traitement des données (RGPD art. 28) et mesures de
   sécurité documentées ; certifications complémentaires éventuelles
   (ISO 27001, HDS) avec leurs périmètres propres.
5. Réversibilité : formats et délais de récupération, coût de sortie,
   sort des données en fin de contrat.
6. Engagements de disponibilité et de support de l'hébergeur lui-même
   (ceux du mainteneur d'Alcove sont distincts et bornés par son
   contrat de prestation).
7. Ce qui se passe contractuellement si la qualification n'est pas
   renouvelée ou est retirée pendant le contrat.

## 8. Wording autorisé et interdit

Autorisé, si daté et sourcé :

- « Alcove peut être installé sur l'infrastructure de votre choix, y
  compris chez un hébergeur dont une offre précise est qualifiée
  SecNumCloud par l'ANSSI ; le contrat d'hébergement reste entre vous
  et cet hébergeur. »
- « État vérifié le [date] au catalogue ANSSI : [offre nommée],
  [prestataire], décision valable jusqu'au [date]. »

Interdit :

- « Alcove SecNumCloud », « Alcove qualifié », « hébergement
  SecNumCloud inclus », ou toute formulation qui transfère la
  qualification de l'hébergeur au logiciel ou à la prestation.
- Présenter un prestataire « en cours de qualification » comme
  qualifié, ou une offre voisine hors périmètre comme couverte.
- Promettre une disponibilité, une astreinte ou une homologation au nom
  du mainteneur sur la base de la qualification de l'hébergeur.

## 9. Reste à faire, honnêtement

- Premier déploiement réel chez un hébergeur qualifié, avec un client
  pilote, puis mise à jour datée du §6 avec ce qui a été prouvé.
- Relecture juriste/DPO de ce document et des clauses types associées
  avant première vente concernée.
- Revue de cette liste à chaque devis et au minimum chaque trimestre :
  les qualifications, leurs dates et leurs périmètres changent.

## Sources officielles

Vérifiées le 2026-12-18. Le catalogue ANSSI fait foi en cas d'écart avec
une page d'hébergeur.

- ANSSI, prestataires SecNumCloud, liste des projets en cours de
  qualification (Scaleway et Numspot PaaS y figurent) et renvoi au
  catalogue des services qualifiés :
  <https://cyber.gouv.fr/offre-de-service/solutions-certifiees-et-qualifiees/services-de-securite-evalue/solutions-en-cours-de-qualification/prestataires-secnumcloud>
- ANSSI, catalogue des produits et services certifiés et qualifiés
  (décision et dates de validité par service, mise à jour au moins
  mensuelle) :
  <https://cyber.gouv.fr/offre-de-service/solutions-certifiees-et-qualifiees/services-de-securite-evalue/decouvrir-les-solutions-certifiees-qualifiees/>
- ANSSI, référentiels d'exigences, dont SecNumCloud v3.2 :
  <https://cyber.gouv.fr/offre-de-service/solutions-certifiees-et-qualifiees/comprendre-levaluation-de-securite/qualification-de-produit-et-services/referentiels-qualification/>
- OVHcloud, annonce de qualification de SNC Cloud Platform,
  2026-09-01 :
  <https://corporate.ovhcloud.com/en/newsroom/news/ovhcloud-obtains-secnumcloud-qualification-snc-cloud-platform/>
- Outscale, page SecNumCloud de l'hébergeur :
  <https://fr.outscale.com/secnumcloud/>
- Cloud Temple, démarches de conformité et validités publiées
  (IaaS Secure Temple et PaaS OpenShift jusqu'au 2028-05-30) :
  <https://www.cloud-temple.com/demarches-conformite/>
- Numspot, annonce de qualification IaaS, 2026-09-01, PaaS en cours :
  <https://numspot.com/wp-content/uploads/2026/09/CP-SNC-IaaS-010926.pdf>
- Orange Business, annonce de qualification de Cloud Avenue SecNum,
  2025-07-16 :
  <https://www.orange-business.com/sites/default/files/Orange-Business-Cloud-Avenue-CP-French_0_0.pdf>
- Orange Business, annonce de qualification de Cloud Avenue SecNum
  Dynamic, 2026-10-07 :
  <https://press.orange-business.com/new-secnumcloud-qualification-orange-business-expands-its-trusted-cloud-portfolio-for-critical-applications-and-ai/?lang=eng>
- Scaleway, démarche SecNumCloud, qualification « non encore
  délivrée » à la date de vérification :
  <https://www.scaleway.com/fr/security-and-compliance/secnumcloud/>
- Hetzner, sécurité de l'information, ISO/IEC 27001:2022 et BSI C5 :
  <https://docs.hetzner.com/general/company-and-policy/information-security-at-hetzner/>
