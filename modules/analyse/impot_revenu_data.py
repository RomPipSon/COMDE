"""Logique métier et persistance SQLite du suivi de l'impôt sur le revenu (Menu 3.6 - IMP).

Ce module consolide sur un exercice :
  1. Les revenus imposables et le PAS issus des bulletins de paie (`paie_suivi_fiscal`),
     par agent (foyer multi-déclarants) avec contrôle vs cumul annuel imprimé sur PDF.
  2. Les pensions alimentaires versées (`6511x` uniquement — `6512x` strictement exclus),
     avec plafonnement légal configurable par enfant dans `config/impot_revenu.xml`.
  3. Les autres charges déductibles du revenu et les réductions / crédits d'impôt
     (dons 66 % / 75 %, emploi à domicile 50 %, syndicats 66 %...) rattachés à une
     écriture comptable du Journal (`ir_deductions`).
  4. Le calcul estimatif de l'impôt progressif par tranches (quotient familial) et du
     solde estimé à payer ou à recevoir par rapport au PAS déjà prélevé (`63510`).
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from typing import Any

import core.bdd as bdd
import core.session as session
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    sommer_montants_decimal,
)

RACINE_PROJET = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
CONFIG_IR_PATH = os.path.join(RACINE_PROJET, "config", "impot_revenu.xml")


def charger_config_ir_xml(chemin_xml: str | None = None) -> dict[str, Any]:
    """Charge `config/impot_revenu.xml` (paramètres foyer, barème par tranches, présets)."""
    path = chemin_xml or CONFIG_IR_PATH
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Fichier fiscal XML introuvable : {path}")

    tree = ET.parse(path)
    root = tree.getroot()

    p = root.find("parametres")
    parametres = {
        "annee_bareme": int(p.get("annee_bareme", "2027")) if p is not None else 2027,
        "revenus_annee": int(p.get("revenus_annee", "2026")) if p is not None else 2026,
        "date_maj": (p.get("date_maj", "") if p is not None else "").strip(),
        "nb_parts": arrondir_decimal(p.get("nb_parts", "2.0") if p is not None else "2.0"),
        "abattement_10pct": (
            (p.get("abattement_10pct", "1").strip() in ("1", "true", "True"))
            if p is not None
            else True
        ),
        "abattement_min": arrondir_decimal(
            p.get("abattement_min", "504") if p is not None else "504"
        ),
        "abattement_max": arrondir_decimal(
            p.get("abattement_max", "14426") if p is not None else "14426"
        ),
        "frais_reels": arrondir_decimal(
            p.get("frais_reels", "0") if p is not None else "0"
        ),
        "prefixe_pensions": (
            p.get("prefixe_pensions", "6511").strip() if p is not None else "6511"
        ),
        "plafond_pension_enfant": arrondir_decimal(
            p.get("plafond_pension_enfant", "6855") if p is not None else "6855"
        ),
        "compte_pas": (
            p.get("compte_pas", "63510").strip() if p is not None else "63510"
        ),
    }

    tranches: list[dict[str, Any]] = []
    bareme_el = root.find("bareme")
    if bareme_el is not None:
        for tr in bareme_el.findall("tranche"):
            t_min = arrondir_decimal(tr.get("min", "0") or "0")
            t_max_raw = (tr.get("max") or "").strip()
            t_max = arrondir_decimal(t_max_raw) if t_max_raw else None
            taux = arrondir_decimal(tr.get("taux", "0") or "0")
            tranches.append({"min": t_min, "max": t_max, "taux": taux})
    tranches.sort(key=lambda x: x["min"])

    types_avantages: list[dict[str, Any]] = []
    av_el = root.find("types_avantages")
    if av_el is not None:
        for av in av_el.findall("avantage"):
            types_avantages.append(
                {
                    "id": (av.get("id") or "").strip(),
                    "type": (av.get("type") or "REDUCTION_IMPOT").strip().upper(),
                    "taux": arrondir_decimal(av.get("taux", "66") or "66"),
                    "libelle": (av.get("libelle") or "").strip(),
                }
            )

    return {
        "parametres": parametres,
        "bareme": tranches,
        "types_avantages": types_avantages,
    }


def sauvegarder_parametres_ir_xml(
    maj_params: dict[str, Any], chemin_xml: str | None = None
) -> tuple[bool, str]:
    """Met à jour les paramètres fiscaux dans `config/impot_revenu.xml`."""
    path = chemin_xml or CONFIG_IR_PATH
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        p = root.find("parametres")
        if p is None:
            p = ET.SubElement(root, "parametres")

        for cle, val in maj_params.items():
            if isinstance(val, bool):
                p.set(cle, "1" if val else "0")
            elif isinstance(val, Decimal):
                p.set(cle, f"{val:.2f}".rstrip("0").rstrip(".") or "0")
            else:
                p.set(cle, str(val))

        p.set("date_maj", date.today().strftime("%d/%m/%Y"))
        tree.write(path, encoding="utf-8", xml_declaration=True)
        return True, "Paramètres fiscaux enregistrés dans config/impot_revenu.xml."
    except Exception as exc:
        return False, f"Erreur lors de la sauvegarde XML : {exc}"


def alerte_bareme_obsolete(annee_exercice: int, cfg: dict[str, Any]) -> str | None:
    """Retourne un message de rappel si le barème XML n'est pas à jour pour l'exercice actif."""
    params = cfg["parametres"]
    rev_an = int(params.get("revenus_annee", 0))
    an_bar = int(params.get("annee_bareme", 0))
    if rev_an < int(annee_exercice):
        return (
            f"Barème IR configuré pour les revenus {rev_an} (barème {an_bar}) — "
            f"pensez à le mettre à jour dans config/impot_revenu.xml ([P]) pour {annee_exercice} !"
        )
    return None


def calculer_impot_bareme(
    revenu_net_imposable: Decimal,
    nb_parts: Decimal,
    tranches: list[dict[str, Any]],
) -> dict[str, Any]:
    """Calcule l'impôt brut par quotient familial selon le barème progressif XML."""
    rni = max(ZERO_DECIMAL, arrondir_decimal(revenu_net_imposable))
    parts = max(Decimal("0.5"), arrondir_decimal(nb_parts))
    if rni <= ZERO_DECIMAL or not tranches:
        return {
            "impot_brut": ZERO_DECIMAL,
            "tmi_pct": ZERO_DECIMAL,
            "quotient": ZERO_DECIMAL,
            "detail_tranches": [],
        }

    quotient = rni / parts
    impot_une_part = ZERO_DECIMAL
    tmi = ZERO_DECIMAL
    detail: list[dict[str, Any]] = []

    for tr in tranches:
        b_min = tr["min"]
        b_max = tr["max"]
        taux = tr["taux"]
        if quotient <= b_min:
            continue
        plafond = quotient if b_max is None else min(quotient, b_max)
        base_tr = max(ZERO_DECIMAL, plafond - b_min)
        if base_tr > ZERO_DECIMAL:
            imp_tr = base_tr * (taux / Decimal("100"))
            impot_une_part += imp_tr
            tmi = taux
            detail.append(
                {
                    "min": b_min,
                    "max": b_max,
                    "taux": taux,
                    "base_part": arrondir_decimal(base_tr),
                    "impot_foyer": arrondir_decimal(imp_tr * parts),
                }
            )

    impot_brut = arrondir_decimal(impot_une_part * parts)
    return {
        "impot_brut": impot_brut,
        "tmi_pct": tmi,
        "quotient": arrondir_decimal(quotient),
        "detail_tranches": detail,
    }


