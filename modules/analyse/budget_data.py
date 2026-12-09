# ==============================================================================
# FICHIER : modules/analyse/budget_data.py
# RÔLE    : Logique métier du Budget Prévisionnel & Suivi (Prévu vs Réalisé).
#           Périmètre 100 % piloté par config/analyse_financement_et_budget.xml, saisie
#           par compte à 5 chiffres, modèle mensuel type (mois=0) dupliqué sur
#           les 12 mois (mois=1..12), et indicateurs Excédent/Équilibré/Déficit.
# ==============================================================================
import calendar
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
import os

import core.session as session
from core.bdd import exercice_est_cloture, get_connection
from modules.analyse.financement_data import (
    CONFIG_FINANCEMENT_PATH,
    calculer_tableau_financement,
)
from modules.analyse.moteur_etats import (
    EXPORTS_ANALYSE_DIR,
    _compte_dans_perimetre,
    charger_config_etat_xml,
    evaluer_formule_securisee,
)
from utils.montants import CENTIME, ZERO_DECIMAL, arrondir_decimal, arrondir_montant
from utils.periodes import NOMS_MOIS_FR


def statut_equilibre_budget(flux: Decimal) -> str:
    """Retourne le statut d'équilibre d'un flux budgétaire : ÉQUILIBRÉ, EXCÉDENT ou DÉFICIT."""
    val = arrondir_decimal(flux)
    if abs(val) < CENTIME:
        return "ÉQUILIBRÉ"
    return "EXCÉDENT" if val > ZERO_DECIMAL else "DÉFICIT"


def obtenir_rubriques_budgetables(chemin_xml: str = CONFIG_FINANCEMENT_PATH) -> list[dict]:
    """Retourne les rubriques de flux de analyse_financement.xml (hors SOLDE_OUVERTURE)."""
    cfg = charger_config_etat_xml(chemin_xml)
    return [
        elem
        for elem in cfg["elements"]
        if elem["type"] == "rubrique" and elem["sens"] != "SOLDE_OUVERTURE"
    ]


def lister_comptes_eligibles_rubrique(annee: int, rubrique: dict) -> list[dict]:
    """Liste les comptes à 5 chiffres du plan de comptes couverts par une rubrique XML."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT TRIM(id_compte) AS id_compte, libelle
            FROM plan_de_comptes
            WHERE annee = ? AND est_racine = 0
            ORDER BY id_compte ASC;
            """,
            (annee,),
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    inclure = rubrique.get("inclure", ())
    exclure = rubrique.get("exclure", ())
    return [
        {"id_compte": str(r["id_compte"]), "libelle": str(r["libelle"] or "").strip()}
        for r in rows
        if _compte_dans_perimetre(str(r["id_compte"]), inclure, exclure)
    ]


def charger_budget_mois(annee: int, mois: int) -> dict[tuple[str, str], Decimal]:
    """Charge le dictionnaire {(id_rubrique, id_compte): montant} pour un mois (0 = modèle type)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT id_rubrique, TRIM(id_compte) AS id_compte, montant
            FROM budget_lignes
            WHERE annee = ? AND mois = ?;
            """,
            (annee, mois),
        )
        return {
            (str(r["id_rubrique"]), str(r["id_compte"])): arrondir_decimal(r["montant"])
            for r in cur.fetchall()
        }
    finally:
        conn.close()


def definir_montant_budget(
    annee: int,
    mois: int,
    id_rubrique: str,
    id_compte: str,
    montant: float | Decimal,
) -> tuple[bool, str]:
    """Enregistre ou supprime (si 0) un montant prévisionnel pour (annee, mois, id_rubrique, id_compte)."""
    if exercice_est_cloture(annee):
        return False, f"REFUS : L'exercice {annee} est clôturé. Modification du budget interdite."
    if not (0 <= int(mois) <= 12):
        return False, f"Mois invalide : {mois} (attendu 0..12)."
    cpt = (id_compte or "").strip()
    if len(cpt) != 5 or not cpt.isdigit():
        return False, f"Compte invalide : '{cpt}' (5 chiffres requis)."
    mnt_dec = arrondir_decimal(montant)
    if mnt_dec < ZERO_DECIMAL:
        return False, "Le montant budgétaire doit être positif ou nul."

    conn = get_connection()
    cur = conn.cursor()
    try:
        if mnt_dec == ZERO_DECIMAL:
            cur.execute(
                """
                DELETE FROM budget_lignes
                WHERE annee = ? AND mois = ? AND id_rubrique = ? AND id_compte = ?;
                """,
                (annee, int(mois), id_rubrique, cpt),
            )
        else:
            cur.execute(
                """
                INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(annee, mois, id_rubrique, id_compte)
                DO UPDATE SET montant = excluded.montant;
                """,
                (annee, int(mois), id_rubrique, cpt, arrondir_montant(mnt_dec)),
            )
        conn.commit()
        return True, f"Budget mis à jour ({cpt} : {mnt_dec:.2f} €)."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'enregistrement du budget : {exc}"
    finally:
        conn.close()


def dupliquer_modele_sur_exercice(
    annee: int,
    mois_cibles: list[int] | None = None,
    ecraser: bool = True,
) -> tuple[bool, str]:
    """Duplique le budget mensuel type (mois=0) sur les mois cibles (par défaut 1..12)."""
    if exercice_est_cloture(annee):
        return False, f"REFUS : L'exercice {annee} est clôturé. Modification du budget interdite."
    cibles = [int(m) for m in (mois_cibles if mois_cibles is not None else range(1, 13))]
    cibles = [m for m in cibles if 1 <= m <= 12]
    if not cibles:
        return False, "Aucun mois cible valide pour la duplication."

    modele = charger_budget_mois(annee, 0)
    if not modele:
        return (
            False,
            "Le modèle mensuel type est vide : saisissez au moins un compte avant de dupliquer.",
        )

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("BEGIN IMMEDIATE;")
        nb_inserts = 0
        for m in cibles:
            if ecraser:
                cur.execute(
                    "DELETE FROM budget_lignes WHERE annee = ? AND mois = ?;",
                    (annee, m),
                )
            for (id_rub, id_cpt), mnt_dec in modele.items():
                if mnt_dec <= ZERO_DECIMAL:
                    continue
                if ecraser:
                    cur.execute(
                        """
                        INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
                        VALUES (?, ?, ?, ?, ?);
                        """,
                        (annee, m, id_rub, id_cpt, arrondir_montant(mnt_dec)),
                    )
                else:
                    cur.execute(
                        """
                        INSERT OR IGNORE INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
                        VALUES (?, ?, ?, ?, ?);
                        """,
                        (annee, m, id_rub, id_cpt, arrondir_montant(mnt_dec)),
                    )
                nb_inserts += 1
        conn.commit()
        return (
            True,
            f"Succès : Modèle mensuel type dupliqué sur {len(cibles)} mois ({nb_inserts} ligne(s)).",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la duplication : {exc}"
    finally:
        conn.close()


def _associer_ligne_abonnement_rubrique(
    id_compte: str,
    debit: Decimal,
    credit: Decimal,
    rubriques: list[dict],
    comptes_piece: set[str] | None = None,
) -> tuple[str | None, Decimal]:
    """Trouve la rubrique de analyse_financement_et_budget.xml correspondant à une ligne d'échéance.

    Respecte exactement les règles de calcul du moteur d'états financiers
    (CREDIT_MOINS_DEBIT, DEBIT_MOINS_CREDIT, CREDIT_ONLY, DEBIT_ONLY et
    `exclure_si_piece_contient`).
    """
    for rub in rubriques:
        if not _compte_dans_perimetre(id_compte, rub["inclure"], rub["exclure"]):
            continue
        excl_piece = rub.get("exclure_si_piece_contient") or ()
        if excl_piece and comptes_piece:
            if any(
                cpt_p.startswith(pref)
                for cpt_p in comptes_piece
                for pref in excl_piece
            ):
                continue
        sens = rub["sens"]
        if sens == "CREDIT_MOINS_DEBIT":
            val = arrondir_decimal(credit - debit)
            if val != ZERO_DECIMAL:
                return rub["id"], val
        elif sens == "DEBIT_MOINS_CREDIT":
            val = arrondir_decimal(debit - credit)
            if val != ZERO_DECIMAL:
                return rub["id"], val
        elif sens == "CREDIT_ONLY" and credit > ZERO_DECIMAL:
            return rub["id"], arrondir_decimal(credit)
        elif sens == "DEBIT_ONLY" and debit > ZERO_DECIMAL:
            return rub["id"], arrondir_decimal(debit)
    return None, ZERO_DECIMAL


def charger_echeances_abonnements_exercice(
    annee: int, chemin_xml: str = CONFIG_FINANCEMENT_PATH
) -> dict:
    """Charge dynamiquement la couche Échéanciers d'abonnements pour les 12 mois d'un exercice.

    Règle métier de stabilité historique :
    - Échéances COMPTABILISEE : toujours incluses (même si l'abonnement est désactivé ensuite).
    - Échéances A_VENIR : incluses uniquement si l'abonnement parent est actif (actif = 1).
    - Échéances à 0,00 € (sautées / ignorées) : toujours exclues.
    """
    rubriques = obtenir_rubriques_budgetables(chemin_xml)
    par_mois: dict[int, dict[tuple[str, str], Decimal]] = {m: {} for m in range(1, 13)}
    abos_par_cle_mois: dict[tuple[str, str], dict[int, list[dict]]] = {}
    echeances_brutes: list[dict] = []

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT e.id_echeance, e.id_abonnement, e.mois, e.date_echeance,
                   e.libelle AS libelle_echeance, e.montant, e.compte_debit, e.compte_credit,
                   e.statut, a.libelle AS libelle_abonnement, a.actif
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON a.id_abonnement = e.id_abonnement
            WHERE e.annee = ?
              AND e.montant > 0
              AND (e.statut = 'COMPTABILISEE' OR (e.statut = 'A_VENIR' AND a.actif = 1))
            ORDER BY e.mois ASC, e.id_echeance ASC;
            """,
            (int(annee),),
        )
        rows_ech = cur.fetchall()

        cur.execute(
            """
            SELECT COUNT(*) FROM abonnements a
            WHERE a.actif = 1
              AND NOT EXISTS (
                  SELECT 1 FROM abonnements_echeances e
                  WHERE e.id_abonnement = a.id_abonnement AND e.annee = ?
              );
            """,
            (int(annee),),
        )
        nb_abos_sans_ech = int(cur.fetchone()[0] or 0)

        lignes_multi_par_ech: dict[int, list[tuple[str, Decimal, Decimal]]] = {}
        if rows_ech:
            ids_ech = [int(r["id_echeance"]) for r in rows_ech]
            placeholders = ",".join("?" for _ in ids_ech)
            cur.execute(
                f"""
                SELECT id_echeance, TRIM(id_compte) AS id_compte, debit, credit
                FROM abonnements_echeances_lignes
                WHERE id_echeance IN ({placeholders})
                ORDER BY ordre ASC, id_ligne ASC;
                """,
                ids_ech,
            )
            for rl in cur.fetchall():
                lignes_multi_par_ech.setdefault(int(rl["id_echeance"]), []).append(
                    (
                        str(rl["id_compte"]),
                        arrondir_decimal(rl["debit"]),
                        arrondir_decimal(rl["credit"]),
                    )
                )
    except Exception:
        return {
            "par_mois": par_mois,
            "details": {},
            "nb_echeances_actives": 0,
            "nb_abonnements_actifs_sans_echeances": 0,
            "echeances_brutes": [],
        }
    finally:
        conn.close()

    for ech in rows_ech:
        id_ech = int(ech["id_echeance"])
        mois = int(ech["mois"])
        if not (1 <= mois <= 12):
            continue

        lignes_ech = lignes_multi_par_ech.get(id_ech)
        if not lignes_ech:
            mnt = arrondir_decimal(ech["montant"])
            lignes_ech = [
                (str(ech["compte_debit"]).strip(), mnt, ZERO_DECIMAL),
                (str(ech["compte_credit"]).strip(), ZERO_DECIMAL, mnt),
            ]

        comptes_piece = {cpt for cpt, _, _ in lignes_ech}
        echeances_brutes.append(
            {
                "id_echeance": id_ech,
                "id_abonnement": int(ech["id_abonnement"]),
                "mois": mois,
                "date_echeance": str(ech["date_echeance"] or ""),
                "libelle": str(ech["libelle_abonnement"] or ech["libelle_echeance"] or "").strip(),
                "statut": str(ech["statut"]),
                "lignes": lignes_ech,
            }
        )

        # Cumul par (rubrique, compte) sur cette échéance pour un détail propre
        contrib_ech: dict[tuple[str, str], Decimal] = {}
        for cpt, deb, cred in lignes_ech:
            id_rub, mnt_rub = _associer_ligne_abonnement_rubrique(
                cpt, deb, cred, rubriques, comptes_piece=comptes_piece
            )
            if id_rub and mnt_rub != ZERO_DECIMAL:
                cle = (id_rub, cpt)
                contrib_ech[cle] = arrondir_decimal(
                    contrib_ech.get(cle, ZERO_DECIMAL) + mnt_rub
                )

        for cle, val_c in contrib_ech.items():
            if val_c == ZERO_DECIMAL:
                continue
            par_mois[mois][cle] = arrondir_decimal(
                par_mois[mois].get(cle, ZERO_DECIMAL) + val_c
            )
            abos_par_cle_mois.setdefault(cle, {}).setdefault(mois, []).append(
                {
                    "id_abonnement": int(ech["id_abonnement"]),
                    "id_echeance": id_ech,
                    "libelle": str(ech["libelle_abonnement"] or ech["libelle_echeance"] or "").strip(),
                    "date_echeance": str(ech["date_echeance"] or ""),
                    "statut": str(ech["statut"]),
                    "montant": val_c,
                }
            )

    # Synthèse annuelle et détection [VAR] par (id_rubrique, id_compte)
    toutes_cles = sorted(
        {cle for m in range(1, 13) for cle in par_mois[m].keys()}
    )
    details: dict[tuple[str, str], dict] = {}
    for cle in toutes_cles:
        vals_12 = [par_mois[m].get(cle, ZERO_DECIMAL) for m in range(1, 13)]
        tot_an = arrondir_decimal(sum(vals_12, ZERO_DECIMAL))
        moy_m = arrondir_decimal(tot_an / Decimal("12"))
        est_var = len(set(vals_12)) > 1
        details[cle] = {
            "valeurs_mois": vals_12,
            "total_annuel": tot_an,
            "moyenne_mensuelle": moy_m,
            "est_variable": est_var,
            "abonnements_par_mois": abos_par_cle_mois.get(cle, {}),
        }

    return {
        "par_mois": par_mois,
        "details": details,
        "nb_echeances_actives": len(echeances_brutes),
        "nb_abonnements_actifs_sans_echeances": nb_abos_sans_ech,
        "echeances_brutes": echeances_brutes,
    }


def charger_echeances_abonnements_mois(
    annee: int, mois: int, chemin_xml: str = CONFIG_FINANCEMENT_PATH
) -> dict[tuple[str, str], Decimal]:
    """Retourne {(id_rubrique, id_compte): montant} issu des échéanciers pour `mois` (0=moyenne, 1..12=réel)."""
    data = charger_echeances_abonnements_exercice(annee, chemin_xml=chemin_xml)
    if int(mois) == 0:
        return {
            cle: info["moyenne_mensuelle"]
            for cle, info in data["details"].items()
            if info["moyenne_mensuelle"] != ZERO_DECIMAL
        }
    return dict(data["par_mois"].get(int(mois), {}))


def charger_reports_budget_janvier(annee: int) -> dict[tuple[str, str], Decimal]:
    """Charge les reliquats budgétaires (positifs ou négatifs) reportés de N-1 sur Janvier de `annee`."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT TRIM(COALESCE(id_rubrique, '')) AS id_rubrique,
                   TRIM(id_compte) AS id_compte,
                   SUM(montant_reporte) AS total_report
            FROM reports_budget
            WHERE annee_cible = ? AND TRIM(COALESCE(id_rubrique, '')) != ''
            GROUP BY TRIM(COALESCE(id_rubrique, '')), TRIM(id_compte);
            """,
            (annee,),
        )
        res: dict[tuple[str, str], Decimal] = {}
        for r in cur.fetchall():
            val = arrondir_decimal(r["total_report"] or 0)
            if abs(val) >= CENTIME:
                res[(str(r["id_rubrique"]), str(r["id_compte"]))] = val
        return res
    except Exception:
        return {}
    finally:
        conn.close()


def definir_report_budget_initial(
    annee: int,
    id_rubrique: str,
    id_compte: str,
    montant: float | Decimal,
) -> tuple[bool, str]:
    """Enregistre, modifie ou efface (si 0) un report budgétaire initial (1re année) sur Janvier.

    Stocké dans `reports_budget` avec `annee_origine = annee_cible` pour le distinguer d'un
    report automatique issu de la clôture définitive de N-1 (`annee_origine = annee - 1`),
    qui reste protégé. Accepte un montant positif (+ bonus) ou négatif (- dépassement).
    """
    ex_cible = int(annee)
    if exercice_est_cloture(ex_cible):
        return (
            False,
            f"REFUS : L'exercice {ex_cible} est clôturé. Modification des reports interdite.",
        )
    rub = (id_rubrique or "").strip()
    cpt = (id_compte or "").strip()
    if not rub:
        return False, "Rubrique budgétaire obligatoire."
    if len(cpt) != 5 or not cpt.isdigit():
        return False, f"Compte invalide : '{cpt}' (5 chiffres requis)."

    mnt_dec = arrondir_decimal(montant)
    dt_str = session.obtenir_date_du_jour().strftime("%d/%m/%Y")

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("BEGIN IMMEDIATE;")
        # Protège les reports automatiques issus d'une clôture réelle N-1
        cur.execute(
            """
            SELECT COUNT(*) FROM reports_budget
            WHERE annee_cible = ? AND annee_origine != ?
              AND TRIM(COALESCE(id_rubrique, '')) = ? AND TRIM(id_compte) = ?;
            """,
            (ex_cible, ex_cible, rub, cpt),
        )
        if int(cur.fetchone()[0] or 0) > 0:
            conn.rollback()
            return (
                False,
                f"REFUS : Le compte {cpt} possède déjà un report automatique issu de la clôture {ex_cible - 1}.",
            )

        cur.execute(
            """
            DELETE FROM reports_budget
            WHERE annee_cible = ? AND annee_origine = ?
              AND TRIM(COALESCE(id_rubrique, '')) = ? AND TRIM(id_compte) = ?;
            """,
            (ex_cible, ex_cible, rub, cpt),
        )
        if abs(mnt_dec) >= CENTIME:
            cur.execute(
                """
                INSERT INTO reports_budget (
                    annee_origine, annee_cible, id_rubrique, id_compte, montant_reporte, date_report
                )
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (ex_cible, ex_cible, rub, cpt, arrondir_montant(mnt_dec), dt_str),
            )
            msg = f"Report initial Janvier {ex_cible} enregistré ({cpt} : {mnt_dec:+.2f} €)."
        else:
            msg = f"Report initial Janvier {ex_cible} effacé ({cpt})."
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "BUDGET",
            "REPORT_INIT",
            f"Report initial Janvier {ex_cible} ({cpt} : {mnt_dec:+.2f} €)",
            annee=ex_cible,
        )
        return True, msg
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'enregistrement du report initial : {exc}"
    finally:
        conn.close()


