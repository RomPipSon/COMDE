import sqlite3

from core.bdd import DB_NAME


def initialiser_nouvel_exercice_contexte(
    nouvelle_annee: int, ancienne_annee: int
) -> tuple[bool, str]:
    """Initialise un nouvel exercice en clonant fidèlement le schéma réel du plan de comptes précédent."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        # 1. Création de la ligne d'exercice
        cursor.execute(
            "INSERT INTO exercices (annee, est_cloture) VALUES (?, 0);",
            (nouvelle_annee,),
        )

        # 2. Duplication directe et étanche d'une année sur l'autre (INSERT INTO ... SELECT)
        # Cette méthode recommandée évite les boucles for lentes et les erreurs de colonnes
        cursor.execute(
            """
            INSERT INTO plan_de_comptes (
                id_compte, annee, ancien_compte, libelle, compte_parent,
                classe_pcg, description, est_racine, sens_naturel, sens_force, est_budgetaire
            )
            SELECT
                id_compte, ?, ancien_compte, libelle, compte_parent,
                classe_pcg, description, est_racine, sens_naturel, sens_force, est_budgetaire
            FROM plan_de_comptes
            WHERE annee = ?;
            """,
            (nouvelle_annee, ancienne_annee),
        )

        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "EXERCICE",
            "INIT_EXERCICE",
            f"Initialisation exercice {nouvelle_annee} (clonage de {ancienne_annee})",
            annee=nouvelle_annee,
        )
        return (
            True,
            f"Succès : L'exercice {nouvelle_annee} a été initialisé par clonage de l'exercice {ancienne_annee}.",
        )

    except sqlite3.IntegrityError:
        conn.rollback()
        return (
            False,
            f"Erreur : L'exercice {nouvelle_annee} existe déjà en base de données.",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur système lors du clonage : {str(e)}"
    finally:
        conn.close()


def des_initialiser_exercice_contexte(annee_cible: int) -> tuple[bool, str]:
    """Supprime la structure d'un exercice si aucune écriture n'y figure."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT COUNT(*) FROM operations WHERE annee = ?;", (annee_cible,)
        )
        # Extraction sécurisée de la valeur entière du tuple fetchone()
        resultat = cursor.fetchone()
        nb_ops = resultat[0] if resultat else 0

        if nb_ops > 0:
            conn.close()
            return (
                False,
                f"REFUS : Des écritures comptables existent pour l'exercice {annee_cible} !",
            )

        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("DELETE FROM budget_ajustements WHERE annee = ?;", (annee_cible,))
        cursor.execute("DELETE FROM budget_transferts WHERE annee = ?;", (annee_cible,))
        cursor.execute("DELETE FROM budget_lignes WHERE annee = ?;", (annee_cible,))
        cursor.execute(
            "DELETE FROM reports_budget WHERE annee_cible = ? OR annee_origine = ?;",
            (annee_cible, annee_cible),
        )
        cursor.execute(
            "DELETE FROM operations_supprimees WHERE annee = ?;", (annee_cible,)
        )
        cursor.execute(
            "DELETE FROM operations_modifications WHERE annee = ?;", (annee_cible,)
        )
        cursor.execute("DELETE FROM plan_de_comptes WHERE annee = ?;", (annee_cible,))
        cursor.execute("DELETE FROM exercices WHERE annee = ?;", (annee_cible,))
        cursor.execute("PRAGMA foreign_keys = ON;")
        conn.commit()
        return (
            True,
            f"Succès : L'exercice {annee_cible} a été entièrement dés-initialisé.",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur : {str(e)}"
    finally:
        conn.close()


def obtenir_liste_exercices_enregistres():
    """Récupère l'ensemble des exercices comptables enregistrés en BDD par ordre décroissant."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT annee, est_cloture FROM exercices ORDER BY annee DESC;")
        liste_exercices = cursor.fetchall()
    except sqlite3.OperationalError:
        liste_exercices = []
    finally:
        conn.close()
    return liste_exercices
