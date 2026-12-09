import random

import core.bdd as bdd
import core.bdd_bank as bdd_bank
import core.session as session
from core.bdd import exercice_est_cloture, get_connection
from modules.comptabilite.journal_data import obtenir_prochain_num_piece


def obtenir_comptes_par_prefixe(ex_actif: int, prefixe: str) -> list:
    """Récupère les comptes imputables (5 chiffres) commençant par un préfixe donné."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id_compte FROM plan_de_comptes WHERE annee = ? AND id_compte LIKE ? AND est_racine = 0;",
        (ex_actif, f"{prefixe}%"),
    )
    comptes = [row["id_compte"] for row in cursor.fetchall()]
    conn.close()
    return comptes


def supprimer_toutes_les_ecritures_contexte():
    """Purge proprement toutes les opérations et mouvements de l'exercice actif."""
    ex_actif = session.obtenir_exercice_actif()
    if exercice_est_cloture(ex_actif):
        return (
            False,
            f"REFUS : L'exercice {ex_actif} est clôturé. Purge interdite.",
        )

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            DELETE FROM mouvements
            WHERE id_op IN (SELECT id_op FROM operations WHERE annee = ?);
            """,
            (ex_actif,),
        )
        cursor.execute("DELETE FROM operations WHERE annee = ?;", (ex_actif,))
        cursor.execute(
            "DELETE FROM operations_supprimees WHERE annee = ?;", (ex_actif,)
        )
        cursor.execute(
            "DELETE FROM operations_modifications WHERE annee = ?;", (ex_actif,)
        )
        cursor.execute(
            """
            DELETE FROM operations
            WHERE id_op NOT IN (SELECT DISTINCT id_op FROM mouvements);
            """
        )

        cursor.execute("SELECT COUNT(*) AS nb FROM operations;")
        if cursor.fetchone()["nb"] == 0:
            cursor.execute(
                "DELETE FROM sqlite_sequence WHERE name IN ('operations', 'mouvements');"
            )

        conn.commit()
        return (
            True,
            f"Succès : Le journal de l'exercice {ex_actif} a été entièrement vidé.",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de la purge : {str(e)}"
    finally:
        conn.close()


def _ventiler_montant(montant_total: float, nb_parts: int) -> list:
    """Découpe un montant total en nb_parts sous-montants positifs dont la somme est exacte."""
    if nb_parts <= 1:
        return [round(montant_total, 2)]

    parts = []
    reste = round(montant_total, 2)
    for idx in range(nb_parts - 1):
        max_part = max(1.0, reste - (nb_parts - 1 - idx) * 1.0)
        part = round(random.uniform(1.0, max_part), 2)
        parts.append(part)
        reste = round(reste - part, 2)

    parts.append(round(reste, 2))
    return parts


def generer_operations_aleatoires_exercice(ops_a_creer: int):
    """Injecte des pièces comptables équilibrées (2 à 7 lignes, 1 à 6 débits et le reste au crédit)."""
    ex_actif = session.obtenir_exercice_actif()
    if exercice_est_cloture(ex_actif):
        return (
            False,
            f"REFUS : L'exercice {ex_actif} est clôturé. Injection interdite.",
        )

    comptes_banque = obtenir_comptes_par_prefixe(ex_actif, "512")
    comptes_fournisseurs = obtenir_comptes_par_prefixe(ex_actif, "401")
    comptes_clients = obtenir_comptes_par_prefixe(ex_actif, "411")
    comptes_charges = obtenir_comptes_par_prefixe(ex_actif, "6")
    comptes_produits = obtenir_comptes_par_prefixe(ex_actif, "7")

    if not comptes_banque:
        return (
            False,
            "Erreur : Compte Banque (512xx) introuvable. Initialisez le plan d'abord !",
        )

    lignes_creees_total = 0
    conn = get_connection()
    cursor = conn.cursor()

    try:
        prochain_num = obtenir_prochain_num_piece(cursor, ex_actif)

        for i in range(ops_a_creer):
            jour = random.randint(1, 28)
            mois = random.randint(1, 12)
            date_op = f"{jour:02d}/{mois:02d}/{ex_actif}"

            nb_lignes = random.randint(2, 7)
            nb_debits = random.randint(1, nb_lignes - 1)
            nb_credits = nb_lignes - nb_debits

            montant_total = round(random.uniform(50.0 * nb_lignes, 2500.0), 2)
            parts_debit = _ventiler_montant(montant_total, nb_debits)
            parts_credit = _ventiler_montant(montant_total, nb_credits)

            scenario = random.choice(
                ["ACHAT", "VENTE", "REGLEMENT_FOURNISSEUR", "ENCAISSEMENT_CLIENT"]
            )
            mouvements_piece = []

            if scenario == "ACHAT":
                libelle = f"FACT_ACHAT SIMULE #{i + 1} ({nb_debits}D/{nb_credits}C)"
                for mnt in parts_debit:
                    cpt_d = (
                        random.choice(comptes_charges) if comptes_charges else "60700"
                    )
                    mouvements_piece.append((cpt_d, mnt, 0.0))
                for mnt in parts_credit:
                    cpt_c = (
                        random.choice(comptes_fournisseurs)
                        if comptes_fournisseurs
                        else "40100"
                    )
                    mouvements_piece.append((cpt_c, 0.0, mnt))

            elif scenario == "VENTE":
                libelle = f"FACT_VENTE SIMULEE #{i + 1} ({nb_debits}D/{nb_credits}C)"
                for mnt in parts_debit:
                    cpt_d = (
                        random.choice(comptes_clients) if comptes_clients else "41100"
                    )
                    mouvements_piece.append((cpt_d, mnt, 0.0))
                for mnt in parts_credit:
                    cpt_c = (
                        random.choice(comptes_produits) if comptes_produits else "70700"
                    )
                    mouvements_piece.append((cpt_c, 0.0, mnt))

            elif scenario == "REGLEMENT_FOURNISSEUR":
                libelle = f"VIR_REGLEMENT FOURN #{i + 1} ({nb_debits}D/{nb_credits}C)"
                for mnt in parts_debit:
                    cpt_d = (
                        random.choice(comptes_fournisseurs)
                        if comptes_fournisseurs
                        else "40100"
                    )
                    mouvements_piece.append((cpt_d, mnt, 0.0))
                for mnt in parts_credit:
                    cpt_c = random.choice(comptes_banque)
                    mouvements_piece.append((cpt_c, 0.0, mnt))

            else:
                libelle = (
                    f"REM_ENCAISSEMENT CLIENT #{i + 1} ({nb_debits}D/{nb_credits}C)"
                )
                for mnt in parts_debit:
                    cpt_d = random.choice(comptes_banque)
                    mouvements_piece.append((cpt_d, mnt, 0.0))
                for mnt in parts_credit:
                    cpt_c = (
                        random.choice(comptes_clients) if comptes_clients else "41100"
                    )
                    mouvements_piece.append((cpt_c, 0.0, mnt))

            cursor.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (?, ?, ?, ?);",
                (ex_actif, prochain_num, date_op, libelle),
            )
            id_op = cursor.lastrowid
            prochain_num += 1

            for cpt, db, cr in mouvements_piece:
                cursor.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                    (id_op, cpt, db, cr),
                )
                lignes_creees_total += 1

        conn.commit()
        return (
            True,
            f"Succès : {ops_a_creer} écritures métiers simulées ({lignes_creees_total} lignes injectées).",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors du traitement : {str(e)}"
    finally:
        conn.close()


def annuler_cloture_exercice_contexte():
    """[DEBUG] Annule la clôture de l'exercice actif, supprime l'écriture de résultat et les à-nouveaux sur N+1."""
    ex_actif = session.obtenir_exercice_actif()
    if not exercice_est_cloture(ex_actif):
        return False, f"L'exercice {ex_actif} n'est pas clôturé."

    if exercice_est_cloture(ex_actif + 1):
        return (
            False,
            f"REFUS : L'exercice suivant ({ex_actif + 1}) est déjà clôturé. Déverrouillez-le d'abord.",
        )

    conn = get_connection()
    cursor = conn.cursor()

    try:
        libelle_res = f"Détermination du résultat de l'exercice {ex_actif}"
        cursor.execute(
            "SELECT id_op FROM operations WHERE annee = ? AND libelle = ?;",
            (ex_actif, libelle_res),
        )
        ids_res = [r["id_op"] for r in cursor.fetchall()]
        for id_op in ids_res:
            cursor.execute("DELETE FROM mouvements WHERE id_op = ?;", (id_op,))
            cursor.execute("DELETE FROM operations WHERE id_op = ?;", (id_op,))

        libelle_an = f"Report à nouveau exercice {ex_actif}"
        cursor.execute(
            "SELECT id_op FROM operations WHERE annee = ? AND libelle = ?;",
            (ex_actif + 1, libelle_an),
        )
        ids_an = [r["id_op"] for r in cursor.fetchall()]
        for id_op in ids_an:
            cursor.execute("DELETE FROM mouvements WHERE id_op = ?;", (id_op,))
            cursor.execute("DELETE FROM operations WHERE id_op = ?;", (id_op,))

        cursor.execute("DELETE FROM archives_cloture WHERE annee = ?;", (ex_actif,))
        cursor.execute(
            "DELETE FROM reports_budget WHERE annee_origine = ?;", (ex_actif,)
        )
        cursor.execute(
            "UPDATE exercices SET est_cloture = 0 WHERE annee = ?;", (ex_actif,)
        )

        conn.commit()
        return (
            True,
            f"[DEBUG] Clôture de {ex_actif} annulée (résultat et à-nouveaux sur {ex_actif + 1} supprimés).",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de l'annulation de clôture : {str(e)}"
    finally:
        conn.close()


# ======================================================================
# SECTION DEBUG : MODULE BANQUE & RAPPROCHEMENT
# ======================================================================


def _cle_tri_date_fr(date_str: str) -> str:
    """Convertit JJ/MM/AAAA en AAAAMMJJ pour un tri chronologique exact."""
    if not date_str or len(date_str) < 10:
        return ""
    return f"{date_str[6:10]}{date_str[3:5]}{date_str[0:2]}"


def etat_tables_banque() -> dict[str, int]:
    """Retourne le nombre de lignes présent dans chaque table liée à la banque."""
    bdd_bank.initialiser_tables_banque()
    conn = get_connection()
    cur = conn.cursor()
    tables = [
        "comptes_bancaires",
        "comptes_bancaires_liaisons",
        "releves_imports",
        "releves_lignes",
        "rapprochements_banque",
        "controles_bancaires",
        "mouvements_gestion",
        "mouvements_moyens_paiement",
    ]
    stats = {}
    try:
        for t in tables:
            cur.execute(f"SELECT COUNT(*) AS nb FROM {t};")
            stats[t] = int(cur.fetchone()["nb"])
        cur.execute("SELECT COUNT(*) AS nb FROM mouvements WHERE est_rapproche = 1;")
        stats["mouvements_rapproches"] = int(cur.fetchone()["nb"])
        cur.execute("SELECT COUNT(*) AS nb FROM releves_lignes WHERE est_ecarte = 1;")
        stats["lignes_releve_ecartees"] = int(cur.fetchone()["nb"])
    finally:
        conn.close()
    return stats


def comparer_perimetre_ofx_compta(annee: int | None = None) -> dict:
    """Compare les plages de dates chronologiques et volumes entre l'OFX importé et la comptabilité."""
    bdd_bank.initialiser_tables_banque()
    annee_cible = int(annee) if annee is not None else session.obtenir_exercice_actif()

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT date_operation, est_ecarte
            FROM releves_lignes
            WHERE annee = ?;
            """,
            (annee_cible,),
        )
        lignes_ofx = cur.fetchall()
        dates_ofx_actives = [
            r["date_operation"] for r in lignes_ofx if int(r["est_ecarte"] or 0) == 0
        ]
        nb_ecartes = sum(1 for r in lignes_ofx if int(r["est_ecarte"] or 0) == 1)

        if dates_ofx_actives:
            dates_ofx_triees = sorted(dates_ofx_actives, key=_cle_tri_date_fr)
            ofx_debut, ofx_fin = dates_ofx_triees[0], dates_ofx_triees[-1]
        else:
            ofx_debut, ofx_fin = None, None

        cur.execute(
            """
            SELECT o.date_op
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            JOIN comptes_bancaires_liaisons l ON l.id_compte = m.id_compte
            WHERE o.annee = ?;
            """,
            (annee_cible,),
        )
        dates_compta = [r["date_op"] for r in cur.fetchall()]
        if dates_compta:
            dates_compta_triees = sorted(dates_compta, key=_cle_tri_date_fr)
            compta_debut, compta_fin = dates_compta_triees[0], dates_compta_triees[-1]
        else:
            compta_debut, compta_fin = None, None

        return {
            "annee": annee_cible,
            "ofx_nb": len(dates_ofx_actives),
            "ofx_ecartes": nb_ecartes,
            "ofx_debut": ofx_debut,
            "ofx_fin": ofx_fin,
            "compta_nb": len(dates_compta),
            "compta_debut": compta_debut,
            "compta_fin": compta_fin,
        }
    finally:
        conn.close()


def diagnostiquer_reste_releve(limite_lignes: int = 15) -> dict:
    """Retourne la répartition par année et les principales lignes OFX actives non rapprochées."""
    bdd_bank.initialiser_tables_banque()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT COUNT(*) AS nb FROM releves_lignes WHERE est_ecarte = 1;")
        nb_ecartes = int(cur.fetchone()["nb"])

        cur.execute(
            """
            SELECT annee,
                   COUNT(*) AS nb_lignes,
                   ROUND(SUM(montant), 2) AS total_net,
                   ROUND(SUM(CASE WHEN montant > 0 THEN montant ELSE 0 END), 2) AS total_credits,
                   ROUND(SUM(CASE WHEN montant < 0 THEN montant ELSE 0 END), 2) AS total_debits
            FROM releves_lignes
            WHERE est_rapproche = 0 AND est_ecarte = 0
            GROUP BY annee
            ORDER BY annee;
            """
        )
        par_annee = [
            {
                "annee": int(r["annee"]),
                "nb_lignes": int(r["nb_lignes"]),
                "total_credits": float(r["total_credits"] or 0.0),
                "total_debits": float(r["total_debits"] or 0.0),
                "total_net": float(r["total_net"] or 0.0),
            }
            for r in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT annee, date_operation, montant, libelle
            FROM releves_lignes
            WHERE est_rapproche = 0 AND est_ecarte = 0
            ORDER BY ABS(montant) DESC
            LIMIT ?;
            """,
            (limite_lignes,),
        )
        top_lignes = [
            {
                "annee": int(r["annee"]),
                "date_operation": r["date_operation"],
                "montant": float(r["montant"]),
                "libelle": (r["libelle"] or "").replace("\n", " ").replace("\r", "").strip(),
            }
            for r in cur.fetchall()
        ]

        return {
            "nb_ecartes": nb_ecartes,
            "par_annee": par_annee,
            "top_lignes": top_lignes,
        }
    finally:
        conn.close()


