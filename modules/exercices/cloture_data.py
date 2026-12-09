import csv
import os
from datetime import datetime

import core.bdd as bdd
from modules.comptabilite.journal_data import obtenir_prochain_num_piece
from utils.montants import (
    CENTIME,
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    sont_equilibres,
)


def verifier_prerequis_cloture(annee: int, conn=None) -> tuple[bool, list[str]]:
    """Vérifie tous les garde-fous comptables avant d'autoriser la clôture de l'exercice."""
    erreurs = []
    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("SELECT est_cloture FROM exercices WHERE annee = ?;", (annee,))
        row_n = cursor.fetchone()
        if not row_n:
            return False, [f"L'exercice {annee} n'existe pas en base de données."]
        if row_n["est_cloture"] == 1:
            return False, [f"L'exercice {annee} est déjà clôturé."]

        cursor.execute(
            "SELECT est_cloture FROM exercices WHERE annee = ?;", (annee - 1,)
        )
        row_prev = cursor.fetchone()
        if row_prev and row_prev["est_cloture"] == 0:
            erreurs.append(
                f"L'exercice précédent ({annee - 1}) n'est pas encore clôturé."
            )

        cursor.execute(
            "SELECT est_cloture FROM exercices WHERE annee = ?;", (annee + 1,)
        )
        row_next = cursor.fetchone()
        if not row_next:
            erreurs.append(
                f"L'exercice suivant ({annee + 1}) n'est pas initialisé (utilisez le clonage d'exercice)."
            )
        else:
            cursor.execute(
                "SELECT COUNT(*) AS nb FROM plan_de_comptes WHERE annee = ?;",
                (annee + 1,),
            )
            if cursor.fetchone()["nb"] == 0:
                erreurs.append(
                    f"Le plan de comptes de l'exercice {annee + 1} est vide."
                )

        cursor.execute(
            """
            SELECT
                ROUND(COALESCE(SUM(m.debit), 0.0), 2) AS tot_d,
                ROUND(COALESCE(SUM(m.credit), 0.0), 2) AS tot_c
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ?;
            """,
            (annee,),
        )
        totaux = cursor.fetchone()
        if not sont_equilibres(totaux["tot_d"], totaux["tot_c"]):
            erreurs.append(
                f"Journal déséquilibré sur {annee} : Débit={arrondir_montant(totaux['tot_d']):.2f} != Crédit={arrondir_montant(totaux['tot_c']):.2f}."
            )

        cursor.execute(
            """
            SELECT COUNT(*) AS nb FROM operations o
            WHERE o.annee = ? AND NOT EXISTS (SELECT 1 FROM mouvements m WHERE m.id_op = o.id_op);
            """,
            (annee,),
        )
        nb_orphelines = cursor.fetchone()["nb"]
        if nb_orphelines > 0:
            erreurs.append(
                f"{nb_orphelines} opération(s) vide(s) sans ligne de mouvement sur {annee}."
            )

        cursor.execute(
            """
            SELECT TRIM(m.id_compte) AS cpt, ROUND(SUM(m.debit - m.credit), 2) AS solde
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ? AND TRIM(m.id_compte) LIKE '471%'
            GROUP BY TRIM(m.id_compte)
            HAVING ABS(ROUND(SUM(m.debit - m.credit), 2)) >= 0.01;
            """,
            (annee,),
        )
        for r_att in cursor.fetchall():
            erreurs.append(
                f"Compte d'attente {r_att['cpt']} non soldé (solde : {r_att['solde']:+.2f})."
            )

        cursor.execute(
            """
            SELECT TRIM(m.id_compte) AS cpt, ROUND(SUM(m.debit - m.credit), 2) AS solde
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ? AND TRIM(m.id_compte) IN ('12000', '12900')
            GROUP BY TRIM(m.id_compte)
            HAVING ABS(ROUND(SUM(m.debit - m.credit), 2)) >= 0.01;
            """,
            (annee,),
        )
        for r_res in cursor.fetchall():
            erreurs.append(
                f"Compte de résultat {r_res['cpt']} non soldé (solde : {r_res['solde']:+.2f}). Affectez-le avant clôture."
            )

        for an_check in (annee, annee + 1):
            cursor.execute(
                "SELECT id_compte FROM plan_de_comptes WHERE annee = ? AND id_compte IN ('12000', '12900');",
                (an_check,),
            )
            presents = {r["id_compte"] for r in cursor.fetchall()}
            for cpt_res in ("12000", "12900"):
                if cpt_res not in presents:
                    erreurs.append(
                        f"Compte de résultat '{cpt_res}' manquant dans le plan de {an_check}."
                    )

        if row_next:
            cursor.execute(
                """
                SELECT DISTINCT TRIM(m.id_compte) AS cpt
                FROM mouvements m
                INNER JOIN operations o ON m.id_op = o.id_op
                WHERE o.annee = ? AND substr(TRIM(m.id_compte), 1, 1) IN ('1', '2', '3', '4', '5')
                GROUP BY TRIM(m.id_compte)
                HAVING ABS(ROUND(SUM(m.debit - m.credit), 2)) >= 0.01;
                """,
                (annee,),
            )
            cpts_bilan = {r["cpt"] for r in cursor.fetchall()}
            cursor.execute(
                "SELECT TRIM(id_compte) AS cpt FROM plan_de_comptes WHERE annee = ? AND est_racine = 0;",
                (annee + 1,),
            )
            cpts_n1 = {r["cpt"] for r in cursor.fetchall()}
            manquants_n1 = sorted(cpts_bilan - cpts_n1)
            if manquants_n1:
                erreurs.append(
                    f"Comptes de bilan absents du plan {annee + 1} : {', '.join(manquants_n1)}."
                )

        # Contrôle des rapprochements bancaires (Option B : bloquant sauf concordance conforme)
        cursor.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name = 'comptes_bancaires';
            """
        )
        if cursor.fetchone():
            cursor.execute(
                """
                SELECT id_compte_banque, nom_banque, libelle
                FROM comptes_bancaires
                WHERE actif = 1 AND COALESCE(type_compte, 'BANQUE') != 'CAISSE'
                ORDER BY id_compte_banque ASC;
                """
            )
            comptes_bnq = cursor.fetchall()
            for cb in comptes_bnq:
                id_cb = cb["id_compte_banque"]
                cursor.execute(
                    "SELECT TRIM(id_compte) AS cpt FROM comptes_bancaires_liaisons WHERE id_compte_banque = ?;",
                    (id_cb,),
                )
                cpts_lies = [r["cpt"] for r in cursor.fetchall()]
                if not cpts_lies:
                    continue

                placeholders = ",".join("?" for _ in cpts_lies)
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS nb
                    FROM mouvements m
                    INNER JOIN operations o ON m.id_op = o.id_op
                    WHERE o.annee = ?
                      AND COALESCE(o.type_op, 'COURANTE') != 'CLOTURE'
                      AND COALESCE(m.est_rapproche, 0) = 0
                      AND TRIM(m.id_compte) IN ({placeholders});
                    """,
                    (annee, *cpts_lies),
                )
                nb_mvt_nr = int(cursor.fetchone()["nb"] or 0)

                cursor.execute(
                    """
                    SELECT COUNT(*) AS nb
                    FROM releves_lignes
                    WHERE id_compte_banque = ?
                      AND annee = ?
                      AND COALESCE(est_rapproche, 0) = 0
                      AND COALESCE(est_ecarte, 0) = 0;
                    """,
                    (id_cb, annee),
                )
                nb_ofx_nr = int(cursor.fetchone()["nb"] or 0)

                if nb_mvt_nr > 0 or nb_ofx_nr > 0:
                    cursor.execute(
                        """
                        SELECT est_conforme, ecart
                        FROM controles_bancaires
                        WHERE id_compte_banque = ? AND annee = ?
                        ORDER BY id_controle DESC LIMIT 1;
                        """,
                        (id_cb, annee),
                    )
                    dernier_ctrl = cursor.fetchone()
                    est_couvert = bool(
                        dernier_ctrl
                        and dernier_ctrl["est_conforme"] == 1
                        and abs(float(dernier_ctrl["ecart"])) < 0.01
                    )
                    if not est_couvert:
                        erreurs.append(
                            f"Rapprochement bancaire incomplet sur '{cb['nom_banque']} - {cb['libelle']}' "
                            f"({nb_mvt_nr} écriture(s) et {nb_ofx_nr} ligne(s) OFX non rapprochée(s)) "
                            f"sans contrôle de concordance conforme sur {annee}."
                        )

    finally:
        if fermer_conn:
            conn.close()

    return (len(erreurs) == 0), erreurs


