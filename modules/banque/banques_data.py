# ==============================================================================
# FICHIER : modules/banque/banques_data.py
# RÔLE    : Logique métier du module Banque (Comptes IBAN, Importation
#           dédoublonnée, Rapprochement bancaire MANUEL/FORCE/AUTO et Contrôle)
# ==============================================================================
import os
import re
from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

import core.bdd_bank as bdd_bank
import core.session as session
from core.bdd import exercice_est_cloture, get_connection
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    ecart_montants,
    sommer_montants,
    sont_equilibres,
    vers_decimal,
)

COMPTE_PERTE_ECART_CAISSE = "67140"
COMPTE_GAIN_ECART_CAISSE = "77140"

# Ré-exports de rétrocompatibilité depuis le parseur OFX isolé
from modules.banque.ofx_parser import (
    _convertir_date_ofx,
    _convertir_montant_ofx,
    _extraire_balise_ofx,
    calculer_hash_transaction_ofx,
    extraire_identifiants_ofx_depuis_iban,
    normaliser_iban,
    parser_fichier_ofx,
    valider_iban,
)


def creer_ou_maj_compte_bancaire(
    nom_banque: str,
    libelle: str,
    iban: str,
    comptes_lies: List[str],
    bic: str = "",
    solde_initial: float = 0.0,
    id_compte_banque: Optional[int] = None,
    actif: int = 1,
    type_compte: str = "BANQUE",
) -> Tuple[bool, str, Optional[int]]:
    """Crée ou met à jour un compte bancaire (IBAN) ou une caisse (liquide) et ses comptes comptables."""
    bdd_bank.initialiser_tables_banque()

    type_norm = str(type_compte or "BANQUE").strip().upper()
    if type_norm not in ("BANQUE", "CAISSE"):
        return False, f"Type de compte invalide : '{type_compte}'.", None

    nom_banque = (nom_banque or "").strip()
    libelle = (libelle or "").strip()
    bic = re.sub(r"\s+", "", bic or "").upper()

    if type_norm == "CAISSE":
        if not nom_banque:
            nom_banque = "Caisse"
        if not libelle:
            return False, "L'intitulé de la caisse est obligatoire.", None
    else:
        if not nom_banque or not libelle:
            return (
                False,
                "Le nom de la banque et le libellé du compte sont obligatoires.",
                None,
            )

    comptes_uniques = sorted(
        {c.strip() for c in (comptes_lies or []) if c and c.strip()}
    )
    if not comptes_uniques:
        return False, "Vous devez rattacher au moins un compte comptable.", None

    if type_norm == "BANQUE":
        valide, resultat_iban = valider_iban(iban)
        if not valide:
            return False, resultat_iban, None
        iban_clean = resultat_iban
        code_banque_ofx, numero_compte_ofx = extraire_identifiants_ofx_depuis_iban(
            iban_clean
        )
    else:
        # Pour une caisse liquide, aucun IBAN bancaire n'est requis
        iban_saisi = re.sub(r"\s+", "", iban or "").upper()
        iban_clean = iban_saisi if iban_saisi else f"CAISSE-{comptes_uniques[0]}"
        bic = ""
        code_banque_ofx, numero_compte_ofx = "", ""

    conn = get_connection()
    try:
        cur = conn.cursor()
        for num in comptes_uniques:
            cur.execute(
                "SELECT id_compte FROM plan_de_comptes WHERE id_compte = ? LIMIT 1;",
                (num,),
            )
            if not cur.fetchone():
                return (
                    False,
                    f"Le compte comptable '{num}' n'existe pas dans le plan comptable.",
                    None,
                )
            if len(num) != 5:
                return (
                    False,
                    f"Le compte '{num}' n'est pas un compte d'imputation à 5 chiffres.",
                    None,
                )

        if type_norm == "CAISSE" and not (iban or "").strip():
            # Garantir l'unicité de la référence technique CAISSE-xxxxx
            base_ref = iban_clean
            suffixe = 1
            while True:
                cur.execute(
                    "SELECT id_compte_banque FROM comptes_bancaires WHERE iban = ?;",
                    (iban_clean,),
                )
                ex_ref = cur.fetchone()
                if not ex_ref or ex_ref["id_compte_banque"] == id_compte_banque:
                    break
                suffixe += 1
                iban_clean = f"{base_ref}-{suffixe}"

        cur.execute(
            "SELECT id_compte_banque FROM comptes_bancaires WHERE iban = ?;",
            (iban_clean,),
        )
        existant = cur.fetchone()
        if existant and existant["id_compte_banque"] != id_compte_banque:
            return (
                False,
                f"L'identifiant/IBAN {iban_clean} existe déjà pour un autre compte.",
                None,
            )

        if id_compte_banque is None:
            id_cree = bdd_bank.sql_inserer_compte_bancaire(
                cursor=cur,
                nom_banque=nom_banque,
                libelle=libelle,
                iban=iban_clean,
                bic=bic,
                code_banque_ofx=code_banque_ofx,
                numero_compte_ofx=numero_compte_ofx,
                solde_initial=round(float(solde_initial or 0.0), 2),
                actif=actif,
                type_compte=type_norm,
            )
        else:
            bdd_bank.sql_maj_compte_bancaire(
                cursor=cur,
                id_compte_banque=id_compte_banque,
                nom_banque=nom_banque,
                libelle=libelle,
                iban=iban_clean,
                bic=bic,
                code_banque_ofx=code_banque_ofx,
                numero_compte_ofx=numero_compte_ofx,
                solde_initial=round(float(solde_initial or 0.0), 2),
                actif=actif,
                type_compte=type_norm,
            )
            id_cree = id_compte_banque

        bdd_bank.sql_remplacer_liaisons_compte(cur, id_cree, comptes_uniques)
        conn.commit()
        label_type = "Caisse" if type_norm == "CAISSE" else "Compte bancaire"
        return True, f"{label_type} enregistré(e) avec succès.", id_cree
    except Exception as exc:
        conn.rollback()
        return (
            False,
            f"Erreur lors de l'enregistrement : {exc}",
            None,
        )
    finally:
        conn.close()


