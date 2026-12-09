from datetime import datetime
import sqlite3

import core.session as session
from core.bdd import DB_NAME
from utils.montants import ZERO_DECIMAL, arrondir_decimal, arrondir_montant


def _date_fr_vers_iso(date_str: str) -> str:
    """Convertit JJ/MM/AAAA en AAAA-MM-JJ pour filtrage chronologique SQL."""
    return datetime.strptime(date_str.strip(), "%d/%m/%Y").strftime("%Y-%m-%d")


def obtenir_donnees_balance(
    date_debut: str | None = None,
    date_fin: str | None = None,
    exclure_cloture: bool = False,
    annee: int | None = None,
):
    """Calcule les totaux Débit/Crédit de façon 100% étanche par exercice avec agrégation sur les lignes racines.

    Paramètres facultatifs :
    - date_debut / date_fin (JJ/MM/AAAA) : borne chronologiquement les mouvements inclus.
    - exclure_cloture (bool) : si True, exclut l'écriture de détermination du résultat (type_op='CLOTURE')
      pour consulter la balance avant détermination du résultat sur un exercice clos.
    - annee (int | None) : exercice cible (défaut : exercice actif en session).
    """
    ex_actif = session.obtenir_exercice_actif() if annee is None else int(annee)
    conditions_op = ["o.annee = ?"]
    params_op: list = [ex_actif]

    if date_debut:
        conditions_op.append(
            "(substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)) >= ?"
        )
        params_op.append(_date_fr_vers_iso(date_debut))
    if date_fin:
        conditions_op.append(
            "(substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)) <= ?"
        )
        params_op.append(_date_fr_vers_iso(date_fin))
    if exclure_cloture:
        conditions_op.append("COALESCE(o.type_op, 'COURANTE') != 'CLOTURE'")

    clause_where_op = " AND ".join(conditions_op)

    conn = sqlite3.connect(DB_NAME, timeout=10.0)
    try:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT
                p.id_compte,
                p.libelle,
                ROUND(COALESCE(SUM(m_filtre.debit), 0.0), 2) as tot_debit,
                ROUND(COALESCE(SUM(m_filtre.credit), 0.0), 2) as tot_credit,
                p.sens_naturel,
                p.est_racine
            FROM plan_de_comptes p
            LEFT JOIN (
                SELECT m.id_compte, m.debit, m.credit
                FROM mouvements m
                INNER JOIN operations o ON m.id_op = o.id_op
                WHERE {clause_where_op}
            ) AS m_filtre ON p.id_compte = m_filtre.id_compte
            WHERE p.annee = ?
            GROUP BY p.id_compte, p.libelle, p.sens_naturel, p.est_racine
            ORDER BY p.id_compte ASC;
        """,
            (*params_op, ex_actif),
        )
        lignes_brutes = cursor.fetchall()
    finally:
        conn.close()

    blocs_debit = {}
    blocs_credit = {}
    total_debit, total_credit = ZERO_DECIMAL, ZERO_DECIMAL
    total_solde_deb, total_solde_cred = ZERO_DECIMAL, ZERO_DECIMAL

    for cpt, lib, deb_brut, cred_brut, sens, est_racine in lignes_brutes:
        if est_racine == 0:
            deb_dec = arrondir_decimal(deb_brut)
            cred_dec = arrondir_decimal(cred_brut)
            total_debit += deb_dec
            total_credit += cred_dec
            for longueur in range(1, len(cpt)):
                prefixe = cpt[:longueur]
                blocs_debit[prefixe] = blocs_debit.get(prefixe, ZERO_DECIMAL) + deb_dec
                blocs_credit[prefixe] = blocs_credit.get(prefixe, ZERO_DECIMAL) + cred_dec

    lignes_balance = []
    for cpt, lib, deb_brut, cred_brut, sens, est_racine in lignes_brutes:
        if est_racine > 0:
            deb_dec = arrondir_decimal(blocs_debit.get(cpt, ZERO_DECIMAL))
            cred_dec = arrondir_decimal(blocs_credit.get(cpt, ZERO_DECIMAL))
        else:
            deb_dec = arrondir_decimal(deb_brut)
            cred_dec = arrondir_decimal(cred_brut)

        if deb_dec == ZERO_DECIMAL and cred_dec == ZERO_DECIMAL:
            continue

        solde_technique = arrondir_decimal(deb_dec - cred_dec)
        est_anormal = False

        if sens == "D":
            s_deb_dec = solde_technique if solde_technique > ZERO_DECIMAL else ZERO_DECIMAL
            s_cred_dec = abs(solde_technique) if solde_technique < ZERO_DECIMAL else ZERO_DECIMAL
            if solde_technique < ZERO_DECIMAL and est_racine == 0:
                est_anormal = True
        else:
            s_cred_dec = abs(solde_technique) if solde_technique < ZERO_DECIMAL else ZERO_DECIMAL
            s_deb_dec = solde_technique if solde_technique > ZERO_DECIMAL else ZERO_DECIMAL
            if solde_technique > ZERO_DECIMAL and est_racine == 0:
                est_anormal = True

        lignes_balance.append(
            [
                cpt,
                lib,
                arrondir_montant(deb_dec),
                arrondir_montant(cred_dec),
                arrondir_montant(s_deb_dec),
                arrondir_montant(s_cred_dec),
                est_anormal,
                est_racine,
            ]
        )

        if est_racine == 0:
            total_solde_deb += s_deb_dec
            total_solde_cred += s_cred_dec

    return lignes_balance, (
        arrondir_montant(total_debit),
        arrondir_montant(total_credit),
        arrondir_montant(total_solde_deb),
        arrondir_montant(total_solde_cred),
    )
