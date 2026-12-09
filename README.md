<!-- === DÉBUT MORCEAU 1/4 === -->
# COMDE — Comptabilité en Partie Double, Pilotage Budgétaire & Maîtrise des Risques

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/D%C3%A9pendances-Z%C3%A9ro%20(100%25%20Stdlib)-2E7D32?style=flat-square)
![SQLite](https://img.shields.io/badge/Base%20de%20donn%C3%A9es-SQLite%20ACID-003B57?style=flat-square&logo=sqlite&logoColor=white)
![Lignes de code](https://img.shields.io/badge/Lignes%20de%20code-~80%20000%20Python-4A5568?style=flat-square)
[![Tests CI](https://github.com/RomPipSon/COMDE/actions/workflows/tests.yml/badge.svg)](https://github.com/RomPipSon/COMDE/actions/workflows/tests.yml)
![Tests](https://img.shields.io/badge/Tests%20automatis%C3%A9s-252%20passants-2E7D32?style=flat-square)
![Licence](https://img.shields.io/badge/Licence-Non--Commerciale%20%2B%20Attribution-blue?style=flat-square)

**COMDE** est un logiciel complet de **comptabilité personnelle et patrimoniale en partie double**, conçu et développé de bout en bout par **Romain Pipart-Sonneck**.

Pensé à la croisée des exigences de la **comptabilité générale (PCG)**, du **pilotage budgétaire** et du **contrôle interne**, il offre dans une interface terminal rapide et sans distraction (Curses) l'ensemble des outils permettant de tenir, contrôler, analyser et clôturer une comptabilité avec une rigueur professionnelle — **sans aucune dépendance externe** (100 % bibliothèque standard Python + SQLite).

> **Périmètre actuel & évolutivité** : COMDE est aujourd'hui calibré pour la **comptabilité personnelle / patrimoniale** (sans gestion de stocks ni de TVA). Son architecture **strictement modulaire (MVC)** et son **paramétrage déclaratif en XML** permettent toutefois de le faire évoluer facilement vers une **comptabilité d'entreprise ou associative** (TVA, stocks, analytique), d'y greffer un **module de suivi de portefeuille titres / actions** (dividendes, plus-values, valorisation) ou encore un **module de facturation électronique** (format hybride PDF/XML de type Factur-X, directement compatible avec son noyau PDF 1.4 natif et son module Tiers).

---

## Sommaire

- [Aperçu en images](#aper%C3%A7u-en-images)
- [Ce que permet le logiciel (Vue Métier & Pilotage)](#ce-que-permet-le-logiciel-vue-m%C3%A9tier--pilotage)
- [Fiabilité, Contrôle Interne & Choix d'Ingénierie](#fiabilit%C3%A9-contr%C3%B4le-interne--choix-ding%C3%A9nierie)
- [Essayer COMDE en 30 secondes (Mode Démo intégré)](#essayer-comde-en-30-secondes-mode-d%C3%A9mo-int%C3%A9gr%C3%A9)
- [Licence & Attribution](#licence--attribution)
- [Documentation Technique & Architecture Détaillée](#1-arborescence-du-projet)

---

## Aperçu en images

> *Captures réalisées sur le jeu de données de démonstration intégré (`Menu 9.4`).*

### Tableau de bord synthétique & Contrôle interne (`[²]` / `[F2]`)
![Tableau de bord synthétique COMDE](docs/screenshots/Tableau%20de%20bord.png)

### Saisie & consultation du Journal en partie double (`Menu 1.1.1`)
![Journal des écritures COMDE](docs/screenshots/Journal.png)

### Rapprochement bancaire automatisé sur relevés OFX (`Menu 2.3`)
![Rapprochement bancaire OFX COMDE](docs/screenshots/Rapprochement%20bancaire.png)

### Matrice budgétaire prévisionnelle 12 mois (`Menu 4.4`)
![Matrice budgétaire 12 mois COMDE](docs/screenshots/Budget%20matrice.png)

---

## Ce que permet le logiciel (Vue Métier & Pilotage)

### 1. Tenue de la comptabilité & clôture rigoureuse
* **Journal en partie double** : contrôle strict d'équilibre Débit = Crédit au centime près (`Decimal`), double numérotation monotone des pièces (`num_piece` annuel jamais réutilisé), filtrage multicritère et recherche floue.
* **États comptables généraux** : **Grand Livre** (par compte imputable ou agrégé par racine / classe avec solde progressif) et **Balance générale** avec passerelles interactives (`drill-down`).
* **Clôture définitive d'exercice** : vérification automatique des prérequis (équilibre global, soldes `471`/`12000`/`12900`, rapprochement bancaire), archivage inaltérable, détermination automatique du résultat, verrouillage en lecture seule de l'exercice clos et génération automatique des **À-Nouveaux (`[AN]`)** sur `N+1`.

### 2. Suivi des tiers, créances, dettes & patrimoine
* **Suivi des tiers (classes 4, 6 et 7)** : référentiel unifié des partenaires, **lettrage complet (`AA`) et partiel progressif (`aa`)**, et **échéancier global des créances et dettes** avec détection des retards.
* **Gestion de l'actif immobilisé** : fiches d'immobilisations (`21xxx`), génération automatique des plans d'amortissement PCG (base 360 j, prorata temporis), dotations automatiques, cessions et calcul des plus/moins-values.

### 3. Trésorerie & rapprochement bancaire automatisé
* **Multi-banques & Caisse espèces** : gestion des comptes bancaires (validation IBAN Modulo 97) et des caisses liquides (avec comptage physique et écriture automatique d'écart de caisse).
* **Import bancaire `OFX`** : lecture SGML/XML avec **dédoublonnage cryptographique SHA-256 (`IBAN | FITID`)**.
* **Rapprochement automatique en 4 passes** : appariement `1-1`, regroupements `1-N`, règlement + lettrage automatique des créances/dettes tiers, et comptabilisation + rapprochement automatique des abonnements/emprunts.
* **Protection & concordance** : verrouillage des écritures rapprochées au Journal et **état de concordance bilatéral** horodaté et archivé.

### 4. Pilotage budgétaire en 5 couches & échéanciers
* **Échéanciers récurrents & paies** : abonnements simples ou multi-lignes (ex. emprunt ventilé capital / intérêts / assurance), **import XML d'échéanciers pluriannuels d'emprunts**, notes libres persistantes (`[N]`) et **import natif des bulletins de paie DGFiP (`PAY18E`)** (saisie guidée XML ou lecture directe de PDF).
* **Budget prévisionnel en 5 couches** : *Échéanciers dynamiques + Hors abonnements + Ajustements ponctuels motivés + Transferts budgétaires + Reports N-1*, éditable sur une **matrice 12 mois** façon tableur.
* **Fongibilité & atterrissage** : assistant d'équilibrage automatique par fongibilité des crédits, gestion des **enveloppes livret (`517xx`)**, **atterrissage fin d'année (Forecast au 31/12)** et **contrôle d'alignement Budget ↔ Trésorerie**.

### 5. Analyse financière, fiscalité & Liasse comptable PDF
* **États financiers dynamiques** : **Tableau de financement**, **Compte de résultat** et **Bilan comptable** avec contrôle automatique de bouclage à `0,00 €` et export CSV.
* **Suivi de l'impôt sur le revenu** : barème progressif paramétré en XML, suivi du prélèvement à la source (PAS), charges déductibles / réductions d'impôt et projection de solde.
* **Édition de la Liasse comptable complète (PDF)** : document multi-pages généré par un **moteur PDF 1.4 conçu de zéro** (page de garde personnalisable avec logo, synthèse dirigeant, Bilan, CR, ratios financiers avec seuils d'alerte, état des immobilisations, ventilation des emprunts `≤ 1 an / > 1 an`, état des tiers et rapport des contrôles comptables).

### 6. Maîtrise des risques, Audit & Contrôle interne
* **Tableau de bord synthétique (`[²]` / `[F2]`)** : vue consolidée des soldes bancaires, de la **trésorerie du pire fin de mois**, des budgets restants (commutables Mois / Trimestre / Année) et de **27 contrôles automatiques en temps réel** (comptes à l'envers, comptes d'attente `471`/`580`, séquence de pièces FEC, cohérence immobilisations et emprunts XML, détection de doublons, dérives budgétaires, trésorerie courante prévisionnelle négative…), avec acquittement motivé et tracé des faux positifs.
* **Piste d'audit fiable (`Menu 7.1`)** : journal d'audit complet codifié par famille métier et par exercice (`AAA001`).
* **Corbeille & restauration d'écritures (`Menu 7.2`)** : toute suppression au Journal exige un **motif obligatoire**, archive un snapshot complet et interdit toute réutilisation du numéro de pièce, tout en permettant une restauration contrôlée et auditée.
* **Historique Avant / Après des écritures modifiées (`Menu 7.3`)** : toute modification réelle d'en-tête ou de mouvements Débit/Crédit est archivée dans `operations_modifications` avec comparatif visuel Avant / Après, filtrage et export CSV.

---

## Fiabilité, Contrôle Interne & Choix d'Ingénierie

| Pilier | Mise en œuvre dans COMDE |
| :--- | :--- |
| **Zéro dépendance externe** | 100 % bibliothèque standard Python (`curses`, `sqlite3`, `decimal`, `xml`, `hashlib`, `zlib`). Portable, léger et pérenne. |
| **Architecture modulaire** | Séparation **MVC stricte** (`core/`, `modules/`, `ui/`, `config/`, `utils/`), aucune requête SQL dans l'interface. |
| **Paramétrage déclaratif XML** | Menus, états financiers, ratios, contrôles, paie, amortissements et barème IR pilotés par XML (avec évaluateur AST sécurisé) : évolutif sans toucher au code. |
| **Intégrité des données** | Précision exacte `Decimal` (`ROUND_HALF_UP`), transactions `BEGIN IMMEDIATE`, `PRAGMA integrity_check` avant toute sauvegarde, empreinte **SHA-256**, verrou multi-sessions. |
| **Stratégie de sauvegarde 3-2-1** | Copie locale avec rétention intelligente (`SAVBDD/`), double sauvegarde sur **clé USB** (authentification matérielle UUID + jeton cryptographique) et synchronisation **Cloud `rclone`**. |
| **Qualité & non-régression** | **250 tests automatisés** (`unittest`) en base SQLite temporaire isolée, exécutés automatiquement via GitHub Actions, et guide utilisateur interactif intégré (`[F1]`). |

---

## Essayer COMDE en 30 secondes (Mode Démo intégré)

Prérequis : **Python 3.11+** sous Linux / macOS (ou WSL sous Windows). Aucune installation de paquet `pip` n'est nécessaire.

```bash
# 1. Cloner le dépôt
git clone https://github.com/RomPipSon/COMDE.git
cd COMDE

# 2. Lancer la suite complète de tests (250 tests sur BDD temporaire isolée)
python3 tests/run_tests.py

# 3. Démarrer l'application
python3 main.py
```

**Pour explorer immédiatement le logiciel avec des données réalistes :**
1. Au premier lancement, créez le compte administrateur (`admin`).
2. Allez dans **`Menu 9.4` — Initialiser une base de test réaliste & Défi d'audit** : COMDE génère automatiquement un exercice complet (bilan d'ouverture, écritures, relevés bancaires, abonnements, immobilisations, budget 12 mois) permettant de tester tous les écrans, le Tableau de bord (`[²]`) et la génération de la Liasse PDF (`Menu 3.5`) sans aucune saisie manuelle.
3. Appuyez sur **`[F1]`** ou **`[?]`** à tout moment pour ouvrir le guide utilisateur interactif intégré.

---

## Licence & Attribution

Ce projet est distribué sous **licence non-commerciale avec attribution** — voir le fichier [LICENSE](LICENSE) :
* **Usage personnel, pédagogique ou d'évaluation** : libre et gratuit, sous réserve de citer l'auteur (**Romain Pipart-Sonneck**).
* **Usage commercial** : interdit sans autorisation écrite préalable et licence commerciale auprès de l'auteur.

---

# Documentation Technique & Architecture Détaillée

Les sections ci-dessous servent de référence technique complète pour comprendre l'organisation modulaire, le schéma de base de données et les conventions graphiques du logiciel.

---

## 1. Arborescence du Projet

```text
/ (Racine)
├── main.py                         # Point d'entrée unique (lance ui.menu.menu_principal)
├── maj.sh                          # Script de mise à jour sécurisée depuis GitHub (vérif. verrou, sauvegarde BDD, git pull --ff-only)
├── LICENSE                         # Licence non-commerciale avec attribution obligatoire (Romain Pipart-Sonneck)
├── README.md                       # Présentation métier, guide de démarrage, architecture & schéma SQL
├── .github/workflows/tests.yml     # Intégration continue GitHub Actions (suite de 250 tests Python 3.11 & 3.12)
├── docs/screenshots/               # Captures d'écran de démonstration (Tableau de bord, Journal, Rapprochement, Budget)
│
├── config/                         # Fichiers de configuration statiques
│   ├── menus.xml                       # Structure hiérarchique et actions des menus (ui/menu.py)
│   ├── plan_comptes_defaut.csv         # Plan de comptes initial par défaut chargé automatiquement au premier lancement (306 comptes)
│   ├── comptes_bancaires_debug.json    # Compte(s) bancaire(s) de référence injectable(s) via Debug 6.2.6
│   ├── analyse_financement_et_budget.xml # Paramétrage XML commun : Menu 3.1 Tableau de financement (FIN) & Menu 3.4 Budget prévisionnel (BUD)
│   ├── analyse_compte_resultat.xml     # Paramétrage XML : Menu 3.2 Compte de résultat (CDR)
│   ├── analyse_bilan.xml               # Paramétrage XML : Menu 3.3 Bilan comptable Actif / Passif (BIL)
│   ├── analyse_ratios.xml              # Paramétrage XML : Menu 3.6 Ratios d'analyse financière & seuils d'alerte (Liasse PDF)
│   ├── tableau_bord.xml                # Paramétrage XML : Menu 3.5 (ou [²/F2]) Tableau de bord (budgets surveillés, soldes suivis & contrôles actifs)
│   ├── enveloppes_livret.xml           # Paramétrage XML : Menu 1.1.2 Enveloppes livret <-> charges & seuil d'alerte (100 €)
│   ├── mapping_amortissements.xml      # Mapping XML : comptes 21xxx -> 28xxx / 68100 (auto-complété à la création d'un 21xxx)
│   ├── mapping_paie.xml                # Mapping XML : codes PAY18E DGFIP -> plan de comptes (Menu 4.1 [P] Paie manuelle / Import PDF)
│   ├── impot_revenu.xml                # Paramétrage XML : Menu 3.6 Suivi Impôt sur le revenu (barème progressif, parts, plafond 6511x, présets)
│   ├── sauvegarde_cloud.xml            # Paramétrage XML local (ignoré par Git) : Menu 7.1 Sauvegarde cloud rclone (remote, périmètre, mode, historique)
│   └── parametres_locaux.xml           # Paramétrage XML local (ignoré par Git) : Menu 7.2 Dossiers locaux, rétention & double sauvegarde clé USB
│
├── data/                           # Données persistantes et sauvegardes
│   ├── compta_perso.db             # Base de données SQLite principale
│   ├── SAVBDD/                     # Sauvegardes automatiques horodatées (.db)
│   ├── SAV_Cloture/                # Exports CSV des balances avant résultat lors des clôtures
│   ├── SAV_PlanCompte/             # Exports CSV du plan de comptes
│   └── SAV_Referentiels/           # Sauvegardes mensuelles et manuelles des référentiels (Pack XML)
│
├── core/                           # Cœur technique et contexte global
│   ├── bdd.py                      # Schéma SQL principal, initialisation, migrations & helpers BDD
│   ├── bdd_bank.py                 # Schéma SQL et requêtes dédiées au module Banque (IBAN, OFX, lots)
│   ├── bdd_security.py             # Vérification SHA-256 au démarrage & sauvegarde à la fermeture
│   ├── cloud_backup.py             # Sauvegarde cloud via rclone (config XML, copy/sync, test connexion & listage distant)
│   ├── parametres.py               # Paramètres locaux du poste (XML), résolution des dossiers, rétention & double sauvegarde clé USB (UUID + marqueur)
│   ├── session.py                  # Gestion de l'exercice actif en mémoire
│   ├── verrou.py                   # Verrou partagé multi-sessions (fcntl.flock LOCK_SH/LOCK_EX) pour l'accès simultané SSH + mode SQLite WAL
│   ├── version.py                  # Détection automatique de la version Git (v1.<commits> sur main/master) et infos d'environnement local
│   └── .bdd_hash                   # Empreinte cryptographique de référence
│
├── modules/                        # Logique métier et requêtes SQL spécialisées
│   ├── debug_data.py               # Centralisation du debug (Compta : jeux d'essai/purge/annulation clôture ; Banque : état, périmètre, diagnostic, réinitialisations)
│   ├── debug_profil_perso.py       # Extraction & calibration d'un profil personnel depuis Pack XML de référentiels + tableur .ods (optionnel) pour le seeder Debug
│   ├── debug_test_seeder.py        # Initialisation d'une base de test réaliste (modes Anonyme / Personnalisé sur 1..12 mois) & mode Défi d'audit (0..31 anomalies : 16 contrôles + 15 silencieuses)
│   ├── ouverture_auto.py           # Registre extensible des traitements & contrôles automatiques à l'ouverture
│   ├── analyse/
│   │   ├── moteur_etats.py         # Moteur générique d'états financiers XML (Decimal, évaluateur AST sécurisé, contrôle bouclage)
│   │   ├── financement_data.py     # Façade métier du Tableau de financement (périodes Exercice/Trimestre/Mois)
│   │   ├── compte_resultat_data.py # Façade métier du Compte de résultat (classes 6 & 7)
│   │   ├── bilan_data.py           # Façade métier du Bilan comptable (Actif / Passif)
│   │   ├── budget_data.py          # Budget prévisionnel (modèle type, 12 mois, Prévu vs Réalisé, Excédent/Équilibré/Déficit)
│   │   ├── controles_compta_data.py # Moteur extensible de contrôles comptables (@enregistrer_controle : comptes à l'envers, échéances, 471, etc.)
│   │   ├── impot_revenu_data.py    # Suivi de l'impôt sur le revenu (paies fiscales, pensions 6511x plafonnées, déductions/dons, barème XML)
│   │   └── tableau_bord_data.py    # Logique métier du Tableau de bord (soldes bancaires, trésorerie du pire, budgets XML, notes libres)
│   ├── banque/
│   │   ├── ofx_parser.py           # Parseur OFX (SGML/XML), validation IBAN Modulo 97 & SHA-256
│   │   ├── banques_data.py         # Gestion comptes IBAN/Caisse, import OFX dédoublonné, rapprochements & contrôle
│   │   ├── banques_auto_data.py    # Moteur de rapprochement auto en 5 passes (1-1, 1-N, Tiers, Abonnements puis Virements internes 0 €)
│   │   └── enveloppes_data.py      # Suivi des enveloppes livret <-> charges (XML) & génération d'écritures multi-lignes de rapatriement
│   ├── comptabilite/
│   │   ├── abonnements_data.py     # Abonnements mensuels, trame annuelle éditable & comptabilisation d'échéances
│   │   ├── balance_data.py         # Calculs de la balance générale et soldes
│   │   ├── grand_livre_data.py     # Extraction chronologique, soldes progressifs & détail pièces du Grand Livre
│   │   ├── immobilisations_data.py # Gestion de l'actif : immobilisations corporelles, plans PCG 360j, mapping XML & inventaire clôture
│   │   ├── journal_data.py         # CRUD opérations/mouvements, moyens de paiement bancaires, numérotation & import pivot
│   │   └── paie_data.py            # Import PDF bulletins de paie DGFIP/ENSAP (PAY18E), ventilation partie double & modèles annuels
│   ├── exercices/
│   │   ├── cloture_data.py         # Prérequis (dont rapprochement Option B), simulation, archivage, résultat, AN & PDF de clôture
│   │   └── exercice_data.py        # Clonage et purge d'exercices
│   ├── liasse/
│   │   ├── pdf_core.py             # Noyau PDF 1.4 pur (zéro dépendance, zlib, cp1252, AFM, images PNG /SMask & JPEG /DCTDecode, /Outlines, xref)
│   │   ├── pdf_layout.py           # Moteur de mise en page (curseur Y, filigrane, TableBuilder multi-pages, KPI, barres & badges)
│   │   ├── ratios_data.py          # Évaluateur AST sécurisé (+,-,*,/) et moteur des ratios XML (config/analyse_ratios.xml)
│   │   └── liasse_builder.py       # Orchestrateur PDF (page de garde, 9 sections, rotation intermédiaires & sanctuarisation clôture 0444/SHA-256)
│   ├── plan_comptable/
│   │   └── comptes_data.py         # Hiérarchie des comptes, anti-cycle parent/enfant, sens naturel, indicateur budgétaire
│   ├── referentiels/
│   │   └── referentiels_data.py    # Export/import à chaud Pack XML (7 blocs par clés naturelles) & sauvegarde mensuelle SAV_Referentiels/
│   ├── tiers/
│   │   ├── tiers_data.py           # Référentiel des tiers (5 chiffres, cl. 4), échéancier & lettrage complet/partiel
│   │   └── tiers_suivi_data.py     # Suivi élargi des tiers (cl. 4, 6 et 7), suggestions par compte, anti-doublons (Levenshtein), synthèse Decimal & fusion
│   └── utilisateurs/
│       └── utilisateurs_data.py    # Comptes utilisateurs (PBKDF2-SHA256, max 10 car., rôle 'admin' pour Debug) & journal d'audit (codes AAA001)
│
├── ui/                             # Interfaces graphiques terminal (Curses)
│   ├── menu.py                     # Moteur de menu dynamique basé sur config/menus.xml
│   ├── composants_ui.py            # Primitives Curses transversales (draw_header, safe_addstr, saisie UTF-8 get_wch, date intelligente, pop-ups & sélecteur comptes à filtrage direct)
│   ├── aide_ui.py                  # Guide utilisateur interactif complet à 2 panneaux (touche [F1] / [?])
│   ├── ouverture_auto_ui.py        # Pop-ups de confirmation des traitements & contrôles automatiques au démarrage
│   ├── debug_menu.py               # Écrans de debug pilotés par XML (6.1 Compta/Exercices & 6.2 Banque/Rapprochement)
│   ├── analyse_ui/
│   │   ├── financement_ui.py       # Écran Curses générique (FIN / CDR / BIL) : Financement, Compte de résultat, Bilan, drill-down & contrôle bouclage
│   │   ├── budget_ui.py            # Écran Curses (BUD) : Modèle mensuel type, vue 12 mois & suivi Prévu vs Réalisé
│   │   ├── liasse_ui.py            # Écran Curses (LIA, Menu 3.5) : Paramétrage mois/profil/sections & édition PDF de la liasse
│   │   ├── impot_revenu_ui.py      # Écran Curses (IMP, Menu 3.6) : Synthèse fiscale foyer, paies, pensions 6511x & déductions/dons
│   │   └── tableau_bord_ui.py      # Écran Curses (TDB, Menu 3.4 / [²/F2]) : Tableau de bord synthétique en 6 panneaux & notes libres
│   ├── banque_ui/
│   │   ├── banques_menu.py         # Façade de compatibilité et ré-exportation du module UI Banque
│   │   ├── comptes_iban_ui.py      # Écrans Curses (BNQ) : comptes IBAN, liaisons comptables & sélecteur actif
│   │   ├── import_ofx_ui.py        # Écrans Curses (BNQ) : historique imports OFX, prévisualisation & gestion des lignes
│   │   ├── rapprochement_ui.py     # Écrans Curses (BNQ) : vue scindée, tris/plages/recherche floue & assistant auto 4 passes
│   │   ├── controle_ui.py          # Écrans Curses (BNQ) : contrôle de concordance bilatérale, diagnostic auto d'écart & historique horodaté
│   │   └── enveloppes_ui.py        # Écran Curses (ENV, Menu 1.1.2) : suivi des enveloppes livret, liaisons +/- et génération d'écriture multi-lignes
│   ├── comptabilite_ui/
│   │   ├── abonnements_ui.py       # Écran scindé (ABO) : abonnements mensuels & trame d'échéancier éditable
│   │   ├── balance.py              # Affichage de la balance générale & accès direct Grand Livre ([ENTRÉE])
│   │   ├── grand_livre.py          # Écran plein du Grand Livre des comptes (filtres, solde progressif, détail pièce)
│   │   ├── immobilisations_ui.py   # Écran scindé (IMO) : immobilisations corporelles & édition contrôlée du plan d'amortissement
│   │   ├── journal_ecritures.py    # Saisie unifiée en un écran ([T] Tiers->Cpt), filtres (dont tiers), tris, tiers rapide ([P]) & Grand Livre ([G])
│   │   ├── journal_popups.py       # Pop-ups modaux du journal (moyen de paiement, échéance tiers, tiers intelligent, anti-doublon, alerte compte inhabituel, note, tri)
│   │   └── journal_view.py         # Rendu des panneaux haut et bas du journal (badges moyen de paiement & tiers)
│   ├── exercices_ui/
│   │   ├── cloture_menu.py         # Assistant de clôture (check-list inventaire, résultat & report AN)
│   │   └── exercice_menu.py        # Écrans de bascule, clonage et purge d'exercices
│   ├── plan_comptable_ui/
│   │   ├── formulaires.py          # Formulaires d'édition et rattachement parent/enfant
│   │   └── menu_comptes.py         # Consultation et maintenance du plan de comptes
│   ├── referentiels_ui/
│   │   └── referentiels_ui.py      # Écran Curses (REF, Menu 7.4) : export sélectif, historique SAV_Referentiels & import à chaud Pack XML
│   ├── tiers_ui/
│   │   ├── tiers_menu.py           # Écrans de gestion des tiers cl. 4, relevé/lettrage partiel & échéancier global
│   │   └── tiers_suivi_ui.py       # Écran scindé haut/bas (TSU, Menu 1.3.3) : tous les tiers, comptes rattachés en temps réel, drill-down & fusion
│   ├── configuration_ui/
│   │   ├── sauvegarde_ui.py        # Écran Curses (CFG, Menu 7.1) : configuration sauvegarde locale & cloud rclone, test, envoi manuel & listage
│   │   └── parametres_locaux_ui.py # Écran Curses (PRM, Menu 7.2) : dossiers locaux, rétention, clé USB & identité liasse PDF (entité/logo/dirigeant/DAF)
│   └── utilisateurs_ui/
│       ├── corbeille_ecritures_ui.py # Écran Curses maître-détail (COR, Menu 7.2) : historique, export CSV et restauration des écritures supprimées
│       ├── historique_modifs_ui.py # Écran Curses maître-détail (MOD, Menu 7.3) : historique comparatif Avant / Après des écritures modifiées & export CSV
│       └── utilisateurs_ui.py      # Écrans d'authentification avec liste déroulante (LOG), création 'admin' au 1er lancement, gestion des utilisateurs (USR) & journal d'audit (AUD)
│
├── utils/                          # Outils transverses
│   ├── explorateur.py              # Explorateur de fichiers multi-extensions (CSV, OFX, SGML) en mode Curses
│   ├── filtre_moteur.py            # Recherche floue (Levenshtein), plages de dates/montants (borne unique = valeur exacte) et pop-up filtres avancés UTF-8
│   ├── montants.py                 # Calculs monétaires exacts en Decimal (arrondi ROUND_HALF_UP, sans -0.00)
│   ├── periodes.py                 # Calcul unifié des périodes (À ce jour, Mois, Trimestre, Exercice, Dates libres)
│   └── validateur_import.py        # Script CLI de contrôle avant import pivot
│
└── tests/                          # Suite de tests de non-régression automatisés (unittest)
    ├── __init__.py                 # Déclaration du paquet Python de tests
    ├── run_tests.py                # Lanceur console coloré & générateur de tests/rapport_tests.log
    ├── base_test.py                # Socle commun : isolation BDD temporaire, sauvegardes & session
    ├── test_core.py                # Tests de core/bdd.py, core/bdd_security.py, core/session.py & contrat XML
    ├── test_composants_ui.py       # Tests unitaires de ui/composants_ui.py (UTF-8, draw_header, pop-ups)
    ├── test_journal.py             # Tests de modules/comptabilite/journal_data.py
    ├── test_montants.py            # Tests des calculs exacts Decimal (arrondis, centimes, journal & balance)
    ├── test_moyens_paiement.py     # Tests de détection des comptes bancaires, moyens de paiement & cascade
    ├── test_balance_grand_livre.py # Tests de balance_data.py et grand_livre_data.py
    ├── test_exercice_et_compte.py  # Tests de exercice_data.py et comptes_data.py
    ├── test_cloture.py             # Tests des prérequis, résultat, à-nouveaux et verrouillage de clôture
    ├── test_tiers.py               # Tests du référentiel tiers, synchronisation plan, lettrage partiel & échéancier
    ├── test_tiers_suivi.py         # Tests du suivi élargi des tiers (cl. 4/6/7), suggestions, synthèse Decimal, fusion & abonnements
    ├── test_banque.py              # Tests du parseur OFX (SGML/XML), comptes IBAN, dédoublonnage & rapprochements
    ├── test_banque_filtres.py      # Tests des tris (date, montant, libellé A-Z), plages et recherche floue Banque
    ├── test_banque_auto.py         # Tests du moteur de rapprochement automatique en 2 passes (1-1 puis 1-N)
    ├── test_controle_bancaire.py   # Tests du calcul bilatéral de concordance, horodatage auto et historique
    ├── test_releve_edition.py      # Tests d'édition de lignes OFX, création manuelle et écartement anti-réimport
    ├── test_aide.py                # Tests de complétude et validité structurelle du guide utilisateur interactif
    ├── test_utilisateurs.py        # Tests des comptes utilisateurs (PBKDF2, max 10 car.) et du journal d'audit AAA001
    ├── test_corbeille_ecritures.py # Tests de l'historisation des écritures supprimées, motif obligatoire, non-réutilisation num_piece et restauration (Menu 7.2)
    ├── test_historique_modifs.py   # Tests de l'historique Avant/Après des écritures modifiées (en-tête, mouvements, anti-bruit, audit & CSV — Menu 7.3)
    ├── test_immobilisations.py     # Tests de la gestion de l'actif : mapping XML, auto-création 28xxx, plan PCG 360j & clôture
    ├── test_analyse_financement.py # Tests du moteur XML, évaluateur AST, Financement, CR, Bilan & marqueur [AN]
    ├── test_budget.py              # Tests du budget prévisionnel (modèle type, 12 mois, suivi Prévu vs Réalisé, abonnements)
    ├── test_tableau_bord.py        # Tests du Tableau de bord, du compte principal ★, du XML et des contrôles comptables extensibles
    ├── test_securite_controles.py  # Tests de PRAGMA integrity_check avant sauvegarde et des contrôles emprunts XML & trésorerie courante prévisionnelle
    ├── test_enveloppes.py          # Tests des enveloppes livret, écritures multi-lignes de rapatriement/retour et alerte seuil
    ├── test_cloud_backup.py        # Tests de la sauvegarde cloud rclone (config XML, 3 périmètres, copy/sync, mocks, Menu 7.1 & audit S)
    ├── test_liasse.py              # Tests du noyau PDF 1.4, ratios XML, échéanciers prêts 16*, Option B clôture & liasse PDF auto
    ├── test_abonnements_xml.py     # Tests de l'import XML d'échéanciers pluriannuels, filtrage 1er ex. ouvert & remplissage auto N+1
    ├── test_referentiels.py        # Tests du Pack XML des 7 blocs référentiels, import à chaud, fusion & sauvegarde mensuelle
    └── test_utils_et_debug.py      # Tests de filtre_moteur.py, validateur_import.py et debug_data.py
```

---
<!-- === FIN MORCEAU 1/4 === -->


<!-- === DÉBUT MORCEAU 2/4 === -->
## 2. Schéma Complet de la Base de Données (`data/compta_perso.db`)

Toutes les connexions SQLite doivent activer `PRAGMA foreign_keys = ON;`.

### 2.1. Noyau Comptable (`core/bdd.py`)

#### `exercices`
Stocke les années comptables et leur état de verrouillage.
* **`annee`** (`INTEGER PRIMARY KEY`) : Année de l'exercice (ex. `2026`).
* **`est_cloture`** (`INTEGER NOT NULL DEFAULT 0`) : `0` = Ouvert, `1` = Clôturé (lecture seule).

#### `plan_de_comptes`
Plan comptable hiérarchique (1 à 5 chiffres) historisé par exercice.
* **`id_compte`** (`TEXT NOT NULL`, 1 à 5 caractères) : Numéro de compte (5 chiffres = compte d'imputation).
* **`annee`** (`INTEGER NOT NULL`) : Clé étrangère vers `exercices(annee)`.
* **`ancien_compte`** (`TEXT`) : Correspondance éventuelle avec un ancien plan comptable.
* **`libelle`** (`TEXT NOT NULL`) : Intitulé du compte.
* **`compte_parent`** (`TEXT`) : Clé étrangère vers `plan_de_comptes(id_compte, annee)` (parent existant le plus proche, sans obligation de respecter tous les niveaux intermédiaires).
* **`classe_pcg`** (`INTEGER NOT NULL`, 1 à 8) : Classe comptable (premier chiffre du compte).
* **`description`** (`TEXT`) : Notes ou description libre.
* **`est_racine`** (`INTEGER NOT NULL`) : Longueur de `id_compte` si `< 5`, sinon `0` pour un compte de mouvement.
* **`sens_naturel`** (`TEXT NOT NULL DEFAULT 'D'`, `CHECK IN ('D', 'C', 'A')`) : `'D'` (Débit) ou `'C'` (Crédit) pour les comptes à 5 chiffres ; pour les comptes racines, hérité automatiquement de leurs enfants (`'D'`, `'C'`, ou `'A'` = Aucun sens en cas de contradiction `D`/`C` ou de racine vide), sauf si forcé manuellement.
* **`sens_force`** (`INTEGER NOT NULL DEFAULT 0`, `CHECK IN (0, 1)`) : `1` si le sens d'un compte racine a été forcé manuellement (`[O]` dans le Plan de comptes ou valeur explicite dans le CSV, ex. classe `1` en `C` et classe `2` en `D`), le protégeant du recalcul automatique.
* **`est_budgetaire`** (`INTEGER NOT NULL DEFAULT 0`) : Colonne héritée conservée en BDD pour rétrocompatibilité (non affichée ; le périmètre budgétaire est piloté par `config/analyse_financement_et_budget.xml`).
* *Clé primaire composée :* `(id_compte, annee)`.

#### `operations`
En-têtes des pièces comptables enregistrées au journal.
* **`id_op`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Clé technique unique sur l'ensemble de la base (utilisée pour les jointures avec `mouvements`).
* **`annee`** (`INTEGER NOT NULL`) : Clé étrangère vers `exercices(annee)`.
* **`num_piece`** (`INTEGER NOT NULL DEFAULT 1`) : Numéro d'affichage chronologique annuel (`1, 2, 3...` redémarrant à `1` chaque exercice).
* **`date_op`** (`TEXT NOT NULL`) : Date de l'opération au format `JJ/MM/AAAA`.
* **`libelle`** (`TEXT NOT NULL`) : Libellé général de l'écriture.
* **`commentaire`** (`TEXT NOT NULL DEFAULT ''`) : Note complémentaire rattachée à l'opération.
* **`commentaire_important`** (`INTEGER NOT NULL DEFAULT 0`) : `1` = Alerte importante, `0` = Note simple.
* **`type_op`** (`TEXT NOT NULL DEFAULT 'COURANTE'`) : Typologie comptable de la pièce : `'COURANTE'` (opération normale), `'OUVERTURE'` (bilan d'ouverture manuel `[AN]` ou report à nouveau de clôture), `'CLOTURE'` (détermination du résultat).
* *Contrainte d'intégrité :* Index unique `idx_operations_annee_num` sur `(annee, num_piece)`.

#### `mouvements`
Lignes d'imputation comptable (débit/crédit) rattachées à une opération.
* **`id_mouvement`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de la ligne.
* **`id_op`** (`INTEGER NOT NULL`) : Clé étrangère vers `operations(id_op)`.
* **`id_compte`** (`TEXT NOT NULL`) : Numéro du compte imputé (5 chiffres).
* **`debit`** (`REAL NOT NULL DEFAULT 0.0`) : Montant au débit.
* **`credit`** (`REAL NOT NULL DEFAULT 0.0`) : Montant au crédit.
* **`est_rapproche`** (`INTEGER NOT NULL DEFAULT 0`) : `0` = Non pointé, `1` = Rapproché.

#### `mouvements_moyens_paiement`
Stocke de manière optionnelle le moyen de paiement associé à un mouvement comptable imputé sur un compte bancaire recensé (`comptes_bancaires_liaisons`).
* **`id_mouvement`** (`INTEGER PRIMARY KEY`) : Clé étrangère vers `mouvements(id_mouvement) ON DELETE CASCADE`.
* **`moyen_paiement`** (`TEXT NOT NULL`) : Valeur sélectionnée parmi `Carte bancaire` *(défaut)*, `Virement`, `Prélèvement`, `Chèque`, ou `Autres` (aucune ligne enregistrée si `Non renseigné`).


#### `mouvements_gestion`
Extension extra-comptable pour le suivi du rapprochement bancaire.
* **`id_mouvement`** (`INTEGER PRIMARY KEY`) : Clé étrangère vers `mouvements(id_mouvement) ON DELETE CASCADE`.
* **`type_rapprochement`** (`TEXT DEFAULT 'AUCUN'`) : `'AUTO'`, `'MANUEL'`, `'FORCE'` ou `'AUCUN'`.
* **`date_realisation_banque`** (`TEXT`) : Date de valeur bancaire (`JJ/MM/AAAA`).

#### `abonnements`, `abonnements_echeances`, `abonnements_lignes`, `abonnements_echeances_lignes` & `abonnements_plan_pluriannuel`
Écritures récurrentes mensuelles (2 lignes, multi-lignes en mode Journal ou échéanciers variables pluriannuels importés en XML) et leur trame annuelle éditable.
* **`abonnements`** : Modèles mensuels (`id_abonnement`, `libelle`, `date_debut`, `date_fin`, `jour_prelevement`, `montant`, `compte_debit`, `compte_credit`, `moyen_paiement`, `actif`, `id_partenaire` FK SET NULL vers `repertoire_tiers`).
* **`abonnements_echeances`** : Trame mensuelle par exercice (`id_echeance`, `id_abonnement` FK CASCADE, `annee`, `mois`, `date_echeance`, `libelle`, `montant`, `compte_debit`, `compte_credit`, `statut`, `id_op` FK SET NULL).
* **`abonnements_lignes`** : Lignes comptables multi-lignes du modèle d'abonnement (`id_ligne`, `id_abonnement` FK CASCADE, `ordre`, `id_compte`, `debit`, `credit`).
* **`abonnements_echeances_lignes`** : Lignes comptables multi-lignes personnalisées mois par mois (`id_ligne`, `id_echeance` FK CASCADE, `ordre`, `id_compte`, `debit`, `credit`).
* **`abonnements_plan_pluriannuel`** : Plan pluriannuel stocké sans contrainte FK sur `exercices(annee)` (`id_plan_ligne`, `id_abonnement` FK CASCADE, `annee`, `mois`, `date_echeance`, `libelle`, `ordre`, `id_compte`, `debit`, `credit` ; index `idx_abo_plan_pluri_lookup`), alimentant automatiquement `abonnements_echeances` et la ventilation `<= 1 an` de la Liasse PDF à chaque nouvel exercice ouvert.

### 2.2. Tiers & Clôture (`core/bdd.py`)

#### `tiers`
Référentiel permanent des partenaires (clients, fournisseurs, autres) en correspondance exacte à 5 chiffres avec les comptes de classe 4.
* **`id_tiers`** (`TEXT PRIMARY KEY`, 5 chiffres commençant par `'4'`) : Code du tiers identique au compte auxiliaire dans `plan_de_comptes` (ex. `41101`, `40101`).
* **`type_tiers`** (`TEXT NOT NULL`) : `'CLIENT'`, `'FOURNISSEUR'` ou `'AUTRE'`.
* **`nom`** (`TEXT NOT NULL`) : Nom ou raison sociale du tiers.
* **`adresse`**, **`telephone`**, **`email`**, **`iban`**, **`notes`** (`TEXT NOT NULL DEFAULT ''`) : Coordonnées et notes libres.
* **`delai_paiement_jours`** (`INTEGER NOT NULL DEFAULT 30`) : Délai de règlement indicatif en jours.
* **`actif`** (`INTEGER NOT NULL DEFAULT 1`) : `1` = Actif, `0` = En sommeil.

#### `mouvements_tiers`
Extension extra-comptable des écritures de classe 4 pour la gestion manuelle de l'échéancier et du lettrage.
* **`id_mouvement`** (`INTEGER PRIMARY KEY`) : Clé étrangère vers `mouvements(id_mouvement) ON DELETE CASCADE`.
* **`date_echeance`** (`TEXT`) : Date limite de paiement saisie manuellement (`JJ/MM/AAAA`).
* **`code_lettrage`** (`TEXT`) : Code alphabétique rapprochant des écritures (`aa`, `ab`... en minuscules si partiel ; `AA`, `AB`... en majuscules si soldé ; `NULL` si non lettré).
* **`date_lettrage`** (`TEXT`) : Date de validation du lettrage (`JJ/MM/AAAA`).

#### `lettrages_partiels`
Ventilation des imputations partielles sur les écritures de tiers (suivi du reste à émarger).
* **`id_imputation`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de l'imputation partielle.
* **`id_mouvement`** (`INTEGER NOT NULL`) : Clé étrangère vers `mouvements(id_mouvement) ON DELETE CASCADE`.
* **`code_lettrage`** (`TEXT NOT NULL`) : Code du lot de lettrage associé (`AA`, `AB`...).
* **`montant_impute`** (`REAL NOT NULL CHECK(montant_impute > 0)`) : Montant partiellement lettré sur ce mouvement.
* **`date_imputation`** (`TEXT NOT NULL`) : Date de l'imputation (`JJ/MM/AAAA`).

#### `repertoire_tiers`
Référentiel élargi des tiers / partenaires utilisables sur tous les mouvements de classes 4, 6 et 7 (en complément du lettrage classe 4).
* **`id_partenaire`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique du partenaire.
* **`nom`** (`TEXT NOT NULL UNIQUE COLLATE NOCASE`) : Nom ou raison sociale du tiers (inclut le tiers système protégé `Divers`).
* **`id_tiers_cl4`** (`TEXT UNIQUE`) : Passerelle optionnelle vers `tiers(id_tiers) ON DELETE SET NULL` pour les comptes auxiliaires `4xxxx`.
* **`est_divers`** (`INTEGER NOT NULL DEFAULT 0`) : `1` pour le tiers système de secours `Divers` (non supprimable, non renommable).
* **`actif`** (`INTEGER NOT NULL DEFAULT 1`) : `1` = Actif, `0` = En sommeil.

#### `mouvements_partenaires`
Association extra-comptable d'un tiers du référentiel élargi à un mouvement comptable (classes 4, 6 et 7).
* **`id_mouvement`** (`INTEGER PRIMARY KEY`) : Clé étrangère vers `mouvements(id_mouvement) ON DELETE CASCADE`.
* **`id_partenaire`** (`INTEGER NOT NULL`) : Clé étrangère vers `repertoire_tiers(id_partenaire)` (index `idx_mvt_partenaires_partenaire`).

#### `archives_cloture`
Photographie inaltérable de la balance avant détermination du résultat lors de la clôture d'un exercice.
* **`id_archive`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de la ligne archivée.
* **`annee`** (`INTEGER NOT NULL`) : Clé étrangère vers `exercices(annee)`.
* **`id_compte`** (`TEXT NOT NULL`) : Numéro du compte.
* **`libelle`** (`TEXT NOT NULL`) : Intitulé du compte au moment de la clôture.
* **`total_debit`**, **`total_credit`**, **`solde_debiteur`**, **`solde_crediteur`** (`REAL NOT NULL DEFAULT 0.0`) : Cumuls et soldes avant résultat.
* **`date_cloture`** (`TEXT NOT NULL`) : Date d'exécution de la clôture (`JJ/MM/AAAA`).

#### `reports_budget`
Trace des reliquats budgétaires reportés d'un exercice clos vers l'exercice suivant.
* **`id_report`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique du report.
* **`annee_origine`** (`INTEGER NOT NULL`) : Clé étrangère vers `exercices(annee)` (exercice clos).
* **`annee_cible`** (`INTEGER NOT NULL`) : Clé étrangère vers `exercices(annee)` (exercice suivant).
* **`id_compte`** (`TEXT NOT NULL`) : Compte budgétaire concerné (issu du périmètre `config/analyse_financement_et_budget.xml`).
* **`montant_reporte`** (`REAL NOT NULL DEFAULT 0.0`) : Montant du reliquat reporté.
* **`date_report`** (`TEXT NOT NULL`) : Date du report (`JJ/MM/AAAA`).

#### `immobilisations`
Référentiel multi-exercices des immobilisations corporelles (Menu 1.4.1, écran `IMO`).
* **`id_immo`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de l'immobilisation.
* **`libelle`** (`TEXT NOT NULL`) : Désignation du bien immobilisé.
* **`id_compte_immo`** (`TEXT NOT NULL CHECK(length = 5)`) : Compte d'immobilisation corporelle (`21xxx`).
* **`id_compte_amort`** (`TEXT NOT NULL CHECK(length = 5)`) : Compte d'amortissement cumulé associé (`28xxx`, issu de `config/mapping_amortissements.xml`).
* **`id_compte_dotation`** (`TEXT NOT NULL DEFAULT '68100'`) : Compte de dotation aux amortissements (`68xxx`).
* **`date_acquisition`** (`TEXT NOT NULL`) : Date d'acquisition / mise en service (`JJ/MM/AAAA`).
* **`valeur_origine`** (`REAL NOT NULL CHECK(valeur_origine > 0)`) : Valeur brute amortissable.
* **`duree_annees`** (`INTEGER NOT NULL CHECK(duree_annees >= 0)`) : Durée d'amortissement en années (`0` = bien non amortissable).
* **`methode`** (`TEXT NOT NULL DEFAULT 'LINEAIRE_PCG'`) : `'LINEAIRE_PCG'` (prorata temporis 360 jours) ou `'NON_AMORTISSABLE'`.
* **`statut`** (`TEXT NOT NULL DEFAULT 'ACTIF'`) : `'ACTIF'`, `'AMORTI'` ou `'SORTI'`.
* **`commentaire`** (`TEXT NOT NULL DEFAULT ''`) : Notes libres.
* **`date_creation`** (`TEXT NOT NULL`) : Horodatage de création (`JJ/MM/AAAA HH:MM:SS`).
* **`date_sortie`**, **`motif_sortie`**, **`vnc_sortie`**, **`id_op_sortie`**, **`id_op_acquisition`** : Traçabilité complète de la sortie du bilan (`FIN_AMORTISSEMENT` à la clôture ou `REBUT` / `CESSION` en cours d'année via `67500`) et lien optionnel vers la pièce d'achat au Journal.

#### `amortissements_plan`
Lignes annuelles du plan d'amortissement par immobilisation (modifiable par l'utilisateur sous contrôle `Somme == valeur_origine`).
* **`id_ligne`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de l'annuité.
* **`id_immo`** (`INTEGER NOT NULL`) : Clé étrangère vers `immobilisations(id_immo) ON DELETE CASCADE`.
* **`annee_exercice`** (`INTEGER NOT NULL`) : Exercice comptable concerné (`UNIQUE(id_immo, annee_exercice)`).
* **`base_amortissable`**, **`montant_annuite`**, **`amort_cumule`**, **`vnc_fin`** (`REAL NOT NULL`) : Montants annuels calculés en `Decimal`.
* **`statut`** (`TEXT NOT NULL DEFAULT 'A_COMPTABILISER'`) : `'A_COMPTABILISER'`, `'COMPTABILISE'`, `'ANTERIEUR'` ou `'ANNULE'` (réversible si la pièce de sortie est supprimée).
* **`id_op`** (`INTEGER`) : Clé étrangère vers `operations(id_op) ON DELETE SET NULL` (pièce d'inventaire générée lors de la clôture).
* **`est_manuel`** (`INTEGER NOT NULL DEFAULT 0`) : `1` si l'annuité a été ajustée manuellement par l'utilisateur.
<!-- === FIN MORCEAU 2/4 === -->

<!-- === DÉBUT MORCEAU 3/4 === -->
### 2.3. Module Banque & Rapprochement (`core/bdd_bank.py`)

#### `comptes_bancaires`
Référentiel des établissements bancaires identifiés par IBAN (avec contrôle Modulo 97).
* **`id_compte_banque`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique du compte bancaire.
* **`nom_banque`** (`TEXT NOT NULL`) : Nom de l'établissement bancaire (ex. `BNP Paribas`, `Crédit Coopératif`).
* **`libelle`** (`TEXT NOT NULL`) : Intitulé du compte (ex. `Compte Courant Principal`).
* **`iban`** (`TEXT NOT NULL UNIQUE`) : IBAN normalisé sans espaces (ex. `FR7630006000011234567890189`).
* **`bic`** (`TEXT NOT NULL DEFAULT ''`) : Code BIC / SWIFT optionnel.
* **`code_banque_ofx`** (`TEXT NOT NULL DEFAULT ''`) : Code banque extrait de l'IBAN pour contrôle de cohérence OFX.
* **`numero_compte_ofx`** (`TEXT NOT NULL DEFAULT ''`) : Numéro de compte extrait de l'IBAN pour contrôle OFX.
* **`actif`** (`INTEGER NOT NULL DEFAULT 1`) : `1` = Actif, `0` = Inactif.
* **`date_creation`** (`TEXT NOT NULL`) : Horodatage de création.

#### `comptes_bancaires_liaisons`
Liaison libre (`1-N`) entre un compte bancaire (IBAN) et un ou plusieurs comptes du plan comptable (sans restriction de classe).
* **`id`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de la liaison.
* **`id_compte_banque`** (`INTEGER NOT NULL`) : Clé étrangère vers `comptes_bancaires(id_compte_banque) ON DELETE CASCADE`.
* **`id_compte`** (`TEXT NOT NULL`) : Numéro du compte comptable rattaché (5 chiffres).
* *Contrainte d'intégrité :* `UNIQUE(id_compte_banque, id_compte)`.

#### `releves_imports`
Historique des lots d'importation de relevés bancaires OFX (SGML/XML).
* **`id`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique du lot d'import.
* **`id_compte_banque`** (`INTEGER NOT NULL`) : Clé étrangère vers `comptes_bancaires(id_compte_banque) ON DELETE RESTRICT`.
* **`nom_fichier`** (`TEXT NOT NULL`) : Nom du fichier `.ofx` importé.
* **`date_import`** (`TEXT NOT NULL`) : Date et heure d'importation.
* **`date_debut`** (`TEXT`) : Date de début du relevé (`<DTSTART>`).
* **`date_fin`** (`TEXT`) : Date de fin du relevé (`<DTEND>`).
* **`solde_releve`** (`REAL`) : Solde final annoncé dans le fichier (`<LEDGERBAL>`).
* **`nb_lignes_total`**, **`nb_lignes_importees`**, **`nb_doublons_ignores`** (`INTEGER NOT NULL DEFAULT 0`) : Statistiques du lot.

#### `releves_lignes`
Lignes d'opérations bancaires importées et dédoublonnées par empreinte cryptographique.
* **`id`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique de la ligne bancaire.
* **`id_import`** (`INTEGER NOT NULL`) : Clé étrangère vers `releves_imports(id) ON DELETE CASCADE`.
* **`id_compte_banque`** (`INTEGER NOT NULL`) : Clé étrangère vers `comptes_bancaires(id_compte_banque) ON DELETE RESTRICT`.
* **`fitid`** (`TEXT NOT NULL`) : Identifiant unique de transaction fourni par la banque (`<FITID>`).
* **`hash_unique`** (`TEXT NOT NULL UNIQUE`) : Empreinte `SHA-256(IBAN_NORMALISE | FITID)` garantissant l'absence de doublons lors de réimports.
* **`date_operation`** (`TEXT NOT NULL`) : Date d'opération bancaire au format `JJ/MM/AAAA`.
* **`annee`** (`INTEGER NOT NULL`) : Année extraite de `date_operation` pour le filtrage strict par exercice.
* **`montant`** (`REAL NOT NULL`) : Montant signé (`+` crédit banque / encaissement, `-` débit banque / décaissement).
* **`type_op`** (`TEXT NOT NULL DEFAULT ''`) : Type OFX (`<TRNTYPE>` : `CREDIT`, `DEBIT`, `CHECK`, etc.).
* **`libelle`** (`TEXT NOT NULL`) : Libellé normalisé combinant `<NAME>`, `<MEMO>` et `<CHECKNUM>`.
* **`est_rapproche`** (`INTEGER NOT NULL DEFAULT 0`) : `0` = Non rapprochée, `1` = Rapprochée.
* **`code_rapprochement`** (`TEXT`) : Code du lot de rapprochement (`R0001`, `F0001`, `A0001` ou `NULL`).
* **`est_ecarte`** (`INTEGER NOT NULL DEFAULT 0`) : `0` = Active, `1` = Écartée (masquée du rapprochement et des contrôles, tout en conservant son `hash_unique` pour empêcher tout réimport ultérieur).
* **`est_manuel`** (`INTEGER NOT NULL DEFAULT 0`) : `0` = Ligne issue d'un import OFX officiel, `1` = Ligne créée manuellement (ex. pour émarger un solde d'ouverture / à-nouveaux).

#### `rapprochements_banque`
Table pivot associant `N` lignes de relevé bancaire à `M` écritures comptables au sein d'un même lot.
* **`id`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique du lien.
* **`code_rapprochement`** (`TEXT NOT NULL`) : Identifiant séquentiel du lot (`R0001` en manuel, `F0001` en forcé, `A0001` en auto).
* **`id_releve_ligne`** (`INTEGER NOT NULL`) : Clé étrangère vers `releves_lignes(id) ON DELETE RESTRICT`.
* **`id_mouvement`** (`INTEGER NOT NULL`) : Clé étrangère vers `mouvements(id_mouvement) ON DELETE RESTRICT`.
* **`type_rapprochement`** (`TEXT NOT NULL DEFAULT 'MANUEL'`) : `'MANUEL'`, `'FORCE'` ou `'AUTO'`.
* **`ecart_force`** (`REAL NOT NULL DEFAULT 0.0`) : Écart résiduel constaté lors d'un rapprochement forcé (`'FORCE'`).
* **`commentaire`** (`TEXT NOT NULL DEFAULT ''`) : Motif saisi lors d'un rapprochement forcé.
* **`date_rapprochement`** (`TEXT NOT NULL`) : Date de validation du rapprochement.

#### `controles_bancaires`
Historique et piste d'audit des contrôles d'état de rapprochement et de concordance bancaire.
* **`id`** (`INTEGER PRIMARY KEY AUTOINCREMENT`) : Identifiant unique du contrôle.
* **`id_compte_banque`** (`INTEGER NOT NULL`) : Clé étrangère vers `comptes_bancaires(id_compte_banque) ON DELETE CASCADE`.
* **`annee`** (`INTEGER NOT NULL`) : Année de l'exercice audité.
* **`date_controle`** (`TEXT NOT NULL`) : Horodatage automatique strict `JJ/MM/AAAA HH:MM:SS`.
* **`solde_bancaire`** (`REAL NOT NULL`) : Solde bancaire rectifié.
* **`solde_comptable`** (`REAL NOT NULL`) : Solde comptable rectifié (compte 512).
* **`ecart`** (`REAL NOT NULL`) : Écart constaté (`solde_bancaire - solde_comptable`).
* **`est_conforme`** (`INTEGER NOT NULL`) : `1` si conforme (`0.00 €`), `0` en cas d'anomalie.
* **`commentaire`** (`TEXT NOT NULL DEFAULT ''`) : Note explicative saisie par l'utilisateur.

---
<!-- === FIN MORCEAU 3/4 === -->

<!-- === DÉBUT MORCEAU 4/4 === -->
## 3. Charte Graphique, Ergonomie & Conventions

### Palette de couleurs Curses (`init_colors`)
* **`curses.color_pair(1)` (Blanc sur Noir)** : Texte standard, lignes de tableaux non sélectionnées.
* **`curses.color_pair(2)` (Noir sur Vert)** : Élément actif, ligne sélectionnée dans une liste ou bouton validé (souvent combiné avec `curses.A_BOLD`).
* **`curses.color_pair(3)` (Cyan sur Noir)** : En-têtes de fenêtres (`draw_header`), titres de colonnes soulignés (`curses.A_UNDERLINE`), dossiers de menus.
* **`curses.color_pair(4)` (Jaune sur Noir)** : Titres de sous-panneaux, totaux, alertes, saisies en cours et éléments mis en avant.
* **`curses.color_pair(5)` (Blanc sur Rouge)** : Bandeaux d'erreurs critiques ou écarts non nuls dans la barre de sélection du rapprochement bancaire.
* **`curses.color_pair(6)` (Vert sur Noir)** : Indicateur **favorable** sur une valeur de tableau (police seule, sans surlignage).
* **`curses.color_pair(7)` (Rouge sur Noir)** : Indicateur **défavorable** sur une valeur de tableau (police seule, sans surlignage).
* **`curses.A_REVERSE`** : Messages d'erreur bloquants ou alertes critiques.
* **`curses.A_DIM`** : Barres d'aide en bas d'écran, commentaires secondaires et indications discrètes.

> [!IMPORTANT]
> **Règle stricte — Pas de surlignage sur les cellules de tableaux :** Ne jamais utiliser de couleur de fond (`color_pair(2)` ou `color_pair(5)`) pour mettre en valeur une cellule individuelle dans un tableau (pourcentages, écarts, montants, statuts). Ces fonds sont réservés à la **ligne sélectionnée** et aux **bandeaux/erreurs**. Pour signaler un état favorable ou défavorable dans une colonne, colorer **uniquement la police** avec `color_pair(6)` (Vert sur Noir) ou `color_pair(7)` (Rouge sur Noir).

### Structure standard d'un écran Curses
* **En-tête obligatoire (`ligne 0` et `ligne 2`)** : Appel systématique à `draw_header(stdscr, "CODE_3_LETTRES", "TITRE DE L'ÉCRAN")` depuis `ui.composants_ui` (ex. `"BNQ"` pour le module Banque).
* **Zone de contenu (`lignes 4` à `h - 4`)** : Tableaux encadrés par `.box()`, vues scindées côte à côte ou formulaires alignés.
* **Pied de page (`lignes h - 2` et `h - 1`)** : Barre d'aide des raccourcis clavier en `curses.A_DIM` et zone des messages d'erreur en bas à gauche.

### Ergonomie & Règles de développement
* **Règle absolue de synchronisation documentaire** : À chaque nouvelle fonctionnalité implantée, enlevée ou modifiée pendant la session de travail, le guide utilisateur intégré (`ui/aide_ui.py`) ainsi que `README.md` et `GEMINI.md` doivent être rigoureusement mis à jour.
* **Guide utilisateur intégré (`[F1]` / `[?]`)** : Documentation interactive complète en Curses à 2 panneaux (sommaire à gauche, lecture scrollable à droite), accessible directement depuis tous les menus et écrans principaux.
* **Double numérotation des pièces** : Toujours utiliser `id_op` pour les clés étrangères, suppressions et jointures SQL, et utiliser `num_piece` (calculé via `obtenir_prochain_num_piece(cursor, annee)` et verrouillé par index unique `(annee, num_piece)`) pour l'affichage utilisateur, les tris et les filtres.
* **Menus 100 % pilotés par XML** : Toute navigation (`TENUE DE LA COMPTABILITÉ`, `TRÉSORERIE & RAPPROCHEMENT BANCAIRE`, `ANALYSE FINANCIÈRE`, `BUDGET PRÉVISIONNEL & SUIVI`, `PLAN DE COMPTES`, `GESTION DES EXERCICES`, `MAITRISE RISQUE ET AUDIT`, `CONFIGURATION`, `DEBUG & SIMULATION`) est déclarée dans `config/menus.xml` (convention : sous-menus `<menu>` en MAJUSCULES, écrans métier `<item>` en minuscules avec initiale majuscule) et routée via `REGISTRE_FONCTIONS` dans `ui/menu.py` (couvert par un test de contrat XML).
* **Cartographie des fichiers de configuration XML (`config/`)** :
  | Fichier XML | Écran(s) / Menu(s) alimenté(s) | Module(s) métier |
  | :--- | :--- | :--- |
  | `config/menus.xml` | Tous les menus & sous-menus de l'application | `ui/menu.py` |
  | `config/analyse_financement_et_budget.xml` | **Menu 3.1** Tableau de financement (`FIN`) **ET** **Menu 3.4** Budget prévisionnel & Suivi (`BUD`) | `modules/analyse/financement_data.py`, `modules/analyse/budget_data.py` |
  | `config/analyse_compte_resultat.xml` | **Menu 3.2** Compte de résultat (`CDR`) | `modules/analyse/compte_resultat_data.py` |
  | `config/analyse_bilan.xml` | **Menu 3.3** Bilan comptable Actif / Passif (`BIL`) | `modules/analyse/bilan_data.py` |
  | `config/analyse_ratios.xml` | **Menu 3.6** Édition de la liasse comptable PDF (`LIA`) | `modules/liasse/ratios_data.py`, `modules/liasse/liasse_builder.py` |
  | `config/tableau_bord.xml` | **Menu 3.5** (ou `[²/F2]`) Tableau de bord synthétique (`TDB`) | `modules/analyse/tableau_bord_data.py`, `modules/analyse/controles_compta_data.py` |
  | `config/enveloppes_livret.xml` | **Menu 1.1.2** Enveloppes livret & rapatriements (`ENV`) | `modules/banque/enveloppes_data.py` |
  | `config/mapping_paie.xml` | **Menu 4.1** (`[P]`) Paie manuelle XML / Import PDF DGFIP (`ABO`) & contrôle `paies_en_attente` (`TDB`) | `modules/comptabilite/paie_data.py` |
  | `config/impot_revenu.xml` | **Menu 3.6** Suivi de l'impôt sur le revenu (`IMP`) — barème progressif, parts & plafonds | `modules/analyse/impot_revenu_data.py` |
  | `config/sauvegarde_cloud.xml` | **Menu 7.1** Sauvegarde locale et cloud (`CFG`) | `core/cloud_backup.py` |
  | `config/parametres_locaux.xml` | **Menu 7.2** Paramètres locaux, dossiers et clé USB (`PRM`) | `core/parametres.py` |
* **Balises XML des États Financiers (`config/analyse_*.xml`)** :
  * `<etat_financier id="..." titre="..." sous_titre="...">` : balise racine décrivant l'état.
  * `<section libelle="..." />` : bandeau visuel de séparation entre grands blocs (ex. Exploitation / Financier, Actif / Passif).
  * `<rubrique id="..." libelle="..." sens="...">` : calcule une ligne sur un périmètre de comptes.
    * `sens` accepte : `CREDIT_MOINS_DEBIT` (`Σ(Crédit - Débit)`), `DEBIT_MOINS_CREDIT` (`Σ(Débit - Crédit)`), `CREDIT_ONLY` (`Σ(Crédit)`), `DEBIT_ONLY` (`Σ(Débit)`), `SOLDE_OUVERTURE` (`Débit - Crédit` sur pièces `OUVERTURE` `[AN]` + `COURANTE < date_debut`), `SOLDE_CLOTURE` (`Débit - Crédit` cumulé jusqu'à `date_fin`, Actif), `SOLDE_CLOTURE_PASSIF` (`Crédit - Débit` cumulé jusqu'à `date_fin`, Passif & amortissements/dépréciations), `RESULTAT_PERIODE` (`Crédit - Débit` cumulé sur `12/7/6` pour afficher le résultat au Bilan avant clôture).
    * `<inclure>PREFIXE</inclure>` : inclut tout compte commençant par `PREFIXE` (répétable).
    * `<exclure>PREFIXE</exclure>` : exclut tout compte commençant par `PREFIXE` (répétable).
    * `<exclure_si_piece_contient>PREFIXE</exclure_si_piece_contient>` : ignore le mouvement si la même pièce comptable (`id_op`) contient un compte commençant par `PREFIXE`.
  * `<total id="..." libelle="..." formule="..." niveau="sous_total|final" />` : calcule un sous-total via évaluateur `ast` sécurisé (`+` et `-` uniquement en `Decimal`) en référençant les `id` définis au-dessus.
  * `<perimetre_controle total_cible="..." [total_reference="..."] [sens="..."] libelle="...">` : vérifie automatiquement le bouclage à `0,00 €` soit contre un périmètre de comptes (`<inclure>`/`<exclure>`), soit entre deux totaux (`total_actif` vs `total_passif`). La touche `[R]` recharge le XML à chaud après modification manuelle.
* **Règles spécifiques au module Banque (`BNQ`)** :
  * **Dédoublonnage OFX & Écartement** : Empreinte `SHA-256(IBAN_NORMALISE | FITID)` compatible avec les fichiers OFX SGML v1.x et XML v2.x. Possibilité d'écarter une opération personnelle (`est_ecarte = 1`) en conservant son empreinte en base pour interdire tout réimport ultérieur.
  * **Gestion unitaire des relevés** : Consultation détaillée (`[ENTRÉE]`), modification d'une ligne (`[M]`) avec synchronisation comptable automatique proposée si écriture simple, et création manuelle (`[C]`) pour émarger un solde d'ouverture / à-nouveaux sans réimport.
  * **Contrôle & Concordance bancaire (`BANQUE_CONTROLE`)** : Écran d'état de rapprochement calculant la formule bilatérale de concordance (solde banque rectifié vs solde compta 512 rectifié), avec enregistrement horodaté strict `JJ/MM/AAAA HH:MM:SS` (`[E]`) et commentaire d'audit en BDD.
  * **Convention de signe** : Les écritures comptables sont alignées algébriquement sur le signe du relevé bancaire via `debit - credit` (`+` encaissement / débit compte 512, `-` décaissement / crédit compte 512).
  * **Cloisonnement par exercice** : Seules les lignes bancaires et écritures comptables de `session.obtenir_exercice_actif()` sont rapprochables. Tout rapprochement (`[R]`, `[X]`, `[A]`) ou dé-rapprochement (`[D]`) est verrouillé si `exercice_est_cloture(annee)` est vrai.
  * **Modes & outils de rapprochement** : `MANUEL` (équilibre strict `0.00 €` requis entre `N` lignes relevé et `M` écritures compta), `FORCE` (écart toléré avec motif obligatoire), `AUTO` (moteur en 2 passes `1-1` puis `1-N` par score de confiance avec bonus d'unicité et Levenshtein), et pop-up `[T]` de tri multi-critères (date, montant, libellé A-Z), plages et recherche floue.
* **Tests de non-régression obligatoires** : Toute nouvelle fonctionnalité métier dans `core/`, `modules/` ou `utils/` doit être accompagnée d'un cas de test héritant de `BaseComptaTestCase` (`tests/base_test.py`) et exécutée via `python tests/run_tests.py` avant tout commit.
* **Raccourcis clavier communs** : `[²]` / `[F2]` Raccourci absolu Tableau de bord (ouvrir/fermer depuis n'importe quel menu ou écran, hors saisie texte), `[F1]` / `[?]` Aide interactive, `KEY_UP` / `KEY_DOWN` (et `TAB`) pour naviguer, `ENTRÉE` (`10`) pour valider, `Q` / `q` ou `ÉCHAP` (`27`) pour revenir/fermer, `[M]` ou `00` + `ENTRÉE` pour revenir directement au menu principal depuis n'importe quel sous-menu, `[P]` Plan des menus, `[C]` Créer, `[M]` Modifier, `[S]` Supprimer, `[F]` Filtrer, `[T]` Trier/Plage, `[A]` Auto, `[R]` Rapprocher, `[X]` Forcer, `[D]` Dé-rapprocher.
* **Formatage strict** :
  * Dates affichées et saisies au format `JJ/MM/AAAA` (validées via `datetime.strptime`).
  * Horodatages de contrôle au format strict `JJ/MM/AAAA HH:MM:SS`.
  * Montants formatés à 2 décimales (`:.2f`) et alignés à droite.
  * Textes nettoyés des sauts de ligne (`replace("\n", " ").replace("\r", "").strip()`) avant affichage dans une grille Curses.
* **Séparation stricte** : Aucune requête `sqlite3` dans `ui/`. Toute la logique SQL vit dans `core/` ou `modules/`.
* **Journal d'audit & Règle de codification `AAA001` (`modules/utilisateurs/utilisateurs_data.py`)** :
  * Chaque opération tracée reçoit un code unique par exercice `(annee, code_op)` sur 6 caractères : **1re lettre = famille métier**, suivie de `AA001..AA999 → AB001..ZZ999` (`675 324` codes par famille et par exercice, renouvelés à chaque nouvel exercice).
  * **Règle d'évolution obligatoire** : à chaque nouvelle famille d'action créée dans le logiciel, lui attribuer une **lettre unique dédiée** dans `LETTRES_AUDIT` (`modules/utilisateurs/utilisateurs_data.py`), brancher `enregistrer_audit(...)`, et mettre à jour le tableau ci-dessous ainsi que `ui/aide_ui.py` (toute catégorie non listée bascule en fallback sur `Z`).
  * Table officielle des lettres d'audit :
    | Lettre | Exemple | Famille d'opérations |
    | :---: | :---: | :--- |
    | `C` | `CAA001` | Connexions / échecs de connexion |
    | `U` | `UAA001` | Gestion des utilisateurs (création, mot de passe, statut, suppression) |
    | `E` | `EAA001` | Écritures du Journal (création, modification, suppression, restauration) |
    | `I` | `IAA001` | Immobilisations corporelles (création, dotations, sorties) |
    | `P` | `PAA001` | Plan de comptes (création, modification, suppression) |
    | `T` | `TAA001` | Tiers & Lettrage (lettrage complet/partiel créances & dettes, délettrage) |
    | `A` | `AAA001` | Abonnements & échéanciers récurrents |
    | `B` | `BAA001` | Banque & Rapprochement (import OFX, rapprochements) |
    | `G` | `GAA001` | Budget prévisionnel (transferts budgétaires) |
    | `X` | `XAA001` | Exercices & Clôture (clonage, suppression exercice vierge, clôture définitive) |
    | `S` | `SAA001` | Sauvegarde locale/cloud & configuration `rclone` |
    | `R` | `RAA001` | Export / Import à chaud des référentiels (Pack XML) |
    | `D` | `DAA001` | Debug & Simulation |
    | `Z` | `ZAA001` | Autres opérations non listées (fallback automatique) |

---

## 4. Fonctionnalités & Feuille de Route

### Fonctionnalités livrées
* [x] **Double numérotation des pièces (`num_piece`) & Historisation des écritures supprimées (`AUDIT_SUPPR_ECRITURES`, Menu 7.2 — écran `COR`)** : Séparation entre clé technique unique (`id_op`) et numéro chronologique annuel (`num_piece` démarrant à `1` chaque exercice), avec interdiction stricte de réutiliser un numéro déjà consommé (même après suppression de la dernière pièce). Toute suppression manuelle au Journal (`[S]`) exige un **motif obligatoire** et archive un snapshot complet dans la table dédiée `operations_supprimees` (en-tête, mouvements Débit/Crédit, commentaire, moyen de paiement, partenaire et date d'échéance). L'écran maître-détail **`7.2`** permet de consulter, filtrer (`SUPPRIMEE` / `RESTAUREE`), rechercher, exporter en CSV et **restaurer** une écriture sous un **nouveau `num_piece`** (Option A, hors exercice clôturé, avec vérification des comptes, repli partenaire sur `Divers` et double traçabilité dans `operations_supprimees` et `journal_audit`).
* [x] **Grand Livre des comptes (`GRAND_LIVRE`)** : Consultation chronologique par compte imputable **ou par classe / racine** (sélection `[C]` autorisant les comptes racines 1 à 4 chiffres pour agréger automatiquement tous les mouvements des comptes enfants avec colonne `CPT` dédiée), solde progressif, filtrage par statut de rapprochement et libellé/N° pièce/compte enfant, détail des pièces comptables et passerelles directes depuis la Balance (`[ENTRÉE]`) et le Journal (`[G]`).
* [x] **Suite de 97 tests de non-régression automatisés (`tests/`)** : Couverture unitaire complète de `core/`, `modules/` (dont abonnements simples/multi-lignes et ouverture auto), `ui/composants_ui.py`, `ui/comptabilite_ui/journal_ecritures.py`, `utils/` (dont calculs exacts `Decimal`), du debug unifié, de la documentation interactive et du contrat `menus.xml` <-> `ui/menu.py` en environnement SQLite temporaire isolé (`python3 tests/run_tests.py`).
* [x] **Échéanciers : abonnements et paies (`ECRITURES_REC`, Menu 4.1), notes libres (`[N]`), mode Journal multi-lignes, import XML pluriannuel (`[I]`), paie manuelle XML / import PDF DGFIP (`[P]`), ouverture automatique & Passe 4 Banque** : Écran scindé Haut/Bas (`ABO`), notes/commentaires persistants par modèle (`abonnements.commentaire`, touche `[N]`, marqueur `*`, bandeau de lecture en bas d'écran et export/import Pack XML), génération de trame mensuelle éditable (mois neutralisables à `0.00 €`, arrêt en cours d'année préservant l'historique), **éditeur plein écran « Mode Journal » (`[J]`)** sur les modèles et échéances pour les écritures multi-lignes (ex. remboursement d'emprunt : capital + intérêts + assurance / banque) avec confirmation avant écrasement des échéances `À VENIR`, **import XML générique d'échéancier pluriannuel (`[I]`)** (`abonnements_plan_pluriannuel` avec alias de comptes `<comptes>`, validation d'équilibre `Decimal`, ignorance automatique des échéances antérieures au premier exercice non clôturé, prévisualisation des totaux par compte, mode création ou mise à jour sans toucher aux `COMPTABILISEE`, remplissage automatique de chaque nouvel exercice et ventilation exacte `<= 1 an` dans la Liasse PDF), **gestion dédiée des bulletins de paie (`[P]`) avec pop-up de choix** pilotée par `config/mapping_paie.xml` (`modules/comptabilite/paie_data.py`) : **`[1]` Saisie manuelle guidée (masque XML)** (champs générés depuis `mapping_paie.xml`, pré-remplissage intelligent depuis le modèle/échéance actif, calcul temps réel du traitement résiduel `70110`) ou **`[2]` Import PDF DGFIP / ENSAP (`PAY18E` via `pdftotext -layout`)** (résolution IBAN → `512xx`, débit brut + crédit participation employeur sur le même compte `61610`/`61620`, produits dédiés `70810` Navigo & `70820` Forfait télétravail, équilibrage automatique sur `70110`), puis écran commun de prévisualisation avec création à la volée des comptes manquants `[K]`, option `[O]` d'exclusion des éléments ponctuels pour créer un modèle annuel 12 mois au `01/01` `[1]`, mise à jour du modèle `[2]` ou mise à jour + comptabilisation mensuelle `[3]`/`[4]`, module extensible de traitements d'ouverture (`modules/ouverture_auto.py`) avec confirmation au démarrage, et Passe 4 (`ABO`) dans l'automate de rapprochement bancaire (compatible multi-lignes).
* [x] **Clôture définitive d'exercice (`EXER_CLOTURE`) & annulation debug (`DEBUG_ANNULER_CLOTURE`)** : Vérification des prérequis (N-1 clos, N+1 prêt, équilibre global, comptes 471, 12000 et 12900 soldés), check-list d'inventaire, archivage BDD + CSV de la balance avant résultat, écriture de résultat (`12000`/`12900`), verrouillage de N, report des à-nouveaux et reliquats budgétaires sur N+1, et outil de réinitialisation en debug.
* [x] **Suivi des créances et dettes tiers (`SUIVI_TIERS` & `TIERS_ECHEANCIER`)** : Référentiel des partenaires à 5 chiffres (classe 4) synchronisé automatiquement depuis le plan comptable (`[S]`), filtre soldes non nuls (`[Z]`), relevé individuel avec pointage et lettrage complet (`AA`) ou partiel progressif (`aa` avec colonne `RESTE`), délettrage, saisie facultative de date d'échéance ligne par ligne au journal (demandée immédiatement après le choix du tiers de la ligne, avec rappel du sens, du montant et du tiers) et échéancier global dégressif avec détection des retards.
* [x] **Module Banque, Caisse (Liquide) & Rapprochement bancaire complet (`BANQUE_COMPTES`, `BANQUE_IMPORT`, `BANQUE_RAPPRO`, `BANQUE_CONTROLE`)** : Paramétrage des comptes bancaires (IBAN Modulo 97, compte principal `★` via `[P]`) et des **Caisses liquides** (`type_compte = 'CAISSE'`, sans IBAN, rattachées aux comptes `53xxx`) avec liaisons multi-comptes comptables ; **rapprochement spécial Caisse** (montant attendu vs montant réel, justification obligatoire si écart, génération automatique d'écriture `67140` *Perte sur écart de caisse* ou `77140` *Gain sur écart de caisse* + historique `rapprochements_caisse`) ; import de relevés OFX (SGML/XML) avec dédoublonnage SHA-256 (`IBAN | FITID`), vue scindée Relevé/Comptabilité, tri/plage/recherche floue & filtre par lot (`[T]`), rapprochements `MANUEL` / `FORCE` / dé-rapprochement par lot (`[D]`), moteur automatique en 4 passes (`[A]`), et **protection stricte des écritures rapprochées au Journal** (badge `[R00xx]` affiché sur les mouvements rapprochés ; refus strict de suppression ou de modification d'une ligne bancaire rapprochée tant que le lot n'a pas été dé-rapproché dans Menu 2.3, tout en autorisant les retouches hors banque sans casser le rapprochement).
* [x] **Gestion unitaire des lignes de relevé bancaire** : Modification (`[M]`), création manuelle (`[C]`) pour émarger les à-nouveaux d'ouverture sans réimport, et écartement unitaire (`[X]`) conservant l'empreinte pour bloquer tout réimport.
* [x] **Contrôle et concordance de rapprochement bancaire (`BANQUE_CONTROLE`)** : Calcul bilatéral d'équivalence banque/compta, horodatage automatique strict `JJ/MM/AAAA HH:MM:SS` et historique d'audit en BDD.
* [x] **Budget, Échéanciers & Suivi (Menu 4 — `4.1` à `4.9`, écrans `ABO` / `BUD`)** : Grand menu dédié à accès direct (`4.1` Échéanciers : abonnements et paies `ABO`, `4.2` Modèle type `[T]`, `4.3` Synthèse 12 mois `[M]`, `4.4` Matrice 12 mois `[V]`, `4.5` Décomposition 5 couches `[L]`, `4.6` Suivi Prévu vs Réalisé, `4.7` Transferts & Équilibrage auto `[B]`, `4.8` Atterrissage 31/12 `[F]`, `4.9` Contrôle & Audit Trésorerie `[C]`) conservant tous les raccourcis internes entre écrans. Budget de trésorerie en couches (`Prévu = Échéanciers abonnements dynamiques + Hors abonn. + Ajustements ponctuels tracés + Transfert net + Report N-1`) par compte à 5 chiffres sur le périmètre de `config/analyse_financement_et_budget.xml`. Les échéanciers d'abonnements (`abonnements_echeances` / `abonnements_echeances_lignes`) alimentent automatiquement chaque mois `1..12` avec leurs vrais montants mensuels (variations capital/intérêts d'emprunt, dates début/fin, modifications ponctuelles ; mois `COMPTABILISEE` figés et mois `A_VENIR` synchronisés en temps réel). Modèle mensuel type (`mois = 0`) avec bandeau d'avertissement prérequis (clignotant 3 s à l'ouverture de `BUD`), colonne d'aide au calibrage `RÉAL. N-1/M` (si `N-1` existe), moyenne mensuelle abonnements + marqueur `[VAR]`, écran de détail mensuel `[I]`, pop-up `[S]` Synthèse temps réel (CAF nette, Trésorerie finale & révisions Initial vs Révisé), saisie des postes `HORS ABONN.` (`budget_lignes`), 3 vues commutables `[V]` dans la saisie par compte (`Imputables 5c` / `Racines multi-niveaux agrégées` / `Complet Racines + 5c` avec zoom `[ENTRÉE]` sur une racine et retour progressif `[Q]`/`[ÉCHAP]` vers la vue précédente ou la liste complète avant de quitter), commentaires/notes libres persistants par compte à 5 chiffres (`[N]`, table `budget_commentaires`, marqueur `*` + barre de lecture en bas), et duplication `[G]` en 3 modes (`[1]` 12 mois, `[2]` mois restants, `[3]` cases vides sans écraser les affinages). Vue synthétique 12 mois (`[M]`, avec colonne automatique **`FLUX LIBRE`** hors provisions d'enveloppes `517xx` plafonnées au solde disponible `AN + dotations` — gère automatiquement et sans double comptage les 2 modes : *Cas 1 budget lissé sans charge dans `ABO`* et *Cas 2 charge ponctuelle/annuelle planifiée ex. Taxe Foncière* — bascule `[D]` **Trésorerie Courant `512/53` vs Enveloppes Livret `517xx`** mois par mois, alerte de sous-provisionnement et détail `[S]`), **vue matricielle 12 mois (`[V]`, Comptes/Racines × Mois avec édition directe façon tableur, `[I]` échéanciers, pied épinglé Flux & Trésorerie fin de mois en Rouge/Bleu et export CSV `[X]`)**, **vue Décomposition 5 couches (`[L]` sur toute période : `ABONN. | HORS AB. | AJUST. | TRANSF. | REP. N-1 | TOTAL`)**, **ajustements budgétaires ponctuels `+/-` tracés par commentaire (`[A]`/`[P]` sur un mois `1..12` ou la Matrice, table `budget_ajustements`, colonnes distinctes `AJUST.` (impact trésorerie) et `TRANSF.` (neutre en intra-mois) dans l'édition mensuelle, jamais écrasés par `[G]`)**, **transferts budgétaires intra-mois et inter-mois avec historique motivé (`[B]`, table `budget_transferts`, également accessible en raccourci direct `[T]` depuis la saisie par compte d'un mois pré-rempli sur le compte sélectionné) et assistant d'équilibrage automatique par fongibilité des crédits en 4 passes (`[E]` sur `charges_decaissables`, piloté par `<fongibilite_budget>` dans `config/analyse_financement_et_budget.xml` : 1. même famille 3 chiffres → 2. même chapitre 2 chiffres → 3. inter-chapitres hors comptes `<sanctuarise>` protégés → 4. relais sur la réserve `51240` *Excédent de trésorerie* par ajustement ponctuel tracé avec option de virement comptable `51240 → 51210` au Journal, validable à la carte)**, **atterrissage fin d'année / Forecast au 31/12 (`[F]`)**, **contrôle et audit automatique d'alignement Budget ↔ Trésorerie (`[C]` + contrôle automatique `alignement_budget_tresorerie` sur le Tableau de bord vérifiant l'égalité impact budget == impact trésorerie de chaque échéance, le bouclage Réalisé ↔ Trésorerie, et diagnostiquant pièce par pièce la cause probable + conseil de correction en cas d'écart)**, alertes visuelles `%` et coloration police seule `ÉCART`, passerelle `[ENTRÉE/G]` vers le Grand Livre, et à la clôture : transfert du modèle type vers `N+1` + report des reliquats (`reports_budget`) sur Janvier `N+1` (avec saisie manuelle `[R]` des reports initiaux `+`/`-` sur Janvier pour une 1re année d'utilisation).
* [x] **Analyse Financière XML (`ANALYSE_FINANCEMENT`, `ANALYSE_COMPTE_RESULTAT`, `ANALYSE_BILAN`, Menu 3) & Marqueur d'ouverture `[AN]`** : Moteur générique d'états financiers piloté par 3 fichiers XML (`analyse_financement_et_budget.xml`, `analyse_compte_resultat.xml`, `analyse_bilan.xml` ; `modules/analyse/moteur_etats.py` avec évaluateur `ast` sécurisé en `Decimal`), filtrage par période (À ce jour / Mois / Trimestre / Exercice / Dates libres), drill-down interactif (`[ENTRÉE]`) par comptes et mouvements, rechargement XML à chaud (`[R]`), **export CSV (`[X]` vers `data/Exports_Analyse/`)**, contrôles automatiques de bouclage à `0,00 €`, et colonne `operations.type_op` (`COURANTE` / `OUVERTURE` / `CLOTURE`) avec bascule `[O]` dans le Journal pour marquer le bilan d'ouverture (`[AN]`).
* [x] **Documentation utilisateur interactive intégrée (`ui/aide_ui.py`) & À propos (`core/version.py`)** : Guide complet structuré en chapitres (dont le chapitre `0. À propos (COMDE)` généré dynamiquement avec le logo ASCII/ANSI 256 couleurs de COMDE, la présentation du projet, l'auteur, les fonctionnalités, la version automatique basée sur le nombre de commits de la branche principale `main`/`master` au format `v1.<N>`, la branche active, le dernier commit, le dossier d'installation, la taille BDD, Python/SQLite et le statut cloud), accessible via `[F1]` ou `[?]` avec navigation dynamique à 2 panneaux.
* [x] **Enveloppes livret & rapatriements (`ENVELOPPES_LIVRET`, Menu 1.1.2 — écran `ENV`)** : Liaison déclarative XML (`config/enveloppes_livret.xml`, éditable en UI avec sélecteur `+`/`-`) entre comptes enveloppes (`517xx`) et comptes de charges (`6xxxx`), calcul en temps réel `Charges payées − Déjà rapatrié` (non plafonné), génération en un clic d'une **écriture comptable multi-lignes équilibrée** (`51210` ↔ `517xx`, rapatriement ou retour), et alerte automatique sur le Tableau de bord dès que le seuil (`100 €` configurable) est dépassé.
* [x] **Suivi de l'impôt sur le revenu (`ANALYSE_IMPOT_REVENU`, Menu 3.6 — écran `IMP`)** : Synthèse fiscale annuelle du foyer (`modules/analyse/impot_revenu_data.py`, `ui/analyse_ui/impot_revenu_ui.py`, `config/impot_revenu.xml`) consolidant (1) les **revenus imposables & PAS** des bulletins de paie (`paie_suivi_fiscal`, alimentés automatiquement à chaque import PDF `[P]` avec extraction du montant imposable et du taux PAS, ou saisis manuellement `[A]`), (2) les **pensions alimentaires** lues automatiquement sur les comptes **`6511x` uniquement** (les `6512x` sont exclus) avec plafonnement annuel par enfant configurable en XML (`6 855 €`), et (3) les **autres charges déductibles et réductions / crédits d'impôt** (`ir_deductions` : dons `66 %` / `75 %`, garde `50 %`, syndicats `66 %`, PER `100 %`...) rattachés directement à une écriture comptable du Journal. Calcule en `Decimal` le Revenu Net Imposable (abattement 10 % ou frais réels), la TMI, l'impôt brut par quotient familial (barème progressif XML), l'impôt net et le solde estimé vs le PAS déjà prélevé (`63510`), avec bandeau de rappel automatique de mise à jour du barème XML (`[P]`).
* [x] **Tableau de bord synthétique (`TABLEAU_BORD`, Menu 3.5 ou `[²/F2]` — écran `TDB`, ouvert au démarrage)** : Vue en 6 panneaux regroupant les soldes comptables et relevés OFX de tous les comptes bancaires actifs (avec désignation d'un **compte principal `★`** via `[P]` dans Menu 2.1 `BANQUE_COMPTES`), la **trésorerie du pire fin de mois** (`Solde principal − Dettes tiers ≤ fin de mois − Abonnements A_VENIR du mois`, avec exclusion configurable de comptes/racines tiers via `<tresorerie_du_pire exclure_dettes="455" />` dans `config/tableau_bord.xml` pour ignorer par exemple les comptes courants d'associés `455xx`), les **budgets restants cumulés du `01/01` à la fin du mois courant (commutable via `[P]` entre `MOIS`, `TRIMESTRE` et `ANNUEL`, colonnes `RÉAL. | À VENIR | DISPO €` déduisant automatiquement les échéances d'abonnements `A_VENIR` sans double comptage)** pilotés par `config/tableau_bord.xml` et **éditables directement en UI** (`[C]` ajouter, `[ENTRÉE]`/`[M]` éditer, `[S]` supprimer, avec sélecteur du Plan de comptes `+`/`-` incluant racines, comptes 5 chiffres et exclusions `exclure="..."`, puis sauvegarde XML + rechargement immédiat), un **suivi d'évolution des soldes** (`<soldes_suivis>`, ex. `27110` *Épargne de précaution*, solde actuel + variation en € et % depuis l'ouverture `[AN]` en Vert `+` / Rouge `-`, éditable via `[C/M/S]`), une section de **notes & commentaires libres colorés** (`tableau_bord_notes` avec niveaux `NORMAL` / `ALERTE` Jaune / `CRITIQUE` Rouge, `[N/M/ESPACE/S]`), et un panneau d'**alertes comptables** alimenté par le module extensible `modules/analyse/controles_compta_data.py` (`@enregistrer_controle`, **27 contrôles actifs** pilotés par `config/tableau_bord.xml` : comptes à l'envers, créances/dettes échues, comptes `471xx` & `580xx` non soldés, abonnements en retard, pièces déséquilibrées, suspens bancaires > 45 j, OFX en attente > 30 j, doublons potentiels au journal (en excluant automatiquement les paires issues de deux abonnements distincts de `abonnements_echeances`), résultat `12000`/`12900` non affecté, intégrité des imputations, tiers soldés à lettrer / sans échéance, concordance bancaire en temps réel + contrôle archivé > 60 j, cohérence immobilisations `21xxx`, rupture de séquence `num_piece` FEC non tracée en audit, bouclage global du Bilan, transfert d'enveloppes livret, revue analytique des dérives Réalisé vs Budget, imputations atypiques par tiers, mouvements 4/6/7 sans tiers, cohérence Budget annuel vs Échéances d'abonnements, alignement Budget ↔ Échéanciers ↔ Trésorerie réelle, paies mensuelles en attente d'import PDF / validation (`paies_en_attente`), rappel d'actualisation du barème IR (`bareme_ir_obsolete`), cohérence à-nouveau emprunts `16*` vs plan pluriannuel XML (`emprunts_plan_pluriannuel`) et alerte trésorerie courante prévisionnelle négative hors enveloppes `517` (`tresorerie_courante_previsionnelle`) — avec **acquittement ciblé des faux positifs vérifiés** (`controles_acquittements`, touche `[V]` avec motif optionnel tracé en audit, bascule `[H]` pour consulter/réactiver les alertes acquittées, et garde-fou bloquant l'acquittement des erreurs structurelles critiques)).
* [x] **Maîtrise risque & Audit (`USR_AUDIT`, Menu 6.1) et Gestion des comptes utilisateurs (`USR_GESTION`, Menu 7.3) & compte `admin`** : Au premier lancement ou après un Reset usine, création obligatoire du compte `admin` (seul compte autorisé à voir et exécuter le Menu 8 `DEBUG & SIMULATION` ; comportement identique aux autres utilisateurs pour le reste). Écran de connexion (`LOG`) avec **liste déroulante** des comptes actifs (`[ENTRÉE]`/`[ESPACE]` pour déplier, `[←/→]` pour basculer) et mots de passe hachés en PBKDF2-SHA256.
* [x] **Configuration & Sauvegarde cloud via `rclone` (`CONFIG_SAUVEGARDE`, Menu 8.1 — écran `CFG`, accessible à tous)** : En complément de la sauvegarde locale (`data/SAVBDD/` + empreinte SHA-256) et USB (`Menu 8.2`), toutes protégées en amont par un contrôle **`PRAGMA integrity_check`** (`core/bdd_security.py`) empêchant de propager une base corrompue, transfert automatique à la fermeture de la dernière session, avant un **Reset Usine** (`Menu 9.6`, sécurisant `*_SAV_SECOURS_AVANT_RESET_USINE.db`) et manuel à la demande via `rclone` (`core/cloud_backup.py`, `config/sauvegarde_cloud.xml`, ignoré par Git car propre à chaque poste). Paramétrable entièrement en Curses (défaut **`SAVBDD` + mode `sync`** répliquant la purge locale) : activation, auto-fermeture, sélection du remote (`rclone listremotes`) ou saisie libre, dossier distant, périmètre (`SAVBDD`, `DERNIER_FICHIER` toujours en `copy`, ou `TOUT_DATA`), mode (`sync` ou `copy`), timeout réseau non bloquant, test de connexion (`[T]`), sauvegarde immédiate (`[S]`), listage des fichiers distants (`[L]`) et traçabilité audit lettre `S`.
* [x] **Paramètres locaux, dossiers personnalisés & double sauvegarde clé USB (`CONFIG_PARAMETRES_LOCAUX`, Menu 7.2 — écran `PRM`)** : Configuration propre au poste stockée dans `config/parametres_locaux.xml` (ignoré par Git, `core/parametres.py`, `ui/configuration_ui/parametres_locaux_ui.py`). Permet de choisir l'**environnement du poste** via un sélecteur fermé **`PROD` (défaut, Vert) / `TEST` (Jaune) / `DEV` (Rouge)** affiché en badge coloré dans le bandeau supérieur (`[DEV | branche]`, `[TEST | branche]`, `[PROD | master]`, enrichi automatiquement via `core/version.py`), avec **garde-fous automatiques au démarrage en `PROD`** (blocage strict avant ouverture de la BDD si hors branche `master`/`main`, et contrôle `git fetch` non bloquant proposant de libérer le verrou et lancer `./maj.sh` puis relancer COMDE lorsqu'une mise à jour est disponible), d'activer une **connexion automatique en `admin`** réservée aux postes `DEV`/`TEST` (désactivée par défaut, tracée en audit `CONNEXION_AUTO_ADMIN`), de personnaliser les dossiers locaux (`SAVBDD`, `SAV_Cloture`, `SAV_PlanCompte`, `Exports_Analyse` — relatifs à `data/` ou chemins absolus, sans jamais déplacer/supprimer les anciens fichiers lors d'un renommage), le dossier de départ des imports OFX/CSV (`utils/explorateur.py`), la politique de rétention locale (`1..500` fichiers protégés, `1..3650` jours), la sauvegarde auto à la fermeture, ainsi qu'une **double sauvegarde sur clé USB** : association guidée (`[U]`) par **double authentification** (UUID de partition Linux via `/dev/disk/by-uuid` & `/proc/mounts` + fichier marqueur caché `.comde_cle_sauvegarde` à jeton unique), copie atomique (`fsync` + `os.replace`) non bloquante si la clé est absente, choix du périmètre (`SAVBDD` ou `TOUT_DATA`), test de reconnaissance (`[T]`), sauvegarde immédiate (`[B]`) et traçabilité audit lettre `S`.
* [x] **Export / Import à chaud des référentiels (`CONFIG_REFERENTIELS`, Menu 7.4 — écran `REF`) & sauvegarde mensuelle automatique** : Séparation des 7 blocs référentiels durables (`Plan de comptes`, `Base Tiers cl. 4 & répertoire`, `Banques/Caisses & liaisons`, `Abonnements & plans pluriannuels`, `Budget modèle type`, `Immobilisations & plans d'amortissement`, `Configs XML Enveloppes/TDB/Mapping`) du moteur transactionnel dans un **Pack XML unifié** portable par clés métier naturelles (`modules/referentiels/referentiels_data.py`). Export sélectif (`[E]`), sauvegarde mensuelle automatique `data/SAV_Referentiels/referentiels_AAAA_MM.xml` à la fermeture de la dernière session (et manuelle via `[M]`), import à chaud à la carte (`[I]` ou `[ENTRÉE]` sur l'historique) dans l'ordre strict des dépendances en **mode Fusion sécurisé** ou **Mise à jour** (`BEGIN IMMEDIATE`, audit lettre `R`).
* [x] **Mise à jour sécurisée d'une installation quotidienne (`./maj.sh`)** : Script CLI autonome vérifiant qu'aucune instance n'est ouverte (`fcntl.flock` sur `data/.compta.lock`), effectuant une copie de précaution horodatée de `data/compta_perso.db` dans le dossier `SAVBDD` configuré, proposant un `git stash` / `git stash pop` si des XML locaux ont été modifiés, puis appliquant `git pull --ff-only` (`./maj.sh --check` pour une vérification à sec). Les fichiers de données et d'exécution (`*.db`, `.bdd_hash`, `*.lock`, `*.lock.meta`, `data/*`, `config/sauvegarde_cloud.xml`, `config/parametres_locaux.xml`) sont exclus de Git via `.gitignore`.
* [x] **Menu Debug & Simulation unifié (`modules/debug_data.py`, `ui/debug_menu.py`, Menu 8 — réservé à `admin`)** : Regroupement homogène en 3 sous-menus + 2 resets pilotés par XML (masqué et bloqué pour tout compte autre que `admin`) : `8.1 Debug Comptabilité & Exercices` (génération multi-lignes, purge journal, annulation clôture, purge abonnements/échéanciers, réinitialisation échéances en `A_VENIR`, simulation du contrôle d'ouverture à une date choisie, simulation de la date système dans l'exercice actif (affichée en Blanc sur fond Rouge dans l'en-tête si différente de la date réelle, obligatoire et persistée dans `parametres_locaux.xml` en environnement `TEST` uniquement, avec relance immédiate des échéances dues), importation Compta Call pivot CSV), `8.2 Debug Banque & Rapprochement` (volumétrie des tables & périmètre OFX/Compta, diagnostic du reste à rapprocher, annulation des rapprochements, purge totale OFX/contrôles avec reset des IDs à 1, purge des moyens de paiement, injection compte bancaire de référence), `8.3 Debug Budget & Analyse Financière` (purge budget de l'exercice actif, génération d'un budget mensuel type + 12 mois de test, vérification des 3 fichiers XML d'Analyse Financière), `8.4 Initialiser une base de test réaliste & Défi d'audit` (`modules/debug_test_seeder.py`, `modules/debug_profil_perso.py` : choix du mode **`Anonyme`** ou **`Personnalisé`** par sélection d'un fichier unique portable `.json` dans `data/` via l'explorateur intégré — compilable via `[C]` depuis un Pack XML de référentiels + `.ods` optionnel —, choix de la période `1..12` mois, 0 à 31 erreurs volontaires randomisées mémorisées dans `debug_defi_anomalies` avec choix du nombre d'anomalies silencieuses — 16 contrôles auto dont enveloppe livret non rapatriée, petit écart bancaire OFX, remboursement santé 43100 non lettré + 15 silencieuses dont fiche de paie non ventilée et mensualité d'emprunt sans assurance 66120 —, badges `[CONTRÔLE]`/`[SILENCIEUSE]`, score en temps réel, sélection individuelle `[↑/↓]` pour révéler un indice `[I]` ou une solution `[R]` sur une seule erreur, banque principale ★, caisse, bilan d'ouverture équilibré, paies ventilées, moyens de paiement, tiers avec échéances, abonnements réels, immobilisations, budget cohérent sur la période et relevé bancaire assorti), `8.5 Réinitialisation complète pour tests` (efface toutes les données opérationnelles dont le budget en conservant intacts le plan de comptes et les comptes bancaires IBAN) et `8.6 Remise à zéro complète du logiciel (Usine + arrêt)`.

### Fonctionnalités prévues à coder
*(Toutes les fonctionnalités majeures de la feuille de route initiale ont été livrées.)*
<!-- === FIN MORCEAU 4/4 === -->
