# === DÉBUT MORCEAU 1/3 : IMPORTS, LECTURE & SUPPRESSION SÉCURISÉE ===
import csv
import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime

import core.session as session
from core.bdd import exercice_est_cloture, get_connection
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    ecart_montants,
    sont_equilibres,
)


def obtenir_prochain_num_piece(cursor, annee: int) -> int:
    """Calcule le prochain numéro de pièce annuel sans jamais réutiliser un numéro supprimé."""
    cursor.execute(
        "SELECT COALESCE(MAX(num_piece), 0) AS max_op FROM operations WHERE annee = ?;",
        (annee,),
    )
    row_op = cursor.fetchone()
    max_op = int(row_op["max_op"]) if row_op and row_op["max_op"] is not None else 0

    max_suppr = 0
    try:
        cursor.execute(
            "SELECT COALESCE(MAX(num_piece_origine), 0) AS max_s FROM operations_supprimees WHERE annee = ?;",
            (annee,),
        )
        row_s = cursor.fetchone()
        max_suppr = (
            int(row_s["max_s"]) if row_s and row_s["max_s"] is not None else 0
        )
    except sqlite3.OperationalError:
        max_suppr = 0

    return max(max_op, max_suppr) + 1


def obtenir_operations_condensees():
    """Récupère les opérations uniquement pour l'exercice actif de la session."""
    ex_actif = session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT o.id_op, o.date_op, o.libelle, ROUND(COALESCE(SUM(m.debit), 0), 2) AS montant_global, o.num_piece
            FROM operations o
            LEFT JOIN mouvements m ON o.id_op = m.id_op
            WHERE o.annee = ?
            GROUP BY o.id_op
            ORDER BY o.num_piece DESC, o.id_op DESC;
        """,
            (ex_actif,),
        )
        rows = [
            (
                r["id_op"],
                r["date_op"],
                r["libelle"],
                r["montant_global"],
                r["num_piece"],
            )
            for r in cursor.fetchall()
        ]
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return rows


def obtenir_mouvements_operation(id_op: int):
    """Récupère toutes les lignes d'imputations détaillées pour une opération donnée."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT m.id_compte, m.debit, m.credit, p.libelle, m.id_mouvement
            FROM mouvements m
            LEFT JOIN plan_de_comptes p
                ON m.id_compte = p.id_compte
                AND p.annee = (SELECT annee FROM operations WHERE id_op = ?)
            WHERE m.id_op = ?
            ORDER BY m.id_mouvement ASC;
        """,
            (id_op, id_op),
        )
        rows = cursor.fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return [
        [
            r["id_compte"],
            r["debit"],
            r["credit"],
            r["libelle"] if r["libelle"] else "Compte inconnu",
            r["id_mouvement"],
        ]
        for r in rows
    ]


def chercher_libelle_compte(cpt_id: str, annee: int = None):
    """Renvoie le libellé d'un compte s'il existe et est imputable (5 chiffres)."""
    if len(cpt_id) != 5 or not cpt_id.isdigit():
        return None
    ex_actif = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT libelle, est_racine FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
        (cpt_id, ex_actif),
    )
    res = cursor.fetchone()
    conn.close()
    if res and res["est_racine"] == 0:
        return res["libelle"]
    return None


def _derapprocher_lots_operation_curseur(cursor, id_op: int) -> None:
    """Annule proprement tout lot bancaire lié à `id_op` avant suppression/réécriture de ses mouvements.

    Évite qu'une suppression en cascade sur `rapprochements_banque` ne laisse des lignes
    de `releves_lignes` orphelines (est_rapproche=1 avec un code de lot inexistant).
    """
    try:
        rows_codes = cursor.execute(
            """
            SELECT DISTINCT rb.code_rapprochement
            FROM rapprochements_banque rb
            INNER JOIN mouvements m ON m.id_mouvement = rb.id_mouvement
            WHERE m.id_op = ?;
            """,
            (id_op,),
        ).fetchall()
    except sqlite3.OperationalError:
        return

    codes = [r["code_rapprochement"] for r in rows_codes if r["code_rapprochement"]]
    for code in codes:
        liens = cursor.execute(
            """
            SELECT id_releve_ligne, id_mouvement
            FROM rapprochements_banque
            WHERE code_rapprochement = ?;
            """,
            (code,),
        ).fetchall()
        for ln in liens:
            if ln["id_releve_ligne"] is not None:
                cursor.execute(
                    """
                    UPDATE releves_lignes
                    SET est_rapproche = 0, code_rapprochement = NULL
                    WHERE id_releve_ligne = ?;
                    """,
                    (ln["id_releve_ligne"],),
                )
            if ln["id_mouvement"] is not None:
                cursor.execute(
                    "UPDATE mouvements SET est_rapproche = 0 WHERE id_mouvement = ?;",
                    (ln["id_mouvement"],),
                )
                try:
                    cursor.execute(
                        """
                        UPDATE mouvements_gestion
                        SET type_rapprochement = 'AUCUN', date_realisation_banque = NULL
                        WHERE id_mouvement = ?;
                        """,
                        (ln["id_mouvement"],),
                    )
                except sqlite3.OperationalError:
                    pass
        cursor.execute(
            """
            UPDATE releves_lignes
            SET est_rapproche = 0, code_rapprochement = NULL
            WHERE code_rapprochement = ?;
            """,
            (code,),
        )
        cursor.execute(
            "DELETE FROM rapprochements_banque WHERE code_rapprochement = ?;",
            (code,),
        )


def _obtenir_mouvements_rapproches_curseur(cursor, id_op: int) -> list[dict]:
    """Retourne les mouvements rapprochés en banque d'une opération avec leurs lots associés."""
    try:
        rows = cursor.execute(
            """
            SELECT m.id_mouvement,
                   TRIM(m.id_compte) AS id_compte,
                   m.debit,
                   m.credit,
                   m.est_rapproche,
                   rb.code_rapprochement
            FROM mouvements m
            LEFT JOIN rapprochements_banque rb ON rb.id_mouvement = m.id_mouvement
            WHERE m.id_op = ?
              AND (m.est_rapproche = 1 OR rb.code_rapprochement IS NOT NULL)
            ORDER BY m.id_mouvement ASC;
            """,
            (id_op,),
        ).fetchall()
    except sqlite3.OperationalError:
        return []

    par_mvt: dict[int, dict] = {}
    for r in rows:
        id_m = int(r["id_mouvement"])
        if id_m not in par_mvt:
            par_mvt[id_m] = {
                "id_mouvement": id_m,
                "id_compte": str(r["id_compte"]).strip(),
                "debit": arrondir_montant(arrondir_decimal(r["debit"] or 0)),
                "credit": arrondir_montant(arrondir_decimal(r["credit"] or 0)),
                "codes": [],
            }
        code = str(r["code_rapprochement"] or "").strip()
        if code and code not in par_mvt[id_m]["codes"]:
            par_mvt[id_m]["codes"].append(code)
    return list(par_mvt.values())


def _formater_lots_rapprochement(mvts_rapproches: list[dict]) -> str:
    """Formate la liste lisible des codes de lots bancaires concernés (ex: 'lot R0012')."""
    codes = sorted({c for m in mvts_rapproches for c in m.get("codes", []) if c})
    if not codes:
        return "rapprochement bancaire actif"
    if len(codes) == 1:
        return f"lot {codes[0]}"
    return f"lots {', '.join(codes)}"


