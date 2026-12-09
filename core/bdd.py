# === DÉBUT MORCEAU 1/3 : IMPORTS, CHEMINS & INITIALISATION DE LA BDD ===
from contextlib import contextmanager
import csv
import os
import sqlite3
from datetime import datetime

import core.session as session

# Chemins absolus basés sur la racine du projet
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(BASE_DIR, "config")
DEFAULT_PLAN_COMPTES_CSV = os.path.join(CONFIG_DIR, "plan_comptes_defaut.csv")
MAPPING_AMORTISSEMENTS_XML = os.path.join(CONFIG_DIR, "mapping_amortissements.xml")
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_NAME = os.path.join(DATA_DIR, "compta_perso.db")
SAV_PLAN_DIR = os.path.join(DATA_DIR, "SAV_PlanCompte")
SAV_CLOTURE_DIR = os.path.join(DATA_DIR, "SAV_Cloture")


def get_connection(timeout: float = 10.0) -> sqlite3.Connection:
    """Crée une connexion SQLite avec mode WAL (multi-sessions), busy_timeout et clés étrangères."""
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_NAME, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)};")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def checkpoint_wal() -> None:
    """Fusionne le journal WAL dans le fichier .db principal (avant sauvegarde et calcul SHA-256)."""
    if not os.path.exists(DB_NAME):
        return
    conn = None
    try:
        conn = get_connection()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()


@contextmanager
def connexion_bdd(timeout: float = 10.0):
    """Gestionnaire de contexte garantissant la fermeture systématique de la connexion SQLite."""
    conn = get_connection(timeout=timeout)
    try:
        yield conn
    finally:
        conn.close()


