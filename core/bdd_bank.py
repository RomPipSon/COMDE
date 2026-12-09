# === DÉBUT MORCEAU 1/4 : IMPORTS, INITIALISATION DES TABLES & UTILITAIRES SQL ===
import sqlite3
from typing import Dict, List, Optional, Tuple

from core.bdd import get_connection


def initialiser_tables_banque(conn: Optional[sqlite3.Connection] = None) -> None:
    """Crée les tables dédiées au module Banque et leurs index si inexistants."""
    close_conn = False
    if conn is None:
        conn = get_connection()
        close_conn = True

    cursor = conn.cursor()

    # 1. Référentiel des comptes bancaires (IBAN)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS comptes_bancaires (
        id_compte_banque INTEGER PRIMARY KEY AUTOINCREMENT,
        nom_banque TEXT NOT NULL,
        libelle TEXT NOT NULL,
        iban TEXT NOT NULL UNIQUE,
        bic TEXT NOT NULL DEFAULT '',
        code_banque_ofx TEXT NOT NULL DEFAULT '',
        numero_compte_ofx TEXT NOT NULL DEFAULT '',
        solde_initial REAL NOT NULL DEFAULT 0.0,
        actif INTEGER NOT NULL DEFAULT 1 CHECK(actif IN (0, 1)),
        est_principal INTEGER NOT NULL DEFAULT 0 CHECK(est_principal IN (0, 1)),
        type_compte TEXT NOT NULL DEFAULT 'BANQUE' CHECK(type_compte IN ('BANQUE', 'CAISSE'))
    );
    """)

    # Migration de schéma pour comptes_bancaires existants
    try:
        cursor.execute(
            "ALTER TABLE comptes_bancaires ADD COLUMN est_principal INTEGER NOT NULL DEFAULT 0;"
        )
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute(
            "ALTER TABLE comptes_bancaires ADD COLUMN type_compte TEXT NOT NULL DEFAULT 'BANQUE';"
        )
    except sqlite3.OperationalError:
        pass

    # 2. Liaisons N-N sans restriction de classe entre compte bancaire et plan comptable
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS comptes_bancaires_liaisons (
        id_compte_banque INTEGER NOT NULL,
        id_compte TEXT NOT NULL CHECK(length(id_compte) = 5),
        PRIMARY KEY (id_compte_banque, id_compte),
        FOREIGN KEY (id_compte_banque) REFERENCES comptes_bancaires(id_compte_banque) ON DELETE CASCADE
    );
    """)

    # 3. Historique des lots d'importation de relevés OFX
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS releves_imports (
        id_import INTEGER PRIMARY KEY AUTOINCREMENT,
        id_compte_banque INTEGER NOT NULL,
        nom_fichier TEXT NOT NULL,
        date_import TEXT NOT NULL,
        date_debut_releve TEXT NOT NULL DEFAULT '',
        date_fin_releve TEXT NOT NULL DEFAULT '',
        solde_releve_fin REAL,
        nb_lignes_total INTEGER NOT NULL DEFAULT 0,
        nb_lignes_importees INTEGER NOT NULL DEFAULT 0,
        nb_doublons_ignores INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (id_compte_banque) REFERENCES comptes_bancaires(id_compte_banque) ON DELETE CASCADE
    );
    """)

    # 4. Lignes individuelles des relevés bancaires importés (dédoublonnées via hash_unique)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS releves_lignes (
        id_releve_ligne INTEGER PRIMARY KEY AUTOINCREMENT,
        id_import INTEGER NOT NULL,
        id_compte_banque INTEGER NOT NULL,
        fitid TEXT NOT NULL,
        hash_unique TEXT NOT NULL UNIQUE,
        date_operation TEXT NOT NULL,
        annee INTEGER NOT NULL,
        montant REAL NOT NULL,
        type_op TEXT NOT NULL DEFAULT '',
        checknum TEXT NOT NULL DEFAULT '',
        libelle TEXT NOT NULL,
        memo TEXT NOT NULL DEFAULT '',
        est_rapproche INTEGER NOT NULL DEFAULT 0 CHECK(est_rapproche IN (0, 1)),
        code_rapprochement TEXT,
        est_ecarte INTEGER NOT NULL DEFAULT 0 CHECK(est_ecarte IN (0, 1)),
        est_manuel INTEGER NOT NULL DEFAULT 0 CHECK(est_manuel IN (0, 1)),
        FOREIGN KEY (id_import) REFERENCES releves_imports(id_import) ON DELETE CASCADE,
        FOREIGN KEY (id_compte_banque) REFERENCES comptes_bancaires(id_compte_banque) ON DELETE CASCADE
    );
    """)

    # Migration de schéma pour tables existantes
    try:
        cursor.execute("ALTER TABLE releves_lignes ADD COLUMN est_ecarte INTEGER NOT NULL DEFAULT 0;")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE releves_lignes ADD COLUMN est_manuel INTEGER NOT NULL DEFAULT 0;")
    except sqlite3.OperationalError:
        pass

    # 5. Table pivot de rapprochement (N lignes relevé <-> M mouvements comptables)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS rapprochements_banque (
        id_rapprochement INTEGER PRIMARY KEY AUTOINCREMENT,
        code_rapprochement TEXT NOT NULL,
        id_releve_ligne INTEGER,
        id_mouvement INTEGER,
        type_rapprochement TEXT NOT NULL CHECK(type_rapprochement IN ('MANUEL', 'FORCE', 'AUTO')),
        ecart_force REAL NOT NULL DEFAULT 0.0,
        commentaire TEXT NOT NULL DEFAULT '',
        date_rapprochement TEXT NOT NULL,
        FOREIGN KEY (id_releve_ligne) REFERENCES releves_lignes(id_releve_ligne) ON DELETE CASCADE,
        FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_releves_lignes_compte_annee
    ON releves_lignes (id_compte_banque, annee, est_rapproche);
    """)

    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_rapprochements_banque_code
    ON rapprochements_banque (code_rapprochement);
    """)

    cursor.execute(
        """
            CREATE TABLE IF NOT EXISTS mouvements_moyens_paiement (
                id_mouvement INTEGER PRIMARY KEY,
                moyen_paiement TEXT NOT NULL,
                FOREIGN KEY (id_mouvement) REFERENCES mouvements(id_mouvement) ON DELETE CASCADE
            );
            """
    )

    # 6. Historique des contrôles de rapprochement bancaire (état de concordance)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS controles_bancaires (
        id_controle INTEGER PRIMARY KEY AUTOINCREMENT,
        id_compte_banque INTEGER NOT NULL,
        annee INTEGER NOT NULL,
        date_controle TEXT NOT NULL,
        solde_releve REAL NOT NULL,
        solde_compta REAL NOT NULL,
        operations_releve_non_rapprochees REAL NOT NULL,
        operations_compta_non_rapprochees REAL NOT NULL,
        solde_releve_rectifie REAL NOT NULL,
        solde_compta_rectifie REAL NOT NULL,
        ecart REAL NOT NULL,
        est_conforme INTEGER NOT NULL DEFAULT 1,
        commentaire TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (id_compte_banque) REFERENCES comptes_bancaires(id_compte_banque) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_controles_bancaires_compte_annee
    ON controles_bancaires (id_compte_banque, annee, date_controle);
    """)

    # 7. Historique des comptages / rapprochements de caisse (liquide)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS rapprochements_caisse (
        id_rappro_caisse INTEGER PRIMARY KEY AUTOINCREMENT,
        id_compte_banque INTEGER NOT NULL,
        annee INTEGER NOT NULL,
        date_controle TEXT NOT NULL,
        horodatage TEXT NOT NULL,
        montant_attendu REAL NOT NULL,
        montant_reel REAL NOT NULL,
        ecart REAL NOT NULL,
        justification TEXT NOT NULL DEFAULT '',
        id_op INTEGER,
        utilisateur TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (id_compte_banque) REFERENCES comptes_bancaires(id_compte_banque) ON DELETE CASCADE,
        FOREIGN KEY (id_op) REFERENCES operations(id_op) ON DELETE SET NULL
    );
    """)

    if close_conn:
        conn.commit()
        conn.close()


