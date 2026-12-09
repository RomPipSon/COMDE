"""Logique métier et persistance SQLite des écritures récurrentes / abonnements mensuels."""

import calendar
import os
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import core.bdd as bdd
import core.session as session
from modules.comptabilite.journal_data import (
    chercher_libelle_compte,
    compte_est_bancaire_recense,
    creer_operation_vide,
    definir_moyen_paiement_mouvement,
    enregistrer_mouvements_operation,
    obtenir_mouvements_operation,
    supprimer_operation_et_mouvements,
)
from modules.tiers.tiers_data import (
    definir_echeance_mouvement,
    obtenir_details_tiers,
)
from modules.tiers.tiers_suivi_data import (
    compte_eligible_suivi_tiers,
    definir_partenaire_mouvement,
)

_NON_SPECIFIE = object()
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    sommer_montants_decimal,
    sont_equilibres,
)


def _parser_date_fr(date_str: str) -> date:
    """Convertit une date 'JJ/MM/AAAA' en objet date (lève ValueError si invalide)."""
    return datetime.strptime((date_str or "").strip(), "%d/%m/%Y").date()


def _date_echeance_mois(annee: int, mois: int, jour_prelevement: int) -> date:
    """Calcule la date d'échéance valide pour un mois donné (gère les mois de 28/29/30 jours)."""
    dernier_jour = calendar.monthrange(annee, mois)[1]
    jour_effectif = max(1, min(int(jour_prelevement), dernier_jour))
    return date(annee, mois, jour_effectif)


def _valider_parametres_abonnement(
    libelle: str,
    date_debut: str,
    date_fin: str | None,
    jour_prelevement: int,
    montant: float,
    compte_debit: str,
    compte_credit: str,
    annee: int,
) -> tuple[bool, str, dict]:
    """Valide les paramètres d'un abonnement mensuel avant enregistrement."""
    lib_propre = " ".join((libelle or "").split())
    if not lib_propre:
        return False, "Le libellé de l'abonnement est obligatoire.", {}

    try:
        dt_debut = _parser_date_fr(date_debut)
    except ValueError:
        return False, f"Date de début invalide ({date_debut}). Format JJ/MM/AAAA requis.", {}

    dt_fin = None
    date_fin_propre = (date_fin or "").strip()
    if date_fin_propre:
        try:
            dt_fin = _parser_date_fr(date_fin_propre)
        except ValueError:
            return False, f"Date de fin invalide ({date_fin_propre}). Format JJ/MM/AAAA requis.", {}
        if dt_fin < dt_debut:
            return False, "La date de fin ne peut pas être antérieure à la date de début.", {}

    try:
        jour_int = int(jour_prelevement)
    except (TypeError, ValueError):
        return False, "Le jour de prélèvement doit être un entier entre 1 et 31.", {}
    if not (1 <= jour_int <= 31):
        return False, "Le jour de prélèvement doit être compris entre 1 et 31.", {}

    try:
        mnt = arrondir_montant(montant)
    except ValueError:
        return False, "Montant invalide.", {}
    if mnt < 0:
        return False, "Le montant ne peut pas être négatif.", {}

    cpt_d = str(compte_debit or "").strip()
    cpt_c = str(compte_credit or "").strip()
    if not chercher_libelle_compte(cpt_d, annee=annee):
        return False, f"Compte débit '{cpt_d}' introuvable ou non imputable sur {annee}.", {}
    if not chercher_libelle_compte(cpt_c, annee=annee):
        return False, f"Compte crédit '{cpt_c}' introuvable ou non imputable sur {annee}.", {}
    if cpt_d == cpt_c:
        return False, "Les comptes débit et crédit doivent être différents.", {}

    return (
        True,
        "",
        {
            "libelle": lib_propre,
            "date_debut": dt_debut.strftime("%d/%m/%Y"),
            "date_fin": dt_fin.strftime("%d/%m/%Y") if dt_fin else None,
            "jour_prelevement": jour_int,
            "montant": mnt,
            "compte_debit": cpt_d,
            "compte_credit": cpt_c,
        },
    )


def valider_lignes_ecriture(
    lignes: list, annee: int, autoriser_zero: bool = False
) -> tuple[bool, str, list[dict], dict]:
    """Valide une liste de lignes comptables (mode Journal) pour un abonnement ou une échéance.

    Accepte des dicts {'id_compte', 'debit', 'credit'} ou des séquences [compte, debit, credit, ...].
    Retourne (ok, message, lignes_normalisees, resume).
    """
    lignes_propres: list[dict] = []
    for raw in lignes or []:
        if isinstance(raw, dict):
            cpt = str(raw.get("id_compte") or "").strip()
            deb_raw = raw.get("debit", 0.0)
            cred_raw = raw.get("credit", 0.0)
        else:
            cpt = str(raw[0] if len(raw) > 0 else "").strip()
            deb_raw = raw[1] if len(raw) > 1 else 0.0
            cred_raw = raw[2] if len(raw) > 2 else 0.0

        try:
            deb = arrondir_decimal(deb_raw or 0.0)
            cred = arrondir_decimal(cred_raw or 0.0)
        except ValueError:
            return False, "Montant invalide dans une ligne d'écriture.", [], {}

        if not cpt and deb == ZERO_DECIMAL and cred == ZERO_DECIMAL:
            continue

        if deb < ZERO_DECIMAL or cred < ZERO_DECIMAL:
            return False, "Les montants débit et crédit ne peuvent pas être négatifs.", [], {}
        if deb > ZERO_DECIMAL and cred > ZERO_DECIMAL:
            return False, f"Ligne {cpt} : impossible d'avoir un débit et un crédit simultanés.", [], {}
        if not chercher_libelle_compte(cpt, annee=annee):
            return False, f"Compte '{cpt}' introuvable ou non imputable sur {annee}.", [], {}
        if not autoriser_zero and deb == ZERO_DECIMAL and cred == ZERO_DECIMAL:
            return False, f"Ligne {cpt} : saisissez un montant au débit ou au crédit.", [], {}

        lignes_propres.append(
            {
                "ordre": len(lignes_propres),
                "id_compte": cpt,
                "debit": arrondir_montant(deb),
                "credit": arrondir_montant(cred),
            }
        )

    if len(lignes_propres) < 2:
        return False, "Une écriture comptable doit comporter au moins 2 lignes.", [], {}

    tot_deb = sommer_montants_decimal(l["debit"] for l in lignes_propres)
    tot_cred = sommer_montants_decimal(l["credit"] for l in lignes_propres)
    if not sont_equilibres(tot_deb, tot_cred):
        return (
            False,
            f"Écriture déséquilibrée (Débit {tot_deb:.2f} € ≠ Crédit {tot_cred:.2f} €).",
            [],
            {},
        )

    if not autoriser_zero and tot_deb <= ZERO_DECIMAL:
        return False, "Le total de l'écriture doit être strictement supérieur à 0.00 €.", [], {}

    debits = [l["id_compte"] for l in lignes_propres if l["debit"] > 0]
    credits = [l["id_compte"] for l in lignes_propres if l["credit"] > 0]
    if tot_deb > ZERO_DECIMAL and (not debits or not credits):
        return False, "L'écriture doit comporter au moins un débit et un crédit.", [], {}

    cpt_d = debits[0] if debits else lignes_propres[0]["id_compte"]
    cpt_c = credits[0] if credits else lignes_propres[1]["id_compte"]
    est_multi = len(lignes_propres) > 2 or len(debits) > 1 or len(credits) > 1

    return (
        True,
        "",
        lignes_propres,
        {
            "montant": arrondir_montant(tot_deb),
            "compte_debit": cpt_d,
            "compte_credit": cpt_c,
            "est_multi": est_multi,
        },
    )