def init_database():
    """Initialise la base de données avec historisation, indicateurs budgétaires et tables de gestion."""
    conn = get_connection()
    cursor = conn.cursor()

    # Table des exercices
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS exercices (
        annee INTEGER PRIMARY KEY,
        est_cloture INTEGER NOT NULL DEFAULT 0 CHECK(est_cloture IN (0, 1))
    );
    """)

    # Table du plan de comptes
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS plan_de_comptes (
        id_compte TEXT NOT NULL CHECK(length(id_compte) BETWEEN 1 AND 5),
        annee INTEGER NOT NULL,
        ancien_compte TEXT,
        libelle TEXT NOT NULL,
        compte_parent TEXT,
        classe_pcg INTEGER NOT NULL CHECK(classe_pcg BETWEEN 1 AND 8),
        description TEXT,
        est_racine INTEGER NOT NULL CHECK(
            (length(id_compte) < 5 AND est_racine = length(id_compte)) OR
            (length(id_compte) = 5 AND est_racine = 0)
        ),
        sens_naturel TEXT NOT NULL DEFAULT 'D' CHECK(sens_naturel IN ('D', 'C', 'A')),
        sens_force INTEGER NOT NULL DEFAULT 0 CHECK(sens_force IN (0, 1)),
        est_budgetaire INTEGER NOT NULL DEFAULT 0 CHECK(est_budgetaire IN (0, 1)),
        PRIMARY KEY (id_compte, annee),
        FOREIGN KEY (annee) REFERENCES exercices(annee),
        FOREIGN KEY (compte_parent, annee) REFERENCES plan_de_comptes(id_compte, annee)
    );
    """)

    # Migration automatique : élargir CHECK(sens_naturel IN ('D', 'C', 'A')) et ajouter sens_force
    row_ddl = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'plan_de_comptes';"
    ).fetchone()
    if row_ddl and row_ddl["sql"] and "'A'" not in row_ddl["sql"]:
        conn.commit()
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            CREATE TABLE plan_de_comptes_new (
                id_compte TEXT NOT NULL CHECK(length(id_compte) BETWEEN 1 AND 5),
                annee INTEGER NOT NULL,
                ancien_compte TEXT,
                libelle TEXT NOT NULL,
                compte_parent TEXT,
                classe_pcg INTEGER NOT NULL CHECK(classe_pcg BETWEEN 1 AND 8),
                description TEXT,
                est_racine INTEGER NOT NULL CHECK(
                    (length(id_compte) < 5 AND est_racine = length(id_compte)) OR
                    (length(id_compte) = 5 AND est_racine = 0)
                ),
                sens_naturel TEXT NOT NULL DEFAULT 'D' CHECK(sens_naturel IN ('D', 'C', 'A')),
                sens_force INTEGER NOT NULL DEFAULT 0 CHECK(sens_force IN (0, 1)),
                est_budgetaire INTEGER NOT NULL DEFAULT 0 CHECK(est_budgetaire IN (0, 1)),
                PRIMARY KEY (id_compte, annee),
                FOREIGN KEY (annee) REFERENCES exercices(annee),
                FOREIGN KEY (compte_parent, annee) REFERENCES plan_de_comptes(id_compte, annee)
            );
            """
        )
        cursor.execute(
            """
            INSERT INTO plan_de_comptes_new (
                id_compte, annee, ancien_compte, libelle, compte_parent,
                classe_pcg, description, est_racine, sens_naturel, sens_force, est_budgetaire
            )
            SELECT
                id_compte, annee, ancien_compte, libelle, compte_parent,
                classe_pcg, description, est_racine, sens_naturel, 0, est_budgetaire
            FROM plan_de_comptes;
            """
        )
        cursor.execute("DROP TABLE plan_de_comptes;")
        cursor.execute("ALTER TABLE plan_de_comptes_new RENAME TO plan_de_comptes;")
        for r_ex in cursor.execute("SELECT DISTINCT annee FROM plan_de_comptes;").fetchall():
            recalculer_sens_racines(cursor, int(r_ex["annee"]))
        conn.commit()
        cursor.execute("PRAGMA foreign_keys = ON;")

    # Migration indépendante de la colonne sens_force si table déjà en CHECK('D','C','A')
    cols_plan = {
        r["name"]
        for r in cursor.execute("PRAGMA table_info(plan_de_comptes);").fetchall()
    }
    if "sens_force" not in cols_plan:
        cursor.execute(
            "ALTER TABLE plan_de_comptes ADD COLUMN sens_force INTEGER NOT NULL DEFAULT 0 CHECK(sens_force IN (0, 1));"
        )

    # Table des opérations parentes
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS operations (
        id_op INTEGER PRIMARY KEY AUTOINCREMENT,
        annee INTEGER NOT NULL,
        num_piece INTEGER NOT NULL DEFAULT 1,
        date_op TEXT NOT NULL,
        libelle TEXT NOT NULL,
        commentaire TEXT NOT NULL DEFAULT '',
        commentaire_important INTEGER NOT NULL DEFAULT 0 CHECK(commentaire_important IN (0, 1)),
        type_op TEXT NOT NULL DEFAULT 'COURANTE' CHECK(type_op IN ('COURANTE', 'OUVERTURE', 'CLOTURE')),
        cree_par TEXT NOT NULL DEFAULT '',
        modifie_par TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (annee) REFERENCES exercices(annee)
    );
    """)

    # Migration indépendante des colonnes de commentaires, num_piece, type_op et auteurs
    cursor.execute("PRAGMA table_info(operations);")
    colonnes_existantes = {row["name"] for row in cursor.fetchall()}

    if "commentaire" not in colonnes_existantes:
        cursor.execute(
            "ALTER TABLE operations ADD COLUMN commentaire TEXT NOT NULL DEFAULT '';"
        )
    if "commentaire_important" not in colonnes_existantes:
        cursor.execute(
            "ALTER TABLE operations ADD COLUMN commentaire_important INTEGER NOT NULL DEFAULT 0 CHECK(commentaire_important IN (0, 1));"
        )
    if "cree_par" not in colonnes_existantes:
        cursor.execute(
            "ALTER TABLE operations ADD COLUMN cree_par TEXT NOT NULL DEFAULT '';"
        )
    if "modifie_par" not in colonnes_existantes:
        cursor.execute(
            "ALTER TABLE operations ADD COLUMN modifie_par TEXT NOT NULL DEFAULT '';"
        )
    if "type_op" not in colonnes_existantes:
        cursor.execute(
            "ALTER TABLE operations ADD COLUMN type_op TEXT NOT NULL DEFAULT 'COURANTE' CHECK(type_op IN ('COURANTE', 'OUVERTURE', 'CLOTURE'));"
        )
        cursor.execute(
            "UPDATE operations SET type_op = 'OUVERTURE' WHERE libelle LIKE 'Report à nouveau exercice %';"
        )
        cursor.execute(
            "UPDATE operations SET type_op = 'CLOTURE' WHERE libelle LIKE 'Détermination du résultat de l''exercice %';"
        )
    if "num_piece" not in colonnes_existantes:
        cursor.execute(
            "ALTER TABLE operations ADD COLUMN num_piece INTEGER NOT NULL DEFAULT 1;"
        )
        cursor.execute("SELECT DISTINCT annee FROM operations;")
        annees_existantes = [r["annee"] for r in cursor.fetchall()]
        for an in annees_existantes:
            cursor.execute(
                "SELECT id_op FROM operations WHERE annee = ? ORDER BY id_op ASC;",
                (an,),
            )
            for idx, r_op in enumerate(cursor.fetchall(), start=1):
                cursor.execute(
                    "UPDATE operations SET num_piece = ? WHERE id_op = ?;",
                    (idx, r_op["id_op"]),
                )

    cursor.execute("""
        SELECT annee FROM operations
        GROUP BY annee, num_piece
        HAVING COUNT(*) > 1;
    """)
    annees_en_doublon = {r["annee"] for r in cursor.fetchall()}
    for an in annees_en_doublon:
        cursor.execute(
            "SELECT id_op FROM operations WHERE annee = ? ORDER BY id_op ASC;",
            (an,),
        )
        for idx, r_op in enumerate(cursor.fetchall(), start=1):
            cursor.execute(
                "UPDATE operations SET num_piece = ? WHERE id_op = ?;",
                (idx, r_op["id_op"]),
            )

    cursor.execute("""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_operations_annee_num
    ON operations (annee, num_piece);
    """)

    # Table des mouvements comptables d'origine
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mouvements (
        id_mouvement INTEGER PRIMARY KEY AUTOINCREMENT,
        id_op INTEGER NOT NULL,
        id_compte TEXT NOT NULL,
        debit REAL NOT NULL DEFAULT 0.0,
        credit REAL NOT NULL DEFAULT 0.0,
        est_rapproche INTEGER NOT NULL DEFAULT 0 CHECK(est_rapproche IN (0, 1)),
        FOREIGN KEY (id_op) REFERENCES operations(id_op)
    );
    """)

    # Extension extra-comptable : Rapprochement bancaire typé
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mouvements_gestion (
        id_mouvement INTEGER PRIMARY KEY,
        type_rapprochement TEXT CHECK(type_rapprochement IN ('AUTO', 'MANUEL', 'FORCE', 'AUCUN')) DEFAULT 'AUCUN',
        date_realisation_banque TEXT,
        FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE
    );
    """)

    # Archives inaltérables de la balance avant détermination du résultat
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS archives_cloture (
        id_archive INTEGER PRIMARY KEY AUTOINCREMENT,
        annee INTEGER NOT NULL,
        id_compte TEXT NOT NULL,
        libelle TEXT NOT NULL,
        total_debit REAL NOT NULL DEFAULT 0.0,
        total_credit REAL NOT NULL DEFAULT 0.0,
        solde_debiteur REAL NOT NULL DEFAULT 0.0,
        solde_crediteur REAL NOT NULL DEFAULT 0.0,
        date_cloture TEXT NOT NULL,
        FOREIGN KEY (annee) REFERENCES exercices(annee)
    );
    """)

    # Reports budgétaires inter-exercices (reliquats positifs ou négatifs reportés sur Janvier N+1)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS reports_budget (
        id_report INTEGER PRIMARY KEY AUTOINCREMENT,
        annee_origine INTEGER NOT NULL,
        annee_cible INTEGER NOT NULL,
        id_rubrique TEXT NOT NULL DEFAULT '',
        id_compte TEXT NOT NULL,
        montant_reporte REAL NOT NULL DEFAULT 0.0,
        date_report TEXT NOT NULL,
        FOREIGN KEY (annee_origine) REFERENCES exercices(annee),
        FOREIGN KEY (annee_cible) REFERENCES exercices(annee)
    );
    """)
    cursor.execute("PRAGMA table_info(reports_budget);")
    cols_rb = {row["name"] for row in cursor.fetchall()}
    if "id_rubrique" not in cols_rb:
        cursor.execute(
            "ALTER TABLE reports_budget ADD COLUMN id_rubrique TEXT NOT NULL DEFAULT '';"
        )

    # Référentiel des tiers (correspondance exacte 5 chiffres avec les comptes de classe 4)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tiers (
        id_tiers TEXT PRIMARY KEY CHECK(length(id_tiers) = 5 AND substr(id_tiers, 1, 1) = '4'),
        type_tiers TEXT NOT NULL CHECK(type_tiers IN ('CLIENT', 'FOURNISSEUR', 'AUTRE')),
        nom TEXT NOT NULL,
        adresse TEXT NOT NULL DEFAULT '',
        telephone TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '',
        iban TEXT NOT NULL DEFAULT '',
        delai_paiement_jours INTEGER NOT NULL DEFAULT 30,
        notes TEXT NOT NULL DEFAULT '',
        actif INTEGER NOT NULL DEFAULT 1 CHECK(actif IN (0, 1))
    );
    """)

    # Extension extra-comptable des mouvements : échéancier et lettrage manuel
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mouvements_tiers (
        id_mouvement INTEGER PRIMARY KEY,
        date_echeance TEXT,
        code_lettrage TEXT,
        date_lettrage TEXT,
        FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE
    );
    """)

    # Ventilation des lettrages partiels (suivi du reste à payer/encaisser)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS lettrages_partiels (
        id_imputation INTEGER PRIMARY KEY AUTOINCREMENT,
        id_mouvement INTEGER NOT NULL,
        code_lettrage TEXT NOT NULL,
        montant_impute REAL NOT NULL CHECK(montant_impute > 0),
        date_imputation TEXT NOT NULL,
        FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE
    );
    """)

    cursor.execute("SELECT COUNT(*) AS nb FROM exercices;")
    if cursor.fetchone()["nb"] == 0:
        ex_courant = session.obtenir_exercice_actif()
        cursor.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (?, 0);",
            (ex_courant,),
        )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS mouvements_moyens_paiement (
            id_mouvement INTEGER PRIMARY KEY,
            moyen_paiement TEXT NOT NULL,
            FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE
        );
        """
    )

    # Référentiel élargi des tiers / partenaires (suivi transversal classes 4, 6 et 7)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS repertoire_tiers (
            id_partenaire INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT NOT NULL UNIQUE COLLATE NOCASE,
            id_tiers_cl4 TEXT UNIQUE,
            est_divers INTEGER NOT NULL DEFAULT 0 CHECK(est_divers IN (0, 1)),
            actif INTEGER NOT NULL DEFAULT 1 CHECK(actif IN (0, 1)),
            FOREIGN KEY (id_tiers_cl4) REFERENCES tiers(id_tiers) ON DELETE SET NULL
        );
        """
    )

    # Garantir l'existence du tiers système de secours « Divers »
    cursor.execute("SELECT 1 FROM repertoire_tiers WHERE est_divers = 1 LIMIT 1;")
    if cursor.fetchone() is None:
        cursor.execute(
            """
            INSERT OR IGNORE INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
            VALUES ('Divers', NULL, 1, 1);
            """
        )
        cursor.execute(
            """
            UPDATE repertoire_tiers
            SET est_divers = 1, actif = 1
            WHERE nom = 'Divers' COLLATE NOCASE;
            """
        )

    # Extension extra-comptable : association d'un tiers à un mouvement (classes 4, 6 et 7)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS mouvements_partenaires (
            id_mouvement INTEGER PRIMARY KEY,
            id_partenaire INTEGER NOT NULL,
            FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE,
            FOREIGN KEY (id_partenaire) REFERENCES repertoire_tiers(id_partenaire)
        );
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_mvt_partenaires_partenaire
        ON mouvements_partenaires (id_partenaire);
        """
    )

    # Écritures récurrentes / Abonnements mensuels
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS abonnements (
            id_abonnement INTEGER PRIMARY KEY AUTOINCREMENT,
            libelle TEXT NOT NULL,
            date_debut TEXT NOT NULL,
            date_fin TEXT,
            jour_prelevement INTEGER NOT NULL CHECK(jour_prelevement BETWEEN 1 AND 31),
            montant REAL NOT NULL CHECK(montant >= 0),
            compte_debit TEXT NOT NULL CHECK(length(compte_debit) = 5),
            compte_credit TEXT NOT NULL CHECK(length(compte_credit) = 5),
            moyen_paiement TEXT NOT NULL DEFAULT 'Prélèvement',
            actif INTEGER NOT NULL DEFAULT 1 CHECK(actif IN (0, 1)),
            id_partenaire INTEGER,
            commentaire TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (id_partenaire) REFERENCES repertoire_tiers(id_partenaire) ON DELETE SET NULL
        );
        """
    )
    cursor.execute("PRAGMA table_info(abonnements);")
    cols_abo = {row["name"] for row in cursor.fetchall()}
    if "id_partenaire" not in cols_abo:
        cursor.execute(
            "ALTER TABLE abonnements ADD COLUMN id_partenaire INTEGER REFERENCES repertoire_tiers(id_partenaire) ON DELETE SET NULL;"
        )
    if "commentaire" not in cols_abo:
        cursor.execute(
            "ALTER TABLE abonnements ADD COLUMN commentaire TEXT NOT NULL DEFAULT '';"
        )

    # Nettoyage des entrées auto-générées depuis les intitulés de comptes cl. 4 (non utilisées)
    cursor.execute(
        """
        DELETE FROM repertoire_tiers
        WHERE id_tiers_cl4 IS NOT NULL
          AND est_divers = 0
          AND id_partenaire NOT IN (SELECT DISTINCT id_partenaire FROM mouvements_partenaires)
          AND id_partenaire NOT IN (SELECT DISTINCT id_partenaire FROM abonnements WHERE id_partenaire IS NOT NULL);
        """
    )
    cursor.execute(
        """
        UPDATE repertoire_tiers
        SET id_tiers_cl4 = NULL
        WHERE id_tiers_cl4 IS NOT NULL;
        """
    )

    # Échéancier mensuel éditable des abonnements (trame par exercice)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS abonnements_echeances (
            id_echeance INTEGER PRIMARY KEY AUTOINCREMENT,
            id_abonnement INTEGER NOT NULL,
            annee INTEGER NOT NULL,
            mois INTEGER NOT NULL CHECK(mois BETWEEN 1 AND 12),
            date_echeance TEXT NOT NULL,
            libelle TEXT NOT NULL,
            montant REAL NOT NULL CHECK(montant >= 0),
            compte_debit TEXT NOT NULL CHECK(length(compte_debit) = 5),
            compte_credit TEXT NOT NULL CHECK(length(compte_credit) = 5),
            statut TEXT NOT NULL DEFAULT 'A_VENIR' CHECK(statut IN ('A_VENIR', 'COMPTABILISEE')),
            id_op INTEGER,
            FOREIGN KEY (id_abonnement) REFERENCES abonnements(id_abonnement) ON DELETE CASCADE,
            FOREIGN KEY (annee) REFERENCES exercices(annee),
            FOREIGN KEY (id_op) REFERENCES operations(id_op) ON DELETE SET NULL,
            UNIQUE(id_abonnement, annee, mois)
        );
        """
    )

    # Lignes comptables multi-lignes du modèle d'abonnement (ex. emprunt : capital + intérêts + assurance)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS abonnements_lignes (
            id_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
            id_abonnement INTEGER NOT NULL,
            ordre INTEGER NOT NULL DEFAULT 0,
            id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
            debit REAL NOT NULL DEFAULT 0.0 CHECK(debit >= 0),
            credit REAL NOT NULL DEFAULT 0.0 CHECK(credit >= 0),
            FOREIGN KEY (id_abonnement) REFERENCES abonnements(id_abonnement) ON DELETE CASCADE
        );
        """
    )

    # Lignes comptables multi-lignes personnalisées par échéance mensuelle
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS abonnements_echeances_lignes (
            id_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
            id_echeance INTEGER NOT NULL,
            ordre INTEGER NOT NULL DEFAULT 0,
            id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
            debit REAL NOT NULL DEFAULT 0.0 CHECK(debit >= 0),
            credit REAL NOT NULL DEFAULT 0.0 CHECK(credit >= 0),
            FOREIGN KEY (id_echeance) REFERENCES abonnements_echeances(id_echeance) ON DELETE CASCADE
        );
        """
    )

    # Plan pluriannuel d'échéancier (ex. tableau d'amortissement d'emprunt importé en XML)
    # Sans FK sur exercices(annee) afin de stocker tous les exercices futurs et remplir
    # automatiquement abonnements_echeances à chaque nouvel exercice ouvert.
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS abonnements_plan_pluriannuel (
            id_plan_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
            id_abonnement INTEGER NOT NULL,
            annee INTEGER NOT NULL,
            mois INTEGER NOT NULL CHECK(mois BETWEEN 1 AND 12),
            date_echeance TEXT NOT NULL,
            libelle TEXT NOT NULL DEFAULT '',
            ordre INTEGER NOT NULL DEFAULT 0,
            id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
            debit REAL NOT NULL DEFAULT 0.0 CHECK(debit >= 0),
            credit REAL NOT NULL DEFAULT 0.0 CHECK(credit >= 0),
            FOREIGN KEY (id_abonnement) REFERENCES abonnements(id_abonnement) ON DELETE CASCADE
        );
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_abo_plan_pluri_lookup
        ON abonnements_plan_pluriannuel(id_abonnement, annee, mois);
        """
    )

    # Budget prévisionnel par compte (5 chiffres) et rubrique du Tableau de financement
    # mois = 0 : modèle mensuel type ; mois = 1..12 : trame mensuelle de l'exercice
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS budget_lignes (
            id_budget_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            mois INTEGER NOT NULL CHECK(mois BETWEEN 0 AND 12),
            id_rubrique TEXT NOT NULL,
            id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
            montant REAL NOT NULL DEFAULT 0.0 CHECK(montant >= 0),
            UNIQUE(annee, mois, id_rubrique, id_compte),
            FOREIGN KEY (annee) REFERENCES exercices(annee)
        );
        """
    )

    # Commentaires libres par compte à 5 chiffres sur le budget d'un exercice
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS budget_commentaires (
            annee INTEGER NOT NULL,
            id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
            commentaire TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (annee, id_compte),
            FOREIGN KEY (annee) REFERENCES exercices(annee)
        );
        """
    )

    # Historique des transferts budgétaires (virements de crédits intra-mois ou inter-mois)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS budget_transferts (
            id_transfert INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            date_transfert TEXT NOT NULL,
            mois_source INTEGER NOT NULL CHECK(mois_source BETWEEN 1 AND 12),
            id_rubrique_source TEXT NOT NULL,
            id_compte_source TEXT NOT NULL CHECK(length(id_compte_source) = 5),
            mois_cible INTEGER NOT NULL CHECK(mois_cible BETWEEN 1 AND 12),
            id_rubrique_cible TEXT NOT NULL,
            id_compte_cible TEXT NOT NULL CHECK(length(id_compte_cible) = 5),
            montant REAL NOT NULL CHECK(montant > 0),
            motif TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (annee) REFERENCES exercices(annee)
        );
        """
    )

    # Historique des ajustements budgétaires ponctuels (+/-) tracés avec commentaire
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS budget_ajustements (
            id_ajustement INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            mois INTEGER NOT NULL CHECK(mois BETWEEN 1 AND 12),
            id_rubrique TEXT NOT NULL,
            id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
            montant REAL NOT NULL,
            date_ajustement TEXT NOT NULL,
            motif TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (annee) REFERENCES exercices(annee)
        );
        """
    )

    # Gestion de l'actif : immobilisations corporelles (multi-exercices)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS immobilisations (
            id_immo INTEGER PRIMARY KEY AUTOINCREMENT,
            libelle TEXT NOT NULL,
            id_compte_immo TEXT NOT NULL CHECK(length(id_compte_immo) = 5),
            id_compte_amort TEXT NOT NULL CHECK(length(id_compte_amort) = 5),
            id_compte_dotation TEXT NOT NULL DEFAULT '68100' CHECK(length(id_compte_dotation) = 5),
            date_acquisition TEXT NOT NULL,
            valeur_origine REAL NOT NULL CHECK(valeur_origine > 0),
            duree_annees INTEGER NOT NULL CHECK(duree_annees >= 0),
            methode TEXT NOT NULL DEFAULT 'LINEAIRE_PCG',
            statut TEXT NOT NULL DEFAULT 'ACTIF' CHECK(statut IN ('ACTIF', 'AMORTI', 'SORTI')),
            commentaire TEXT NOT NULL DEFAULT '',
            date_creation TEXT NOT NULL,
            date_sortie TEXT,
            motif_sortie TEXT NOT NULL DEFAULT '',
            vnc_sortie REAL NOT NULL DEFAULT 0.0,
            id_op_sortie INTEGER,
            id_op_acquisition INTEGER,
            FOREIGN KEY (id_op_sortie) REFERENCES operations(id_op) ON DELETE SET NULL,
            FOREIGN KEY (id_op_acquisition) REFERENCES operations(id_op) ON DELETE SET NULL
        );
        """
    )

    # Migration automatique de immobilisations si duree_annees >= 1 (pour autoriser 0 = non amortissable)
    row_immo_ddl = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'immobilisations';"
    ).fetchone()
    if row_immo_ddl and row_immo_ddl["sql"] and "duree_annees >= 1" in row_immo_ddl["sql"]:
        cols_immo_old = {
            r["name"]
            for r in cursor.execute("PRAGMA table_info(immobilisations);").fetchall()
        }
        conn.commit()
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            CREATE TABLE immobilisations_new (
                id_immo INTEGER PRIMARY KEY AUTOINCREMENT,
                libelle TEXT NOT NULL,
                id_compte_immo TEXT NOT NULL CHECK(length(id_compte_immo) = 5),
                id_compte_amort TEXT NOT NULL CHECK(length(id_compte_amort) = 5),
                id_compte_dotation TEXT NOT NULL DEFAULT '68100' CHECK(length(id_compte_dotation) = 5),
                date_acquisition TEXT NOT NULL,
                valeur_origine REAL NOT NULL CHECK(valeur_origine > 0),
                duree_annees INTEGER NOT NULL CHECK(duree_annees >= 0),
                methode TEXT NOT NULL DEFAULT 'LINEAIRE_PCG',
                statut TEXT NOT NULL DEFAULT 'ACTIF' CHECK(statut IN ('ACTIF', 'AMORTI', 'SORTI')),
                commentaire TEXT NOT NULL DEFAULT '',
                date_creation TEXT NOT NULL,
                date_sortie TEXT,
                motif_sortie TEXT NOT NULL DEFAULT '',
                vnc_sortie REAL NOT NULL DEFAULT 0.0,
                id_op_sortie INTEGER,
                id_op_acquisition INTEGER,
                FOREIGN KEY (id_op_sortie) REFERENCES operations(id_op) ON DELETE SET NULL,
                FOREIGN KEY (id_op_acquisition) REFERENCES operations(id_op) ON DELETE SET NULL
            );
            """
        )
        sel_date_s = "date_sortie" if "date_sortie" in cols_immo_old else "NULL"
        sel_motif_s = "motif_sortie" if "motif_sortie" in cols_immo_old else "''"
        sel_vnc_s = "vnc_sortie" if "vnc_sortie" in cols_immo_old else "0.0"
        sel_op_s = "id_op_sortie" if "id_op_sortie" in cols_immo_old else "NULL"
        sel_op_a = "id_op_acquisition" if "id_op_acquisition" in cols_immo_old else "NULL"
        cursor.execute(
            f"""
            INSERT INTO immobilisations_new (
                id_immo, libelle, id_compte_immo, id_compte_amort, id_compte_dotation,
                date_acquisition, valeur_origine, duree_annees, methode, statut,
                commentaire, date_creation, date_sortie, motif_sortie, vnc_sortie,
                id_op_sortie, id_op_acquisition
            )
            SELECT
                id_immo, libelle, id_compte_immo, id_compte_amort, id_compte_dotation,
                date_acquisition, valeur_origine, duree_annees, methode, statut,
                commentaire, date_creation, {sel_date_s}, {sel_motif_s}, {sel_vnc_s},
                {sel_op_s}, {sel_op_a}
            FROM immobilisations;
            """
        )
        cursor.execute("DROP TABLE immobilisations;")
        cursor.execute("ALTER TABLE immobilisations_new RENAME TO immobilisations;")
        conn.commit()
        cursor.execute("PRAGMA foreign_keys = ON;")

    # Migration indépendante des colonnes additionnelles sur immobilisations
    cols_immo = {
        r["name"]
        for r in cursor.execute("PRAGMA table_info(immobilisations);").fetchall()
    }
    if "date_sortie" not in cols_immo:
        cursor.execute("ALTER TABLE immobilisations ADD COLUMN date_sortie TEXT;")
    if "motif_sortie" not in cols_immo:
        cursor.execute(
            "ALTER TABLE immobilisations ADD COLUMN motif_sortie TEXT NOT NULL DEFAULT '';"
        )
    if "vnc_sortie" not in cols_immo:
        cursor.execute(
            "ALTER TABLE immobilisations ADD COLUMN vnc_sortie REAL NOT NULL DEFAULT 0.0;"
        )
    if "id_op_sortie" not in cols_immo:
        cursor.execute(
            "ALTER TABLE immobilisations ADD COLUMN id_op_sortie INTEGER REFERENCES operations(id_op) ON DELETE SET NULL;"
        )
    if "id_op_acquisition" not in cols_immo:
        cursor.execute(
            "ALTER TABLE immobilisations ADD COLUMN id_op_acquisition INTEGER REFERENCES operations(id_op) ON DELETE SET NULL;"
        )

    # Plan d'amortissement annuel par immobilisation (modifiable avant comptabilisation)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS amortissements_plan (
            id_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
            id_immo INTEGER NOT NULL,
            annee_exercice INTEGER NOT NULL,
            base_amortissable REAL NOT NULL,
            montant_annuite REAL NOT NULL CHECK(montant_annuite >= 0),
            amort_cumule REAL NOT NULL,
            vnc_fin REAL NOT NULL,
            statut TEXT NOT NULL DEFAULT 'A_COMPTABILISER' CHECK(statut IN ('A_COMPTABILISER', 'COMPTABILISE', 'ANTERIEUR', 'ANNULE')),
            id_op INTEGER,
            est_manuel INTEGER NOT NULL DEFAULT 0 CHECK(est_manuel IN (0, 1)),
            UNIQUE(id_immo, annee_exercice),
            FOREIGN KEY (id_immo) REFERENCES immobilisations(id_immo) ON DELETE CASCADE,
            FOREIGN KEY (id_op) REFERENCES operations(id_op) ON DELETE SET NULL
        );
        """
    )

    # Migration automatique de amortissements_plan pour autoriser le statut 'ANNULE'
    row_plan_ddl = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'amortissements_plan';"
    ).fetchone()
    if row_plan_ddl and row_plan_ddl["sql"] and "'ANNULE'" not in row_plan_ddl["sql"]:
        conn.commit()
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            CREATE TABLE amortissements_plan_new (
                id_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
                id_immo INTEGER NOT NULL,
                annee_exercice INTEGER NOT NULL,
                base_amortissable REAL NOT NULL,
                montant_annuite REAL NOT NULL CHECK(montant_annuite >= 0),
                amort_cumule REAL NOT NULL,
                vnc_fin REAL NOT NULL,
                statut TEXT NOT NULL DEFAULT 'A_COMPTABILISER' CHECK(statut IN ('A_COMPTABILISER', 'COMPTABILISE', 'ANTERIEUR', 'ANNULE')),
                id_op INTEGER,
                est_manuel INTEGER NOT NULL DEFAULT 0 CHECK(est_manuel IN (0, 1)),
                UNIQUE(id_immo, annee_exercice),
                FOREIGN KEY (id_immo) REFERENCES immobilisations(id_immo) ON DELETE CASCADE,
                FOREIGN KEY (id_op) REFERENCES operations(id_op) ON DELETE SET NULL
            );
            """
        )
        cursor.execute(
            """
            INSERT INTO amortissements_plan_new (
                id_ligne, id_immo, annee_exercice, base_amortissable, montant_annuite,
                amort_cumule, vnc_fin, statut, id_op, est_manuel
            )
            SELECT
                id_ligne, id_immo, annee_exercice, base_amortissable, montant_annuite,
                amort_cumule, vnc_fin, statut, id_op, est_manuel
            FROM amortissements_plan;
            """
        )
        cursor.execute("DROP TABLE amortissements_plan;")
        cursor.execute("ALTER TABLE amortissements_plan_new RENAME TO amortissements_plan;")
        conn.commit()
        cursor.execute("PRAGMA foreign_keys = ON;")

    # Gestion des utilisateurs (authentification locale/SSH au démarrage)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS utilisateurs (
            id_utilisateur INTEGER PRIMARY KEY AUTOINCREMENT,
            login TEXT NOT NULL UNIQUE CHECK(length(login) BETWEEN 1 AND 10),
            mdp_hash TEXT NOT NULL,
            actif INTEGER NOT NULL DEFAULT 1 CHECK(actif IN (0, 1)),
            date_creation TEXT NOT NULL
        );
        """
    )

    # Journal d'audit des actions utilisateurs (numéros d'opération AAA001 renouvelés par exercice)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS journal_audit (
            id_audit INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            code_op TEXT NOT NULL,
            horodatage TEXT NOT NULL,
            utilisateur TEXT NOT NULL,
            categorie TEXT NOT NULL,
            action TEXT NOT NULL,
            id_op INTEGER,
            details TEXT NOT NULL DEFAULT '',
            UNIQUE(annee, code_op)
        );
        """
    )

    # Notes et commentaires libres du Tableau de bord (écran TDB)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS tableau_bord_notes (
            id_note INTEGER PRIMARY KEY AUTOINCREMENT,
            date_maj TEXT NOT NULL,
            auteur TEXT NOT NULL DEFAULT '',
            contenu TEXT NOT NULL,
            niveau TEXT NOT NULL DEFAULT 'NORMAL' CHECK(niveau IN ('NORMAL', 'ALERTE', 'CRITIQUE'))
        );
        """
    )
    cols_notes = {
        r["name"]
        for r in cursor.execute("PRAGMA table_info(tableau_bord_notes);").fetchall()
    }
    if "niveau" not in cols_notes:
        cursor.execute(
            "ALTER TABLE tableau_bord_notes ADD COLUMN niveau TEXT NOT NULL DEFAULT 'NORMAL';"
        )

    # Défi d'audit Debug : anomalies volontaires mémorisées pour vérification en temps réel
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS debug_defi_anomalies (
            id_defi INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            code_anomalie TEXT NOT NULL,
            titre TEXT NOT NULL,
            indice TEXT NOT NULL,
            solution TEXT NOT NULL,
            meta_json TEXT NOT NULL DEFAULT '{}',
            cree_le TEXT NOT NULL
        );
        """
    )

    # Acquittements d'alertes de contrôles comptables (Tableau de bord — faux positifs vérifiés)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS controles_acquittements (
            id_acquittement INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            controle_id TEXT NOT NULL,
            empreinte TEXT NOT NULL,
            titre TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            motif TEXT NOT NULL DEFAULT '',
            date_acquittement TEXT NOT NULL,
            agent TEXT NOT NULL DEFAULT 'admin',
            UNIQUE(annee, controle_id, empreinte)
        );
        """
    )

    # Suivi fiscal des bulletins de paie (Menu 3.6 - Impôt sur le revenu)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS paie_suivi_fiscal (
            id_suivi INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            mois INTEGER NOT NULL CHECK(mois BETWEEN 1 AND 12),
            agent TEXT NOT NULL,
            montant_imposable_mois REAL NOT NULL DEFAULT 0.0,
            montant_imposable_annee REAL,
            pas_preleve REAL NOT NULL DEFAULT 0.0,
            taux_pas REAL,
            net_a_payer REAL NOT NULL DEFAULT 0.0,
            id_op INTEGER,
            source TEXT NOT NULL DEFAULT 'PDF',
            UNIQUE(annee, mois, agent)
        );
        """
    )

    # Charges déductibles & réductions/crédits d'impôt rattachés au Journal (Menu 3.6)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS ir_deductions (
            id_deduction INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            id_op INTEGER,
            id_compte TEXT NOT NULL DEFAULT '',
            date_op TEXT NOT NULL DEFAULT '',
            libelle TEXT NOT NULL,
            type_avantage TEXT NOT NULL CHECK(type_avantage IN ('DEDUCTION_REVENU', 'REDUCTION_IMPOT')),
            montant_base REAL NOT NULL,
            taux_pct REAL NOT NULL,
            montant_avantage REAL NOT NULL,
            commentaire TEXT NOT NULL DEFAULT ''
        );
        """
    )

    # Historique / Corbeille des écritures supprimées du journal (Menu 7.2)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS operations_supprimees (
            id_suppr INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            id_op_origine INTEGER NOT NULL,
            num_piece_origine INTEGER NOT NULL,
            date_op TEXT NOT NULL,
            libelle TEXT NOT NULL,
            commentaire TEXT NOT NULL DEFAULT '',
            commentaire_important INTEGER NOT NULL DEFAULT 0 CHECK(commentaire_important IN (0, 1)),
            type_op TEXT NOT NULL DEFAULT 'COURANTE' CHECK(type_op IN ('COURANTE', 'OUVERTURE', 'CLOTURE')),
            cree_par TEXT NOT NULL DEFAULT '',
            modifie_par TEXT NOT NULL DEFAULT '',
            montant_total REAL NOT NULL DEFAULT 0.0,
            mouvements_json TEXT NOT NULL,
            supprime_le TEXT NOT NULL,
            supprime_par TEXT NOT NULL DEFAULT '',
            motif_suppression TEXT NOT NULL DEFAULT '',
            statut TEXT NOT NULL DEFAULT 'SUPPRIMEE' CHECK(statut IN ('SUPPRIMEE', 'RESTAUREE')),
            restaure_le TEXT,
            restaure_par TEXT,
            id_op_restauree INTEGER,
            num_piece_restauree INTEGER,
            FOREIGN KEY (annee) REFERENCES exercices(annee)
        );
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_ops_suppr_annee_num
        ON operations_supprimees (annee, num_piece_origine);
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_ops_suppr_annee_statut
        ON operations_supprimees (annee, statut);
        """
    )

    # Historique Avant / Après des écritures modifiées du journal (Menu 7.3)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS operations_modifications (
            id_modif INTEGER PRIMARY KEY AUTOINCREMENT,
            annee INTEGER NOT NULL,
            id_op INTEGER NOT NULL,
            num_piece INTEGER NOT NULL,
            type_modif TEXT NOT NULL CHECK(type_modif IN ('ENTETE', 'MOUVEMENTS', 'COMPLET')),
            modifie_le TEXT NOT NULL,
            modifie_par TEXT NOT NULL DEFAULT '',
            avant_json TEXT NOT NULL,
            apres_json TEXT NOT NULL,
            resume_diff TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (annee) REFERENCES exercices(annee)
        );
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_ops_modif_annee_num
        ON operations_modifications (annee, num_piece);
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_ops_modif_id_op
        ON operations_modifications (id_op);
        """
    )

    # Migration automatique de journal_audit si créée sans colonne annee
    cols_audit = {
        r["name"]
        for r in cursor.execute("PRAGMA table_info(journal_audit);").fetchall()
    }
    if "annee" not in cols_audit:
        conn.commit()
        cursor.execute("BEGIN IMMEDIATE;")
        an_defaut = session.obtenir_exercice_actif()
        cursor.execute(
            """
            CREATE TABLE journal_audit_new (
                id_audit INTEGER PRIMARY KEY AUTOINCREMENT,
                annee INTEGER NOT NULL,
                code_op TEXT NOT NULL,
                horodatage TEXT NOT NULL,
                utilisateur TEXT NOT NULL,
                categorie TEXT NOT NULL,
                action TEXT NOT NULL,
                id_op INTEGER,
                details TEXT NOT NULL DEFAULT '',
                UNIQUE(annee, code_op)
            );
            """
        )
        cursor.execute(
            """
            INSERT INTO journal_audit_new (
                id_audit, annee, code_op, horodatage, utilisateur,
                categorie, action, id_op, details
            )
            SELECT
                id_audit, ?, code_op, horodatage, utilisateur,
                categorie, action, id_op, details
            FROM journal_audit;
            """,
            (an_defaut,),
        )
        cursor.execute("DROP TABLE journal_audit;")
        cursor.execute("ALTER TABLE journal_audit_new RENAME TO journal_audit;")
        conn.commit()

    conn.commit()
    conn.close()

    # Initialisation des tables du module Banque (core/bdd_bank.py)
    from core.bdd_bank import initialiser_tables_banque

    initialiser_tables_banque()