def vider_rapprochements_bancaires(supprimer_releves: bool = True) -> tuple[bool, str]:
    """Vide les tables de rapprochement bancaire et réinitialise les mouvements.
    - supprimer_releves=True  : supprime aussi les relevés OFX importés (releves_lignes,
                                releves_imports, controles_bancaires) et remet les séquenceurs
                                AUTOINCREMENT à zéro (ID repart à 1).
    - supprimer_releves=False : conserve les lignes OFX mais annule tous les rapprochements.
    """
    bdd_bank.initialiser_tables_banque()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM rapprochements_banque;")
        cur.execute("DELETE FROM mouvements_gestion;")
        cur.execute("UPDATE mouvements SET est_rapproche = 0;")

        if supprimer_releves:
            cur.execute("DELETE FROM controles_bancaires;")
            cur.execute("DELETE FROM releves_lignes;")
            cur.execute("DELETE FROM releves_imports;")
            for table in (
                "releves_imports",
                "releves_lignes",
                "rapprochements_banque",
                "controles_bancaires",
            ):
                cur.execute(
                    "DELETE FROM sqlite_sequence WHERE name = ?;",
                    (table,),
                )
        else:
            cur.execute(
                """
                UPDATE releves_lignes
                SET est_rapproche = 0,
                    code_rapprochement = NULL;
                """
            )

        conn.commit()
        mode = (
            "relevés OFX, contrôles et rapprochements vidés, IDs remis à 1"
            if supprimer_releves
            else "rapprochements annulés (relevés OFX conservés)"
        )
        return True, f"Succès : Réinitialisation effectuée ({mode})."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors du nettoyage : {exc}"
    finally:
        conn.close()


