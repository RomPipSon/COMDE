"""Logique métier et requêtes SQL du Tableau de bord synthétique (écran TDB, Menu 0)."""

import calendar
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal
from xml.sax.saxutils import quoteattr

import core.bdd as bdd
import core.session as session
from core.bdd import get_connection
from modules.analyse.budget_data import calculer_suivi_budget
from modules.analyse.controles_compta_data import executer_controles_comptables
from modules.banque.banques_data import (
    lister_comptes_bancaires,
    obtenir_compte_principal,
    obtenir_dernier_solde_releve,
)
from modules.tiers.tiers_data import lister_echeancier_global
from utils.montants import ZERO_DECIMAL, arrondir_decimal, vers_decimal

CONFIG_TABLEAU_BORD_PATH = os.path.join(bdd.CONFIG_DIR, "tableau_bord.xml")

NOMS_MOIS_FR = (
    "",
    "Janvier",
    "Février",
    "Mars",
    "Avril",
    "Mai",
    "Juin",
    "Juillet",
    "Août",
    "Septembre",
    "Octobre",
    "Novembre",
    "Décembre",
)


def _chemin_xml_tdb(chemin_xml: str | None = None) -> str:
    return chemin_xml or CONFIG_TABLEAU_BORD_PATH


def charger_config_tableau_bord_xml(chemin_xml: str | None = None) -> dict:
    """Charge et valide config/tableau_bord.xml (budgets surveillés & contrôles actifs)."""
    chemin = _chemin_xml_tdb(chemin_xml)
    if not os.path.exists(chemin):
        raise FileNotFoundError(f"Fichier de configuration introuvable : {chemin}")

    tree = ET.parse(chemin)
    racine = tree.getroot()
    if racine.tag != "tableau_bord":
        raise ValueError("Balise racine <tableau_bord> attendue.")

    seuil_defaut = Decimal("85")
    budgets: list[dict] = []
    bloc_budgets = racine.find("budgets_surveilles")
    if bloc_budgets is not None:
        raw_seuil = (bloc_budgets.attrib.get("seuil_alerte_pct") or "").strip()
        if raw_seuil:
            seuil_defaut = arrondir_decimal(vers_decimal(raw_seuil))
        for el in bloc_budgets.findall("poste"):
            compte_brut = str(el.attrib.get("compte", "")).strip()
            codes = [c.strip() for c in compte_brut.split(",") if c.strip()]
            if not codes or any(not c.isdigit() or len(c) > 5 for c in codes):
                raise ValueError(
                    f"Attribut compte invalide dans <poste> : '{compte_brut}' (1 à 5 chiffres, séparés par des virgules)."
                )
            libelle = str(el.attrib.get("libelle", "")).strip()
            exclure_brut = str(el.attrib.get("exclure", "")).strip()
            exclus = [c.strip() for c in exclure_brut.split(",") if c.strip()]
            if any(not c.isdigit() or len(c) > 5 for c in exclus):
                raise ValueError(
                    f"Attribut exclure invalide dans <poste> : '{exclure_brut}' (1 à 5 chiffres, séparés par des virgules)."
                )
            actif = str(el.attrib.get("actif", "1")).strip() not in ("0", "false", "False")
            raw_s = (el.attrib.get("seuil_alerte_pct") or "").strip()
            seuil_poste = (
                arrondir_decimal(vers_decimal(raw_s)) if raw_s else seuil_defaut
            )
            budgets.append(
                {
                    "compte": ",".join(codes),
                    "codes": codes,
                    "exclure": exclus,
                    "libelle": libelle,
                    "seuil_alerte_pct": seuil_poste,
                    "actif": actif,
                }
            )

    controles: list[dict] | None = None
    bloc_ctrl = racine.find("controles")
    if bloc_ctrl is not None:
        controles = []
        for el in bloc_ctrl.findall("controle"):
            cid = str(el.attrib.get("id", "")).strip()
            if not cid:
                raise ValueError("Balise <controle> sans attribut id.")
            actif = str(el.attrib.get("actif", "1")).strip() not in ("0", "false", "False")
            params = {
                k: v for k, v in el.attrib.items() if k not in ("id", "actif")
            }
            controles.append({"id": cid, "actif": actif, "params": params})

    soldes_suivis: list[dict] = []
    bloc_soldes = racine.find("soldes_suivis")
    if bloc_soldes is not None:
        for el in bloc_soldes.findall("poste"):
            compte_brut = str(el.attrib.get("compte", "")).strip()
            codes = [c.strip() for c in compte_brut.split(",") if c.strip()]
            if not codes or any(not c.isdigit() or len(c) > 5 for c in codes):
                raise ValueError(
                    f"Attribut compte invalide dans <soldes_suivis>/<poste> : '{compte_brut}'."
                )
            libelle = str(el.attrib.get("libelle", "")).strip()
            exclure_brut = str(el.attrib.get("exclure", "")).strip()
            exclus = [c.strip() for c in exclure_brut.split(",") if c.strip()]
            if any(not c.isdigit() or len(c) > 5 for c in exclus):
                raise ValueError(
                    f"Attribut exclure invalide dans <soldes_suivis>/<poste> : '{exclure_brut}'."
                )
            actif = str(el.attrib.get("actif", "1")).strip() not in ("0", "false", "False")
            soldes_suivis.append(
                {
                    "compte": ",".join(codes),
                    "codes": codes,
                    "exclure": exclus,
                    "libelle": libelle,
                    "actif": actif,
                }
            )

    exclure_dettes_tiers: list[str] = []
    bloc_pire = racine.find("tresorerie_du_pire")
    if bloc_pire is not None:
        exclure_brut = str(bloc_pire.attrib.get("exclure_dettes", "")).strip()
        exclure_dettes_tiers = [c.strip() for c in exclure_brut.split(",") if c.strip()]
        if any(not c.isdigit() or len(c) > 5 for c in exclure_dettes_tiers):
            raise ValueError(
                f"Attribut exclure_dettes invalide dans <tresorerie_du_pire> : '{exclure_brut}' (1 à 5 chiffres, séparés par des virgules)."
            )

    return {
        "seuil_alerte_defaut": seuil_defaut,
        "exclure_dettes_tiers": exclure_dettes_tiers,
        "budgets": budgets,
        "soldes_suivis": soldes_suivis,
        "controles": controles,
    }