def lister_comptes_bancaires(uniquement_actifs: bool = False) -> List[Dict]:
    """Retourne la liste des comptes bancaires enrichis avec leurs comptes comptables liés."""
    bdd_bank.initialiser_tables_banque()
    comptes = bdd_bank.sql_lister_comptes_bancaires(uniquement_actifs=uniquement_actifs)
    for c in comptes:
        c["comptes_lies"] = c.get("comptes_rattaches", [])
    return comptes


def obtenir_compte_bancaire(id_compte_banque: int) -> Optional[Dict]:
    """Retourne un compte bancaire par son ID avec ses comptes rattachés."""
    bdd_bank.initialiser_tables_banque()
    compte = bdd_bank.sql_obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        return None
    compte["comptes_lies"] = compte.get("comptes_rattaches", [])
    return compte


def obtenir_compte_principal() -> Optional[Dict]:
    """Retourne le compte bancaire actif marqué comme principal, ou None s'il n'y en a pas."""
    comptes = lister_comptes_bancaires(uniquement_actifs=True)
    for c in comptes:
        if int(c.get("est_principal") or 0) == 1:
            return c
    return None


def definir_compte_principal(id_compte_banque: int) -> Tuple[bool, str]:
    """Définit un compte bancaire actif comme compte principal unique."""
    bdd_bank.initialiser_tables_banque()
    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        return False, "Compte bancaire introuvable."
    if int(compte.get("actif") or 0) != 1:
        return (
            False,
            "Impossible de définir un compte inactif comme compte principal.",
        )

    try:
        bdd_bank.sql_definir_compte_principal(id_compte_banque)
    except Exception as exc:
        return False, f"Erreur lors de la définition du compte principal : {exc}"

    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "BANQUE",
        "COMPTE_PRINCIPAL",
        f"Compte principal défini : {compte['nom_banque']} - {compte['libelle']}",
    )
    return (
        True,
        f"'{compte['nom_banque']} - {compte['libelle']}' est désormais le compte principal ★.",
    )


def supprimer_compte_bancaire(id_compte_banque: int) -> Tuple[bool, str]:
    """Supprime un compte bancaire s'il ne possède aucun relevé importé."""
    bdd_bank.initialiser_tables_banque()
    if bdd_bank.sql_compte_bancaire_a_des_lignes(id_compte_banque):
        return (
            False,
            "Impossible de supprimer ce compte : des relevés y sont déjà importés.",
        )
    bdd_bank.sql_supprimer_compte_bancaire(id_compte_banque)
    return True, "Compte bancaire supprimé."


# ======================================================================
# RAPPROCHEMENT SPÉCIAL CAISSE (LIQUIDE) & ÉCARTS DE CAISSE (67140 / 77140)
# ======================================================================


def calculer_solde_attendu_caisse(
    id_compte_banque: int, annee: Optional[int] = None
) -> Decimal:
    """Calcule le solde comptable attendu (Débit - Crédit) d'une caisse sur l'exercice."""
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte or not compte.get("comptes_lies"):
        return ZERO_DECIMAL

    cpts = [str(c).strip() for c in compte["comptes_lies"] if str(c).strip()]
    placeholders = ",".join("?" for _ in cpts)
    conn = get_connection()
    try:
        row = conn.execute(
            f"""
            SELECT COALESCE(SUM(m.debit), 0.0) AS deb,
                   COALESCE(SUM(m.credit), 0.0) AS cred
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND TRIM(m.id_compte) IN ({placeholders});
            """,
            (ex_cible, *cpts),
        ).fetchone()
    finally:
        conn.close()

    return arrondir_decimal(
        vers_decimal(row["deb"] if row else 0) - vers_decimal(row["cred"] if row else 0)
    )


