import sqlite3

import core.session as session
from core.bdd import DB_NAME, detacher_enfants_de_parent, recalculer_sens_racines


def obtenir_plan_comptes_hierarchique(filtre_str=""):
    """Récupère et formate la liste des comptes ordonnée pour l'exercice actif."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    try:
        cursor.execute(
            """
            SELECT id_compte, ancien_compte, libelle, compte_parent, classe_pcg, description, est_racine, sens_naturel, est_budgetaire
            FROM plan_de_comptes WHERE annee = ? ORDER BY id_compte;
        """,
            (ex_actif,),
        )
        raw_rows = cursor.fetchall()
    except sqlite3.OperationalError:
        raw_rows = []
    conn.close()

    resultat = []
    for row in raw_rows:
        c_id, c_anc, c_lib, c_parent, c_classe, c_desc, c_rac, sns, budg = row
        if not c_id:
            continue
        resultat.append(
            (c_id, c_anc, c_lib, len(c_id) - 1, c_classe, c_parent, c_rac, sns, budg)
        )

    if filtre_str:
        f_clean = filtre_str.strip().upper()
        return [
            item
            for item in resultat
            if f_clean in " ".join(str(x) for x in item[:3]).upper()
        ]
    return resultat


def verifier_mouvements_et_compte(c_id):
    """Analyse fine des mouvements comptables pour un compte et ses enfants."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    cursor.execute(
        """
        SELECT COUNT(*) FROM mouvements m
        JOIN operations o ON m.id_op = o.id_op
        WHERE o.annee = ? AND (m.id_compte = ? OR m.id_compte LIKE ?);
    """,
        (ex_actif, c_id, f"{c_id}%"),
    )
    res_mvt = cursor.fetchone()
    conn.close()
    return res_mvt and res_mvt[0] > 0


def inverser_sens_naturel_compte(c_id):
    """Change le sens naturel : D <-> C pour un compte à 5 chiffres ; cycle D -> C -> A (forcé) pour une racine."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    cursor.execute(
        "SELECT sens_naturel, est_racine FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
        (c_id, ex_actif),
    )
    act = cursor.fetchone()
    if act:
        sens_actuel, est_rac = act[0], act[1]
        if est_rac and est_rac > 0:
            cycle = {"D": "C", "C": "A", "A": "D"}
            nouveau_sens = cycle.get(sens_actuel, "D")
            cursor.execute(
                "UPDATE plan_de_comptes SET sens_naturel = ?, sens_force = 1 WHERE id_compte = ? AND annee = ?;",
                (nouveau_sens, c_id, ex_actif),
            )
        else:
            nouveau_sens = "C" if sens_actuel == "D" else "D"
            cursor.execute(
                "UPDATE plan_de_comptes SET sens_naturel = ? WHERE id_compte = ? AND annee = ?;",
                (nouveau_sens, c_id, ex_actif),
            )
        recalculer_sens_racines(cursor, ex_actif)
        conn.commit()
    conn.close()


def basculer_indicateur_budgetaire(c_id):
    """Active ou désactive l'indicateur budgétaire pour un compte à 5 chiffres."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    cursor.execute(
        "SELECT est_budgetaire FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
        (c_id, ex_actif),
    )
    act = cursor.fetchone()
    if act:
        nouveau_budget = 1 if act[0] == 0 else 0
        cursor.execute(
            "UPDATE plan_de_comptes SET est_budgetaire = ? WHERE id_compte = ? AND annee = ?;",
            (nouveau_budget, c_id, ex_actif),
        )
        conn.commit()
    conn.close()


def trouver_parent_existant(cursor, id_compte, ex_actif):
    """Remonte la hiérarchie (ex: 45710 -> 4571 -> 457) pour trouver le parent existant le plus proche."""
    for longueur in range(len(id_compte) - 1, 0, -1):
        candidat = id_compte[:longueur]
        cursor.execute(
            "SELECT 1 FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
            (candidat, ex_actif),
        )
        if cursor.fetchone():
            return candidat
    return None