def _calculer_solde_comptes_compta(annee: int, comptes_lies: list[str]) -> Decimal:
    """Calcule Σ(Débit - Crédit) sur l'exercice pour une liste de comptes comptables."""
    cpts = [str(c).strip() for c in (comptes_lies or []) if str(c).strip()]
    if not cpts:
        return ZERO_DECIMAL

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
            (annee, *cpts),
        ).fetchone()
    finally:
        conn.close()

    deb = vers_decimal(row["deb"] if row else 0)
    cred = vers_decimal(row["cred"] if row else 0)
    return arrondir_decimal(deb - cred)


def calculer_soldes_comptes_bancaires(annee: int | None = None) -> dict:
    """Retourne les soldes comptables et derniers relevés OFX de tous les comptes bancaires actifs."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    comptes = lister_comptes_bancaires(uniquement_actifs=True)
    lignes: list[dict] = []
    total_compta = ZERO_DECIMAL

    for cb in comptes:
        solde_compta = _calculer_solde_comptes_compta(ex_cible, cb.get("comptes_lies", []))
        solde_ofx_raw, date_ofx = obtenir_dernier_solde_releve(cb["id_compte_banque"])
        solde_ofx = (
            arrondir_decimal(vers_decimal(solde_ofx_raw))
            if solde_ofx_raw is not None
            else None
        )
        total_compta = arrondir_decimal(total_compta + solde_compta)
        lignes.append(
            {
                "id_compte_banque": cb["id_compte_banque"],
                "nom_banque": cb["nom_banque"],
                "libelle": cb["libelle"],
                "est_principal": int(cb.get("est_principal") or 0) == 1,
                "comptes_lies": list(cb.get("comptes_lies", [])),
                "solde_compta": solde_compta,
                "solde_ofx": solde_ofx,
                "date_ofx": date_ofx or "",
            }
        )

    return {
        "annee": ex_cible,
        "comptes": lignes,
        "total_compta": total_compta,
    }


def _calculer_sorties_abonnements_a_venir(
    annee: int, mois_max: int, comptes_principal: list[str]
) -> tuple[Decimal, int]:
    """Calcule la somme des échéances d'abonnements A_VENIR jusqu'à mois_max débitant le compte principal."""
    cpts_set = {str(c).strip() for c in (comptes_principal or []) if str(c).strip()}
    if not cpts_set:
        return ZERO_DECIMAL, 0

    conn = get_connection()
    try:
        echeances = conn.execute(
            """
            SELECT e.id_echeance, e.montant, e.compte_credit
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON a.id_abonnement = e.id_abonnement
            WHERE e.annee = ? AND e.mois <= ? AND e.statut = 'A_VENIR' AND a.actif = 1;
            """,
            (annee, mois_max),
        ).fetchall()

        total = ZERO_DECIMAL
        nb = 0
        for ech in echeances:
            lignes_multi = conn.execute(
                """
                SELECT id_compte, credit
                FROM abonnements_echeances_lignes
                WHERE id_echeance = ?;
                """,
                (ech["id_echeance"],),
            ).fetchall()

            if lignes_multi:
                sortie_ech = ZERO_DECIMAL
                for lm in lignes_multi:
                    if str(lm["id_compte"]).strip() in cpts_set:
                        cred = arrondir_decimal(vers_decimal(lm["credit"]))
                        if cred > ZERO_DECIMAL:
                            sortie_ech = arrondir_decimal(sortie_ech + cred)
                if sortie_ech > ZERO_DECIMAL:
                    total = arrondir_decimal(total + sortie_ech)
                    nb += 1
            else:
                if str(ech["compte_credit"]).strip() in cpts_set:
                    mnt = arrondir_decimal(vers_decimal(ech["montant"]))
                    if mnt > ZERO_DECIMAL:
                        total = arrondir_decimal(total + mnt)
                        nb += 1
    finally:
        conn.close()

    return total, nb


def calculer_tresorerie_du_pire(
    annee: int | None = None,
    date_ref: date | None = None,
    exclure_comptes: list[str] | None = None,
    chemin_xml: str | None = None,
) -> dict:
    """Calcule la trésorerie du pire fin de mois :
    Solde actuel du compte principal - Dettes tiers (échues ou <= fin de mois) - Abonnements A_VENIR du mois.
    """
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    dt_ref = date_ref if date_ref is not None else session.obtenir_date_du_jour()
    mois_cible = (
        dt_ref.month
        if dt_ref.year == ex_cible
        else (1 if dt_ref.year < ex_cible else 12)
    )
    dernier_jour = calendar.monthrange(ex_cible, mois_cible)[1]
    fin_mois = date(ex_cible, mois_cible, dernier_jour)
    fin_mois_str = fin_mois.strftime("%d/%m/%Y")

    principal = obtenir_compte_principal()
    if not principal:
        return {
            "compte_principal": None,
            "fin_mois": fin_mois_str,
            "mois": mois_cible,
            "solde_principal": ZERO_DECIMAL,
            "dettes_tiers": ZERO_DECIMAL,
            "nb_dettes_tiers": 0,
            "abonnements_a_venir": ZERO_DECIMAL,
            "nb_abonnements": 0,
            "tresorerie_pire": ZERO_DECIMAL,
        }

    solde_principal = _calculer_solde_comptes_compta(
        ex_cible, principal.get("comptes_lies", [])
    )

    if exclure_comptes is None:
        try:
            exclus = list(
                charger_config_tableau_bord_xml(chemin_xml).get(
                    "exclure_dettes_tiers", []
                )
            )
        except Exception:
            exclus = []
    else:
        exclus = [str(c).strip() for c in exclure_comptes if str(c).strip()]

    # Dettes tiers non lettrées (crédit restant > 0) échues ou à échoir <= fin_mois (ou sans date)
    echeancier = lister_echeancier_global(annee=ex_cible)
    dettes_tiers = ZERO_DECIMAL
    nb_dettes = 0
    for ech in echeancier:
        id_tiers = str(ech.get("id_tiers") or "").strip()
        if exclus and id_tiers and any(
            (id_tiers == ex if len(ex) == 5 else id_tiers.startswith(ex))
            for ex in exclus
        ):
            continue
        credit = arrondir_decimal(vers_decimal(ech.get("credit", 0)))
        if credit <= ZERO_DECIMAL:
            continue
        date_ech_str = (ech.get("date_echeance") or "").strip()
        inclure = True
        if date_ech_str:
            try:
                dt_ech = datetime.strptime(date_ech_str, "%d/%m/%Y").date()
                inclure = dt_ech <= fin_mois
            except ValueError:
                inclure = True
        if inclure:
            dettes_tiers = arrondir_decimal(dettes_tiers + credit)
            nb_dettes += 1

    abos_a_venir, nb_abos = _calculer_sorties_abonnements_a_venir(
        ex_cible, mois_cible, principal.get("comptes_lies", [])
    )

    treso_pire = arrondir_decimal(solde_principal - dettes_tiers - abos_a_venir)
    return {
        "compte_principal": principal,
        "fin_mois": fin_mois_str,
        "mois": mois_cible,
        "solde_principal": solde_principal,
        "dettes_tiers": dettes_tiers,
        "nb_dettes_tiers": nb_dettes,
        "abonnements_a_venir": abos_a_venir,
        "nb_abonnements": nb_abos,
        "tresorerie_pire": treso_pire,
    }


def _charger_libelles_plan(annee: int) -> dict[str, str]:
    """Charge la table id_compte -> libelle (racines + comptes 5 chiffres) de l'exercice."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id_compte, libelle FROM plan_de_comptes WHERE annee = ?;",
            (annee,),
        ).fetchall()
        return {
            str(r["id_compte"]).strip(): str(r["libelle"] or "").replace("\n", " ").strip()
            for r in rows
        }
    finally:
        conn.close()


