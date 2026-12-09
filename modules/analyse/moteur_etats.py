# ==============================================================================
# FICHIER : modules/analyse/moteur_etats.py
# RÔLE    : Moteur générique d'états financiers piloté par configuration XML.
#           Utilise des calculs exacts en Decimal et un évaluateur AST sécurisé
#           (sans eval()). Réutilisable pour Tableau de financement, Bilan, CR.
# ==============================================================================
import ast
import csv
from datetime import datetime
from decimal import Decimal
import operator
import os
import xml.etree.ElementTree as ET

from core.bdd import DATA_DIR, get_connection
from utils.montants import CENTIME, ZERO_DECIMAL, arrondir_decimal

EXPORTS_ANALYSE_DIR = os.path.join(DATA_DIR, "Exports_Analyse")

SENS_AUTORISES = {
    "CREDIT_MOINS_DEBIT",
    "DEBIT_MOINS_CREDIT",
    "CREDIT_ONLY",
    "DEBIT_ONLY",
    "SOLDE_OUVERTURE",
    "SOLDE_CLOTURE",
    "SOLDE_CLOTURE_PASSIF",
    "RESULTAT_PERIODE",
}

OPERATEURS_BINAIRES_AST = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
}

OPERATEURS_UNAIRES_AST = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _parse_date_fr(date_str: str) -> str:
    """Convertit une date JJ/MM/AAAA en chaîne ISO AAAA-MM-JJ pour comparaisons."""
    dt = datetime.strptime((date_str or "").strip(), "%d/%m/%Y")
    return dt.strftime("%Y-%m-%d")


def evaluer_formule_securisee(
    formule: str, contexte_valeurs: dict[str, Decimal]
) -> Decimal:
    """Évalue une expression arithmétique (+ et -) via AST sur des Decimal."""
    expr = (formule or "").strip()
    if not expr:
        raise ValueError("La formule XML d'une balise <total> ne peut pas être vide.")

    def _eval(noeud):
        if isinstance(noeud, ast.Expression):
            return _eval(noeud.body)
        if isinstance(noeud, ast.Name):
            if noeud.id not in contexte_valeurs:
                raise ValueError(
                    f"Variable inconnue dans la formule XML : '{noeud.id}'"
                )
            return arrondir_decimal(contexte_valeurs[noeud.id])
        if isinstance(noeud, ast.BinOp) and type(noeud.op) in OPERATEURS_BINAIRES_AST:
            gauche = _eval(noeud.left)
            droite = _eval(noeud.right)
            return arrondir_decimal(OPERATEURS_BINAIRES_AST[type(noeud.op)](gauche, droite))
        if isinstance(noeud, ast.UnaryOp) and type(noeud.op) in OPERATEURS_UNAIRES_AST:
            return arrondir_decimal(
                OPERATEURS_UNAIRES_AST[type(noeud.op)](_eval(noeud.operand))
            )
        raise ValueError(f"Opération non autorisée dans la formule XML : '{expr}'")

    try:
        arbre = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Syntaxe invalide dans la formule XML '{expr}' : {exc}") from exc

    return arrondir_decimal(_eval(arbre))