def obtenir_rapprochements_operation(id_op: int) -> dict[int, str]:
    """Retourne {id_mouvement: 'R0012' ou 'Rapproché'} pour les mouvements rapprochés d'une pièce."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        mvts = _obtenir_mouvements_rapproches_curseur(cursor, id_op)
        res: dict[int, str] = {}
        for m in mvts:
            codes = m.get("codes", [])
            res[m["id_mouvement"]] = ", ".join(codes) if codes else "Rapproché"
        return res
    finally:
        conn.close()


def supprimer_operation_et_mouvements(
    id_op: int,
    motif: str = "",
    historiser: bool = True,
    exiger_motif: bool = False,
):
    """Supprime une opération et ses écritures associées en historisant son snapshot complet."""
    motif_propre = " ".join((motif or "").split())
    if exiger_motif and not motif_propre:
        return False, "REFUS : Un motif de suppression est obligatoire."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            SELECT
                id_op, annee, num_piece, date_op, libelle,
                COALESCE(commentaire, '') AS commentaire,
                COALESCE(commentaire_important, 0) AS commentaire_important,
                COALESCE(type_op, 'COURANTE') AS type_op,
                COALESCE(cree_par, '') AS cree_par,
                COALESCE(modifie_par, '') AS modifie_par
            FROM operations
            WHERE id_op = ?;
            """,
            (id_op,),
        )
        res_op = cursor.fetchone()

        if not res_op:
            conn.rollback()
            return False, f"Opération N°{id_op} introuvable."

        annee_op = int(res_op["annee"])
        num_piece_op = res_op["num_piece"]
        if exercice_est_cloture(annee_op):
            conn.rollback()
            return (
                False,
                f"REFUS : L'exercice {annee_op} est clôturé. Modification interdite.",
            )

        mvts_rapproches = _obtenir_mouvements_rapproches_curseur(cursor, id_op)
        if mvts_rapproches:
            conn.rollback()
            lots_txt = _formater_lots_rapprochement(mvts_rapproches)
            return (
                False,
                f"REFUS : Pièce rapprochée en banque ({lots_txt}). Dé-rapprochez d'abord ce lot dans Menu 2.3 (Rapprochement bancaire).",
            )

        if historiser:
            cursor.execute(
                """
                SELECT
                    m.id_mouvement,
                    m.id_compte,
                    m.debit,
                    m.credit,
                    mmp.moyen_paiement,
                    mp.id_partenaire,
                    rt.nom AS nom_partenaire,
                    mt.date_echeance
                FROM mouvements m
                LEFT JOIN mouvements_moyens_paiement mmp ON m.id_mouvement = mmp.id_mouvement
                LEFT JOIN mouvements_partenaires mp ON m.id_mouvement = mp.id_mouvement
                LEFT JOIN repertoire_tiers rt ON mp.id_partenaire = rt.id_partenaire
                LEFT JOIN mouvements_tiers mt ON m.id_mouvement = mt.id_mouvement
                WHERE m.id_op = ?
                ORDER BY m.id_mouvement ASC;
                """,
                (id_op,),
            )
            rows_mvts = cursor.fetchall()
            mvts_snapshot = []
            total_debit = ZERO_DECIMAL
            for rm in rows_mvts:
                deb = float(arrondir_decimal(rm["debit"] or 0.0))
                cred = float(arrondir_decimal(rm["credit"] or 0.0))
                total_debit += arrondir_decimal(deb)
                mvts_snapshot.append(
                    {
                        "id_compte": str(rm["id_compte"]),
                        "debit": deb,
                        "credit": cred,
                        "moyen_paiement": (
                            str(rm["moyen_paiement"])
                            if rm["moyen_paiement"]
                            else None
                        ),
                        "id_partenaire": (
                            int(rm["id_partenaire"])
                            if rm["id_partenaire"] is not None
                            else None
                        ),
                        "nom_partenaire": (
                            str(rm["nom_partenaire"])
                            if rm["nom_partenaire"]
                            else None
                        ),
                        "date_echeance": (
                            str(rm["date_echeance"])
                            if rm["date_echeance"]
                            else None
                        ),
                    }
                )

            now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            agent = session.obtenir_utilisateur_actif()
            cursor.execute(
                """
                INSERT INTO operations_supprimees (
                    annee, id_op_origine, num_piece_origine, date_op, libelle,
                    commentaire, commentaire_important, type_op, cree_par, modifie_par,
                    montant_total, mouvements_json, supprime_le, supprime_par,
                    motif_suppression, statut
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SUPPRIMEE');
                """,
                (
                    annee_op,
                    int(id_op),
                    int(num_piece_op) if num_piece_op is not None else 0,
                    str(res_op["date_op"]),
                    str(res_op["libelle"]),
                    str(res_op["commentaire"]),
                    int(res_op["commentaire_important"]),
                    str(res_op["type_op"]),
                    str(res_op["cree_par"]),
                    str(res_op["modifie_par"]),
                    float(arrondir_decimal(total_debit)),
                    json.dumps(mvts_snapshot, ensure_ascii=False),
                    now_str,
                    agent,
                    motif_propre,
                ),
            )

        # Si l'opération provenait d'une échéance d'abonnement, la repasser proprement en A_VENIR
        cursor.execute(
            """
            UPDATE abonnements_echeances
            SET statut = 'A_VENIR', id_op = NULL
            WHERE id_op = ?;
            """,
            (id_op,),
        )
        # Si l'opération provenait d'un amortissement, repasser les lignes du plan en A_COMPTABILISER
        from modules.comptabilite.immobilisations_data import (
            resynchroniser_plan_apres_suppression_operation,
        )

        resynchroniser_plan_apres_suppression_operation(cursor, id_op)

        _derapprocher_lots_operation_curseur(cursor, id_op)
        cursor.execute("DELETE FROM mouvements WHERE id_op = ?;", (id_op,))
        cursor.execute("DELETE FROM operations WHERE id_op = ?;", (id_op,))
        conn.commit()

        if historiser:
            from modules.utilisateurs.utilisateurs_data import enregistrer_audit

            base_detail = (
                f"Suppression pièce #{num_piece_op} (id_op={id_op}, exercice {annee_op})"
                if num_piece_op is not None
                else f"Suppression opération #{id_op} (exercice {annee_op})"
            )
            detail_suppr = (
                f"{base_detail} — Motif : {motif_propre}"
                if motif_propre
                else base_detail
            )
            enregistrer_audit(
                "ECRITURE",
                "SUPPR_PIECE",
                detail_suppr,
                id_op=id_op,
                annee=annee_op,
            )
        return True, f"Succès : L'opération N°{id_op} a été effacée et archivée."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de la suppression : {str(e)}"
    finally:
        conn.close()


def creer_operation_vide(
    annee: int | str,
    date_op: str,
    libelle: str,
    num_piece: int | None = None,
):
    """Crée l'en-tête d'une nouvelle pièce après contrôle de l'exercice et de la date."""
    # Tolérance sur l'ordre des arguments (date_op, libelle, annee)
    if isinstance(annee, str) and "/" in annee and (
        isinstance(libelle, int)
        or (isinstance(libelle, str) and libelle.isdigit())
    ):
        date_op_temp = annee
        annee_temp = int(libelle)
        libelle_temp = str(date_op)
        annee, date_op, libelle = annee_temp, date_op_temp, libelle_temp
    else:
        annee = int(annee)

    if exercice_est_cloture(annee):
        return False, f"REFUS : L'exercice {annee} est clôturé.", None

    libelle_propre = " ".join((libelle or "").split())
    if not libelle_propre:
        return False, "REFUS : Le libellé de l'opération est obligatoire.", None

    try:
        dt = datetime.strptime(date_op.strip(), "%d/%m/%Y")
    except ValueError:
        return (
            False,
            f"REFUS : Date invalide ({date_op}). Format JJ/MM/AAAA requis.",
            None,
        )

    if dt.year != annee:
        return (
            False,
            f"REFUS : La date {date_op} ne correspond pas à l'exercice {annee}.",
            None,
        )

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        if num_piece is not None:
            prochain_num = int(num_piece)
        else:
            prochain_num = obtenir_prochain_num_piece(cursor, annee)
        agent = session.obtenir_utilisateur_actif()
        cursor.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle, cree_par, modifie_par) VALUES (?, ?, ?, ?, ?, ?);",
            (annee, prochain_num, date_op.strip(), libelle_propre, agent, agent),
        )
        new_id = cursor.lastrowid
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "ECRITURE",
            "CREATION_PIECE",
            f"Pièce #{prochain_num} ({date_op.strip()}) — {libelle_propre}",
            id_op=new_id,
        )
        return True, f"Pièce N°{prochain_num} initialisée.", new_id
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors de la création : {str(e)}", None
    finally:
        conn.close()