def lister_suivi_paie_exercice(annee: int) -> list[dict[str, Any]]:
    """Retourne les lignes mensuelles de paie fiscale enregistrées pour un exercice."""
    with bdd.connexion_bdd() as conn:
        rows = conn.execute(
            """
            SELECT id_suivi, annee, mois, agent, montant_imposable_mois,
                   montant_imposable_annee, pas_preleve, taux_pas, net_a_payer,
                   id_op, source
            FROM paie_suivi_fiscal
            WHERE annee = ?
            ORDER BY agent ASC, mois ASC;
            """,
            (int(annee),),
        ).fetchall()
    return [dict(r) for r in rows]


def enregistrer_ligne_paie_fiscale(
    annee: int,
    mois: int,
    agent: str,
    montant_imposable_mois: Decimal | float | str,
    pas_preleve: Decimal | float | str = 0.0,
    montant_imposable_annee: Decimal | float | str | None = None,
    taux_pas: Decimal | float | str | None = None,
    net_a_payer: Decimal | float | str = 0.0,
    source: str = "MANUEL",
) -> tuple[bool, str]:
    """Ajoute ou met à jour manuellement un mois de revenu imposable / PAS."""
    try:
        ex = int(annee)
        m_int = int(mois)
        if not (1 <= m_int <= 12):
            return False, "Le mois doit être compris entre 1 et 12."
        ag = " ".join((agent or "").split())
        if not ag:
            return False, "Le nom de l'agent / déclarant est obligatoire."
        imp_m = arrondir_montant(montant_imposable_mois)
        pas_m = arrondir_montant(pas_preleve or 0.0)
        net_m = arrondir_montant(net_a_payer or 0.0)
        imp_an = (
            arrondir_montant(montant_imposable_annee)
            if montant_imposable_annee not in (None, "")
            else None
        )
        tp = arrondir_montant(taux_pas) if taux_pas not in (None, "") else None
        if imp_m < 0 or pas_m < 0:
            return False, "Les montants ne peuvent pas être négatifs."
    except Exception as exc:
        return False, f"Valeur invalide : {exc}"

    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        try:
            cur.execute("BEGIN IMMEDIATE;")
            cur.execute(
                """
                INSERT INTO paie_suivi_fiscal
                    (annee, mois, agent, montant_imposable_mois, montant_imposable_annee,
                     pas_preleve, taux_pas, net_a_payer, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(annee, mois, agent) DO UPDATE SET
                    montant_imposable_mois = excluded.montant_imposable_mois,
                    montant_imposable_annee = COALESCE(excluded.montant_imposable_annee, paie_suivi_fiscal.montant_imposable_annee),
                    pas_preleve = excluded.pas_preleve,
                    taux_pas = COALESCE(excluded.taux_pas, paie_suivi_fiscal.taux_pas),
                    net_a_payer = excluded.net_a_payer,
                    source = excluded.source;
                """,
                (ex, m_int, ag, imp_m, imp_an, pas_m, tp, net_m, source),
            )
            conn.commit()
            return True, f"Paie fiscale {m_int:02d}/{ex} ({ag}) enregistrée."
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur BDD : {exc}"