# === FIN MORCEAU 1/4 : IMPORTS, INITIALISATION DES TABLES & UTILITAIRES SQL ===


# === DÉBUT MORCEAU 2/4 : REQUÊTES COMPTES BANCAIRES & LIAISONS COMPTABLES ===
def sql_inserer_compte_bancaire(
    cursor: sqlite3.Cursor,
    nom_banque: str,
    libelle: str,
    iban: str,
    bic: str,
    code_banque_ofx: str,
    numero_compte_ofx: str,
    solde_initial: float,
    actif: int = 1,
    type_compte: str = "BANQUE",
) -> int:
    """Insère un nouveau compte bancaire ou caisse et retourne son ID."""
    cursor.execute(
        """
        INSERT INTO comptes_bancaires (
            nom_banque, libelle, iban, bic, code_banque_ofx, numero_compte_ofx,
            solde_initial, actif, type_compte
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            nom_banque,
            libelle,
            iban,
            bic,
            code_banque_ofx,
            numero_compte_ofx,
            solde_initial,
            actif,
            type_compte,
        ),
    )
    return cursor.lastrowid


def sql_maj_compte_bancaire(
    cursor: sqlite3.Cursor,
    id_compte_banque: int,
    nom_banque: str,
    libelle: str,
    iban: str,
    bic: str,
    code_banque_ofx: str,
    numero_compte_ofx: str,
    solde_initial: float,
    actif: int = 1,
    type_compte: str = "BANQUE",
) -> None:
    """Met à jour un compte bancaire ou caisse existant."""
    cursor.execute(
        """
        UPDATE comptes_bancaires
        SET nom_banque = ?,
            libelle = ?,
            iban = ?,
            bic = ?,
            code_banque_ofx = ?,
            numero_compte_ofx = ?,
            solde_initial = ?,
            actif = ?,
            type_compte = ?,
            est_principal = CASE WHEN ? = 0 THEN 0 ELSE est_principal END
        WHERE id_compte_banque = ?;
        """,
        (
            nom_banque,
            libelle,
            iban,
            bic,
            code_banque_ofx,
            numero_compte_ofx,
            solde_initial,
            actif,
            type_compte,
            actif,
            id_compte_banque,
        ),
    )


def sql_definir_compte_principal(id_compte_banque: int) -> None:
    """Définit de manière exclusive et atomique le compte bancaire principal."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute("UPDATE comptes_bancaires SET est_principal = 0;")
        cursor.execute(
            "UPDATE comptes_bancaires SET est_principal = 1 WHERE id_compte_banque = ?;",
            (id_compte_banque,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def sql_remplacer_liaisons_compte(
    cursor: sqlite3.Cursor, id_compte_banque: int, comptes_rattaches: List[str]
) -> None:
    """Remplace la liste des numéros de comptes comptables liés à un compte bancaire."""
    cursor.execute(
        "DELETE FROM comptes_bancaires_liaisons WHERE id_compte_banque = ?;",
        (id_compte_banque,),
    )
    for num_compte in comptes_rattaches:
        cursor.execute(
            """
            INSERT INTO comptes_bancaires_liaisons (id_compte_banque, id_compte)
            VALUES (?, ?);
            """,
            (id_compte_banque, num_compte),
        )


def sql_lister_comptes_bancaires(uniquement_actifs: bool = False) -> List[Dict]:
    """Retourne tous les comptes bancaires avec leurs comptes comptables rattachés."""
    conn = get_connection()
    cursor = conn.cursor()

    where_clause = "WHERE cb.actif = 1" if uniquement_actifs else ""
    cursor.execute(f"""
        SELECT cb.id_compte_banque, cb.nom_banque, cb.libelle, cb.iban, cb.bic,
               cb.code_banque_ofx, cb.numero_compte_ofx, cb.solde_initial, cb.actif,
               cb.est_principal, cb.type_compte
        FROM comptes_bancaires cb
        {where_clause}
        ORDER BY cb.est_principal DESC, cb.type_compte ASC, cb.nom_banque ASC, cb.libelle ASC;
    """)
    comptes = [dict(row) for row in cursor.fetchall()]

    for c in comptes:
        cursor.execute(
            """
            SELECT id_compte
            FROM comptes_bancaires_liaisons
            WHERE id_compte_banque = ?
            ORDER BY id_compte ASC;
            """,
            (c["id_compte_banque"],),
        )
        c["comptes_rattaches"] = [r["id_compte"] for r in cursor.fetchall()]

    conn.close()
    return comptes


def sql_obtenir_compte_bancaire(id_compte_banque: int) -> Optional[Dict]:
    """Retourne le détail complet d'un compte bancaire par son identifiant."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT id_compte_banque, nom_banque, libelle, iban, bic,
               code_banque_ofx, numero_compte_ofx, solde_initial, actif,
               est_principal, type_compte
        FROM comptes_bancaires
        WHERE id_compte_banque = ?;
        """,
        (id_compte_banque,),
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None

    compte = dict(row)
    cursor.execute(
        """
        SELECT id_compte
        FROM comptes_bancaires_liaisons
        WHERE id_compte_banque = ?
        ORDER BY id_compte ASC;
        """,
        (id_compte_banque,),
    )
    compte["comptes_rattaches"] = [r["id_compte"] for r in cursor.fetchall()]
    conn.close()
    return compte


def sql_compte_bancaire_a_des_lignes(id_compte_banque: int) -> bool:
    """Vérifie si des lignes de relevé sont rattachées à ce compte bancaire."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM releves_lignes WHERE id_compte_banque = ? LIMIT 1;",
        (id_compte_banque,),
    )
    existe = cursor.fetchone() is not None
    conn.close()
    return existe


def sql_supprimer_compte_bancaire(id_compte_banque: int) -> None:
    """Supprime un compte bancaire et ses liaisons."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM comptes_bancaires WHERE id_compte_banque = ?;",
        (id_compte_banque,),
    )
    conn.commit()
    conn.close()


def sql_lister_comptes_imputables_exercice(annee: int) -> List[Dict]:
    """Liste tous les comptes d'imputation (5 chiffres) d'un exercice sans restriction de classe."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT id_compte, libelle, classe_pcg, sens_naturel
        FROM plan_de_comptes
        WHERE annee = ? AND length(id_compte) = 5
        ORDER BY id_compte ASC;
        """,
        (annee,),
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


# === FIN MORCEAU 2/4 : REQUÊTES COMPTES BANCAIRES & LIAISONS COMPTABLES ===


# === DÉBUT MORCEAU 3/4 : REQUÊTES IMPORTATION OFX & GESTION DES RELEVÉS ===
def sql_filtrer_hash_existants(hashes: List[str]) -> set:
    """Retourne l'ensemble des hash_unique déjà présents dans releves_lignes."""
    if not hashes:
        return set()
    conn = get_connection()
    cursor = conn.cursor()
    existants = set()
    # Découpage par paquets de 500 pour respecter la limite de variables SQLite
    for i in range(0, len(hashes), 500):
        lot = hashes[i : i + 500]
        placeholders = ",".join("?" for _ in lot)
        cursor.execute(
            f"SELECT hash_unique FROM releves_lignes WHERE hash_unique IN ({placeholders});",
            lot,
        )
        for r in cursor.fetchall():
            existants.add(r["hash_unique"])
    conn.close()
    return existants


def sql_inserer_import_et_lignes(
    id_compte_banque: int,
    nom_fichier: str,
    date_import: str,
    date_debut_releve: str,
    date_fin_releve: str,
    solde_releve_fin: Optional[float],
    nb_lignes_total: int,
    nouvelles_lignes: List[Dict],
    nb_doublons_ignores: int,
) -> int:
    """Enregistre en transaction l'en-tête d'import et les nouvelles lignes non doublonnées."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO releves_imports (
                id_compte_banque, nom_fichier, date_import, date_debut_releve,
                date_fin_releve, solde_releve_fin, nb_lignes_total,
                nb_lignes_importees, nb_doublons_ignores
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                id_compte_banque,
                nom_fichier,
                date_import,
                date_debut_releve,
                date_fin_releve,
                solde_releve_fin,
                nb_lignes_total,
                len(nouvelles_lignes),
                nb_doublons_ignores,
            ),
        )
        id_import = cursor.lastrowid

        for lg in nouvelles_lignes:
            cursor.execute(
                """
                INSERT INTO releves_lignes (
                    id_import, id_compte_banque, fitid, hash_unique,
                    date_operation, annee, montant, type_op, checknum,
                    libelle, memo, est_rapproche, code_rapprochement
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL);
                """,
                (
                    id_import,
                    id_compte_banque,
                    lg["fitid"],
                    lg["hash_unique"],
                    lg["date_operation"],
                    lg["annee"],
                    lg["montant"],
                    lg["type_op"],
                    lg["checknum"],
                    lg["libelle"],
                    lg["memo"],
                ),
            )

        conn.commit()
        return id_import
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def sql_lister_imports_releves(id_compte_banque: Optional[int] = None) -> List[Dict]:
    """Liste l'historique des imports OFX (filtré par compte bancaire si précisé)."""
    conn = get_connection()
    cursor = conn.cursor()
    if id_compte_banque is not None:
        cursor.execute(
            """
            SELECT ri.*,
                   ri.date_debut_releve AS date_debut,
                   ri.date_fin_releve AS date_fin,
                   cb.nom_banque, cb.libelle AS libelle_compte, cb.iban
            FROM releves_imports ri
            JOIN comptes_bancaires cb ON cb.id_compte_banque = ri.id_compte_banque
            WHERE ri.id_compte_banque = ?
            ORDER BY ri.id_import DESC;
            """,
            (id_compte_banque,),
        )
    else:
        cursor.execute("""
            SELECT ri.*,
                   ri.date_debut_releve AS date_debut,
                   ri.date_fin_releve AS date_fin,
                   cb.nom_banque, cb.libelle AS libelle_compte, cb.iban
            FROM releves_imports ri
            JOIN comptes_bancaires cb ON cb.id_compte_banque = ri.id_compte_banque
            ORDER BY ri.id_import DESC;
        """)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_import_a_des_lignes_rapprochees(id_import: int) -> bool:
    """Vérifie si au moins une ligne d'un lot d'import est déjà rapprochée."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM releves_lignes WHERE id_import = ? AND est_rapproche = 1 LIMIT 1;",
        (id_import,),
    )
    existe = cursor.fetchone() is not None
    conn.close()
    return existe


def sql_supprimer_import_ofx(id_import: int) -> None:
    """Supprime un lot d'import et toutes ses lignes (cascade)."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM releves_imports WHERE id_import = ?;", (id_import,))
    conn.commit()
    conn.close()


# === FIN MORCEAU 3/4 : REQUÊTES IMPORTATION OFX & GESTION DES RELEVÉS ===


# === DÉBUT MORCEAU 4/4 : REQUÊTES RAPPROCHEMENT BANCAIRE & SOLDES ===
def sql_lister_lignes_releve_exercice(
    id_compte_banque: int, annee: int, uniquement_non_rapprochees: bool = True
) -> List[Dict]:
    """Récupère les lignes de relevé de l'exercice N + les suspens non rapprochés <= N."""
    conn = get_connection()
    cursor = conn.cursor()

    if uniquement_non_rapprochees:
        filtre_annee_statut = "AND rl.annee <= ? AND rl.est_rapproche = 0"
        params = (id_compte_banque, annee)
    else:
        # Affiche tout l'exercice N + les lignes des années précédentes encore en suspens
        filtre_annee_statut = (
            "AND (rl.annee = ? OR (rl.annee < ? AND rl.est_rapproche = 0))"
        )
        params = (id_compte_banque, annee, annee)

    cursor.execute(
        f"""
        SELECT rl.id_releve_ligne, rl.id_import, rl.id_compte_banque, rl.fitid,
               rl.date_operation, rl.annee, rl.montant, rl.type_op, rl.checknum,
               rl.libelle, rl.memo, rl.est_rapproche, rl.code_rapprochement,
               (
                   SELECT rb.type_rapprochement
                   FROM rapprochements_banque rb
                   WHERE rb.id_releve_ligne = rl.id_releve_ligne
                   LIMIT 1
               ) AS type_rapprochement
        FROM releves_lignes rl
        WHERE rl.id_compte_banque = ?
          {filtre_annee_statut}
          AND rl.est_ecarte = 0
        ORDER BY substr(rl.date_operation, 7, 4) ASC,
                 substr(rl.date_operation, 4, 2) ASC,
                 substr(rl.date_operation, 1, 2) ASC,
                 rl.id_releve_ligne ASC;
        """,
        params,
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_lister_mouvements_comptables_banque(
    comptes_rattaches: List[str], annee: int, uniquement_non_rapproches: bool = True
) -> List[Dict]:
    """Récupère les écritures comptables des comptes rattachés sur l'exercice strict."""
    if not comptes_rattaches:
        return []

    conn = get_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in comptes_rattaches)
    filtre_rap = "AND m.est_rapproche = 0" if uniquement_non_rapproches else ""

    params: List = list(comptes_rattaches)
    params.append(annee)

    cursor.execute(
        f"""
        SELECT m.id_mouvement, m.id_op, o.num_piece, o.date_op, o.annee,
               o.libelle AS libelle_op, o.commentaire,
               m.id_compte, p.libelle AS libelle_compte,
               m.debit, m.credit,
               ROUND(m.debit - m.credit, 2) AS montant_banque,
               m.est_rapproche,
               COALESCE(mg.type_rapprochement, 'AUCUN') AS type_rapprochement,
               mg.date_realisation_banque,
               (
                   SELECT rb.code_rapprochement
                   FROM rapprochements_banque rb
                   WHERE rb.id_mouvement = m.id_mouvement
                   LIMIT 1
               ) AS code_rapprochement
        FROM mouvements m
        JOIN operations o ON o.id_op = m.id_op
        LEFT JOIN plan_de_comptes p ON p.id_compte = m.id_compte AND p.annee = o.annee
        LEFT JOIN mouvements_gestion mg ON mg.id_mouvement = m.id_mouvement
        WHERE m.id_compte IN ({placeholders})
          AND o.annee = ?
          {filtre_rap}
        ORDER BY substr(o.date_op, 7, 4) ASC,
                 substr(o.date_op, 4, 2) ASC,
                 substr(o.date_op, 1, 2) ASC,
                 o.num_piece ASC,
                 m.id_mouvement ASC;
        """,
        params,
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_obtenir_prochain_code_rapprochement(
    cursor: sqlite3.Cursor, prefixe: str
) -> str:
    """Génère le prochain code séquentiel (ex. R0001, F0001, A0001)."""
    cursor.execute(
        """
        SELECT code_rapprochement
        FROM rapprochements_banque
        WHERE code_rapprochement LIKE ?
        ORDER BY CAST(substr(code_rapprochement, 2) AS INTEGER) DESC
        LIMIT 1;
        """,
        (f"{prefixe}%",),
    )
    row = cursor.fetchone()
    if not row or not row["code_rapprochement"]:
        return f"{prefixe}0001"
    try:
        num = int(row["code_rapprochement"][1:]) + 1
    except ValueError:
        num = 1
    return f"{prefixe}{num:04d}"


def sql_verifier_lignes_releve(
    ids_releve: List[int], id_compte_banque: int, annee: int
) -> List[Dict]:
    """Vérifie l'éligibilité des lignes de relevé sélectionnées (exercice N ou antérieur)."""
    if not ids_releve:
        return []
    conn = get_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in ids_releve)
    params = list(ids_releve) + [id_compte_banque, annee]
    cursor.execute(
        f"""
        SELECT id_releve_ligne, montant, date_operation, est_rapproche
        FROM releves_lignes
        WHERE id_releve_ligne IN ({placeholders})
          AND id_compte_banque = ?
          AND annee <= ?;
        """,
        params,
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_verifier_mouvements_compta(
    ids_mouvements: List[int], comptes_rattaches: List[str], annee: int
) -> List[Dict]:
    """Récupère et vérifie l'éligibilité des mouvements comptables sélectionnés."""
    if not ids_mouvements or not comptes_rattaches:
        return []
    conn = get_connection()
    cursor = conn.cursor()
    ph_mvt = ",".join("?" for _ in ids_mouvements)
    ph_cpt = ",".join("?" for _ in comptes_rattaches)
    params = list(ids_mouvements) + list(comptes_rattaches) + [annee]
    cursor.execute(
        f"""
        SELECT m.id_mouvement, m.debit, m.credit,
               ROUND(m.debit - m.credit, 2) AS montant_banque,
               m.est_rapproche, o.date_op
        FROM mouvements m
        JOIN operations o ON o.id_op = m.id_op
        WHERE m.id_mouvement IN ({ph_mvt})
          AND m.id_compte IN ({ph_cpt})
          AND o.annee = ?;
        """,
        params,
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_enregistrer_rapprochement_transaction(
    ids_releve: List[int],
    ids_mouvements: List[int],
    type_rapprochement: str,
    prefixe_code: str,
    ecart_force: float,
    commentaire: str,
    date_rapprochement: str,
    date_realisation_banque: str,
) -> str:
    """Enregistre de façon atomique un rapprochement bancaire et met à jour les statuts."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        code = sql_obtenir_prochain_code_rapprochement(cursor, prefixe_code)

        for id_rl in ids_releve:
            cursor.execute(
                """
                INSERT INTO rapprochements_banque (
                    code_rapprochement, id_releve_ligne, id_mouvement,
                    type_rapprochement, ecart_force, commentaire, date_rapprochement
                )
                VALUES (?, ?, NULL, ?, ?, ?, ?);
                """,
                (
                    code,
                    id_rl,
                    type_rapprochement,
                    ecart_force,
                    commentaire,
                    date_rapprochement,
                ),
            )
            cursor.execute(
                """
                UPDATE releves_lignes
                SET est_rapproche = 1, code_rapprochement = ?
                WHERE id_releve_ligne = ?;
                """,
                (code, id_rl),
            )

        for id_mvt in ids_mouvements:
            cursor.execute(
                """
                INSERT INTO rapprochements_banque (
                    code_rapprochement, id_releve_ligne, id_mouvement,
                    type_rapprochement, ecart_force, commentaire, date_rapprochement
                )
                VALUES (?, NULL, ?, ?, ?, ?, ?);
                """,
                (
                    code,
                    id_mvt,
                    type_rapprochement,
                    ecart_force,
                    commentaire,
                    date_rapprochement,
                ),
            )
            cursor.execute(
                "UPDATE mouvements SET est_rapproche = 1 WHERE id_mouvement = ?;",
                (id_mvt,),
            )
            cursor.execute(
                """
                INSERT INTO mouvements_gestion (id_mouvement, type_rapprochement, date_realisation_banque)
                VALUES (?, ?, ?)
                ON CONFLICT(id_mouvement) DO UPDATE SET
                    type_rapprochement = excluded.type_rapprochement,
                    date_realisation_banque = excluded.date_realisation_banque;
                """,
                (id_mvt, type_rapprochement, date_realisation_banque),
            )

        conn.commit()
        return code
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def sql_obtenir_annees_lot_rapprochement(code_rapprochement: str) -> Tuple[set, set]:
    """Retourne (annees_releves, annees_operations) liées à un code de rapprochement."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT DISTINCT rl.annee
        FROM rapprochements_banque rb
        JOIN releves_lignes rl ON rl.id_releve_ligne = rb.id_releve_ligne
        WHERE rb.code_rapprochement = ?
        UNION
        SELECT DISTINCT annee
        FROM releves_lignes
        WHERE code_rapprochement = ?;
        """,
        (code_rapprochement, code_rapprochement),
    )
    annees_rel = {r["annee"] for r in cursor.fetchall()}

    cursor.execute(
        """
        SELECT DISTINCT o.annee
        FROM rapprochements_banque rb
        JOIN mouvements m ON m.id_mouvement = rb.id_mouvement
        JOIN operations o ON o.id_op = m.id_op
        WHERE rb.code_rapprochement = ?;
        """,
        (code_rapprochement,),
    )
    annees_op = {r["annee"] for r in cursor.fetchall()}

    conn.close()
    return annees_rel, annees_op


def sql_annuler_rapprochement_transaction(code_rapprochement: str) -> None:
    """Annule intégralement un lot de rapprochement et remet les lignes en non rapprochées."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id_releve_ligne, id_mouvement
            FROM rapprochements_banque
            WHERE code_rapprochement = ?;
            """,
            (code_rapprochement,),
        )
        liens = cursor.fetchall()

        ids_rl = [
            r["id_releve_ligne"] for r in liens if r["id_releve_ligne"] is not None
        ]
        ids_mvt = [r["id_mouvement"] for r in liens if r["id_mouvement"] is not None]

        for id_rl in ids_rl:
            cursor.execute(
                """
                UPDATE releves_lignes
                SET est_rapproche = 0, code_rapprochement = NULL
                WHERE id_releve_ligne = ?;
                """,
                (id_rl,),
            )

        for id_mvt in ids_mvt:
            cursor.execute(
                "UPDATE mouvements SET est_rapproche = 0 WHERE id_mouvement = ?;",
                (id_mvt,),
            )
            cursor.execute(
                """
                UPDATE mouvements_gestion
                SET type_rapprochement = 'AUCUN', date_realisation_banque = NULL
                WHERE id_mouvement = ?;
                """,
                (id_mvt,),
            )

        cursor.execute(
            """
            UPDATE releves_lignes
            SET est_rapproche = 0, code_rapprochement = NULL
            WHERE code_rapprochement = ?;
            """,
            (code_rapprochement,),
        )

        cursor.execute(
            "DELETE FROM rapprochements_banque WHERE code_rapprochement = ?;",
            (code_rapprochement,),
        )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def sql_calculer_synthese_rapprochement(
    id_compte_banque: int, comptes_rattaches: List[str], annee: int
) -> Dict:
    """Calcule les totaux rapprochés (N) et en suspens (<= N côté banque, N côté compta)."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN est_rapproche = 1 AND annee = ? THEN montant ELSE 0 END), 0.0) AS rel_rapproche,
            COALESCE(SUM(CASE WHEN est_rapproche = 0 AND annee <= ? THEN montant ELSE 0 END), 0.0) AS rel_non_rapproche,
            COALESCE(SUM(CASE WHEN annee = ? OR (annee < ? AND est_rapproche = 0) THEN montant ELSE 0 END), 0.0) AS rel_total
        FROM releves_lignes
        WHERE id_compte_banque = ? AND est_ecarte = 0;
        """,
        (annee, annee, annee, annee, id_compte_banque),
    )
    res_rel = dict(cursor.fetchone())

    if comptes_rattaches:
        placeholders = ",".join("?" for _ in comptes_rattaches)
        params = list(comptes_rattaches) + [annee]
        cursor.execute(
            f"""
            SELECT
                COALESCE(SUM(CASE WHEN m.est_rapproche = 1 THEN (m.debit - m.credit) ELSE 0 END), 0.0) AS compta_rapproche,
                COALESCE(SUM(CASE WHEN m.est_rapproche = 0 THEN (m.debit - m.credit) ELSE 0 END), 0.0) AS compta_non_rapproche,
                COALESCE(SUM(m.debit - m.credit), 0.0) AS compta_total
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE m.id_compte IN ({placeholders}) AND o.annee = ?;
            """,
            params,
        )
        res_compta = dict(cursor.fetchone())
    else:
        res_compta = {
            "compta_rapproche": 0.0,
            "compta_non_rapproche": 0.0,
            "compta_total": 0.0,
        }

    conn.close()
    return {
        "rel_rapproche": round(res_rel["rel_rapproche"], 2),
        "rel_non_rapproche": round(res_rel["rel_non_rapproche"], 2),
        "rel_total": round(res_rel["rel_total"], 2),
        "compta_rapproche": round(res_compta["compta_rapproche"], 2),
        "compta_non_rapproche": round(res_compta["compta_non_rapproche"], 2),
        "compta_total": round(res_compta["compta_total"], 2),
        "ecart_rapproche": round(
            res_rel["rel_rapproche"] - res_compta["compta_rapproche"], 2
        ),
    }


def sql_obtenir_dernier_solde_releve(id_compte_banque: int) -> Tuple[Optional[float], str]:
    """Retourne le dernier solde de relevé extrait (solde_releve_fin, date_fin) ou None."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT solde_releve_fin, date_fin_releve
        FROM releves_imports
        WHERE id_compte_banque = ? AND solde_releve_fin IS NOT NULL
        ORDER BY id_import DESC
        LIMIT 1;
        """,
        (id_compte_banque,),
    )
    row = cursor.fetchone()
    conn.close()
    if row and row["solde_releve_fin"] is not None:
        return float(row["solde_releve_fin"]), str(row["date_fin_releve"] or "")
    return None, ""


def sql_calculer_details_etat_rapprochement(
    id_compte_banque: int, comptes_rattaches: List[str], annee: int
) -> Dict:
    """Calcule les montants détaillés de l'état de rapprochement bancaire (comptabilité et relevé)."""
    conn = get_connection()
    cursor = conn.cursor()

    # Côté relevé bancaire : montants en suspens (non rapprochés) et total cumulé
    cursor.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN est_rapproche = 0 AND montant > 0 THEN montant ELSE 0 END), 0.0) AS credits_releve_nr,
            COALESCE(SUM(CASE WHEN est_rapproche = 0 AND montant < 0 THEN ABS(montant) ELSE 0 END), 0.0) AS debits_releve_nr,
            COALESCE(SUM(CASE WHEN est_rapproche = 0 THEN montant ELSE 0 END), 0.0) AS net_releve_nr,
            COALESCE(SUM(montant), 0.0) AS total_mouvements_releve,
            COUNT(CASE WHEN est_rapproche = 0 THEN 1 END) AS nb_releve_nr
        FROM releves_lignes
        WHERE id_compte_banque = ? AND annee <= ? AND est_ecarte = 0;
        """,
        (id_compte_banque, annee),
    )
    row_rel = dict(cursor.fetchone())

    # Côté comptabilité : solde du compte 512 et écritures non rapprochées
    if comptes_rattaches:
        placeholders = ",".join("?" for _ in comptes_rattaches)
        params_solde = list(comptes_rattaches) + [annee]
        cursor.execute(
            f"""
            SELECT
                COALESCE(SUM(m.debit), 0.0) AS total_debit_compta,
                COALESCE(SUM(m.credit), 0.0) AS total_credit_compta,
                COALESCE(SUM(m.debit - m.credit), 0.0) AS solde_compta,
                COALESCE(SUM(CASE WHEN m.est_rapproche = 0 THEN m.debit ELSE 0 END), 0.0) AS debits_compta_nr,
                COALESCE(SUM(CASE WHEN m.est_rapproche = 0 THEN m.credit ELSE 0 END), 0.0) AS credits_compta_nr,
                COALESCE(SUM(CASE WHEN m.est_rapproche = 0 THEN (m.debit - m.credit) ELSE 0 END), 0.0) AS net_compta_nr,
                COUNT(CASE WHEN m.est_rapproche = 0 THEN 1 END) AS nb_compta_nr
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE m.id_compte IN ({placeholders}) AND o.annee = ?;
            """,
            params_solde,
        )
        row_cpt = dict(cursor.fetchone())
    else:
        row_cpt = {
            "total_debit_compta": 0.0,
            "total_credit_compta": 0.0,
            "solde_compta": 0.0,
            "debits_compta_nr": 0.0,
            "credits_compta_nr": 0.0,
            "net_compta_nr": 0.0,
            "nb_compta_nr": 0,
        }

    conn.close()
    return {
        "credits_releve_nr": round(row_rel["credits_releve_nr"], 2),
        "debits_releve_nr": round(row_rel["debits_releve_nr"], 2),
        "net_releve_nr": round(row_rel["net_releve_nr"], 2),
        "total_mouvements_releve": round(row_rel["total_mouvements_releve"], 2),
        "nb_releve_nr": row_rel["nb_releve_nr"],
        "total_debit_compta": round(row_cpt["total_debit_compta"], 2),
        "total_credit_compta": round(row_cpt["total_credit_compta"], 2),
        "solde_compta": round(row_cpt["solde_compta"], 2),
        "debits_compta_nr": round(row_cpt["debits_compta_nr"], 2),
        "credits_compta_nr": round(row_cpt["credits_compta_nr"], 2),
        "net_compta_nr": round(row_cpt["net_compta_nr"], 2),
        "nb_compta_nr": row_cpt["nb_compta_nr"],
    }


def sql_inserer_controle_bancaire(
    id_compte_banque: int,
    annee: int,
    date_controle: str,
    solde_releve: float,
    solde_compta: float,
    operations_releve_non_rapprochees: float,
    operations_compta_non_rapprochees: float,
    solde_releve_rectifie: float,
    solde_compta_rectifie: float,
    ecart: float,
    est_conforme: int,
    commentaire: str = "",
) -> int:
    """Enregistre un contrôle d'état de rapprochement dans la table controles_bancaires."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO controles_bancaires (
            id_compte_banque, annee, date_controle,
            solde_releve, solde_compta,
            operations_releve_non_rapprochees, operations_compta_non_rapprochees,
            solde_releve_rectifie, solde_compta_rectifie,
            ecart, est_conforme, commentaire
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id_compte_banque,
            annee,
            date_controle,
            round(solde_releve, 2),
            round(solde_compta, 2),
            round(operations_releve_non_rapprochees, 2),
            round(operations_compta_non_rapprochees, 2),
            round(solde_releve_rectifie, 2),
            round(solde_compta_rectifie, 2),
            round(ecart, 2),
            est_conforme,
            commentaire.strip(),
        ),
    )
    id_ctrl = cursor.lastrowid
    conn.commit()
    conn.close()
    return id_ctrl