def enregistrer_mouvements_operation(id_op: int, lignes_mouvements: list):
    """Valide et enregistre atomiquement les mouvements d'une opération existante."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            "SELECT annee, num_piece, date_op, libelle FROM operations WHERE id_op = ?;",
            (id_op,),
        )
        row_op = cursor.fetchone()
        if not row_op:
            conn.rollback()
            return False, f"Opération N°{id_op} introuvable."

        annee_op = int(row_op["annee"])
        num_piece_op = int(row_op["num_piece"])
        date_op_val = str(row_op["date_op"] or "")
        libelle_op_val = str(row_op["libelle"] or "")
        if exercice_est_cloture(annee_op):
            conn.rollback()
            return (
                False,
                f"REFUS : L'exercice {annee_op} est clôturé. Modification interdite.",
            )

        lignes_valides = []
        tot_deb = ZERO_DECIMAL
        tot_cred = ZERO_DECIMAL

        for ligne in lignes_mouvements:
            cpt = str(ligne[0]).strip()
            deb_dec = arrondir_decimal(ligne[1] if ligne[1] is not None else 0)
            cred_dec = arrondir_decimal(ligne[2] if ligne[2] is not None else 0)

            if not cpt and deb_dec == ZERO_DECIMAL and cred_dec == ZERO_DECIMAL:
                continue

            if len(cpt) != 5 or not cpt.isdigit():
                conn.rollback()
                return False, f"REFUS : Compte '{cpt}' invalide (5 chiffres requis)."

            cursor.execute(
                "SELECT est_racine FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
                (cpt, annee_op),
            )
            row_cpt = cursor.fetchone()
            if not row_cpt or row_cpt["est_racine"] != 0:
                conn.rollback()
                return (
                    False,
                    f"REFUS : Le compte {cpt} n'existe pas ou n'est pas imputable sur {annee_op}.",
                )

            if deb_dec < ZERO_DECIMAL or cred_dec < ZERO_DECIMAL:
                conn.rollback()
                return False, "REFUS : Les montants négatifs sont interdits."

            if deb_dec > ZERO_DECIMAL and cred_dec > ZERO_DECIMAL:
                conn.rollback()
                return (
                    False,
                    f"REFUS : Ligne sur {cpt} avec débit et crédit simultanés.",
                )

            if deb_dec == ZERO_DECIMAL and cred_dec == ZERO_DECIMAL:
                continue

            tot_deb += deb_dec
            tot_cred += cred_dec
            lignes_valides.append(
                (cpt, arrondir_montant(deb_dec), arrondir_montant(cred_dec))
            )

        if not lignes_valides:
            conn.rollback()
            return False, "REFUS : Aucune ligne valide avec montant > 0 à enregistrer."

        if not sont_equilibres(tot_deb, tot_cred):
            ecart = ecart_montants(tot_deb, tot_cred)
            conn.rollback()
            return (
                False,
                f"REFUS : Pièce déséquilibrée (Écart de {ecart:+.2f}).",
            )

        mvts_rapproches = _obtenir_mouvements_rapproches_curseur(cursor, id_op)
        ids_conserves: list[int] = []
        lignes_a_inserer = list(lignes_valides)

        if mvts_rapproches:
            # Chaque mouvement rapproché doit retrouver exactement (compte, débit, crédit)
            # dans les nouvelles lignes ; sinon refus strict (dé-rapprochement requis en Menu 2.3).
            for mr in mvts_rapproches:
                cle_mr = (mr["id_compte"], mr["debit"], mr["credit"])
                idx_match = next(
                    (i for i, lv in enumerate(lignes_a_inserer) if lv == cle_mr),
                    None,
                )
                if idx_match is None:
                    conn.rollback()
                    lots_txt = _formater_lots_rapprochement(mvts_rapproches)
                    return (
                        False,
                        f"REFUS : Impossible de modifier une ligne rapprochée en banque ({lots_txt}). Dé-rapprochez d'abord ce lot dans Menu 2.3 (Rapprochement bancaire).",
                    )
                ids_conserves.append(mr["id_mouvement"])
                lignes_a_inserer.pop(idx_match)

        # Lecture préalable des mouvements existants pour détecter une modification réelle (vs création)
        cursor.execute(
            "SELECT id_compte, debit, credit FROM mouvements WHERE id_op = ? ORDER BY id_mouvement ASC;",
            (id_op,),
        )
        anciens_mvts_rows = cursor.fetchall()
        anciens_tuples = [
            (
                str(r["id_compte"]).strip(),
                arrondir_montant(r["debit"] or 0.0),
                arrondir_montant(r["credit"] or 0.0),
            )
            for r in anciens_mvts_rows
        ]
        modif_mvts_reelle = bool(anciens_tuples) and (
            sorted(anciens_tuples) != sorted(lignes_valides)
        )

        if ids_conserves:
            placeholders = ",".join("?" for _ in ids_conserves)
            cursor.execute(
                f"DELETE FROM mouvements WHERE id_op = ? AND id_mouvement NOT IN ({placeholders});",
                (id_op, *ids_conserves),
            )
        else:
            cursor.execute("DELETE FROM mouvements WHERE id_op = ?;", (id_op,))

        for cpt, deb, cred in lignes_a_inserer:
            cursor.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                (id_op, cpt, deb, cred),
            )

        resume_modif = ""
        if modif_mvts_reelle:
            agent = session.obtenir_utilisateur_actif()
            now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            cursor.execute(
                "UPDATE operations SET modifie_par = ? WHERE id_op = ?;",
                (agent, id_op),
            )
            avant_mvts = [
                {"id_compte": c, "debit": d, "credit": cr}
                for c, d, cr in anciens_tuples
            ]
            apres_mvts = [
                {"id_compte": c, "debit": d, "credit": cr}
                for c, d, cr in lignes_valides
            ]
            tot_avant = float(
                sum((arrondir_decimal(d) for _, d, _ in anciens_tuples), ZERO_DECIMAL)
            )
            tot_apres = float(arrondir_decimal(tot_deb))
            avant_snap = {
                "date_op": date_op_val,
                "libelle": libelle_op_val,
                "montant_total": tot_avant,
                "mouvements": avant_mvts,
            }
            apres_snap = {
                "date_op": date_op_val,
                "libelle": libelle_op_val,
                "montant_total": tot_apres,
                "mouvements": apres_mvts,
            }
            resume_modif = _construire_resume_diff_mouvements(
                anciens_tuples, lignes_valides, tot_avant, tot_apres
            )
            cursor.execute(
                """
                INSERT INTO operations_modifications (
                    annee, id_op, num_piece, type_modif, modifie_le,
                    modifie_par, avant_json, apres_json, resume_diff
                ) VALUES (?, ?, ?, 'MOUVEMENTS', ?, ?, ?, ?, ?);
                """,
                (
                    annee_op,
                    int(id_op),
                    num_piece_op,
                    now_str,
                    agent,
                    json.dumps(avant_snap, ensure_ascii=False),
                    json.dumps(apres_snap, ensure_ascii=False),
                    resume_modif,
                ),
            )

        conn.commit()
        if modif_mvts_reelle:
            from modules.utilisateurs.utilisateurs_data import enregistrer_audit

            enregistrer_audit(
                "ECRITURE",
                "MODIF_MVTS",
                f"Modification mouvements pièce #{num_piece_op} (id_op={id_op}) — {resume_modif}",
                id_op=id_op,
                annee=annee_op,
            )
        return True, "Écriture enregistrée avec succès."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur critique lors de l'enregistrement : {str(e)}"
    finally:
        conn.close()


def obtenir_prochain_num_piece_exercice(annee: int) -> int:
    """Renvoie le prochain numéro de pièce annuel sans exposer la connexion SQLite à l'UI."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        return obtenir_prochain_num_piece(cursor, annee)
    finally:
        conn.close()


# === FIN MORCEAU 1/3 : IMPORTS, LECTURE & SUPPRESSION SÉCURISÉE ===