# === FIN MORCEAU 1/3 : IMPORTS, CHEMINS & INITIALISATION DE LA BDD ===


# === DÉBUT MORCEAU 2/3 : HELPERS SQL & EN-TÊTE CURSES ===
def recalculer_sens_racines(cursor, annee: int) -> None:
    """Recalcule le sens naturel (D, C ou A) de chaque compte racine par remontée hiérarchique.

    Règle :
      - Si la racine est forcée manuellement (sens_force = 1), son sens est préservé tel quel.
      - Sinon :
          * Tous les enfants sont D -> racine = D
          * Tous les enfants sont C -> racine = C
          * Contradiction (D et C, ou enfant en A) ou racine sans enfant -> racine = A (Aucun sens)
    """
    rows = cursor.execute(
        """
        SELECT id_compte, compte_parent, est_racine, sens_naturel, sens_force
        FROM plan_de_comptes
        WHERE annee = ?;
        """,
        (annee,),
    ).fetchall()
    if not rows:
        return

    sens_actuel: dict[str, str] = {}
    forces: set[str] = set()
    enfants_par_parent: dict[str, list[str]] = {}
    racines: list[str] = []

    for r in rows:
        c_id = r[0]
        c_parent = r[1]
        est_rac = r[2]
        sns = r[3]
        est_force = r[4]
        sens_actuel[c_id] = sns
        if est_force:
            forces.add(c_id)
        if c_parent:
            enfants_par_parent.setdefault(c_parent, []).append(c_id)
        if est_rac and est_rac > 0:
            racines.append(c_id)

    # Remontée bottom-up : racines les plus longues (4 chiffres) vers les classes (1 chiffre)
    racines.sort(key=lambda x: (-len(x), x))
    sens_calcule = dict(sens_actuel)

    for rac in racines:
        if rac in forces:
            # Sens forcé manuellement par l'utilisateur : ne pas écraser
            continue
        enfants = enfants_par_parent.get(rac, [])
        if not enfants:
            nouveau_sens = "A"
        else:
            sens_enfants = {sens_calcule.get(e, "A") for e in enfants}
            if sens_enfants == {"D"}:
                nouveau_sens = "D"
            elif sens_enfants == {"C"}:
                nouveau_sens = "C"
            else:
                nouveau_sens = "A"

        sens_calcule[rac] = nouveau_sens
        if nouveau_sens != sens_actuel.get(rac):
            cursor.execute(
                """
                UPDATE plan_de_comptes
                SET sens_naturel = ?
                WHERE id_compte = ? AND annee = ?;
                """,
                (nouveau_sens, rac, annee),
            )