def supprimer_ligne_paie_fiscale(id_suivi: int) -> tuple[bool, str]:
    """Supprime une ligne du suivi fiscal des paies."""
    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        cur.execute(
            "DELETE FROM paie_suivi_fiscal WHERE id_suivi = ?;", (int(id_suivi),)
        )
        conn.commit()
    return True, "Ligne de paie fiscale supprimée."


def calculer_pensions_alimentaires_exercice(
    annee: int,
    prefixe: str = "6511",
    plafond_par_enfant: Decimal = Decimal("6855"),
) -> dict[str, Any]:
    """Calcule les pensions alimentaires versées sur `prefixe` (ex. 6511x, excluant 6512x).

    Applique le plafond légal par compte/enfant si `plafond_par_enfant > 0`.
    """
    pref = (prefixe or "6511").strip()
    plafond = max(ZERO_DECIMAL, arrondir_decimal(plafond_par_enfant))

    with bdd.connexion_bdd() as conn:
        rows = conn.execute(
            """
            SELECT m.id_compte,
                   COALESCE(p.libelle, m.id_compte) AS libelle,
                   COUNT(DISTINCT o.id_op) AS nb_versements,
                   COALESCE(SUM(m.debit - m.credit), 0.0) AS total_verse
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN plan_de_comptes p
                ON p.id_compte = m.id_compte AND p.annee = o.annee
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') = 'COURANTE'
              AND m.id_compte LIKE ?
            GROUP BY m.id_compte, p.libelle
            ORDER BY m.id_compte ASC;
            """,
            (int(annee), f"{pref}%"),
        ).fetchall()

    details: list[dict[str, Any]] = []
    tot_verse = ZERO_DECIMAL
    tot_deductible = ZERO_DECIMAL

    for r in rows:
        verse = max(ZERO_DECIMAL, arrondir_decimal(r["total_verse"]))
        if verse <= ZERO_DECIMAL:
            continue
        deduc = min(verse, plafond) if plafond > ZERO_DECIMAL else verse
        est_plafonne = plafond > ZERO_DECIMAL and verse > plafond
        details.append(
            {
                "id_compte": r["id_compte"],
                "libelle": r["libelle"],
                "nb_versements": int(r["nb_versements"]),
                "montant_verse": verse,
                "montant_deductible": deduc,
                "plafond": plafond,
                "est_plafonne": est_plafonne,
            }
        )
        tot_verse = arrondir_decimal(tot_verse + verse)
        tot_deductible = arrondir_decimal(tot_deductible + deduc)

    return {
        "prefixe": pref,
        "plafond_par_enfant": plafond,
        "details": details,
        "total_verse": tot_verse,
        "total_deductible": tot_deductible,
    }