def inserer_nouveau_compte(nid, nanc, nlib):
    """Insère un compte créé manuellement en le rattachant au parent existant le plus proche."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    try:
        cl = int(nid[0])
        est_racine_bdd = len(nid) if len(nid) < 5 else 0
        sens_defaut = "C" if cl in (1, 7) else "D"
        budget_defaut = 1 if cl in (6, 7) else 0
        parent_valide = trouver_parent_existant(cursor, nid, ex_actif)

        cursor.execute(
            """
            INSERT INTO plan_de_comptes
            (id_compte, annee, ancien_compte, libelle, compte_parent, classe_pcg, description, est_racine, sens_naturel, est_budgetaire)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
            (
                nid,
                ex_actif,
                nanc if nanc else None,
                nlib,
                parent_valide,
                cl,
                "Création manuelle",
                est_racine_bdd,
                sens_defaut,
                budget_defaut,
            ),
        )

        msg_retour = "Succès"
        # Création automatique du compte d'amortissement 28xxx et mise à jour du mapping XML
        # pour tout nouveau compte d'immobilisation corporelle 21xxx (5 chiffres)
        if len(nid) == 5 and nid.isdigit() and nid.startswith("21"):
            from modules.comptabilite.immobilisations_data import (
                determiner_compte_amort_libre,
                enregistrer_mapping_compte_immo,
            )

            cursor.execute(
                "SELECT id_compte FROM plan_de_comptes WHERE annee = ?;",
                (ex_actif,),
            )
            comptes_existants = {row[0] for row in cursor.fetchall()}
            c_amort = determiner_compte_amort_libre(nid, comptes_existants)
            parent_amort = trouver_parent_existant(cursor, c_amort, ex_actif)
            lib_amort = f"Amortissement {nlib.strip()}" if nlib and nlib.strip() else f"Amortissement {nid}"

            cursor.execute(
                """
                INSERT INTO plan_de_comptes
                (id_compte, annee, ancien_compte, libelle, compte_parent, classe_pcg, description, est_racine, sens_naturel, est_budgetaire)
                VALUES (?, ?, ?, ?, ?, 2, ?, 0, 'C', 0);
                """,
                (
                    c_amort,
                    ex_actif,
                    None,
                    lib_amort,
                    parent_amort,
                    f"Création automatique (amortissement de {nid})",
                ),
            )
            enregistrer_mapping_compte_immo(nid, c_amort, nlib.strip() if nlib else "")
            msg_retour = (
                f"Succès : compte d'amortissement {c_amort} créé et mappé automatiquement."
            )

        recalculer_sens_racines(cursor, ex_actif)
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "PLAN",
            "CREATION_COMPTE",
            f"Création compte {nid} '{nlib}' (exercice {ex_actif})",
        )
        return True, msg_retour
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def mettre_a_jour_compte(nid, nanc, nlib, c_id):
    """Met à jour un compte existant et ses dépendances parentales de façon sécurisée."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        cl = int(nid[0])
        parent_valide = trouver_parent_existant(cursor, nid, ex_actif)

        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute(
            """
            UPDATE plan_de_comptes SET id_compte=?, ancien_compte=?, libelle=?, compte_parent=?, classe_pcg=?, est_racine=?
            WHERE id_compte=? AND annee=?;
        """,
            (
                nid,
                nanc,
                nlib,
                parent_valide,
                cl,
                len(nid) if len(nid) < 5 else 0,
                c_id,
                ex_actif,
            ),
        )
        cursor.execute(
            "UPDATE plan_de_comptes SET compte_parent=? WHERE compte_parent=? AND annee=?;",
            (nid, c_id, ex_actif),
        )
        cursor.execute("PRAGMA foreign_keys = ON;")
        recalculer_sens_racines(cursor, ex_actif)
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "PLAN",
            "MODIF_COMPTE",
            f"Modification compte {c_id} -> {nid} '{nlib}'",
            annee=ex_actif,
        )
        return True, "Succès"
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def supprimer_compte_et_detacher(c_id):
    """Supprime un compte du plan et détache ses enfants rattachés."""
    ex_actif = session.obtenir_exercice_actif()
    detacher_enfants_de_parent(c_id)
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    cursor.execute(
        "DELETE FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
        (c_id, ex_actif),
    )
    recalculer_sens_racines(cursor, ex_actif)
    conn.commit()
    conn.close()
    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "PLAN",
        "SUPPR_COMPTE",
        f"Suppression compte {c_id} (exercice {ex_actif})",
        annee=ex_actif,
    )


def obtenir_budg_compte(c_id_item, sns, budg):
    """Calcule de façon étanche le sens naturel (D/C/A) et l'indicateur budgétaire pour l'écran."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    cursor.execute(
        "SELECT sens_naturel, est_budgetaire FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
        (c_id_item, ex_actif),
    )
    res = cursor.fetchone()
    sns_cpt = res[0] if res else sns
    if len(c_id_item) == 5:
        budg_cpt = "[*]" if (res and res[1] == 1) else "[ ]"
    else:
        cursor.execute(
            "SELECT COUNT(*) FROM plan_de_comptes WHERE annee = ? AND id_compte LIKE ? AND length(id_compte) = 5 AND est_budgetaire = 1;",
            (ex_actif, f"{c_id_item}%"),
        )
        res_count = cursor.fetchone()
        budg_cpt = "[*]" if (res_count and res_count[0] > 0) else "[ ]"
    conn.close()
    return sns_cpt, budg_cpt