# === DÉBUT MORCEAU 2/3 : HASH SHA-256 & LECTURE DU FICHIER PIVOT ===
def _calculer_hash_operation(
    annee: int, date_op: str, libelle: str, mouvements: list
) -> str:
    """Calcule une empreinte SHA-256 unique et déterministe pour une opération complète."""
    libelle_norm = " ".join((libelle or "").strip().split())
    lignes_triees = sorted(
        f"{m['id_compte']}:{round(float(m['debit']), 2):.2f}:{round(float(m['credit']), 2):.2f}"
        for m in mouvements
    )
    signature = f"{annee}|{date_op.strip()}|{libelle_norm}|{'|'.join(lignes_triees)}"
    return hashlib.sha256(signature.encode("utf-8")).hexdigest()


def _charger_hashes_existants(cursor, ex_actif: int) -> dict:
    """Retourne un dictionnaire {hash_sha256: num_piece} de toutes les opérations de l'exercice."""
    cursor.execute(
        """
        SELECT o.id_op, o.num_piece, o.date_op, o.libelle, m.id_compte, m.debit, m.credit
        FROM operations o
        JOIN mouvements m ON o.id_op = m.id_op
        WHERE o.annee = ?
        ORDER BY o.num_piece ASC, o.id_op ASC;
    """,
        (ex_actif,),
    )
    ops_existantes = {}
    for row in cursor.fetchall():
        id_op = row["id_op"]
        if id_op not in ops_existantes:
            ops_existantes[id_op] = {
                "num_piece": row["num_piece"],
                "date": row["date_op"],
                "libelle": row["libelle"],
                "mouvements": [],
            }
        ops_existantes[id_op]["mouvements"].append(
            {
                "id_compte": row["id_compte"],
                "debit": row["debit"],
                "credit": row["credit"],
            }
        )

    hashes = {}
    for op in ops_existantes.values():
        empreinte = _calculer_hash_operation(
            ex_actif, op["date"], op["libelle"], op["mouvements"]
        )
        hashes.setdefault(empreinte, op["num_piece"])
    return hashes


def _parser_montant_pivot(valeur_brute: str, num_ligne: int, colonne: str) -> float:
    """Convertit et valide un montant issu du fichier pivot."""
    texte = (valeur_brute or "").strip().replace(",", ".")
    if texte == "":
        return 0.0
    try:
        montant = round(float(texte), 2)
    except ValueError:
        raise ValueError(
            f"Montant {colonne} invalide ('{valeur_brute}') à la ligne CSV {num_ligne}."
        )
    if montant < 0:
        raise ValueError(
            f"Montant {colonne} négatif interdit ({montant:.2f}) à la ligne CSV {num_ligne}."
        )
    return montant


def _preparer_fichier_log_import(ex_actif: int, chemin_csv_pivot: str) -> str:
    """Crée le dossier 'log' à la racine du projet et renvoie le chemin du fichier log horodaté."""
    racine_projet = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    dossier_log = os.path.join(racine_projet, "log")
    os.makedirs(dossier_log, exist_ok=True)

    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    nom_base = os.path.splitext(os.path.basename(chemin_csv_pivot))[0]
    nom_propre = re.sub(r"[^A-Za-z0-9_-]+", "_", nom_base).strip("_") or "fichier"

    nom_log = f"import_pivot_EX{ex_actif}_{horodatage}_{nom_propre}.log"
    return os.path.join(dossier_log, nom_log)