def _enregistrer_lignes_abonnement(cursor, id_abonnement: int, lignes_propres: list[dict] | None):
    """Remplace les lignes multi-lignes d'un modèle d'abonnement."""
    cursor.execute(
        "DELETE FROM abonnements_lignes WHERE id_abonnement = ?;",
        (int(id_abonnement),),
    )
    if not lignes_propres:
        return
    for idx, l in enumerate(lignes_propres):
        cursor.execute(
            """
            INSERT INTO abonnements_lignes (id_abonnement, ordre, id_compte, debit, credit)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                int(id_abonnement),
                idx,
                l["id_compte"],
                arrondir_montant(l["debit"]),
                arrondir_montant(l["credit"]),
            ),
        )


def _enregistrer_lignes_echeance(cursor, id_echeance: int, lignes_propres: list[dict] | None):
    """Remplace les lignes multi-lignes d'une échéance mensuelle."""
    cursor.execute(
        "DELETE FROM abonnements_echeances_lignes WHERE id_echeance = ?;",
        (int(id_echeance),),
    )
    if not lignes_propres:
        return
    for idx, l in enumerate(lignes_propres):
        cursor.execute(
            """
            INSERT INTO abonnements_echeances_lignes (id_echeance, ordre, id_compte, debit, credit)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                int(id_echeance),
                idx,
                l["id_compte"],
                arrondir_montant(l["debit"]),
                arrondir_montant(l["credit"]),
            ),
        )


def obtenir_lignes_abonnement(id_abonnement: int, conn=None) -> list[dict]:
    """Retourne les lignes comptables du modèle d'abonnement (synthétise 2 lignes si mode simple)."""
    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT ordre, id_compte, debit, credit
            FROM abonnements_lignes
            WHERE id_abonnement = ?
            ORDER BY ordre ASC, id_ligne ASC;
            """,
            (int(id_abonnement),),
        )
        rows = cursor.fetchall()
        if rows:
            return [
                {
                    "ordre": int(r["ordre"]),
                    "id_compte": r["id_compte"],
                    "debit": arrondir_montant(r["debit"]),
                    "credit": arrondir_montant(r["credit"]),
                }
                for r in rows
            ]

        cursor.execute(
            "SELECT montant, compte_debit, compte_credit FROM abonnements WHERE id_abonnement = ?;",
            (int(id_abonnement),),
        )
        abo = cursor.fetchone()
        if not abo:
            return []
        mnt = arrondir_montant(abo["montant"])
        return [
            {"ordre": 0, "id_compte": abo["compte_debit"], "debit": mnt, "credit": 0.0},
            {"ordre": 1, "id_compte": abo["compte_credit"], "debit": 0.0, "credit": mnt},
        ]
    finally:
        if fermer_conn:
            conn.close()


def obtenir_lignes_echeance(id_echeance: int, conn=None) -> list[dict]:
    """Retourne les lignes comptables d'une échéance (synthétise 2 lignes si mode simple)."""
    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT ordre, id_compte, debit, credit
            FROM abonnements_echeances_lignes
            WHERE id_echeance = ?
            ORDER BY ordre ASC, id_ligne ASC;
            """,
            (int(id_echeance),),
        )
        rows = cursor.fetchall()
        if rows:
            return [
                {
                    "ordre": int(r["ordre"]),
                    "id_compte": r["id_compte"],
                    "debit": arrondir_montant(r["debit"]),
                    "credit": arrondir_montant(r["credit"]),
                }
                for r in rows
            ]

        cursor.execute(
            "SELECT montant, compte_debit, compte_credit FROM abonnements_echeances WHERE id_echeance = ?;",
            (int(id_echeance),),
        )
        ech = cursor.fetchone()
        if not ech:
            return []
        mnt = arrondir_montant(ech["montant"])
        return [
            {"ordre": 0, "id_compte": ech["compte_debit"], "debit": mnt, "credit": 0.0},
            {"ordre": 1, "id_compte": ech["compte_credit"], "debit": 0.0, "credit": mnt},
        ]
    finally:
        if fermer_conn:
            conn.close()


def _resumer_affichage_lignes(
    lignes: list[dict], cpt_d_defaut: str, cpt_c_defaut: str
) -> tuple[str, str, bool, int]:
    """Calcule (debit_affiche, credit_affiche, est_multi, nb_lignes) pour l'affichage tableau."""
    if not lignes:
        return cpt_d_defaut, cpt_c_defaut, False, 2

    debits = [l["id_compte"] for l in lignes if float(l["debit"]) > 0]
    credits = [l["id_compte"] for l in lignes if float(l["credit"]) > 0]
    est_multi = len(lignes) > 2 or len(debits) > 1 or len(credits) > 1

    if debits:
        deb_aff = "MULTI" if len(debits) > 1 else debits[0]
    else:
        deb_aff = "MULTI" if est_multi else cpt_d_defaut

    if credits:
        cred_aff = "MULTI" if len(credits) > 1 else credits[0]
    else:
        cred_aff = "MULTI" if est_multi else cpt_c_defaut

    return deb_aff, cred_aff, est_multi, len(lignes)


def generer_echeances_exercice(
    id_abonnement: int, annee: int | None = None, conn=None
) -> int:
    """Génère la trame mensuelle manquante d'un abonnement pour l'exercice donné.

    Ne remplace jamais une échéance déjà existante (grâce à INSERT OR IGNORE).
    Retourne le nombre de lignes nouvellement créées.
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return 0

    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "SELECT * FROM abonnements WHERE id_abonnement = ?;",
            (int(id_abonnement),),
        )
        abo = cursor.fetchone()
        if not abo:
            return 0

        dt_debut = _parser_date_fr(abo["date_debut"])
        dt_fin = _parser_date_fr(abo["date_fin"]) if abo["date_fin"] else None

        # Vérifie si l'abonnement est piloté par un plan pluriannuel (ex. import XML d'emprunt)
        cursor.execute(
            """
            SELECT 1 FROM abonnements_plan_pluriannuel
            WHERE id_abonnement = ?
            LIMIT 1;
            """,
            (int(id_abonnement),),
        )
        a_plan_pluriannuel = cursor.fetchone() is not None

        if a_plan_pluriannuel:
            cursor.execute(
                """
                SELECT mois, date_echeance, libelle, ordre, id_compte, debit, credit
                FROM abonnements_plan_pluriannuel
                WHERE id_abonnement = ? AND annee = ?
                ORDER BY mois ASC, ordre ASC, id_plan_ligne ASC;
                """,
                (int(id_abonnement), ex_cible),
            )
            rows_pluri = cursor.fetchall()
            if not rows_pluri:
                return 0

            # Regroupement par mois
            par_mois: dict[int, dict] = {}
            for rp in rows_pluri:
                m_int = int(rp["mois"])
                if m_int not in par_mois:
                    par_mois[m_int] = {
                        "date_echeance": rp["date_echeance"],
                        "libelle": (rp["libelle"] or "").strip(),
                        "lignes": [],
                    }
                par_mois[m_int]["lignes"].append(
                    {
                        "ordre": int(rp["ordre"]),
                        "id_compte": rp["id_compte"],
                        "debit": arrondir_montant(rp["debit"]),
                        "credit": arrondir_montant(rp["credit"]),
                    }
                )

            nb_creees = 0
            for mois in sorted(par_mois.keys()):
                bloc = par_mois[mois]
                dt_ech = _parser_date_fr(bloc["date_echeance"])
                if dt_ech < dt_debut:
                    continue
                if dt_fin is not None and dt_ech > dt_fin:
                    continue

                lignes_m = bloc["lignes"]
                tot_deb = sommer_montants_decimal(l["debit"] for l in lignes_m)
                cpt_deb = next(
                    (l["id_compte"] for l in lignes_m if arrondir_decimal(l["debit"]) > ZERO_DECIMAL),
                    abo["compte_debit"],
                )
                cpt_cred = next(
                    (l["id_compte"] for l in lignes_m if arrondir_decimal(l["credit"]) > ZERO_DECIMAL),
                    abo["compte_credit"],
                )
                lib_mois = bloc["libelle"] or f"{abo['libelle']} ({mois:02d}/{ex_cible})"

                cursor.execute(
                    """
                    INSERT OR IGNORE INTO abonnements_echeances
                    (id_abonnement, annee, mois, date_echeance, libelle, montant, compte_debit, compte_credit, statut, id_op)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'A_VENIR', NULL);
                    """,
                    (
                        int(id_abonnement),
                        ex_cible,
                        mois,
                        dt_ech.strftime("%d/%m/%Y"),
                        lib_mois,
                        arrondir_montant(tot_deb),
                        cpt_deb,
                        cpt_cred,
                    ),
                )
                if cursor.rowcount > 0:
                    nb_creees += 1
                    id_ech_new = int(cursor.lastrowid)
                    _enregistrer_lignes_echeance(cursor, id_ech_new, lignes_m)

            if fermer_conn:
                conn.commit()
            return nb_creees

        # Récupère les éventuelles lignes multi-lignes du modèle d'abonnement
        cursor.execute(
            """
            SELECT ordre, id_compte, debit, credit
            FROM abonnements_lignes
            WHERE id_abonnement = ?
            ORDER BY ordre ASC, id_ligne ASC;
            """,
            (int(id_abonnement),),
        )
        lignes_modele = [dict(r) for r in cursor.fetchall()]

        nb_creees = 0
        for mois in range(1, 13):
            dt_ech = _date_echeance_mois(ex_cible, mois, int(abo["jour_prelevement"]))
            if dt_ech < dt_debut:
                continue
            if dt_fin is not None and dt_ech > dt_fin:
                continue

            lib_mois = f"{abo['libelle']} ({mois:02d}/{ex_cible})"
            cursor.execute(
                """
                INSERT OR IGNORE INTO abonnements_echeances
                (id_abonnement, annee, mois, date_echeance, libelle, montant, compte_debit, compte_credit, statut, id_op)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'A_VENIR', NULL);
                """,
                (
                    int(id_abonnement),
                    ex_cible,
                    mois,
                    dt_ech.strftime("%d/%m/%Y"),
                    lib_mois,
                    arrondir_montant(abo["montant"]),
                    abo["compte_debit"],
                    abo["compte_credit"],
                ),
            )
            if cursor.rowcount > 0:
                nb_creees += 1
                if lignes_modele:
                    id_ech_new = int(cursor.lastrowid)
                    _enregistrer_lignes_echeance(cursor, id_ech_new, lignes_modele)

        if fermer_conn:
            conn.commit()
        return nb_creees
    finally:
        if fermer_conn:
            conn.close()


def synchroniser_echeances_exercice(annee: int | None = None) -> int:
    """Génère les échéances manquantes de tous les abonnements actifs pour l'exercice."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return 0

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id_abonnement FROM abonnements WHERE actif = 1;")
        ids = [int(r["id_abonnement"]) for r in cursor.fetchall()]
        total = 0
        for id_abo in ids:
            total += generer_echeances_exercice(id_abo, ex_cible, conn=conn)
        conn.commit()
        return total