def exercice_est_cloture(annee: int) -> bool:
    """Vérifie si un exercice est clôturé."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT est_cloture FROM exercices WHERE annee = ?;", (annee,))
    res = cursor.fetchone()
    conn.close()

    if res is not None:
        return res["est_cloture"] == 1

    return False


def compte_a_des_mouvements(id_compte: str) -> bool:
    """Indique si un compte possède au moins un mouvement enregistré."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM mouvements WHERE id_compte = ? LIMIT 1;", (id_compte,)
    )
    res = cursor.fetchone()
    conn.close()
    return res is not None


def detacher_enfants_de_parent(id_parent: str):
    """Détache les sous-comptes du parent désigné pour l'exercice actif."""
    ex_actif = session.obtenir_exercice_actif()
    if exercice_est_cloture(ex_actif):
        return

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE plan_de_comptes SET compte_parent = NULL WHERE compte_parent = ? AND annee = ?;",
        (id_parent, ex_actif),
    )
    conn.commit()
    conn.close()


# === FIN MORCEAU 2/3 : HELPERS SQL ===


# === DÉBUT MORCEAU 3/3 : IMPORT/EXPORT CSV ===
def plan_de_comptes_est_initialise() -> bool:
    """Indique si au moins un compte comptable existe déjà en base."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT COUNT(*) AS nb FROM plan_de_comptes;")
        resultat = cursor.fetchone()
        nb_comptes = resultat["nb"] if resultat else 0
        return nb_comptes > 0
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


def creer_exercice_si_absent(annee: int) -> None:
    """Crée l'exercice cible en statut ouvert s'il n'existe pas encore."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (?, 0);",
            (int(annee),),
        )
        conn.commit()
    finally:
        conn.close()