def calculer_reliquats_cloture(
    annee: int, chemin_xml: str = CONFIG_FINANCEMENT_PATH
) -> list[dict]:
    """Calcule pour la clôture de `annee` les reliquats budgétaires (Prévu - Réalisé) par (id_rubrique, id_compte).

    - Positif : budget sous-consommé (à reporter en + sur Janvier N+1).
    - Négatif : budget dépassé (à reporter en - sur Janvier N+1).
    """
    conn = get_connection()
    try:
        nb_lignes = int(
            conn.execute(
                "SELECT COUNT(*) FROM budget_lignes WHERE annee = ? AND mois BETWEEN 1 AND 12;",
                (annee,),
            ).fetchone()[0]
        )
    finally:
        conn.close()

    if nb_lignes == 0:
        ech_data = charger_echeances_abonnements_exercice(annee, chemin_xml=chemin_xml)
        if ech_data["nb_echeances_actives"] == 0:
            return []

    suivi = calculer_suivi_budget(
        annee=annee,
        date_debut=f"01/01/{annee}",
        date_fin=f"31/12/{annee}",
        chemin_xml=chemin_xml,
    )
    reliquats: list[dict] = []
    for ligne in suivi["lignes"]:
        if ligne["type"] != "rubrique" or ligne.get("sens") == "SOLDE_OUVERTURE":
            continue
        id_rub = ligne["id"]
        for c in ligne.get("details_comptes", []):
            # On ne reporte le reliquat que pour les comptes ayant un budget prévu (ou un report antérieur)
            if c["prevu"] == ZERO_DECIMAL:
                continue
            reliquat = arrondir_decimal(c["prevu"] - c["realise"])
            if abs(reliquat) >= CENTIME:
                reliquats.append(
                    {
                        "id_rubrique": id_rub,
                        "id_compte": c["id_compte"],
                        "libelle": c["libelle_compte"],
                        "montant_reporte": arrondir_montant(reliquat),
                    }
                )
    return reliquats


def charger_impact_transferts_mois(
    annee: int, mois: int
) -> dict[tuple[str, str], Decimal]:
    """Calcule l'impact net (+reçus - cédés) des transferts budgétaires sur un mois donné (1..12)."""
    if not (1 <= int(mois) <= 12):
        return {}
    conn = get_connection()
    cur = conn.cursor()
    impacts: dict[tuple[str, str], Decimal] = {}
    try:
        # Transferts sortants (cédés) sur ce mois -> signe négatif
        cur.execute(
            """
            SELECT id_rubrique_source, TRIM(id_compte_source) AS id_compte, SUM(montant) AS tot
            FROM budget_transferts
            WHERE annee = ? AND mois_source = ?
            GROUP BY id_rubrique_source, TRIM(id_compte_source);
            """,
            (annee, int(mois)),
        )
        for r in cur.fetchall():
            cle = (str(r["id_rubrique_source"]), str(r["id_compte"]))
            impacts[cle] = arrondir_decimal(
                impacts.get(cle, ZERO_DECIMAL) - arrondir_decimal(r["tot"] or 0)
            )

        # Transferts entrants (reçus) sur ce mois -> signe positif
        cur.execute(
            """
            SELECT id_rubrique_cible, TRIM(id_compte_cible) AS id_compte, SUM(montant) AS tot
            FROM budget_transferts
            WHERE annee = ? AND mois_cible = ?
            GROUP BY id_rubrique_cible, TRIM(id_compte_cible);
            """,
            (annee, int(mois)),
        )
        for r in cur.fetchall():
            cle = (str(r["id_rubrique_cible"]), str(r["id_compte"]))
            impacts[cle] = arrondir_decimal(
                impacts.get(cle, ZERO_DECIMAL) + arrondir_decimal(r["tot"] or 0)
            )

        return {k: v for k, v in impacts.items() if abs(v) >= CENTIME}
    except Exception:
        return {}
    finally:
        conn.close()


def creer_transfert_budget(
    annee: int,
    mois_source: int,
    id_rubrique_source: str,
    id_compte_source: str,
    mois_cible: int,
    id_rubrique_cible: str,
    id_compte_cible: str,
    montant: float | Decimal,
    motif: str = "",
    date_transfert: str | None = None,
) -> tuple[bool, str]:
    """Enregistre un transfert budgétaire (intra-mois ou inter-mois) sans altérer le budget de référence."""
    if exercice_est_cloture(annee):
        return False, f"REFUS : L'exercice {annee} est clôturé. Transfert budgétaire interdit."
    if not (1 <= int(mois_source) <= 12) or not (1 <= int(mois_cible) <= 12):
        return False, "Les mois source et cible doivent être compris entre 1 et 12."

    cpt_src = (id_compte_source or "").strip()
    cpt_cib = (id_compte_cible or "").strip()
    if len(cpt_src) != 5 or not cpt_src.isdigit() or len(cpt_cib) != 5 or not cpt_cib.isdigit():
        return False, "Les comptes source et cible doivent comporter exactement 5 chiffres."

    if (
        int(mois_source) == int(mois_cible)
        and id_rubrique_source == id_rubrique_cible
        and cpt_src == cpt_cib
    ):
        return False, "La source et la cible du transfert doivent être différentes."

    mnt_dec = arrondir_decimal(montant)
    if mnt_dec <= ZERO_DECIMAL:
        return False, "Le montant du transfert doit être strictement positif."

    dt_str = (
        date_transfert or session.obtenir_date_du_jour().strftime("%d/%m/%Y")
    ).strip()
    motif_propre = " ".join((motif or "").split())

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO budget_transferts (
                annee, date_transfert, mois_source, id_rubrique_source, id_compte_source,
                mois_cible, id_rubrique_cible, id_compte_cible, montant, motif
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                annee,
                dt_str,
                int(mois_source),
                id_rubrique_source,
                cpt_src,
                int(mois_cible),
                id_rubrique_cible,
                cpt_cib,
                arrondir_montant(mnt_dec),
                motif_propre,
            ),
        )
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "BUDGET",
            "TRANSFERT_BUDG",
            f"Transfert {mnt_dec:.2f} € (M{mois_source} {cpt_src} -> M{mois_cible} {cpt_cib})",
            annee=annee,
        )
        return (
            True,
            f"Transfert enregistré : {mnt_dec:.2f} € ({cpt_src} {NOMS_MOIS_FR[int(mois_source)-1]} → "
            f"{cpt_cib} {NOMS_MOIS_FR[int(mois_cible)-1]}).",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors du transfert budgétaire : {exc}"
    finally:
        conn.close()


def lister_transferts_budget(
    annee: int, mois: int | None = None
) -> list[dict]:
    """Liste l'historique des transferts budgétaires d'un exercice (éventuellement filtré sur un mois)."""
    libelles = _charger_libelles_comptes(annee)
    conn = get_connection()
    cur = conn.cursor()
    try:
        if mois is not None:
            cur.execute(
                """
                SELECT * FROM budget_transferts
                WHERE annee = ? AND (mois_source = ? OR mois_cible = ?)
                ORDER BY id_transfert DESC;
                """,
                (annee, int(mois), int(mois)),
            )
        else:
            cur.execute(
                """
                SELECT * FROM budget_transferts
                WHERE annee = ?
                ORDER BY id_transfert DESC;
                """,
                (annee,),
            )
        rows = cur.fetchall()
    except Exception:
        return []
    finally:
        conn.close()

    res = []
    for r in rows:
        ms = int(r["mois_source"])
        mc = int(r["mois_cible"])
        cs = str(r["id_compte_source"]).strip()
        cc = str(r["id_compte_cible"]).strip()
        res.append(
            {
                "id_transfert": int(r["id_transfert"]),
                "annee": int(r["annee"]),
                "date_transfert": str(r["date_transfert"]),
                "mois_source": ms,
                "nom_mois_source": NOMS_MOIS_FR[ms - 1],
                "id_rubrique_source": str(r["id_rubrique_source"]),
                "id_compte_source": cs,
                "libelle_compte_source": libelles.get(cs, "Compte inconnu"),
                "mois_cible": mc,
                "nom_mois_cible": NOMS_MOIS_FR[mc - 1],
                "id_rubrique_cible": str(r["id_rubrique_cible"]),
                "id_compte_cible": cc,
                "libelle_compte_cible": libelles.get(cc, "Compte inconnu"),
                "montant": arrondir_decimal(r["montant"]),
                "motif": str(r["motif"] or "").strip(),
            }
        )
    return res


def supprimer_transfert_budget(id_transfert: int) -> tuple[bool, str]:
    """Supprime un transfert budgétaire de l'historique (refusé si l'exercice est clôturé)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT annee FROM budget_transferts WHERE id_transfert = ?;",
            (id_transfert,),
        )
        row = cur.fetchone()
        if not row:
            return False, f"Transfert #{id_transfert} introuvable."
        if exercice_est_cloture(int(row["annee"])):
            return (
                False,
                f"REFUS : L'exercice {row['annee']} est clôturé. Suppression interdite.",
            )
        cur.execute(
            "DELETE FROM budget_transferts WHERE id_transfert = ?;",
            (id_transfert,),
        )
        conn.commit()
        return True, f"Transfert #{id_transfert} annulé et retiré de l'historique."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la suppression : {exc}"
    finally:
        conn.close()


def charger_libelles_racines_exercice(annee: int) -> dict[str, str]:
    """Retourne {id_compte: libelle} pour tous les comptes racines (1 à 4 chiffres) de l'exercice."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id_compte, libelle
            FROM plan_de_comptes
            WHERE annee = ? AND length(id_compte) < 5
            ORDER BY id_compte ASC;
            """,
            (int(annee),),
        ).fetchall()
        return {str(r["id_compte"]): str(r["libelle"]) for r in rows}
    finally:
        conn.close()


def construire_lignes_vue_comptes_budget(
    items_5c_bruts: list[dict],
    libelles_racines: dict[str, str],
    mode_vue: str = "5C",
    uniquement_non_nuls: bool = False,
    filtre_texte: str = "",
) -> list[dict]:
    """Construit la liste affichable selon la vue choisie : '5C', 'RACINES' ou 'COMPLET'.

    Agrège automatiquement toutes les colonnes (ABONN., HORS AB., AJUST., TRANSF.,
    REP. N-1, RÉAL. N-1/M, TOTAL) sur chaque compte racine existant dans le Plan de
    comptes (tous niveaux), sans double comptage.
    """
    mode = (mode_vue or "5C").upper()
    terme = (filtre_texte or "").strip().lower()

    def _est_non_nul(it: dict) -> bool:
        return (
            it["saisi"] != ZERO_DECIMAL
            or it["ech"] != ZERO_DECIMAL
            or it["report"] != ZERO_DECIMAL
            or it["ponct"] != ZERO_DECIMAL
        )

    def _matche_filtre(it: dict) -> bool:
        if not terme:
            return True
        if terme.isdigit():
            return it["id_compte"].startswith(terme)
        return (
            terme in it["id_compte"].lower()
            or terme in it["libelle"].lower()
            or terme in (it.get("commentaire") or "").lower()
        )

    # 1. Filtrage des comptes à 5 chiffres
    imputables_visibles: list[dict] = []
    for it in items_5c_bruts:
        copie = dict(it)
        copie["est_racine"] = False
        copie["niveau"] = 5
        if uniquement_non_nuls and not _est_non_nul(copie):
            continue
        if not _matche_filtre(copie):
            continue
        imputables_visibles.append(copie)

    if mode == "5C":
        return imputables_visibles

    # 2. Agrégation sur toutes les racines existantes couvrant les comptes 5 chiffres éligibles
    racines_agg: dict[str, dict] = {}
    for it in items_5c_bruts:
        cid = str(it["id_compte"])
        for longueur in range(1, len(cid)):
            pref = cid[:longueur]
            if pref not in libelles_racines:
                continue
            if pref not in racines_agg:
                racines_agg[pref] = {
                    "id_compte": pref,
                    "libelle": libelles_racines[pref],
                    "ech": ZERO_DECIMAL,
                    "est_var": False,
                    "saisi": ZERO_DECIMAL,
                    "ajust": ZERO_DECIMAL,
                    "trf": ZERO_DECIMAL,
                    "ponct": ZERO_DECIMAL,
                    "report": ZERO_DECIMAL,
                    "moy_n1": ZERO_DECIMAL,
                    "montant": ZERO_DECIMAL,
                    "commentaire": "",
                    "est_racine": True,
                    "niveau": longueur,
                }
            agg = racines_agg[pref]
            agg["ech"] = arrondir_decimal(agg["ech"] + it["ech"])
            agg["est_var"] = agg["est_var"] or bool(it.get("est_var"))
            agg["saisi"] = arrondir_decimal(agg["saisi"] + it["saisi"])
            agg["ajust"] = arrondir_decimal(agg["ajust"] + it.get("ajust", ZERO_DECIMAL))
            agg["trf"] = arrondir_decimal(agg["trf"] + it.get("trf", ZERO_DECIMAL))
            agg["ponct"] = arrondir_decimal(agg["ponct"] + it["ponct"])
            agg["report"] = arrondir_decimal(agg["report"] + it["report"])
            agg["moy_n1"] = arrondir_decimal(agg["moy_n1"] + it.get("moy_n1", ZERO_DECIMAL))
            agg["montant"] = arrondir_decimal(agg["montant"] + it["montant"])

    racines_visibles: list[dict] = []
    for pref in sorted(racines_agg.keys()):
        agg = racines_agg[pref]
        if uniquement_non_nuls and not _est_non_nul(agg):
            continue
        if mode == "RACINES":
            if not _matche_filtre(agg):
                continue
            racines_visibles.append(agg)
        else:
            # En mode COMPLET, une racine est gardée si elle matche le filtre OU a un fils visible
            if _matche_filtre(agg) or any(
                c["id_compte"].startswith(pref) for c in imputables_visibles
            ):
                racines_visibles.append(agg)

    if mode == "RACINES":
        return racines_visibles

    # Mode COMPLET : fusion triée hiérarchiquement (racines avant leurs sous-comptes)
    fusion = racines_visibles + imputables_visibles
    fusion.sort(key=lambda x: (x["id_compte"], 0 if x["est_racine"] else 1))
    return fusion


def charger_commentaires_budget(annee: int) -> dict[str, str]:
    """Retourne {id_compte: commentaire} pour les comptes commentés du budget sur `annee`."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id_compte, commentaire
            FROM budget_commentaires
            WHERE annee = ? AND TRIM(commentaire) != '';
            """,
            (int(annee),),
        ).fetchall()
        return {str(r["id_compte"]): str(r["commentaire"]) for r in rows}
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()


def definir_commentaire_budget(
    annee: int, id_compte: str, commentaire: str
) -> tuple[bool, str]:
    """Enregistre ou efface (si vide) le commentaire budgétaire d'un compte à 5 chiffres."""
    ex_cible = int(annee)
    if exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."
    cpt = str(id_compte or "").strip()
    if len(cpt) != 5 or not cpt.isdigit():
        return False, f"Compte invalide : '{cpt}' (5 chiffres requis)."
    txt = " ".join((commentaire or "").split())[:160]

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        if not txt:
            cur.execute(
                "DELETE FROM budget_commentaires WHERE annee = ? AND id_compte = ?;",
                (ex_cible, cpt),
            )
            conn.commit()
            return True, f"Commentaire effacé sur le compte {cpt}."
        cur.execute(
            """
            INSERT INTO budget_commentaires (annee, id_compte, commentaire)
            VALUES (?, ?, ?)
            ON CONFLICT(annee, id_compte) DO UPDATE SET
                commentaire = excluded.commentaire;
            """,
            (ex_cible, cpt, txt),
        )
        conn.commit()
        return True, f"Commentaire enregistré sur le compte {cpt}."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'enregistrement du commentaire : {exc}"
    finally:
        conn.close()


def charger_ajustements_budget_mois(
    annee: int, mois: int
) -> dict[tuple[str, str], Decimal]:
    """Charge la somme nette (+/-) des ajustements ponctuels sur un mois donné (1..12)."""
    if not (1 <= int(mois) <= 12):
        return {}
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT id_rubrique, TRIM(id_compte) AS id_compte, SUM(montant) AS tot
            FROM budget_ajustements
            WHERE annee = ? AND mois = ?
            GROUP BY id_rubrique, TRIM(id_compte);
            """,
            (int(annee), int(mois)),
        )
        res: dict[tuple[str, str], Decimal] = {}
        for r in cur.fetchall():
            val = arrondir_decimal(r["tot"] or 0)
            if abs(val) >= CENTIME:
                res[(str(r["id_rubrique"]), str(r["id_compte"]))] = val
        return res
    except Exception:
        return {}
    finally:
        conn.close()


def creer_ajustement_budget(
    annee: int,
    mois: int,
    id_rubrique: str,
    id_compte: str,
    montant: float | Decimal,
    motif: str = "",
    date_ajustement: str | None = None,
) -> tuple[bool, str]:
    """Enregistre un ajustement budgétaire ponctuel (+/-) tracé avec commentaire sur un mois 1..12."""
    ex_cible = int(annee)
    if exercice_est_cloture(ex_cible):
        return (
            False,
            f"REFUS : L'exercice {ex_cible} est clôturé. Ajustement ponctuel interdit.",
        )
    if not (1 <= int(mois) <= 12):
        return False, "Le mois de l'ajustement ponctuel doit être compris entre 1 et 12."
    rub = (id_rubrique or "").strip()
    cpt = (id_compte or "").strip()
    if not rub:
        return False, "Rubrique budgétaire obligatoire."
    if len(cpt) != 5 or not cpt.isdigit():
        return False, f"Compte invalide : '{cpt}' (5 chiffres requis)."

    mnt_dec = arrondir_decimal(montant)
    if abs(mnt_dec) < CENTIME:
        return False, "Le montant de l'ajustement ponctuel doit être non nul."

    dt_str = (
        date_ajustement or session.obtenir_date_du_jour().strftime("%d/%m/%Y")
    ).strip()
    motif_propre = " ".join((motif or "").split())

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO budget_ajustements (
                annee, mois, id_rubrique, id_compte, montant, date_ajustement, motif
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                ex_cible,
                int(mois),
                rub,
                cpt,
                arrondir_montant(mnt_dec),
                dt_str,
                motif_propre,
            ),
        )
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "BUDGET",
            "AJUST_BUDG",
            f"Ajustement ponctuel {mnt_dec:+.2f} € (M{int(mois)} {cpt}) {motif_propre}".strip(),
            annee=ex_cible,
        )
        return (
            True,
            f"Ajustement ponctuel enregistré : {mnt_dec:+.2f} € sur {cpt} ({NOMS_MOIS_FR[int(mois) - 1]}).",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'enregistrement de l'ajustement : {exc}"
    finally:
        conn.close()


def lister_ajustements_budget(
    annee: int,
    mois: int | None = None,
    id_rubrique: str | None = None,
    id_compte: str | None = None,
) -> list[dict]:
    """Liste l'historique des ajustements ponctuels d'un exercice (filtrable par mois/rubrique/compte)."""
    libelles = _charger_libelles_comptes(annee)
    conn = get_connection()
    cur = conn.cursor()
    try:
        clauses = ["annee = ?"]
        params: list = [int(annee)]
        if mois is not None:
            clauses.append("mois = ?")
            params.append(int(mois))
        if id_rubrique is not None:
            clauses.append("id_rubrique = ?")
            params.append(id_rubrique)
        if id_compte is not None:
            clauses.append("TRIM(id_compte) = ?")
            params.append(id_compte.strip())
        sql = f"SELECT * FROM budget_ajustements WHERE {' AND '.join(clauses)} ORDER BY id_ajustement DESC;"
        cur.execute(sql, params)
        rows = cur.fetchall()
    except Exception:
        return []
    finally:
        conn.close()

    res = []
    for r in rows:
        m_int = int(r["mois"])
        cpt = str(r["id_compte"]).strip()
        res.append(
            {
                "id_ajustement": int(r["id_ajustement"]),
                "annee": int(r["annee"]),
                "mois": m_int,
                "nom_mois": NOMS_MOIS_FR[m_int - 1],
                "id_rubrique": str(r["id_rubrique"]),
                "id_compte": cpt,
                "libelle_compte": libelles.get(cpt, "Compte inconnu"),
                "montant": arrondir_decimal(r["montant"]),
                "date_ajustement": str(r["date_ajustement"]),
                "motif": str(r["motif"] or "").strip(),
            }
        )
    return res


def supprimer_ajustement_budget(id_ajustement: int) -> tuple[bool, str]:
    """Supprime un ajustement ponctuel de l'historique (refusé si l'exercice est clôturé)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT annee FROM budget_ajustements WHERE id_ajustement = ?;",
            (int(id_ajustement),),
        )
        row = cur.fetchone()
        if not row:
            return False, f"Ajustement #{id_ajustement} introuvable."
        if exercice_est_cloture(int(row["annee"])):
            return (
                False,
                f"REFUS : L'exercice {row['annee']} est clôturé. Suppression interdite.",
            )
        cur.execute(
            "DELETE FROM budget_ajustements WHERE id_ajustement = ?;",
            (int(id_ajustement),),
        )
        conn.commit()
        return True, f"Ajustement #{id_ajustement} supprimé."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la suppression : {exc}"
    finally:
        conn.close()