def sql_lister_controles_bancaires(
    id_compte_banque: Optional[int] = None, annee: Optional[int] = None
) -> List[Dict]:
    """Liste l'historique des contrôles de rapprochement enregistrés."""
    conn = get_connection()
    cursor = conn.cursor()
    filtres = []
    params = []
    if id_compte_banque is not None:
        filtres.append("cb.id_compte_banque = ?")
        params.append(id_compte_banque)
    if annee is not None:
        filtres.append("cb.annee = ?")
        params.append(annee)

    where_clause = f"WHERE {' AND '.join(filtres)}" if filtres else ""
    cursor.execute(
        f"""
        SELECT cb.*, b.nom_banque, b.libelle AS libelle_banque, b.iban
        FROM controles_bancaires cb
        JOIN comptes_bancaires b ON b.id_compte_banque = cb.id_compte_banque
        {where_clause}
        ORDER BY cb.id_controle DESC;
        """,
        params,
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_supprimer_controle_bancaire(id_controle: int) -> bool:
    """Supprime une entrée de l'historique des contrôles."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM controles_bancaires WHERE id_controle = ?;", (id_controle,))
    nb = cursor.rowcount
    conn.commit()
    conn.close()
    return nb > 0


def sql_lister_lignes_import(id_import: int) -> List[Dict]:
    """Liste toutes les lignes d'un import donné (actives et écartées)."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT rl.*,
               (
                   SELECT rb.type_rapprochement
                   FROM rapprochements_banque rb
                   WHERE rb.id_releve_ligne = rl.id_releve_ligne
                   LIMIT 1
               ) AS type_rapprochement,
               (
                   SELECT rb.id_mouvement
                   FROM rapprochements_banque rb
                   WHERE rb.id_releve_ligne = rl.id_releve_ligne
                   LIMIT 1
               ) AS id_mouvement_lie
        FROM releves_lignes rl
        WHERE rl.id_import = ?
        ORDER BY substr(rl.date_operation, 7, 4) ASC,
                 substr(rl.date_operation, 4, 2) ASC,
                 substr(rl.date_operation, 1, 2) ASC,
                 rl.id_releve_ligne ASC;
        """,
        (id_import,),
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def sql_obtenir_ligne_releve(id_releve_ligne: int) -> Optional[Dict]:
    """Retourne une ligne de relevé par son identifiant."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT rl.*,
               (
                   SELECT rb.id_mouvement
                   FROM rapprochements_banque rb
                   WHERE rb.id_releve_ligne = rl.id_releve_ligne
                   LIMIT 1
               ) AS id_mouvement_lie
        FROM releves_lignes rl
        WHERE rl.id_releve_ligne = ?;
        """,
        (id_releve_ligne,),
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def sql_modifier_ligne_releve(
    id_releve_ligne: int, date_operation: str, annee: int, montant: float, libelle: str
) -> bool:
    """Met à jour les données d'une ligne de relevé."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE releves_lignes
        SET date_operation = ?,
            annee = ?,
            montant = ?,
            libelle = ?
        WHERE id_releve_ligne = ?;
        """,
        (date_operation.strip(), annee, round(montant, 2), libelle.strip(), id_releve_ligne),
    )
    ok = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return ok


def sql_basculer_ecartement_ligne_releve(id_releve_ligne: int) -> Tuple[bool, int, str]:
    """Bascule le statut écarté (1/0) d'une ligne de relevé si elle n'est pas rapprochée."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT est_rapproche, est_ecarte, code_rapprochement FROM releves_lignes WHERE id_releve_ligne = ?;",
        (id_releve_ligne,),
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return False, 0, "Ligne introuvable."
    if row["est_rapproche"] == 1:
        conn.close()
        return False, row["est_ecarte"], "Impossible d'écarter une ligne déjà rapprochée. Dé-rapprochez-la d'abord."

    nouveau_statut = 1 if row["est_ecarte"] == 0 else 0
    cursor.execute(
        "UPDATE releves_lignes SET est_ecarte = ? WHERE id_releve_ligne = ?;",
        (nouveau_statut, id_releve_ligne),
    )
    conn.commit()
    conn.close()
    msg = "Ligne écartée du rapprochement (protégée contre tout réimport)." if nouveau_statut == 1 else "Ligne rétablie dans le relevé actif."
    return True, nouveau_statut, msg


def sql_inserer_ligne_releve_manuelle(
    id_import: int,
    id_compte_banque: int,
    fitid: str,
    hash_unique: str,
    date_operation: str,
    annee: int,
    montant: float,
    type_op: str,
    libelle: str,
) -> int:
    """Insère une ligne de relevé créée manuellement."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO releves_lignes (
            id_import, id_compte_banque, fitid, hash_unique,
            date_operation, annee, montant, type_op,
            libelle, memo, est_rapproche, est_ecarte, est_manuel
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 0, 1);
        """,
        (
            id_import,
            id_compte_banque,
            fitid,
            hash_unique,
            date_operation.strip(),
            annee,
            round(montant, 2),
            type_op.strip().upper(),
            libelle.strip(),
        ),
    )
    id_ligne = cursor.lastrowid
    conn.commit()
    conn.close()
    return id_ligne