def creer_abonnement(
    libelle: str,
    date_debut: str,
    date_fin: str | None,
    jour_prelevement: int,
    montant: float,
    compte_debit: str,
    compte_credit: str,
    moyen_paiement: str = "Prélèvement",
    annee: int | None = None,
    lignes: list | None = None,
    id_partenaire: int | None = None,
) -> tuple[bool, str, int | None]:
    """Crée un abonnement mensuel (2 lignes ou multi-lignes) et génère sa trame pour l'exercice."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé.", None

    lignes_propres = None
    if lignes is not None:
        ok_l, msg_l, lignes_propres, resume_l = valider_lignes_ecriture(
            lignes, ex_cible, autoriser_zero=False
        )
        if not ok_l:
            return False, msg_l, None
        montant = resume_l["montant"]
        compte_debit = resume_l["compte_debit"]
        compte_credit = resume_l["compte_credit"]

    ok_val, msg_val, data = _valider_parametres_abonnement(
        libelle,
        date_debut,
        date_fin,
        jour_prelevement,
        montant,
        compte_debit,
        compte_credit,
        ex_cible,
    )
    if not ok_val:
        return False, msg_val, None

    mp_propre = (moyen_paiement or "Prélèvement").strip() or "Prélèvement"

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            cursor.execute(
                """
                INSERT INTO abonnements
                (libelle, date_debut, date_fin, jour_prelevement, montant, compte_debit, compte_credit, moyen_paiement, actif, id_partenaire)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?);
                """,
                (
                    data["libelle"],
                    data["date_debut"],
                    data["date_fin"],
                    data["jour_prelevement"],
                    data["montant"],
                    data["compte_debit"],
                    data["compte_credit"],
                    mp_propre,
                    int(id_partenaire) if id_partenaire is not None else None,
                ),
            )
            new_id = int(cursor.lastrowid)
            if lignes_propres and len(lignes_propres) > 2:
                _enregistrer_lignes_abonnement(cursor, new_id, lignes_propres)
            nb_gen = generer_echeances_exercice(new_id, ex_cible, conn=conn)
            conn.commit()
            from modules.utilisateurs.utilisateurs_data import enregistrer_audit

            enregistrer_audit(
                "ABONNEMENT",
                "CREATION_ABO",
                f"Abonnement #{new_id} '{data['libelle']}' ({nb_gen} échéance(s))",
                annee=ex_cible,
            )
            return (
                True,
                f"Abonnement '{data['libelle']}' créé ({nb_gen} échéance(s) générée(s) pour {ex_cible}).",
                new_id,
            )
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de la création : {exc}", None


def modifier_abonnement(
    id_abonnement: int,
    libelle: str,
    date_debut: str,
    date_fin: str | None,
    jour_prelevement: int,
    montant: float,
    compte_debit: str,
    compte_credit: str,
    moyen_paiement: str = "Prélèvement",
    annee: int | None = None,
    lignes: list | None = None,
    propager_a_venir: bool = True,
    id_partenaire=_NON_SPECIFIE,
) -> tuple[bool, str]:
    """Modifie un abonnement et propage (optionnellement) les changements aux échéances A_VENIR."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    lignes_propres = None
    if lignes is not None:
        ok_l, msg_l, lignes_propres, resume_l = valider_lignes_ecriture(
            lignes, ex_cible, autoriser_zero=False
        )
        if not ok_l:
            return False, msg_l
        montant = resume_l["montant"]
        compte_debit = resume_l["compte_debit"]
        compte_credit = resume_l["compte_credit"]

    ok_val, msg_val, data = _valider_parametres_abonnement(
        libelle,
        date_debut,
        date_fin,
        jour_prelevement,
        montant,
        compte_debit,
        compte_credit,
        ex_cible,
    )
    if not ok_val:
        return False, msg_val

    mp_propre = (moyen_paiement or "Prélèvement").strip() or "Prélèvement"
    dt_debut = _parser_date_fr(data["date_debut"])
    dt_fin = _parser_date_fr(data["date_fin"]) if data["date_fin"] else None

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            cursor.execute(
                "SELECT * FROM abonnements WHERE id_abonnement = ?;",
                (int(id_abonnement),),
            )
            abo_avant = cursor.fetchone()
            if not abo_avant:
                conn.rollback()
                return False, "Abonnement introuvable."

            id_part_final = (
                abo_avant["id_partenaire"]
                if id_partenaire is _NON_SPECIFIE
                else (int(id_partenaire) if id_partenaire is not None else None)
            )
            cursor.execute(
                """
                UPDATE abonnements
                SET libelle = ?, date_debut = ?, date_fin = ?, jour_prelevement = ?,
                    montant = ?, compte_debit = ?, compte_credit = ?, moyen_paiement = ?,
                    id_partenaire = ?
                WHERE id_abonnement = ?;
                """,
                (
                    data["libelle"],
                    data["date_debut"],
                    data["date_fin"],
                    data["jour_prelevement"],
                    data["montant"],
                    data["compte_debit"],
                    data["compte_credit"],
                    mp_propre,
                    id_part_final,
                    int(id_abonnement),
                ),
            )

            # Mise à jour des lignes multi-lignes du modèle si fournies
            if lignes_propres is not None:
                if len(lignes_propres) > 2:
                    _enregistrer_lignes_abonnement(cursor, int(id_abonnement), lignes_propres)
                else:
                    _enregistrer_lignes_abonnement(cursor, int(id_abonnement), None)
            else:
                # Si l'utilisateur a modifié montant/comptes en mode simple, on quitte le mode multi
                changement_comptable = (
                    abs(arrondir_montant(abo_avant["montant"]) - data["montant"]) >= 0.005
                    or abo_avant["compte_debit"] != data["compte_debit"]
                    or abo_avant["compte_credit"] != data["compte_credit"]
                )
                if changement_comptable:
                    _enregistrer_lignes_abonnement(cursor, int(id_abonnement), None)

            # Charge les lignes du modèle finales pour éventuelle propagation
            cursor.execute(
                """
                SELECT ordre, id_compte, debit, credit
                FROM abonnements_lignes
                WHERE id_abonnement = ?
                ORDER BY ordre ASC, id_ligne ASC;
                """,
                (int(id_abonnement),),
            )
            lignes_modele_final = [dict(r) for r in cursor.fetchall()]

            # Traitement des échéances encore A_VENIR sur l'exercice actif
            cursor.execute(
                """
                SELECT id_echeance, mois FROM abonnements_echeances
                WHERE id_abonnement = ? AND annee = ? AND statut = 'A_VENIR';
                """,
                (int(id_abonnement), ex_cible),
            )
            for row_e in cursor.fetchall():
                dt_ech = _date_echeance_mois(
                    ex_cible, int(row_e["mois"]), data["jour_prelevement"]
                )
                if dt_ech < dt_debut or (dt_fin is not None and dt_ech > dt_fin):
                    cursor.execute(
                        "DELETE FROM abonnements_echeances WHERE id_echeance = ?;",
                        (int(row_e["id_echeance"]),),
                    )
                elif propager_a_venir:
                    cursor.execute(
                        """
                        UPDATE abonnements_echeances
                        SET date_echeance = ?, libelle = ?, montant = ?,
                            compte_debit = ?, compte_credit = ?
                        WHERE id_echeance = ?;
                        """,
                        (
                            dt_ech.strftime("%d/%m/%Y"),
                            f"{data['libelle']} ({int(row_e['mois']):02d}/{ex_cible})",
                            data["montant"],
                            data["compte_debit"],
                            data["compte_credit"],
                            int(row_e["id_echeance"]),
                        ),
                    )
                    _enregistrer_lignes_echeance(
                        cursor,
                        int(row_e["id_echeance"]),
                        lignes_modele_final if lignes_modele_final else None,
                    )

            generer_echeances_exercice(int(id_abonnement), ex_cible, conn=conn)
            conn.commit()
            suffixe = (
                " (échéances À VENIR mises à jour)"
                if propager_a_venir
                else " (échéances À VENIR existantes préservées)"
            )
            return True, f"Abonnement '{data['libelle']}' mis à jour{suffixe}."
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de la modification : {exc}"