def _ecrire_log(chemin_log: str, niveau: str, message: str) -> None:
    """Ajoute une ligne horodatée dans le fichier journal d'importation."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(chemin_log, mode="a", encoding="utf-8") as f_log:
        f_log.write(f"[{ts}] [{niveau:<7}] {message}\n")


def integrer_fichier_pivot_csv(chemin_csv_pivot: str):
    """Lit le fichier pivot, valide les règles comptables, filtre les doublons SHA-256 et injecte en BDD."""
    ex_actif = session.obtenir_exercice_actif()
    chemin_log = _preparer_fichier_log_import(ex_actif, chemin_csv_pivot)

    _ecrire_log(chemin_log, "INFO", "=== DÉBUT IMPORTATION FICHIER PIVOT CSV ===")
    _ecrire_log(chemin_log, "INFO", f"Exercice actif : {ex_actif}")
    _ecrire_log(chemin_log, "INFO", f"Fichier source : {chemin_csv_pivot}")

    if exercice_est_cloture(ex_actif):
        msg = f"REFUS : L'exercice {ex_actif} est clôturé. Importation interdite."
        _ecrire_log(chemin_log, "ERREUR", msg)
        return False, msg

    if not os.path.exists(chemin_csv_pivot):
        msg = f"Fichier pivot introuvable : {chemin_csv_pivot}"
        _ecrire_log(chemin_log, "ERREUR", msg)
        return False, msg

    conn = get_connection()
    cursor = conn.cursor()

    try:
        with open(chemin_csv_pivot, mode="r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f, delimiter=";")
            lignes = list(reader)

        if not lignes:
            msg = "Le fichier pivot est vide."
            _ecrire_log(chemin_log, "ERREUR", msg)
            return False, msg

        _ecrire_log(chemin_log, "INFO", f"{len(lignes)} ligne(s) CSV lue(s).")

        cursor.execute(
            """
            SELECT TRIM(ancien_compte) AS anc, id_compte
            FROM plan_de_comptes
            WHERE annee = ? AND ancien_compte IS NOT NULL AND TRIM(ancien_compte) != '' AND est_racine = 0;
        """,
            (ex_actif,),
        )
        mapping_comptes = {
            str(row["anc"]).strip(): row["id_compte"] for row in cursor.fetchall()
        }
        _ecrire_log(
            chemin_log,
            "INFO",
            f"{len(mapping_comptes)} correspondance(s) de comptes chargée(s).",
        )

        pieces = {}
        for idx, ln in enumerate(lignes):
            num_ligne = idx + 2
            code_piece = (ln.get("CODE_PIECE") or "").strip()
            if not code_piece:
                raise ValueError(f"CODE_PIECE manquant à la ligne CSV {num_ligne}.")

            date_brute = (ln.get("DATE_JJMMAAAA") or "").strip()
            try:
                dt = datetime.strptime(date_brute, "%d%m%Y")
            except ValueError:
                raise ValueError(
                    f"Date invalide ('{date_brute}') à la ligne CSV {num_ligne} (attendu : JJMMAAAA)."
                )

            if dt.year != ex_actif:
                raise ValueError(
                    f"Date hors exercice ({dt.strftime('%d/%m/%Y')}) à la ligne CSV {num_ligne} "
                    f"(exercice actif : {ex_actif})."
                )

            date_formatee = dt.strftime("%d/%m/%Y")
            libelle_op = (ln.get("LIBELLE_OP") or "").strip()
            if not libelle_op:
                raise ValueError(f"LIBELLE_OP manquant à la ligne CSV {num_ligne}.")

            debit = _parser_montant_pivot(ln.get("DEBIT"), num_ligne, "DEBIT")
            credit = _parser_montant_pivot(ln.get("CREDIT"), num_ligne, "CREDIT")

            if debit > 0 and credit > 0:
                raise ValueError(
                    f"Ligne CSV {num_ligne} : une ligne ne peut pas avoir un débit et un crédit simultanés."
                )
            if debit == 0 and credit == 0:
                raise ValueError(
                    f"Ligne CSV {num_ligne} : montant nul interdit (débit et crédit à 0)."
                )

            anc_cpt = (ln.get("COMPTE_ANCIEN") or "").strip()
            if anc_cpt not in mapping_comptes:
                raise ValueError(
                    f"L'ancien compte '{anc_cpt}' n'a pas d'équivalent configuré "
                    f"dans le plan {ex_actif} (Ligne CSV : {num_ligne})."
                )

            if code_piece not in pieces:
                pieces[code_piece] = {
                    "date": date_formatee,
                    "libelle": libelle_op,
                    "mouvements": [],
                }
            elif pieces[code_piece]["date"] != date_formatee:
                raise ValueError(
                    f"Pièce '{code_piece}' : dates incohérentes entre les lignes (Ligne CSV : {num_ligne})."
                )

            pieces[code_piece]["mouvements"].append(
                {
                    "id_compte": mapping_comptes[anc_cpt],
                    "debit": debit,
                    "credit": credit,
                }
            )

        _ecrire_log(
            chemin_log,
            "INFO",
            f"{len(pieces)} pièce(s) regroupée(s) après lecture.",
        )

        # 1. Contrôle de l'équilibre Débit = Crédit par pièce avant toute écriture
        for code_piece, donnees in pieces.items():
            total_d = round(sum(m["debit"] for m in donnees["mouvements"]), 2)
            total_c = round(sum(m["credit"] for m in donnees["mouvements"]), 2)
            if abs(total_d - total_c) >= 0.001:
                raise ValueError(
                    f"Pièce '{code_piece}' déséquilibrée : Débit={total_d:.2f} != Crédit={total_c:.2f}."
                )

        # 2. Chargement des empreintes SHA-256 existantes {hash: num_piece}
        hashes_connus = _charger_hashes_existants(cursor, ex_actif)

        # 3. Insertion transactionnelle des seules opérations inédites
        ops_creees, mvts_crees = 0, 0
        liste_doublons = []
        prochain_num = obtenir_prochain_num_piece(cursor, ex_actif)

        for code_piece, donnees in pieces.items():
            empreinte = _calculer_hash_operation(
                ex_actif, donnees["date"], donnees["libelle"], donnees["mouvements"]
            )
            if empreinte in hashes_connus:
                num_piece_existante = hashes_connus[empreinte]
                montant_piece = round(sum(m["debit"] for m in donnees["mouvements"]), 2)
                liste_doublons.append(
                    {
                        "code_piece": code_piece,
                        "num_piece_existante": num_piece_existante,
                        "date": donnees["date"],
                        "libelle": donnees["libelle"],
                        "montant": montant_piece,
                    }
                )
                _ecrire_log(
                    chemin_log,
                    "DOUBLON",
                    f"Pièce ignorée : '{code_piece}' (déjà enregistrée sous pièce N°{num_piece_existante}) | "
                    f"Date : {donnees['date']} | Libellé : {donnees['libelle']}",
                )
                for idx_m, m in enumerate(donnees["mouvements"], start=1):
                    _ecrire_log(
                        chemin_log,
                        "DOUBLON",
                        f"   -> Ligne {idx_m} : Compte {m['id_compte']} | "
                        f"Débit : {m['debit']:.2f} | Crédit : {m['credit']:.2f}",
                    )
                continue

            hashes_connus[empreinte] = prochain_num

            cursor.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (?, ?, ?, ?);",
                (ex_actif, prochain_num, donnees["date"], donnees["libelle"]),
            )
            id_op = cursor.lastrowid
            _ecrire_log(
                chemin_log,
                "INSERT",
                f"Pièce '{code_piece}' -> N°{prochain_num} (id_op={id_op}) | {donnees['date']} | {donnees['libelle']}",
            )
            prochain_num += 1
            ops_creees += 1

            for m in donnees["mouvements"]:
                cursor.execute(
                    """
                    INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche)
                    VALUES (?, ?, ?, ?, 0);
                """,
                    (id_op, m["id_compte"], m["debit"], m["credit"]),
                )
                mvts_crees += 1

        conn.commit()

        doublons_ignores = len(liste_doublons)
        if doublons_ignores > 0:
            _ecrire_log(
                chemin_log,
                "INFO",
                f"--- RÉCAPITULATIF DES DOUBLONS IGNORÉS ({doublons_ignores}) ---",
            )
            for dbl in liste_doublons:
                _ecrire_log(
                    chemin_log,
                    "DOUBLON",
                    f" * Pièce '{dbl['code_piece']}' -> Doublon de la pièce N°{dbl['num_piece_existante']} "
                    f"({dbl['date']} - {dbl['libelle']}) : {dbl['montant']:.2f} €",
                )

        if ops_creees == 0 and doublons_ignores > 0:
            msg = f"Aucune nouvelle écriture : {doublons_ignores} doublon(s) déjà présent(s) ignoré(s)."
            _ecrire_log(chemin_log, "SUCCES", msg)
            return True, msg

        msg_doublons = (
            f" ({doublons_ignores} doublon(s) ignoré(s))"
            if doublons_ignores > 0
            else ""
        )
        msg = f"Succès : {ops_creees} opérations et {mvts_crees} lignes injectées{msg_doublons}."
        _ecrire_log(chemin_log, "SUCCES", msg)
        return True, msg

    except Exception as e:
        conn.rollback()
        msg = f"Migration interrompue : {str(e)}"
        _ecrire_log(chemin_log, "ERREUR", f"ROLLBACK effectué - {msg}")
        return False, msg
    finally:
        _ecrire_log(chemin_log, "INFO", "=== FIN IMPORTATION FICHIER PIVOT CSV ===")
        conn.close()


def enregistrer_commentaire_operation(
    id_op: int, commentaire: str, est_important: bool
):
    """Enregistre ou met à jour le commentaire d'une opération après vérification de clôture."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT annee, num_piece FROM operations WHERE id_op = ?;", (id_op,)
        )
        res_annee = cursor.fetchone()

        if not res_annee:
            return False, f"Opération N°{id_op} introuvable."

        annee_op = res_annee["annee"]
        num_piece_op = res_annee["num_piece"]
        if exercice_est_cloture(annee_op):
            return (
                False,
                f"REFUS : L'exercice {annee_op} est clôturé. Modification interdite.",
            )

        cursor.execute(
            """
            UPDATE operations
            SET commentaire = ?, commentaire_important = ?
            WHERE id_op = ?;
        """,
            (commentaire.strip(), 1 if est_important else 0, id_op),
        )
        conn.commit()
        return True, "Commentaire enregistré avec succès."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de l'enregistrement : {str(e)}"
    finally:
        conn.close()


def obtenir_commentaire_operation(id_op: int):
    """Récupère le commentaire et son indicateur d'importance pour une opération donnée."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT commentaire, commentaire_important
            FROM operations
            WHERE id_op = ?;
        """,
            (id_op,),
        )
        row = cursor.fetchone()

        if row:
            return {
                "commentaire": row["commentaire"],
                "est_important": row["commentaire_important"] == 1,
            }
        return None
    except Exception:
        return None
    finally:
        conn.close()


# --- GESTION DES MOYENS DE PAIEMENT BANCAIRES ---

MOYENS_PAIEMENT_BANQUE = [
    "Carte bancaire",
    "Virement",
    "Prélèvement",
    "Chèque",
    "Autres",
    "Non renseigné",
]


def compte_est_bancaire_recense(id_compte: str) -> bool:
    """Vérifie si un compte comptable est rattaché à au moins un compte bancaire actif."""
    if not id_compte:
        return False
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT 1
            FROM comptes_bancaires_liaisons l
            JOIN comptes_bancaires cb ON cb.id_compte_banque = l.id_compte_banque
            WHERE l.id_compte = ? AND cb.actif = 1
            LIMIT 1;
            """,
            (str(id_compte).strip(),),
        )
        return cur.fetchone() is not None
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


def obtenir_moyens_paiement_operation(id_op: int) -> dict[int, str]:
    """Retourne un dictionnaire {id_mouvement: moyen_paiement} pour une opération."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT mmp.id_mouvement, mmp.moyen_paiement
            FROM mouvements_moyens_paiement mmp
            JOIN mouvements m ON m.id_mouvement = mmp.id_mouvement
            WHERE m.id_op = ?;
            """,
            (id_op,),
        )
        return {int(r["id_mouvement"]): r["moyen_paiement"] for r in cur.fetchall()}
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()


def definir_moyen_paiement_mouvement(
    id_mouvement: int, moyen_paiement: str | None
) -> None:
    """Enregistre ou supprime le moyen de paiement d'un mouvement bancaire."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        if not moyen_paiement or moyen_paiement == "Non renseigné":
            cur.execute(
                "DELETE FROM mouvements_moyens_paiement WHERE id_mouvement = ?;",
                (id_mouvement,),
            )
        else:
            cur.execute(
                """
                INSERT INTO mouvements_moyens_paiement (id_mouvement, moyen_paiement)
                VALUES (?, ?)
                ON CONFLICT(id_mouvement) DO UPDATE SET moyen_paiement = excluded.moyen_paiement;
                """,
                (id_mouvement, moyen_paiement),
            )
        conn.commit()
    finally:
        conn.close()