def _charger_echeances_a_venir_par_compte(
    annee: int, mois_max: int
) -> dict[str, Decimal]:
    """Charge la somme des échéances d'abonnements A_VENIR (mois 1..mois_max) par compte imputable.

    Convention de signe alignée sur calculer_suivi_budget :
    - Classe 6 (charges) : Débit - Crédit
    - Classe 7 (produits) : Crédit - Débit
    """
    a_venir: dict[str, Decimal] = {}
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT e.id_echeance, e.montant,
                   TRIM(COALESCE(e.compte_debit, '')) AS compte_debit,
                   TRIM(COALESCE(e.compte_credit, '')) AS compte_credit
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON a.id_abonnement = e.id_abonnement
            WHERE e.annee = ?
              AND e.mois BETWEEN 1 AND ?
              AND e.statut = 'A_VENIR'
              AND a.actif = 1
              AND e.montant > 0;
            """,
            (int(annee), int(mois_max)),
        )
        rows = cur.fetchall()
        if not rows:
            return a_venir

        ids_ech = [int(r["id_echeance"]) for r in rows]
        ph = ",".join("?" for _ in ids_ech)
        cur.execute(
            f"""
            SELECT id_echeance, TRIM(id_compte) AS id_compte, debit, credit
            FROM abonnements_echeances_lignes
            WHERE id_echeance IN ({ph});
            """,
            ids_ech,
        )
        lignes_multi: dict[int, list[tuple[str, Decimal, Decimal]]] = {}
        for rl in cur.fetchall():
            lignes_multi.setdefault(int(rl["id_echeance"]), []).append(
                (
                    str(rl["id_compte"]),
                    arrondir_decimal(rl["debit"]),
                    arrondir_decimal(rl["credit"]),
                )
            )

        def _accumuler(cpt: str, deb: Decimal, cred: Decimal):
            if not cpt:
                return
            if cpt.startswith("6"):
                val = arrondir_decimal(deb - cred)
            elif cpt.startswith("7"):
                val = arrondir_decimal(cred - deb)
            else:
                return
            if val != ZERO_DECIMAL:
                a_venir[cpt] = arrondir_decimal(a_venir.get(cpt, ZERO_DECIMAL) + val)

        for r in rows:
            id_e = int(r["id_echeance"])
            if id_e in lignes_multi:
                for cpt_l, deb_l, cred_l in lignes_multi[id_e]:
                    _accumuler(cpt_l, deb_l, cred_l)
            else:
                mnt = arrondir_decimal(r["montant"])
                _accumuler(str(r["compte_debit"]), mnt, ZERO_DECIMAL)
                _accumuler(str(r["compte_credit"]), ZERO_DECIMAL, mnt)
    finally:
        conn.close()
    return a_venir


def calculer_budgets_surveilles_mois(
    annee: int | None = None,
    mois: int | None = None,
    config_budgets: list[dict] | None = None,
    chemin_xml: str | None = None,
) -> list[dict]:
    """Calcule Prévu / Réalisé / Reste en cumul du 01/01 jusqu'à la fin du mois cible."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    if mois is None:
        aujourd_hui = session.obtenir_date_du_jour()
        mois_cible = (
            aujourd_hui.month
            if aujourd_hui.year == ex_cible
            else (1 if aujourd_hui.year < ex_cible else 12)
        )
    else:
        mois_cible = int(mois)

    if config_budgets is None:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
        postes = cfg["budgets"]
    else:
        postes = config_budgets

    postes_actifs = [
        (idx_xml, p) for idx_xml, p in enumerate(postes) if p.get("actif", True)
    ]
    if not postes_actifs:
        return []

    dernier_jour = calendar.monthrange(ex_cible, mois_cible)[1]
    d_deb = f"01/01/{ex_cible}"
    d_fin = f"{dernier_jour:02d}/{mois_cible:02d}/{ex_cible}"

    suivi = calculer_suivi_budget(
        annee=ex_cible, date_debut=d_deb, date_fin=d_fin, prorata_jours=False
    )
    libelles = _charger_libelles_plan(ex_cible)

    # Agrégation Prévu & Réalisé par compte imputable (5 chiffres)
    prevu_par_cpt: dict[str, Decimal] = {}
    realise_par_cpt: dict[str, Decimal] = {}
    for ligne in suivi.get("lignes", []):
        if ligne.get("type") != "rubrique":
            continue
        for det in ligne.get("details_comptes", []):
            cid = str(det["id_compte"]).strip()
            prevu_par_cpt[cid] = arrondir_decimal(
                prevu_par_cpt.get(cid, ZERO_DECIMAL) + vers_decimal(det["prevu"])
            )
            realise_par_cpt[cid] = arrondir_decimal(
                realise_par_cpt.get(cid, ZERO_DECIMAL) + vers_decimal(det["realise"])
            )

    a_venir_par_cpt = _charger_echeances_a_venir_par_compte(ex_cible, mois_cible)
    tous_cpts = sorted(
        set(prevu_par_cpt.keys())
        | set(realise_par_cpt.keys())
        | set(a_venir_par_cpt.keys())
    )
    resultats: list[dict] = []
    for idx_xml, poste in postes_actifs:
        code_aff = str(poste["compte"]).strip()
        codes = poste.get("codes") or [
            c.strip() for c in code_aff.split(",") if c.strip()
        ]
        seuil = arrondir_decimal(vers_decimal(poste.get("seuil_alerte_pct", 85)))
        exclus_raw = poste.get("exclure") or []
        if isinstance(exclus_raw, str):
            exclus = [c.strip() for c in exclus_raw.split(",") if c.strip()]
        else:
            exclus = [str(c).strip() for c in exclus_raw if str(c).strip()]

        cpts_matches_set: set[str] = set()
        for code in codes:
            if len(code) == 5:
                if (
                    code in prevu_par_cpt
                    or code in realise_par_cpt
                    or code in a_venir_par_cpt
                ):
                    cpts_matches_set.add(code)
            else:
                for c in tous_cpts:
                    if c.startswith(code):
                        cpts_matches_set.add(c)
        if exclus:
            cpts_matches_set = {
                c
                for c in cpts_matches_set
                if not any(
                    (c == ex if len(ex) == 5 else c.startswith(ex)) for ex in exclus
                )
            }
        cpts_matches = sorted(cpts_matches_set)

        prevu = ZERO_DECIMAL
        realise = ZERO_DECIMAL
        a_venir = ZERO_DECIMAL
        for c in cpts_matches:
            prevu = arrondir_decimal(prevu + prevu_par_cpt.get(c, ZERO_DECIMAL))
            realise = arrondir_decimal(realise + realise_par_cpt.get(c, ZERO_DECIMAL))
            a_venir = arrondir_decimal(a_venir + a_venir_par_cpt.get(c, ZERO_DECIMAL))

        engage = arrondir_decimal(realise + a_venir)
        reste = arrondir_decimal(prevu - engage)
        if prevu > ZERO_DECIMAL:
            pct = arrondir_decimal((engage / prevu) * Decimal("100"))
        elif engage > ZERO_DECIMAL:
            pct = Decimal("100.00")
        else:
            pct = ZERO_DECIMAL

        if reste < ZERO_DECIMAL:
            statut = "DEPASSE"
        elif prevu > ZERO_DECIMAL and pct >= seuil:
            statut = "ALERTE"
        else:
            statut = "OK"

        lib_xml = str(poste.get("libelle") or "").strip()
        lib_final = (
            lib_xml
            if lib_xml
            else (
                libelles.get(codes[0], f"Compte {code_aff}")
                if len(codes) == 1
                else f"Comptes {code_aff}"
            )
        )
        code_col = codes[0] if len(codes) == 1 else f"{codes[0][:4]}+"
        resultats.append(
            {
                "index_xml": idx_xml,
                "compte": code_col,
                "comptes_expr": code_aff,
                "codes": list(codes),
                "exclure": list(exclus),
                "libelle": lib_final,
                "prevu": prevu,
                "realise": realise,
                "a_venir": a_venir,
                "reste": reste,
                "pct": pct,
                "seuil_alerte_pct": seuil,
                "statut": statut,
            }
        )
    return resultats