def modifier_lignes_abonnement(
    id_abonnement: int,
    lignes: list,
    annee: int | None = None,
    propager_a_venir: bool = True,
) -> tuple[bool, str]:
    """Met à jour la trame comptable (mode Journal multi-lignes) d'un abonnement existant."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM abonnements WHERE id_abonnement = ?;",
            (int(id_abonnement),),
        )
        abo = cursor.fetchone()
        if not abo:
            return False, "Abonnement introuvable."
        abo_d = dict(abo)

    return modifier_abonnement(
        id_abonnement=int(id_abonnement),
        libelle=abo_d["libelle"],
        date_debut=abo_d["date_debut"],
        date_fin=abo_d["date_fin"],
        jour_prelevement=int(abo_d["jour_prelevement"]),
        montant=float(abo_d["montant"]),
        compte_debit=abo_d["compte_debit"],
        compte_credit=abo_d["compte_credit"],
        moyen_paiement=abo_d.get("moyen_paiement") or "Prélèvement",
        annee=ex_cible,
        lignes=lignes,
        propager_a_venir=propager_a_venir,
    )


def arreter_abonnement(
    id_abonnement: int, date_arret: str, annee: int | None = None
) -> tuple[bool, str]:
    """Arrête un abonnement en cours d'année : fixe date_fin, désactive et supprime les A_VENIR postérieures."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    try:
        dt_arret = _parser_date_fr(date_arret)
    except ValueError:
        return False, f"Date d'arrêt invalide ({date_arret}). Format JJ/MM/AAAA requis."

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            cursor.execute(
                "SELECT libelle, date_debut FROM abonnements WHERE id_abonnement = ?;",
                (int(id_abonnement),),
            )
            abo = cursor.fetchone()
            if not abo:
                conn.rollback()
                return False, "Abonnement introuvable."

            dt_debut = _parser_date_fr(abo["date_debut"])
            if dt_arret < dt_debut:
                conn.rollback()
                return False, "La date d'arrêt ne peut pas être antérieure à la date de début."

            cursor.execute(
                "UPDATE abonnements SET date_fin = ?, actif = 0 WHERE id_abonnement = ?;",
                (dt_arret.strftime("%d/%m/%Y"), int(id_abonnement)),
            )

            cursor.execute(
                """
                SELECT id_echeance, date_echeance FROM abonnements_echeances
                WHERE id_abonnement = ? AND statut = 'A_VENIR';
                """,
                (int(id_abonnement),),
            )
            nb_suppr = 0
            for row_e in cursor.fetchall():
                try:
                    if _parser_date_fr(row_e["date_echeance"]) > dt_arret:
                        cursor.execute(
                            "DELETE FROM abonnements_echeances WHERE id_echeance = ?;",
                            (int(row_e["id_echeance"]),),
                        )
                        nb_suppr += 1
                except ValueError:
                    continue

            conn.commit()
            return (
                True,
                f"Abonnement '{abo['libelle']}' arrêté au {dt_arret.strftime('%d/%m/%Y')} ({nb_suppr} échéance(s) future(s) supprimée(s)).",
            )
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de l'arrêt : {exc}"


def supprimer_abonnement(id_abonnement: int) -> tuple[bool, str]:
    """Supprime un abonnement s'il ne possède aucune échéance déjà comptabilisée."""
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            cursor.execute(
                "SELECT libelle FROM abonnements WHERE id_abonnement = ?;",
                (int(id_abonnement),),
            )
            abo = cursor.fetchone()
            if not abo:
                conn.rollback()
                return False, "Abonnement introuvable."

            cursor.execute(
                """
                SELECT COUNT(*) AS nb FROM abonnements_echeances
                WHERE id_abonnement = ? AND statut = 'COMPTABILISEE';
                """,
                (int(id_abonnement),),
            )
            if int(cursor.fetchone()["nb"]) > 0:
                conn.rollback()
                return (
                    False,
                    "Suppression impossible : des échéances sont déjà comptabilisées. Utilisez [X] Arrêter.",
                )

            cursor.execute(
                "DELETE FROM abonnements WHERE id_abonnement = ?;",
                (int(id_abonnement),),
            )
            conn.commit()
            return True, f"Abonnement '{abo['libelle']}' supprimé."
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de la suppression : {exc}"


def lister_abonnements(
    annee: int | None = None, inclure_inactifs: bool = True
) -> list[dict]:
    """Liste tous les abonnements avec leurs compteurs d'échéances et indicateurs multi-lignes."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    filtre_actif = "" if inclure_inactifs else "WHERE a.actif = 1"

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT
                a.*,
                rt.nom AS nom_partenaire,
                COALESCE(SUM(CASE WHEN e.annee = ? AND e.statut = 'A_VENIR' AND e.montant > 0 THEN 1 ELSE 0 END), 0) AS nb_a_venir,
                COALESCE(SUM(CASE WHEN e.annee = ? AND e.statut = 'COMPTABILISEE' THEN 1 ELSE 0 END), 0) AS nb_comptabilisees,
                COALESCE(SUM(CASE WHEN e.annee = ? THEN 1 ELSE 0 END), 0) AS nb_total_ex
            FROM abonnements a
            LEFT JOIN repertoire_tiers rt ON a.id_partenaire = rt.id_partenaire
            LEFT JOIN abonnements_echeances e ON a.id_abonnement = e.id_abonnement
            {filtre_actif}
            GROUP BY a.id_abonnement
            ORDER BY a.actif DESC, a.libelle ASC;
            """,
            (ex_cible, ex_cible, ex_cible),
        )
        abos = [dict(r) for r in cursor.fetchall()]

        # Chargement en une passe des lignes multi-lignes par abonnement
        lignes_par_abo: dict[int, list[dict]] = {}
        stats_pluri: dict[int, dict] = {}
        if abos:
            cursor.execute(
                """
                SELECT id_abonnement, ordre, id_compte, debit, credit
                FROM abonnements_lignes
                ORDER BY id_abonnement ASC, ordre ASC, id_ligne ASC;
                """
            )
            for rl in cursor.fetchall():
                id_a = int(rl["id_abonnement"])
                lignes_par_abo.setdefault(id_a, []).append(dict(rl))

            cursor.execute(
                """
                SELECT
                    id_abonnement,
                    COUNT(DISTINCT (annee * 100 + mois)) AS nb_ech,
                    MIN(annee) AS annee_min,
                    MAX(annee) AS annee_max
                FROM abonnements_plan_pluriannuel
                GROUP BY id_abonnement;
                """
            )
            for rp in cursor.fetchall():
                stats_pluri[int(rp["id_abonnement"])] = {
                    "nb_ech": int(rp["nb_ech"]),
                    "annee_min": int(rp["annee_min"]),
                    "annee_max": int(rp["annee_max"]),
                }

        for ab in abos:
            id_a = int(ab["id_abonnement"])
            lignes_a = lignes_par_abo.get(id_a, [])
            deb_aff, cred_aff, est_multi, nb_l = _resumer_affichage_lignes(
                lignes_a, ab["compte_debit"], ab["compte_credit"]
            )
            ab["debit_affiche"] = deb_aff
            ab["credit_affiche"] = cred_aff
            ab["est_multi"] = est_multi
            ab["nb_lignes"] = nb_l
            st_p = stats_pluri.get(id_a)
            ab["nb_plan_pluriannuel"] = st_p["nb_ech"] if st_p else 0
            ab["plan_annee_min"] = st_p["annee_min"] if st_p else None
            ab["plan_annee_max"] = st_p["annee_max"] if st_p else None
            ab["commentaire"] = str(ab.get("commentaire") or "")

        return abos


