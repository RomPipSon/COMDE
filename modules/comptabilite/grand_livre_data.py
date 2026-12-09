import sqlite3

import core.session as session
from core.bdd import DB_NAME


def lister_comptes_grand_livre(uniquement_mouvementes=True):
    """Retourne la liste des comptes de l'exercice actif (sécurisé contre les espaces CSV)."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    if uniquement_mouvementes:
        cursor.execute(
            """
            SELECT DISTINCT
                TRIM(p.id_compte) AS id_cpt,
                p.libelle,
                p.sens_naturel,
                p.classe_pcg
            FROM plan_de_comptes p
            INNER JOIN mouvements m ON TRIM(p.id_compte) = TRIM(m.id_compte)
            INNER JOIN operations o ON m.id_op = o.id_op AND o.annee = p.annee
            WHERE p.annee = ?
            ORDER BY id_cpt ASC;
            """,
            (ex_actif,),
        )
    else:
        cursor.execute(
            """
            SELECT
                TRIM(id_compte) AS id_cpt,
                libelle,
                sens_naturel,
                classe_pcg
            FROM plan_de_comptes
            WHERE annee = ? AND est_racine = 0
            ORDER BY id_cpt ASC;
            """,
            (ex_actif,),
        )

    comptes = cursor.fetchall()
    conn.close()
    return comptes


def obtenir_infos_compte(id_compte):
    """Récupère les métadonnées d'un compte pour l'exercice actif."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT TRIM(id_compte), libelle, sens_naturel, classe_pcg
        FROM plan_de_comptes
        WHERE TRIM(id_compte) = TRIM(?) AND annee = ?;
        """,
        (id_compte, ex_actif),
    )
    res = cursor.fetchone()
    conn.close()
    return res


def obtenir_mouvements_grand_livre(
    id_compte,
    sens_naturel="D",
    filtre_rappro="TOUS",
    filtre_texte="",
    inclure_enfants=None,
):
    """Récupère tous les mouvements chronologiques d'un compte (ou d'une racine et ses enfants) et calcule le solde progressif."""
    ex_actif = session.obtenir_exercice_actif()
    id_cpt_clean = str(id_compte or "").strip()
    mode_racine = (
        bool(inclure_enfants)
        if inclure_enfants is not None
        else (0 < len(id_cpt_clean) < 5)
    )

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    requete = """
        SELECT
            o.date_op,
            o.id_op,
            o.num_piece,
            o.libelle,
            o.commentaire,
            o.commentaire_important,
            m.id_mouvement,
            TRIM(m.id_compte) AS id_cpt_mvt,
            m.debit,
            m.credit,
            m.est_rapproche,
            COALESCE(mg.type_rapprochement, 'AUCUN'),
            COALESCE(mg.date_realisation_banque, '')
        FROM mouvements m
        INNER JOIN operations o ON m.id_op = o.id_op
        LEFT JOIN mouvements_gestion mg ON m.id_mouvement = mg.id_mouvement
        WHERE o.annee = ?
    """
    if mode_racine:
        requete += " AND TRIM(m.id_compte) LIKE ?"
        params = [ex_actif, f"{id_cpt_clean}%"]
    else:
        requete += " AND TRIM(m.id_compte) = TRIM(?)"
        params = [ex_actif, id_cpt_clean]

    if filtre_rappro == "RAPPROCHES":
        requete += " AND m.est_rapproche = 1"
    elif filtre_rappro == "NON_RAPPROCHES":
        requete += " AND m.est_rapproche = 0"

    if filtre_texte:
        requete += (
            " AND (LOWER(o.libelle) LIKE ? OR LOWER(o.commentaire) LIKE ?"
            " OR CAST(o.num_piece AS TEXT) = ? OR TRIM(m.id_compte) LIKE ?)"
        )
        motif = f"%{filtre_texte.lower()}%"
        params.extend([motif, motif, filtre_texte.strip(), f"{filtre_texte.strip()}%"])

    requete += """
        ORDER BY
            substr(o.date_op, 7, 4) ASC,
            substr(o.date_op, 4, 2) ASC,
            substr(o.date_op, 1, 2) ASC,
            o.num_piece ASC,
            o.id_op ASC,
            m.id_mouvement ASC;
    """

    cursor.execute(requete, params)
    rows = cursor.fetchall()
    conn.close()

    lignes_enrichies = []
    solde_cumule = 0.0
    total_debit = 0.0
    total_credit = 0.0

    for row in rows:
        (
            date_op,
            id_op,
            num_piece,
            libelle,
            commentaire,
            comm_imp,
            id_mvt,
            id_cpt_mvt,
            debit,
            credit,
            est_rapproche,
            type_rappro,
            date_banque,
        ) = row

        total_debit += debit
        total_credit += credit

        if sens_naturel == "C":
            solde_cumule += credit - debit
        else:
            solde_cumule += debit - credit

        lignes_enrichies.append(
            {
                "date_op": date_op,
                "id_op": id_op,
                "num_piece": num_piece if num_piece is not None else id_op,
                "id_compte": id_cpt_mvt,
                "libelle": libelle.replace("\n", " ").replace("\r", "").strip(),
                "commentaire": commentaire.replace("\n", " ").replace("\r", "").strip(),
                "comm_imp": comm_imp,
                "id_mvt": id_mvt,
                "debit": debit,
                "credit": credit,
                "est_rapproche": est_rapproche,
                "type_rappro": type_rappro,
                "date_banque": date_banque,
                "solde_progressif": solde_cumule,
            }
        )

    totaux = {
        "total_debit": total_debit,
        "total_credit": total_credit,
        "solde_final": solde_cumule,
        "nb_mouvements": len(lignes_enrichies),
    }
    return lignes_enrichies, totaux


def obtenir_detail_operation(id_op):
    """Récupère l'en-tête complet d'une opération et toutes ses lignes de contrepartie."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT id_op, num_piece, date_op, libelle, commentaire, commentaire_important
        FROM operations
        WHERE id_op = ?;
        """,
        (id_op,),
    )
    op = cursor.fetchone()

    cursor.execute(
        """
        SELECT
            TRIM(m.id_compte),
            COALESCE(p.libelle, 'Compte inconnu'),
            m.debit,
            m.credit,
            m.est_rapproche,
            COALESCE(mg.type_rapprochement, 'AUCUN'),
            COALESCE(mg.date_realisation_banque, '')
        FROM mouvements m
        INNER JOIN operations o ON m.id_op = o.id_op
        LEFT JOIN plan_de_comptes p ON TRIM(m.id_compte) = TRIM(p.id_compte) AND p.annee = o.annee
        LEFT JOIN mouvements_gestion mg ON m.id_mouvement = mg.id_mouvement
        WHERE m.id_op = ?
        ORDER BY m.id_mouvement ASC;
        """,
        (id_op,),
    )
    lignes = cursor.fetchall()
    conn.close()
    return op, lignes