def charger_config_etat_xml(chemin_xml: str) -> dict:
    """Lit et valide un fichier XML de définition d'état financier."""
    if not os.path.exists(chemin_xml):
        raise FileNotFoundError(f"Fichier de configuration introuvable : {chemin_xml}")

    tree = ET.parse(chemin_xml)
    racine = tree.getroot()
    if racine.tag != "etat_financier":
        raise ValueError(
            f"Balise racine invalide '{racine.tag}' (attendu : 'etat_financier')."
        )

    elements = []
    ids_vus = set()
    controle = None

    for child in racine:
        if child.tag == "rubrique":
            ligne_id = (child.attrib.get("id") or "").strip()
            libelle = (child.attrib.get("libelle") or "").strip()
            sens = (child.attrib.get("sens") or "").strip().upper()
            filtre = (child.attrib.get("filtre") or "STANDARD").strip().upper()

            if not ligne_id:
                raise ValueError("Une balise <rubrique> doit définir un attribut 'id'.")
            if ligne_id in ids_vus:
                raise ValueError(f"Identifiant XML en doublon : '{ligne_id}'.")
            if sens not in SENS_AUTORISES:
                raise ValueError(
                    f"Sens inconnu '{sens}' pour la rubrique '{ligne_id}' "
                    f"(autorisés : {', '.join(sorted(SENS_AUTORISES))})."
                )

            inclure = tuple(
                el.text.strip()
                for el in child.findall("inclure")
                if el.text and el.text.strip()
            )
            exclure = tuple(
                el.text.strip()
                for el in child.findall("exclure")
                if el.text and el.text.strip()
            )
            exclure_piece = tuple(
                el.text.strip()
                for el in child.findall("exclure_si_piece_contient")
                if el.text and el.text.strip()
            )

            ids_vus.add(ligne_id)
            elements.append(
                {
                    "type": "rubrique",
                    "id": ligne_id,
                    "libelle": libelle or ligne_id,
                    "sens": sens,
                    "filtre": filtre,
                    "inclure": inclure,
                    "exclure": exclure,
                    "exclure_si_piece_contient": exclure_piece,
                }
            )

        elif child.tag == "total":
            ligne_id = (child.attrib.get("id") or "").strip()
            libelle = (child.attrib.get("libelle") or "").strip()
            formule = (child.attrib.get("formule") or "").strip()
            niveau = (child.attrib.get("niveau") or "sous_total").strip().lower()

            if not ligne_id:
                raise ValueError("Une balise <total> doit définir un attribut 'id'.")
            if ligne_id in ids_vus:
                raise ValueError(f"Identifiant XML en doublon : '{ligne_id}'.")
            if not formule:
                raise ValueError(
                    f"La balise <total id='{ligne_id}'> doit définir une formule."
                )

            # Validation à blanc de la formule sur les IDs déjà définis
            evaluer_formule_securisee(formule, {k: ZERO_DECIMAL for k in ids_vus})

            ids_vus.add(ligne_id)
            elements.append(
                {
                    "type": "total",
                    "id": ligne_id,
                    "libelle": libelle or ligne_id,
                    "formule": formule,
                    "niveau": niveau,
                }
            )

        elif child.tag == "section":
            libelle = (child.attrib.get("libelle") or "").strip()
            if libelle:
                elements.append(
                    {
                        "type": "section",
                        "id": f"__section_{len(elements)}",
                        "libelle": libelle,
                    }
                )

        elif child.tag == "perimetre_controle":
            total_cible = (child.attrib.get("total_cible") or "").strip()
            total_reference = (child.attrib.get("total_reference") or "").strip()
            sens_ctrl = (
                child.attrib.get("sens") or "SOLDE_CLOTURE"
            ).strip().upper()
            libelle = (child.attrib.get("libelle") or "Solde réel de contrôle").strip()
            if total_cible not in ids_vus:
                raise ValueError(
                    f"<perimetre_controle> référence un total inconnu : '{total_cible}'."
                )
            if total_reference and total_reference not in ids_vus:
                raise ValueError(
                    f"<perimetre_controle> référence un total_reference inconnu : '{total_reference}'."
                )
            if not total_reference and sens_ctrl not in SENS_AUTORISES:
                raise ValueError(
                    f"Sens inconnu '{sens_ctrl}' dans <perimetre_controle>."
                )
            controle = {
                "total_cible": total_cible,
                "total_reference": total_reference or None,
                "sens": sens_ctrl,
                "libelle": libelle,
                "inclure": tuple(
                    el.text.strip()
                    for el in child.findall("inclure")
                    if el.text and el.text.strip()
                ),
                "exclure": tuple(
                    el.text.strip()
                    for el in child.findall("exclure")
                    if el.text and el.text.strip()
                ),
            }

    return {
        "id": (racine.attrib.get("id") or "etat").strip(),
        "titre": (racine.attrib.get("titre") or "ÉTAT FINANCIER").strip(),
        "sous_titre": (racine.attrib.get("sous_titre") or "").strip(),
        "elements": elements,
        "perimetre_controle": controle,
    }