def mettre_a_jour_parent_lien(nouveau_parent, c_id):
    """Met à jour le raccordement parent-enfant d'un compte unique."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    try:
        cursor.execute(
            "UPDATE plan_de_comptes SET compte_parent = ? WHERE id_compte = ? AND annee = ?;",
            (nouveau_parent, c_id, ex_actif),
        )
        recalculer_sens_racines(cursor, ex_actif)
        conn.commit()
    finally:
        conn.close()


def mass_lier_enfants(c_id, enfants_coches):
    """Lie en masse une liste d'enfants à un compte racine parent."""
    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    try:
        for id_enfant in enfants_coches:
            cursor.execute(
                "UPDATE plan_de_comptes SET compte_parent = ? WHERE id_compte = ? AND annee = ?;",
                (c_id, id_enfant, ex_actif),
            )
        recalculer_sens_racines(cursor, ex_actif)
        conn.commit()
    finally:
        conn.close()


def est_ancetre_de(id_parent_potentiel, id_enfant_cible):
    """Retourne True si le parent potentiel dépend déjà de l'enfant (évite les boucles) sur l'exercice actif."""
    if not id_parent_potentiel or not id_enfant_cible:
        return False
    if id_parent_potentiel == id_enfant_cible:
        return True

    ex_actif = session.obtenir_exercice_actif()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")  # 🛡️ SÉCURISATION DU CONTEXTE
    try:
        cursor.execute(
            """
            WITH RECURSIVE lignee AS (
                SELECT compte_parent FROM plan_de_comptes
                WHERE id_compte = ? AND annee = ?
                UNION ALL
                SELECT p.compte_parent FROM plan_de_comptes p
                JOIN lignee l ON p.id_compte = l.compte_parent
                WHERE p.compte_parent IS NOT NULL AND p.annee = ?
            )
            SELECT 1 FROM lignee WHERE compte_parent = ? LIMIT 1;
        """,
            (id_parent_potentiel, ex_actif, ex_actif, id_enfant_cible),
        )
        res = cursor.fetchone()
    except sqlite3.OperationalError:
        res = None
    finally:
        conn.close()
    return res is not None