def synchroniser_exercice_actif_bdd() -> int:
    """Aligne l'exercice actif en session sur un exercice réellement présent en base.

    Si l'année active en session n'existe pas dans la table `exercices` (par exemple
    lorsque l'utilisateur a initialisé sa comptabilité sur 2027 en 2026), bascule
    automatiquement sur le dernier exercice ouvert existant (ou le dernier exercice).
    """
    ex_courant = session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        existe = cursor.execute(
            "SELECT 1 FROM exercices WHERE annee = ? LIMIT 1;", (ex_courant,)
        ).fetchone()
        if existe is not None:
            return ex_courant

        row = cursor.execute(
            "SELECT annee FROM exercices ORDER BY est_cloture ASC, annee DESC LIMIT 1;"
        ).fetchone()
        if row is not None:
            annee_cible = int(row["annee"])
            session.definir_exercice_actif(annee_cible)
            return annee_cible
        return ex_courant
    finally:
        conn.close()


def supprimer_exercice_si_vide(annee: int) -> bool:
    """Supprime un exercice s'il ne contient aucun compte ni aucune opération."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT COUNT(*) AS nb FROM plan_de_comptes WHERE annee = ?;",
            (int(annee),),
        )
        if cursor.fetchone()["nb"] > 0:
            return False
        cursor.execute(
            "SELECT COUNT(*) AS nb FROM operations WHERE annee = ?;",
            (int(annee),),
        )
        if cursor.fetchone()["nb"] > 0:
            return False
        cursor.execute("DELETE FROM exercices WHERE annee = ?;", (int(annee),))
        conn.commit()
        return cursor.rowcount > 0
    except sqlite3.IntegrityError:
        conn.rollback()
        return False
    finally:
        conn.close()


def compter_comptes_fichier_csv(fichier_csv: str) -> int:
    """Retourne le nombre de lignes de comptes valides dans un fichier CSV de plan de comptes."""
    if not fichier_csv or not os.path.exists(fichier_csv):
        return 0
    try:
        with open(fichier_csv, mode="r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f, delimiter=";")
            if not reader.fieldnames or "COMPTE" not in reader.fieldnames:
                return 0
            return sum(1 for row in reader if (row.get("COMPTE") or "").strip())
    except OSError:
        return 0


def reinitialiser_et_importer_csv(fichier_csv: str, annee_cible: int):
    """Vide le plan de comptes pour l'année ciblée et importe le fichier CSV (format minimal ou complet)."""
    if exercice_est_cloture(annee_cible):
        return False, f"Impossible : l'exercice {annee_cible} est clôturé."

    if not fichier_csv or not os.path.exists(fichier_csv):
        return False, "Fichier introuvable."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (?, 0);",
            (int(annee_cible),),
        )
        cursor.execute("DELETE FROM plan_de_comptes WHERE annee = ?;", (annee_cible,))

        parents_declares = {}
        sens_racines_csv = {}
        nb_importes = 0

        with open(fichier_csv, mode="r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f, delimiter=";")
            colonnes = {c.strip().upper() for c in (reader.fieldnames or []) if c}
            if "COMPTE" not in colonnes or "LIBELLE" not in colonnes:
                conn.rollback()
                return (
                    False,
                    "Format CSV invalide : colonnes COMPTE et LIBELLE requises (séparateur ';').",
                )

            for row in reader:
                row_norm = {
                    k.strip().upper(): (v.strip() if isinstance(v, str) else "")
                    for k, v in row.items()
                    if k
                }
                c_id = row_norm.get("COMPTE", "")
                c_lib = row_norm.get("LIBELLE", "")
                if not c_id or not c_lib:
                    continue

                if not c_id.isdigit() or not (1 <= len(c_id) <= 5):
                    raise ValueError(f"Numéro de compte invalide : '{c_id}'")

                cl_brute = row_norm.get("CLASSE", "")
                cl = int(cl_brute) if cl_brute.isdigit() else int(c_id[0])
                est_racine = len(c_id) if len(c_id) < 5 else 0

                sens_brut = row_norm.get("SENS", "").upper()
                if est_racine == 0 and sens_brut in ("D", "C"):
                    sens = sens_brut
                elif est_racine > 0 and sens_brut in ("D", "C", "A"):
                    sens = sens_brut
                    sens_racines_csv[c_id] = sens_brut
                else:
                    sens = "C" if cl in (1, 7) else "D"

                budg_brut = row_norm.get("BUDGET", "")
                if budg_brut in ("0", "1"):
                    budg = int(budg_brut)
                else:
                    budg = 1 if cl in (6, 7) else 0

                ancien_compte = row_norm.get("ANCIEN_COMPTE", "") or None
                parent_declare = row_norm.get("PARENT", "")
                if parent_declare:
                    parents_declares[c_id] = parent_declare

                cursor.execute(
                    """
                    INSERT INTO plan_de_comptes (
                        id_compte, annee, ancien_compte, libelle,
                        classe_pcg, est_racine, sens_naturel, est_budgetaire
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        c_id,
                        annee_cible,
                        ancien_compte,
                        c_lib,
                        cl,
                        est_racine,
                        sens,
                        budg,
                    ),
                )
                nb_importes += 1

        if nb_importes == 0:
            conn.rollback()
            return False, "Aucun compte valide trouvé dans le fichier CSV."

        cursor.execute(
            "SELECT id_compte FROM plan_de_comptes WHERE annee = ?;", (annee_cible,)
        )
        tous_set = {r["id_compte"] for r in cursor.fetchall()}
        for c in tous_set:
            parent_cible = None
            p_decl = parents_declares.get(c)
            if p_decl and p_decl != c and p_decl in tous_set:
                parent_cible = p_decl
            elif len(c) > 1:
                candidat = c[:-1]
                while candidat:
                    if candidat in tous_set:
                        parent_cible = candidat
                        break
                    candidat = candidat[:-1]

            if parent_cible:
                cursor.execute(
                    "UPDATE plan_de_comptes SET compte_parent = ? WHERE id_compte = ? AND annee = ?;",
                    (parent_cible, c, annee_cible),
                )

        recalculer_sens_racines(cursor, annee_cible)

        # Préserver comme forcées les racines dont le CSV déclare explicitement D ou C
        # alors que le calcul automatique a déduit autre chose (ex. classe 1 = C, classe 2 = D)
        if sens_racines_csv:
            rows_post = cursor.execute(
                "SELECT id_compte, sens_naturel FROM plan_de_comptes WHERE annee = ? AND est_racine > 0;",
                (annee_cible,),
            ).fetchall()
            for r_post in rows_post:
                cid_r = r_post["id_compte"]
                sns_csv = sens_racines_csv.get(cid_r)
                if sns_csv in ("D", "C") and sns_csv != r_post["sens_naturel"]:
                    cursor.execute(
                        "UPDATE plan_de_comptes SET sens_naturel = ?, sens_force = 1 WHERE id_compte = ? AND annee = ?;",
                        (sns_csv, cid_r, annee_cible),
                    )
            recalculer_sens_racines(cursor, annee_cible)

        conn.commit()
        return (
            True,
            f"Importation réussie : {nb_importes} comptes chargés pour l'exercice {annee_cible}.",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur : {str(e)}"
    finally:
        conn.close()


def exporter_plan_de_comptes_csv(nom_fichier: str = None):
    """Exporte le plan de comptes de l'exercice actif dans un fichier CSV."""
    import core.parametres as parametres

    ex_actif = session.obtenir_exercice_actif()
    dossier_plan = parametres.obtenir_dossier_sav_plan()
    os.makedirs(dossier_plan, exist_ok=True)

    if not nom_fichier:
        nom_fichier = (
            f"sauvegarde_plan_{ex_actif}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        )

    chemin_complet = os.path.join(dossier_plan, nom_fichier)

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id_compte, ancien_compte, libelle, compte_parent, classe_pcg, sens_naturel, est_budgetaire
            FROM plan_de_comptes WHERE annee = ? ORDER BY id_compte;
        """,
            (ex_actif,),
        )
        rows = cursor.fetchall()

        with open(chemin_complet, mode="w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(
                [
                    "COMPTE",
                    "ANCIEN_COMPTE",
                    "LIBELLE",
                    "PARENT",
                    "CLASSE",
                    "SENS",
                    "BUDGET",
                ]
            )
            for r in rows:
                writer.writerow(
                    [
                        r["id_compte"],
                        r["ancien_compte"],
                        r["libelle"],
                        r["compte_parent"],
                        r["classe_pcg"],
                        r["sens_naturel"],
                        r["est_budgetaire"],
                    ]
                )

        return True, f"Sauvegarde réussie dans {chemin_complet}"
    except Exception as e:
        return False, f"Erreur export : {str(e)}"
    finally:
        conn.close()