def enregistrer_commentaire_abonnement(
    id_abonnement: int, commentaire: str
) -> tuple[bool, str]:
    """Enregistre ou efface le commentaire (note libre) associé à un modèle d'abonnement."""
    comm_propre = " ".join((commentaire or "").replace("\r", " ").replace("\n", " ").split())
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT libelle FROM abonnements WHERE id_abonnement = ?;",
            (int(id_abonnement),),
        ).fetchone()
        if not row:
            return False, f"Abonnement #{id_abonnement} introuvable."
        cursor.execute(
            "UPDATE abonnements SET commentaire = ? WHERE id_abonnement = ?;",
            (comm_propre, int(id_abonnement)),
        )
        conn.commit()
        lib_abo = str(row["libelle"])

    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "ABONNEMENT",
        "MAJ_NOTE_ABO",
        (
            f"Note mise à jour sur '{lib_abo}' : {comm_propre[:120]}"
            if comm_propre
            else f"Note effacée sur '{lib_abo}'"
        ),
    )
    if comm_propre:
        return True, f"Note enregistrée sur '{lib_abo}'."
    return True, f"Note effacée sur '{lib_abo}'."


def lister_echeances_abonnement(
    id_abonnement: int, annee: int | None = None
) -> list[dict]:
    """Retourne le tableau complet des échéances d'un abonnement pour l'exercice donné."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                e.*,
                o.num_piece
            FROM abonnements_echeances e
            LEFT JOIN operations o ON e.id_op = o.id_op
            WHERE e.id_abonnement = ? AND e.annee = ?
            ORDER BY e.mois ASC;
            """,
            (int(id_abonnement), ex_cible),
        )
        echs = [dict(r) for r in cursor.fetchall()]

        lignes_par_ech: dict[int, list[dict]] = {}
        if echs:
            ids_e = [int(e["id_echeance"]) for e in echs]
            placeholders = ",".join("?" for _ in ids_e)
            cursor.execute(
                f"""
                SELECT id_echeance, ordre, id_compte, debit, credit
                FROM abonnements_echeances_lignes
                WHERE id_echeance IN ({placeholders})
                ORDER BY id_echeance ASC, ordre ASC, id_ligne ASC;
                """,
                ids_e,
            )
            for rl in cursor.fetchall():
                id_e = int(rl["id_echeance"])
                lignes_par_ech.setdefault(id_e, []).append(dict(rl))

        for ec in echs:
            lignes_e = lignes_par_ech.get(int(ec["id_echeance"]), [])
            deb_aff, cred_aff, est_multi, nb_l = _resumer_affichage_lignes(
                lignes_e, ec["compte_debit"], ec["compte_credit"]
            )
            ec["debit_affiche"] = deb_aff
            ec["credit_affiche"] = cred_aff
            ec["est_multi"] = est_multi
            ec["nb_lignes"] = nb_l

        return echs


def modifier_echeance(
    id_echeance: int,
    date_echeance: str,
    libelle: str,
    montant: float,
    compte_debit: str,
    compte_credit: str,
    lignes: list | None = None,
) -> tuple[bool, str]:
    """Modifie librement une ligne d'échéance A_VENIR (mode 2 lignes ou mode Journal multi-lignes)."""
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            cursor.execute(
                "SELECT * FROM abonnements_echeances WHERE id_echeance = ?;",
                (int(id_echeance),),
            )
            ech = cursor.fetchone()
            if not ech:
                conn.rollback()
                return False, "Échéance introuvable."

            ex_ech = int(ech["annee"])
            if bdd.exercice_est_cloture(ex_ech):
                conn.rollback()
                return False, f"REFUS : L'exercice {ex_ech} est clôturé."
            if ech["statut"] == "COMPTABILISEE":
                conn.rollback()
                return False, "Impossible de modifier une échéance déjà comptabilisée au journal."

            try:
                dt_ech = _parser_date_fr(date_echeance)
            except ValueError:
                conn.rollback()
                return False, f"Date invalide ({date_echeance}). Format JJ/MM/AAAA requis."
            if dt_ech.year != ex_ech:
                conn.rollback()
                return False, f"La date doit appartenir à l'exercice {ex_ech}."

            lib_propre = " ".join((libelle or "").split())
            if not lib_propre:
                conn.rollback()
                return False, "Le libellé de l'échéance est obligatoire."

            lignes_propres = None
            if lignes is not None:
                ok_l, msg_l, lignes_propres, resume_l = valider_lignes_ecriture(
                    lignes, ex_ech, autoriser_zero=True
                )
                if not ok_l:
                    conn.rollback()
                    return False, msg_l
                mnt = resume_l["montant"]
                cpt_d = resume_l["compte_debit"]
                cpt_c = resume_l["compte_credit"]
            else:
                try:
                    mnt = arrondir_montant(montant)
                except ValueError:
                    conn.rollback()
                    return False, "Montant invalide."
                if mnt < 0:
                    conn.rollback()
                    return False, "Le montant ne peut pas être négatif."

                cpt_d = str(compte_debit or "").strip()
                cpt_c = str(compte_credit or "").strip()
                if not chercher_libelle_compte(cpt_d, annee=ex_ech):
                    conn.rollback()
                    return False, f"Compte débit '{cpt_d}' invalide sur {ex_ech}."
                if not chercher_libelle_compte(cpt_c, annee=ex_ech):
                    conn.rollback()
                    return False, f"Compte crédit '{cpt_c}' invalide sur {ex_ech}."
                if cpt_d == cpt_c:
                    conn.rollback()
                    return False, "Les comptes débit et crédit doivent être différents."

            cursor.execute(
                """
                UPDATE abonnements_echeances
                SET date_echeance = ?, libelle = ?, montant = ?,
                    compte_debit = ?, compte_credit = ?
                WHERE id_echeance = ?;
                """,
                (
                    dt_ech.strftime("%d/%m/%Y"),
                    lib_propre,
                    mnt,
                    cpt_d,
                    cpt_c,
                    int(id_echeance),
                ),
            )

            if lignes_propres is not None:
                if len(lignes_propres) > 2:
                    _enregistrer_lignes_echeance(cursor, int(id_echeance), lignes_propres)
                else:
                    _enregistrer_lignes_echeance(cursor, int(id_echeance), None)
            elif mnt <= 0.0:
                # Neutralisation à 0.00 € : on conserve la structure des comptes multi-lignes si présente
                cursor.execute(
                    """
                    UPDATE abonnements_echeances_lignes
                    SET debit = 0.0, credit = 0.0
                    WHERE id_echeance = ?;
                    """,
                    (int(id_echeance),),
                )
            else:
                # Édition simple 2 lignes : on supprime d'éventuelles lignes multi-lignes obsolètes
                _enregistrer_lignes_echeance(cursor, int(id_echeance), None)

            conn.commit()
            return True, "Échéance mise à jour."
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de la modification : {exc}"


def comptabiliser_echeance(
    id_echeance: int, date_effective: str | None = None
) -> tuple[bool, str, int | None]:
    """Enregistre en vraie comptabilité une échéance A_VENIR (2 lignes ou multi-lignes)."""
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT e.*, a.moyen_paiement, a.id_partenaire
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON e.id_abonnement = a.id_abonnement
            WHERE e.id_echeance = ?;
            """,
            (int(id_echeance),),
        )
        ech = cursor.fetchone()
        if not ech:
            return False, "Échéance introuvable.", None
        ech_dict = dict(ech)
        lignes_ech = obtenir_lignes_echeance(int(id_echeance), conn=conn)

    ex_ech = int(ech_dict["annee"])
    if bdd.exercice_est_cloture(ex_ech):
        return False, f"REFUS : L'exercice {ex_ech} est clôturé.", None
    if ech_dict["statut"] == "COMPTABILISEE":
        return False, "Cette échéance est déjà comptabilisée.", ech_dict["id_op"]

    mnt = arrondir_montant(ech_dict["montant"])
    if mnt <= 0:
        return False, "Échéance à 0.00 € : aucune écriture comptable à générer.", None

    lignes_actives = [
        [l["id_compte"], arrondir_montant(l["debit"]), arrondir_montant(l["credit"]), "", None]
        for l in lignes_ech
        if arrondir_montant(l["debit"]) > 0 or arrondir_montant(l["credit"]) > 0
    ]
    if len(lignes_actives) < 2:
        return False, "Échéance incomplète : au moins 2 lignes comptables sont requises.", None

    date_op = (date_effective or ech_dict["date_echeance"]).strip()
    ok_op, msg_op, id_op = creer_operation_vide(ex_ech, date_op, ech_dict["libelle"])
    if not ok_op or id_op is None:
        return False, msg_op, None

    ok_mvt, msg_mvt = enregistrer_mouvements_operation(id_op, lignes_actives)
    if not ok_mvt:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, msg_mvt, None

    # Enrichissements automatiques : moyen de paiement (banque), date d'échéance (tiers cl. 4) et tiers suivi (cl. 4/6/7)
    mvts_crees = obtenir_mouvements_operation(id_op)
    mp_abo = (ech_dict.get("moyen_paiement") or "Prélèvement").strip()
    id_part_abo = ech_dict.get("id_partenaire")
    for m in mvts_crees:
        cpt_m = str(m[0]).strip()
        id_mvt = int(m[4])
        if compte_est_bancaire_recense(cpt_m) and mp_abo:
            definir_moyen_paiement_mouvement(id_mvt, mp_abo)
        if cpt_m.startswith("4") and obtenir_details_tiers(cpt_m) is not None:
            definir_echeance_mouvement(id_mvt, ech_dict["date_echeance"])
        if id_part_abo is not None and compte_eligible_suivi_tiers(cpt_m):
            definir_partenaire_mouvement(id_mvt, int(id_part_abo))

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE abonnements_echeances
            SET statut = 'COMPTABILISEE', id_op = ?
            WHERE id_echeance = ?;
            """,
            (id_op, int(id_echeance)),
        )
        conn.commit()

    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "ABONNEMENT",
        "COMPTA_ECHEANCE",
        f"Échéance '{ech_dict['libelle']}' ({ech_dict['date_echeance']})",
        id_op=id_op,
        annee=int(ech_dict["annee"]),
    )
    return True, f"Échéance '{ech_dict['libelle']}' comptabilisée au journal.", id_op