def _charger_libelles_comptes(annee: int) -> dict[str, str]:
    """Charge {id_compte: libelle} pour les comptes 5 chiffres d'un exercice."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT TRIM(id_compte) AS id_compte, libelle FROM plan_de_comptes WHERE annee = ? AND est_racine = 0;",
            (annee,),
        )
        return {str(r["id_compte"]): str(r["libelle"] or "").strip() for r in cur.fetchall()}
    finally:
        conn.close()


def calculer_budget_pour_mois(
    annee: int,
    mois: int,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
    treso_initiale: Decimal = ZERO_DECIMAL,
    _ech_data: dict | None = None,
) -> dict:
    """Évalue le budget d'un mois donné (0 = modèle mensuel type, 1..12 = mois calendaire).

    Architecture en couches :
      Prévu = Échéanciers abonnements (dynamique) + Complément saisi (budget_lignes)
              + Transfert net (budget_transferts) + Report N-1 (Janvier uniquement).

    Pour le modèle type (mois=0), la couche Échéanciers affiche la moyenne mensuelle sur
    12 mois ainsi que le marqueur `est_variable_abo` lorsque les montants varient d'un mois
    à l'autre (emprunts, abonnements en cours d'année, modifications ponctuelles).
    """
    cfg = charger_config_etat_xml(chemin_xml)
    budget_map = charger_budget_mois(annee, mois)
    ech_data = (
        _ech_data
        if _ech_data is not None
        else charger_echeances_abonnements_exercice(annee, chemin_xml=chemin_xml)
    )
    if int(mois) == 0:
        echeances_map = {
            cle: info["moyenne_mensuelle"]
            for cle, info in ech_data["details"].items()
            if info["moyenne_mensuelle"] != ZERO_DECIMAL
        }
    else:
        echeances_map = ech_data["par_mois"].get(int(mois), {})
    vars_map = {
        cle: bool(info["est_variable"]) for cle, info in ech_data["details"].items()
    }
    reports_map = charger_reports_budget_janvier(annee) if int(mois) == 1 else {}
    ajustements_map = charger_ajustements_budget_mois(annee, mois) if int(mois) >= 1 else {}
    transferts_map = charger_impact_transferts_mois(annee, mois) if int(mois) >= 1 else {}
    libelles = _charger_libelles_comptes(annee)

    valeurs: dict[str, Decimal] = {}
    lignes: list[dict] = []

    for elem in cfg["elements"]:
        if elem["type"] == "section":
            continue
        if elem["type"] == "rubrique":
            if elem["sens"] == "SOLDE_OUVERTURE":
                montant = arrondir_decimal(treso_initiale)
                saisi_rub = montant
                ech_rub = ZERO_DECIMAL
                var_rub = False
                report_rub = ZERO_DECIMAL
                ajust_rub = ZERO_DECIMAL
                transf_rub = ZERO_DECIMAL
                comptes_rub = []
            else:
                comptes_rub = []
                saisi_rub = ZERO_DECIMAL
                ech_rub = ZERO_DECIMAL
                var_rub = False
                report_rub = ZERO_DECIMAL
                ajust_rub = ZERO_DECIMAL
                transf_rub = ZERO_DECIMAL
                montant = ZERO_DECIMAL
                cpts_rub = sorted(
                    {
                        id_cpt
                        for (id_rub, id_cpt) in (
                            set(budget_map.keys())
                            | set(echeances_map.keys())
                            | set(reports_map.keys())
                            | set(ajustements_map.keys())
                            | set(transferts_map.keys())
                        )
                        if id_rub == elem["id"]
                    }
                )
                for id_cpt in cpts_rub:
                    saisi = budget_map.get((elem["id"], id_cpt), ZERO_DECIMAL)
                    ech_val = echeances_map.get((elem["id"], id_cpt), ZERO_DECIMAL)
                    rep = reports_map.get((elem["id"], id_cpt), ZERO_DECIMAL)
                    aju = ajustements_map.get((elem["id"], id_cpt), ZERO_DECIMAL)
                    trf = transferts_map.get((elem["id"], id_cpt), ZERO_DECIMAL)
                    est_var = vars_map.get((elem["id"], id_cpt), False)
                    tot_cpt = arrondir_decimal(saisi + ech_val + rep + aju + trf)
                    if (
                        saisi == ZERO_DECIMAL
                        and ech_val == ZERO_DECIMAL
                        and rep == ZERO_DECIMAL
                        and aju == ZERO_DECIMAL
                        and trf == ZERO_DECIMAL
                    ):
                        continue
                    saisi_rub = arrondir_decimal(saisi_rub + saisi)
                    ech_rub = arrondir_decimal(ech_rub + ech_val)
                    if est_var:
                        var_rub = True
                    report_rub = arrondir_decimal(report_rub + rep)
                    ajust_rub = arrondir_decimal(ajust_rub + aju)
                    transf_rub = arrondir_decimal(transf_rub + trf)
                    montant = arrondir_decimal(montant + tot_cpt)
                    comptes_rub.append(
                        {
                            "id_compte": id_cpt,
                            "libelle_compte": libelles.get(id_cpt, "Compte inconnu"),
                            "saisi": saisi,
                            "echeances_abo": ech_val,
                            "est_variable_abo": est_var,
                            "report_n_moins_1": rep,
                            "ajustement_net": aju,
                            "transfert_net": trf,
                            "ponctuel_et_transfert": arrondir_decimal(aju + trf),
                            "montant": tot_cpt,
                        }
                    )
            valeurs[elem["id"]] = montant
            lignes.append(
                {
                    "id": elem["id"],
                    "type": "rubrique",
                    "niveau": "rubrique",
                    "libelle": elem["libelle"],
                    "sens": elem["sens"],
                    "inclure": elem["inclure"],
                    "exclure": elem["exclure"],
                    "saisi": saisi_rub,
                    "echeances_abo": ech_rub,
                    "est_variable_abo": var_rub,
                    "report_n_moins_1": report_rub,
                    "ajustement_net": ajust_rub,
                    "transfert_net": transf_rub,
                    "ponctuel_et_transfert": arrondir_decimal(ajust_rub + transf_rub),
                    "montant": montant,
                    "details_comptes": comptes_rub,
                }
            )
        else:
            montant = evaluer_formule_securisee(elem["formule"], valeurs)
            valeurs[elem["id"]] = montant
            lignes.append(
                {
                    "id": elem["id"],
                    "type": "total",
                    "niveau": elem["niveau"],
                    "libelle": elem["libelle"],
                    "formule": elem["formule"],
                    "saisi": montant,
                    "echeances_abo": ZERO_DECIMAL,
                    "est_variable_abo": False,
                    "report_n_moins_1": ZERO_DECIMAL,
                    "ajustement_net": ZERO_DECIMAL,
                    "transfert_net": ZERO_DECIMAL,
                    "ponctuel_et_transfert": ZERO_DECIMAL,
                    "montant": montant,
                    "details_comptes": [],
                }
            )

    flux = valeurs.get("flux_attendu", valeurs.get("treso_potentielle", ZERO_DECIMAL))
    return {
        "annee": annee,
        "mois": mois,
        "libelle_mois": "Modèle mensuel type" if mois == 0 else f"{NOMS_MOIS_FR[mois - 1]} {annee}",
        "lignes": lignes,
        "valeurs": valeurs,
        "flux_prevu": flux,
        "statut": statut_equilibre_budget(flux),
        "nb_reports_janvier": len(reports_map),
        "reports_janvier": reports_map,
        "nb_transferts": len(transferts_map),
        "nb_echeances_actives": ech_data["nb_echeances_actives"],
        "nb_abonnements_actifs_sans_echeances": ech_data["nb_abonnements_actifs_sans_echeances"],
    }


def _compte_matche_enveloppe(
    id_compte: str, charges: list[str], exclus: list[str]
) -> bool:
    """Vérifie si un compte 5 chiffres appartient au périmètre d'une enveloppe (inclure - exclure)."""
    cpt = str(id_compte or "").strip()
    if not cpt:
        return False
    if not any(cpt.startswith(p) for p in charges):
        return False
    if any(cpt.startswith(ex) for ex in exclus):
        return False
    return True