# ======================================================================
# ÉDITION XML DES AGRÉGATS BUDGÉTAIRES (config/tableau_bord.xml)
# ======================================================================


def sauvegarder_budgets_tableau_bord_xml(
    postes: list[dict],
    chemin_xml: str | None = None,
    seuil_defaut: Decimal | None = None,
) -> tuple[bool, str]:
    """Met à jour la section <budgets_surveilles> de config/tableau_bord.xml en préservant commentaires et <controles>."""
    chemin = _chemin_xml_tdb(chemin_xml)
    if not os.path.exists(chemin):
        return False, f"Fichier XML introuvable : {chemin}"

    try:
        cfg_actuelle = charger_config_tableau_bord_xml(chemin)
    except Exception as exc:
        return False, f"Impossible de lire le XML existant : {exc}"

    seuil_global = (
        arrondir_decimal(vers_decimal(seuil_defaut))
        if seuil_defaut is not None
        else cfg_actuelle["seuil_alerte_defaut"]
    )
    seuil_global_str = (
        str(int(seuil_global))
        if seuil_global == int(seuil_global)
        else f"{seuil_global:.2f}"
    )

    lignes_postes: list[str] = []
    for p in postes:
        codes_raw = p.get("codes") or [
            c.strip() for c in str(p.get("compte", "")).split(",") if c.strip()
        ]
        codes = sorted({str(c).strip() for c in codes_raw if str(c).strip()})
        if not codes or any(not c.isdigit() or len(c) > 5 for c in codes):
            return False, f"Liste de comptes inclus invalide : {codes_raw}"

        exclus_raw = p.get("exclure") or []
        if isinstance(exclus_raw, str):
            exclus = sorted({c.strip() for c in exclus_raw.split(",") if c.strip()})
        else:
            exclus = sorted({str(c).strip() for c in exclus_raw if str(c).strip()})
        if any(not c.isdigit() or len(c) > 5 for c in exclus):
            return False, f"Liste de comptes exclus invalide : {exclus_raw}"

        attrs = [f"compte={quoteattr(','.join(codes))}"]
        if exclus:
            attrs.append(f"exclure={quoteattr(','.join(exclus))}")
        lib = str(p.get("libelle") or "").replace("\n", " ").replace("\r", "").strip()
        if lib:
            attrs.append(f"libelle={quoteattr(lib)}")
        if p.get("seuil_alerte_pct") is not None:
            sp = arrondir_decimal(vers_decimal(p["seuil_alerte_pct"]))
            if sp != seuil_global:
                sp_str = str(int(sp)) if sp == int(sp) else f"{sp:.2f}"
                attrs.append(f"seuil_alerte_pct={quoteattr(sp_str)}")
        actif_val = "1" if p.get("actif", True) else "0"
        attrs.append(f'actif="{actif_val}"')
        lignes_postes.append(f"        <poste {' '.join(attrs)} />")

    if lignes_postes:
        nouveau_bloc = (
            f'    <budgets_surveilles seuil_alerte_pct="{seuil_global_str}">\n'
            + "\n".join(lignes_postes)
            + "\n    </budgets_surveilles>"
        )
    else:
        nouveau_bloc = f'    <budgets_surveilles seuil_alerte_pct="{seuil_global_str}" />'

    with open(chemin, "r", encoding="utf-8") as f:
        contenu = f.read()

    idx_racine = contenu.find("<tableau_bord")
    if idx_racine == -1:
        return False, "Balise racine <tableau_bord> introuvable dans le fichier XML."

    entete_xml = contenu[:idx_racine]
    corps_xml = contenu[idx_racine:]

    motif = re.compile(
        r"[ \t]*<budgets_surveilles\b[^>]*>.*?</budgets_surveilles>|[ \t]*<budgets_surveilles\b[^/>]*/>",
        re.DOTALL,
    )
    if motif.search(corps_xml):
        nouveau_corps = motif.sub(lambda _: nouveau_bloc, corps_xml, count=1)
    else:
        nouveau_corps = corps_xml.replace(
            "<tableau_bord>", f"<tableau_bord>\n{nouveau_bloc}", 1
        )
    nouveau_contenu = entete_xml + nouveau_corps

    try:
        ET.fromstring(nouveau_contenu)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(nouveau_contenu)
        # Contrôle final de rechargement
        charger_config_tableau_bord_xml(chemin)
        return True, "Configuration XML des budgets mise à jour."
    except Exception as exc:
        return False, f"Erreur lors de l'écriture XML : {exc}"