def charger_mouvements_exercice(annee: int) -> list[dict]:
    """Charge tous les mouvements comptables d'un exercice avec leur type d'opération."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT
                o.id_op,
                o.num_piece,
                o.date_op,
                o.libelle AS libelle_op,
                COALESCE(o.type_op, 'COURANTE') AS type_op,
                TRIM(m.id_compte) AS id_compte,
                COALESCE(p.libelle, 'Compte inconnu') AS libelle_compte,
                m.debit,
                m.credit
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN plan_de_comptes p
                ON TRIM(m.id_compte) = TRIM(p.id_compte)
                AND p.annee = o.annee
            WHERE o.annee = ?
            ORDER BY substr(o.date_op, 7, 4), substr(o.date_op, 4, 2), substr(o.date_op, 1, 2), o.num_piece, m.id_mouvement;
            """,
            (annee,),
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    mouvements = []
    for r in rows:
        date_op = str(r["date_op"] or "").strip()
        try:
            date_iso = _parse_date_fr(date_op)
        except ValueError:
            date_iso = ""
        mouvements.append(
            {
                "id_op": int(r["id_op"]),
                "num_piece": int(r["num_piece"]),
                "date_op": date_op,
                "date_iso": date_iso,
                "libelle_op": str(r["libelle_op"] or "").strip(),
                "type_op": str(r["type_op"] or "COURANTE").strip().upper(),
                "id_compte": str(r["id_compte"] or "").strip(),
                "libelle_compte": str(r["libelle_compte"] or "").strip(),
                "debit": arrondir_decimal(r["debit"] or 0),
                "credit": arrondir_decimal(r["credit"] or 0),
            }
        )
    return mouvements


def _compte_dans_perimetre(
    id_compte: str, inclure: tuple[str, ...], exclure: tuple[str, ...]
) -> bool:
    """Vérifie si un numéro de compte correspond aux préfixes d'inclusion/exclusion."""
    if not inclure:
        return False
    if not id_compte.startswith(inclure):
        return False
    if exclure and id_compte.startswith(exclure):
        return False
    return True


def _contribution_mouvement(debit: Decimal, credit: Decimal, sens: str) -> Decimal:
    """Calcule la contribution signée d'un mouvement selon la règle `sens`."""
    if sens in ("CREDIT_MOINS_DEBIT", "SOLDE_CLOTURE_PASSIF", "RESULTAT_PERIODE"):
        return arrondir_decimal(credit - debit)
    if sens in ("DEBIT_MOINS_CREDIT", "SOLDE_OUVERTURE", "SOLDE_CLOTURE"):
        return arrondir_decimal(debit - credit)
    if sens == "CREDIT_ONLY":
        return arrondir_decimal(credit)
    if sens == "DEBIT_ONLY":
        return arrondir_decimal(debit)
    raise ValueError(f"Sens non géré : '{sens}'")


def _calculer_perimetre(
    mouvements_source: list[dict],
    comptes_par_piece: dict[int, set[str]],
    inclure: tuple[str, ...],
    exclure: tuple[str, ...],
    sens: str,
    exclure_piece: tuple[str, ...] = (),
) -> tuple[Decimal, list[dict], list[dict]]:
    """Agrège un périmètre de comptes et retourne (total, details_comptes, details_mouvements)."""
    total = ZERO_DECIMAL
    par_compte: dict[str, dict] = {}
    details_mvts: list[dict] = []

    for m in mouvements_source:
        cpt = m["id_compte"]
        if not _compte_dans_perimetre(cpt, inclure, exclure):
            continue

        if exclure_piece:
            comptes_piece = comptes_par_piece.get(m["id_op"], set())
            if any(c.startswith(exclure_piece) for c in comptes_piece):
                continue

        contrib = _contribution_mouvement(m["debit"], m["credit"], sens)
        if contrib == ZERO_DECIMAL:
            continue

        total = arrondir_decimal(total + contrib)

        if cpt not in par_compte:
            par_compte[cpt] = {
                "id_compte": cpt,
                "libelle_compte": m.get("libelle_compte", ""),
                "debit": ZERO_DECIMAL,
                "credit": ZERO_DECIMAL,
                "montant": ZERO_DECIMAL,
                "nb_mouvements": 0,
            }
        entry = par_compte[cpt]
        entry["debit"] = arrondir_decimal(entry["debit"] + m["debit"])
        entry["credit"] = arrondir_decimal(entry["credit"] + m["credit"])
        entry["montant"] = arrondir_decimal(entry["montant"] + contrib)
        entry["nb_mouvements"] += 1

        details_mvts.append(
            {
                "id_op": m["id_op"],
                "num_piece": m["num_piece"],
                "date_op": m["date_op"],
                "libelle_op": m["libelle_op"],
                "type_op": m["type_op"],
                "id_compte": cpt,
                "libelle_compte": m.get("libelle_compte", ""),
                "debit": m["debit"],
                "credit": m["credit"],
                "contribution": contrib,
            }
        )

    details_comptes = sorted(par_compte.values(), key=lambda x: x["id_compte"])
    return total, details_comptes, details_mvts