def obtenir_entete_operation(id_op: int) -> dict | None:
    """Retourne les informations d'en-tête (date_op, libelle, annee, num_piece) d'une opération."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT id_op, annee, num_piece, date_op, libelle FROM operations WHERE id_op = ?;",
            (id_op,),
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def mettre_a_jour_entete_operation(
    id_op: int, date_op: str, libelle: str
) -> tuple[bool, str]:
    """Met à jour la date et le libellé d'une pièce comptable après validations métier."""
    lib_propre = " ".join((libelle or "").split())
    date_propre = (date_op or "").strip()

    if not lib_propre:
        return False, "Le libellé de la transaction ne peut pas être vide."

    try:
        dt = datetime.strptime(date_propre, "%d/%m/%Y")
    except ValueError:
        return False, f"Date invalide : '{date_propre}' (format JJ/MM/AAAA requis)."

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT annee, num_piece, date_op, libelle FROM operations WHERE id_op = ?;",
            (id_op,),
        )
        row = cur.fetchone()
        if not row:
            return False, f"Opération #{id_op} introuvable."

        annee_op = int(row["annee"])
        num_piece_op = int(row["num_piece"])
        ancienne_date = str(row["date_op"] or "")
        ancien_libelle = str(row["libelle"] or "")
        if exercice_est_cloture(annee_op):
            return False, f"REFUS : L'exercice {annee_op} est clôturé."
        if dt.year != annee_op:
            return (
                False,
                f"DATE HORS EXERCICE : La date {date_propre} ne correspond pas à l'exercice {annee_op}.",
            )

        if ancienne_date == date_propre and ancien_libelle == lib_propre:
            return True, "En-tête inchangé."

        agent = session.obtenir_utilisateur_actif()
        now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        diffs_ent: list[str] = []
        if ancienne_date != date_propre:
            diffs_ent.append(f"Date : {ancienne_date} → {date_propre}")
        if ancien_libelle != lib_propre:
            diffs_ent.append(f"Libellé : '{ancien_libelle}' → '{lib_propre}'")
        resume_diff = " | ".join(diffs_ent)

        # Snapshot des mouvements courants pour un contexte complet dans le comparatif 7.3
        rows_m = cur.execute(
            "SELECT id_compte, debit, credit FROM mouvements WHERE id_op = ? ORDER BY id_mouvement ASC;",
            (id_op,),
        ).fetchall()
        mvts_liste = [
            {
                "id_compte": str(r["id_compte"]).strip(),
                "debit": arrondir_montant(r["debit"] or 0.0),
                "credit": arrondir_montant(r["credit"] or 0.0),
            }
            for r in rows_m
        ]
        tot_op = float(
            sum((arrondir_decimal(m["debit"]) for m in mvts_liste), ZERO_DECIMAL)
        )
        avant_snap = {
            "date_op": ancienne_date,
            "libelle": ancien_libelle,
            "montant_total": tot_op,
            "mouvements": mvts_liste,
        }
        apres_snap = {
            "date_op": date_propre,
            "libelle": lib_propre,
            "montant_total": tot_op,
            "mouvements": mvts_liste,
        }

        cur.execute(
            "UPDATE operations SET date_op = ?, libelle = ?, modifie_par = ? WHERE id_op = ?;",
            (date_propre, lib_propre, agent, id_op),
        )
        cur.execute(
            """
            INSERT INTO operations_modifications (
                annee, id_op, num_piece, type_modif, modifie_le,
                modifie_par, avant_json, apres_json, resume_diff
            ) VALUES (?, ?, ?, 'ENTETE', ?, ?, ?, ?, ?);
            """,
            (
                annee_op,
                int(id_op),
                num_piece_op,
                now_str,
                agent,
                json.dumps(avant_snap, ensure_ascii=False),
                json.dumps(apres_snap, ensure_ascii=False),
                resume_diff,
            ),
        )
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "ECRITURE",
            "MODIF_PIECE",
            f"Modification pièce #{num_piece_op} (id_op={id_op}) — {resume_diff}",
            id_op=id_op,
            annee=annee_op,
        )
        return True, "En-tête mis à jour."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de la mise à jour de l'en-tête : {e}"
    finally:
        conn.close()


TYPES_OPERATIONS_VALIDES = ("COURANTE", "OUVERTURE", "CLOTURE")


def obtenir_types_operations(annee: int | None = None) -> dict[int, str]:
    """Retourne un dictionnaire {id_op: type_op} pour l'exercice demandé (ou actif)."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT id_op, COALESCE(type_op, 'COURANTE') AS type_op FROM operations WHERE annee = ?;",
            (ex_cible,),
        )
        return {int(r["id_op"]): str(r["type_op"]) for r in cur.fetchall()}
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()


def definir_type_operation(id_op: int, type_op: str) -> tuple[bool, str]:
    """Modifie le type d'une opération (COURANTE, OUVERTURE ou CLOTURE)."""
    type_norm = (type_op or "").strip().upper()
    if type_norm not in TYPES_OPERATIONS_VALIDES:
        return (
            False,
            f"Type d'opération invalide : '{type_op}' (attendu : {', '.join(TYPES_OPERATIONS_VALIDES)}).",
        )

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT annee, type_op FROM operations WHERE id_op = ?;", (id_op,))
        row = cur.fetchone()
        if not row:
            return False, f"Opération #{id_op} introuvable."
        annee_op = int(row["annee"])
        if exercice_est_cloture(annee_op):
            return False, f"REFUS : L'exercice {annee_op} est clôturé."
        cur.execute(
            "UPDATE operations SET type_op = ? WHERE id_op = ?;",
            (type_norm, id_op),
        )
        conn.commit()
        return True, f"Type de l'opération mis à jour : {type_norm}."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors du changement de type : {e}"
    finally:
        conn.close()


def basculer_type_operation_ouverture(id_op: int) -> tuple[bool, str]:
    """Bascule une opération entre COURANTE et OUVERTURE (bilan d'ouverture / à-nouveau)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT annee, COALESCE(type_op, 'COURANTE') AS type_op FROM operations WHERE id_op = ?;",
            (id_op,),
        )
        row = cur.fetchone()
        if not row:
            return False, f"Opération #{id_op} introuvable."
        annee_op = int(row["annee"])
        if exercice_est_cloture(annee_op):
            return False, f"REFUS : L'exercice {annee_op} est clôturé."
        type_actuel = str(row["type_op"])
        if type_actuel == "CLOTURE":
            return (
                False,
                "REFUS : Impossible de modifier le type d'une écriture de clôture.",
            )
        nouveau_type = "OUVERTURE" if type_actuel == "COURANTE" else "COURANTE"
        cur.execute(
            "UPDATE operations SET type_op = ? WHERE id_op = ?;",
            (nouveau_type, id_op),
        )
        conn.commit()
        if nouveau_type == "OUVERTURE":
            return True, "Pièce marquée comme Ouverture / À-Nouveau [AN]."
        return True, "Pièce repassée en opération courante."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors du basculement [AN] : {e}"
    finally:
        conn.close()


# === FIN MORCEAU 3/3 : INSERTION ANTI-DOUBLON & COMMENTAIRES ===


def obtenir_auteurs_operation(id_op: int) -> dict:
    """Retourne les auteurs (cree_par, modifie_par) d'une opération."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT cree_par, modifie_par FROM operations WHERE id_op = ?;",
            (id_op,),
        ).fetchone()
        if not row:
            return {"cree_par": "", "modifie_par": ""}
        return {
            "cree_par": str(row["cree_par"] or ""),
            "modifie_par": str(row["modifie_par"] or ""),
        }
    finally:
        conn.close()