def rechercher_ecritures_pour_ir(
    annee: int, filtre: str = "", limite: int = 80
) -> list[dict[str, Any]]:
    """Liste les écritures comptables courantes (charges / débits) rattachables à une déduction IR."""
    filtre_like = f"%{(filtre or '').strip()}%"
    with bdd.connexion_bdd() as conn:
        rows = conn.execute(
            """
            SELECT o.id_op, o.num_piece, o.date_op, o.libelle AS libelle_op,
                   m.id_compte, COALESCE(p.libelle, m.id_compte) AS libelle_compte,
                   m.debit, m.credit
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN plan_de_comptes p
                ON p.id_compte = m.id_compte AND p.annee = o.annee
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') = 'COURANTE'
              AND m.debit > 0
              AND m.id_compte NOT LIKE '512%'
              AND m.id_compte NOT LIKE '53%'
              AND m.id_compte NOT LIKE '58%'
              AND (
                  ? = '%%'
                  OR o.libelle LIKE ?
                  OR m.id_compte LIKE ?
                  OR COALESCE(p.libelle, '') LIKE ?
              )
            ORDER BY substr(o.date_op, 7, 4) || substr(o.date_op, 4, 2) || substr(o.date_op, 1, 2) DESC,
                     o.id_op DESC
            LIMIT ?;
            """,
            (
                int(annee),
                filtre_like,
                filtre_like,
                filtre_like,
                filtre_like,
                int(limite),
            ),
        ).fetchall()
    return [dict(r) for r in rows]


def lister_deductions_ir(annee: int) -> list[dict[str, Any]]:
    """Retourne les charges déductibles et réductions/crédits d'impôt enregistrés sur l'exercice."""
    with bdd.connexion_bdd() as conn:
        rows = conn.execute(
            """
            SELECT id_deduction, annee, id_op, id_compte, date_op, libelle,
                   type_avantage, montant_base, taux_pct, montant_avantage, commentaire
            FROM ir_deductions
            WHERE annee = ?
            ORDER BY type_avantage ASC, date_op ASC, id_deduction ASC;
            """,
            (int(annee),),
        ).fetchall()
    return [dict(r) for r in rows]


