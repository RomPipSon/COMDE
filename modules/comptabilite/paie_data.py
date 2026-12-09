"""Import et ventilation comptable des bulletins de paie fonctionnaires (DGFIP / ENSAP — PAY18E).

Ce module assure :
  1. Le chargement déclaratif du mapping XML (`config/mapping_paie.xml`).
  2. L'extraction texte d'un PDF via `pdftotext -layout` (zéro dépendance Python externe).
  3. Le parsing structuré du format normalisé DGFIP `PAY18E` (agent, période, date de
     paiement, IBAN, net à payer, lignes à 6 chiffres classées par colonne).
  4. La ventilation comptable en partie double stricte (`Decimal`), avec :
       - Débit brut + Crédit participation employeur sur le même compte 616xx ;
       - Produits dédiés (70810 Navigo, 70820 Forfait télétravail) ;
       - Débit bancaire (512xx résolu via IBAN) du Net à payer ;
       - Crédit résiduel sur le compte traitement (70110) garantissant un équilibre à 0.00 € ;
       - Option d'exclusion des éléments ponctuels pour la constitution du modèle annuel 12 mois.
  5. La détection et la création à la volée des comptes manquants dans `plan_de_comptes`.
  6. L'application dans les abonnements / échéanciers (création de modèle annuel au 01/01,
     mise à jour de modèle, ou mise à jour d'une échéance mensuelle avec comptabilisation).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from typing import Any

import core.bdd as bdd
import core.session as session
from modules.comptabilite.abonnements_data import (
    comptabiliser_echeance,
    creer_abonnement,
    lister_abonnements,
    lister_echeances_abonnement,
    modifier_abonnement,
    modifier_echeance,
    obtenir_lignes_abonnement,
    synchroniser_echeances_exercice,
)
from modules.comptabilite.journal_data import chercher_libelle_compte
from modules.plan_comptable.comptes_data import (
    recalculer_sens_racines,
    trouver_parent_existant,
)
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    sommer_montants_decimal,
    sont_equilibres,
)

RACINE_PROJET = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
CONFIG_MAPPING_PAIE_PATH = os.path.join(RACINE_PROJET, "config", "mapping_paie.xml")

MOIS_FR_VERS_NUM: dict[str, int] = {
    "JANVIER": 1,
    "FEVRIER": 2,
    "MARS": 3,
    "AVRIL": 4,
    "MAI": 5,
    "JUIN": 6,
    "JUILLET": 7,
    "AOUT": 8,
    "SEPTEMBRE": 9,
    "OCTOBRE": 10,
    "NOVEMBRE": 11,
    "DECEMBRE": 12,
}

NUM_VERS_MOIS_FR: dict[int, str] = {
    1: "Janvier",
    2: "Février",
    3: "Mars",
    4: "Avril",
    5: "Mai",
    6: "Juin",
    7: "Juillet",
    8: "Août",
    9: "Septembre",
    10: "Octobre",
    11: "Novembre",
    12: "Décembre",
}


def _normaliser_maj_sans_accents(texte: str) -> str:
    """Normalise une chaîne en MAJUSCULES ASCII sans accents."""
    decomposed = unicodedata.normalize("NFD", texte or "")
    sans_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    return sans_accents.upper()


def _parser_montant_fr(valeur: str) -> Decimal:
    """Convertit un montant français ('3 315,50', '2387,55', '-12,30') en Decimal arrondi."""
    propre = (
        (valeur or "")
        .replace("\u00a0", "")
        .replace("\u202f", "")
        .replace(" ", "")
        .replace("€", "")
        .replace(",", ".")
        .strip()
    )
    if not propre:
        return ZERO_DECIMAL
    return arrondir_decimal(propre)


def charger_config_mapping_paie(chemin_xml: str | None = None) -> dict[str, Any]:
    """Charge `config/mapping_paie.xml` et retourne les paramètres et règles de ventilation."""
    path = chemin_xml or CONFIG_MAPPING_PAIE_PATH
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"Fichier de mapping paie introuvable : {path}"
        )

    tree = ET.parse(path)
    root = tree.getroot()

    params_el = root.find("parametres")
    parametres = {
        "compte_banque_defaut": (
            params_el.get("compte_banque_defaut", "51210").strip()
            if params_el is not None
            else "51210"
        ),
        "compte_traitement_residuel": (
            params_el.get("compte_traitement_residuel", "70110").strip()
            if params_el is not None
            else "70110"
        ),
        "libelle_traitement_residuel": (
            params_el.get(
                "libelle_traitement_residuel", "Traitement Avant PREV MUT et PAS"
            ).strip()
            if params_el is not None
            else "Traitement Avant PREV MUT et PAS"
        ),
        "moyen_paiement": (
            params_el.get("moyen_paiement", "Virement").strip()
            if params_el is not None
            else "Virement"
        ),
        "jour_paiement_defaut": int(
            params_el.get("jour_paiement_defaut", "26").strip()
            if params_el is not None
            else "26"
        ),
    }

    regles: list[dict[str, Any]] = []
    regles_el = root.find("regles")
    if regles_el is not None:
        for el in regles_el.findall("regle"):
            codes_raw = el.get("codes", "")
            codes = [c.strip() for c in codes_raw.split(",") if c.strip()]
            colonne = el.get("colonne", "A_DEDUIRE").strip().upper()
            sens = el.get("sens", "DEBIT").strip().upper()
            compte = el.get("compte", "").strip()
            if not codes or not compte or colonne not in ("A_PAYER", "A_DEDUIRE"):
                continue
            if sens not in ("DEBIT", "CREDIT"):
                continue
            lib_cpt = el.get("libelle_compte", "").strip() or compte
            lib_msq = el.get("libelle_masque", "").strip() or lib_cpt
            regles.append(
                {
                    "id": el.get("id", compte).strip(),
                    "codes": codes,
                    "colonne": colonne,
                    "compte": compte,
                    "sens": sens,
                    "libelle_compte": lib_cpt,
                    "libelle_masque": lib_msq,
                    "sens_naturel": (
                        el.get("sens_naturel", "D" if sens == "DEBIT" else "C")
                        .strip()
                        .upper()
                    ),
                    "ponctuel": el.get("ponctuel", "0").strip() in ("1", "true", "True"),
                }
            )

    return {"parametres": parametres, "regles": regles}


def extraire_texte_pdf_paie(chemin_pdf: str) -> tuple[bool, str]:
    """Extrait le texte d'un bulletin de paie PDF en conservant la mise en page (`pdftotext -layout`)."""
    if not chemin_pdf or not os.path.isfile(chemin_pdf):
        return False, f"Fichier PDF introuvable : {chemin_pdf}"

    binaire = shutil.which("pdftotext")
    if not binaire:
        return (
            False,
            "L'outil système 'pdftotext' (poppler-utils) est requis pour lire les bulletins PDF.",
        )

    try:
        proc = subprocess.run(
            [binaire, "-layout", chemin_pdf, "-"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except Exception as exc:
        return False, f"Erreur lors de la lecture du PDF : {exc}"

    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or f"code retour {proc.returncode}"
        return False, f"Échec de pdftotext : {err}"

    texte = proc.stdout or ""
    if not texte.strip():
        return (
            False,
            "Aucun texte extractible dans ce PDF (document scanné sans OCR ?).",
        )
    return True, texte


def _detecter_bornes_colonnes(lignes_texte: list[str]) -> tuple[int, int, int]:
    """Repère les positions horizontales des colonnes A PAYER / A DEDUIRE / POUR INFORMATION."""
    for ligne in lignes_texte:
        norm = _normaliser_maj_sans_accents(ligne)
        if "A PAYER" in norm and "A DEDUIRE" in norm:
            pos_payer = norm.find("A PAYER") + len("A PAYER") // 2
            pos_deduire = norm.find("A DEDUIRE") + len("A DEDUIRE") // 2
            pos_info = norm.find("POUR INFORMATION")
            if pos_info >= 0:
                pos_info = pos_info + len("POUR INFORMATION") // 2
            else:
                pos_info = pos_deduire + 24
            return pos_payer, pos_deduire, pos_info
    # Fallback calibré sur PAY18E standard
    return 125, 147, 170


def _classer_colonne_montant(
    pos_centre: float, pos_payer: int, pos_deduire: int, pos_info: int
) -> str:
    """Classe un montant dans A_PAYER, A_DEDUIRE ou POUR_INFO selon sa position horizontale."""
    seuil_1 = (pos_payer + pos_deduire) / 2.0
    seuil_2 = (pos_deduire + pos_info) / 2.0
    if pos_centre < seuil_1:
        return "A_PAYER"
    if pos_centre < seuil_2:
        return "A_DEDUIRE"
    return "POUR_INFO"


def parser_texte_bulletin_dgfip(texte: str) -> tuple[bool, str, dict[str, Any]]:
    """Analyse le texte issu de `pdftotext -layout` d'un bulletin DGFIP `PAY18E`.

    Retourne `(ok, message, bulletin)` où `bulletin` contient :
      - `mois` (int), `annee` (int), `periode_libelle` (str)
      - `date_paiement` (str JJ/MM/AAAA ou None), `jour_paiement` (int ou None)
      - `agent` (str), `iban` (str ou None)
      - `net_a_payer` (Decimal)
      - `total_a_payer` (Decimal ou None), `total_a_deduire` (Decimal ou None)
      - `coherence_totaux` (bool)
      - `lignes` (list[dict]: code, libelle, colonne, montant)
    """
    if not texte or not texte.strip():
        return False, "Texte du bulletin vide.", {}

    lignes_texte = texte.splitlines()
    pos_payer, pos_deduire, pos_info = _detecter_bornes_colonnes(lignes_texte)

    # 1. Extraction des lignes de codes à 6 chiffres
    lignes_codes: list[dict[str, Any]] = []
    motif_ligne_code = re.compile(r"^\s*(\d{6})\s+(.*?)\s*€(.*)$")
    motif_montant = re.compile(r"-?\d[\d\s\u00a0\u202f]*,\d{2}")

    for ligne in lignes_texte:
        m = motif_ligne_code.match(ligne)
        if not m:
            continue
        code = m.group(1)
        libelle = " ".join(m.group(2).split())
        reste = m.group(3)
        offset_reste = m.start(3)

        for mm in motif_montant.finditer(reste):
            montant_dec = _parser_montant_fr(mm.group(0))
            pos_centre = offset_reste + (mm.start() + mm.end()) / 2.0
            col = _classer_colonne_montant(
                pos_centre, pos_payer, pos_deduire, pos_info
            )
            lignes_codes.append(
                {
                    "code": code,
                    "libelle": libelle,
                    "colonne": col,
                    "montant": montant_dec,
                }
            )

    if not lignes_codes:
        return (
            False,
            "Aucune ligne de paie (code 6 chiffres PAY18E) reconnue dans ce document.",
            {},
        )

    # 2. Mois & Année du bulletin (en-tête proche de 'BULLETIN DE PAYE' / 'MOIS DE')
    mois_num: int | None = None
    annee_num: int | None = None
    motif_mois_annee = re.compile(
        r"\b(" + "|".join(MOIS_FR_VERS_NUM.keys()) + r")\s+(20\d{2})\b"
    )
    for ligne in lignes_texte[:20]:
        norm = _normaliser_maj_sans_accents(ligne)
        m_ma = motif_mois_annee.search(norm)
        if m_ma:
            mois_num = MOIS_FR_VERS_NUM[m_ma.group(1)]
            annee_num = int(m_ma.group(2))
            break

    # 3. Date de mise en paiement ('MIS EN PAIEMENT LE' suivi de '26 NOVEMBRE 2026')
    date_paiement_str: str | None = None
    jour_paiement: int | None = None
    motif_date_fr = re.compile(
        r"\b(\d{1,2})\s+(" + "|".join(MOIS_FR_VERS_NUM.keys()) + r")\s+(20\d{2})\b"
    )
    idx_mis_en_paiement = -1
    for idx, ligne in enumerate(lignes_texte):
        if "MIS EN PAIEMENT" in _normaliser_maj_sans_accents(ligne):
            idx_mis_en_paiement = idx
            break
    if idx_mis_en_paiement >= 0:
        for ligne in lignes_texte[idx_mis_en_paiement : idx_mis_en_paiement + 12]:
            norm = _normaliser_maj_sans_accents(ligne)
            m_dt = motif_date_fr.search(norm)
            if m_dt:
                jj = int(m_dt.group(1))
                mm_n = MOIS_FR_VERS_NUM[m_dt.group(2)]
                aaaa = int(m_dt.group(3))
                try:
                    dt_val = date(aaaa, mm_n, jj)
                    date_paiement_str = dt_val.strftime("%d/%m/%Y")
                    jour_paiement = jj
                    if mois_num is None:
                        mois_num = mm_n
                    if annee_num is None:
                        annee_num = aaaa
                except ValueError:
                    pass
                break

    # 4. TOTAUX DU MOIS & NET A PAYER
    total_a_payer: Decimal | None = None
    total_a_deduire: Decimal | None = None
    net_a_payer: Decimal | None = None

    for idx, ligne in enumerate(lignes_texte):
        norm = _normaliser_maj_sans_accents(ligne)
        if "TOTAUX DU MOIS" in norm:
            apres = ligne[norm.find("TOTAUX DU MOIS") + len("TOTAUX DU MOIS") :]
            montants_tot = [
                _parser_montant_fr(mm.group(0))
                for mm in motif_montant.finditer(apres)
            ]
            if len(montants_tot) >= 2:
                total_a_payer = montants_tot[0]
                total_a_deduire = montants_tot[1]
        if "NET A PAYER" in norm and "AVANT IMPOT" not in norm:
            apres = ligne[norm.find("NET A PAYER") + len("NET A PAYER") :]
            m_net = motif_montant.search(apres)
            if m_net:
                net_a_payer = _parser_montant_fr(m_net.group(0))

    if net_a_payer is None and total_a_payer is not None and total_a_deduire is not None:
        net_a_payer = arrondir_decimal(total_a_payer - total_a_deduire)

    if net_a_payer is None:
        # Dernier recours : somme des lignes A_PAYER - A_DEDUIRE
        somme_p = sommer_montants_decimal(
            l["montant"] for l in lignes_codes if l["colonne"] == "A_PAYER"
        )
        somme_d = sommer_montants_decimal(
            l["montant"] for l in lignes_codes if l["colonne"] == "A_DEDUIRE"
        )
        net_a_payer = arrondir_decimal(somme_p - somme_d)

    if net_a_payer <= ZERO_DECIMAL:
        return (
            False,
            f"Impossible d'extraire un Net à payer positif ({net_a_payer:.2f} €).",
            {},
        )

    coherence_totaux = True
    if total_a_payer is not None and total_a_deduire is not None:
        coherence_totaux = sont_equilibres(
            arrondir_decimal(total_a_payer - total_a_deduire), net_a_payer
        )

    # 5. Agent destinataire ('MR ...', 'MME ...', 'MLLE ...', 'M. ...')
    agent = ""
    motif_agent = re.compile(
        r"\b((?:MR|MME|MLLE|MLE|M\.)\s+[A-ZÀ-Ÿ][A-ZÀ-Ÿ\-\s']{2,50})"
    )
    # On cherche de préférence dans la seconde moitié du bulletin (bloc adresse)
    debut_bloc = max(0, len(lignes_texte) // 2)
    for ligne in lignes_texte[debut_bloc:]:
        m_ag = motif_agent.search(ligne)
        if m_ag:
            candidat = " ".join(m_ag.group(1).split())
            # Éviter de capturer du bruit 2D-DOC en bout de ligne
            candidat = re.split(r"\s{3,}", candidat)[0].strip()
            if len(candidat) >= 5:
                agent = candidat
                break

    # 6. IBAN de virement
    iban: str | None = None
    motif_iban = re.compile(
        r"\b([A-Z]{2}\d{2}(?:\s?[0-9A-Z]{4}){4,7}(?:\s?[0-9A-Z]{1,4})?)\b"
    )
    for ligne in lignes_texte[debut_bloc:]:
        m_ib = motif_iban.search(ligne.upper())
        if m_ib:
            candidat = re.sub(r"\s+", "", m_ib.group(1))
            if candidat.startswith("FR") and len(candidat) == 27:
                iban = candidat
                break

    # 7. Données fiscales (Montant imposable du mois & cumul annuel, Taux PAS, PAS prélevé)
    taux_pas: Decimal | None = None
    motif_taux_pas = re.compile(r"TAUX\s+[A-Z]+\s+(\d+[.,]\d+)\s*%")
    for ligne in lignes_texte:
        norm = _normaliser_maj_sans_accents(ligne)
        m_tp = motif_taux_pas.search(norm)
        if m_tp:
            try:
                taux_pas = arrondir_decimal(m_tp.group(1).replace(",", "."))
            except Exception:
                pass
            break

    pas_preleve = sommer_montants_decimal(
        l["montant"]
        for l in lignes_codes
        if l["code"] == "558000" and l["colonne"] == "A_DEDUIRE"
    )

    montant_imposable_annee: Decimal | None = None
    montant_imposable_mois: Decimal | None = None
    for idx in range(debut_bloc, len(lignes_texte)):
        norm = _normaliser_maj_sans_accents(lignes_texte[idx])
        if "DE L' ANNEE" in norm or "DE L'ANNEE" in norm:
            for l_suiv in lignes_texte[idx + 1 : idx + 6]:
                if "€" in l_suiv:
                    mnts = [
                        _parser_montant_fr(mm.group(0))
                        for mm in motif_montant.finditer(l_suiv)
                    ]
                    if len(mnts) >= 2:
                        montant_imposable_annee = mnts[0]
                        montant_imposable_mois = mnts[1]
                    elif len(mnts) == 1:
                        montant_imposable_mois = mnts[0]
                    break
            if montant_imposable_mois is not None:
                break

    # Vérification / fallback analytique sur la formule PAY18E exacte :
    # Net avant impôt (011100) + CSG ND (401201) + CRDS (401501) + ALAN part empl. (720380)
    # + ALAN action soc. (720378) + ALAN aide retr. (720379) - Navigo (200039) - Télétravail (200042)
    net_av_impot = sommer_montants_decimal(
        l["montant"] for l in lignes_codes if l["code"] == "011100"
    )
    if montant_imposable_mois is None and net_av_impot > ZERO_DECIMAL:
        reintegrations = sommer_montants_decimal(
            l["montant"]
            for l in lignes_codes
            if l["code"] in ("401201", "401501", "720380", "720378", "720379")
        )
        exonerations = sommer_montants_decimal(
            l["montant"]
            for l in lignes_codes
            if l["code"] in ("200039", "200042") and l["colonne"] == "A_PAYER"
        )
        montant_imposable_mois = arrondir_decimal(
            net_av_impot + reintegrations - exonerations
        )

    if mois_num is None or annee_num is None:
        return (
            False,
            "Impossible de détecter le mois et l'année sur ce bulletin de paie.",
            {},
        )

    periode_libelle = f"{NUM_VERS_MOIS_FR.get(mois_num, str(mois_num))} {annee_num}"

    bulletin = {
        "mois": mois_num,
        "annee": annee_num,
        "periode_libelle": periode_libelle,
        "date_paiement": date_paiement_str,
        "jour_paiement": jour_paiement,
        "agent": agent,
        "iban": iban,
        "net_a_payer": arrondir_decimal(net_a_payer),
        "total_a_payer": total_a_payer,
        "total_a_deduire": total_a_deduire,
        "coherence_totaux": coherence_totaux,
        "montant_imposable_mois": montant_imposable_mois,
        "montant_imposable_annee": montant_imposable_annee,
        "pas_preleve": pas_preleve,
        "taux_pas": taux_pas,
        "lignes": lignes_codes,
    }
    return True, "Bulletin DGFIP PAY18E analysé avec succès.", bulletin


def analyser_pdf_bulletin_paie(chemin_pdf: str) -> tuple[bool, str, dict[str, Any]]:
    """Pipeline complet : extrait le texte du PDF puis parse le bulletin DGFIP PAY18E."""
    ok_txt, texte_ou_err = extraire_texte_pdf_paie(chemin_pdf)
    if not ok_txt:
        return False, texte_ou_err, {}
    return parser_texte_bulletin_dgfip(texte_ou_err)


def extraire_valeurs_masque_depuis_lignes(
    lignes_ecriture: list[dict[str, Any]], chemin_xml: str | None = None
) -> dict[str, Any]:
    """Extrait les valeurs initiales du masque manuel (banque, net, montants par règle) depuis une écriture existante."""
    cfg = charger_config_mapping_paie(chemin_xml)
    params = cfg["parametres"]
    regles = cfg["regles"]

    compte_banque = params["compte_banque_defaut"]
    net_a_payer = ZERO_DECIMAL
    montants_regles: dict[str, Decimal] = {r["id"]: ZERO_DECIMAL for r in regles}

    for l in lignes_ecriture or []:
        cpt = str(l.get("id_compte") or "").strip()
        deb = arrondir_decimal(l.get("debit") or 0.0)
        cred = arrondir_decimal(l.get("credit") or 0.0)
        if cpt.startswith("512") and deb > ZERO_DECIMAL:
            compte_banque = cpt
            net_a_payer = arrondir_decimal(net_a_payer + deb)
            continue
        for r in regles:
            if r["compte"] == cpt:
                if r["sens"] == "DEBIT" and deb > ZERO_DECIMAL:
                    montants_regles[r["id"]] = arrondir_decimal(
                        montants_regles[r["id"]] + deb
                    )
                    break
                if r["sens"] == "CREDIT" and cred > ZERO_DECIMAL:
                    montants_regles[r["id"]] = arrondir_decimal(
                        montants_regles[r["id"]] + cred
                    )
                    break

    return {
        "compte_banque": compte_banque,
        "net_a_payer": net_a_payer,
        "montants_regles": montants_regles,
    }


def construire_bulletin_manuel(
    annee: int,
    mois: int,
    net_a_payer: Decimal | float | str,
    montants_par_regle: dict[str, Decimal | float | str],
    date_paiement: str | None = None,
    compte_banque: str | None = None,
    agent: str = "",
    chemin_xml: str | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Construit un bulletin structuré depuis le masque manuel XML, 100 % compatible avec `ventiler_bulletin_paie`."""
    try:
        ex = int(annee)
        m_int = int(mois)
    except (TypeError, ValueError):
        return False, "Mois ou année invalide.", {}
    if not (1 <= m_int <= 12):
        return False, "Le mois doit être compris entre 1 et 12.", {}

    try:
        net_dec = arrondir_decimal(net_a_payer)
    except Exception:
        return False, "Montant 'Net à payer' invalide.", {}
    if net_dec <= ZERO_DECIMAL:
        return False, "Le montant 'Net à payer' doit être strictement supérieur à 0.00 €.", {}

    cfg = charger_config_mapping_paie(chemin_xml)
    params = cfg["parametres"]
    regles = cfg["regles"]

    jour_paie = int(params["jour_paiement_defaut"])
    date_propre = (date_paiement or "").strip() or None
    if date_propre:
        try:
            jj_s, mm_s, aa_s = date_propre.split("/")
            dt_val = date(int(aa_s), int(mm_s), int(jj_s))
            date_propre = dt_val.strftime("%d/%m/%Y")
            jour_paie = dt_val.day
        except Exception:
            return (
                False,
                f"Date de paiement invalide ({date_paiement}). Format JJ/MM/AAAA requis.",
                {},
            )

    lignes_synthetiques: list[dict[str, Any]] = []
    for r in regles:
        val_raw = (montants_par_regle or {}).get(r["id"], ZERO_DECIMAL)
        try:
            mnt = arrondir_decimal(val_raw or ZERO_DECIMAL)
        except Exception:
            return False, f"Montant invalide pour '{r['libelle_masque']}'.", {}
        if mnt < ZERO_DECIMAL:
            return (
                False,
                f"Le montant pour '{r['libelle_masque']}' ne peut pas être négatif.",
                {},
            )
        if mnt > ZERO_DECIMAL:
            lignes_synthetiques.append(
                {
                    "code": r["codes"][0],
                    "libelle": r["libelle_masque"],
                    "colonne": r["colonne"],
                    "montant": mnt,
                }
            )

    cpt_bq = (compte_banque or "").strip() or params["compte_banque_defaut"]
    bulletin = {
        "mois": m_int,
        "annee": ex,
        "periode_libelle": f"{NUM_VERS_MOIS_FR.get(m_int, str(m_int))} {ex}",
        "date_paiement": date_propre,
        "jour_paiement": jour_paie,
        "agent": (agent or "").strip() or "Saisie manuelle (masque XML)",
        "iban": None,
        "compte_banque_force": cpt_bq,
        "net_a_payer": net_dec,
        "total_a_payer": None,
        "total_a_deduire": None,
        "coherence_totaux": True,
        "lignes": lignes_synthetiques,
        "source_saisie": "MANUELLE",
    }
    return True, "Bulletin saisi manuellement.", bulletin


def resoudre_compte_banque_par_iban(
    iban: str | None, compte_defaut: str = "51210"
) -> tuple[str, str]:
    """Résout le compte comptable 512xx associé à un IBAN dans `comptes_bancaires`.

    Retourne `(id_compte, source_resolution)`.
    """
    iban_norm = re.sub(r"\s+", "", (iban or "").upper())
    if not iban_norm:
        return compte_defaut, "défaut XML (IBAN absent)"

    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT cb.id_compte_banque, cb.libelle, cbl.id_compte
            FROM comptes_bancaires cb
            INNER JOIN comptes_bancaires_liaisons cbl
                ON cb.id_compte_banque = cbl.id_compte_banque
            WHERE REPLACE(UPPER(cb.iban), ' ', '') = ?
            ORDER BY CASE WHEN cbl.id_compte LIKE '512%' THEN 0 ELSE 1 END,
                     cbl.id_compte ASC;
            """,
            (iban_norm,),
        )
        row = cursor.fetchone()
        if row and row["id_compte"]:
            return (
                str(row["id_compte"]),
                f"IBAN reconnu ({row['libelle']})",
            )

    return compte_defaut, "défaut XML (IBAN non recensé)"


def ventiler_bulletin_paie(
    bulletin: dict[str, Any],
    annee_cible: int | None = None,
    exclure_ponctuels: bool = False,
    chemin_xml: str | None = None,
) -> dict[str, Any]:
    """Calcule la ventilation comptable équilibrée (partie double stricte) d'un bulletin analysé.

    Si `exclure_ponctuels=True` (typiquement pour construire un modèle annuel 12 mois),
    les règles marquées `ponctuel="1"` (ex. Forfait télétravail) sont exclues et leur
    impact est neutralisé sur le Net à payer bancaire afin que le traitement résiduel
    `70110` et la trésorerie mensuelle type restent exacts.
    """
    ex_cible = int(
        annee_cible if annee_cible is not None else session.obtenir_exercice_actif()
    )
    cfg = charger_config_mapping_paie(chemin_xml)
    params = cfg["parametres"]
    regles = cfg["regles"]

    if bulletin.get("compte_banque_force"):
        compte_banque = str(bulletin["compte_banque_force"]).strip()
        source_banque = "saisie manuelle"
    else:
        compte_banque, source_banque = resoudre_compte_banque_par_iban(
            bulletin.get("iban"), params["compte_banque_defaut"]
        )
    compte_residuel = params["compte_traitement_residuel"]
    lib_residuel_xml = params["libelle_traitement_residuel"]

    lignes_bulletin = bulletin.get("lignes") or []
    net_a_payer_brut = arrondir_decimal(bulletin["net_a_payer"])

    lignes_debits: list[dict[str, Any]] = []
    lignes_credits: list[dict[str, Any]] = []
    ponctuels_exclus: list[dict[str, Any]] = []
    ajustement_net = ZERO_DECIMAL
    codes_mappes: set[tuple[str, str]] = set()

    for regle in regles:
        codes_set = set(regle["codes"])
        col_cible = regle["colonne"]
        lignes_match = [
            l
            for l in lignes_bulletin
            if l["code"] in codes_set and l["colonne"] == col_cible
        ]
        montant_regle = sommer_montants_decimal(l["montant"] for l in lignes_match)
        if montant_regle == ZERO_DECIMAL:
            continue

        for lm in lignes_match:
            codes_mappes.add((lm["code"], lm["colonne"]))

        if exclure_ponctuels and regle["ponctuel"]:
            ponctuels_exclus.append(
                {
                    "id": regle["id"],
                    "compte": regle["compte"],
                    "libelle": regle["libelle_compte"],
                    "montant": montant_regle,
                    "colonne": col_cible,
                }
            )
            # Neutralisation de l'impact sur le Net à payer du modèle mensuel type
            if col_cible == "A_PAYER":
                ajustement_net = arrondir_decimal(ajustement_net - montant_regle)
            else:
                ajustement_net = arrondir_decimal(ajustement_net + montant_regle)
            continue

        details_calc = [
            f"{lm['code']} {lm['libelle']} ({lm['colonne']}) : {lm['montant']:.2f} €"
            for lm in lignes_match
        ]
        if len(lignes_match) > 1:
            termes = " + ".join(f"{lm['montant']:.2f}" for lm in lignes_match)
            details_calc.append(
                f"Agrégat ({len(lignes_match)} lignes) : {termes} = {montant_regle:.2f} €"
            )

        entree = {
            "id_compte": regle["compte"],
            "libelle_regle": regle["libelle_compte"],
            "regle_id": regle["id"],
            "sens_naturel": regle["sens_naturel"],
            "ponctuel": regle["ponctuel"],
            "debit": arrondir_montant(montant_regle) if regle["sens"] == "DEBIT" else 0.0,
            "credit": arrondir_montant(montant_regle) if regle["sens"] == "CREDIT" else 0.0,
            "details_calcul": details_calc,
        }
        if regle["sens"] == "DEBIT":
            lignes_debits.append(entree)
        else:
            lignes_credits.append(entree)

    net_a_payer_retenu = arrondir_decimal(net_a_payer_brut + ajustement_net)

    details_banque = [
        f"NET À PAYER bulletin : {net_a_payer_brut:.2f} € ({source_banque})",
    ]
    if exclure_ponctuels and ponctuels_exclus:
        for px in ponctuels_exclus:
            signe = "-" if px["colonne"] == "A_PAYER" else "+"
            details_banque.append(
                f"Ponctuel exclu ({px['compte']} {px['libelle']}) : {signe}{px['montant']:.2f} €"
            )
        details_banque.append(
            f"Net mensuel type retenu = {net_a_payer_retenu:.2f} €"
        )

    # Ligne banque (512xx) en tête des débits
    ligne_banque = {
        "id_compte": compte_banque,
        "libelle_regle": f"Net à payer ({source_banque})",
        "regle_id": "banque_net",
        "sens_naturel": "D",
        "ponctuel": False,
        "debit": arrondir_montant(net_a_payer_retenu),
        "credit": 0.0,
        "details_calcul": details_banque,
    }
    tous_debits = [ligne_banque] + lignes_debits

    total_debits = sommer_montants_decimal(l["debit"] for l in tous_debits)
    total_autres_credits = sommer_montants_decimal(l["credit"] for l in lignes_credits)
    montant_residuel = arrondir_decimal(total_debits - total_autres_credits)

    details_residuel = [
        f"Solde d'équilibre auto = Total Débits ({total_debits:.2f} €) - Autres Crédits ({total_autres_credits:.2f} €) = {montant_residuel:.2f} €",
    ]
    lignes_non_mappees = [
        l
        for l in lignes_bulletin
        if l["colonne"] in ("A_PAYER", "A_DEDUIRE")
        and (l["code"], l["colonne"]) not in codes_mappes
    ]
    if lignes_non_mappees:
        tot_p_nm = sommer_montants_decimal(
            l["montant"] for l in lignes_non_mappees if l["colonne"] == "A_PAYER"
        )
        tot_d_nm = sommer_montants_decimal(
            l["montant"] for l in lignes_non_mappees if l["colonne"] == "A_DEDUIRE"
        )
        details_residuel.append(
            f"Éléments absorbés ({len(lignes_non_mappees)} lignes) : À payer +{tot_p_nm:.2f} € | Retenues (PC/CSG/CRDS/RAFP...) -{tot_d_nm:.2f} €"
        )
        exemples = ", ".join(
            f"{l['code']} ({'+' if l['colonne'] == 'A_PAYER' else '-'}{l['montant']:.2f})"
            for l in lignes_non_mappees[:6]
        )
        if len(lignes_non_mappees) > 6:
            exemples += f", ... (+{len(lignes_non_mappees) - 6} autres)"
        details_residuel.append(f"Codes : {exemples}")

    ligne_residuelle = {
        "id_compte": compte_residuel,
        "libelle_regle": lib_residuel_xml,
        "regle_id": "traitement_residuel",
        "sens_naturel": "C",
        "ponctuel": False,
        "debit": 0.0,
        "credit": arrondir_montant(montant_residuel),
        "details_calcul": details_residuel,
    }
    tous_credits = [ligne_residuelle] + lignes_credits

    lignes_ventilees = tous_debits + tous_credits

    # Vérification de l'existence de chaque compte dans plan_de_comptes pour l'exercice cible
    comptes_manquants_map: dict[str, dict[str, str]] = {}
    for l in lignes_ventilees:
        cpt = l["id_compte"]
        lib_bdd = chercher_libelle_compte(cpt, annee=ex_cible)
        if lib_bdd:
            l["compte_existe"] = True
            l["libelle_compte"] = lib_bdd
        else:
            l["compte_existe"] = False
            l["libelle_compte"] = l["libelle_regle"]
            if cpt not in comptes_manquants_map:
                comptes_manquants_map[cpt] = {
                    "id_compte": cpt,
                    "libelle": l["libelle_regle"],
                    "sens_naturel": l["sens_naturel"],
                    "regle_id": l["regle_id"],
                }

    tot_d = sommer_montants_decimal(l["debit"] for l in lignes_ventilees)
    tot_c = sommer_montants_decimal(l["credit"] for l in lignes_ventilees)

    return {
        "annee_cible": ex_cible,
        "compte_banque": compte_banque,
        "source_banque": source_banque,
        "compte_residuel": compte_residuel,
        "moyen_paiement": params["moyen_paiement"],
        "jour_paiement_defaut": params["jour_paiement_defaut"],
        "net_a_payer_brut": net_a_payer_brut,
        "net_a_payer_retenu": net_a_payer_retenu,
        "montant_residuel": montant_residuel,
        "exclure_ponctuels": bool(exclure_ponctuels),
        "ponctuels_exclus": ponctuels_exclus,
        "lignes": lignes_ventilees,
        "total_debit": tot_d,
        "total_credit": tot_c,
        "equilibre": sont_equilibres(tot_d, tot_c) and montant_residuel > ZERO_DECIMAL,
        "comptes_manquants": list(comptes_manquants_map.values()),
    }


def creer_comptes_paie_a_la_volee(
    annee: int, comptes_manquants: list[dict[str, str]]
) -> tuple[bool, str, int]:
    """Crée à la volée dans `plan_de_comptes` les comptes manquants détectés lors de l'import paie."""
    ex_cible = int(annee)
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé.", 0
    if not comptes_manquants:
        return True, "Aucun compte manquant à créer.", 0

    nb_crees = 0
    with bdd.connexion_bdd() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            for item in comptes_manquants:
                cid = str(item.get("id_compte") or "").strip()
                lib = " ".join(str(item.get("libelle") or cid).split())
                if len(cid) != 5 or not cid.isdigit():
                    conn.rollback()
                    return False, f"Numéro de compte invalide : '{cid}'.", 0

                cursor.execute(
                    "SELECT 1 FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
                    (cid, ex_cible),
                )
                if cursor.fetchone():
                    continue

                cl = int(cid[0])
                sens_nat = str(item.get("sens_naturel") or ("C" if cl in (1, 7) else "D")).upper()
                if sens_nat not in ("D", "C"):
                    sens_nat = "C" if cl in (1, 7) else "D"
                est_bud = 1 if cl in (6, 7) else 0
                parent = trouver_parent_existant(cursor, cid, ex_cible)

                cursor.execute(
                    """
                    INSERT INTO plan_de_comptes
                    (id_compte, annee, ancien_compte, libelle, compte_parent, classe_pcg,
                     description, est_racine, sens_naturel, est_budgetaire)
                    VALUES (?, ?, NULL, ?, ?, ?, ?, 0, ?, ?);
                    """,
                    (
                        cid,
                        ex_cible,
                        lib,
                        parent,
                        cl,
                        "Création à la volée (import paie PDF)",
                        sens_nat,
                        est_bud,
                    ),
                )
                nb_crees += 1

            if nb_crees > 0:
                recalculer_sens_racines(cursor, ex_cible)
            conn.commit()
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de la création des comptes : {exc}", 0

    if nb_crees > 0:
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        liste_ids = ", ".join(c["id_compte"] for c in comptes_manquants)
        enregistrer_audit(
            "PLAN",
            "CREATION_COMPTE_PAIE",
            f"Création à la volée de {nb_crees} compte(s) paie ({liste_ids}) sur {ex_cible}",
            annee=ex_cible,
        )

    return True, f"{nb_crees} compte(s) créé(s) dans le Plan de comptes ({ex_cible}).", nb_crees


def lister_abonnements_paie(
    annee: int | None = None, chemin_xml: str | None = None
) -> list[dict[str, Any]]:
    """Retourne les abonnements actifs identifiés comme des salaires / bulletins de paie.

    Un abonnement est reconnu comme paie si :
      - l'une de ses lignes (ou son compte crédit) utilise le `compte_traitement_residuel`
        configuré dans `config/mapping_paie.xml` (ex. `70110`), OU
      - son libellé contient 'salaire', 'paie', 'paye' ou 'traitement'.
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    try:
        cfg = charger_config_mapping_paie(chemin_xml)
        cpt_residuel = cfg["parametres"]["compte_traitement_residuel"]
    except Exception:
        cpt_residuel = "70110"

    abos = lister_abonnements(annee=ex_cible, inclure_inactifs=False)
    mots_cles = ("salaire", "paie", "paye", "traitement")
    resultats: list[dict[str, Any]] = []

    with bdd.connexion_bdd() as conn:
        for abo in abos:
            lib_low = _normaliser_maj_sans_accents(abo.get("libelle", "")).lower()
            est_paie = any(mc in lib_low for mc in mots_cles)
            if not est_paie:
                if (
                    abo.get("compte_credit") == cpt_residuel
                    or abo.get("compte_debit") == cpt_residuel
                ):
                    est_paie = True
                else:
                    lignes_abo = obtenir_lignes_abonnement(
                        int(abo["id_abonnement"]), conn=conn
                    )
                    if any(l["id_compte"] == cpt_residuel for l in lignes_abo):
                        est_paie = True
            if est_paie:
                resultats.append(abo)

    return resultats


def suggerer_libelle_abonnement_paie(bulletin: dict[str, Any]) -> str:
    """Propose un libellé lisible pour un nouvel abonnement de paie (ex. 'Salaire Romain')."""
    agent = (bulletin.get("agent") or "").strip()
    if agent:
        mots = [
            m
            for m in agent.split()
            if m.upper() not in ("MR", "MME", "MLLE", "MLE", "M.")
        ]
        if mots:
            # Sur PAY18E l'ordre est NOM [NOM2] PRENOM : on prend le dernier mot (Prénom)
            prenom = mots[-1].capitalize()
            return f"Salaire {prenom}"
    return "Salaire DGFIP"


def appliquer_import_paie(
    bulletin: dict[str, Any],
    ventilation: dict[str, Any],
    mode: str,
    annee_cible: int | None = None,
    id_abonnement: int | None = None,
    libelle_abonnement: str | None = None,
    date_debut_modele: str | None = None,
    comptabiliser: bool = False,
) -> tuple[bool, str, dict[str, Any]]:
    """Applique la ventilation d'un bulletin de paie dans les abonnements / échéanciers.

    Modes supportés :
      - `CREER_MODELE` : crée un nouvel abonnement multi-lignes (par défaut à partir
        du `01/01/{annee_cible}`, sans date de fin) générant les 12 échéances annuelles.
      - `MAJ_MODELE` : met à jour le modèle d'un abonnement existant et propage aux
        échéances `A_VENIR` de l'exercice.
      - `MAJ_ECHEANCE` : met à jour uniquement l'échéance correspondant au mois du
        bulletin (sans modifier le modèle annuel), et la comptabilise au Journal si
        `comptabiliser=True`.
    """
    ex_cible = int(
        annee_cible if annee_cible is not None else session.obtenir_exercice_actif()
    )
    if bdd.exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé.", {}

    if ventilation.get("comptes_manquants"):
        manq = ", ".join(c["id_compte"] for c in ventilation["comptes_manquants"])
        return (
            False,
            f"Comptes manquants dans le Plan de comptes ({ex_cible}) : {manq}. "
            "Créez-les d'abord à la volée.",
            {},
        )

    if not ventilation.get("equilibre"):
        return False, "La ventilation calculée n'est pas équilibrée.", {}

    lignes_abo = [
        {
            "id_compte": l["id_compte"],
            "debit": l["debit"],
            "credit": l["credit"],
        }
        for l in ventilation["lignes"]
    ]
    jour_paie = int(
        bulletin.get("jour_paiement") or ventilation.get("jour_paiement_defaut") or 26
    )
    moyen_p = ventilation.get("moyen_paiement") or "Virement"
    mode_u = (mode or "").strip().upper()

    if mode_u == "CREER_MODELE":
        lib = (libelle_abonnement or "").strip() or suggerer_libelle_abonnement_paie(
            bulletin
        )
        d_debut = (date_debut_modele or "").strip() or f"01/01/{ex_cible}"
        ok, msg, new_id = creer_abonnement(
            libelle=lib,
            date_debut=d_debut,
            date_fin=None,
            jour_prelevement=jour_paie,
            montant=float(ventilation["total_debit"]),
            compte_debit=ventilation["compte_banque"],
            compte_credit=ventilation["compte_residuel"],
            moyen_paiement=moyen_p,
            annee=ex_cible,
            lignes=lignes_abo,
        )
        return ok, msg, {"id_abonnement": new_id, "mode": mode_u}

    if mode_u == "MAJ_MODELE":
        if id_abonnement is None:
            return False, "Aucun abonnement cible sélectionné.", {}
        abos = lister_abonnements(annee=ex_cible, inclure_inactifs=True)
        abo_cible = next(
            (a for a in abos if int(a["id_abonnement"]) == int(id_abonnement)), None
        )
        if not abo_cible:
            return False, f"Abonnement #{id_abonnement} introuvable.", {}

        lib = (libelle_abonnement or "").strip() or abo_cible["libelle"]
        ok, msg = modifier_abonnement(
            id_abonnement=int(id_abonnement),
            libelle=lib,
            date_debut=abo_cible["date_debut"],
            date_fin=abo_cible["date_fin"],
            jour_prelevement=jour_paie,
            montant=float(ventilation["total_debit"]),
            compte_debit=ventilation["compte_banque"],
            compte_credit=ventilation["compte_residuel"],
            moyen_paiement=abo_cible.get("moyen_paiement") or moyen_p,
            annee=ex_cible,
            lignes=lignes_abo,
            propager_a_venir=True,
        )
        return ok, msg, {"id_abonnement": int(id_abonnement), "mode": mode_u}

    if mode_u == "MAJ_ECHEANCE":
        if id_abonnement is None:
            return False, "Aucun abonnement cible sélectionné.", {}
        mois_bul = int(bulletin["mois"])
        annee_bul = int(bulletin["annee"])
        if annee_bul != ex_cible:
            return (
                False,
                f"Le bulletin concerne {bulletin['periode_libelle']} mais l'exercice actif est {ex_cible}.",
                {},
            )

        synchroniser_echeances_exercice(ex_cible)
        echeances = lister_echeances_abonnement(int(id_abonnement), annee=ex_cible)
        ech_cible = next(
            (
                e
                for e in echeances
                if int(e["annee"]) == ex_cible and int(e["mois"]) == mois_bul
            ),
            None,
        )
        if not ech_cible:
            return (
                False,
                f"Aucune échéance trouvée pour {bulletin['periode_libelle']} sur cet abonnement.",
                {},
            )
        if ech_cible["statut"] == "COMPTABILISEE":
            return (
                False,
                f"L'échéance de {bulletin['periode_libelle']} est déjà comptabilisée au Journal.",
                {"id_echeance": int(ech_cible["id_echeance"])},
            )

        date_eff = bulletin.get("date_paiement") or ech_cible["date_echeance"]
        lib_base = (libelle_abonnement or "").strip() or ech_cible["libelle"]
        ok_m, msg_m = modifier_echeance(
            id_echeance=int(ech_cible["id_echeance"]),
            date_echeance=date_eff,
            libelle=lib_base,
            montant=float(ventilation["total_debit"]),
            compte_debit=ventilation["compte_banque"],
            compte_credit=ventilation["compte_residuel"],
            lignes=lignes_abo,
        )
        if not ok_m:
            return False, msg_m, {}

        id_op = None
        if comptabiliser:
            ok_c, msg_c, id_op = comptabiliser_echeance(
                int(ech_cible["id_echeance"]), date_effective=date_eff
            )
            if not ok_c:
                return (
                    False,
                    f"Échéance mise à jour mais échec de la comptabilisation : {msg_c}",
                    {"id_echeance": int(ech_cible["id_echeance"])},
                )
            enregistrer_suivi_fiscal_paie(
                bulletin, ventilation, ex_cible, id_op=id_op
            )
            return (
                True,
                f"Paie {bulletin['periode_libelle']} importée et comptabilisée au Journal ({msg_c}).",
                {
                    "id_abonnement": int(id_abonnement),
                    "id_echeance": int(ech_cible["id_echeance"]),
                    "id_op": id_op,
                    "mode": mode_u,
                },
            )

        enregistrer_suivi_fiscal_paie(bulletin, ventilation, ex_cible, id_op=None)
        return (
            True,
            f"Échéance {bulletin['periode_libelle']} mise à jour (Net {ventilation['net_a_payer_retenu']:.2f} €).",
            {
                "id_abonnement": int(id_abonnement),
                "id_echeance": int(ech_cible["id_echeance"]),
                "id_op": None,
                "mode": mode_u,
            },
        )

    return False, f"Mode d'import inconnu : {mode}", {}


def enregistrer_suivi_fiscal_paie(
    bulletin: dict[str, Any],
    ventilation: dict[str, Any],
    annee_cible: int,
    id_op: int | None = None,
) -> None:
    """Enregistre ou met à jour la ligne fiscale mensuelle dans `paie_suivi_fiscal` (pour Menu 3.6)."""
    mnt_imp = bulletin.get("montant_imposable_mois")
    pas_val = bulletin.get("pas_preleve")
    if pas_val is None:
        pas_val = sommer_montants_decimal(
            l["debit"] for l in ventilation.get("lignes", []) if l.get("regle_id") == "pas_impot"
        )
    if mnt_imp is None and pas_val == ZERO_DECIMAL:
        return

    agent_propre = (bulletin.get("agent") or "").strip() or "Agent"
    mois_int = int(bulletin["mois"])
    mnt_imp_f = arrondir_montant(mnt_imp) if mnt_imp is not None else 0.0
    mnt_imp_an = (
        arrondir_montant(bulletin["montant_imposable_annee"])
        if bulletin.get("montant_imposable_annee") is not None
        else None
    )
    taux_p = (
        arrondir_montant(bulletin["taux_pas"])
        if bulletin.get("taux_pas") is not None
        else None
    )
    source = "MANUEL" if bulletin.get("source_saisie") == "MANUELLE" else "PDF"

    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        cur.execute(
            """
            INSERT INTO paie_suivi_fiscal
                (annee, mois, agent, montant_imposable_mois, montant_imposable_annee,
                 pas_preleve, taux_pas, net_a_payer, id_op, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(annee, mois, agent) DO UPDATE SET
                montant_imposable_mois = excluded.montant_imposable_mois,
                montant_imposable_annee = COALESCE(excluded.montant_imposable_annee, paie_suivi_fiscal.montant_imposable_annee),
                pas_preleve = excluded.pas_preleve,
                taux_pas = COALESCE(excluded.taux_pas, paie_suivi_fiscal.taux_pas),
                net_a_payer = excluded.net_a_payer,
                id_op = COALESCE(excluded.id_op, paie_suivi_fiscal.id_op),
                source = excluded.source;
            """,
            (
                int(annee_cible),
                mois_int,
                agent_propre,
                mnt_imp_f,
                mnt_imp_an,
                arrondir_montant(pas_val),
                taux_p,
                arrondir_montant(ventilation.get("net_a_payer_retenu", 0.0)),
                int(id_op) if id_op is not None else None,
                source,
            ),
        )
        conn.commit()