def calculer_lissage_enveloppes_exercice(
    annee: int,
    budgets_mois: dict[int, dict] | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
    chemin_enveloppes_xml: str | None = None,
) -> dict:
    """Calcule l'effet de lissage mensuel des enveloppes livret (517xx) sur le flux compte courant.

    Pour chaque enveloppe active (config/enveloppes_livret.xml) disposant d'un solde [AN]
    ou de dotations programmées dans les échéanciers d'abonnements :
      - solde_dispo      = max(0, solde_courant + dotation_mois)
      - rapatriement     = min(charge_budgetee_mois, solde_dispo)
      - manque           = max(0, charge_budgetee_mois - rapatriement)
      - solde_fin_mois   = solde_dispo - rapatriement
      - ajustement_flux  = rapatriement - dotation_mois

    Le flux compte courant ("Flux libre") vaut : Flux prévu + ajustement_flux.
    - Si une enveloppe est déjà lissée au même montant en classe 6 : rapatriement == dotation -> 0,00 € (zéro double comptage).
    - Si une enveloppe provisionne une charge future (ex. Taxe Foncière d'octobre) :
      retrait de la dotation de Janv. à Sept., reprise plafonnée au solde disponible en Octobre.
    """
    from modules.banque.enveloppes_data import charger_config_enveloppes_xml

    par_mois_vide = {
        m: {
            "dotations": ZERO_DECIMAL,
            "rapatriements": ZERO_DECIMAL,
            "ajustement": ZERO_DECIMAL,
            "manque": ZERO_DECIMAL,
            "solde_enveloppes": ZERO_DECIMAL,
            "details": [],
        }
        for m in range(1, 13)
    }
    resultat_vide = {
        "actif": False,
        "solde_initial_enveloppes": ZERO_DECIMAL,
        "par_mois": par_mois_vide,
        "total_dotations": ZERO_DECIMAL,
        "total_rapatriements": ZERO_DECIMAL,
        "total_ajustement": ZERO_DECIMAL,
        "total_manque": ZERO_DECIMAL,
        "alertes_sous_provision": [],
    }

    try:
        cfg_env = charger_config_enveloppes_xml(chemin_enveloppes_xml)
    except (FileNotFoundError, ValueError):
        return resultat_vide

    enveloppes_actives = [e for e in cfg_env.get("enveloppes", []) if e.get("actif", True)]
    if not enveloppes_actives:
        return resultat_vide

    comptes_env = {e["compte"] for e in enveloppes_actives}
    soldes_init: dict[str, Decimal] = {c: ZERO_DECIMAL for c in comptes_env}
    dotations_par_env: dict[str, dict[int, Decimal]] = {
        c: {m: ZERO_DECIMAL for m in range(1, 13)} for c in comptes_env
    }
    libelles_plan: dict[str, str] = {}

    conn = get_connection()
    cur = conn.cursor()
    try:
        placeholders_env = ",".join("?" for _ in comptes_env)
        params_env = list(comptes_env)

        # 1. Libellés du plan de comptes pour les enveloppes sans libellé XML
        cur.execute(
            f"""
            SELECT TRIM(id_compte) AS id_compte, libelle
            FROM plan_de_comptes
            WHERE annee = ? AND TRIM(id_compte) IN ({placeholders_env});
            """,
            [int(annee), *params_env],
        )
        for r in cur.fetchall():
            libelles_plan[str(r["id_compte"])] = str(r["libelle"] or "")

        # 2. Soldes d'ouverture [AN] des comptes d'enveloppes sur l'exercice
        cur.execute(
            f"""
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(SUM(m.debit - m.credit), 0) AS solde_an
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ?
              AND o.type_op = 'OUVERTURE'
              AND TRIM(m.id_compte) IN ({placeholders_env})
            GROUP BY TRIM(m.id_compte);
            """,
            [int(annee), *params_env],
        )
        for r in cur.fetchall():
            cpt_e = str(r["id_compte"])
            val_an = arrondir_decimal(r["solde_an"])
            soldes_init[cpt_e] = val_an if val_an > ZERO_DECIMAL else ZERO_DECIMAL

        # 3. Dotations programmées dans les échéanciers d'abonnements (mois 1..12)
        cur.execute(
            """
            SELECT e.id_echeance, e.mois, e.montant,
                   TRIM(COALESCE(e.compte_debit, '')) AS compte_debit,
                   TRIM(COALESCE(e.compte_credit, '')) AS compte_credit
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON a.id_abonnement = e.id_abonnement
            WHERE e.annee = ?
              AND e.montant > 0
              AND (e.statut = 'COMPTABILISEE' OR (e.statut = 'A_VENIR' AND a.actif = 1));
            """,
            (int(annee),),
        )
        rows_ech = cur.fetchall()

        lignes_multi: dict[int, list[tuple[str, Decimal, Decimal]]] = {}
        if rows_ech:
            ids_ech = [int(r["id_echeance"]) for r in rows_ech]
            ph_ech = ",".join("?" for _ in ids_ech)
            cur.execute(
                f"""
                SELECT id_echeance, TRIM(id_compte) AS id_compte, debit, credit
                FROM abonnements_echeances_lignes
                WHERE id_echeance IN ({ph_ech});
                """,
                ids_ech,
            )
            for rl in cur.fetchall():
                lignes_multi.setdefault(int(rl["id_echeance"]), []).append(
                    (
                        str(rl["id_compte"]),
                        arrondir_decimal(rl["debit"]),
                        arrondir_decimal(rl["credit"]),
                    )
                )

        for r in rows_ech:
            id_e = int(r["id_echeance"])
            m_ech = int(r["mois"])
            if not (1 <= m_ech <= 12):
                continue
            if id_e in lignes_multi:
                for cpt_l, deb_l, cred_l in lignes_multi[id_e]:
                    if cpt_l in comptes_env:
                        net_dot = arrondir_decimal(deb_l - cred_l)
                        if net_dot > ZERO_DECIMAL:
                            dotations_par_env[cpt_l][m_ech] = arrondir_decimal(
                                dotations_par_env[cpt_l][m_ech] + net_dot
                            )
            else:
                cpt_deb = str(r["compte_debit"])
                if cpt_deb in comptes_env:
                    dotations_par_env[cpt_deb][m_ech] = arrondir_decimal(
                        dotations_par_env[cpt_deb][m_ech] + arrondir_decimal(r["montant"])
                    )
    finally:
        conn.close()

    # Identifier les enveloppes réellement dotées ou disposant d'un solde initial
    env_utiles = []
    for e in enveloppes_actives:
        cpt_e = e["compte"]
        tot_dot = sum(dotations_par_env[cpt_e].values(), ZERO_DECIMAL)
        if tot_dot > ZERO_DECIMAL or soldes_init[cpt_e] > ZERO_DECIMAL:
            env_utiles.append(e)

    if not env_utiles:
        return resultat_vide

    # Extraire les charges budgétées par mois et par compte 5 chiffres
    if budgets_mois is None:
        ech_data = charger_echeances_abonnements_exercice(annee, chemin_xml=chemin_xml)
        budgets_mois = {
            m: calculer_budget_pour_mois(annee, m, chemin_xml=chemin_xml, _ech_data=ech_data)
            for m in range(1, 13)
        }

    charges_par_mois: dict[int, dict[str, Decimal]] = {m: {} for m in range(1, 13)}
    for m in range(1, 13):
        bm = budgets_mois.get(m)
        if not bm:
            continue
        for lig in bm.get("lignes", []):
            if lig.get("type") != "rubrique" or lig.get("id") != "charges_decaissables":
                continue
            for dc in lig.get("details_comptes", []):
                cpt_c = str(dc.get("id_compte", "")).strip()
                mnt_c = arrondir_decimal(dc.get("montant", ZERO_DECIMAL))
                if cpt_c:
                    charges_par_mois[m][cpt_c] = arrondir_decimal(
                        charges_par_mois[m].get(cpt_c, ZERO_DECIMAL) + mnt_c
                    )

    par_mois = {
        m: {
            "dotations": ZERO_DECIMAL,
            "rapatriements": ZERO_DECIMAL,
            "ajustement": ZERO_DECIMAL,
            "manque": ZERO_DECIMAL,
            "solde_enveloppes": ZERO_DECIMAL,
            "details": [],
        }
        for m in range(1, 13)
    }
    alertes_sous_provision: list[dict] = []
    solde_init_total = arrondir_decimal(
        sum((soldes_init[e["compte"]] for e in env_utiles), ZERO_DECIMAL)
    )

    for e in env_utiles:
        cpt_e = e["compte"]
        lib_e = e.get("libelle") or libelles_plan.get(cpt_e) or cpt_e
        solde_courant = soldes_init[cpt_e]
        for m in range(1, 13):
            dot = dotations_par_env[cpt_e][m]
            chg = ZERO_DECIMAL
            for cpt_c, mnt_c in charges_par_mois[m].items():
                if _compte_matche_enveloppe(cpt_c, e["charges"], e["exclure"]):
                    chg = arrondir_decimal(chg + mnt_c)
            if chg < ZERO_DECIMAL:
                chg = ZERO_DECIMAL

            solde_dispo = arrondir_decimal(solde_courant + dot)
            if solde_dispo < ZERO_DECIMAL:
                solde_dispo = ZERO_DECIMAL
            rap = min(chg, solde_dispo)
            manque = arrondir_decimal(chg - rap)
            if manque < ZERO_DECIMAL:
                manque = ZERO_DECIMAL
            solde_courant = arrondir_decimal(solde_dispo - rap)
            ajust = arrondir_decimal(rap - dot)

            pm = par_mois[m]
            pm["dotations"] = arrondir_decimal(pm["dotations"] + dot)
            pm["rapatriements"] = arrondir_decimal(pm["rapatriements"] + rap)
            pm["ajustement"] = arrondir_decimal(pm["ajustement"] + ajust)
            pm["manque"] = arrondir_decimal(pm["manque"] + manque)
            pm["solde_enveloppes"] = arrondir_decimal(pm["solde_enveloppes"] + solde_courant)

            if dot != ZERO_DECIMAL or chg != ZERO_DECIMAL or manque != ZERO_DECIMAL:
                pm["details"].append(
                    {
                        "compte": cpt_e,
                        "libelle": lib_e,
                        "dotation": dot,
                        "charge_budgetee": chg,
                        "rapatriement": rap,
                        "ajustement": ajust,
                        "manque": manque,
                        "solde_fin_mois": solde_courant,
                    }
                )
            if manque > ZERO_DECIMAL:
                alertes_sous_provision.append(
                    {
                        "mois": m,
                        "nom_mois": NOMS_MOIS_FR[m - 1],
                        "compte": cpt_e,
                        "libelle": lib_e,
                        "charge_budgetee": chg,
                        "rapatriement": rap,
                        "manque": manque,
                    }
                )

    tot_dot = arrondir_decimal(sum((par_mois[m]["dotations"] for m in range(1, 13)), ZERO_DECIMAL))
    tot_rap = arrondir_decimal(sum((par_mois[m]["rapatriements"] for m in range(1, 13)), ZERO_DECIMAL))
    tot_aju = arrondir_decimal(sum((par_mois[m]["ajustement"] for m in range(1, 13)), ZERO_DECIMAL))
    tot_mnq = arrondir_decimal(sum((par_mois[m]["manque"] for m in range(1, 13)), ZERO_DECIMAL))

    return {
        "actif": True,
        "solde_initial_enveloppes": solde_init_total,
        "par_mois": par_mois,
        "total_dotations": tot_dot,
        "total_rapatriements": tot_rap,
        "total_ajustement": tot_aju,
        "total_manque": tot_mnq,
        "alertes_sous_provision": alertes_sous_provision,
    }