def valider_rapprochement_caisse(
    id_compte_banque: int,
    montant_reel: float | Decimal | str,
    justification: str = "",
    date_controle: Optional[str] = None,
    annee: Optional[int] = None,
) -> Tuple[bool, str, Optional[Dict]]:
    """Valide un comptage de caisse : génère l'écriture d'écart (67140 perte ou 77140 gain) si besoin."""
    from modules.comptabilite.journal_data import obtenir_prochain_num_piece
    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    if exercice_est_cloture(ex_cible):
        return (
            False,
            f"REFUS : L'exercice {ex_cible} est clôturé. Rapprochement de caisse interdit.",
            None,
        )

    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        return False, "Compte de caisse introuvable.", None
    if str(compte.get("type_compte") or "BANQUE").upper() != "CAISSE":
        return False, "Ce compte n'est pas configuré en type CAISSE.", None

    comptes_lies = [str(c).strip() for c in compte.get("comptes_lies", []) if str(c).strip()]
    if not comptes_lies:
        return False, "Aucun compte comptable (53xxx) n'est rattaché à cette caisse.", None

    try:
        reel_dec = arrondir_decimal(vers_decimal(montant_reel))
    except Exception:
        return False, "Montant réel invalide.", None
    if reel_dec < ZERO_DECIMAL:
        return False, "Le montant réel en caisse ne peut pas être négatif.", None

    date_ctrl = (date_controle or "").strip() or datetime.now().strftime("%d/%m/%Y")
    try:
        dt_ctrl = datetime.strptime(date_ctrl, "%d/%m/%Y")
    except ValueError:
        return False, "Date de contrôle invalide (format JJ/MM/AAAA requis).", None
    if dt_ctrl.year != ex_cible:
        return (
            False,
            f"La date du contrôle ({date_ctrl}) doit appartenir à l'exercice actif ({ex_cible}).",
            None,
        )

    attendu_dec = calculer_solde_attendu_caisse(id_compte_banque, ex_cible)
    ecart_dec = arrondir_decimal(reel_dec - attendu_dec)
    justif_clean = str(justification or "").replace("\n", " ").replace("\r", "").strip()

    if ecart_dec != ZERO_DECIMAL and not justif_clean:
        return (
            False,
            "Une justification est obligatoire lorsqu'un écart de caisse est constaté.",
            None,
        )

    compte_caisse = comptes_lies[0]
    compte_ecart: Optional[str] = None
    if ecart_dec < ZERO_DECIMAL:
        compte_ecart = COMPTE_PERTE_ECART_CAISSE
    elif ecart_dec > ZERO_DECIMAL:
        compte_ecart = COMPTE_GAIN_ECART_CAISSE

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    user_actif = session.obtenir_utilisateur_actif()

    conn = get_connection()
    cur = conn.cursor()
    id_op_cree: Optional[int] = None
    num_piece_cree: Optional[int] = None
    try:
        cur.execute("BEGIN IMMEDIATE;")

        if compte_ecart is not None:
            existe_ecart = cur.execute(
                "SELECT 1 FROM plan_de_comptes WHERE annee = ? AND id_compte = ? AND est_racine = 0 LIMIT 1;",
                (ex_cible, compte_ecart),
            ).fetchone()
            if not existe_ecart:
                conn.rollback()
                return (
                    False,
                    f"Le compte d'écart '{compte_ecart}' est absent du plan de comptes {ex_cible}.",
                    None,
                )

            montant_abs = float(abs(ecart_dec))
            num_piece_cree = obtenir_prochain_num_piece(cur, ex_cible)
            nature = "Perte" if ecart_dec < ZERO_DECIMAL else "Gain"
            libelle_op = f"Écart de caisse ({nature} - {compte['libelle']}) : {justif_clean}"
            cur.execute(
                """
                INSERT INTO operations (
                    annee, num_piece, date_op, libelle, type_op, cree_par, modifie_par
                )
                VALUES (?, ?, ?, ?, 'COURANTE', ?, ?);
                """,
                (ex_cible, num_piece_cree, date_ctrl, libelle_op[:160], user_actif, user_actif),
            )
            id_op_cree = cur.lastrowid

            if ecart_dec < ZERO_DECIMAL:
                # Perte exceptionnelle : Débit 67140 / Crédit compte caisse
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, 0.0, 0);",
                    (id_op_cree, compte_ecart, montant_abs),
                )
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, 0.0, ?, 1);",
                    (id_op_cree, compte_caisse, montant_abs),
                )
            else:
                # Gain exceptionnel : Débit compte caisse / Crédit 77140
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, 0.0, 1);",
                    (id_op_cree, compte_caisse, montant_abs),
                )
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, 0.0, ?, 0);",
                    (id_op_cree, compte_ecart, montant_abs),
                )

        # Marquer les mouvements de caisse de l'exercice comme rapprochés suite au comptage physique
        placeholders = ",".join("?" for _ in comptes_lies)
        cur.execute(
            f"""
            UPDATE mouvements
            SET est_rapproche = 1
            WHERE TRIM(id_compte) IN ({placeholders})
              AND id_op IN (SELECT id_op FROM operations WHERE annee = ?);
            """,
            (*comptes_lies, ex_cible),
        )

        cur.execute(
            """
            INSERT INTO rapprochements_caisse (
                id_compte_banque, annee, date_controle, horodatage,
                montant_attendu, montant_reel, ecart, justification, id_op, utilisateur
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                id_compte_banque,
                ex_cible,
                date_ctrl,
                now_str,
                float(attendu_dec),
                float(reel_dec),
                float(ecart_dec),
                justif_clean,
                id_op_cree,
                user_actif,
            ),
        )
        id_rappro = cur.lastrowid
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors du rapprochement de caisse : {exc}", None
    finally:
        conn.close()

    if ecart_dec == ZERO_DECIMAL:
        msg = f"Caisse '{compte['libelle']}' conforme ({reel_dec:.2f} €). Comptage archivé."
    elif ecart_dec < ZERO_DECIMAL:
        msg = (
            f"Perte de caisse de {abs(ecart_dec):.2f} € constatée (pièce #{num_piece_cree}, "
            f"Débit {compte_ecart} / Crédit {compte_caisse})."
        )
    else:
        msg = (
            f"Gain de caisse de +{ecart_dec:.2f} € constaté (pièce #{num_piece_cree}, "
            f"Débit {compte_caisse} / Crédit {compte_ecart})."
        )

    enregistrer_audit(
        "BANQUE",
        "RAPPRO_CAISSE",
        f"{compte['libelle']} : attendu={attendu_dec:.2f} €, réel={reel_dec:.2f} €, écart={ecart_dec:+.2f} €",
        id_op=id_op_cree,
        annee=ex_cible,
    )
    return (
        True,
        msg,
        {
            "id_rappro_caisse": id_rappro,
            "id_op": id_op_cree,
            "num_piece": num_piece_cree,
            "montant_attendu": attendu_dec,
            "montant_reel": reel_dec,
            "ecart": ecart_dec,
            "compte_ecart": compte_ecart,
        },
    )


def lister_historique_rapprochements_caisse(
    id_compte_banque: int, annee: Optional[int] = None
) -> List[Dict]:
    """Retourne l'historique des comptages de caisse pour un compte et un exercice."""
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT rc.*, o.num_piece
            FROM rapprochements_caisse rc
            LEFT JOIN operations o ON o.id_op = rc.id_op
            WHERE rc.id_compte_banque = ? AND rc.annee = ?
            ORDER BY rc.id_rappro_caisse DESC;
            """,
            (id_compte_banque, ex_cible),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def previsualiser_import_ofx(id_compte_banque: int, chemin_fichier: str) -> Dict:
    """Analyse un fichier OFX et distingue les lignes nouvelles des doublons déjà en base."""
    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        raise ValueError("Compte bancaire introuvable.")

    donnees_ofx = parser_fichier_ofx(chemin_fichier)
    iban = compte["iban"]

    alerte_compte = None
    acct_ofx = (donnees_ofx.get("numero_compte") or "").strip()
    num_attendu = (compte.get("numero_compte_ofx") or "").strip()
    if (
        acct_ofx
        and num_attendu
        and num_attendu not in acct_ofx
        and acct_ofx not in iban
    ):
        alerte_compte = (
            f"Attention : le numéro de compte OFX ({acct_ofx}) diffère "
            f"du compte paramétré ({num_attendu})."
        )

    hashes_candidats = []
    lignes_preparees = []
    for trn in donnees_ofx["transactions"]:
        h = calculer_hash_transaction_ofx(iban, trn["fitid"])
        hashes_candidats.append(h)
        ligne = dict(trn)
        ligne["hash_unique"] = h
        lignes_preparees.append(ligne)

    hashes_existants = bdd_bank.sql_filtrer_hash_existants(hashes_candidats)

    nouvelles = []
    doublons = []
    vus_dans_fichier = set()

    for ligne in lignes_preparees:
        h = ligne["hash_unique"]
        if h in hashes_existants or h in vus_dans_fichier:
            doublons.append(ligne)
        else:
            vus_dans_fichier.add(h)
            nouvelles.append(ligne)

    return {
        "compte": compte,
        "nom_fichier": os.path.basename(chemin_fichier),
        "code_banque": donnees_ofx["code_banque"],
        "numero_compte": acct_ofx,
        "date_debut": donnees_ofx["date_debut"],
        "date_fin": donnees_ofx["date_fin"],
        "solde_releve": donnees_ofx["solde_releve"],
        "alerte_compte": alerte_compte,
        "total_fichier": len(lignes_preparees),
        "nb_nouvelles": len(nouvelles),
        "nb_doublons": len(doublons),
        "nouvelles_lignes": nouvelles,
        "doublons_ignores": doublons,
    }


def importer_releve_ofx(
    id_compte_banque: int, chemin_fichier: str
) -> Tuple[bool, str, Optional[Dict]]:
    """Importe en base les transactions OFX inédites pour un compte bancaire."""
    bdd_bank.initialiser_tables_banque()
    try:
        apercu = previsualiser_import_ofx(id_compte_banque, chemin_fichier)
    except Exception as exc:
        return False, str(exc), None

    nouvelles = apercu["nouvelles_lignes"]
    date_import = datetime.now().strftime("%d/%m/%Y %H:%M")

    id_import = bdd_bank.sql_inserer_import_et_lignes(
        id_compte_banque=id_compte_banque,
        nom_fichier=apercu["nom_fichier"],
        date_import=date_import,
        date_debut_releve=apercu["date_debut"],
        date_fin_releve=apercu["date_fin"],
        solde_releve_fin=apercu["solde_releve"],
        nb_lignes_total=apercu["total_fichier"],
        nouvelles_lignes=nouvelles,
        nb_doublons_ignores=apercu["nb_doublons"],
    )

    resultat = {
        "id_import": id_import,
        "nom_fichier": apercu["nom_fichier"],
        "nb_importees": len(nouvelles),
        "nb_doublons": apercu["nb_doublons"],
        "alerte_compte": apercu["alerte_compte"],
    }
    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "BANQUE",
        "IMPORT_OFX",
        f"Import OFX '{os.path.basename(chemin_fichier)}' ({len(nouvelles)} ligne(s))",
    )
    return True, f"Import terminé ({len(nouvelles)} ligne(s) ajoutée(s)).", resultat


def lister_imports_releves(id_compte_banque: Optional[int] = None) -> List[Dict]:
    """Retourne l'historique des fichiers OFX importés."""
    bdd_bank.initialiser_tables_banque()
    return bdd_bank.sql_lister_imports_releves(id_compte_banque)


def supprimer_import_ofx(id_import: int) -> Tuple[bool, str]:
    """Annule un import OFX si aucune de ses lignes n'est rapprochée."""
    bdd_bank.initialiser_tables_banque()
    if bdd_bank.sql_import_a_des_lignes_rapprochees(id_import):
        return (
            False,
            "Impossible d'annuler cet import : des lignes sont déjà rapprochées.",
        )
    bdd_bank.sql_supprimer_import_ofx(id_import)
    return True, "Import annulé avec succès."


TYPES_RAPPROCHEMENT_VALIDES = ("MANUEL", "FORCE", "AUTO")


def _exercice_cible(annee: Optional[int] = None) -> int:
    """Détermine l'exercice comptable actif."""
    ex = annee if annee is not None else session.obtenir_exercice_actif()
    if ex is None:
        raise ValueError("Aucun exercice comptable actif n'est sélectionné.")
    return int(ex)


def lister_lignes_releve_exercice(
    id_compte_banque: int,
    annee: Optional[int] = None,
    uniquement_non_rapprochees: bool = True,
) -> List[Dict]:
    """Liste les lignes du relevé bancaire de l'exercice N et les suspens antérieurs (<= N)."""
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    lignes = bdd_bank.sql_lister_lignes_releve_exercice(
        id_compte_banque=id_compte_banque,
        annee=ex_cible,
        uniquement_non_rapprochees=uniquement_non_rapprochees,
    )
    for lg in lignes:
        lg["id"] = lg["id_releve_ligne"]
    return lignes


def lister_mouvements_comptables_banque(
    id_compte_banque: int,
    annee: Optional[int] = None,
    uniquement_non_rapproches: bool = True,
) -> List[Dict]:
    """Liste les mouvements comptables des comptes rattachés sur l'exercice strict."""
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        raise ValueError("Compte bancaire introuvable.")

    comptes_lies = compte.get("comptes_rattaches") or []
    if not comptes_lies:
        return []

    mouvements = bdd_bank.sql_lister_mouvements_comptables_banque(
        comptes_rattaches=comptes_lies,
        annee=ex_cible,
        uniquement_non_rapproches=uniquement_non_rapproches,
    )
    for m in mouvements:
        m["id"] = m["id_mouvement"]
        m["montant_signe"] = m["montant_banque"]
    return mouvements


def valider_rapprochement(
    id_compte_banque: int,
    ids_releve: List[int],
    ids_mouvements: List[int],
    type_rapprochement: str = "MANUEL",
    commentaire: str = "",
    annee: Optional[int] = None,
) -> Tuple[bool, str, Optional[str]]:
    """Valide un rapprochement (N lignes relevé <-> M mouvements comptables)."""
    bdd_bank.initialiser_tables_banque()
    try:
        ex_cible = _exercice_cible(annee)
    except ValueError as exc:
        return False, str(exc), None

    if exercice_est_cloture(ex_cible):
        return False, f"Action impossible : l'exercice {ex_cible} est clôturé.", None

    type_rapprochement = (type_rapprochement or "MANUEL").upper()
    if type_rapprochement not in TYPES_RAPPROCHEMENT_VALIDES:
        return False, f"Type de rapprochement invalide : {type_rapprochement}", None

    ids_rel = sorted({int(i) for i in (ids_releve or [])})
    ids_mvt = sorted({int(i) for i in (ids_mouvements or [])})

    est_virement_interne = (
        not ids_rel and len(ids_mvt) >= 2 and type_rapprochement in ("MANUEL", "AUTO")
    )
    if (not ids_rel or not ids_mvt) and not est_virement_interne:
        return (
            False,
            "Sélectionnez au moins une ligne de relevé et une écriture comptable (ou ≥ 2 écritures internes s'annulant à 0,00 €).",
            None,
        )

    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        return False, "Compte bancaire introuvable.", None

    lignes_rel = (
        bdd_bank.sql_verifier_lignes_releve(ids_rel, id_compte_banque, ex_cible)
        if ids_rel
        else []
    )
    if len(lignes_rel) != len(ids_rel):
        return (
            False,
            f"Certaines lignes de relevé sont introuvables ou postérieures à l'exercice {ex_cible}.",
            None,
        )

    for lr in lignes_rel:
        if int(lr["est_rapproche"]) == 1:
            return (
                False,
                f"La ligne de relevé #{lr['id_releve_ligne']} est déjà rapprochée.",
                None,
            )

    comptes_autorises = compte.get("comptes_rattaches") or []
    mouvements = bdd_bank.sql_verifier_mouvements_compta(
        ids_mvt, comptes_autorises, ex_cible
    )
    if len(mouvements) != len(ids_mvt):
        return (
            False,
            "Certaines écritures comptables sont introuvables, non rattachées ou hors exercice.",
            None,
        )

    for mv in mouvements:
        if int(mv["est_rapproche"]) == 1:
            return False, f"L'écriture #{mv['id_mouvement']} est déjà rapprochée.", None

    total_releve = sommer_montants(lr["montant"] for lr in lignes_rel)
    total_compta = sommer_montants(mv["montant_banque"] for mv in mouvements)
    ecart = ecart_montants(total_releve, total_compta)

    if type_rapprochement in ("MANUEL", "AUTO") and not sont_equilibres(
        total_releve, total_compta
    ):
        return (
            False,
            f"Écart de {ecart:+.2f} € détecté (Relevé : {total_releve:.2f} € / Compta : {total_compta:.2f} €).",
            None,
        )

    prefixe = {"MANUEL": "R", "FORCE": "F", "AUTO": "A"}[type_rapprochement]
    date_jour = datetime.now().strftime("%d/%m/%Y")
    date_banque = (
        lignes_rel[-1]["date_operation"] if lignes_rel else mouvements[-1]["date_op"]
    )

    code_lot = bdd_bank.sql_enregistrer_rapprochement_transaction(
        ids_releve=ids_rel,
        ids_mouvements=ids_mvt,
        type_rapprochement=type_rapprochement,
        prefixe_code=prefixe,
        ecart_force=ecart if type_rapprochement == "FORCE" else 0.0,
        commentaire=(commentaire or "").strip(),
        date_rapprochement=date_jour,
        date_realisation_banque=date_banque,
    )

    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "BANQUE",
        "RAPPROCHEMENT",
        f"Lot {code_lot} ({type_rapprochement}, {len(ids_releve)} rel. / {len(ids_mouvements)} mvt.)",
    )
    return True, f"Rapprochement {code_lot} enregistré.", code_lot