def executer_etat_financier(
    chemin_xml: str,
    annee: int,
    date_debut: str | None = None,
    date_fin: str | None = None,
    mouvements: list[dict] | None = None,
) -> dict:
    """Exécute un état financier XML sur l'exercice et la période demandés."""
    config = charger_config_etat_xml(chemin_xml)
    date_debut_eff = date_debut or f"01/01/{annee}"
    date_fin_eff = date_fin or f"31/12/{annee}"
    date_debut_iso = _parse_date_fr(date_debut_eff)
    date_fin_iso = _parse_date_fr(date_fin_eff)

    if date_debut_iso > date_fin_iso:
        raise ValueError(
            f"La date de début ({date_debut_eff}) est postérieure à la date de fin ({date_fin_eff})."
        )

    tous_mvts = (
        mouvements if mouvements is not None else charger_mouvements_exercice(annee)
    )

    # Normalisation des champs utiles si les mouvements proviennent de tests en mémoire
    mvts_normalises = []
    comptes_par_piece: dict[int, set[str]] = {}
    nb_pieces_ouverture = set()
    nb_pieces_cloture = set()

    for m in tous_mvts:
        date_op = str(m.get("date_op", f"01/01/{annee}")).strip()
        date_iso = m.get("date_iso") or _parse_date_fr(date_op)
        type_op = str(m.get("type_op", "COURANTE")).strip().upper()
        id_op = int(m.get("id_op", 0))
        id_compte = str(m.get("id_compte", "")).strip()

        norm = {
            "id_op": id_op,
            "num_piece": int(m.get("num_piece", id_op)),
            "date_op": date_op,
            "date_iso": date_iso,
            "libelle_op": str(m.get("libelle_op", "")).strip(),
            "type_op": type_op,
            "id_compte": id_compte,
            "libelle_compte": str(m.get("libelle_compte", "")).strip(),
            "debit": arrondir_decimal(m.get("debit", 0) or 0),
            "credit": arrondir_decimal(m.get("credit", 0) or 0),
        }
        mvts_normalises.append(norm)
        comptes_par_piece.setdefault(id_op, set()).add(id_compte)
        if type_op == "OUVERTURE":
            nb_pieces_ouverture.add(id_op)
        elif type_op == "CLOTURE":
            nb_pieces_cloture.add(id_op)

    # Partitionnement temporel & typologique (CLOTURE toujours exclue)
    mvts_ouverture = [
        m
        for m in mvts_normalises
        if m["type_op"] == "OUVERTURE"
        or (m["type_op"] == "COURANTE" and m["date_iso"] < date_debut_iso)
    ]
    mvts_periode = [
        m
        for m in mvts_normalises
        if m["type_op"] == "COURANTE" and date_debut_iso <= m["date_iso"] <= date_fin_iso
    ]
    mvts_cloture_periode = [
        m
        for m in mvts_normalises
        if m["type_op"] == "OUVERTURE"
        or (m["type_op"] == "COURANTE" and m["date_iso"] <= date_fin_iso)
    ]

    valeurs: dict[str, Decimal] = {}
    lignes = []

    for elem in config["elements"]:
        if elem["type"] == "section":
            lignes.append(
                {
                    "id": elem["id"],
                    "type": "section",
                    "niveau": "section",
                    "libelle": elem["libelle"],
                    "montant": None,
                    "details_comptes": [],
                    "details_mouvements": [],
                }
            )
            continue

        if elem["type"] == "rubrique":
            sens = elem["sens"]
            if sens == "SOLDE_OUVERTURE":
                source = mvts_ouverture
            elif sens in ("SOLDE_CLOTURE", "SOLDE_CLOTURE_PASSIF", "RESULTAT_PERIODE"):
                source = mvts_cloture_periode
            else:
                source = mvts_periode

            montant, details_comptes, details_mvts = _calculer_perimetre(
                source,
                comptes_par_piece,
                elem["inclure"],
                elem["exclure"],
                sens,
                elem["exclure_si_piece_contient"],
            )
            valeurs[elem["id"]] = montant
            lignes.append(
                {
                    "id": elem["id"],
                    "type": "rubrique",
                    "niveau": "rubrique",
                    "libelle": elem["libelle"],
                    "montant": montant,
                    "sens": sens,
                    "inclure": elem["inclure"],
                    "exclure": elem["exclure"],
                    "exclure_si_piece_contient": elem["exclure_si_piece_contient"],
                    "details_comptes": details_comptes,
                    "details_mouvements": details_mvts,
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
                    "montant": montant,
                    "formule": elem["formule"],
                    "details_comptes": [],
                    "details_mouvements": [],
                }
            )

    controle_res = None
    cfg_ctrl = config["perimetre_controle"]
    if cfg_ctrl:
        val_calculee = valeurs[cfg_ctrl["total_cible"]]
        if cfg_ctrl.get("total_reference"):
            solde_reel = valeurs[cfg_ctrl["total_reference"]]
            ctrl_comptes = []
            ctrl_mvts = []
        else:
            sens_ctrl = cfg_ctrl.get("sens", "SOLDE_CLOTURE")
            if sens_ctrl == "SOLDE_OUVERTURE":
                source_ctrl = mvts_ouverture
            elif sens_ctrl in ("SOLDE_CLOTURE", "SOLDE_CLOTURE_PASSIF", "RESULTAT_PERIODE"):
                source_ctrl = mvts_cloture_periode
            else:
                source_ctrl = mvts_periode
            solde_reel, ctrl_comptes, ctrl_mvts = _calculer_perimetre(
                source_ctrl,
                comptes_par_piece,
                cfg_ctrl["inclure"],
                cfg_ctrl["exclure"],
                sens_ctrl,
            )
        ecart = arrondir_decimal(val_calculee - solde_reel)
        controle_res = {
            "total_cible": cfg_ctrl["total_cible"],
            "total_reference": cfg_ctrl.get("total_reference"),
            "sens": cfg_ctrl.get("sens", "SOLDE_CLOTURE"),
            "inclure": cfg_ctrl.get("inclure", ()),
            "exclure": cfg_ctrl.get("exclure", ()),
            "libelle": cfg_ctrl["libelle"],
            "valeur_calculee": val_calculee,
            "solde_reel": solde_reel,
            "ecart": ecart,
            "est_boucle": abs(ecart) < CENTIME,
            "details_comptes": ctrl_comptes,
            "details_mouvements": ctrl_mvts,
        }

    return {
        "id": config["id"],
        "titre": config["titre"],
        "sous_titre": config["sous_titre"],
        "annee": annee,
        "date_debut": date_debut_eff,
        "date_fin": date_fin_eff,
        "nb_pieces_ouverture": len(nb_pieces_ouverture),
        "nb_pieces_cloture": len(nb_pieces_cloture),
        "lignes": lignes,
        "valeurs": valeurs,
        "controle": controle_res,
    }