def calculer_synthese_12_mois(
    annee: int | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
    chemin_enveloppes_xml: str | None = None,
) -> dict:
    """Calcule la synthèse budgétaire mois par mois (Janvier → Décembre) et la trésorerie cumulée."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    # Trésorerie initiale réelle à l'ouverture de l'exercice [AN]
    etat_init = calculer_tableau_financement(
        annee=ex_cible,
        date_debut=f"01/01/{ex_cible}",
        date_fin=f"31/12/{ex_cible}",
        chemin_xml=chemin_xml,
    )
    treso_courante = arrondir_decimal(
        etat_init["valeurs"].get("treso_initiale", ZERO_DECIMAL)
    )
    treso_depart = treso_courante
    ech_data = charger_echeances_abonnements_exercice(ex_cible, chemin_xml=chemin_xml)

    mois_liste = []
    bms_par_mois: dict[int, dict] = {}
    total_produits = ZERO_DECIMAL
    total_charges = ZERO_DECIMAL
    total_flux = ZERO_DECIMAL

    for m in range(1, 13):
        bm = calculer_budget_pour_mois(
            ex_cible,
            m,
            chemin_xml=chemin_xml,
            treso_initiale=treso_courante,
            _ech_data=ech_data,
        )
        bms_par_mois[m] = bm
        v = bm["valeurs"]
        prod = v.get("produits_encaissables", ZERO_DECIMAL)
        chg = v.get("charges_decaissables", ZERO_DECIMAL)
        caf_nette = v.get("caf_nette", ZERO_DECIMAL)
        flux = bm["flux_prevu"]
        treso_fin = arrondir_decimal(treso_courante + flux)

        mois_liste.append(
            {
                "mois": m,
                "nom_mois": NOMS_MOIS_FR[m - 1],
                "produits": prod,
                "charges": chg,
                "caf_nette": caf_nette,
                "flux_prevu": flux,
                "statut": bm["statut"],
                "treso_fin_mois": treso_fin,
                "nb_reports": bm["nb_reports_janvier"],
            }
        )
        total_produits = arrondir_decimal(total_produits + prod)
        total_charges = arrondir_decimal(total_charges + chg)
        total_flux = arrondir_decimal(total_flux + flux)
        treso_courante = treso_fin

    lissage_env = calculer_lissage_enveloppes_exercice(
        ex_cible,
        budgets_mois=bms_par_mois,
        chemin_xml=chemin_xml,
        chemin_enveloppes_xml=chemin_enveloppes_xml,
    )
    for m_item in mois_liste:
        lm = lissage_env["par_mois"][m_item["mois"]]
        flux_libre = arrondir_decimal(m_item["flux_prevu"] + lm["ajustement"])
        treso_env_m = lm["solde_enveloppes"]
        treso_courant_m = arrondir_decimal(m_item["treso_fin_mois"] - treso_env_m)
        m_item["ajustement_enveloppes"] = lm["ajustement"]
        m_item["flux_libre"] = flux_libre
        m_item["statut_libre"] = statut_equilibre_budget(flux_libre)
        m_item["manque_enveloppes"] = lm["manque"]
        m_item["details_enveloppes"] = lm["details"]
        m_item["treso_env_fin_mois"] = treso_env_m
        m_item["treso_courant_fin_mois"] = treso_courant_m

    total_flux_libre = arrondir_decimal(total_flux + lissage_env["total_ajustement"])
    treso_env_init = lissage_env["solde_initial_enveloppes"]
    treso_courant_init = arrondir_decimal(treso_depart - treso_env_init)
    treso_env_fin = mois_liste[-1]["treso_env_fin_mois"] if mois_liste else ZERO_DECIMAL
    treso_courant_fin = (
        mois_liste[-1]["treso_courant_fin_mois"] if mois_liste else treso_courante
    )

    return {
        "annee": ex_cible,
        "treso_initiale": treso_depart,
        "treso_env_initiale": treso_env_init,
        "treso_courant_initiale": treso_courant_init,
        "mois": mois_liste,
        "total_produits": total_produits,
        "total_charges": total_charges,
        "total_flux": total_flux,
        "statut_annuel": statut_equilibre_budget(total_flux),
        "treso_finale_prevue": treso_courante,
        "treso_env_finale": treso_env_fin,
        "treso_courant_finale": treso_courant_fin,
        "enveloppes_actives": lissage_env["actif"],
        "total_ajustement_enveloppes": lissage_env["total_ajustement"],
        "total_flux_libre": total_flux_libre,
        "statut_libre_annuel": statut_equilibre_budget(total_flux_libre),
        "alertes_sous_provision": lissage_env["alertes_sous_provision"],
    }


def _ratios_mois_pour_periode(
    annee: int,
    date_debut: str,
    date_fin: str,
    prorata_jours: bool = False,
) -> dict[int, Decimal]:
    """Calcule la pondération de chaque mois calendaire couvert par [date_debut, date_fin].

    - prorata_jours=False (défaut, budget par enveloppes mensuelles) : tout mois entamé
      compte pour 1 mois entier dès le 1er du mois.
    - prorata_jours=True (utilisé pour l'atterrissage 31/12 en cours de mois) : fraction
      exacte au nombre de jours couverts.
    """
    dt_deb = datetime.strptime(date_debut.strip(), "%d/%m/%Y").date()
    dt_fin = datetime.strptime(date_fin.strip(), "%d/%m/%Y").date()
    ratios: dict[int, Decimal] = {}
    for m in range(1, 13):
        nb_jours_mois = calendar.monthrange(annee, m)[1]
        m_deb = date(annee, m, 1)
        m_fin = date(annee, m, nb_jours_mois)
        ov_deb = max(dt_deb, m_deb)
        ov_fin = min(dt_fin, m_fin)
        if ov_deb <= ov_fin:
            if not prorata_jours or (ov_deb == m_deb and ov_fin == m_fin):
                ratios[m] = Decimal("1")
            else:
                jours_couverts = (ov_fin - ov_deb).days + 1
                ratios[m] = Decimal(jours_couverts) / Decimal(nb_jours_mois)
    return ratios


def calculer_suivi_budget(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
    prorata_jours: bool = False,
) -> dict:
    """Compare le Budget Prévisionnel (mois 1..12) au Réalisé (Tableau de financement) sur une période."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    d_deb = date_debut or f"01/01/{ex_cible}"
    d_fin = date_fin or f"31/12/{ex_cible}"

    etat_reel = calculer_tableau_financement(
        annee=ex_cible, date_debut=d_deb, date_fin=d_fin, chemin_xml=chemin_xml
    )
    ratios = _ratios_mois_pour_periode(
        ex_cible, d_deb, d_fin, prorata_jours=prorata_jours
    )
    libelles = _charger_libelles_comptes(ex_cible)

    # Agrégation du budget prévu sur les mois couverts (saisi + échéanciers + ajustements + transferts + reports Janvier)
    prevu_par_rub_cpt: dict[tuple[str, str], Decimal] = {}
    echeances_periode_map: dict[tuple[str, str], Decimal] = {}
    ajustements_periode_map: dict[tuple[str, str], Decimal] = {}
    transferts_periode_map: dict[tuple[str, str], Decimal] = {}
    ech_data = charger_echeances_abonnements_exercice(ex_cible, chemin_xml=chemin_xml)
    reports_janvier_map = charger_reports_budget_janvier(ex_cible) if 1 in ratios else {}
    for m, ratio in ratios.items():
        b_m = charger_budget_mois(ex_cible, m)
        for (id_rub, id_cpt), mnt in b_m.items():
            part = arrondir_decimal(mnt * ratio)
            if part != ZERO_DECIMAL:
                prevu_par_rub_cpt[(id_rub, id_cpt)] = arrondir_decimal(
                    prevu_par_rub_cpt.get((id_rub, id_cpt), ZERO_DECIMAL) + part
                )
        for (id_rub, id_cpt), ech_val in ech_data["par_mois"].get(m, {}).items():
            part_e = arrondir_decimal(ech_val * ratio)
            if part_e != ZERO_DECIMAL:
                prevu_par_rub_cpt[(id_rub, id_cpt)] = arrondir_decimal(
                    prevu_par_rub_cpt.get((id_rub, id_cpt), ZERO_DECIMAL) + part_e
                )
                echeances_periode_map[(id_rub, id_cpt)] = arrondir_decimal(
                    echeances_periode_map.get((id_rub, id_cpt), ZERO_DECIMAL) + part_e
                )
        a_m = charger_ajustements_budget_mois(ex_cible, m)
        for (id_rub, id_cpt), aju_val in a_m.items():
            part_a = arrondir_decimal(aju_val * ratio)
            if part_a != ZERO_DECIMAL:
                prevu_par_rub_cpt[(id_rub, id_cpt)] = arrondir_decimal(
                    prevu_par_rub_cpt.get((id_rub, id_cpt), ZERO_DECIMAL) + part_a
                )
                ajustements_periode_map[(id_rub, id_cpt)] = arrondir_decimal(
                    ajustements_periode_map.get((id_rub, id_cpt), ZERO_DECIMAL) + part_a
                )
        t_m = charger_impact_transferts_mois(ex_cible, m)
        for (id_rub, id_cpt), trf_val in t_m.items():
            part_t = arrondir_decimal(trf_val * ratio)
            if part_t != ZERO_DECIMAL:
                prevu_par_rub_cpt[(id_rub, id_cpt)] = arrondir_decimal(
                    prevu_par_rub_cpt.get((id_rub, id_cpt), ZERO_DECIMAL) + part_t
                )
                transferts_periode_map[(id_rub, id_cpt)] = arrondir_decimal(
                    transferts_periode_map.get((id_rub, id_cpt), ZERO_DECIMAL) + part_t
                )
    # Ajout explicite des reliquats budgétaires N-1 sur Janvier (non proratisés : acquis au 01/01)
    for (id_rub, id_cpt), rep_val in reports_janvier_map.items():
        prevu_par_rub_cpt[(id_rub, id_cpt)] = arrondir_decimal(
            prevu_par_rub_cpt.get((id_rub, id_cpt), ZERO_DECIMAL) + rep_val
        )

    valeurs_prevues: dict[str, Decimal] = {}
    lignes_comparatif: list[dict] = []

    for ligne_r in etat_reel["lignes"]:
        if ligne_r["type"] == "section":
            continue

        if ligne_r["type"] == "rubrique":
            rid = ligne_r["id"]
            realise = arrondir_decimal(ligne_r["montant"])

            if ligne_r["sens"] == "SOLDE_OUVERTURE":
                prevu = realise
                details_comptes = []
            else:
                reel_par_cpt = {
                    c["id_compte"]: arrondir_decimal(c["montant"])
                    for c in ligne_r.get("details_comptes", [])
                }
                prevu_cpts = {
                    cpt: mnt
                    for (r_id, cpt), mnt in prevu_par_rub_cpt.items()
                    if r_id == rid
                }
                tous_cpts = sorted(set(reel_par_cpt.keys()) | set(prevu_cpts.keys()))
                prevu = ZERO_DECIMAL
                details_comptes = []
                for cpt in tous_cpts:
                    p_val = prevu_cpts.get(cpt, ZERO_DECIMAL)
                    r_val = reel_par_cpt.get(cpt, ZERO_DECIMAL)
                    prevu = arrondir_decimal(prevu + p_val)
                    ecart_c = arrondir_decimal(r_val - p_val)
                    pct_c = (
                        float((r_val / p_val) * Decimal("100"))
                        if p_val > ZERO_DECIMAL
                        else None
                    )
                    details_comptes.append(
                        {
                            "id_compte": cpt,
                            "libelle_compte": libelles.get(cpt, "Compte inconnu"),
                            "prevu": p_val,
                            "echeances_abo": echeances_periode_map.get((rid, cpt), ZERO_DECIMAL),
                            "report_n_moins_1": reports_janvier_map.get((rid, cpt), ZERO_DECIMAL),
                            "ajustement_net": ajustements_periode_map.get((rid, cpt), ZERO_DECIMAL),
                            "transfert_net": transferts_periode_map.get((rid, cpt), ZERO_DECIMAL),
                            "realise": r_val,
                            "ecart": ecart_c,
                            "pct": pct_c,
                        }
                    )

            valeurs_prevues[rid] = prevu
            ecart = arrondir_decimal(realise - prevu)
            pct = (
                float((realise / prevu) * Decimal("100"))
                if prevu > ZERO_DECIMAL
                else None
            )
            lignes_comparatif.append(
                {
                    "id": rid,
                    "type": "rubrique",
                    "niveau": "rubrique",
                    "libelle": ligne_r["libelle"],
                    "sens": ligne_r["sens"],
                    "inclure": ligne_r["inclure"],
                    "exclure": ligne_r["exclure"],
                    "prevu": prevu,
                    "realise": realise,
                    "ecart": ecart,
                    "pct": pct,
                    "details_comptes": details_comptes,
                }
            )
        else:
            tid = ligne_r["id"]
            realise = arrondir_decimal(ligne_r["montant"])
            prevu = evaluer_formule_securisee(ligne_r["formule"], valeurs_prevues)
            valeurs_prevues[tid] = prevu
            ecart = arrondir_decimal(realise - prevu)
            pct = (
                float((realise / prevu) * Decimal("100"))
                if prevu != ZERO_DECIMAL
                else None
            )
            lignes_comparatif.append(
                {
                    "id": tid,
                    "type": "total",
                    "niveau": ligne_r["niveau"],
                    "libelle": ligne_r["libelle"],
                    "formule": ligne_r["formule"],
                    "prevu": prevu,
                    "realise": realise,
                    "ecart": ecart,
                    "pct": pct,
                    "details_comptes": [],
                }
            )

    flux_prevu = valeurs_prevues.get("flux_attendu", ZERO_DECIMAL)
    flux_reel = etat_reel["valeurs"].get("flux_attendu", ZERO_DECIMAL)

    return {
        "annee": ex_cible,
        "date_debut": d_deb,
        "date_fin": d_fin,
        "lignes": lignes_comparatif,
        "valeurs_prevues": valeurs_prevues,
        "valeurs_reelles": etat_reel["valeurs"],
        "flux_prevu": flux_prevu,
        "statut_prevu": statut_equilibre_budget(flux_prevu),
        "flux_reel": flux_reel,
        "statut_reel": statut_equilibre_budget(flux_reel),
        "nb_reports_janvier": len(reports_janvier_map),
    }


def calculer_matrice_budget_12_mois(
    annee: int | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
    uniquement_non_nuls: bool = False,
) -> dict:
    """Construit la matrice budgétaire 12 mois (Lignes = Rubriques / Racines / Comptes 5 ch. ; Colonnes = Jan..Déc + Total).

    Inclut les reliquats N-1 sur Janvier, les sous-totaux du Tableau de financement (CAF brute,
    CAF nette, Trésorerie potentielle, Flux attendu) et la Trésorerie cumulée en fin de mois.
    """
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    cfg = charger_config_etat_xml(chemin_xml)

    # 1. Plan de comptes complet (racines + comptes 5 chiffres)
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT TRIM(id_compte) AS id_compte, libelle, est_racine
            FROM plan_de_comptes
            WHERE annee = ?
            ORDER BY id_compte ASC;
            """,
            (ex_cible,),
        )
        rows_plan = cur.fetchall()
    finally:
        conn.close()

    racines_lib: dict[str, str] = {}
    comptes_5: list[tuple[str, str]] = []
    for r in rows_plan:
        cid = str(r["id_compte"])
        lib = str(r["libelle"] or "").strip()
        if int(r["est_racine"]) > 0:
            racines_lib[cid] = lib
        else:
            comptes_5.append((cid, lib))

    # 2. Chargement des 12 mois + échéanciers dynamiques + ajustements + transferts + reports N-1 sur Janvier
    budgets_par_mois = {m: charger_budget_mois(ex_cible, m) for m in range(1, 13)}
    ech_data = charger_echeances_abonnements_exercice(ex_cible, chemin_xml=chemin_xml)
    ajustements_par_mois = {m: charger_ajustements_budget_mois(ex_cible, m) for m in range(1, 13)}
    transferts_par_mois = {m: charger_impact_transferts_mois(ex_cible, m) for m in range(1, 13)}
    reports_janv = charger_reports_budget_janvier(ex_cible)

    # 3. Trésorerie initiale réelle [AN]
    etat_init = calculer_tableau_financement(
        annee=ex_cible,
        date_debut=f"01/01/{ex_cible}",
        date_fin=f"31/12/{ex_cible}",
        chemin_xml=chemin_xml,
    )
    treso_initiale = arrondir_decimal(
        etat_init["valeurs"].get("treso_initiale", ZERO_DECIMAL)
    )

    valeurs_eval_par_mois: dict[int, dict[str, Decimal]] = {m: {} for m in range(1, 13)}
    lignes: list[dict] = []

    for elem in cfg["elements"]:
        if elem["type"] == "section":
            continue

        if elem["type"] == "rubrique":
            if elem["sens"] == "SOLDE_OUVERTURE":
                for m in range(1, 13):
                    valeurs_eval_par_mois[m][elem["id"]] = treso_initiale
                continue

            rid = elem["id"]
            inclure = elem["inclure"]
            exclure = elem["exclure"]

            rub_mois = [ZERO_DECIMAL] * 12
            comptes_eligibles_data: list[dict] = []
            racines_totaux: dict[str, list[Decimal]] = {}

            for cid, lib in comptes_5:
                if not _compte_dans_perimetre(cid, inclure, exclure):
                    continue
                saisis_m = [
                    budgets_par_mois[m].get((rid, cid), ZERO_DECIMAL)
                    for m in range(1, 13)
                ]
                ech_m = [
                    ech_data["par_mois"][m].get((rid, cid), ZERO_DECIMAL)
                    for m in range(1, 13)
                ]
                aju_m = [
                    ajustements_par_mois[m].get((rid, cid), ZERO_DECIMAL)
                    for m in range(1, 13)
                ]
                trf_m = [
                    transferts_par_mois[m].get((rid, cid), ZERO_DECIMAL)
                    for m in range(1, 13)
                ]
                rep_janv = reports_janv.get((rid, cid), ZERO_DECIMAL)
                vals_m = [
                    arrondir_decimal(
                        saisis_m[idx]
                        + ech_m[idx]
                        + aju_m[idx]
                        + trf_m[idx]
                        + (rep_janv if idx == 0 else ZERO_DECIMAL)
                    )
                    for idx in range(12)
                ]
                tot_c = arrondir_decimal(sum(vals_m, ZERO_DECIMAL))
                est_non_nul = any(v != ZERO_DECIMAL for v in vals_m)

                for idx in range(12):
                    rub_mois[idx] = arrondir_decimal(rub_mois[idx] + vals_m[idx])

                # Agrégation sur les racines de longueur 2, 3, 4 existantes dans le plan
                for lg in (2, 3, 4):
                    pref = cid[:lg]
                    if pref in racines_lib:
                        if pref not in racines_totaux:
                            racines_totaux[pref] = [ZERO_DECIMAL] * 12
                        for idx in range(12):
                            racines_totaux[pref][idx] = arrondir_decimal(
                                racines_totaux[pref][idx] + vals_m[idx]
                            )

                if uniquement_non_nuls and not est_non_nul:
                    continue

                comptes_eligibles_data.append(
                    {
                        "id_compte": cid,
                        "libelle": lib,
                        "saisis_mois": saisis_m,
                        "echeances_mois": ech_m,
                        "est_variable_abo": ech_data["details"].get((rid, cid), {}).get("est_variable", False),
                        "valeurs_mois": vals_m,
                        "report_janvier": rep_janv,
                        "total": tot_c,
                    }
                )

            for m in range(1, 13):
                valeurs_eval_par_mois[m][rid] = rub_mois[m - 1]

            rub_total = arrondir_decimal(sum(rub_mois, ZERO_DECIMAL))
            lignes.append(
                {
                    "type": "rubrique",
                    "id": rid,
                    "id_rubrique": rid,
                    "code": "",
                    "libelle": elem["libelle"],
                    "valeurs_mois": rub_mois,
                    "total": rub_total,
                    "niveau": 0,
                }
            )

            # Insertion ordonnée des racines (2/3/4 ch.) et comptes 5 chiffres
            racines_a_afficher = set()
            for c_data in comptes_eligibles_data:
                cid = c_data["id_compte"]
                for lg in (2, 3, 4):
                    pref = cid[:lg]
                    if pref in racines_totaux:
                        racines_a_afficher.add(pref)

            entrees_triees: list[tuple[str, str, dict]] = []
            for r_code in sorted(racines_a_afficher):
                r_vals = racines_totaux[r_code]
                if uniquement_non_nuls and not any(v != ZERO_DECIMAL for v in r_vals):
                    continue
                entrees_triees.append(
                    (
                        r_code,
                        "racine",
                        {
                            "type": "racine",
                            "id": f"{rid}__{r_code}",
                            "id_rubrique": rid,
                            "code": r_code,
                            "libelle": racines_lib[r_code],
                            "valeurs_mois": r_vals,
                            "total": arrondir_decimal(sum(r_vals, ZERO_DECIMAL)),
                            "niveau": len(r_code) - 1,
                        },
                    )
                )
            for c_data in comptes_eligibles_data:
                entrees_triees.append(
                    (
                        c_data["id_compte"],
                        "compte",
                        {
                            "type": "compte",
                            "id": f"{rid}__{c_data['id_compte']}",
                            "id_rubrique": rid,
                            "id_compte": c_data["id_compte"],
                            "code": c_data["id_compte"],
                            "libelle": c_data["libelle"],
                            "saisis_mois": c_data["saisis_mois"],
                            "echeances_mois": c_data["echeances_mois"],
                            "est_variable_abo": c_data["est_variable_abo"],
                            "valeurs_mois": c_data["valeurs_mois"],
                            "report_janvier": c_data["report_janvier"],
                            "total": c_data["total"],
                            "niveau": 3,
                        },
                    )
                )

            # Tri lexicographique sur le code : chaque racine précède naturellement ses enfants !
            entrees_triees.sort(key=lambda x: (x[0], 0 if x[1] == "racine" else 1))
            for _, _, item in entrees_triees:
                lignes.append(item)

        else:
            tid = elem["id"]
            tot_mois = []
            for m in range(1, 13):
                v_m = evaluer_formule_securisee(elem["formule"], valeurs_eval_par_mois[m])
                valeurs_eval_par_mois[m][tid] = v_m
                tot_mois.append(v_m)
            if tid == "treso_nette":
                continue
            lignes.append(
                {
                    "type": "total",
                    "id": tid,
                    "id_rubrique": None,
                    "code": "",
                    "libelle": elem["libelle"],
                    "valeurs_mois": tot_mois,
                    "total": arrondir_decimal(sum(tot_mois, ZERO_DECIMAL)),
                    "niveau": 0,
                }
            )

    flux_mois = [
        valeurs_eval_par_mois[m].get("flux_attendu", ZERO_DECIMAL) for m in range(1, 13)
    ]
    flux_total = arrondir_decimal(sum(flux_mois, ZERO_DECIMAL))

    treso_fin_mois: list[Decimal] = []
    cumul = treso_initiale
    for f in flux_mois:
        cumul = arrondir_decimal(cumul + f)
        treso_fin_mois.append(cumul)

    return {
        "annee": ex_cible,
        "treso_initiale": treso_initiale,
        "lignes": lignes,
        "flux_mois": flux_mois,
        "flux_total": flux_total,
        "treso_fin_mois": treso_fin_mois,
        "treso_finale": treso_fin_mois[-1] if treso_fin_mois else treso_initiale,
        "nb_reports_janvier": len(reports_janv),
    }


def calculer_atterrissage_exercice(
    annee: int | None = None,
    date_reference: date | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> dict:
    """Calcule l'atterrissage (Forecast) au 31/12 : Réalisé jusqu'à date_ref + Prévu révisé restant."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    ref = date_reference or session.obtenir_date_du_jour()
    debut_an = date(ex_cible, 1, 1)
    fin_an = date(ex_cible, 12, 31)

    suivi_annuel = calculer_suivi_budget(
        annee=ex_cible,
        date_debut=f"01/01/{ex_cible}",
        date_fin=f"31/12/{ex_cible}",
        chemin_xml=chemin_xml,
    )

    if ref < debut_an:
        # Exercice futur : 0 % réalisé, 100 % prévu restant
        date_coupure_str = f"01/01/{ex_cible}"
        valeurs_real_a_date = {k: ZERO_DECIMAL for k in suivi_annuel["valeurs_prevues"]}
        valeurs_real_a_date["treso_initiale"] = suivi_annuel["valeurs_reelles"].get(
            "treso_initiale", ZERO_DECIMAL
        )
        valeurs_prev_restant = dict(suivi_annuel["valeurs_prevues"])
        valeurs_prev_restant["treso_initiale"] = ZERO_DECIMAL
    elif ref >= fin_an:
        # Exercice terminé / passé : 100 % réalisé, 0 % prévu restant
        date_coupure_str = f"31/12/{ex_cible}"
        valeurs_real_a_date = dict(suivi_annuel["valeurs_reelles"])
        valeurs_prev_restant = {k: ZERO_DECIMAL for k in suivi_annuel["valeurs_prevues"]}
    else:
        date_coupure_str = ref.strftime("%d/%m/%Y")
        suivi_ecoule = calculer_suivi_budget(
            annee=ex_cible,
            date_debut=f"01/01/{ex_cible}",
            date_fin=date_coupure_str,
            chemin_xml=chemin_xml,
        )
        lendemain = (ref + timedelta(days=1)).strftime("%d/%m/%Y")
        suivi_restant = calculer_suivi_budget(
            annee=ex_cible,
            date_debut=lendemain,
            date_fin=f"31/12/{ex_cible}",
            chemin_xml=chemin_xml,
            prorata_jours=True,
        )
        valeurs_real_a_date = dict(suivi_ecoule["valeurs_reelles"])
        valeurs_prev_restant = dict(suivi_restant["valeurs_prevues"])
        # La trésorerie initiale ne doit pas être comptée deux fois
        valeurs_prev_restant["treso_initiale"] = ZERO_DECIMAL

    valeurs_atterrissage: dict[str, Decimal] = {}
    valeurs_real_calc: dict[str, Decimal] = {}
    valeurs_prev_calc: dict[str, Decimal] = {}
    lignes_att: list[dict] = []

    for l in suivi_annuel["lignes"]:
        lid = l["id"]
        budget_an = arrondir_decimal(l["prevu"])

        if l["type"] == "rubrique":
            real_date = arrondir_decimal(valeurs_real_a_date.get(lid, ZERO_DECIMAL))
            if l.get("sens") == "SOLDE_OUVERTURE":
                prev_reste = ZERO_DECIMAL
                att = real_date
            else:
                prev_reste = arrondir_decimal(valeurs_prev_restant.get(lid, ZERO_DECIMAL))
                att = arrondir_decimal(real_date + prev_reste)
            valeurs_real_calc[lid] = real_date
            valeurs_prev_calc[lid] = prev_reste
            valeurs_atterrissage[lid] = att
        else:
            real_date = evaluer_formule_securisee(l["formule"], valeurs_real_calc)
            prev_reste = evaluer_formule_securisee(l["formule"], valeurs_prev_calc)
            att = evaluer_formule_securisee(l["formule"], valeurs_atterrissage)
            valeurs_real_calc[lid] = real_date
            valeurs_prev_calc[lid] = prev_reste
            valeurs_atterrissage[lid] = att

        ecart_att = arrondir_decimal(att - budget_an)
        lignes_att.append(
            {
                "id": lid,
                "type": l["type"],
                "niveau": l.get("niveau", "rubrique"),
                "sens": l.get("sens"),
                "libelle": l["libelle"],
                "budget_annuel": budget_an,
                "realise_a_date": real_date,
                "prevu_restant": prev_reste,
                "atterrissage": att,
                "ecart": ecart_att,
            }
        )

    flux_att = valeurs_atterrissage.get("flux_attendu", ZERO_DECIMAL)
    treso_att = valeurs_atterrissage.get("treso_nette", ZERO_DECIMAL)
    treso_bud = suivi_annuel["valeurs_prevues"].get("treso_nette", ZERO_DECIMAL)

    return {
        "annee": ex_cible,
        "date_coupure": date_coupure_str,
        "lignes": lignes_att,
        "flux_atterrissage": flux_att,
        "statut_atterrissage": statut_equilibre_budget(flux_att),
        "treso_budget_fin_an": treso_bud,
        "treso_atterrissage_fin_an": treso_att,
        "ecart_treso_fin_an": arrondir_decimal(treso_att - treso_bud),
    }


def exporter_matrice_budget_csv(
    annee: int | None = None,
    uniquement_non_nuls: bool = False,
    dossier: str | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> tuple[bool, str]:
    """Exporte la Matrice Budgétaire 12 mois en CSV (; / UTF-8 BOM) compatible LibreOffice Calc."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    mat = calculer_matrice_budget_12_mois(
        annee=ex_cible,
        chemin_xml=chemin_xml,
        uniquement_non_nuls=uniquement_non_nuls,
    )
    import core.parametres as parametres

    cible_dir = dossier or parametres.obtenir_dossier_exports_analyse()
    os.makedirs(cible_dir, exist_ok=True)
    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    chemin = os.path.join(cible_dir, f"budget_matrice_12mois_{ex_cible}_{horodatage}.csv")

    def _f(v: Decimal) -> str:
        return f"{float(v):.2f}".replace(".", ",")

    try:
        with open(chemin, mode="w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow([f"MATRICE BUDGÉTAIRE 12 MOIS - EXERCICE {ex_cible}"])
            writer.writerow(["Trésorerie initiale [AN]", _f(mat["treso_initiale"])])
            writer.writerow([])
            writer.writerow(["TYPE", "CODE", "RUBRIQUE / COMPTE", *NOMS_MOIS_FR, "TOTAL ANNUEL"])

            for l in mat["lignes"]:
                writer.writerow(
                    [
                        l["type"].upper(),
                        l.get("code", ""),
                        l["libelle"],
                        *[_f(v) for v in l["valeurs_mois"]],
                        _f(l["total"]),
                    ]
                )

            writer.writerow([])
            writer.writerow(
                [
                    "SYNTHESE",
                    "",
                    "= FLUX DU MOIS",
                    *[_f(v) for v in mat["flux_mois"]],
                    _f(mat["flux_total"]),
                ]
            )
            writer.writerow(
                [
                    "SYNTHESE",
                    "",
                    "= TRÉSORERIE FIN DE MOIS",
                    *[_f(v) for v in mat["treso_fin_mois"]],
                    _f(mat["treso_finale"]),
                ]
            )
        return True, f"Export CSV réussi : {chemin}"
    except Exception as exc:
        return False, f"Erreur lors de l'export CSV : {exc}"


def controler_alignement_budget_tresorerie(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> dict:
    """Vérifie l'alignement permanent entre la comptabilité budgétaire et la comptabilité de trésorerie.

    Contrôle 3 axes complémentaires :
    1. Cohérence des échéanciers d'abonnements : pour chaque échéance de l'exercice,
       l'impact budgétaire (`flux_attendu`) doit être strictement égal à l'impact réel
       sur les comptes de trésorerie du `<perimetre_controle>` (512 + 517 + 53, hors 50 & 59).
    2. Bouclage Réalisé <-> Trésorerie sur la période :
       `Tréso initiale [AN] + Flux prévu + Écart (Réalisé - Prévu) == Solde réel trésorerie`.
    3. Prérequis métier : présence d'abonnements actifs sans échéances générées sur l'exercice.
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    d_deb = date_debut or f"01/01/{ex_cible}"
    d_fin = date_fin or f"31/12/{ex_cible}"

    cfg = charger_config_etat_xml(chemin_xml)
    rubriques = [
        e
        for e in cfg["elements"]
        if e["type"] == "rubrique" and e["sens"] != "SOLDE_OUVERTURE"
    ]
    ctrl_cfg = cfg.get("controle") or {}
    incl_treso = ctrl_cfg.get("inclure") or ("5",)
    excl_treso = ctrl_cfg.get("exclure") or ("50", "59")

    # 1. Vérification échéance par échéance (Impact Budget == Impact Trésorerie)
    ech_data = charger_echeances_abonnements_exercice(ex_cible, chemin_xml=chemin_xml)
    anomalies_echeances: list[dict] = []

    for ech in ech_data["echeances_brutes"]:
        lignes_ech = ech["lignes"]
        comptes_piece = {cpt for cpt, _, _ in lignes_ech}

        impact_treso = ZERO_DECIMAL
        valeurs_eval: dict[str, Decimal] = {r["id"]: ZERO_DECIMAL for r in rubriques}
        valeurs_eval["treso_initiale"] = ZERO_DECIMAL

        for cpt, deb, cred in lignes_ech:
            if _compte_dans_perimetre(cpt, incl_treso, excl_treso):
                impact_treso = arrondir_decimal(impact_treso + deb - cred)
            id_rub, mnt_rub = _associer_ligne_abonnement_rubrique(
                cpt, deb, cred, rubriques, comptes_piece=comptes_piece
            )
            if id_rub and mnt_rub != ZERO_DECIMAL:
                valeurs_eval[id_rub] = arrondir_decimal(
                    valeurs_eval.get(id_rub, ZERO_DECIMAL) + mnt_rub
                )

        for elem in cfg["elements"]:
            if elem["type"] == "total":
                valeurs_eval[elem["id"]] = evaluer_formule_securisee(
                    elem["formule"], valeurs_eval
                )

        impact_budget = arrondir_decimal(
            valeurs_eval.get("flux_attendu", valeurs_eval.get("treso_potentielle", ZERO_DECIMAL))
        )
        ecart = arrondir_decimal(impact_budget - impact_treso)
        if abs(ecart) >= CENTIME:
            anomalies_echeances.append(
                {
                    "id_echeance": ech["id_echeance"],
                    "id_abonnement": ech["id_abonnement"],
                    "mois": ech["mois"],
                    "nom_mois": NOMS_MOIS_FR[ech["mois"] - 1],
                    "date_echeance": ech["date_echeance"],
                    "libelle": ech["libelle"],
                    "statut": ech["statut"],
                    "impact_treso": impact_treso,
                    "impact_budget": impact_budget,
                    "ecart": ecart,
                    "comptes": sorted(comptes_piece),
                }
            )

    # 2. Bouclage Réalisé <-> Trésorerie sur la période
    etat_reel = calculer_tableau_financement(
        annee=ex_cible, date_debut=d_deb, date_fin=d_fin, chemin_xml=chemin_xml
    )
    suivi = calculer_suivi_budget(
        annee=ex_cible, date_debut=d_deb, date_fin=d_fin, chemin_xml=chemin_xml
    )
    treso_initiale = arrondir_decimal(
        etat_reel["valeurs"].get("treso_initiale", ZERO_DECIMAL)
    )
    flux_prevu = arrondir_decimal(suivi["flux_prevu"])
    flux_reel = arrondir_decimal(suivi["flux_reel"])
    ecart_flux = arrondir_decimal(flux_reel - flux_prevu)
    treso_attendue_fin = arrondir_decimal(treso_initiale + flux_prevu + ecart_flux)

    ctrl_res = etat_reel.get("controle") or {}
    solde_reel_treso = arrondir_decimal(ctrl_res.get("solde_reel", treso_attendue_fin))
    ecart_bouclage_treso = arrondir_decimal(treso_attendue_fin - solde_reel_treso)

    nb_abos_sans_ech = ech_data["nb_abonnements_actifs_sans_echeances"]
    est_aligne = (
        abs(ecart_bouclage_treso) < CENTIME
        and len(anomalies_echeances) == 0
        and nb_abos_sans_ech == 0
    )

    return {
        "annee": ex_cible,
        "date_debut": d_deb,
        "date_fin": d_fin,
        "est_aligne": est_aligne,
        "treso_initiale": treso_initiale,
        "flux_prevu": flux_prevu,
        "flux_reel": flux_reel,
        "ecart_flux": ecart_flux,
        "treso_attendue_fin": treso_attendue_fin,
        "solde_reel_treso": solde_reel_treso,
        "ecart_bouclage_treso": ecart_bouclage_treso,
        "nb_echeances_controlees": ech_data["nb_echeances_actives"],
        "anomalies_echeances": anomalies_echeances,
        "nb_abonnements_actifs_sans_echeances": nb_abos_sans_ech,
    }


def _diagnostiquer_ecriture_budget_treso(
    lignes: list[tuple[str, Decimal, Decimal]],
    rubriques: list[dict],
    elements: list[dict],
    incl_treso: tuple[str, ...],
    excl_treso: tuple[str, ...],
    date_op: str = "",
    type_op: str = "COURANTE",
) -> dict:
    """Évalue l'écart Budget <-> Trésorerie d'une écriture (pièce ou échéance) et pose un diagnostic précis."""
    comptes_piece = {cpt for cpt, _, _ in lignes}
    impact_treso = ZERO_DECIMAL
    tot_deb = ZERO_DECIMAL
    tot_cred = ZERO_DECIMAL
    valeurs_eval: dict[str, Decimal] = {r["id"]: ZERO_DECIMAL for r in rubriques}
    valeurs_eval["treso_initiale"] = ZERO_DECIMAL

    comptes_hors: set[str] = set()
    comptes_doubles: set[str] = set()

    for cpt, deb, cred in lignes:
        tot_deb = arrondir_decimal(tot_deb + deb)
        tot_cred = arrondir_decimal(tot_cred + cred)
        dans_treso = _compte_dans_perimetre(cpt, incl_treso, excl_treso)
        if dans_treso:
            impact_treso = arrondir_decimal(impact_treso + deb - cred)

        # Détecte les rubriques XML qui matchent cette ligne
        rubs_matchees: list[tuple[str, Decimal]] = []
        for rub in rubriques:
            if not _compte_dans_perimetre(cpt, rub["inclure"], rub["exclure"]):
                continue
            excl_piece = rub.get("exclure_si_piece_contient") or ()
            if excl_piece and any(
                cpt_p.startswith(pref) for cpt_p in comptes_piece for pref in excl_piece
            ):
                continue
            sens = rub["sens"]
            val_r = ZERO_DECIMAL
            if sens == "CREDIT_MOINS_DEBIT":
                val_r = arrondir_decimal(cred - deb)
            elif sens == "DEBIT_MOINS_CREDIT":
                val_r = arrondir_decimal(deb - cred)
            elif sens == "CREDIT_ONLY" and cred > ZERO_DECIMAL:
                val_r = arrondir_decimal(cred)
            elif sens == "DEBIT_ONLY" and deb > ZERO_DECIMAL:
                val_r = arrondir_decimal(deb)
            if val_r != ZERO_DECIMAL:
                rubs_matchees.append((rub["id"], val_r))

        if len(rubs_matchees) > 1:
            comptes_doubles.add(cpt)
        if rubs_matchees:
            # Somme sur toutes les rubriques matchées (comme moteur_etats.py)
            for rid, vr in rubs_matchees:
                valeurs_eval[rid] = arrondir_decimal(valeurs_eval.get(rid, ZERO_DECIMAL) + vr)
        elif not dans_treso and (deb > ZERO_DECIMAL or cred > ZERO_DECIMAL):
            comptes_hors.add(cpt)

    for elem in elements:
        if elem["type"] == "total":
            valeurs_eval[elem["id"]] = evaluer_formule_securisee(
                elem["formule"], valeurs_eval
            )

    impact_budget = arrondir_decimal(
        valeurs_eval.get("flux_attendu", valeurs_eval.get("treso_potentielle", ZERO_DECIMAL))
    )
    ecart = arrondir_decimal(impact_budget - impact_treso)

    code_cause = "OK"
    cause = "Aligné"
    conseil = ""
    if abs(ecart) >= CENTIME:
        if abs(tot_deb - tot_cred) >= CENTIME:
            code_cause = "PIECE_DESEQUILIBREE"
            cause = f"Pièce déséquilibrée (Débit {tot_deb:.2f} € ≠ Crédit {tot_cred:.2f} €)"
            conseil = "Corrigez l'équilibre Débit/Crédit de la pièce au Journal (Menu 1.1.1)."
        elif comptes_doubles:
            c_str = ", ".join(sorted(comptes_doubles))
            code_cause = "DOUBLE_COUVERTURE_XML"
            cause = f"Double couverture XML sur : {c_str}"
            conseil = "Vérifiez les balises <inclure>/<exclure> de config/analyse_financement_et_budget.xml."
        elif (
            date_op.startswith("01/01/")
            and type_op == "COURANTE"
            and abs(impact_treso) >= CENTIME
            and any(c.startswith(("10", "11", "12")) for c in comptes_hors)
        ):
            c_str = ", ".join(sorted(comptes_hors))
            code_cause = "AN_MAL_TYPE"
            cause = f"À-nouveau [AN] probablement mal typé (comptes : {c_str})"
            conseil = "Marquez cette pièce en écriture d'ouverture [AN] avec la touche [O] dans le Journal."
        elif comptes_hors:
            c_str = ", ".join(sorted(comptes_hors))
            code_cause = "COMPTE_HORS_PERIMETRE_XML"
            cause = f"Compte(s) hors périmètre budget XML : {c_str}"
            conseil = (
                "Vérifiez l'imputation (ex. compte 68/10/11 contre banque) ou ajustez "
                "config/analyse_financement_et_budget.xml."
            )
        else:
            code_cause = "AUTRE_ECART_XML"
            cause = "Écart entre rubriques XML et trésorerie"
            conseil = "Vérifiez la cohérence des rubriques dans config/analyse_financement_et_budget.xml."

    return {
        "impact_treso": impact_treso,
        "impact_budget": impact_budget,
        "ecart": ecart,
        "code_cause": code_cause,
        "cause": cause,
        "conseil": conseil,
        "comptes": sorted(comptes_piece),
        "comptes_hors_perimetre": sorted(comptes_hors),
    }


def auditer_causes_desalignement_tresorerie(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> dict:
    """Audit automatique expliquant les causes exactes de tout désalignement Budget <-> Trésorerie.

    Scanne :
    1. Les pièces comptables COURANTE de la période pour isoler chaque pièce où
       impact_budget != impact_treso et diagnostiquer sa cause probable.
    2. Les échéances d'abonnements en anomalie avec leur cause probable.
    3. Les abonnements actifs sans échéances générées sur l'exercice.
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    d_deb = date_debut or f"01/01/{ex_cible}"
    d_fin = date_fin or f"31/12/{ex_cible}"
    dt_deb = datetime.strptime(d_deb.strip(), "%d/%m/%Y").date()
    dt_fin = datetime.strptime(d_fin.strip(), "%d/%m/%Y").date()

    ctrl = controler_alignement_budget_tresorerie(
        annee=ex_cible, date_debut=d_deb, date_fin=d_fin, chemin_xml=chemin_xml
    )
    cfg = charger_config_etat_xml(chemin_xml)
    rubriques = [
        e
        for e in cfg["elements"]
        if e["type"] == "rubrique" and e["sens"] != "SOLDE_OUVERTURE"
    ]
    ctrl_cfg = cfg.get("controle") or {}
    incl_treso = ctrl_cfg.get("inclure") or ("5",)
    excl_treso = ctrl_cfg.get("exclure") or ("50", "59")

    # 1. Audit pièce par pièce des opérations COURANTE de la période
    pieces_fautives: list[dict] = []
    abonnements_sans_echeances: list[dict] = []

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT id_op, num_piece, date_op, libelle, COALESCE(type_op, 'COURANTE') AS type_op
            FROM operations
            WHERE annee = ? AND COALESCE(type_op, 'COURANTE') = 'COURANTE'
            ORDER BY id_op ASC;
            """,
            (ex_cible,),
        )
        ops_periode = []
        for r in cur.fetchall():
            try:
                dt_op = datetime.strptime(str(r["date_op"]).strip()[:10], "%d/%m/%Y").date()
            except ValueError:
                continue
            if dt_deb <= dt_op <= dt_fin:
                ops_periode.append(dict(r))

        mvts_par_op: dict[int, list[tuple[str, Decimal, Decimal]]] = {}
        if ops_periode:
            ids_op = [int(o["id_op"]) for o in ops_periode]
            placeholders = ",".join("?" for _ in ids_op)
            cur.execute(
                f"""
                SELECT id_op, TRIM(id_compte) AS id_compte, debit, credit
                FROM mouvements
                WHERE id_op IN ({placeholders})
                ORDER BY rowid ASC;
                """,
                ids_op,
            )
            for rm in cur.fetchall():
                mvts_par_op.setdefault(int(rm["id_op"]), []).append(
                    (
                        str(rm["id_compte"]),
                        arrondir_decimal(rm["debit"]),
                        arrondir_decimal(rm["credit"]),
                    )
                )

        cur.execute(
            """
            SELECT a.id_abonnement, a.libelle, a.date_debut, a.date_fin
            FROM abonnements a
            WHERE a.actif = 1
              AND NOT EXISTS (
                  SELECT 1 FROM abonnements_echeances e
                  WHERE e.id_abonnement = a.id_abonnement AND e.annee = ?
              )
            ORDER BY a.libelle ASC;
            """,
            (ex_cible,),
        )
        abonnements_sans_echeances = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    for op in ops_periode:
        lignes_op = mvts_par_op.get(int(op["id_op"]), [])
        if not lignes_op:
            continue
        diag = _diagnostiquer_ecriture_budget_treso(
            lignes_op,
            rubriques,
            cfg["elements"],
            incl_treso,
            excl_treso,
            date_op=str(op["date_op"] or ""),
            type_op=str(op["type_op"] or "COURANTE"),
        )
        if abs(diag["ecart"]) >= CENTIME:
            pieces_fautives.append(
                {
                    "categorie": "PIECE",
                    "reference": f"PIÈCE #{op['num_piece']}",
                    "id_op": int(op["id_op"]),
                    "num_piece": int(op["num_piece"]),
                    "date": str(op["date_op"] or ""),
                    "libelle": str(op["libelle"] or "").strip(),
                    "impact_treso": diag["impact_treso"],
                    "impact_budget": diag["impact_budget"],
                    "ecart": diag["ecart"],
                    "code_cause": diag["code_cause"],
                    "cause": diag["cause"],
                    "conseil": diag["conseil"],
                    "comptes": diag["comptes"],
                    "lignes": lignes_op,
                }
            )

    # 2. Enrichissement des anomalies d'échéances d'abonnements
    ech_data = charger_echeances_abonnements_exercice(ex_cible, chemin_xml=chemin_xml)
    anomalies_ech_enrichies: list[dict] = []
    for ech in ech_data["echeances_brutes"]:
        diag = _diagnostiquer_ecriture_budget_treso(
            ech["lignes"],
            rubriques,
            cfg["elements"],
            incl_treso,
            excl_treso,
            date_op=ech["date_echeance"],
            type_op="COURANTE",
        )
        if abs(diag["ecart"]) >= CENTIME:
            anomalies_ech_enrichies.append(
                {
                    "categorie": "ECHEANCE",
                    "reference": f"ÉCH. {NOMS_MOIS_FR[ech['mois'] - 1][:3].upper()}",
                    "id_echeance": ech["id_echeance"],
                    "mois": ech["mois"],
                    "date": ech["date_echeance"],
                    "libelle": ech["libelle"],
                    "impact_treso": diag["impact_treso"],
                    "impact_budget": diag["impact_budget"],
                    "ecart": diag["ecart"],
                    "code_cause": diag["code_cause"],
                    "cause": diag["cause"],
                    "conseil": diag["conseil"],
                    "comptes": diag["comptes"],
                    "lignes": ech["lignes"],
                }
            )

    # 3. Liste unifiée des causes pour l'interface
    causes: list[dict] = list(pieces_fautives) + list(anomalies_ech_enrichies)
    for abo in abonnements_sans_echeances:
        causes.append(
            {
                "categorie": "ABONNEMENT",
                "reference": "ABONN.",
                "date": str(abo.get("date_debut") or ""),
                "libelle": str(abo.get("libelle") or "").strip(),
                "impact_treso": ZERO_DECIMAL,
                "impact_budget": ZERO_DECIMAL,
                "ecart": ZERO_DECIMAL,
                "code_cause": "ABONNEMENT_SANS_ECHEANCE",
                "cause": f"Abonnement actif sans échéances générées sur {ex_cible}",
                "conseil": f"Ouvrez Menu 4.1 (Échéanciers) pour synchroniser/générer les échéances {ex_cible}.",
                "comptes": [],
                "lignes": [],
            }
        )

    somme_ecarts_pieces = arrondir_decimal(
        sum((p["ecart"] for p in pieces_fautives), ZERO_DECIMAL)
    )
    ecart_reel_explique = abs(somme_ecarts_pieces - ctrl["ecart_bouclage_treso"]) < CENTIME

    return {
        "controle": ctrl,
        "causes": causes,
        "pieces_fautives": pieces_fautives,
        "anomalies_echeances": anomalies_ech_enrichies,
        "abonnements_sans_echeances": abonnements_sans_echeances,
        "somme_ecarts_pieces": somme_ecarts_pieces,
        "ecart_reel_explique_100pct": ecart_reel_explique,
    }


def charger_config_fongibilite_xml(
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> dict:
    """Charge les règles de fongibilité budgétaire (<fongibilite_budget>) depuis le XML.

    Retourne :
      - `compte_excedent_treso` (défaut '51240')
      - `compte_banque_courant` (défaut '51210')
      - `sanctuarises` : tuple de préfixes/comptes jamais prélevés automatiquement.
    """
    import xml.etree.ElementTree as ET

    defaut = {
        "compte_excedent_treso": "51240",
        "compte_banque_courant": "51210",
        "sanctuarises": (
            "601",
            "613",
            "616",
            "625",
            "62620",
            "62630",
            "63",
            "641",
            "647",
            "6511",
            "66",
            "678",
            "69",
        ),
    }
    try:
        tree = ET.parse(chemin_xml)
        root = tree.getroot()
        fong = root.find("fongibilite_budget")
        if fong is None:
            return defaut
        sanct = tuple(
            (el.text or "").strip()
            for el in fong.findall("sanctuarise")
            if (el.text or "").strip()
        )
        return {
            "compte_excedent_treso": (
                fong.get("compte_excedent_treso", "51240") or "51240"
            ).strip(),
            "compte_banque_courant": (
                fong.get("compte_banque_courant", "51210") or "51210"
            ).strip(),
            "sanctuarises": sanct,
        }
    except Exception:
        return defaut


def _est_compte_sanctuarise(id_compte: str, sanctuarises: tuple[str, ...]) -> bool:
    """Vérifie si un compte appartient à un préfixe ou compte sanctuarisé."""
    cpt = str(id_compte or "").strip()
    return any(cpt.startswith(pref) for pref in sanctuarises if pref)


def _solde_compte_tresorerie(annee: int, id_compte: str) -> Decimal:
    """Retourne le solde réel (Débit - Crédit) d'un compte 512xx sur l'exercice (OUVERTURE + COURANTE)."""
    cpt = str(id_compte or "").strip()
    if not cpt:
        return ZERO_DECIMAL
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(m.debit - m.credit), 0.0) AS solde
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') IN ('OUVERTURE', 'COURANTE')
              AND m.id_compte = ?;
            """,
            (int(annee), cpt),
        ).fetchone()
        return arrondir_decimal(row["solde"] if row else 0.0)
    finally:
        conn.close()


def proposer_equilibrage_budget_periode(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    libelle_periode: str = "",
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> dict:
    """Propose des transferts d'équilibrage selon le principe de fongibilité budgétaire (LOLF).

    Hiérarchie en 4 passes sur `charges_decaissables` (CAF brute) :
      1. Passe 1 — Intra-famille (même racine 3 chiffres, ex. 606, 643), hors sanctuarisés.
      2. Passe 2 — Intra-chapitre (même racine 2 chiffres, ex. 64, 60), hors sanctuarisés.
      3. Passe 3 — Inter-chapitres (autres comptes 6xxxx non sanctuarisés).
      4. Passe 4 — Relais Excédent de trésorerie (`51240`, configurable en XML) :
         si un dépassement reste non couvert après les passes 1 à 3 et que `51240`
         dispose d'un solde positif, propose un ajustement ponctuel tracé (`AJUSTEMENT_TRESO`).

    Les comptes déclarés `<sanctuarise>` dans `config/analyse_financement_et_budget.xml`
    ne sont jamais prélevés automatiquement comme source de transfert.
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    d_deb = date_debut or f"01/01/{ex_cible}"
    d_fin = date_fin or f"31/12/{ex_cible}"
    dt_fin = datetime.strptime(d_fin.strip(), "%d/%m/%Y").date()
    mois_imputation = max(1, min(12, dt_fin.month))

    cfg_fong = charger_config_fongibilite_xml(chemin_xml)
    sanctuarises = cfg_fong["sanctuarises"]
    cpt_exc_treso = cfg_fong["compte_excedent_treso"]
    cpt_bq_courant = cfg_fong["compte_banque_courant"]

    suivi = calculer_suivi_budget(
        annee=ex_cible, date_debut=d_deb, date_fin=d_fin, chemin_xml=chemin_xml
    )

    rub_charges = next(
        (
            l
            for l in suivi["lignes"]
            if l["type"] == "rubrique" and l["id"] == "charges_decaissables"
        ),
        None,
    )
    besoins: list[dict] = []
    excedents_fongibles: list[dict] = []
    excedents_sanctuarises: list[dict] = []

    if rub_charges:
        for c in rub_charges.get("details_comptes", []):
            prevu = arrondir_decimal(c["prevu"])
            realise = arrondir_decimal(c["realise"])
            diff = arrondir_decimal(realise - prevu)
            if diff >= CENTIME:
                besoins.append(
                    {
                        "id_compte": c["id_compte"],
                        "libelle": c["libelle_compte"],
                        "reste": diff,
                    }
                )
            elif diff <= -CENTIME:
                item_exc = {
                    "id_compte": c["id_compte"],
                    "libelle": c["libelle_compte"],
                    "dispo": arrondir_decimal(-diff),
                }
                if _est_compte_sanctuarise(c["id_compte"], sanctuarises):
                    excedents_sanctuarises.append(item_exc)
                else:
                    excedents_fongibles.append(item_exc)

    besoins.sort(key=lambda x: (-x["reste"], x["id_compte"]))
    excedents_fongibles.sort(key=lambda x: (-x["dispo"], x["id_compte"]))

    total_depassements = arrondir_decimal(sum((b["reste"] for b in besoins), ZERO_DECIMAL))
    total_excedents = arrondir_decimal(
        sum((e["dispo"] for e in excedents_fongibles), ZERO_DECIMAL)
    )
    total_excedents_sanctuarises = arrondir_decimal(
        sum((e["dispo"] for e in excedents_sanctuarises), ZERO_DECIMAL)
    )

    lbl_p = (libelle_periode or f"{d_deb} -> {d_fin}").strip()
    propositions: list[dict] = []

    def _executer_passe_transfert(code_passe: str, predicat_fn, tag_fn):
        for b in besoins:
            if b["reste"] < CENTIME:
                continue
            candidats = [
                e
                for e in excedents_fongibles
                if e["dispo"] >= CENTIME
                and e["id_compte"] != b["id_compte"]
                and predicat_fn(e["id_compte"], b["id_compte"])
            ]
            candidats.sort(key=lambda x: (-x["dispo"], x["id_compte"]))
            for src in candidats:
                if b["reste"] < CENTIME:
                    break
                mnt = arrondir_decimal(min(b["reste"], src["dispo"]))
                if mnt < CENTIME:
                    continue
                tag = tag_fn(src["id_compte"], b["id_compte"])
                propositions.append(
                    {
                        "type_proposition": "TRANSFERT",
                        "passe": code_passe,
                        "tag_passe": tag,
                        "mois_source": mois_imputation,
                        "mois_cible": mois_imputation,
                        "nom_mois": NOMS_MOIS_FR[mois_imputation - 1],
                        "id_rubrique_source": "charges_decaissables",
                        "id_compte_source": src["id_compte"],
                        "libelle_source": src["libelle"],
                        "id_rubrique_cible": "charges_decaissables",
                        "id_compte_cible": b["id_compte"],
                        "libelle_cible": b["libelle"],
                        "montant": mnt,
                        "motif": f"Équilibrage auto [{tag}] ({lbl_p})",
                    }
                )
                b["reste"] = arrondir_decimal(b["reste"] - mnt)
                src["dispo"] = arrondir_decimal(src["dispo"] - mnt)

    # Passe 1 : Intra-famille (même racine 3 chiffres)
    _executer_passe_transfert(
        "FAMILLE",
        lambda src_c, cib_c: len(src_c) >= 3 and len(cib_c) >= 3 and src_c[:3] == cib_c[:3],
        lambda src_c, cib_c: f"FAM. {cib_c[:3]}",
    )
    # Passe 2 : Intra-chapitre (même racine 2 chiffres)
    _executer_passe_transfert(
        "CHAPITRE",
        lambda src_c, cib_c: len(src_c) >= 2 and len(cib_c) >= 2 and src_c[:2] == cib_c[:2],
        lambda src_c, cib_c: f"CHAP. {cib_c[:2]}",
    )
    # Passe 3 : Inter-chapitres (autres comptes non sanctuarisés)
    _executer_passe_transfert(
        "INTER",
        lambda src_c, cib_c: True,
        lambda src_c, cib_c: "INTER",
    )

    # Passe 4 : Relais Excédent de trésorerie (51240) si un besoin subsiste
    solde_exc_treso = max(ZERO_DECIMAL, _solde_compte_tresorerie(ex_cible, cpt_exc_treso))
    dispo_exc_treso = solde_exc_treso
    utilise_exc_treso = ZERO_DECIMAL

    if dispo_exc_treso >= CENTIME:
        for b in besoins:
            if b["reste"] < CENTIME or dispo_exc_treso < CENTIME:
                continue
            mnt = arrondir_decimal(min(b["reste"], dispo_exc_treso))
            if mnt < CENTIME:
                continue
            propositions.append(
                {
                    "type_proposition": "AJUSTEMENT_TRESO",
                    "passe": "TRESO_51240",
                    "tag_passe": f"TRÉSO {cpt_exc_treso}",
                    "mois_source": mois_imputation,
                    "mois_cible": mois_imputation,
                    "nom_mois": NOMS_MOIS_FR[mois_imputation - 1],
                    "id_rubrique_source": "treso_nette",
                    "id_compte_source": cpt_exc_treso,
                    "libelle_source": f"Excédent trésorerie ({cpt_exc_treso})",
                    "id_rubrique_cible": "charges_decaissables",
                    "id_compte_cible": b["id_compte"],
                    "libelle_cible": b["libelle"],
                    "montant": mnt,
                    "motif": f"Couverture via {cpt_exc_treso} ({lbl_p})",
                }
            )
            b["reste"] = arrondir_decimal(b["reste"] - mnt)
            dispo_exc_treso = arrondir_decimal(dispo_exc_treso - mnt)
            utilise_exc_treso = arrondir_decimal(utilise_exc_treso + mnt)

    total_couvert = arrondir_decimal(sum((p["montant"] for p in propositions), ZERO_DECIMAL))
    reste_non_couvert = arrondir_decimal(total_depassements - total_couvert)

    return {
        "annee": ex_cible,
        "date_debut": d_deb,
        "date_fin": d_fin,
        "libelle_periode": lbl_p,
        "mois_imputation": mois_imputation,
        "propositions": propositions,
        "total_depassements": total_depassements,
        "total_excedents": total_excedents,
        "total_excedents_sanctuarises": total_excedents_sanctuarises,
        "nb_comptes_sanctuarises": len(excedents_sanctuarises),
        "sanctuarises": sanctuarises,
        "compte_excedent_treso": cpt_exc_treso,
        "compte_banque_courant": cpt_bq_courant,
        "solde_excedent_treso": solde_exc_treso,
        "utilise_excedent_treso": utilise_exc_treso,
        "solde_excedent_treso_apres": arrondir_decimal(solde_exc_treso - utilise_exc_treso),
        "total_couvert": total_couvert,
        "reste_non_couvert": reste_non_couvert,
    }


def appliquer_equilibrage_budget(
    annee: int,
    propositions: list[dict],
    generer_virement_51240: bool = False,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> tuple[bool, str, int]:
    """Enregistre les transferts et ajustements relais 51240 validés par l'utilisateur."""
    ex_cible = int(annee)
    if exercice_est_cloture(ex_cible):
        return (
            False,
            f"REFUS : L'exercice {ex_cible} est clôturé. Équilibrage interdit.",
            0,
        )
    if not propositions:
        return False, "Aucun transfert sélectionné à appliquer.", 0

    nb_transferts = 0
    nb_ajustements = 0
    total_relais_treso = ZERO_DECIMAL

    for p in propositions:
        type_p = (p.get("type_proposition") or "TRANSFERT").upper()
        if type_p == "AJUSTEMENT_TRESO":
            ok, msg = creer_ajustement_budget(
                annee=ex_cible,
                mois=int(p["mois_cible"]),
                id_rubrique=p["id_rubrique_cible"],
                id_compte=p["id_compte_cible"],
                montant=p["montant"],
                motif=p.get("motif", "Couverture via excédent trésorerie"),
            )
            if not ok:
                return (
                    False,
                    f"Erreur après {nb_transferts + nb_ajustements} opération(s) : {msg}",
                    nb_transferts + nb_ajustements,
                )
            nb_ajustements += 1
            total_relais_treso = arrondir_decimal(
                total_relais_treso + arrondir_decimal(p["montant"])
            )
        else:
            ok, msg = creer_transfert_budget(
                annee=ex_cible,
                mois_source=int(p["mois_source"]),
                id_rubrique_source=p["id_rubrique_source"],
                id_compte_source=p["id_compte_source"],
                mois_cible=int(p["mois_cible"]),
                id_rubrique_cible=p["id_rubrique_cible"],
                id_compte_cible=p["id_compte_cible"],
                montant=p["montant"],
                motif=p.get("motif", "Équilibrage auto"),
            )
            if not ok:
                return (
                    False,
                    f"Erreur après {nb_transferts + nb_ajustements} opération(s) : {msg}",
                    nb_transferts + nb_ajustements,
                )
            nb_transferts += 1

    msg_vir = ""
    if generer_virement_51240 and total_relais_treso >= CENTIME:
        cfg_fong = charger_config_fongibilite_xml(chemin_xml)
        cpt_exc = cfg_fong["compte_excedent_treso"]
        cpt_bq = cfg_fong["compte_banque_courant"]
        from modules.comptabilite.journal_data import (
            chercher_libelle_compte,
            creer_operation_vide,
            enregistrer_mouvements_operation,
        )

        if chercher_libelle_compte(cpt_exc, annee=ex_cible) and chercher_libelle_compte(
            cpt_bq, annee=ex_cible
        ):
            dt_j = session.obtenir_date_du_jour()
            date_vir = (
                dt_j.strftime("%d/%m/%Y")
                if dt_j.year == ex_cible
                else f"31/12/{ex_cible}"
            )
            lib_vir = f"Virement excédent trésorerie ({cpt_exc} -> {cpt_bq})"
            id_op = creer_operation_vide(ex_cible, date_vir, lib_vir)
            enregistrer_mouvements_operation(
                id_op,
                [
                    [cpt_bq, float(total_relais_treso), 0.0],
                    [cpt_exc, 0.0, float(total_relais_treso)],
                ],
            )
            msg_vir = f" + virement comptable {cpt_exc}->{cpt_bq} ({total_relais_treso:.2f} €)"

    nb_tot = nb_transferts + nb_ajustements
    parties = []
    if nb_transferts:
        parties.append(f"{nb_transferts} transfert(s)")
    if nb_ajustements:
        parties.append(f"{nb_ajustements} ajustement(s) relais trésorerie")
    return (
        True,
        f"Succès : {' et '.join(parties)} enregistré(s){msg_vir}.",
        nb_tot,
    )


def charger_moyennes_realise_n_moins_1(
    annee: int, chemin_xml: str = CONFIG_FINANCEMENT_PATH
) -> dict[tuple[str, str], Decimal]:
    """Retourne {(id_rubrique, id_compte): moyenne_mensuelle_reelle_N_moins_1} pour aider au calibrage.

    Retourne {} si l'exercice N-1 n'existe pas encore en base.
    """
    an_n1 = int(annee) - 1
    conn = get_connection()
    try:
        existe = conn.execute(
            "SELECT 1 FROM exercices WHERE annee = ? LIMIT 1;",
            (an_n1,),
        ).fetchone()
    finally:
        conn.close()
    if not existe:
        return {}

    etat_n1 = calculer_tableau_financement(
        annee=an_n1,
        date_debut=f"01/01/{an_n1}",
        date_fin=f"31/12/{an_n1}",
        chemin_xml=chemin_xml,
    )
    res: dict[tuple[str, str], Decimal] = {}
    for ligne in etat_n1.get("lignes", []):
        if ligne.get("type") != "rubrique" or ligne.get("sens") == "SOLDE_OUVERTURE":
            continue
        rid = ligne["id"]
        for c in ligne.get("details_comptes", []):
            moy = arrondir_decimal(arrondir_decimal(c["montant"]) / Decimal("12"))
            if abs(moy) >= CENTIME:
                res[(rid, c["id_compte"])] = moy
    return res


def calculer_resume_revisions_budget(
    annee: int, chemin_xml: str = CONFIG_FINANCEMENT_PATH
) -> dict:
    """Synthétise les révisions budgétaires en cours d'année (Budget initial vs Budget révisé)."""
    ex_cible = int(annee)
    cfg = charger_config_etat_xml(chemin_xml)
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT id_rubrique, COUNT(*) AS nb, COALESCE(SUM(montant), 0.0) AS tot
            FROM budget_ajustements
            WHERE annee = ?
            GROUP BY id_rubrique;
            """,
            (ex_cible,),
        )
        rows_aj = cur.fetchall()
        cur.execute(
            "SELECT COUNT(*) AS nb FROM budget_transferts WHERE annee = ?;",
            (ex_cible,),
        )
        nb_transferts = int(cur.fetchone()["nb"] or 0)
    except Exception:
        rows_aj = []
        nb_transferts = 0
    finally:
        conn.close()

    nb_ajustements = sum(int(r["nb"] or 0) for r in rows_aj)
    valeurs_aj: dict[str, Decimal] = {
        e["id"]: ZERO_DECIMAL for e in cfg["elements"] if e["type"] == "rubrique"
    }
    for r in rows_aj:
        valeurs_aj[str(r["id_rubrique"])] = arrondir_decimal(r["tot"] or 0)
    for elem in cfg["elements"]:
        if elem["type"] == "total":
            valeurs_aj[elem["id"]] = evaluer_formule_securisee(
                elem["formule"], valeurs_aj
            )
    impact_flux_ajust = arrondir_decimal(
        valeurs_aj.get("flux_attendu", valeurs_aj.get("treso_potentielle", ZERO_DECIMAL))
    )

    synth = calculer_synthese_12_mois(ex_cible, chemin_xml=chemin_xml)
    flux_revise = arrondir_decimal(synth["total_flux"])
    flux_initial = arrondir_decimal(flux_revise - impact_flux_ajust)

    return {
        "annee": ex_cible,
        "nb_ajustements": nb_ajustements,
        "nb_transferts": nb_transferts,
        "impact_flux_ajustements": impact_flux_ajust,
        "flux_initial_annuel": flux_initial,
        "flux_revise_annuel": flux_revise,
    }


def calculer_decomposition_budget_periode(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    chemin_xml: str = CONFIG_FINANCEMENT_PATH,
) -> dict:
    """Calcule la décomposition complète du budget prévu en 5 couches sur une période.

    Couches séparées par rubrique et par compte 5 chiffres :
      - echeances_abo    (abonnements / échéanciers dynamiques)
      - hors_abonn       (budget libre saisi dans budget_lignes)
      - ajustements      (ajustements ponctuels budget_ajustements)
      - transferts       (virements de crédits nets budget_transferts)
      - report_n_moins_1 (reliquats N-1 / initiaux sur Janvier)
      - total            (somme exacte des 5 couches)
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    d_deb = date_debut or f"01/01/{ex_cible}"
    d_fin = date_fin or f"31/12/{ex_cible}"

    cfg = charger_config_etat_xml(chemin_xml)
    ratios = _ratios_mois_pour_periode(ex_cible, d_deb, d_fin, prorata_jours=False)
    libelles = _charger_libelles_comptes(ex_cible)
    ech_data = charger_echeances_abonnements_exercice(ex_cible, chemin_xml=chemin_xml)
    reports_janv = charger_reports_budget_janvier(ex_cible) if 1 in ratios else {}

    abo_map: dict[tuple[str, str], Decimal] = {}
    hors_map: dict[tuple[str, str], Decimal] = {}
    aju_map: dict[tuple[str, str], Decimal] = {}
    trf_map: dict[tuple[str, str], Decimal] = {}

    for m in sorted(ratios.keys()):
        for cle, val in ech_data["par_mois"].get(m, {}).items():
            abo_map[cle] = arrondir_decimal(abo_map.get(cle, ZERO_DECIMAL) + val)
        for cle, val in charger_budget_mois(ex_cible, m).items():
            hors_map[cle] = arrondir_decimal(hors_map.get(cle, ZERO_DECIMAL) + val)
        for cle, val in charger_ajustements_budget_mois(ex_cible, m).items():
            aju_map[cle] = arrondir_decimal(aju_map.get(cle, ZERO_DECIMAL) + val)
        for cle, val in charger_impact_transferts_mois(ex_cible, m).items():
            trf_map[cle] = arrondir_decimal(trf_map.get(cle, ZERO_DECIMAL) + val)

    toutes_cles = (
        set(abo_map.keys())
        | set(hors_map.keys())
        | set(aju_map.keys())
        | set(trf_map.keys())
        | set(reports_janv.keys())
    )

    valeurs_tot: dict[str, Decimal] = {}
    lignes: list[dict] = []

    for elem in cfg["elements"]:
        if elem["type"] == "section":
            continue
        if elem["type"] == "rubrique":
            if elem["sens"] == "SOLDE_OUVERTURE":
                valeurs_tot[elem["id"]] = ZERO_DECIMAL
                continue
            rid = elem["id"]
            cpts = sorted({cpt for (r_id, cpt) in toutes_cles if r_id == rid})
            r_abo = ZERO_DECIMAL
            r_hors = ZERO_DECIMAL
            r_aju = ZERO_DECIMAL
            r_trf = ZERO_DECIMAL
            r_rep = ZERO_DECIMAL
            r_tot = ZERO_DECIMAL
            details_comptes: list[dict] = []
            for cpt in cpts:
                cle = (rid, cpt)
                v_abo = abo_map.get(cle, ZERO_DECIMAL)
                v_hors = hors_map.get(cle, ZERO_DECIMAL)
                v_aju = aju_map.get(cle, ZERO_DECIMAL)
                v_trf = trf_map.get(cle, ZERO_DECIMAL)
                v_rep = reports_janv.get(cle, ZERO_DECIMAL)
                v_tot = arrondir_decimal(v_abo + v_hors + v_aju + v_trf + v_rep)
                if (
                    v_abo == ZERO_DECIMAL
                    and v_hors == ZERO_DECIMAL
                    and v_aju == ZERO_DECIMAL
                    and v_trf == ZERO_DECIMAL
                    and v_rep == ZERO_DECIMAL
                ):
                    continue
                r_abo = arrondir_decimal(r_abo + v_abo)
                r_hors = arrondir_decimal(r_hors + v_hors)
                r_aju = arrondir_decimal(r_aju + v_aju)
                r_trf = arrondir_decimal(r_trf + v_trf)
                r_rep = arrondir_decimal(r_rep + v_rep)
                r_tot = arrondir_decimal(r_tot + v_tot)
                details_comptes.append(
                    {
                        "id_compte": cpt,
                        "libelle_compte": libelles.get(cpt, "Compte inconnu"),
                        "echeances_abo": v_abo,
                        "hors_abonn": v_hors,
                        "ajustements": v_aju,
                        "transferts": v_trf,
                        "report_n_moins_1": v_rep,
                        "total": v_tot,
                    }
                )
            valeurs_tot[rid] = r_tot
            lignes.append(
                {
                    "id": rid,
                    "type": "rubrique",
                    "niveau": "rubrique",
                    "libelle": elem["libelle"],
                    "echeances_abo": r_abo,
                    "hors_abonn": r_hors,
                    "ajustements": r_aju,
                    "transferts": r_trf,
                    "report_n_moins_1": r_rep,
                    "total": r_tot,
                    "details_comptes": details_comptes,
                }
            )
        else:
            tid = elem["id"]
            v_t = evaluer_formule_securisee(elem["formule"], valeurs_tot)
            valeurs_tot[tid] = v_t
            if tid == "treso_nette":
                continue
            lignes.append(
                {
                    "id": tid,
                    "type": "total",
                    "niveau": elem["niveau"],
                    "libelle": elem["libelle"],
                    "echeances_abo": ZERO_DECIMAL,
                    "hors_abonn": ZERO_DECIMAL,
                    "ajustements": ZERO_DECIMAL,
                    "transferts": ZERO_DECIMAL,
                    "report_n_moins_1": ZERO_DECIMAL,
                    "total": v_t,
                    "details_comptes": [],
                }
            )

    flux = valeurs_tot.get("flux_attendu", valeurs_tot.get("treso_potentielle", ZERO_DECIMAL))
    return {
        "annee": ex_cible,
        "date_debut": d_deb,
        "date_fin": d_fin,
        "nb_mois": len(ratios),
        "lignes": lignes,
        "valeurs": valeurs_tot,
        "flux_prevu": flux,
        "statut": statut_equilibre_budget(flux),
    }