def derapprocher_lot(
    id_compte_banque: int, code_rapprochement: str, annee: Optional[int] = None
) -> Tuple[bool, str]:
    """Annule intégralement un lot de rapprochement à partir de son code (ex: R0001)."""
    bdd_bank.initialiser_tables_banque()
    try:
        ex_cible = _exercice_cible(annee)
    except ValueError as exc:
        return False, str(exc)

    if exercice_est_cloture(ex_cible):
        return False, f"Action impossible : l'exercice {ex_cible} est clôturé."

    code = (code_rapprochement or "").strip().upper()
    if not code:
        return False, "Code de rapprochement manquant."

    annees_rel, annees_op = bdd_bank.sql_obtenir_annees_lot_rapprochement(code)
    if not annees_rel and not annees_op:
        return False, f"Lot de rapprochement '{code}' introuvable."

    for an in annees_op:
        if exercice_est_cloture(int(an)):
            return (
                False,
                f"Action impossible : l'exercice comptable {an} lié au lot {code} est clôturé.",
            )

    bdd_bank.sql_annuler_rapprochement_transaction(code)
    return True, f"Rapprochement {code} annulé."


def calculer_etat_rapprochement(
    id_compte_banque: int, annee: Optional[int] = None
) -> Dict:
    """Calcule les totaux rapprochés / en suspens pour l'en-tête de l'écran."""
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        raise ValueError("Compte bancaire introuvable.")

    comptes_lies = compte.get("comptes_rattaches") or []
    synthese = bdd_bank.sql_calculer_synthese_rapprochement(
        id_compte_banque=id_compte_banque,
        comptes_rattaches=comptes_lies,
        annee=ex_cible,
    )

    nb_rel_nr = len(
        bdd_bank.sql_lister_lignes_releve_exercice(id_compte_banque, ex_cible, True)
    )
    nb_mvt_nr = len(
        bdd_bank.sql_lister_mouvements_comptables_banque(comptes_lies, ex_cible, True)
    )

    return {
        "releve_rapproche": synthese["rel_rapproche"],
        "releve_non_rapproche": synthese["rel_non_rapproche"],
        "releve_total": synthese["rel_total"],
        "compta_rapproche": synthese["compta_rapproche"],
        "compta_non_rapproche": synthese["compta_non_rapproche"],
        "compta_total": synthese["compta_total"],
        "ecart_rapproche": synthese["ecart_rapproche"],
        "nb_rel_non_rapproches": nb_rel_nr,
        "nb_mvt_non_rapproches": nb_mvt_nr,
    }