def sql_supprimer_ligne_releve_manuelle(id_releve_ligne: int) -> Tuple[bool, str]:
    """Supprime définitivement une ligne de relevé manuelle (uniquement si non rapprochée)."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT est_manuel, est_rapproche FROM releves_lignes WHERE id_releve_ligne = ?;",
        (id_releve_ligne,),
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return False, "Ligne introuvable."
    if row["est_manuel"] != 1:
        conn.close()
        return False, "Seules les lignes créées manuellement peuvent être supprimées. Les lignes importées doivent être écartées."
    if row["est_rapproche"] == 1:
        conn.close()
        return False, "Impossible de supprimer une ligne déjà rapprochée. Dé-rapprochez-la d'abord."

    cursor.execute("DELETE FROM releves_lignes WHERE id_releve_ligne = ?;", (id_releve_ligne,))
    conn.commit()
    conn.close()
    return True, "Ligne manuelle supprimée."


def sql_recalculer_metadonnees_import(id_import: int) -> Dict:
    """Recalcule et met à jour les dates extrêmes et le nombre de lignes actives d'un import."""
    conn = get_connection()
    cursor = conn.cursor()

    # Dates et volume des lignes actives (non écartées)
    cursor.execute(
        """
        SELECT
            COUNT(CASE WHEN est_ecarte = 0 THEN 1 END) AS nb_actives,
            COUNT(*) AS nb_total,
            MIN(CASE WHEN est_ecarte = 0 THEN substr(date_operation, 7, 4) || substr(date_operation, 4, 2) || substr(date_operation, 1, 2) END) AS min_dt,
            MAX(CASE WHEN est_ecarte = 0 THEN substr(date_operation, 7, 4) || substr(date_operation, 4, 2) || substr(date_operation, 1, 2) END) AS max_dt,
            COALESCE(SUM(CASE WHEN est_ecarte = 0 THEN montant ELSE 0 END), 0.0) AS somme_actives
        FROM releves_lignes
        WHERE id_import = ?;
        """,
        (id_import,),
    )
    row = dict(cursor.fetchone())

    date_deb = ""
    date_fin = ""
    if row["min_dt"]:
        s = row["min_dt"]
        date_deb = f"{s[6:8]}/{s[4:6]}/{s[0:4]}"
    if row["max_dt"]:
        s = row["max_dt"]
        date_fin = f"{s[6:8]}/{s[4:6]}/{s[0:4]}"

    cursor.execute(
        """
        UPDATE releves_imports
        SET date_debut_releve = CASE WHEN ? != '' THEN ? ELSE date_debut_releve END,
            date_fin_releve = CASE WHEN ? != '' THEN ? ELSE date_fin_releve END,
            nb_lignes_importees = ?
        WHERE id_import = ?;
        """,
        (date_deb, date_deb, date_fin, date_fin, row["nb_actives"], id_import),
    )
    conn.commit()
    conn.close()
    return {
        "id_import": id_import,
        "date_debut": date_deb,
        "date_fin": date_fin,
        "nb_actives": row["nb_actives"],
        "nb_total": row["nb_total"],
        "somme_actives": round(row["somme_actives"], 2),
    }


# === FIN MORCEAU 4/4 : REQUÊTES RAPPROCHEMENT BANCAIRE & SOLDES ===