def simuler_cloture_exercice(annee: int, conn=None) -> dict:
    """Calcule la balance avant résultat, le résultat net (cl. 6/7), les à-nouveaux et les reliquats budgétaires."""
    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            SELECT
                TRIM(p.id_compte) AS id_compte,
                p.libelle,
                p.classe_pcg,
                p.sens_naturel,
                ROUND(COALESCE(SUM(m_annee.debit), 0.0), 2) AS tot_debit,
                ROUND(COALESCE(SUM(m_annee.credit), 0.0), 2) AS tot_credit
            FROM plan_de_comptes p
            LEFT JOIN (
                SELECT m.id_compte, m.debit, m.credit
                FROM mouvements m
                INNER JOIN operations o ON m.id_op = o.id_op
                WHERE o.annee = ?
            ) AS m_annee ON TRIM(p.id_compte) = TRIM(m_annee.id_compte)
            WHERE p.annee = ? AND p.est_racine = 0
            GROUP BY TRIM(p.id_compte), p.libelle, p.classe_pcg, p.sens_naturel
            HAVING ABS(tot_debit) >= 0.005 OR ABS(tot_credit) >= 0.005
            ORDER BY id_compte ASC;
            """,
            (annee, annee),
        )
        rows = cursor.fetchall()
    finally:
        if fermer_conn:
            conn.close()

    balance_avant_resultat = []
    lignes_solde_gestion = []
    lignes_a_nouveaux = []
    reliquats_budget = []

    total_charges = ZERO_DECIMAL
    total_produits = ZERO_DECIMAL

    for r in rows:
        cpt = r["id_compte"]
        lib = r["libelle"]
        classe = r["classe_pcg"]
        tot_d_dec = arrondir_decimal(r["tot_debit"])
        tot_c_dec = arrondir_decimal(r["tot_credit"])
        solde_net_dec = arrondir_decimal(tot_d_dec - tot_c_dec)

        s_deb_dec = solde_net_dec if solde_net_dec > ZERO_DECIMAL else ZERO_DECIMAL
        s_cred_dec = abs(solde_net_dec) if solde_net_dec < ZERO_DECIMAL else ZERO_DECIMAL

        balance_avant_resultat.append(
            {
                "id_compte": cpt,
                "libelle": lib,
                "total_debit": arrondir_montant(tot_d_dec),
                "total_credit": arrondir_montant(tot_c_dec),
                "solde_debiteur": arrondir_montant(s_deb_dec),
                "solde_crediteur": arrondir_montant(s_cred_dec),
            }
        )

        if classe in (6, 7):
            if classe == 6:
                total_charges = arrondir_decimal(total_charges + solde_net_dec)
            else:
                total_produits = arrondir_decimal(total_produits - solde_net_dec)

            if abs(solde_net_dec) >= CENTIME:
                lignes_solde_gestion.append(
                    {
                        "id_compte": cpt,
                        "libelle": lib,
                        "debit": arrondir_montant(abs(solde_net_dec))
                        if solde_net_dec < ZERO_DECIMAL
                        else 0.0,
                        "credit": arrondir_montant(solde_net_dec)
                        if solde_net_dec > ZERO_DECIMAL
                        else 0.0,
                    }
                )

        elif classe in (1, 2, 3, 4, 5) and abs(solde_net_dec) >= CENTIME:
            lignes_a_nouveaux.append(
                {
                    "id_compte": cpt,
                    "libelle": lib,
                    "debit": arrondir_montant(solde_net_dec)
                    if solde_net_dec > ZERO_DECIMAL
                    else 0.0,
                    "credit": arrondir_montant(abs(solde_net_dec))
                    if solde_net_dec < ZERO_DECIMAL
                    else 0.0,
                }
            )

    # Reliquats budgétaires calculés uniquement depuis le module Budget XML (hors verrou transactionnel)
    if fermer_conn:
        try:
            from modules.analyse.budget_data import calculer_reliquats_cloture

            reliquats_budget = calculer_reliquats_cloture(annee)
        except Exception:
            reliquats_budget = []

    resultat_net_dec = arrondir_decimal(total_produits - total_charges)
    resultat_net = arrondir_montant(resultat_net_dec)
    compte_resultat = "12000" if resultat_net_dec >= ZERO_DECIMAL else "12900"

    if abs(resultat_net_dec) >= CENTIME:
        trouve_12 = False
        mouvement_dc = -resultat_net_dec
        for item in lignes_a_nouveaux:
            if item["id_compte"] == compte_resultat:
                nouveau_solde_dc = arrondir_decimal(
                    arrondir_decimal(item["debit"])
                    - arrondir_decimal(item["credit"])
                    + mouvement_dc
                )
                item["debit"] = (
                    arrondir_montant(nouveau_solde_dc)
                    if nouveau_solde_dc > ZERO_DECIMAL
                    else 0.0
                )
                item["credit"] = (
                    arrondir_montant(abs(nouveau_solde_dc))
                    if nouveau_solde_dc < ZERO_DECIMAL
                    else 0.0
                )
                trouve_12 = True
                break
        if not trouve_12:
            lignes_a_nouveaux.append(
                {
                    "id_compte": compte_resultat,
                    "libelle": "Résultat de l'exercice",
                    "debit": arrondir_montant(abs(resultat_net_dec))
                    if resultat_net_dec < ZERO_DECIMAL
                    else 0.0,
                    "credit": arrondir_montant(resultat_net_dec)
                    if resultat_net_dec > ZERO_DECIMAL
                    else 0.0,
                }
            )

        lignes_a_nouveaux = [
            x
            for x in lignes_a_nouveaux
            if arrondir_decimal(x["debit"]) >= CENTIME
            or arrondir_decimal(x["credit"]) >= CENTIME
        ]
        lignes_a_nouveaux.sort(key=lambda x: x["id_compte"])

    return {
        "annee": annee,
        "annee_suivante": annee + 1,
        "balance_avant_resultat": balance_avant_resultat,
        "total_charges": arrondir_montant(total_charges),
        "total_produits": arrondir_montant(total_produits),
        "resultat_net": resultat_net,
        "compte_resultat": compte_resultat,
        "lignes_solde_gestion": lignes_solde_gestion,
        "lignes_a_nouveaux": lignes_a_nouveaux,
        "reliquats_budget": reliquats_budget,
    }


def _exporter_archive_balance_csv(
    annee: int, balance: list[dict], date_str: str
) -> str:
    """Exporte la balance avant résultat dans le dossier d'archives de clôture configuré."""
    import core.parametres as parametres

    dossier_cloture = parametres.obtenir_dossier_sav_cloture()
    os.makedirs(dossier_cloture, exist_ok=True)
    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    chemin_csv = os.path.join(
        dossier_cloture, f"balance_avant_resultat_{annee}_{horodatage}.csv"
    )
    with open(chemin_csv, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(
            [
                "ANNEE",
                "DATE_CLOTURE",
                "COMPTE",
                "LIBELLE",
                "TOTAL_DEBIT",
                "TOTAL_CREDIT",
                "SOLDE_DEBITEUR",
                "SOLDE_CREDITEUR",
            ]
        )
        for ligne in balance:
            writer.writerow(
                [
                    annee,
                    date_str,
                    ligne["id_compte"],
                    ligne["libelle"],
                    f"{ligne['total_debit']:.2f}",
                    f"{ligne['total_credit']:.2f}",
                    f"{ligne['solde_debiteur']:.2f}",
                    f"{ligne['solde_crediteur']:.2f}",
                ]
            )
    return chemin_csv


def executer_cloture_definitive(
    annee: int, reporter_budget: bool = True
) -> tuple[bool, str]:
    """Exécute atomiquement (BEGIN IMMEDIATE) prérequis, archivage, résultat et à-nouveaux sur N+1."""
    date_jour = datetime.now().strftime("%d/%m/%Y")

    # Calcul des reliquats budgétaires (Prévu - Réalisé) avant l'ouverture du verrou d'écriture
    reliquats_budget_xml: list[dict] = []
    if reporter_budget:
        try:
            from modules.analyse.budget_data import calculer_reliquats_cloture

            reliquats_budget_xml = calculer_reliquats_cloture(annee)
        except Exception:
            reliquats_budget_xml = []

    conn = bdd.get_connection()
    cursor = conn.cursor()
    chemin_csv_cree = None

    try:
        cursor.execute("BEGIN IMMEDIATE;")

        ok_pre, erreurs = verifier_prerequis_cloture(annee, conn=conn)
        if not ok_pre:
            conn.rollback()
            return False, f"Clôture impossible : {erreurs}"

        sim = simuler_cloture_exercice(annee, conn=conn)

        for ligne in sim["balance_avant_resultat"]:
            cursor.execute(
                """
                INSERT INTO archives_cloture
                (annee, id_compte, libelle, total_debit, total_credit, solde_debiteur, solde_crediteur, date_cloture)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    annee,
                    ligne["id_compte"],
                    ligne["libelle"],
                    ligne["total_debit"],
                    ligne["total_credit"],
                    ligne["solde_debiteur"],
                    ligne["solde_crediteur"],
                    date_jour,
                ),
            )

        resultat_net = sim["resultat_net"]
        if sim["lignes_solde_gestion"] or abs(resultat_net) >= 0.01:
            num_piece_res = obtenir_prochain_num_piece(cursor, annee)
            cursor.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle, type_op) VALUES (?, ?, ?, ?, 'CLOTURE');",
                (
                    annee,
                    num_piece_res,
                    f"31/12/{annee}",
                    f"Détermination du résultat de l'exercice {annee}",
                ),
            )
            id_op_res = cursor.lastrowid

            for mvt in sim["lignes_solde_gestion"]:
                cursor.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                    (id_op_res, mvt["id_compte"], mvt["debit"], mvt["credit"]),
                )

            if abs(resultat_net) >= 0.01:
                deb_12 = arrondir_montant(abs(resultat_net)) if resultat_net < 0 else 0.0
                cred_12 = arrondir_montant(resultat_net) if resultat_net > 0 else 0.0
                cursor.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                    (id_op_res, sim["compte_resultat"], deb_12, cred_12),
                )

        cursor.execute(
            "UPDATE exercices SET est_cloture = 1 WHERE annee = ?;", (annee,)
        )

        if sim["lignes_a_nouveaux"]:
            num_piece_an = obtenir_prochain_num_piece(cursor, annee + 1)
            cursor.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle, type_op) VALUES (?, ?, ?, ?, 'OUVERTURE');",
                (
                    annee + 1,
                    num_piece_an,
                    f"01/01/{annee + 1}",
                    f"Report à nouveau exercice {annee}",
                ),
            )
            id_op_an = cursor.lastrowid

            for an_mvt in sim["lignes_a_nouveaux"]:
                cursor.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                    (id_op_an, an_mvt["id_compte"], an_mvt["debit"], an_mvt["credit"]),
                )

        # Transfert du modèle mensuel type (mois=0) vers N+1 (sans écraser si déjà saisi)
        cursor.execute(
            """
            INSERT OR IGNORE INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
            SELECT ?, 0, id_rubrique, id_compte, montant
            FROM budget_lignes
            WHERE annee = ? AND mois = 0;
            """,
            (annee + 1, annee),
        )

        # Report des reliquats budgétaires XML (positifs ou négatifs) vers Janvier N+1
        if reporter_budget and reliquats_budget_xml:
            for rb in reliquats_budget_xml:
                cursor.execute(
                    """
                    INSERT INTO reports_budget (annee_origine, annee_cible, id_rubrique, id_compte, montant_reporte, date_report)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        annee,
                        annee + 1,
                        rb["id_rubrique"],
                        rb["id_compte"],
                        rb["montant_reporte"],
                        date_jour,
                    ),
                )

        # Écriture de l'archive CSV avant commit : en cas d'échec I/O, la transaction est annulée
        chemin_csv_cree = _exporter_archive_balance_csv(
            annee, sim["balance_avant_resultat"], date_jour
        )
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "EXERCICE",
            "CLOTURE_EXERCICE",
            f"Clôture définitive exercice {annee} (Résultat : {resultat_net:+.2f} €)",
            annee=annee,
        )

        nature_res = "Bénéfice" if resultat_net >= 0 else "Perte"
        suffixe_pdf = ""
        try:
            from modules.liasse.liasse_builder import generer_liasse_pdf

            ok_pdf, msg_pdf, meta_pdf = generer_liasse_pdf(
                annee=annee, mois=12, est_cloture=True
            )
            if ok_pdf:
                suffixe_pdf = f" Liasse PDF de clôture : {os.path.basename(meta_pdf['chemin'])}."
            else:
                suffixe_pdf = f" (Liasse PDF non générée : {msg_pdf})"
        except Exception as exc_pdf:
            suffixe_pdf = f" (Liasse PDF non générée : {exc_pdf})"

        return (
            True,
            f"Exercice {annee} clôturé ({nature_res} : {abs(resultat_net):.2f} EUR). "
            f"À-nouveaux reportés sur {annee + 1}.{suffixe_pdf}",
        )

    except Exception as e:
        conn.rollback()
        if chemin_csv_cree and os.path.exists(chemin_csv_cree):
            try:
                os.remove(chemin_csv_cree)
            except OSError:
                pass
        return False, f"Erreur critique lors de la clôture : {str(e)}"
    finally:
        conn.close()