def lister_comptes_comptables_imputables(annee: int) -> list[dict]:
    """Retourne les comptes imputables (5 chiffres) du plan comptable pour un exercice."""
    import core.bdd as bdd

    conn = bdd.get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id_compte, libelle
        FROM plan_de_comptes
        WHERE annee = ? AND est_racine = 0
        ORDER BY id_compte ASC;
        """,
        (annee,),
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def obtenir_dernier_solde_releve(id_compte_banque: int) -> Tuple[Optional[float], str]:
    """Retourne le dernier solde de relevé extrait ou None."""
    bdd_bank.initialiser_tables_banque()
    return bdd_bank.sql_obtenir_dernier_solde_releve(id_compte_banque)


def calculer_etat_concordance_bancaire(
    id_compte_banque: int,
    annee: Optional[int] = None,
    solde_releve_manuel: Optional[float] = None,
) -> Dict:
    """Calcule l'état de rapprochement bancaire complet (concordance compta vs banque).

    Méthode comptable de l'état de rapprochement :
    - Côté Comptabilité :
        Solde comptable du compte bancaire (512)
        + Opérations au crédit du relevé non pointées (recettes non comptabilisées)
        - Opérations au débit du relevé non pointées (frais/dépenses non comptabilisées)
        = Solde comptable rectifié
    - Côté Relevé bancaire :
        Solde du relevé de compte bancaire
        + Opérations au débit de la comptabilité non pointées (remises en cours)
        - Opérations au crédit de la comptabilité non pointées (chèques en circulation)
        = Solde relevé rectifié

    Concordance :
        Écart = Solde comptable rectifié - Solde relevé rectifié
        Si écart == 0.00 €, le rapprochement est parfait et conforme.
    """
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    compte = obtenir_compte_bancaire(id_compte_banque)
    if not compte:
        raise ValueError("Compte bancaire introuvable.")

    comptes_lies = compte.get("comptes_rattaches") or []
    details = bdd_bank.sql_calculer_details_etat_rapprochement(
        id_compte_banque=id_compte_banque,
        comptes_rattaches=comptes_lies,
        annee=ex_cible,
    )

    # Détermination du solde de relevé de référence
    if solde_releve_manuel is not None:
        solde_rel = round(float(solde_releve_manuel), 2)
        date_rel = ""
    else:
        dernier_solde, date_der = bdd_bank.sql_obtenir_dernier_solde_releve(id_compte_banque)
        if dernier_solde is not None:
            solde_rel = dernier_solde
            date_rel = date_der
        else:
            # Fallback si pas de balise LEDGERBAL : solde initial + cumul de tous les mouvements du relevé
            solde_init = float(compte.get("solde_initial") or 0.0)
            solde_rel = round(solde_init + details.get("total_mouvements_releve", 0.0), 2)
            date_rel = ""

    # Calcul des soldes rectifiés
    # Solde compta rectifié = Solde compta + (Crédits relevé NR - Débits relevé NR)
    solde_compta_rectifie = round(details["solde_compta"] + details["net_releve_nr"], 2)

    # Solde relevé rectifié = Solde relevé + (Débits compta NR - Crédits compta NR)
    solde_releve_rectifie = round(solde_rel + details["net_compta_nr"], 2)

    ecart = round(solde_compta_rectifie - solde_releve_rectifie, 2)
    est_conforme = abs(ecart) < 0.005

    return {
        "id_compte_banque": id_compte_banque,
        "compte_banque": compte,
        "annee": ex_cible,
        "date_releve": date_rel,
        "solde_releve": solde_rel,
        "solde_compta": details["solde_compta"],
        "total_debit_compta": details["total_debit_compta"],
        "total_credit_compta": details["total_credit_compta"],
        # Suspens Relevé
        "credits_releve_nr": details["credits_releve_nr"],
        "debits_releve_nr": details["debits_releve_nr"],
        "net_releve_nr": details["net_releve_nr"],
        "nb_releve_nr": details["nb_releve_nr"],
        # Suspens Compta
        "debits_compta_nr": details["debits_compta_nr"],
        "credits_compta_nr": details["credits_compta_nr"],
        "net_compta_nr": details["net_compta_nr"],
        "nb_compta_nr": details["nb_compta_nr"],
        # Rectifications et concordance
        "solde_compta_rectifie": solde_compta_rectifie,
        "solde_releve_rectifie": solde_releve_rectifie,
        "ecart": ecart,
        "est_conforme": est_conforme,
    }


def diagnostiquer_ecart_concordance(
    id_compte_banque: int,
    annee: Optional[int] = None,
    solde_releve_manuel: Optional[float] = None,
) -> List[str]:
    """Diagnostique les causes comptables/techniques d'un écart de concordance bancaire."""
    from core.bdd import get_connection

    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    etat = calculer_etat_concordance_bancaire(
        id_compte_banque=id_compte_banque,
        annee=ex_cible,
        solde_releve_manuel=solde_releve_manuel,
    )
    if etat["est_conforme"]:
        return []

    pistes: List[str] = []
    conn = get_connection()
    try:
        # 1. Lignes de relevé écartées (est_ecarte = 1)
        rows_ec = conn.execute(
            """
            SELECT date_operation, libelle, montant
            FROM releves_lignes
            WHERE id_compte_banque = ? AND annee = ? AND est_ecarte = 1
            ORDER BY id_releve_ligne ASC;
            """,
            (id_compte_banque, ex_cible),
        ).fetchall()
        if rows_ec:
            n_ec = len(rows_ec)
            tot_ec = sum(float(r["montant"] or 0.0) for r in rows_ec)
            details_ec = ", ".join(
                f"{r['date_operation']} {str(r['libelle'] or '').strip()[:22]} ({float(r['montant'] or 0.0):+.2f} €)"
                for r in rows_ec[:3]
            )
            suite_ec = "…" if n_ec > 3 else ""
            pistes.append(
                f"{n_ec} ligne(s) écartée(s) ({tot_ec:+.2f} €) : {details_ec}{suite_ec} -> Rapprochement [X]."
            )

        # 2. Rapprochements forcés avec écart non nul
        rows_ef = conn.execute(
            """
            SELECT rb.code_rapprochement, rb.ecart_force, rl.date_operation, rl.libelle
            FROM rapprochements_banque rb
            INNER JOIN releves_lignes rl ON rl.id_releve_ligne = rb.id_releve_ligne
            WHERE rl.id_compte_banque = ? AND rl.annee = ?
              AND ABS(COALESCE(rb.ecart_force, 0.0)) >= 0.01
            ORDER BY rb.id_rapprochement ASC;
            """,
            (id_compte_banque, ex_cible),
        ).fetchall()
        if rows_ef:
            n_ef = len(rows_ef)
            tot_ef = sum(float(r["ecart_force"] or 0.0) for r in rows_ef)
            details_ef = ", ".join(
                f"Lot {r['code_rapprochement']} ({r['date_operation']}, {float(r['ecart_force'] or 0.0):+.2f} €)"
                for r in rows_ef[:3]
            )
            suite_ef = "…" if n_ef > 3 else ""
            pistes.append(
                f"{n_ef} rapprochement(s) forcé(s) ({tot_ef:+.2f} €) : {details_ef}{suite_ef}."
            )

        # 3. Lignes de relevé marquées rapprochées mais orphelines (écriture modifiée/supprimée)
        rows_orp = conn.execute(
            """
            SELECT rl.code_rapprochement, rl.date_operation, rl.libelle, rl.montant
            FROM releves_lignes rl
            LEFT JOIN rapprochements_banque rb ON rb.id_releve_ligne = rl.id_releve_ligne
            WHERE rl.id_compte_banque = ? AND rl.annee = ?
              AND rl.est_rapproche = 1 AND rl.est_ecarte = 0
              AND rb.id_rapprochement IS NULL
            ORDER BY rl.id_releve_ligne ASC;
            """,
            (id_compte_banque, ex_cible),
        ).fetchall()
        if rows_orp:
            n_o = len(rows_orp)
            tot_o = sum(float(r["montant"] or 0.0) for r in rows_orp)
            details_o = ", ".join(
                f"Lot {r['code_rapprochement'] or '?'} du {r['date_operation']} "
                f"{str(r['libelle'] or '').strip()[:22]} ({float(r['montant'] or 0.0):+.2f} €)"
                for r in rows_orp[:3]
            )
            suite_o = "…" if n_o > 3 else ""
            pistes.append(
                f"{n_o} ligne(s) orpheline(s) ({tot_o:+.2f} €) : {details_o}{suite_o} -> [D] Rapprochement."
            )

        # 4. Décalage entre la somme des lignes du relevé et le solde final de référence
        row_sum = conn.execute(
            """
            SELECT COALESCE(SUM(montant), 0.0) AS tot_lignes
            FROM releves_lignes
            WHERE id_compte_banque = ? AND annee = ? AND est_ecarte = 0;
            """,
            (id_compte_banque, ex_cible),
        ).fetchone()
        if row_sum is not None:
            tot_lg = round(float(row_sum["tot_lignes"] or 0.0), 2)
            diff_of = round(etat["solde_releve"] - tot_lg, 2)
            if abs(diff_of) >= 0.01:
                pistes.append(
                    f"Solde relevé ({etat['solde_releve']:.2f} €) ≠ somme des lignes importées ({tot_lg:.2f} €, écart {diff_of:+.2f} €)."
                )
    finally:
        conn.close()

    if not pistes:
        pistes.append(
            "Vérifier le solde initial [AN] au 01/01 ou régulariser un écart résiduel en comptabilité (67110 / 77110)."
        )
    return pistes