def lister_echeances_echues(
    annee: int | None = None, date_reference: date | None = None
) -> list[dict]:
    """Retourne les échéances A_VENIR (montant > 0) dont la date est <= date_reference."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    dt_ref = (
        date_reference
        if date_reference is not None
        else session.obtenir_date_du_jour()
    )

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT e.*, a.libelle AS libelle_abonnement, a.moyen_paiement
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON e.id_abonnement = a.id_abonnement
            WHERE e.annee = ? AND e.statut = 'A_VENIR' AND e.montant > 0
            ORDER BY e.mois ASC, e.id_echeance ASC;
            """,
            (ex_cible,),
        )
        echues = []
        for r in cursor.fetchall():
            d = dict(r)
            try:
                if _parser_date_fr(d["date_echeance"]) <= dt_ref:
                    echues.append(d)
            except ValueError:
                continue
        return echues


def comptabiliser_echeances_echues(
    annee: int | None = None, date_reference: date | None = None
) -> tuple[bool, str, int]:
    """Comptabilise toutes les échéances échues (montant > 0) sur l'exercice."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé.", 0

    echues = lister_echeances_echues(ex_cible, date_reference=date_reference)
    if not echues:
        return True, "Aucune échéance d'abonnement échue à comptabiliser.", 0

    nb_ok = 0
    dernier_err = ""
    for e in echues:
        ok, msg, _ = comptabiliser_echeance(int(e["id_echeance"]))
        if ok:
            nb_ok += 1
        else:
            dernier_err = msg

    if nb_ok == 0:
        return False, dernier_err or "Aucune échéance n'a pu être comptabilisée.", 0
    return True, f"{nb_ok} échéance(s) d'abonnement comptabilisée(s) au journal.", nb_ok


def lister_echeances_a_venir_exercice(annee: int | None = None) -> list[dict]:
    """Liste toutes les échéances A_VENIR (montant > 0) de l'exercice (utilisé par la Passe 4 Banque)."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT e.*, a.libelle AS libelle_abonnement, a.moyen_paiement
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON e.id_abonnement = a.id_abonnement
            WHERE e.annee = ? AND e.statut = 'A_VENIR' AND e.montant > 0
            ORDER BY e.mois ASC, e.id_echeance ASC;
            """,
            (ex_cible,),
        )
        return [dict(r) for r in cursor.fetchall()]


# ==============================================================================
# IMPORT XML GÉNÉRIQUE D'ÉCHÉANCIERS PLURIANNUELS (EMPRUNTS, LEASING, ETC.)
# ==============================================================================

MOYENS_PAIEMENT_XML_VALIDES = {
    "Carte bancaire",
    "Virement",
    "Prélèvement",
    "Chèque",
    "Autres",
    "Non renseigné",
}


def obtenir_premier_exercice_non_cloture(conn=None) -> int:
    """Retourne l'année du premier exercice non clôturé (repli sur l'exercice actif)."""
    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT MIN(annee) AS min_an FROM exercices WHERE est_cloture = 0;"
        )
        row = cursor.fetchone()
        if row and row["min_an"] is not None:
            return int(row["min_an"])
        return int(session.obtenir_exercice_actif())
    finally:
        if fermer_conn:
            conn.close()


def _parser_montant_xml(valeur_str: str | None) -> Decimal:
    """Convertit une chaîne numérique XML ('.' ou ',', espaces tolérés) en Decimal arrondi."""
    if valeur_str is None:
        return ZERO_DECIMAL
    propre = (
        str(valeur_str)
        .replace("\u00a0", "")
        .replace(" ", "")
        .replace("€", "")
        .replace(",", ".")
        .strip()
    )
    if not propre:
        return ZERO_DECIMAL
    try:
        val = Decimal(propre)
    except InvalidOperation as exc:
        raise ValueError(f"Montant invalide '{valeur_str}'.") from exc
    if val < ZERO_DECIMAL:
        raise ValueError(f"Montant négatif interdit : '{valeur_str}'.")
    return arrondir_decimal(val)


def _resoudre_ou_creer_partenaire_par_nom(
    cursor, nom_partenaire: str | None
) -> int | None:
    """Résout un partenaire dans repertoire_tiers par nom (insensible à la casse) ou le crée."""
    nom = (nom_partenaire or "").strip()
    if not nom:
        return None
    cursor.execute(
        """
        SELECT id_partenaire
        FROM repertoire_tiers
        WHERE nom = ? COLLATE NOCASE
        LIMIT 1;
        """,
        (nom,),
    )
    row = cursor.fetchone()
    if row:
        return int(row["id_partenaire"])
    cursor.execute(
        """
        INSERT INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
        VALUES (?, NULL, 0, 1);
        """,
        (nom,),
    )
    return int(cursor.lastrowid)


def analyser_xml_echeancier(
    chemin_xml: str,
    annee_plan: int | None = None,
    conn=None,
) -> tuple[bool, str, dict | None]:
    """Parse et valide un fichier XML générique d'échéancier pluriannuel sans modifier la BDD.

    Structure attendue :
        <echeancier version="1">
            <parametres>
                <libelle>...</libelle>
                <date_debut>JJ/MM/AAAA</date_debut>        <!-- optionnel -->
                <date_fin>JJ/MM/AAAA</date_fin>            <!-- optionnel -->
                <jour_prelevement>5</jour_prelevement>     <!-- optionnel -->
                <moyen_paiement>Prélèvement</moyen_paiement> <!-- optionnel -->
                <partenaire>BNP</partenaire>               <!-- optionnel -->
            </parametres>
            <comptes> <!-- optionnel -->
                <compte alias="capital" numero="16412" />
            </comptes>
            <echeances>
                <echeance numero="1" date="05/07/2024" libelle="...">
                    <ligne compte="capital" debit="306.40" />
                    <ligne compte="51210" credit="306.40" />
                </echeance>
            </echeances>
        </echeancier>

    Toute échéance antérieure au premier exercice non clôturé est automatiquement ignorée.
    """
    if not chemin_xml or not os.path.isfile(chemin_xml):
        return False, f"Fichier XML introuvable : {chemin_xml}", None

    try:
        tree = ET.parse(chemin_xml)
        root = tree.getroot()
    except ET.ParseError as exc:
        return False, f"XML mal formé : {exc}", None
    except Exception as exc:
        return False, f"Impossible de lire le fichier XML : {exc}", None

    if root.tag != "echeancier":
        return (
            False,
            f"Balise racine invalide : '<{root.tag}>' (attendu '<echeancier>').",
            None,
        )

    # 1. Métadonnées <parametres>
    el_params = root.find("parametres")
    if el_params is None:
        return False, "Balise <parametres> manquante dans le fichier XML.", None

    def _txt(parent, tag: str, defaut: str = "") -> str:
        node = parent.find(tag)
        if node is None or node.text is None:
            return defaut
        return node.text.strip()

    libelle = _txt(el_params, "libelle")
    if not libelle:
        return False, "Le champ <libelle> est obligatoire dans <parametres>.", None

    date_debut_xml = _txt(el_params, "date_debut")
    date_fin_xml = _txt(el_params, "date_fin")
    jour_str = _txt(el_params, "jour_prelevement")
    moyen_paiement = _txt(el_params, "moyen_paiement", "Prélèvement") or "Prélèvement"
    if moyen_paiement not in MOYENS_PAIEMENT_XML_VALIDES:
        return (
            False,
            f"Moyen de paiement invalide '{moyen_paiement}'. "
            f"Valeurs acceptées : {', '.join(sorted(MOYENS_PAIEMENT_XML_VALIDES))}.",
            None,
        )
    partenaire_nom = _txt(el_params, "partenaire")

    # 2. Alias de comptes optionnels <comptes>
    alias_comptes: dict[str, str] = {}
    el_comptes = root.find("comptes")
    if el_comptes is not None:
        for el_c in el_comptes.findall("compte"):
            al = (el_c.attrib.get("alias") or "").strip()
            num = (el_c.attrib.get("numero") or "").strip()
            if not al or not num:
                return (
                    False,
                    "Chaque balise <compte> doit contenir les attributs 'alias' et 'numero'.",
                    None,
                )
            if len(num) != 5 or not num.isdigit():
                return (
                    False,
                    f"Numéro de compte invalide '{num}' pour l'alias '{al}' (5 chiffres requis).",
                    None,
                )
            alias_comptes[al] = num

    # 3. Lecture et validation de toutes les <echeance>
    el_echeances = root.find("echeances")
    if el_echeances is None:
        return False, "Balise <echeances> manquante dans le fichier XML.", None

    nodes_ech = el_echeances.findall("echeance")
    if not nodes_ech:
        return False, "Le fichier XML ne contient aucune balise <echeance>.", None

    fermer_conn = conn is None
    if conn is None:
        conn = bdd.get_connection()

    try:
        ex_plan = int(
            annee_plan if annee_plan is not None else session.obtenir_exercice_actif()
        )
        premier_ex_ouvert = obtenir_premier_exercice_non_cloture(conn=conn)

        echeances_toutes: list[dict] = []
        mois_vus: set[tuple[int, int]] = set()

        for idx_e, el_e in enumerate(nodes_ech, start=1):
            date_str = (el_e.attrib.get("date") or "").strip()
            if not date_str:
                return False, f"Échéance #{idx_e} : attribut 'date' manquant.", None
            try:
                dt_e = _parser_date_fr(date_str)
            except ValueError:
                return (
                    False,
                    f"Échéance #{idx_e} : date invalide '{date_str}' (format JJ/MM/AAAA).",
                    None,
                )

            cle_ym = (dt_e.year, dt_e.month)
            if cle_ym in mois_vus:
                return (
                    False,
                    f"Doublon détecté dans le XML pour le mois {dt_e.month:02d}/{dt_e.year} (échéance #{idx_e}).",
                    None,
                )
            mois_vus.add(cle_ym)

            lib_ech = (el_e.attrib.get("libelle") or "").strip()
            nodes_lignes = el_e.findall("ligne")
            if len(nodes_lignes) < 2:
                return (
                    False,
                    f"Échéance {date_str} (#{idx_e}) : au moins 2 balises <ligne> sont requises.",
                    None,
                )

            lignes_ech: list[dict] = []
            tot_deb = ZERO_DECIMAL
            tot_cred = ZERO_DECIMAL
            for ordre, el_l in enumerate(nodes_lignes):
                ref_cpt = (el_l.attrib.get("compte") or "").strip()
                cpt_resolu = alias_comptes.get(ref_cpt, ref_cpt)
                if len(cpt_resolu) != 5 or not cpt_resolu.isdigit():
                    return (
                        False,
                        f"Échéance {date_str} (#{idx_e}) : compte ou alias inconnu '{ref_cpt}'.",
                        None,
                    )
                try:
                    deb = _parser_montant_xml(el_l.attrib.get("debit"))
                    cred = _parser_montant_xml(el_l.attrib.get("credit"))
                except ValueError as exc:
                    return False, f"Échéance {date_str} (#{idx_e}) : {exc}", None

                if deb > ZERO_DECIMAL and cred > ZERO_DECIMAL:
                    return (
                        False,
                        f"Échéance {date_str} (#{idx_e}), compte {cpt_resolu} : débit et crédit simultanés interdits.",
                        None,
                    )
                if deb == ZERO_DECIMAL and cred == ZERO_DECIMAL:
                    # Ligne nulle (ex. assurance à 0 € sur une échéance) : ignorée proprement
                    continue

                tot_deb += deb
                tot_cred += cred
                lignes_ech.append(
                    {
                        "ordre": ordre,
                        "id_compte": cpt_resolu,
                        "debit": arrondir_montant(deb),
                        "credit": arrondir_montant(cred),
                    }
                )

            if len(lignes_ech) < 2:
                return (
                    False,
                    f"Échéance {date_str} (#{idx_e}) : au moins 2 lignes non nulles sont requises.",
                    None,
                )
            if tot_deb <= ZERO_DECIMAL or not sont_equilibres(tot_deb, tot_cred):
                return (
                    False,
                    f"Échéance {date_str} (#{idx_e}) déséquilibrée : "
                    f"Débit {float(tot_deb):.2f} € != Crédit {float(tot_cred):.2f} €.",
                    None,
                )

            echeances_toutes.append(
                {
                    "annee": dt_e.year,
                    "mois": dt_e.month,
                    "date_obj": dt_e,
                    "date_echeance": dt_e.strftime("%d/%m/%Y"),
                    "libelle": lib_ech,
                    "montant": arrondir_montant(tot_deb),
                    "lignes": lignes_ech,
                }
            )

        # Tri chronologique garanti
        echeances_toutes.sort(key=lambda e: (e["annee"], e["mois"]))

        # Filtrage strict : ignorer tout ce qui précède le premier exercice non clôturé
        echeances_ignorees = [
            e for e in echeances_toutes if e["annee"] < premier_ex_ouvert
        ]
        echeances_retenues = [
            e for e in echeances_toutes if e["annee"] >= premier_ex_ouvert
        ]

        if not echeances_retenues:
            return (
                False,
                f"Toutes les {len(echeances_toutes)} échéance(s) du XML sont antérieures au "
                f"premier exercice non clôturé ({premier_ex_ouvert}). Rien à importer.",
                None,
            )

        # Contrôle de l'existence des comptes utilisés dans le plan comptable de l'exercice actif
        cursor = conn.cursor()
        comptes_utilises = sorted(
            {l["id_compte"] for e in echeances_retenues for l in e["lignes"]}
        )
        libelles_comptes: dict[str, str] = {}
        for cpt in comptes_utilises:
            cursor.execute(
                """
                SELECT libelle FROM plan_de_comptes
                WHERE id_compte = ? AND annee = ?;
                """,
                (cpt, ex_plan),
            )
            row_c = cursor.fetchone()
            if not row_c:
                return (
                    False,
                    f"Le compte '{cpt}' n'existe pas dans le plan comptable de l'exercice {ex_plan}.",
                    None,
                )
            libelles_comptes[cpt] = row_c["libelle"]

        # Totaux par compte sur les échéances retenues
        totaux_par_compte: dict[str, dict] = {}
        for e in echeances_retenues:
            for l in e["lignes"]:
                c = l["id_compte"]
                if c not in totaux_par_compte:
                    totaux_par_compte[c] = {
                        "id_compte": c,
                        "libelle": libelles_comptes.get(c, c),
                        "debit": ZERO_DECIMAL,
                        "credit": ZERO_DECIMAL,
                    }
                totaux_par_compte[c]["debit"] += arrondir_decimal(l["debit"])
                totaux_par_compte[c]["credit"] += arrondir_decimal(l["credit"])

        totaux_comptes_liste = [
            {
                "id_compte": d["id_compte"],
                "libelle": d["libelle"],
                "debit": arrondir_montant(d["debit"]),
                "credit": arrondir_montant(d["credit"]),
            }
            for d in sorted(totaux_par_compte.values(), key=lambda x: x["id_compte"])
        ]

        # Validation/déduction des dates globales et du jour de prélèvement
        if date_debut_xml:
            try:
                _parser_date_fr(date_debut_xml)
            except ValueError:
                return (
                    False,
                    f"<date_debut> invalide '{date_debut_xml}' (format JJ/MM/AAAA).",
                    None,
                )
        else:
            date_debut_xml = echeances_toutes[0]["date_echeance"]

        if date_fin_xml:
            try:
                _parser_date_fr(date_fin_xml)
            except ValueError:
                return (
                    False,
                    f"<date_fin> invalide '{date_fin_xml}' (format JJ/MM/AAAA).",
                    None,
                )
        else:
            date_fin_xml = echeances_toutes[-1]["date_echeance"]

        if jour_str:
            try:
                jour_prelevement = int(jour_str)
            except ValueError:
                return False, f"<jour_prelevement> invalide '{jour_str}'.", None
            if not (1 <= jour_prelevement <= 31):
                return False, "<jour_prelevement> doit être compris entre 1 et 31.", None
        else:
            jour_prelevement = echeances_retenues[0]["date_obj"].day

        annees_retenues = sorted({e["annee"] for e in echeances_retenues})
        nb_ex_actif = sum(1 for e in echeances_retenues if e["annee"] == ex_plan)

        resume = {
            "chemin_xml": chemin_xml,
            "libelle": libelle,
            "date_debut": date_debut_xml,
            "date_fin": date_fin_xml,
            "jour_prelevement": jour_prelevement,
            "moyen_paiement": moyen_paiement,
            "partenaire": partenaire_nom,
            "premier_exercice_ouvert": premier_ex_ouvert,
            "annee_plan": ex_plan,
            "nb_total_xml": len(echeances_toutes),
            "nb_ignorees": len(echeances_ignorees),
            "nb_retenues": len(echeances_retenues),
            "nb_exercice_actif": nb_ex_actif,
            "date_premiere_retenue": echeances_retenues[0]["date_echeance"],
            "date_derniere_retenue": echeances_retenues[-1]["date_echeance"],
            "annee_min_retenue": annees_retenues[0],
            "annee_max_retenue": annees_retenues[-1],
            "nb_exercices_couverts": len(annees_retenues),
            "totaux_comptes": totaux_comptes_liste,
            "echeances_retenues": echeances_retenues,
        }
        return True, "Fichier XML valide et prêt à être importé.", resume
    finally:
        if fermer_conn:
            conn.close()


def importer_echeancier_xml(
    chemin_xml: str,
    id_abonnement_cible: int | None = None,
    annee: int | None = None,
) -> tuple[bool, str, int | None]:
    """Importe un échéancier XML pluriannuel en BDD (création ou mise à jour d'abonnement).

    - Ignore automatiquement les échéances antérieures au premier exercice non clôturé.
    - Stocke toutes les échéances retenues dans `abonnements_plan_pluriannuel`.
    - Génère immédiatement les échéances sur tous les exercices existants non clôturés
      (sans jamais écraser une échéance déjà COMPTABILISEE).
    """
    ex_actif = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex_actif):
        return False, f"REFUS : L'exercice {ex_actif} est clôturé (lecture seule).", None

    with bdd.connexion_bdd() as conn:
        ok, msg, resume = analyser_xml_echeancier(
            chemin_xml, annee_plan=ex_actif, conn=conn
        )
        if not ok or resume is None:
            return False, msg, None

        cursor = conn.cursor()
        echeances_retenues = resume["echeances_retenues"]
        premiere = echeances_retenues[0]
        lignes_ref = premiere["lignes"]
        cpt_deb_ref = next(
            (l["id_compte"] for l in lignes_ref if arrondir_decimal(l["debit"]) > ZERO_DECIMAL),
            lignes_ref[0]["id_compte"],
        )
        cpt_cred_ref = next(
            (l["id_compte"] for l in lignes_ref if arrondir_decimal(l["credit"]) > ZERO_DECIMAL),
            lignes_ref[-1]["id_compte"],
        )

        cursor.execute("BEGIN IMMEDIATE;")
        try:
            id_partenaire = _resoudre_ou_creer_partenaire_par_nom(
                cursor, resume.get("partenaire")
            )

            # Exercices existants non clôturés dans la BDD
            cursor.execute(
                "SELECT annee FROM exercices WHERE est_cloture = 0 ORDER BY annee ASC;"
            )
            exercices_ouverts = [int(r["annee"]) for r in cursor.fetchall()]

            if id_abonnement_cible is None:
                # Création d'un nouvel abonnement
                cursor.execute(
                    """
                    INSERT INTO abonnements
                    (libelle, date_debut, date_fin, jour_prelevement, montant,
                     compte_debit, compte_credit, moyen_paiement, actif, id_partenaire)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?);
                    """,
                    (
                        resume["libelle"],
                        resume["date_debut"],
                        resume["date_fin"],
                        resume["jour_prelevement"],
                        premiere["montant"],
                        cpt_deb_ref,
                        cpt_cred_ref,
                        resume["moyen_paiement"],
                        id_partenaire,
                    ),
                )
                id_abo = int(cursor.lastrowid)
                _enregistrer_lignes_abonnement(cursor, id_abo, lignes_ref)
                mois_comptabilises: set[tuple[int, int]] = set()
            else:
                # Mise à jour d'un abonnement existant (ex. renégociation)
                id_abo = int(id_abonnement_cible)
                cursor.execute(
                    "SELECT id_abonnement FROM abonnements WHERE id_abonnement = ?;",
                    (id_abo,),
                )
                if not cursor.fetchone():
                    conn.rollback()
                    return False, f"Abonnement #{id_abo} introuvable.", None

                cursor.execute(
                    """
                    UPDATE abonnements
                    SET libelle = ?, date_debut = ?, date_fin = ?, jour_prelevement = ?,
                        montant = ?, compte_debit = ?, compte_credit = ?,
                        moyen_paiement = ?, actif = 1, id_partenaire = COALESCE(?, id_partenaire)
                    WHERE id_abonnement = ?;
                    """,
                    (
                        resume["libelle"],
                        resume["date_debut"],
                        resume["date_fin"],
                        resume["jour_prelevement"],
                        premiere["montant"],
                        cpt_deb_ref,
                        cpt_cred_ref,
                        resume["moyen_paiement"],
                        id_partenaire,
                        id_abo,
                    ),
                )
                _enregistrer_lignes_abonnement(cursor, id_abo, lignes_ref)

                # Identifie les (annee, mois) déjà COMPTABILISEE pour les sanctuariser
                cursor.execute(
                    """
                    SELECT annee, mois FROM abonnements_echeances
                    WHERE id_abonnement = ? AND statut = 'COMPTABILISEE';
                    """,
                    (id_abo,),
                )
                mois_comptabilises = {
                    (int(r["annee"]), int(r["mois"])) for r in cursor.fetchall()
                }

                # Supprime les échéances A_VENIR des exercices ouverts (seront regénérées)
                if exercices_ouverts:
                    placeholders = ",".join("?" for _ in exercices_ouverts)
                    cursor.execute(
                        f"""
                        DELETE FROM abonnements_echeances
                        WHERE id_abonnement = ? AND statut = 'A_VENIR'
                          AND annee IN ({placeholders});
                        """,
                        (id_abo, *exercices_ouverts),
                    )

                # Supprime l'ancien plan pluriannuel pour les mois non comptabilisés
                cursor.execute(
                    "DELETE FROM abonnements_plan_pluriannuel WHERE id_abonnement = ?;",
                    (id_abo,),
                )

            # Insertion du plan pluriannuel (hors mois déjà comptabilisés)
            nb_plan_inseres = 0
            for e in echeances_retenues:
                if (e["annee"], e["mois"]) in mois_comptabilises:
                    continue
                nb_plan_inseres += 1
                for ordre, l in enumerate(e["lignes"]):
                    cursor.execute(
                        """
                        INSERT INTO abonnements_plan_pluriannuel
                        (id_abonnement, annee, mois, date_echeance, libelle,
                         ordre, id_compte, debit, credit)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            id_abo,
                            e["annee"],
                            e["mois"],
                            e["date_echeance"],
                            e["libelle"],
                            ordre,
                            l["id_compte"],
                            arrondir_montant(l["debit"]),
                            arrondir_montant(l["credit"]),
                        ),
                    )

            # Génération immédiate sur tous les exercices existants non clôturés
            nb_ech_generees = 0
            for ex_ouv in exercices_ouverts:
                nb_ech_generees += generer_echeances_exercice(id_abo, ex_ouv, conn=conn)

            conn.commit()
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de l'import XML : {exc}", None

    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "ABONNEMENT",
        "IMPORT_XML_ECHEANCIER",
        f"Import XML '{os.path.basename(chemin_xml)}' -> Abo #{id_abo} '{resume['libelle']}' "
        f"({nb_plan_inseres} éch. plan, {resume['nb_ignorees']} ignorée(s), "
        f"{nb_ech_generees} générée(s) sur exercices ouverts)",
    )

    msg_ok = (
        f"Import XML réussi : {nb_plan_inseres} échéance(s) enregistrée(s) "
        f"({resume['annee_min_retenue']}–{resume['annee_max_retenue']}), "
        f"{nb_ech_generees} générée(s) sur les exercices ouverts"
    )
    if resume["nb_ignorees"] > 0:
        msg_ok += f" ({resume['nb_ignorees']} antérieure(s) à {resume['premier_exercice_ouvert']} ignorée(s))"
    msg_ok += "."
    return True, msg_ok, id_abo
