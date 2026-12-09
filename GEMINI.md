# Instructions & Conventions pour l'IA — Projet Comptable

Langue : Réponds toujours en français et rédige toute la documentation et les commentaires de code en français.

> [!IMPORTANT]
> **Règle absolue de synchronisation documentaire :**
> À chaque nouvelle fonctionnalité implantée, enlevée ou modifiée pendant la session de travail, le guide utilisateur intégré (`ui/aide_ui.py`) ainsi que `README.md` doivent être rigoureusement et immédiatement mis à jour pour refléter l'état exact du logiciel.
> *Note : `README.md` est la source de vérité unique pour l'arborescence complète, le schéma SQL détaillé et la charte graphique — ne pas dupliquer ces sections ici.*

---

## 1. Commandes Essentielles

- **Lancer l'application (Curses)** :
  ```bash
  python3 main.py
  ```
- **Exécuter toute la suite de tests de non-régression** (BDD SQLite temporaire isolée + rapport dans `tests/rapport_tests.log`) :
  ```bash
  python3 tests/run_tests.py
  ```
- **Exécuter un module de test ciblé** :
  ```bash
  python3 -m unittest tests/test_core.py
  ```

---

## 2. Architecture & Règles Strictes

- **Séparation MVC stricte** :
  - `core/` : schéma BDD, migrations, session (`core/session.py`), intégrité SHA-256 & sauvegardes (`core/bdd_security.py`).
  - `modules/` : logique métier, calculs financiers et **toutes** les requêtes SQL.
  - `ui/` : rendu terminal Curses (`ui/composants_ui.py` pour les primitives transversales), **aucune requête SQLite directe**.
  - `config/` : menus (`menus.xml`), états financiers & budget déclaratifs (`analyse_*.xml`), plan de comptes par défaut (`plan_comptes_defaut.csv`), compte bancaire debug (`comptes_bancaires_debug.json`).
  - `utils/` : outils transverses (`montants.py`, `periodes.py`, `filtre_moteur.py`, `explorateur.py`).
- **Base de données SQLite (`data/compta_perso.db`)** :
  - Toujours utiliser `core.bdd.get_connection()` ou `core.bdd.connexion_bdd()` (`PRAGMA foreign_keys = ON;`, `timeout=10.0`).
  - Transactions atomiques `BEGIN IMMEDIATE` pour les opérations critiques (numérotation, écritures, clôture).
- **Précision monétaire** : calculs critiques en `Decimal` via `utils/montants.py` (`ROUND_HALF_UP`, sans `-0.00`).
- **Tests obligatoires** : lancer `python3 tests/run_tests.py` après toute modification et vérifier que 100 % des tests passent (dont le contrat XML `config/menus.xml` ↔ `ui/menu.py`).

---

## 3. Principes Métier & Conventions Clés

- **Double numérotation** : `id_op` pour les jointures/clés SQL ; `num_piece` (séquentiel annuel unique par `(annee, num_piece)`) pour l'affichage utilisateur.
- **Cloisonnement par exercice** : toute opération respecte `session.obtenir_exercice_actif()`. Un exercice clôturé (`est_cloture = 1`) est strictement en lecture seule.
- **Signe bancaire** : en comptabilité `debit - credit` (+ = encaissement, - = décaissement), aligné sur le relevé OFX. Dédoublonnage OFX par `SHA-256(IBAN | FITID)`.
- **Menus XML (`config/menus.xml`)** : `<menu>` en **MAJUSCULES**, `<item>` en **minuscules avec majuscule initiale** (sigles `CSV`, `OFX`, `IBAN`, `XML` conservés). Chaque `action` doit être déclarée dans `ACTIONS_IMPLEMENTEES` et `REGISTRE_FONCTIONS` de `ui/menu.py`.
- **Formats stricts** : dates `JJ/MM/AAAA`, horodatages `JJ/MM/AAAA HH:MM:SS`, montants `{:.2f}`, saisie UTF-8 via `ui.composants_ui.saisir_texte_utf8`.
- **Palette Curses** : `1` Blanc/Noir (normal), `2` Noir/Vert (ligne active uniquement), `3` Cyan/Noir (en-têtes/colonnes), `4` Jaune/Noir (totaux/alertes), `5` Blanc/Rouge (bandeaux d'erreur uniquement), `6` Vert/Noir (favorable, police seule), `7` Rouge/Noir (défavorable, police seule). **Ne jamais surligner de cellules individuelles dans les tableaux** : colorer uniquement la police (`6`/`7`/`4`).

---

## 4. Référence Complète

Pour l'arborescence détaillée du projet, le schéma SQL complet des tables et les détails de chaque module, consulter **`README.md`** et **`ui/aide_ui.py`**.