def enregistrer_controle_bancaire(
    id_compte_banque: int,
    solde_releve: float,
    commentaire: str = "",
    date_controle: Optional[str] = None,
    annee: Optional[int] = None,
) -> Tuple[bool, str, int]:
    """Valide et enregistre un contrôle dans l'historique avec horodatage automatique.

    Format d'horodatage : 'JJ/MM/AAAA HH:MM:SS'.
    Si date_controle est None ou vide, l'horodatage courant est généré automatiquement.
    """
    bdd_bank.initialiser_tables_banque()
    ex_cible = _exercice_cible(annee)
    if exercice_est_cloture(ex_cible):
        return False, f"Impossible d'enregistrer : l'exercice {ex_cible} est clôturé.", 0

    if not date_controle:
        date_jour = session.obtenir_date_du_jour().strftime("%d/%m/%Y")
        horodatage = f"{date_jour} {datetime.now().strftime('%H:%M:%S')}"
    else:
        # Accepte format avec heure ou sans heure
        valide = False
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(date_controle.strip(), fmt)
                if fmt == "%d/%m/%Y":
                    now = datetime.now()
                    horodatage = dt.strftime(f"%d/%m/%Y {now.strftime('%H:%M:%S')}")
                else:
                    horodatage = dt.strftime("%d/%m/%Y %H:%M:%S")
                valide = True
                break
            except ValueError:
                continue
        if not valide:
            return False, "Format de date/horodatage invalide (JJ/MM/AAAA HH:MM:SS attendu).", 0

    etat = calculer_etat_concordance_bancaire(
        id_compte_banque=id_compte_banque,
        annee=ex_cible,
        solde_releve_manuel=solde_releve,
    )

    id_ctrl = bdd_bank.sql_inserer_controle_bancaire(
        id_compte_banque=id_compte_banque,
        annee=ex_cible,
        date_controle=horodatage,
        solde_releve=etat["solde_releve"],
        solde_compta=etat["solde_compta"],
        operations_releve_non_rapprochees=etat["net_releve_nr"],
        operations_compta_non_rapprochees=etat["net_compta_nr"],
        solde_releve_rectifie=etat["solde_releve_rectifie"],
        solde_compta_rectifie=etat["solde_compta_rectifie"],
        ecart=etat["ecart"],
        est_conforme=1 if etat["est_conforme"] else 0,
        commentaire=commentaire,
    )

    msg = "Contrôle enregistré avec succès"
    if etat["est_conforme"]:
        msg += " (Rapprochement parfaitement équilibré)."
    else:
        msg += f" (Écart résiduel : {etat['ecart']:+.2f} €)."

    return True, msg, id_ctrl


