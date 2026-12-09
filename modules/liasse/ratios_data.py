# ==============================================================================
# FICHIER : modules/liasse/ratios_data.py
# RÔLE    : Chargement et calcul sécurisé (AST + Decimal) des ratios financiers
#           pilotés par config/analyse_ratios.xml à partir des états existants.
# ==============================================================================
from __future__ import annotations

import ast
from decimal import Decimal, DivisionByZero, InvalidOperation
import operator
import os
import xml.etree.ElementTree as ET

from core.bdd import BASE_DIR
from modules.analyse.moteur_etats import (
    SENS_AUTORISES,
    _calculer_perimetre,
    _parse_date_fr,
    charger_mouvements_exercice,
)
from utils.montants import ZERO_DECIMAL, arrondir_decimal

CHEMIN_XML_RATIOS = os.path.join(BASE_DIR, "config", "analyse_ratios.xml")

_OPS_BINAIRES = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_OPS_UNAIRES = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def evaluer_formule_ratio(
    formule: str, contexte: dict[str, Decimal]
) -> Decimal | None:
    """Évalue une expression arithmétique sécurisée (+, -, *, /, constantes) en Decimal.

    Retourne None en cas de division par zéro (ratio non applicable : N/A).
    """
    expr = (formule or "").strip()
    if not expr:
        raise ValueError("La formule d'un ratio ne peut pas être vide.")

    def _eval(noeud) -> Decimal | None:
        if isinstance(noeud, ast.Expression):
            return _eval(noeud.body)
        if isinstance(noeud, ast.Constant) and isinstance(noeud.value, (int, float)):
            return Decimal(str(noeud.value))
        if isinstance(noeud, ast.Name):
            if noeud.id not in contexte:
                raise ValueError(f"Variable inconnue dans la formule ratio : '{noeud.id}'")
            return Decimal(str(contexte[noeud.id]))
        if isinstance(noeud, ast.UnaryOp) and type(noeud.op) in _OPS_UNAIRES:
            val = _eval(noeud.operand)
            return None if val is None else _OPS_UNAIRES[type(noeud.op)](val)
        if isinstance(noeud, ast.BinOp) and type(noeud.op) in _OPS_BINAIRES:
            g = _eval(noeud.left)
            d = _eval(noeud.right)
            if g is None or d is None:
                return None
            if isinstance(noeud.op, ast.Div):
                if d == ZERO_DECIMAL:
                    return None
                return g / d
            return _OPS_BINAIRES[type(noeud.op)](g, d)
        raise ValueError(f"Opération non autorisée dans la formule ratio : '{expr}'")

    try:
        arbre = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Syntaxe invalide dans la formule ratio '{expr}' : {exc}") from exc

    try:
        return _eval(arbre)
    except (DivisionByZero, InvalidOperation):
        return None


def charger_config_ratios_xml(chemin_xml: str | None = None) -> dict:
    """Charge et valide config/analyse_ratios.xml."""
    chemin = chemin_xml or CHEMIN_XML_RATIOS
    if not os.path.exists(chemin):
        raise FileNotFoundError(f"Fichier ratios XML introuvable : {chemin}")

    tree = ET.parse(chemin)
    racine = tree.getroot()
    if racine.tag != "analyse_ratios":
        raise ValueError(f"Balise racine invalide '{racine.tag}' (attendu : 'analyse_ratios').")

    variables: list[dict] = []
    bloc_vars = racine.find("variables")
    if bloc_vars is not None:
        for v in bloc_vars.findall("variable"):
            vid = (v.attrib.get("id") or "").strip()
            sens = (v.attrib.get("sens") or "DEBIT_MOINS_CREDIT").strip().upper()
            if not vid:
                raise ValueError("Une balise <variable> doit définir un attribut 'id'.")
            if sens not in SENS_AUTORISES:
                raise ValueError(f"Sens inconnu '{sens}' pour la variable '{vid}'.")
            variables.append(
                {
                    "id": vid,
                    "sens": sens,
                    "filtre": (v.attrib.get("filtre") or "STANDARD").strip().upper(),
                    "inclure": tuple(
                        el.text.strip()
                        for el in v.findall("inclure")
                        if el.text and el.text.strip()
                    ),
                    "exclure": tuple(
                        el.text.strip()
                        for el in v.findall("exclure")
                        if el.text and el.text.strip()
                    ),
                    "exclure_si_piece_contient": tuple(
                        el.text.strip()
                        for el in v.findall("exclure_si_piece_contient")
                        if el.text and el.text.strip()
                    ),
                }
            )

    sections: list[dict] = []
    for sec in racine.findall("section"):
        ratios_sec: list[dict] = []
        for r in sec.findall("ratio"):
            rid = (r.attrib.get("id") or "").strip()
            lib = (r.attrib.get("libelle") or rid).strip()
            formule = (r.attrib.get("formule") or "").strip()
            fmt = (r.attrib.get("format") or "pourcentage").strip().lower()
            s_min_raw = (r.attrib.get("seuil_min") or "").strip()
            s_max_raw = (r.attrib.get("seuil_max") or "").strip()
            ratios_sec.append(
                {
                    "id": rid,
                    "libelle": lib,
                    "formule": formule,
                    "format": fmt,
                    "seuil_min": Decimal(s_min_raw) if s_min_raw else None,
                    "seuil_max": Decimal(s_max_raw) if s_max_raw else None,
                    "note": (r.attrib.get("note") or "").strip(),
                }
            )
        sections.append(
            {
                "libelle": (sec.attrib.get("libelle") or "").strip(),
                "ratios": ratios_sec,
            }
        )

    return {
        "id": racine.attrib.get("id", "analyse_ratios"),
        "titre": racine.attrib.get("titre", "ANALYSE FINANCIÈRE & RATIOS"),
        "sous_titre": racine.attrib.get("sous_titre", ""),
        "variables": variables,
        "sections": sections,
        "chemin_xml": chemin,
    }