def ajouter_deduction_ir(
    annee: int,
    libelle: str,
    type_avantage: str,
    montant_base: Decimal | float | str,
    taux_pct: Decimal | float | str,
    id_op: int | None = None,
    id_compte: str = "",
    date_op: str = "",
    commentaire: str = "",
) -> tuple[bool, str, int | None]:
    """Enregistre une charge déductible ou réduction d'impôt (rattachée à une écriture comptable)."""
    type_u = (type_avantage or "").strip().upper()
    if type_u not in ("DEDUCTION_REVENU", "REDUCTION_IMPOT"):
        return False, "Type d'avantage invalide (DEDUCTION_REVENU ou REDUCTION_IMPOT).", None
    lib_p = " ".join((libelle or "").split())
    if not lib_p:
        return False, "Le libellé est obligatoire.", None

    try:
        base_dec = arrondir_decimal(montant_base)
        taux_dec = arrondir_decimal(taux_pct)
    except Exception:
        return False, "Montant de base ou pourcentage invalide.", None
    if base_dec <= ZERO_DECIMAL:
        return False, "Le montant de base doit être strictement positif.", None
    if not (Decimal("0") < taux_dec <= Decimal("100")):
        return False, "Le pourcentage autorisé doit être compris entre 0 et 100 %.", None

    avantage = arrondir_decimal(base_dec * (taux_dec / Decimal("100")))

    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        try:
            cur.execute("BEGIN IMMEDIATE;")
            cur.execute(
                """
                INSERT INTO ir_deductions
                    (annee, id_op, id_compte, date_op, libelle, type_avantage,
                     montant_base, taux_pct, montant_avantage, commentaire)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    int(annee),
                    int(id_op) if id_op is not None else None,
                    (id_compte or "").strip(),
                    (date_op or "").strip(),
                    lib_p,
                    type_u,
                    arrondir_montant(base_dec),
                    arrondir_montant(taux_dec),
                    arrondir_montant(avantage),
                    (commentaire or "").strip(),
                ),
            )
            new_id = int(cur.lastrowid)
            conn.commit()
            return (
                True,
                f"Avantage fiscal ajouté ({base_dec:.2f} € × {taux_dec:.0f}% = {avantage:.2f} €).",
                new_id,
            )
        except Exception as exc:
            conn.rollback()
            return False, f"Erreur lors de l'enregistrement : {exc}", None


def supprimer_deduction_ir(id_deduction: int) -> tuple[bool, str]:
    """Supprime une déduction ou réduction d'impôt."""
    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        cur.execute(
            "DELETE FROM ir_deductions WHERE id_deduction = ?;",
            (int(id_deduction),),
        )
        conn.commit()
    return True, "Déduction / réduction supprimée."


def calculer_pas_comptable_exercice(
    annee: int, compte_pas: str = "63510"
) -> Decimal:
    """Retourne le total d'impôt sur le revenu (PAS) comptabilisé sur `compte_pas`."""
    with bdd.connexion_bdd() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(m.debit - m.credit), 0.0) AS total_pas
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') = 'COURANTE'
              AND m.id_compte = ?;
            """,
            (int(annee), (compte_pas or "63510").strip()),
        ).fetchone()
    return arrondir_decimal(row["total_pas"] if row else 0.0)


def calculer_synthese_impot_revenu(
    annee: int | None = None, chemin_xml: str | None = None
) -> dict[str, Any]:
    """Calcule la synthèse fiscale complète de l'exercice (Menu 3.6 - IMP)."""
    ex = int(annee if annee is not None else session.obtenir_exercice_actif())
    cfg = charger_config_ir_xml(chemin_xml)
    params = cfg["parametres"]

    # 1. Revenus imposables par agent (paie_suivi_fiscal)
    lignes_paie = lister_suivi_paie_exercice(ex)
    par_agent: dict[str, dict[str, Any]] = {}
    for lp in lignes_paie:
        ag = lp["agent"]
        if ag not in par_agent:
            par_agent[ag] = {
                "agent": ag,
                "nb_mois": 0,
                "cumul_imposable": ZERO_DECIMAL,
                "cumul_pas": ZERO_DECIMAL,
                "dernier_cumul_pdf": None,
                "dernier_mois": 0,
            }
        entry = par_agent[ag]
        entry["nb_mois"] += 1
        entry["cumul_imposable"] = arrondir_decimal(
            entry["cumul_imposable"] + arrondir_decimal(lp["montant_imposable_mois"])
        )
        entry["cumul_pas"] = arrondir_decimal(
            entry["cumul_pas"] + arrondir_decimal(lp["pas_preleve"])
        )
        if int(lp["mois"]) >= entry["dernier_mois"] and lp.get("montant_imposable_annee") is not None:
            entry["dernier_mois"] = int(lp["mois"])
            entry["dernier_cumul_pdf"] = arrondir_decimal(lp["montant_imposable_annee"])

    revenu_imposable_brut = sommer_montants_decimal(
        a["cumul_imposable"] for a in par_agent.values()
    )
    pas_bulletins = sommer_montants_decimal(a["cumul_pas"] for a in par_agent.values())
    pas_comptable = calculer_pas_comptable_exercice(ex, params["compte_pas"])
    pas_retenu = pas_comptable if pas_comptable > ZERO_DECIMAL else pas_bulletins

    # 2. Abattement forfaitaire 10 % (par déclarant) ou Frais réels
    if params["abattement_10pct"]:
        abattement = ZERO_DECIMAL
        ab_min = params["abattement_min"]
        ab_max = params["abattement_max"]
        for ag_data in par_agent.values():
            rev_ag = ag_data["cumul_imposable"]
            if rev_ag <= ZERO_DECIMAL:
                continue
            ab_ag = arrondir_decimal(rev_ag * Decimal("0.10"))
            ab_ag = max(min(ab_min, rev_ag), min(ab_max, ab_ag))
            abattement = arrondir_decimal(abattement + ab_ag)
        mode_frais = "Abattement 10 %"
    else:
        abattement = min(revenu_imposable_brut, max(ZERO_DECIMAL, params["frais_reels"]))
        mode_frais = "Frais réels"

    # 3. Pensions alimentaires (6511x uniquement)
    pensions = calculer_pensions_alimentaires_exercice(
        ex,
        prefixe=params["prefixe_pensions"],
        plafond_par_enfant=params["plafond_pension_enfant"],
    )

    # 4. Autres déductions du revenu & Réductions / Crédits d'impôt
    deductions_liste = lister_deductions_ir(ex)
    autres_deductions_revenu = sommer_montants_decimal(
        d["montant_avantage"]
        for d in deductions_liste
        if d["type_avantage"] == "DEDUCTION_REVENU"
    )
    reductions_impot = sommer_montants_decimal(
        d["montant_avantage"]
        for d in deductions_liste
        if d["type_avantage"] == "REDUCTION_IMPOT"
    )

    # 5. Revenu Net Imposable & Calcul progressif
    revenu_net_imposable = max(
        ZERO_DECIMAL,
        arrondir_decimal(
            revenu_imposable_brut
            - abattement
            - pensions["total_deductible"]
            - autres_deductions_revenu
        ),
    )
    calc_ir = calculer_impot_bareme(
        revenu_net_imposable, params["nb_parts"], cfg["bareme"]
    )
    impot_brut = calc_ir["impot_brut"]
    impot_net = max(ZERO_DECIMAL, arrondir_decimal(impot_brut - reductions_impot))
    # Positif = reste à payer aux impôts ; Négatif = remboursement attendu
    solde_estime = arrondir_decimal(impot_net - pas_retenu)

    return {
        "annee": ex,
        "config": cfg,
        "alerte_bareme": alerte_bareme_obsolete(ex, cfg),
        "lignes_paie": lignes_paie,
        "agents": list(par_agent.values()),
        "revenu_imposable_brut": revenu_imposable_brut,
        "mode_frais": mode_frais,
        "abattement_frais": abattement,
        "pensions": pensions,
        "deductions": deductions_liste,
        "autres_deductions_revenu": autres_deductions_revenu,
        "reductions_impot": reductions_impot,
        "revenu_net_imposable": revenu_net_imposable,
        "nb_parts": params["nb_parts"],
        "tmi_pct": calc_ir["tmi_pct"],
        "impot_brut": impot_brut,
        "impot_net": impot_net,
        "pas_bulletins": pas_bulletins,
        "pas_comptable": pas_comptable,
        "pas_retenu": pas_retenu,
        "solde_estime": solde_estime,
    }