def lister_historique_controles_bancaires(
    id_compte_banque: Optional[int] = None, annee: Optional[int] = None
) -> List[Dict]:
    """Retourne l'historique des contrôles de rapprochement enregistrés."""
    bdd_bank.initialiser_tables_banque()
    return bdd_bank.sql_lister_controles_bancaires(id_compte_banque, annee)


def supprimer_controle_bancaire(id_controle: int) -> Tuple[bool, str]:
    """Supprime un contrôle enregistré de l'historique."""
    bdd_bank.initialiser_tables_banque()
    ok = bdd_bank.sql_supprimer_controle_bancaire(id_controle)
    if ok:
        return True, "Contrôle supprimé de l'historique."
    return False, "Contrôle introuvable."


def lister_lignes_import(id_import: int) -> List[Dict]:
    """Retourne toutes les lignes (actives et écartées) d'un import de relevé."""
    bdd_bank.initialiser_tables_banque()
    return bdd_bank.sql_lister_lignes_import(id_import)


def modifier_ligne_releve(
    id_releve_ligne: int,
    date_operation: str,
    montant: float,
    libelle: str,
    synchroniser_ecriture_liee: bool = False,
) -> Tuple[bool, str]:
    """Modifie la date, le montant et le libellé d'une ligne de relevé avec recalcul de l'import."""
    bdd_bank.initialiser_tables_banque()
    ligne = bdd_bank.sql_obtenir_ligne_releve(id_releve_ligne)
    if not ligne:
        return False, "Ligne de relevé introuvable."

    try:
        dt = datetime.strptime(date_operation.strip(), "%d/%m/%Y")
        annee = dt.year
    except ValueError:
        return False, "Format de date invalide (JJ/MM/AAAA attendu)."

    if exercice_est_cloture(annee):
        return False, f"Impossible de modifier : l'exercice {annee} est clôturé."

    ok = bdd_bank.sql_modifier_ligne_releve(
        id_releve_ligne=id_releve_ligne,
        date_operation=date_operation,
        annee=annee,
        montant=montant,
        libelle=libelle,
    )
    if not ok:
        return False, "Échec de la modification en base de données."

    # Recalcul automatique des métadonnées de l'import
    bdd_bank.sql_recalculer_metadonnees_import(ligne["id_import"])

    # Synchronisation facultative de l'écriture comptable si déjà rapprochée
    msg_synchro = ""
    if synchroniser_ecriture_liee and ligne.get("id_mouvement_lie"):
        import core.bdd as bdd

        id_mvt = ligne["id_mouvement_lie"]
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT id_op, debit, credit FROM mouvements WHERE id_mouvement = ?;", (id_mvt,))
        mvt = cur.fetchone()
        if mvt:
            id_op = mvt["id_op"]
            # Vérifie si la pièce ne comporte que 2 lignes (cas 1-1 standard)
            cur.execute("SELECT id_mouvement, debit, credit FROM mouvements WHERE id_op = ?;", (id_op,))
            mvts_op = cur.fetchall()
            if len(mvts_op) == 2:
                autre_mvt = [m for m in mvts_op if m["id_mouvement"] != id_mvt][0]
                nouveau_deb = round(montant, 2) if montant > 0 else 0.0
                nouveau_crd = round(abs(montant), 2) if montant < 0 else 0.0

                # Ligne banque
                cur.execute(
                    "UPDATE mouvements SET debit = ?, credit = ? WHERE id_mouvement = ?;",
                    (nouveau_deb, nouveau_crd, id_mvt),
                )
                # Ligne contrepartie inversée pour préserver l'équilibre strict
                cur.execute(
                    "UPDATE mouvements SET debit = ?, credit = ? WHERE id_mouvement = ?;",
                    (nouveau_crd, nouveau_deb, autre_mvt["id_mouvement"]),
                )
                cur.execute(
                    "UPDATE operations SET date_op = ?, libelle = ? WHERE id_op = ?;",
                    (date_operation.strip(), libelle.strip(), id_op),
                )
                conn.commit()
                msg_synchro = " (Écriture comptable liée mise à jour)."
        conn.close()

    return True, f"Ligne de relevé mise à jour{msg_synchro}."