def _formater_valeur_ratio(valeur: Decimal | None, fmt: str) -> str:
    """Formate la valeur d'un ratio selon son type (pourcentage, montant, multiple, mois)."""
    if valeur is None:
        return "N/A"
    if fmt == "pourcentage":
        pct = float(valeur * Decimal("100"))
        return f"{pct:.1f} %".replace(".", ",")
    if fmt == "montant":
        d = arrondir_decimal(valeur)
        return f"{d:,.2f}".replace(",", " ").replace(".", ",") + " €"
    if fmt == "mois":
        return f"{float(valeur):.1f} mois".replace(".", ",")
    return f"{float(valeur):.2f} x".replace(".", ",")


def _formater_seuil_ratio(seuil_min: Decimal | None, seuil_max: Decimal | None, fmt: str) -> str:
    """Produit le libellé lisible du seuil d'alerte."""
    morceaux = []
    if seuil_min is not None:
        morceaux.append(f">= {_formater_valeur_ratio(seuil_min, fmt)}")
    if seuil_max is not None:
        morceaux.append(f"<= {_formater_valeur_ratio(seuil_max, fmt)}")
    return " et ".join(morceaux) if morceaux else "-"


def calculer_ratios_financiers(
    annee: int,
    date_debut: str,
    date_fin: str,
    contexte_etats: dict[str, Decimal],
    mouvements: list[dict] | None = None,
    chemin_xml: str | None = None,
) -> dict:
    """Calcule l'ensemble des ratios configurés dans config/analyse_ratios.xml."""
    cfg = charger_config_ratios_xml(chemin_xml)
    mvts = mouvements if mouvements is not None else charger_mouvements_exercice(annee)

    # Construction du contexte complet = variables d'états + variables XML custom
    contexte: dict[str, Decimal] = {
        k: arrondir_decimal(v) for k, v in contexte_etats.items()
    }
    deb_iso = _parse_date_fr(date_debut)
    fin_iso = _parse_date_fr(date_fin)
    comptes_par_piece: dict[int, set[str]] = {}
    for m in mvts:
        comptes_par_piece.setdefault(m["id_op"], set()).add(m["id_compte"])

    mvts_courants = [
        m
        for m in mvts
        if m.get("type_op", "COURANTE") == "COURANTE" and deb_iso <= m["date_iso"] <= fin_iso
    ]
    mvts_cloture = [
        m
        for m in mvts
        if m.get("type_op", "COURANTE") != "CLOTURE" and m["date_iso"] <= fin_iso
    ]
    mvts_ouverture = [
        m
        for m in mvts
        if m.get("type_op") == "OUVERTURE"
        or (m.get("type_op", "COURANTE") == "COURANTE" and m["date_iso"] < deb_iso)
    ]

    for var in cfg["variables"]:
        sens = var["sens"]
        if sens in ("SOLDE_CLOTURE", "SOLDE_CLOTURE_PASSIF", "RESULTAT_PERIODE"):
            src = mvts_cloture
        elif sens == "SOLDE_OUVERTURE":
            src = mvts_ouverture
        else:
            src = mvts_courants
        montant, _, _ = _calculer_perimetre(
            src,
            comptes_par_piece,
            var["inclure"],
            var["exclure"],
            sens,
            var["exclure_si_piece_contient"],
        )
        contexte[var["id"]] = arrondir_decimal(montant)

    sections_calculees: list[dict] = []
    nb_alertes = 0
    nb_ok = 0
    nb_na = 0

    for sec in cfg["sections"]:
        lignes_sec = []
        for r in sec["ratios"]:
            try:
                val = evaluer_formule_ratio(r["formule"], contexte)
            except ValueError:
                val = None

            if val is None:
                statut = "N/A"
                nb_na += 1
            else:
                alerte = False
                if r["seuil_min"] is not None and val < r["seuil_min"]:
                    alerte = True
                if r["seuil_max"] is not None and val > r["seuil_max"]:
                    alerte = True
                if alerte:
                    statut = "ALERTE"
                    nb_alertes += 1
                else:
                    statut = "OK"
                    nb_ok += 1

            lignes_sec.append(
                {
                    "id": r["id"],
                    "libelle": r["libelle"],
                    "valeur": val,
                    "valeur_formatee": _formater_valeur_ratio(val, r["format"]),
                    "seuil_formate": _formater_seuil_ratio(
                        r["seuil_min"], r["seuil_max"], r["format"]
                    ),
                    "statut": statut,
                    "note": r["note"],
                }
            )
        sections_calculees.append({"libelle": sec["libelle"], "ratios": lignes_sec})

    return {
        "titre": cfg["titre"],
        "sous_titre": cfg["sous_titre"],
        "sections": sections_calculees,
        "nb_ok": nb_ok,
        "nb_alertes": nb_alertes,
        "nb_na": nb_na,
    }