# === HISTORIQUE ET RESTAURATION DES ÉCRITURES SUPPRIMÉES (MENU 7.2) ===


def _deserialiser_mouvements_supprimes(mouvements_json: str) -> list[dict]:
    """Désérialise en toute sécurité le snapshot JSON des mouvements d'une pièce supprimée."""
    try:
        data = json.loads(mouvements_json or "[]")
        return data if isinstance(data, list) else []
    except (TypeError, ValueError):
        return []


def _formater_row_operation_supprimee(row) -> dict:
    """Convertit un sqlite3.Row de operations_supprimees en dictionnaire enrichi."""
    d = dict(row)
    d["mouvements"] = _deserialiser_mouvements_supprimes(d.get("mouvements_json", "[]"))
    return d


def lister_operations_supprimees(
    annee: int | None = None,
    statut: str | None = None,
    recherche: str = "",
) -> list[dict]:
    """Liste les écritures supprimées d'un exercice avec filtres optionnels (statut et recherche)."""
    ex_cible = int(annee) if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    try:
        clauses = ["annee = ?"]
        params: list = [ex_cible]
        if statut in ("SUPPRIMEE", "RESTAUREE"):
            clauses.append("statut = ?")
            params.append(statut)
        terme = (recherche or "").strip().lower()
        if terme:
            clauses.append(
                """
                (
                    LOWER(libelle) LIKE ?
                    OR LOWER(motif_suppression) LIKE ?
                    OR LOWER(supprime_par) LIKE ?
                    OR LOWER(commentaire) LIKE ?
                    OR CAST(num_piece_origine AS TEXT) LIKE ?
                    OR CAST(COALESCE(num_piece_restauree, '') AS TEXT) LIKE ?
                )
                """
            )
            motif_like = f"%{terme}%"
            params.extend([motif_like] * 6)

        sql = f"""
            SELECT *
            FROM operations_supprimees
            WHERE {' AND '.join(clauses)}
            ORDER BY id_suppr DESC;
        """
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [_formater_row_operation_supprimee(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def obtenir_operation_supprimee(id_suppr: int) -> dict | None:
    """Retourne le détail complet d'une écriture supprimée par son identifiant."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM operations_supprimees WHERE id_suppr = ?;",
            (int(id_suppr),),
        ).fetchone()
        return _formater_row_operation_supprimee(row) if row else None
    finally:
        conn.close()


def restaurer_operation_supprimee(
    id_suppr: int,
) -> tuple[bool, str, dict | None]:
    """Restaure une écriture archivée avec un nouveau num_piece (Option A) et trace l'audit."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        row = cursor.execute(
            "SELECT * FROM operations_supprimees WHERE id_suppr = ?;",
            (int(id_suppr),),
        ).fetchone()
        if not row:
            conn.rollback()
            return False, f"Archive de suppression #{id_suppr} introuvable.", None

        if str(row["statut"]) == "RESTAUREE":
            conn.rollback()
            num_r = row["num_piece_restauree"]
            return (
                False,
                f"REFUS : Cette écriture a déjà été restaurée sous la pièce N°{num_r}.",
                None,
            )

        annee_op = int(row["annee"])
        if exercice_est_cloture(annee_op):
            conn.rollback()
            return (
                False,
                f"REFUS : L'exercice {annee_op} est clôturé. Restauration interdite.",
                None,
            )

        mouvements = _deserialiser_mouvements_supprimes(row["mouvements_json"])
        if len(mouvements) < 2:
            conn.rollback()
            return (
                False,
                "REFUS : L'archive ne contient pas au moins 2 lignes comptables.",
                None,
            )

        total_debit = ZERO_DECIMAL
        total_credit = ZERO_DECIMAL
        comptes_manquants: list[str] = []
        for m in mouvements:
            id_compte = str(m.get("id_compte", "")).strip()
            deb = arrondir_decimal(m.get("debit", 0.0))
            cred = arrondir_decimal(m.get("credit", 0.0))
            total_debit += deb
            total_credit += cred
            c_row = cursor.execute(
                "SELECT 1 FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
                (id_compte, annee_op),
            ).fetchone()
            if not c_row and id_compte not in comptes_manquants:
                comptes_manquants.append(id_compte)

        if comptes_manquants:
            conn.rollback()
            return (
                False,
                f"REFUS : Compte(s) inexistant(s) sur l'exercice {annee_op} : {', '.join(comptes_manquants)}.",
                None,
            )

        if not sont_equilibres(total_debit, total_credit):
            conn.rollback()
            ecart = ecart_montants(total_debit, total_credit)
            return (
                False,
                f"REFUS : Archive déséquilibrée (écart {ecart:.2f}). Restauration impossible.",
                None,
            )

        nouveau_num_piece = obtenir_prochain_num_piece(cursor, annee_op)
        agent = session.obtenir_utilisateur_actif()
        now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        cursor.execute(
            """
            INSERT INTO operations (
                annee, num_piece, date_op, libelle,
                commentaire, commentaire_important, type_op,
                cree_par, modifie_par
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                annee_op,
                nouveau_num_piece,
                str(row["date_op"]),
                str(row["libelle"]),
                str(row["commentaire"] or ""),
                int(row["commentaire_important"] or 0),
                str(row["type_op"] or "COURANTE"),
                str(row["cree_par"] or agent),
                agent,
            ),
        )
        new_id_op = int(cursor.lastrowid)

        # Résolution éventuelle du tiers système 'Divers' en repli
        row_divers = cursor.execute(
            "SELECT id_partenaire FROM repertoire_tiers WHERE est_divers = 1 LIMIT 1;"
        ).fetchone()
        id_divers = int(row_divers["id_partenaire"]) if row_divers else None
        partenaires_repli = 0

        for m in mouvements:
            id_compte = str(m["id_compte"]).strip()
            deb = float(arrondir_decimal(m.get("debit", 0.0)))
            cred = float(arrondir_decimal(m.get("credit", 0.0)))
            cursor.execute(
                """
                INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche)
                VALUES (?, ?, ?, ?, 0);
                """,
                (new_id_op, id_compte, deb, cred),
            )
            new_id_mvt = int(cursor.lastrowid)

            mp_val = m.get("moyen_paiement")
            if mp_val:
                cursor.execute(
                    """
                    INSERT INTO mouvements_moyens_paiement (id_mouvement, moyen_paiement)
                    VALUES (?, ?);
                    """,
                    (new_id_mvt, str(mp_val)),
                )

            date_ech = m.get("date_echeance")
            if date_ech:
                cursor.execute(
                    """
                    INSERT INTO mouvements_tiers (id_mouvement, date_echeance)
                    VALUES (?, ?);
                    """,
                    (new_id_mvt, str(date_ech)),
                )

            id_part = m.get("id_partenaire")
            if id_part is not None:
                part_ok = cursor.execute(
                    "SELECT 1 FROM repertoire_tiers WHERE id_partenaire = ?;",
                    (int(id_part),),
                ).fetchone()
                if part_ok:
                    cursor.execute(
                        """
                        INSERT INTO mouvements_partenaires (id_mouvement, id_partenaire)
                        VALUES (?, ?);
                        """,
                        (new_id_mvt, int(id_part)),
                    )
                elif id_divers is not None:
                    cursor.execute(
                        """
                        INSERT INTO mouvements_partenaires (id_mouvement, id_partenaire)
                        VALUES (?, ?);
                        """,
                        (new_id_mvt, id_divers),
                    )
                    partenaires_repli += 1

        cursor.execute(
            """
            UPDATE operations_supprimees
            SET statut = 'RESTAUREE',
                restaure_le = ?,
                restaure_par = ?,
                id_op_restauree = ?,
                num_piece_restauree = ?
            WHERE id_suppr = ?;
            """,
            (now_str, agent, new_id_op, nouveau_num_piece, int(id_suppr)),
        )
        conn.commit()

        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        num_orig = int(row["num_piece_origine"])
        enregistrer_audit(
            "ECRITURE",
            "RESTAURE_PIECE",
            (
                f"Restauration pièce #{num_orig} → nouvelle pièce #{nouveau_num_piece} "
                f"(id_op={new_id_op}, exercice {annee_op}) — {row['libelle']}"
            ),
            id_op=new_id_op,
            annee=annee_op,
        )

        msg = (
            f"Succès : Pièce #{num_orig} restaurée sous le nouveau N°{nouveau_num_piece}."
        )
        if partenaires_repli > 0:
            msg += f" ({partenaires_repli} partenaire(s) supprimé(s) remplacé(s) par 'Divers'.)"
        return (
            True,
            msg,
            {
                "id_op": new_id_op,
                "num_piece": nouveau_num_piece,
                "num_piece_origine": num_orig,
                "partenaires_repli": partenaires_repli,
            },
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de la restauration : {str(e)}", None
    finally:
        conn.close()


def exporter_operations_supprimees_csv(
    annee: int | None,
    chemin_csv: str,
    statut: str | None = None,
) -> tuple[bool, str]:
    """Exporte l'historique des écritures supprimées d'un exercice au format CSV (séparateur ';')."""
    lignes = lister_operations_supprimees(annee=annee, statut=statut)
    try:
        dossier = os.path.dirname(os.path.abspath(chemin_csv))
        if dossier:
            os.makedirs(dossier, exist_ok=True)
        with open(chemin_csv, mode="w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(
                [
                    "ID_SUPPR",
                    "EXERCICE",
                    "NUM_PIECE_ORIGINE",
                    "DATE_OP",
                    "LIBELLE",
                    "MONTANT_TOTAL",
                    "SUPPRIME_LE",
                    "SUPPRIME_PAR",
                    "MOTIF_SUPPRESSION",
                    "STATUT",
                    "RESTAURE_LE",
                    "RESTAURE_PAR",
                    "NUM_PIECE_RESTAUREE",
                    "NB_LIGNES",
                ]
            )
            for item in lignes:
                writer.writerow(
                    [
                        item["id_suppr"],
                        item["annee"],
                        item["num_piece_origine"],
                        item["date_op"],
                        item["libelle"],
                        f"{float(item['montant_total']):.2f}",
                        item["supprime_le"],
                        item["supprime_par"],
                        item["motif_suppression"],
                        item["statut"],
                        item.get("restaure_le") or "",
                        item.get("restaure_par") or "",
                        item.get("num_piece_restauree") or "",
                        len(item.get("mouvements", [])),
                    ]
                )
        return (
            True,
            f"Export CSV réussi ({len(lignes)} écriture(s)) : {chemin_csv}",
        )
    except Exception as e:
        return False, f"Erreur lors de l'export CSV : {str(e)}"


# === HISTORIQUE AVANT / APRÈS DES ÉCRITURES MODIFIÉES (MENU 7.3) ===


def _construire_resume_diff_mouvements(
    anciens: list[tuple[str, float, float]],
    nouveaux: list[tuple[str, float, float]],
    tot_avant: float,
    tot_apres: float,
) -> str:
    """Produit un résumé concis et lisible des changements entre deux jeux de mouvements."""
    parties: list[str] = []
    if abs(tot_avant - tot_apres) >= 0.005:
        parties.append(f"Total {tot_avant:.2f} → {tot_apres:.2f} €")
    if len(anciens) != len(nouveaux):
        parties.append(f"Lignes {len(anciens)} → {len(nouveaux)}")

    cpts_avant = {c for c, _, _ in anciens}
    cpts_apres = {c for c, _, _ in nouveaux}
    ajoutes = sorted(cpts_apres - cpts_avant)
    retires = sorted(cpts_avant - cpts_apres)
    if retires:
        parties.append("Retiré: " + ",".join(retires[:3]))
    if ajoutes:
        parties.append("Ajouté: " + ",".join(ajoutes[:3]))
    if not parties:
        parties.append("Ventilation modifiée (" + ",".join(sorted(cpts_apres)[:3]) + ")")
    return " | ".join(parties)


def _deserialiser_snapshot_modif(payload_json: str) -> dict:
    """Désérialise en toute sécurité un snapshot JSON (avant ou après)."""
    try:
        data = json.loads(payload_json or "{}")
        if isinstance(data, dict):
            data.setdefault("date_op", "")
            data.setdefault("libelle", "")
            data.setdefault("montant_total", 0.0)
            if not isinstance(data.get("mouvements"), list):
                data["mouvements"] = []
            return data
    except (TypeError, ValueError):
        pass
    return {"date_op": "", "libelle": "", "montant_total": 0.0, "mouvements": []}


def lister_modifications_operations(
    annee: int | None = None,
    type_modif: str | None = None,
    recherche: str = "",
) -> list[dict]:
    """Liste l'historique Avant/Après des écritures modifiées pour un exercice donné."""
    ex_cible = int(annee) if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    try:
        clauses = ["annee = ?"]
        params: list = [ex_cible]
        if type_modif in ("ENTETE", "MOUVEMENTS", "COMPLET"):
            clauses.append("type_modif = ?")
            params.append(type_modif)
        terme = (recherche or "").strip().lower()
        if terme:
            clauses.append(
                """
                (
                    LOWER(resume_diff) LIKE ?
                    OR LOWER(modifie_par) LIKE ?
                    OR LOWER(avant_json) LIKE ?
                    OR LOWER(apres_json) LIKE ?
                    OR CAST(num_piece AS TEXT) LIKE ?
                )
                """
            )
            motif_like = f"%{terme}%"
            params.extend([motif_like] * 5)

        where_sql = " AND ".join(clauses)
        sql = f"""
            SELECT *
            FROM operations_modifications
            WHERE {where_sql}
            ORDER BY id_modif DESC;
        """
        rows = conn.execute(sql, tuple(params)).fetchall()
        res: list[dict] = []
        for r in rows:
            d = dict(r)
            d["avant"] = _deserialiser_snapshot_modif(d.get("avant_json", "{}"))
            d["apres"] = _deserialiser_snapshot_modif(d.get("apres_json", "{}"))
            res.append(d)
        return res
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def exporter_modifications_operations_csv(
    annee: int | None,
    chemin_csv: str,
    type_modif: str | None = None,
) -> tuple[bool, str]:
    """Exporte l'historique des modifications d'écritures au format CSV (séparateur ';')."""
    lignes = lister_modifications_operations(annee=annee, type_modif=type_modif)
    try:
        dossier = os.path.dirname(os.path.abspath(chemin_csv))
        if dossier:
            os.makedirs(dossier, exist_ok=True)
        with open(chemin_csv, mode="w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(
                [
                    "ID_MODIF",
                    "EXERCICE",
                    "NUM_PIECE",
                    "TYPE_MODIF",
                    "MODIFIE_LE",
                    "MODIFIE_PAR",
                    "DATE_AVANT",
                    "DATE_APRES",
                    "LIBELLE_AVANT",
                    "LIBELLE_APRES",
                    "TOTAL_AVANT",
                    "TOTAL_APRES",
                    "RESUME_DIFF",
                ]
            )
            for it in lignes:
                av = it["avant"]
                ap = it["apres"]
                writer.writerow(
                    [
                        it["id_modif"],
                        it["annee"],
                        it["num_piece"],
                        it["type_modif"],
                        it["modifie_le"],
                        it["modifie_par"],
                        av.get("date_op", ""),
                        ap.get("date_op", ""),
                        av.get("libelle", ""),
                        ap.get("libelle", ""),
                        f"{float(av.get('montant_total', 0.0)):.2f}",
                        f"{float(ap.get('montant_total', 0.0)):.2f}",
                        it.get("resume_diff", ""),
                    ]
                )
        return (
            True,
            f"Export CSV réussi ({len(lignes)} modification(s)) : {chemin_csv}",
        )
    except Exception as e:
        return False, f"Erreur lors de l'export CSV : {str(e)}"