def basculer_ecartement_ligne_releve(id_releve_ligne: int) -> Tuple[bool, str]:
    """Bascule le statut écarté d'une ligne de relevé (la retire du rapprochement sans perdre son hash)."""
    bdd_bank.initialiser_tables_banque()
    ligne = bdd_bank.sql_obtenir_ligne_releve(id_releve_ligne)
    if not ligne:
        return False, "Ligne introuvable."

    ok, _, msg = bdd_bank.sql_basculer_ecartement_ligne_releve(id_releve_ligne)
    if ok:
        bdd_bank.sql_recalculer_metadonnees_import(ligne["id_import"])
    return ok, msg


def creer_ligne_releve_manuelle(
    id_import: int,
    date_operation: str,
    montant: float,
    libelle: str,
    type_op: str = "MANUEL",
) -> Tuple[bool, str, int]:
    """Crée manuellement une ligne de relevé rattachée à un import."""
    bdd_bank.initialiser_tables_banque()

    try:
        dt = datetime.strptime(date_operation.strip(), "%d/%m/%Y")
        annee = dt.year
    except ValueError:
        return False, "Format de date invalide (JJ/MM/AAAA attendu).", 0

    if exercice_est_cloture(annee):
        return False, f"Impossible de créer : l'exercice {annee} est clôturé.", 0

    conn = bdd_bank.get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id_compte_banque FROM releves_imports WHERE id_import = ?;", (id_import,))
    row_imp = cur.fetchone()
    if not row_imp:
        conn.close()
        return False, "Lot d'importation introuvable.", 0
    id_cb = row_imp["id_compte_banque"]

    cur.execute("SELECT iban FROM comptes_bancaires WHERE id_compte_banque = ?;", (id_cb,))
    row_cb = cur.fetchone()
    iban = row_cb["iban"] if row_cb else ""
    conn.close()

    # Génération d'un FITID et d'un hash unique non collisionnable
    now_tag = datetime.now().strftime("%Y%m%d%H%M%S%f")
    fitid = f"MANUEL_{now_tag}"
    hash_unique = calculer_hash_transaction_ofx(iban, fitid)

    id_ligne = bdd_bank.sql_inserer_ligne_releve_manuelle(
        id_import=id_import,
        id_compte_banque=id_cb,
        fitid=fitid,
        hash_unique=hash_unique,
        date_operation=date_operation.strip(),
        annee=annee,
        montant=round(montant, 2),
        type_op=type_op.strip().upper(),
        libelle=libelle.strip(),
    )

    bdd_bank.sql_recalculer_metadonnees_import(id_import)
    return True, "Ligne de relevé manuelle créée avec succès.", id_ligne


def supprimer_ligne_releve_manuelle(id_releve_ligne: int) -> Tuple[bool, str]:
    """Supprime définitivement une ligne manuelle et recalcule l'import."""
    bdd_bank.initialiser_tables_banque()
    ligne = bdd_bank.sql_obtenir_ligne_releve(id_releve_ligne)
    if not ligne:
        return False, "Ligne introuvable."

    ok, msg = bdd_bank.sql_supprimer_ligne_releve_manuelle(id_releve_ligne)
    if ok:
        bdd_bank.sql_recalculer_metadonnees_import(ligne["id_import"])
    return ok, msg