def vider_moyens_paiement() -> tuple[bool, str]:
    """Vide uniquement la table mouvements_moyens_paiement."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM mouvements_moyens_paiement;")
        conn.commit()
        return True, "Succès : Table mouvements_moyens_paiement entièrement vidée."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur : {exc}"
    finally:
        conn.close()


def purger_tous_les_abonnements() -> tuple[bool, str]:
    """Purge tous les abonnements et échéanciers (avec remise à 1 des IDs auto-incrémentés)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("BEGIN IMMEDIATE;")
        cur.execute("SELECT COUNT(*) AS nb FROM abonnements;")
        nb_abos = int(cur.fetchone()["nb"])
        cur.execute("SELECT COUNT(*) AS nb FROM abonnements_echeances;")
        nb_ech = int(cur.fetchone()["nb"])

        cur.execute("DELETE FROM abonnements_echeances;")
        cur.execute("DELETE FROM abonnements;")
        cur.execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('abonnements', 'abonnements_echeances', 'abonnements_lignes', 'abonnements_echeances_lignes');"
        )
        conn.commit()
        return (
            True,
            f"Succès : {nb_abos} abonnement(s) et {nb_ech} échéance(s) purgés (IDs réinitialisés).",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la purge des abonnements : {exc}"
    finally:
        conn.close()


def reinitialiser_echeances_abonnements_exercice(
    annee: int | None = None, supprimer_ecritures_liees: bool = True
) -> tuple[bool, str]:
    """Repasse toutes les échéances de l'exercice en A_VENIR (et supprime les pièces liées si demandé)."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("BEGIN IMMEDIATE;")
        cur.execute(
            """
            SELECT DISTINCT id_op FROM abonnements_echeances
            WHERE annee = ? AND id_op IS NOT NULL;
            """,
            (ex_cible,),
        )
        ids_ops = [int(r["id_op"]) for r in cur.fetchall()]

        cur.execute(
            """
            UPDATE abonnements_echeances
            SET statut = 'A_VENIR', id_op = NULL
            WHERE annee = ?;
            """,
            (ex_cible,),
        )
        nb_reset = cur.rowcount

        nb_ops_suppr = 0
        if supprimer_ecritures_liees and ids_ops:
            placeholders = ",".join("?" for _ in ids_ops)
            # Nettoyage éventuel des rapprochements bancaires liés à ces mouvements
            cur.execute(
                f"""
                SELECT id_mouvement FROM mouvements WHERE id_op IN ({placeholders});
                """,
                ids_ops,
            )
            ids_mvts = [int(r["id_mouvement"]) for r in cur.fetchall()]
            if ids_mvts:
                ph_m = ",".join("?" for _ in ids_mvts)
                cur.execute(
                    f"""
                    SELECT DISTINCT code_rapprochement
                    FROM rapprochements_banque
                    WHERE id_mouvement IN ({ph_m});
                    """,
                    ids_mvts,
                )
                codes_lots = [r["code_rapprochement"] for r in cur.fetchall() if r["code_rapprochement"]]
                if codes_lots:
                    ph_c = ",".join("?" for _ in codes_lots)
                    cur.execute(
                        f"""
                        UPDATE releves_lignes
                        SET est_rapproche = 0, code_rapprochement = NULL
                        WHERE code_rapprochement IN ({ph_c});
                        """,
                        codes_lots,
                    )
                    cur.execute(
                        f"DELETE FROM rapprochements_banque WHERE code_rapprochement IN ({ph_c});",
                        codes_lots,
                    )
            cur.execute(
                f"DELETE FROM mouvements WHERE id_op IN ({placeholders});", ids_ops
            )
            cur.execute(
                f"DELETE FROM operations WHERE id_op IN ({placeholders});", ids_ops
            )
            nb_ops_suppr = cur.rowcount

        conn.commit()
        return (
            True,
            f"Succès ({ex_cible}) : {nb_reset} échéance(s) remise(s) en A_VENIR, {nb_ops_suppr} écriture(s) liée(s) supprimée(s).",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la réinitialisation : {exc}"
    finally:
        conn.close()


def reinitialiser_base_pour_tests() -> tuple[bool, str]:
    """[DEBUG] Réinitialise toute la base pour les tests en conservant uniquement
    le plan de comptes, les exercices (déverrouillés) et les comptes bancaires IBAN saisis.

    Orchestre les fonctions de purge unitaires existantes dans l'ordre sûr des clés étrangères.
    """
    ex_initial = session.obtenir_exercice_actif()
    erreurs: list[str] = []

    try:
        # 1. Purge complète du module Banque (OFX, contrôles, rapprochements, gestion)
        #    -> Conserve comptes_bancaires et comptes_bancaires_liaisons.
        ok, msg = vider_rapprochements_bancaires(supprimer_releves=True)
        if not ok:
            erreurs.append(msg)

        # 2. Purge des moyens de paiement
        ok, msg = vider_moyens_paiement()
        if not ok:
            erreurs.append(msg)

        # 3. Purge de tous les abonnements et échéanciers
        ok, msg = purger_tous_les_abonnements()
        if not ok:
            erreurs.append(msg)

        # 4. Déverrouillage des clôtures (du plus récent au plus ancien) et purge du journal
        #    sur l'ensemble des exercices présents
        conn = get_connection()
        try:
            annees = [
                int(r["annee"])
                for r in conn.execute(
                    "SELECT annee FROM exercices ORDER BY annee DESC;"
                ).fetchall()
            ]
        finally:
            conn.close()

        for an in annees:
            session.definir_exercice_actif(an)
            if exercice_est_cloture(an):
                ok_cl, msg_cl = annuler_cloture_exercice_contexte()
                if not ok_cl:
                    erreurs.append(f"Exercice {an} : {msg_cl}")
            ok_j, msg_j = supprimer_toutes_les_ecritures_contexte()
            if not ok_j:
                erreurs.append(f"Exercice {an} : {msg_j}")

        # 5. Nettoyage résiduel des tables annexes (tiers, lettrages, archives, reports budget)
        conn = get_connection()
        cur = conn.cursor()
        try:
            for table in (
                "debug_defi_anomalies",
                "controles_acquittements",
                "journal_audit",
                "amortissements_plan",
                "immobilisations",
                "lettrages_partiels",
                "mouvements_partenaires",
                "mouvements_tiers",
                "tiers",
                "archives_cloture",
                "reports_budget",
                "budget_ajustements",
                "budget_transferts",
                "budget_lignes",
            ):
                cur.execute(f"DELETE FROM {table};")
            cur.execute("DELETE FROM repertoire_tiers WHERE est_divers = 0;")
            cur.execute(
                """
                DELETE FROM sqlite_sequence
                WHERE name IN (
                    'operations', 'mouvements', 'lettrages_partiels',
                    'archives_cloture', 'reports_budget', 'budget_lignes',
                    'budget_ajustements', 'budget_transferts', 'immobilisations', 'amortissements_plan'
                );
                """
            )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            erreurs.append(f"Nettoyage annexe : {exc}")
        finally:
            conn.close()

        if erreurs:
            return False, "Réinitialisation partielle : " + " | ".join(erreurs)

        return (
            True,
            f"Succès : Base réinitialisée ({len(annees)} exercice(s) vidé(s), budget inclus). "
            "Plan de comptes et comptes bancaires IBAN conservés.",
        )
    finally:
        session.definir_exercice_actif(ex_initial)


# ======================================================================
# SECTION DEBUG : BUDGET PRÉVISIONNEL & ANALYSE FINANCIÈRE (XML)
# ======================================================================


def purger_budget_exercice(annee: int | None = None) -> tuple[bool, str]:
    """[DEBUG] Purge le budget prévisionnel (modèle type + 12 mois) de l'exercice ciblé (ou actif)."""
    ex_cible = int(annee) if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT COUNT(*) AS nb FROM budget_lignes WHERE annee = ?;",
            (ex_cible,),
        )
        nb = int(cur.fetchone()["nb"])
        cur.execute("DELETE FROM budget_ajustements WHERE annee = ?;", (ex_cible,))
        cur.execute("DELETE FROM budget_transferts WHERE annee = ?;", (ex_cible,))
        cur.execute("DELETE FROM budget_lignes WHERE annee = ?;", (ex_cible,))
        cur.execute("SELECT COUNT(*) AS restant FROM budget_lignes;")
        if int(cur.fetchone()["restant"]) == 0:
            cur.execute("DELETE FROM sqlite_sequence WHERE name = 'budget_lignes';")
        cur.execute("SELECT COUNT(*) AS restant_a FROM budget_ajustements;")
        if int(cur.fetchone()["restant_a"]) == 0:
            cur.execute("DELETE FROM sqlite_sequence WHERE name = 'budget_ajustements';")
        cur.execute("SELECT COUNT(*) AS restant_t FROM budget_transferts;")
        if int(cur.fetchone()["restant_t"]) == 0:
            cur.execute("DELETE FROM sqlite_sequence WHERE name = 'budget_transferts';")
        conn.commit()
        return (
            True,
            f"Succès : Budget de l'exercice {ex_cible} purgé ({nb} ligne(s) supprimée(s)).",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la purge du budget : {exc}"
    finally:
        conn.close()


def generer_budget_test_exercice(annee: int | None = None) -> tuple[bool, str]:
    """[DEBUG] Génère un budget mensuel type réaliste sur l'exercice actif et le duplique sur 12 mois."""
    from modules.analyse.budget_data import (
        definir_montant_budget,
        dupliquer_modele_sur_exercice,
        lister_comptes_eligibles_rubrique,
        obtenir_rubriques_budgetables,
    )

    ex_cible = int(annee) if annee is not None else session.obtenir_exercice_actif()
    rubriques = {r["id"]: r for r in obtenir_rubriques_budgetables()}

    def _premier_compte(id_rub: str) -> str | None:
        rub = rubriques.get(id_rub)
        if not rub:
            return None
        cpts = lister_comptes_eligibles_rubrique(ex_cible, rub)
        return cpts[0]["id_compte"] if cpts else None

    cpt_prod = _premier_compte("produits_encaissables")
    cpt_chg = _premier_compte("charges_decaissables")
    cpt_emp = _premier_compte("remb_emprunts")
    cpt_ep = _premier_compte("achats_immo_fin")

    if not cpt_prod or not cpt_chg:
        return (
            False,
            f"Impossible de générer un budget de test : plan de comptes {ex_cible} incomplet (classes 6/7).",
        )

    purger_budget_exercice(ex_cible)

    # Modèle mensuel type équilibré (3000 € produits = 1800 € charges + 700 € emprunt + 500 € épargne)
    definir_montant_budget(ex_cible, 0, "produits_encaissables", cpt_prod, 3000.0)
    if cpt_emp and cpt_ep:
        definir_montant_budget(ex_cible, 0, "charges_decaissables", cpt_chg, 1800.0)
        definir_montant_budget(ex_cible, 0, "remb_emprunts", cpt_emp, 700.0)
        definir_montant_budget(ex_cible, 0, "achats_immo_fin", cpt_ep, 500.0)
    else:
        definir_montant_budget(ex_cible, 0, "charges_decaissables", cpt_chg, 2500.0)

    ok_dup, msg_dup = dupliquer_modele_sur_exercice(ex_cible, ecraser=True)
    if not ok_dup:
        return False, msg_dup

    # Variante estivale (août en déficit pour illustrer les indicateurs visuels)
    definir_montant_budget(ex_cible, 8, "charges_decaissables", cpt_chg, 2600.0)

    return (
        True,
        f"Succès : Budget de test généré sur {ex_cible} (modèle type + 12 mois, août ajusté).",
    )


def verifier_configs_xml_analyse() -> list[dict]:
    """[DEBUG] Valide les 3 fichiers XML d'Analyse Financière et retourne leur diagnostic."""
    import os
    from modules.analyse.bilan_data import CONFIG_BILAN_PATH
    from modules.analyse.compte_resultat_data import CONFIG_COMPTE_RESULTAT_PATH
    from modules.analyse.financement_data import CONFIG_FINANCEMENT_PATH
    from modules.analyse.moteur_etats import charger_config_etat_xml

    cibles = [
        (
            "Menu 3.1 Financement & 3.4 Budget",
            CONFIG_FINANCEMENT_PATH,
        ),
        (
            "Menu 3.2 Compte de résultat",
            CONFIG_COMPTE_RESULTAT_PATH,
        ),
        (
            "Menu 3.3 Bilan comptable",
            CONFIG_BILAN_PATH,
        ),
    ]
    resultats = []
    for usage, chemin in cibles:
        nom = os.path.basename(chemin)
        try:
            cfg = charger_config_etat_xml(chemin)
            nb_rub = sum(1 for e in cfg["elements"] if e["type"] == "rubrique")
            nb_tot = sum(1 for e in cfg["elements"] if e["type"] == "total")
            resultats.append(
                {
                    "fichier": nom,
                    "usage": usage,
                    "ok": True,
                    "detail": f"OK ({nb_rub} rubriques, {nb_tot} totaux)",
                }
            )
        except Exception as exc:
            resultats.append(
                {
                    "fichier": nom,
                    "usage": usage,
                    "ok": False,
                    "detail": f"ERREUR : {exc}",
                }
            )
    return resultats


CONFIG_COMPTES_BANCAIRES_DEBUG = None


def _chemin_comptes_bancaires_debug() -> str:
    """Retourne le chemin par défaut du fichier JSON des comptes bancaires de référence."""
    import os

    if CONFIG_COMPTES_BANCAIRES_DEBUG:
        return CONFIG_COMPTES_BANCAIRES_DEBUG
    return os.path.join(bdd.CONFIG_DIR, "comptes_bancaires_debug.json")


def reinitialiser_usine_complete() -> tuple[bool, str]:
    """[DEBUG] Sauvegarde obligatoire de secours puis effacement complet de la BDD et du hash SHA-256."""
    import os
    from datetime import datetime
    import core.bdd_security as bdd_security
    import core.cloud_backup as cloud_backup

    chemin_db = bdd.DB_NAME
    nom_secours = None
    info_cloud = ""

    try:
        # 1. Sauvegarde de secours obligatoire avant toute suppression
        if os.path.exists(chemin_db):
            import core.parametres as parametres

            dossier_sav = parametres.obtenir_dossier_savbdd()
            os.makedirs(dossier_sav, exist_ok=True)
            horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
            nom_secours = f"{horodatage}_SAV_SECOURS_AVANT_RESET_USINE.db"
            chemin_secours = os.path.join(dossier_sav, nom_secours)
            bdd_security._copier_bdd_coherente(chemin_db, chemin_secours)
            if not os.path.exists(chemin_secours):
                return (
                    False,
                    "Échec de la sauvegarde de secours : remise à zéro annulée par sécurité.",
                )

            # 1b. Envoi cloud automatique (non bloquant) si la sauvegarde cloud est active
            cfg_cloud = cloud_backup.charger_config_cloud()
            if cfg_cloud.get("actif"):
                ok_cloud, msg_cloud = cloud_backup.executer_sauvegarde_cloud(
                    config=cfg_cloud,
                    dernier_fichier_local=chemin_secours,
                    enregistrer_historique=True,
                )
                info_cloud = (
                    f" | Cloud OK"
                    if ok_cloud
                    else f" | Cloud non bloquant : {msg_cloud}"
                )

        # 2. Suppression de la base SQLite et de ses fichiers journaux éventuels
        for suffixe in ("", "-wal", "-shm", "-journal"):
            cible = f"{chemin_db}{suffixe}"
            if os.path.exists(cible):
                os.remove(cible)

        # 3. Suppression du hash de contrôle pour permettre un premier lancement propre
        if os.path.exists(bdd_security.HASH_FILE):
            os.remove(bdd_security.HASH_FILE)

        if nom_secours:
            return (
                True,
                f"Remise à zéro usine effectuée. Sauvegarde : data/SAVBDD/{nom_secours}{info_cloud}",
            )
        return True, "Remise à zéro usine effectuée (base déjà absente)."
    except Exception as e:
        return False, f"Erreur lors du reset usine : {e}"


def injecter_comptes_bancaires_debug(
    chemin_json: str | None = None,
) -> tuple[bool, str]:
    """[DEBUG] Injecte le(s) compte(s) bancaire(s) de référence et leurs liaisons depuis config/."""
    import json
    import os

    fichier = chemin_json or _chemin_comptes_bancaires_debug()
    if not os.path.exists(fichier):
        return False, f"Fichier introuvable : {fichier}"

    try:
        with open(fichier, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception as e:
        return False, f"Erreur lecture JSON ({os.path.basename(fichier)}) : {e}"

    comptes = payload.get("comptes_bancaires") or []
    if not comptes:
        return False, "Aucun compte bancaire défini dans le fichier de référence."

    ex_actif = session.obtenir_exercice_actif()
    conn = bdd.get_connection()
    cursor = conn.cursor()
    nb_crees = 0
    nb_existants = 0
    nb_liaisons = 0
    liaisons_absentes = []

    try:
        for cpt in comptes:
            iban = str(cpt.get("iban", "")).replace(" ", "").upper().strip()
            if not iban:
                continue

            row = cursor.execute(
                "SELECT id_compte_banque FROM comptes_bancaires WHERE iban = ?;",
                (iban,),
            ).fetchone()

            if row is not None:
                id_cb = row["id_compte_banque"]
                nb_existants += 1
            else:
                cursor.execute(
                    """
                    INSERT INTO comptes_bancaires (
                        nom_banque, libelle, iban, bic,
                        code_banque_ofx, numero_compte_ofx, solde_initial, actif
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        str(cpt.get("nom_banque", "")).strip(),
                        str(cpt.get("libelle", "")).strip(),
                        iban,
                        str(cpt.get("bic", "")).strip(),
                        str(cpt.get("code_banque_ofx", "")).strip(),
                        str(cpt.get("numero_compte_ofx", "")).strip(),
                        float(cpt.get("solde_initial", 0.0) or 0.0),
                        1 if cpt.get("actif", 1) else 0,
                    ),
                )
                id_cb = cursor.lastrowid
                nb_crees += 1

            for id_compte in cpt.get("liaisons") or []:
                id_c = str(id_compte).strip()
                if len(id_c) != 5 or not id_c.isdigit():
                    continue
                existe_plan = cursor.execute(
                    "SELECT 1 FROM plan_de_comptes WHERE id_compte = ? AND annee = ? LIMIT 1;",
                    (id_c, ex_actif),
                ).fetchone()
                if not existe_plan:
                    liaisons_absentes.append(id_c)
                    continue
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO comptes_bancaires_liaisons (id_compte_banque, id_compte)
                    VALUES (?, ?);
                    """,
                    (id_cb, id_c),
                )
                if cursor.rowcount > 0:
                    nb_liaisons += 1

        conn.commit()
    except Exception as e:
        conn.rollback()
        return False, f"Erreur injection compte bancaire : {e}"
    finally:
        conn.close()

    resume = (
        f"Comptes bancaires : {nb_crees} créé(s), {nb_existants} déjà présent(s), "
        f"{nb_liaisons} liaison(s) ajoutée(s)."
    )
    if liaisons_absentes:
        resume += f" Compte(s) absent(s) du plan {ex_actif} : {', '.join(liaisons_absentes)}."
    return True, resume


def compter_operations_apres_date(annee: int, dt_ref) -> int:
    """Retourne le nombre d'écritures courantes enregistrées dans l'exercice après dt_ref."""
    from datetime import datetime as _dt

    conn = get_connection()
    cursor = conn.cursor()
    try:
        rows = cursor.execute(
            """
            SELECT date_op
            FROM operations
            WHERE annee = ? AND COALESCE(type_op, 'COURANTE') = 'COURANTE';
            """,
            (int(annee),),
        ).fetchall()
    finally:
        conn.close()

    nb = 0
    for row in rows:
        try:
            dt_op = _dt.strptime(str(row["date_op"] or "").strip(), "%d/%m/%Y").date()
            if dt_op > dt_ref:
                nb += 1
        except ValueError:
            continue
    return nb