def ajouter_ou_maj_poste_budget_xml(
    libelle: str,
    codes_inclus: list[str],
    codes_exclus: list[str] | None = None,
    index_existant: int | None = None,
    seuil_alerte_pct: Decimal | str | None = None,
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Ajoute ou modifie un agrégat budgétaire dans config/tableau_bord.xml."""
    inclus = sorted({str(c).strip() for c in (codes_inclus or []) if str(c).strip()})
    exclus = sorted({str(c).strip() for c in (codes_exclus or []) if str(c).strip()})
    if not inclus:
        return False, "Sélectionnez au moins un compte ou une racine à inclure (+)."

    lib_clean = str(libelle or "").replace("\n", " ").replace("\r", "").strip()
    if not lib_clean:
        return False, "L'intitulé de l'agrégat est obligatoire."

    try:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"

    seuil_val = cfg["seuil_alerte_defaut"]
    if seuil_alerte_pct is not None and str(seuil_alerte_pct).strip():
        try:
            seuil_val = arrondir_decimal(vers_decimal(str(seuil_alerte_pct).replace(",", ".")))
            if seuil_val <= ZERO_DECIMAL or seuil_val > Decimal("200"):
                return False, "Le seuil d'alerte doit être compris entre 1 et 200 %."
        except Exception:
            return False, "Seuil d'alerte invalide."

    postes = list(cfg["budgets"])
    nouveau_poste = {
        "compte": ",".join(inclus),
        "codes": inclus,
        "exclure": exclus,
        "libelle": lib_clean,
        "seuil_alerte_pct": seuil_val,
        "actif": True,
    }
    if index_existant is not None and 0 <= index_existant < len(postes):
        postes[index_existant] = nouveau_poste
        action_msg = f"Agrégat '{lib_clean}' mis à jour."
    else:
        postes.append(nouveau_poste)
        action_msg = f"Agrégat '{lib_clean}' ajouté."

    ok, msg = sauvegarder_budgets_tableau_bord_xml(postes, chemin_xml=chemin_xml)
    return (True, action_msg) if ok else (False, msg)


def supprimer_poste_budget_xml(
    index_poste: int, chemin_xml: str | None = None
) -> tuple[bool, str]:
    """Supprime un agrégat budgétaire de config/tableau_bord.xml par son index."""
    try:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"

    postes = list(cfg["budgets"])
    if index_poste < 0 or index_poste >= len(postes):
        return False, "Agrégat introuvable dans le fichier XML."

    supprime = postes.pop(index_poste)
    ok, msg = sauvegarder_budgets_tableau_bord_xml(postes, chemin_xml=chemin_xml)
    if not ok:
        return False, msg
    nom = supprime.get("libelle") or supprime.get("compte")
    return True, f"Agrégat '{nom}' supprimé."


# ======================================================================
# SUIVI D'ÉVOLUTION DES SOLDES DE COMPTES (config/tableau_bord.xml)
# ======================================================================


def calculer_soldes_suivis(
    annee: int | None = None,
    config_soldes: list[dict] | None = None,
    chemin_xml: str | None = None,
) -> list[dict]:
    """Calcule Solde d'ouverture ([AN]), Solde actuel et Variation (€ et %) pour <soldes_suivis>."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    if config_soldes is None:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
        postes = cfg["soldes_suivis"]
    else:
        postes = config_soldes

    postes_actifs = [
        (idx_xml, p) for idx_xml, p in enumerate(postes) if p.get("actif", True)
    ]
    if not postes_actifs:
        return []

    conn = get_connection()
    try:
        rows_plan = conn.execute(
            "SELECT id_compte, libelle, sens_naturel, est_racine FROM plan_de_comptes WHERE annee = ?;",
            (ex_cible,),
        ).fetchall()
        rows_mvt = conn.execute(
            """
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(o.type_op, 'COURANTE') AS type_op,
                   COALESCE(SUM(m.debit), 0.0) AS deb,
                   COALESCE(SUM(m.credit), 0.0) AS cred
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND COALESCE(o.type_op, 'COURANTE') != 'CLOTURE'
            GROUP BY TRIM(m.id_compte), COALESCE(o.type_op, 'COURANTE');
            """,
            (ex_cible,),
        ).fetchall()
    finally:
        conn.close()

    libelles: dict[str, str] = {}
    sens_map: dict[str, str] = {}
    tous_cpts_imputables: set[str] = set()
    for r in rows_plan:
        cid = str(r["id_compte"]).strip()
        libelles[cid] = str(r["libelle"] or "").replace("\n", " ").strip()
        sens_map[cid] = str(r["sens_naturel"] or "D").strip().upper()
        if int(r["est_racine"] or 0) == 0:
            tous_cpts_imputables.add(cid)

    ouv_par_cpt: dict[str, Decimal] = {}
    act_par_cpt: dict[str, Decimal] = {}
    for r in rows_mvt:
        cid = str(r["id_compte"]).strip()
        tous_cpts_imputables.add(cid)
        sens = sens_map.get(cid, "D")
        deb = vers_decimal(r["deb"])
        cred = vers_decimal(r["cred"])
        val = arrondir_decimal(cred - deb) if sens == "C" else arrondir_decimal(deb - cred)
        act_par_cpt[cid] = arrondir_decimal(act_par_cpt.get(cid, ZERO_DECIMAL) + val)
        if r["type_op"] == "OUVERTURE":
            ouv_par_cpt[cid] = arrondir_decimal(ouv_par_cpt.get(cid, ZERO_DECIMAL) + val)

    tous_cpts_tries = sorted(tous_cpts_imputables)
    resultats: list[dict] = []
    for idx_xml, poste in postes_actifs:
        code_aff = str(poste["compte"]).strip()
        codes = poste.get("codes") or [
            c.strip() for c in code_aff.split(",") if c.strip()
        ]
        exclus_raw = poste.get("exclure") or []
        if isinstance(exclus_raw, str):
            exclus = [c.strip() for c in exclus_raw.split(",") if c.strip()]
        else:
            exclus = [str(c).strip() for c in exclus_raw if str(c).strip()]

        cpts_matches_set: set[str] = set()
        for code in codes:
            if len(code) == 5:
                cpts_matches_set.add(code)
            else:
                for c in tous_cpts_tries:
                    if c.startswith(code):
                        cpts_matches_set.add(c)
        if exclus:
            cpts_matches_set = {
                c
                for c in cpts_matches_set
                if not any(
                    (c == ex if len(ex) == 5 else c.startswith(ex)) for ex in exclus
                )
            }

        solde_ouv = ZERO_DECIMAL
        solde_act = ZERO_DECIMAL
        for c in sorted(cpts_matches_set):
            solde_ouv = arrondir_decimal(solde_ouv + ouv_par_cpt.get(c, ZERO_DECIMAL))
            solde_act = arrondir_decimal(solde_act + act_par_cpt.get(c, ZERO_DECIMAL))

        variation = arrondir_decimal(solde_act - solde_ouv)
        if solde_ouv != ZERO_DECIMAL:
            variation_pct: Decimal | None = arrondir_decimal(
                (variation / abs(solde_ouv)) * Decimal("100")
            )
        else:
            variation_pct = None

        lib_xml = str(poste.get("libelle") or "").strip()
        lib_final = (
            lib_xml
            if lib_xml
            else (
                libelles.get(codes[0], f"Compte {code_aff}")
                if len(codes) == 1
                else f"Comptes {code_aff}"
            )
        )
        resultats.append(
            {
                "index_xml": idx_xml,
                "compte": codes[0] if len(codes) == 1 else f"{codes[0][:4]}+",
                "comptes_expr": code_aff,
                "codes": list(codes),
                "exclure": list(exclus),
                "libelle": lib_final,
                "solde_ouverture": solde_ouv,
                "solde_actuel": solde_act,
                "variation": variation,
                "variation_pct": variation_pct,
            }
        )
    return resultats


def sauvegarder_soldes_suivis_xml(
    postes: list[dict], chemin_xml: str | None = None
) -> tuple[bool, str]:
    """Met à jour la section <soldes_suivis> de config/tableau_bord.xml sans toucher aux autres sections."""
    chemin = _chemin_xml_tdb(chemin_xml)
    if not os.path.exists(chemin):
        return False, f"Fichier XML introuvable : {chemin}"

    lignes_postes: list[str] = []
    for p in postes:
        codes_raw = p.get("codes") or [
            c.strip() for c in str(p.get("compte", "")).split(",") if c.strip()
        ]
        codes = sorted({str(c).strip() for c in codes_raw if str(c).strip()})
        if not codes or any(not c.isdigit() or len(c) > 5 for c in codes):
            return False, f"Liste de comptes inclus invalide : {codes_raw}"

        exclus_raw = p.get("exclure") or []
        if isinstance(exclus_raw, str):
            exclus = sorted({c.strip() for c in exclus_raw.split(",") if c.strip()})
        else:
            exclus = sorted({str(c).strip() for c in exclus_raw if str(c).strip()})
        if any(not c.isdigit() or len(c) > 5 for c in exclus):
            return False, f"Liste de comptes exclus invalide : {exclus_raw}"

        attrs = [f"compte={quoteattr(','.join(codes))}"]
        if exclus:
            attrs.append(f"exclure={quoteattr(','.join(exclus))}")
        lib = str(p.get("libelle") or "").replace("\n", " ").replace("\r", "").strip()
        if lib:
            attrs.append(f"libelle={quoteattr(lib)}")
        actif_val = "1" if p.get("actif", True) else "0"
        attrs.append(f'actif="{actif_val}"')
        lignes_postes.append(f"        <poste {' '.join(attrs)} />")

    if lignes_postes:
        nouveau_bloc = (
            "    <soldes_suivis>\n" + "\n".join(lignes_postes) + "\n    </soldes_suivis>"
        )
    else:
        nouveau_bloc = "    <soldes_suivis />"

    with open(chemin, "r", encoding="utf-8") as f:
        contenu = f.read()

    idx_racine = contenu.find("<tableau_bord")
    if idx_racine == -1:
        return False, "Balise racine <tableau_bord> introuvable dans le fichier XML."

    entete_xml = contenu[:idx_racine]
    corps_xml = contenu[idx_racine:]

    motif = re.compile(
        r"[ \t]*<soldes_suivis\b[^>]*>.*?</soldes_suivis>|[ \t]*<soldes_suivis\b[^/>]*/>",
        re.DOTALL,
    )
    if motif.search(corps_xml):
        nouveau_corps = motif.sub(lambda _: nouveau_bloc, corps_xml, count=1)
    elif "<controles" in corps_xml:
        nouveau_corps = corps_xml.replace(
            "    <controles", f"{nouveau_bloc}\n\n    <controles", 1
        )
    else:
        nouveau_corps = corps_xml.replace(
            "</tableau_bord>", f"{nouveau_bloc}\n</tableau_bord>", 1
        )
    nouveau_contenu = entete_xml + nouveau_corps

    try:
        ET.fromstring(nouveau_contenu)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(nouveau_contenu)
        charger_config_tableau_bord_xml(chemin)
        return True, "Configuration XML des soldes suivis mise à jour."
    except Exception as exc:
        return False, f"Erreur lors de l'écriture XML : {exc}"


def ajouter_ou_maj_solde_suivi_xml(
    libelle: str,
    codes_inclus: list[str],
    codes_exclus: list[str] | None = None,
    index_existant: int | None = None,
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Ajoute ou modifie une ligne dans <soldes_suivis> de config/tableau_bord.xml."""
    inclus = sorted({str(c).strip() for c in (codes_inclus or []) if str(c).strip()})
    exclus = sorted({str(c).strip() for c in (codes_exclus or []) if str(c).strip()})
    if not inclus:
        return False, "Sélectionnez au moins un compte ou une racine à inclure (+)."

    lib_clean = str(libelle or "").replace("\n", " ").replace("\r", "").strip()
    if not lib_clean:
        return False, "L'intitulé du suivi est obligatoire."

    try:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"

    postes = list(cfg["soldes_suivis"])
    nouveau = {
        "compte": ",".join(inclus),
        "codes": inclus,
        "exclure": exclus,
        "libelle": lib_clean,
        "actif": True,
    }
    if index_existant is not None and 0 <= index_existant < len(postes):
        postes[index_existant] = nouveau
        action_msg = f"Suivi '{lib_clean}' mis à jour."
    else:
        postes.append(nouveau)
        action_msg = f"Suivi '{lib_clean}' ajouté."

    ok, msg = sauvegarder_soldes_suivis_xml(postes, chemin_xml=chemin_xml)
    return (True, action_msg) if ok else (False, msg)


def supprimer_solde_suivi_xml(
    index_poste: int, chemin_xml: str | None = None
) -> tuple[bool, str]:
    """Supprime une ligne de <soldes_suivis> dans config/tableau_bord.xml."""
    try:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"

    postes = list(cfg["soldes_suivis"])
    if index_poste < 0 or index_poste >= len(postes):
        return False, "Ligne introuvable dans le fichier XML."

    supprime = postes.pop(index_poste)
    ok, msg = sauvegarder_soldes_suivis_xml(postes, chemin_xml=chemin_xml)
    if not ok:
        return False, msg
    nom = supprime.get("libelle") or supprime.get("compte")
    return True, f"Suivi '{nom}' supprimé."


# ======================================================================
# NOTES & COMMENTAIRES LIBRES DU TABLEAU DE BORD
# ======================================================================

NIVEAUX_NOTES: tuple[str, ...] = ("NORMAL", "ALERTE", "CRITIQUE")


def _normaliser_niveau_note(niveau: str | None) -> str:
    niv = str(niveau or "NORMAL").strip().upper()
    return niv if niv in NIVEAUX_NOTES else "NORMAL"


def lister_notes_tableau_bord() -> list[dict]:
    """Retourne les notes libres du tableau de bord (les plus récentes en premier)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id_note, date_maj, auteur, contenu, COALESCE(niveau, 'NORMAL') AS niveau
            FROM tableau_bord_notes
            ORDER BY id_note DESC;
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def ajouter_note_tableau_bord(
    contenu: str, niveau: str = "NORMAL"
) -> tuple[bool, str, int | None]:
    """Ajoute une nouvelle note libre (NORMAL / ALERTE / CRITIQUE) sur le tableau de bord."""
    texte = str(contenu or "").replace("\n", " ").replace("\r", "").strip()
    if not texte:
        return False, "Le contenu de la note ne peut pas être vide.", None

    niv = _normaliser_niveau_note(niveau)
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    auteur = session.obtenir_utilisateur_actif()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO tableau_bord_notes (date_maj, auteur, contenu, niveau)
            VALUES (?, ?, ?, ?);
            """,
            (now_str, auteur, texte, niv),
        )
        new_id = cur.lastrowid
        conn.commit()
        return True, "Note ajoutée.", new_id
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'ajout de la note : {exc}", None
    finally:
        conn.close()


def modifier_note_tableau_bord(
    id_note: int, contenu: str, niveau: str | None = None
) -> tuple[bool, str]:
    """Modifie le contenu (et éventuellement le niveau) d'une note existante."""
    texte = str(contenu or "").replace("\n", " ").replace("\r", "").strip()
    if not texte:
        return False, "Le contenu de la note ne peut pas être vide."

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    auteur = session.obtenir_utilisateur_actif()
    conn = get_connection()
    cur = conn.cursor()
    try:
        if niveau is not None:
            niv = _normaliser_niveau_note(niveau)
            cur.execute(
                """
                UPDATE tableau_bord_notes
                SET date_maj = ?, auteur = ?, contenu = ?, niveau = ?
                WHERE id_note = ?;
                """,
                (now_str, auteur, texte, niv, int(id_note)),
            )
        else:
            cur.execute(
                """
                UPDATE tableau_bord_notes
                SET date_maj = ?, auteur = ?, contenu = ?
                WHERE id_note = ?;
                """,
                (now_str, auteur, texte, int(id_note)),
            )
        if cur.rowcount == 0:
            conn.rollback()
            return False, "Note introuvable."
        conn.commit()
        return True, "Note mise à jour."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la modification : {exc}"
    finally:
        conn.close()


def basculer_niveau_note_tableau_bord(id_note: int) -> tuple[bool, str, str]:
    """Fait cycler le niveau de couleur d'une note : NORMAL -> ALERTE -> CRITIQUE -> NORMAL."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        row = cur.execute(
            "SELECT COALESCE(niveau, 'NORMAL') AS niveau FROM tableau_bord_notes WHERE id_note = ?;",
            (int(id_note),),
        ).fetchone()
        if not row:
            return False, "Note introuvable.", "NORMAL"
        actuel = _normaliser_niveau_note(row["niveau"])
        suivant = NIVEAUX_NOTES[(NIVEAUX_NOTES.index(actuel) + 1) % len(NIVEAUX_NOTES)]
        cur.execute(
            "UPDATE tableau_bord_notes SET niveau = ? WHERE id_note = ?;",
            (suivant, int(id_note)),
        )
        conn.commit()
        noms = {"NORMAL": "Normal", "ALERTE": "À surveiller (Jaune)", "CRITIQUE": "Critique (Rouge)"}
        return True, f"Niveau note : {noms[suivant]}.", suivant
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur : {exc}", "NORMAL"
    finally:
        conn.close()


def supprimer_note_tableau_bord(id_note: int) -> tuple[bool, str]:
    """Supprime une note libre du tableau de bord."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "DELETE FROM tableau_bord_notes WHERE id_note = ?;", (int(id_note),)
        )
        if cur.rowcount == 0:
            conn.rollback()
            return False, "Note introuvable."
        conn.commit()
        return True, "Note supprimée."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la suppression : {exc}"
    finally:
        conn.close()


def calculer_tableau_bord_complet(
    annee: int | None = None,
    date_ref: date | None = None,
    chemin_xml: str | None = None,
    horizon_budget: str = "MOIS",
) -> dict:
    """Agrège en un seul appel toutes les données nécessaires à l'écran Tableau de bord.

    `horizon_budget` contrôle la fenêtre du bloc 'Budgets restants' :
      - 'MOIS'      : cumul du 01/01 à la fin du mois courant (défaut)
      - 'TRIMESTRE' : cumul du 01/01 à la fin du trimestre en cours (3, 6, 9 ou 12)
      - 'ANNUEL'    : cumul sur l'exercice complet (31/12)
    """
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    dt_ref = date_ref if date_ref is not None else session.obtenir_date_du_jour()
    mois_cible = (
        dt_ref.month
        if dt_ref.year == ex_cible
        else (1 if dt_ref.year < ex_cible else 12)
    )
    horizon = (horizon_budget or "MOIS").strip().upper()
    if horizon == "TRIMESTRE":
        mois_fin_budget = ((mois_cible - 1) // 3 + 1) * 3
    elif horizon == "ANNUEL":
        mois_fin_budget = 12
    else:
        horizon = "MOIS"
        mois_fin_budget = mois_cible
    fin_budget_str = date(
        ex_cible, mois_fin_budget, calendar.monthrange(ex_cible, mois_fin_budget)[1]
    ).strftime("%d/%m/%Y")

    erreur_xml = ""
    cfg_exclure_dettes: list[str] = []
    cfg_budgets: list[dict] = []
    cfg_soldes: list[dict] = []
    cfg_controles: list[dict] | None = None
    try:
        cfg = charger_config_tableau_bord_xml(chemin_xml)
        cfg_exclure_dettes = cfg["exclure_dettes_tiers"]
        cfg_budgets = cfg["budgets"]
        cfg_soldes = cfg["soldes_suivis"]
        cfg_controles = cfg["controles"]
    except Exception as exc:
        erreur_xml = str(exc)

    banques = calculer_soldes_comptes_bancaires(annee=ex_cible)
    tresorerie_pire = calculer_tresorerie_du_pire(
        annee=ex_cible, date_ref=dt_ref, exclure_comptes=cfg_exclure_dettes
    )
    budgets = (
        calculer_budgets_surveilles_mois(
            annee=ex_cible, mois=mois_fin_budget, config_budgets=cfg_budgets
        )
        if not erreur_xml
        else []
    )
    soldes_suivis = (
        calculer_soldes_suivis(annee=ex_cible, config_soldes=cfg_soldes)
        if not erreur_xml
        else []
    )
    notes = lister_notes_tableau_bord()
    toutes_anomalies = executer_controles_comptables(
        annee=ex_cible,
        date_ref=dt_ref,
        config_controles=cfg_controles,
        inclure_acquittees=True,
    )
    anomalies = [a for a in toutes_anomalies if not a.get("est_acquittee")]
    anomalies_acquittees = [a for a in toutes_anomalies if a.get("est_acquittee")]

    return {
        "annee": ex_cible,
        "mois": mois_cible,
        "nom_mois": NOMS_MOIS_FR[mois_cible],
        "horizon_budget": horizon,
        "mois_fin_budget": mois_fin_budget,
        "fin_budget": fin_budget_str,
        "date_ref": dt_ref.strftime("%d/%m/%Y"),
        "erreur_xml": erreur_xml,
        "banques": banques,
        "tresorerie_pire": tresorerie_pire,
        "budgets": budgets,
        "soldes_suivis": soldes_suivis,
        "notes": notes,
        "anomalies": anomalies,
        "anomalies_acquittees": anomalies_acquittees,
    }