def exporter_etat_financier_csv(
    etat: dict, dossier: str | None = None
) -> tuple[bool, str]:
    """Exporte un état financier (Financement, Compte de Résultat ou Bilan) en CSV compatible LibreOffice Calc."""
    import core.parametres as parametres

    cible_dir = dossier or parametres.obtenir_dossier_exports_analyse()
    os.makedirs(cible_dir, exist_ok=True)
    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    nom_fichier = f"{etat.get('id', 'etat')}_{etat.get('annee', '')}_{horodatage}.csv"
    chemin = os.path.join(cible_dir, nom_fichier)

    try:
        with open(chemin, mode="w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow([etat.get("titre", "ÉTAT FINANCIER")])
            writer.writerow(
                [
                    f"Exercice {etat.get('annee', '')}",
                    f"Du {etat.get('date_debut', '')} au {etat.get('date_fin', '')}",
                ]
            )
            writer.writerow([])
            writer.writerow(["TYPE", "RUBRIQUE / SOUS-TOTAL", "MONTANT (EUR)"])
            for l in etat.get("lignes", []):
                if l["type"] == "section":
                    writer.writerow(["SECTION", l["libelle"], ""])
                else:
                    mnt = f"{float(l['montant']):.2f}".replace(".", ",")
                    writer.writerow([l["type"].upper(), l["libelle"], mnt])

            ctrl = etat.get("controle")
            if ctrl:
                writer.writerow([])
                writer.writerow(
                    [
                        "CONTRÔLE",
                        ctrl["libelle"],
                        f"{float(ctrl['ecart']):.2f}".replace(".", ","),
                        "BOUCLÉ" if ctrl["est_boucle"] else "ÉCART",
                    ]
                )
        return True, f"Export CSV réussi : {chemin}"
    except Exception as exc:
        return False, f"Erreur lors de l'export CSV : {exc}"
