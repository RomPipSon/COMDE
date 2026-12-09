"""Logique métier et requêtes SQL de la Gestion de l'actif (Immobilisations corporelles & Amortissements)."""

from datetime import datetime
from decimal import Decimal
import os
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

import core.bdd as bdd
from core.bdd import exercice_est_cloture, get_connection
from modules.comptabilite.journal_data import obtenir_prochain_num_piece
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    sont_equilibres,
    vers_decimal,
)

COMPTE_DOTATION_DEFAUT = "68100"
COMPTE_VNC_CESSION = "67500"

EN_TETE_XML_MAPPING = """<?xml version="1.0" encoding="UTF-8"?>
<!--
================================================================================
CONFIGURATION DU MAPPING DES AMORTISSEMENTS (COMPTES 21xxx -> 28xxx / 68100)
================================================================================
ÉCRANS ET FONCTIONS ALIMENTÉS PAR CE FICHIER :
  * Menu 1.5.1 : Gestion de l'actif -> Immobilisations corporelles (écran IMO)
                 -> modules/comptabilite/immobilisations_data.py
  * Menu 4.1   : Plan de comptes -> Création automatique du compte 28xxx lors de
                 l'ajout d'un compte 21xxx (5 chiffres)
                 -> modules/plan_comptable/comptes_data.py
  * Menu 5.4   : Clôture d'exercice -> Génération automatique de l'écriture
                 d'inventaire des dotations aux amortissements (68100 / 28xxx)
                 -> ui/exercices_ui/cloture_menu.py
================================================================================

GUIDE DE PERSONNALISATION DES BALISES XML
=========================================
Ce fichier associe chaque compte d'immobilisation corporelle (classe 21, 5
chiffres) à son compte d'amortissement cumulé (classe 28, sens Crédit) et à son
compte de dotation aux amortissements (classe 68, sens Débit).

Il est mis à jour AUTOMATIQUEMENT lorsqu'un nouveau compte 21xxx (5 chiffres)
est créé dans le Plan de comptes :
  - Règle PCG par défaut : "28" + les 3 chiffres qui suivent le "2"
    (exemple : 21860 -> 28186).
  - En cas de collision (compte 28xxx déjà existant ou déjà mappé, par exemple
    création de 21821 alors que 28182 est déjà attribué à 21820) : le logiciel
    attribue automatiquement le premier numéro 28xxx disponible (Option 3b)
    afin de conserver un compte d'amortissement distinct par compte 21xxx.

1. BALISE RACINE : <mapping_amortissements compte_dotation_defaut="68100">
   - compte_dotation_defaut : Compte de charge (classe 68) utilisé par défaut
                              au Débit lors de l'écriture d'inventaire de
                              clôture si l'attribut compte_dotation est omis
                              sur une balise <association>.

2. BALISE <association ... /> (une par compte d'immobilisation 21xxx) :
   Attributs obligatoires :
   - compte_immo     : Numéro du compte d'immobilisation (5 chiffres, ex. "21820").
   - compte_amort    : Numéro du compte d'amortissement correspondant au Crédit
                       (5 chiffres, ex. "28182").
   Attributs facultatifs :
   - compte_dotation : Numéro du compte de dotation au Débit (par défaut :
                       valeur de compte_dotation_defaut, soit "68100").
   - libelle         : Libellé indicatif facilitant la lecture humaine du fichier.

EXEMPLE D'AJOUT MANUEL :
   <association
       compte_immo="21860"
       compte_amort="28186"
       compte_dotation="68100"
       libelle="Matériel de jardin"
   />
================================================================================
-->
"""


def _chemin_mapping_xml(xml_path: str | None = None) -> str:
    """Retourne le chemin actif du fichier XML de mapping des amortissements."""
    return xml_path or bdd.MAPPING_AMORTISSEMENTS_XML


def charger_mapping_amortissements(xml_path: str | None = None) -> dict:
    """Charge le fichier config/mapping_amortissements.xml.

    Retourne :
        {
            "compte_dotation_defaut": "68100",
            "associations": {
                "21300": {
                    "compte_immo": "21300",
                    "compte_amort": "28130",
                    "compte_dotation": "68100",
                    "libelle": "Constructions",
                },
                ...
            }
        }
    """
    chemin = _chemin_mapping_xml(xml_path)
    resultat = {
        "compte_dotation_defaut": COMPTE_DOTATION_DEFAUT,
        "associations": {},
    }
    if not os.path.exists(chemin):
        return resultat

    tree = ET.parse(chemin)
    root = tree.getroot()
    if root.tag != "mapping_amortissements":
        raise ValueError(
            f"Balise racine invalide dans {chemin} : attendu 'mapping_amortissements', trouvé '{root.tag}'."
        )

    dot_defaut = (
        root.attrib.get("compte_dotation_defaut", COMPTE_DOTATION_DEFAUT).strip()
        or COMPTE_DOTATION_DEFAUT
    )
    resultat["compte_dotation_defaut"] = dot_defaut

    for elem in root.findall("association"):
        c_immo = elem.attrib.get("compte_immo", "").strip()
        c_amort = elem.attrib.get("compte_amort", "").strip()
        c_dot = elem.attrib.get("compte_dotation", dot_defaut).strip() or dot_defaut
        lib = elem.attrib.get("libelle", "").strip()
        if c_immo and c_amort:
            resultat["associations"][c_immo] = {
                "compte_immo": c_immo,
                "compte_amort": c_amort,
                "compte_dotation": c_dot,
                "libelle": lib,
            }

    return resultat


def sauvegarder_mapping_amortissements(
    config_data: dict, xml_path: str | None = None
) -> None:
    """Écrit proprement le fichier config/mapping_amortissements.xml en conservant son en-tête documentaire."""
    chemin = _chemin_mapping_xml(xml_path)
    dossier = os.path.dirname(chemin)
    if dossier:
        os.makedirs(dossier, exist_ok=True)

    dot_defaut = (
        str(config_data.get("compte_dotation_defaut") or COMPTE_DOTATION_DEFAUT).strip()
        or COMPTE_DOTATION_DEFAUT
    )
    associations = config_data.get("associations") or {}

    lignes = [
        EN_TETE_XML_MAPPING.rstrip("\n"),
        f'<mapping_amortissements compte_dotation_defaut="{xml_escape(dot_defaut)}">',
    ]
    for c_immo in sorted(associations.keys()):
        item = associations[c_immo]
        c_amort = str(item.get("compte_amort", "")).strip()
        c_dot = str(item.get("compte_dotation") or dot_defaut).strip() or dot_defaut
        lib = str(item.get("libelle") or "").strip()
        if not c_immo or not c_amort:
            continue
        lignes.append(
            f'    <association compte_immo="{xml_escape(c_immo)}" '
            f'compte_amort="{xml_escape(c_amort)}" '
            f'compte_dotation="{xml_escape(c_dot)}" '
            f'libelle="{xml_escape(lib)}" />'
        )
    lignes.append("</mapping_amortissements>")
    contenu = "\n".join(lignes) + "\n"

    with open(chemin, "w", encoding="utf-8") as f:
        f.write(contenu)


def determiner_compte_amort_libre(
    id_compte_immo: str,
    comptes_existants: set[str] | list[str] | None = None,
    xml_path: str | None = None,
) -> str:
    """Calcule un compte d'amortissement 28xxx libre pour un compte 21xxx (Option 3b).

    1. Tente la règle PCG standard : "28" + id_compte_immo[1:4] (ex: 21860 -> 28186).
    2. En cas de collision (compte déjà existant en BDD ou déjà attribué dans le XML),
       recherche le premier numéro 28xxx libre (d'abord dans la même sous-famille 281x,
       puis dans 28100..28999).
    """
    c_immo = str(id_compte_immo).strip()
    if len(c_immo) != 5 or not c_immo.isdigit() or not c_immo.startswith("21"):
        raise ValueError(
            f"Le compte '{id_compte_immo}' n'est pas un compte d'immobilisation corporelle 21xxx (5 chiffres)."
        )

    occupes = {str(c).strip() for c in (comptes_existants or set())}
    mapping = charger_mapping_amortissements(xml_path=xml_path)
    for assoc in mapping["associations"].values():
        occupes.add(assoc["compte_amort"])

    candidat_pcg = f"28{c_immo[1:4]}"
    if candidat_pcg not in occupes:
        return candidat_pcg

    # Recherche dans la même sous-famille (ex: 28180..28189 pour 21821)
    prefixe_famille = candidat_pcg[:4]
    for chiffre in range(10):
        cand = f"{prefixe_famille}{chiffre}"
        if cand not in occupes:
            return cand

    # Recherche élargie dans 28100..28999
    for num in range(28100, 29000):
        cand = str(num)
        if cand not in occupes:
            return cand

    raise ValueError("Aucun numéro de compte d'amortissement 28xxx disponible.")


def enregistrer_mapping_compte_immo(
    id_compte_immo: str,
    id_compte_amort: str,
    libelle: str = "",
    compte_dotation: str | None = None,
    xml_path: str | None = None,
) -> dict:
    """Ajoute ou met à jour une association 21xxx -> 28xxx dans le XML de mapping."""
    cfg = charger_mapping_amortissements(xml_path=xml_path)
    c_immo = str(id_compte_immo).strip()
    c_amort = str(id_compte_amort).strip()
    c_dot = (
        str(compte_dotation or cfg["compte_dotation_defaut"]).strip()
        or COMPTE_DOTATION_DEFAUT
    )

    cfg["associations"][c_immo] = {
        "compte_immo": c_immo,
        "compte_amort": c_amort,
        "compte_dotation": c_dot,
        "libelle": str(libelle or "").strip(),
    }
    sauvegarder_mapping_amortissements(cfg, xml_path=xml_path)
    return cfg["associations"][c_immo]


def resoudre_comptes_amortissement(
    id_compte_immo: str, xml_path: str | None = None
) -> tuple[str, str]:
    """Retourne (id_compte_amort, id_compte_dotation) pour un compte 21xxx donné."""
    c_immo = str(id_compte_immo).strip()
    cfg = charger_mapping_amortissements(xml_path=xml_path)
    assoc = cfg["associations"].get(c_immo)
    if assoc:
        return assoc["compte_amort"], assoc["compte_dotation"]

    if len(c_immo) == 5 and c_immo.isdigit() and c_immo.startswith("21"):
        return f"28{c_immo[1:4]}", cfg["compte_dotation_defaut"]

    raise ValueError(
        f"Aucun mapping d'amortissement trouvé pour le compte '{id_compte_immo}'."
    )


def calculer_plan_amortissement_pcg(
    valeur_origine: float | Decimal | str,
    duree_annees: int,
    date_acquisition: str,
) -> list[dict]:
    """Calcule un plan d'amortissement linéaire PCG (prorata temporis 360 jours / 12x30j).

    Garantit mathématiquement en Decimal que Somme(montant_annuite) == valeur_origine
    au centime près (le reliquat et les arrondis sont absorbés sur la dernière annuité).
    """
    val_dec = arrondir_decimal(valeur_origine)
    if val_dec <= ZERO_DECIMAL:
        raise ValueError("La valeur d'origine doit être strictement positive.")

    duree = int(duree_annees)
    if duree < 0 or duree > 100:
        raise ValueError("La durée d'amortissement doit être comprise entre 0 (non amortissable) et 100 ans.")

    try:
        dt = datetime.strptime(str(date_acquisition).strip(), "%d/%m/%Y")
    except ValueError as exc:
        raise ValueError(
            "Date d'acquisition invalide (format attendu : JJ/MM/AAAA)."
        ) from exc

    if duree == 0:
        return []

    annee_debut = dt.year
    annuite_pleine = val_dec / Decimal(duree)
    annuite_pleine_arr = arrondir_decimal(annuite_pleine)

    est_debut_annee = dt.day == 1 and dt.month == 1
    lignes: list[dict] = []
    cumul = ZERO_DECIMAL

    if est_debut_annee:
        # Exactement `duree` années pleines
        for i in range(duree):
            annee_ex = annee_debut + i
            if i == duree - 1:
                annuite = arrondir_decimal(val_dec - cumul)
            else:
                annuite = annuite_pleine_arr
            cumul = arrondir_decimal(cumul + annuite)
            vnc = arrondir_decimal(val_dec - cumul)
            lignes.append(
                {
                    "annee_exercice": annee_ex,
                    "base_amortissable": float(val_dec),
                    "montant_annuite": float(annuite),
                    "amort_cumule": float(cumul),
                    "vnc_fin": float(vnc),
                    "statut": "A_COMPTABILISER",
                    "id_op": None,
                    "est_manuel": 0,
                }
            )
    else:
        # Prorata temporis PCG (année commerciale de 360 jours : 12 mois de 30 jours)
        jour_comm = min(dt.day, 30)
        jours_premiere_annee = (12 - dt.month) * 30 + (30 - jour_comm + 1)
        premiere_annuite = arrondir_decimal(
            annuite_pleine * Decimal(jours_premiere_annee) / Decimal(360)
        )
        if premiere_annuite > val_dec:
            premiere_annuite = val_dec

        nb_lignes = duree + 1
        for i in range(nb_lignes):
            annee_ex = annee_debut + i
            if i == 0:
                annuite = premiere_annuite
            elif i == nb_lignes - 1:
                annuite = arrondir_decimal(val_dec - cumul)
            else:
                annuite = annuite_pleine_arr
                if cumul + annuite > val_dec:
                    annuite = arrondir_decimal(val_dec - cumul)
            cumul = arrondir_decimal(cumul + annuite)
            vnc = arrondir_decimal(val_dec - cumul)
            lignes.append(
                {
                    "annee_exercice": annee_ex,
                    "base_amortissable": float(val_dec),
                    "montant_annuite": float(annuite),
                    "amort_cumule": float(cumul),
                    "vnc_fin": float(vnc),
                    "statut": "A_COMPTABILISER",
                    "id_op": None,
                    "est_manuel": 0,
                }
            )

    return lignes


def obtenir_premier_exercice_compta(cursor=None) -> int | None:
    """Retourne la plus petite année d'exercice existant en base (ouverture de la compta)."""
    fermer = cursor is None
    conn = None
    if fermer:
        conn = get_connection()
        cursor = conn.cursor()
    try:
        row = cursor.execute("SELECT MIN(annee) AS min_an FROM exercices;").fetchone()
        if row and row["min_an"] is not None:
            return int(row["min_an"])
        return None
    finally:
        if fermer and conn is not None:
            conn.close()


def _statut_initial_ligne_plan(annee_exercice: int, premier_exercice: int | None) -> str:
    """Détermine le statut initial d'une ligne : ANTERIEUR si antérieure au 1er exercice."""
    if premier_exercice is not None and int(annee_exercice) < premier_exercice:
        return "ANTERIEUR"
    return "A_COMPTABILISER"


def _recalculer_statut_immobilisation(cursor, id_immo: int) -> None:
    """Met à jour le statut ACTIF/AMORTI d'une immobilisation selon son plan."""
    cursor.execute(
        "SELECT statut, duree_annees FROM immobilisations WHERE id_immo = ?;", (id_immo,)
    )
    row = cursor.fetchone()
    if not row or row["statut"] == "SORTI":
        return

    # Une immobilisation non amortissable (durée = 0) reste toujours ACTIF jusqu'à sa sortie manuelle
    if int(row["duree_annees"]) == 0:
        cursor.execute(
            "UPDATE immobilisations SET statut = 'ACTIF' WHERE id_immo = ?;",
            (id_immo,),
        )
        return

    cursor.execute(
        """
        SELECT COUNT(*) AS nb_restantes
        FROM amortissements_plan
        WHERE id_immo = ? AND statut = 'A_COMPTABILISER' AND montant_annuite > 0.004;
        """,
        (id_immo,),
    )
    nb_restantes = cursor.fetchone()["nb_restantes"]
    nouveau_statut = "AMORTI" if nb_restantes == 0 else "ACTIF"
    cursor.execute(
        "UPDATE immobilisations SET statut = ? WHERE id_immo = ?;",
        (nouveau_statut, id_immo),
    )


def lister_immobilisations() -> list[dict]:
    """Retourne toutes les immobilisations corporelles avec cumul amorti et VNC actuelle."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT
                i.*,
                COALESCE((
                    SELECT SUM(p.montant_annuite)
                    FROM amortissements_plan p
                    WHERE p.id_immo = i.id_immo AND p.statut IN ('COMPTABILISE', 'ANTERIEUR')
                ), 0.0) AS amort_realise,
                COALESCE((
                    SELECT SUM(p.montant_annuite)
                    FROM amortissements_plan p
                    WHERE p.id_immo = i.id_immo
                ), 0.0) AS total_plan,
                COALESCE((
                    SELECT COUNT(*)
                    FROM amortissements_plan p
                    WHERE p.id_immo = i.id_immo AND p.statut = 'COMPTABILISE'
                ), 0) AS nb_lignes_comptabilisees
            FROM immobilisations i
            ORDER BY i.id_immo ASC;
            """
        ).fetchall()
        resultat = []
        for r in rows:
            d = dict(r)
            val = vers_decimal(d["valeur_origine"])
            amort_real = arrondir_decimal(d["amort_realise"])
            d["amort_realise"] = float(amort_real)
            d["vnc_actuelle"] = float(arrondir_decimal(val - amort_real))
            d["total_plan"] = float(arrondir_decimal(d["total_plan"]))
            resultat.append(d)
        return resultat
    finally:
        conn.close()


def obtenir_immobilisation(id_immo: int) -> dict | None:
    """Retourne une immobilisation par son identifiant."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM immobilisations WHERE id_immo = ?;", (id_immo,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def lister_plan_amortissement(id_immo: int) -> list[dict]:
    """Retourne les lignes du plan d'amortissement d'une immobilisation, ordonnées par année."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT p.*, o.num_piece
            FROM amortissements_plan p
            LEFT JOIN operations o ON p.id_op = o.id_op
            WHERE p.id_immo = ?
            ORDER BY p.annee_exercice ASC;
            """,
            (id_immo,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def creer_immobilisation(
    libelle: str,
    id_compte_immo: str,
    date_acquisition: str,
    valeur_origine: float | Decimal | str,
    duree_annees: int,
    commentaire: str = "",
    xml_path: str | None = None,
    id_op_acquisition: int | None = None,
) -> tuple[bool, str, int | None]:
    """Crée une immobilisation corporelle (amortissable ou non si durée = 0) et son plan PCG."""
    lib = (libelle or "").strip()
    if not lib:
        return False, "Le libellé de l'immobilisation est obligatoire.", None

    c_immo = (id_compte_immo or "").strip()
    if len(c_immo) != 5 or not c_immo.isdigit() or not c_immo.startswith("21"):
        return (
            False,
            "Le compte d'immobilisation doit être un compte corporel 21xxx à 5 chiffres.",
            None,
        )

    try:
        c_amort, c_dotation = resoudre_comptes_amortissement(c_immo, xml_path=xml_path)
        plan = calculer_plan_amortissement_pcg(
            valeur_origine, duree_annees, date_acquisition
        )
    except ValueError as exc:
        return False, str(exc), None

    val_dec = arrondir_decimal(valeur_origine)
    duree_int = int(duree_annees)
    methode = "NON_AMORTISSABLE" if duree_int == 0 else "LINEAIRE_PCG"
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            INSERT INTO immobilisations (
                libelle, id_compte_immo, id_compte_amort, id_compte_dotation,
                date_acquisition, valeur_origine, duree_annees, methode,
                statut, commentaire, date_creation, id_op_acquisition
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIF', ?, ?, ?);
            """,
            (
                lib,
                c_immo,
                c_amort,
                c_dotation,
                str(date_acquisition).strip(),
                float(val_dec),
                duree_int,
                methode,
                (commentaire or "").strip(),
                now_str,
                id_op_acquisition,
            ),
        )
        id_immo = cursor.lastrowid

        premier_ex = obtenir_premier_exercice_compta(cursor)
        for l in plan:
            statut_l = _statut_initial_ligne_plan(l["annee_exercice"], premier_ex)
            cursor.execute(
                """
                INSERT INTO amortissements_plan (
                    id_immo, annee_exercice, base_amortissable, montant_annuite,
                    amort_cumule, vnc_fin, statut, id_op, est_manuel
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0);
                """,
                (
                    id_immo,
                    l["annee_exercice"],
                    l["base_amortissable"],
                    l["montant_annuite"],
                    l["amort_cumule"],
                    l["vnc_fin"],
                    statut_l,
                ),
            )

        _recalculer_statut_immobilisation(cursor, id_immo)
        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "IMMOBILISATION",
            "CREATION_IMMO",
            f"Immo #{id_immo} '{lib}' ({c_immo}, {float(val_dec):.2f} €, {duree_int}a)",
            id_op=id_op_acquisition,
        )
        detail_plan = (
            "non amortissable"
            if duree_int == 0
            else f"{c_immo} -> {c_amort}, {len(plan)} annuité(s)"
        )
        return (
            True,
            f"Immobilisation '{lib}' créée ({detail_plan}).",
            id_immo,
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la création de l'immobilisation : {exc}", None
    finally:
        conn.close()


def modifier_immobilisation(
    id_immo: int,
    libelle: str,
    id_compte_immo: str,
    date_acquisition: str,
    valeur_origine: float | Decimal | str,
    duree_annees: int,
    commentaire: str = "",
    xml_path: str | None = None,
) -> tuple[bool, str]:
    """Modifie une immobilisation.

    Si des annuités ont déjà été comptabilisées, seuls le libellé et le commentaire
    peuvent être modifiés (les paramètres financiers sont figés pour préserver l'historique).
    Sinon, le plan d'amortissement est recalculé automatiquement selon la méthode PCG.
    """
    lib = (libelle or "").strip()
    if not lib:
        return False, "Le libellé de l'immobilisation est obligatoire."

    c_immo = (id_compte_immo or "").strip()
    if len(c_immo) != 5 or not c_immo.isdigit() or not c_immo.startswith("21"):
        return (
            False,
            "Le compte d'immobilisation doit être un compte corporel 21xxx à 5 chiffres.",
        )

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT * FROM immobilisations WHERE id_immo = ?;", (id_immo,)
        )
        immo = cursor.fetchone()
        if not immo:
            return False, f"Immobilisation #{id_immo} introuvable."

        cursor.execute(
            """
            SELECT COUNT(*) AS nb FROM amortissements_plan
            WHERE id_immo = ? AND statut = 'COMPTABILISE';
            """,
            (id_immo,),
        )
        nb_comp = cursor.fetchone()["nb"]

        val_dec = arrondir_decimal(valeur_origine)
        params_financiers_changes = (
            c_immo != immo["id_compte_immo"]
            or str(date_acquisition).strip() != immo["date_acquisition"]
            or not sont_equilibres(val_dec, immo["valeur_origine"])
            or int(duree_annees) != int(immo["duree_annees"])
        )

        if nb_comp > 0 and params_financiers_changes:
            return (
                False,
                "Modification refusée : au moins une annuité est déjà comptabilisée. Seuls le libellé et le commentaire restent modifiables.",
            )

        cursor.execute("BEGIN IMMEDIATE;")
        if nb_comp > 0:
            cursor.execute(
                """
                UPDATE immobilisations
                SET libelle = ?, commentaire = ?
                WHERE id_immo = ?;
                """,
                (lib, (commentaire or "").strip(), id_immo),
            )
            conn.commit()
            return True, f"Immobilisation '{lib}' mise à jour (libellé/commentaire)."

        try:
            c_amort, c_dotation = resoudre_comptes_amortissement(
                c_immo, xml_path=xml_path
            )
            nouveau_plan = calculer_plan_amortissement_pcg(
                val_dec, duree_annees, date_acquisition
            )
        except ValueError as exc:
            conn.rollback()
            return False, str(exc)

        methode_maj = (
            "NON_AMORTISSABLE" if int(duree_annees) == 0 else "LINEAIRE_PCG"
        )
        cursor.execute(
            """
            UPDATE immobilisations
            SET libelle = ?, id_compte_immo = ?, id_compte_amort = ?,
                id_compte_dotation = ?, date_acquisition = ?,
                valeur_origine = ?, duree_annees = ?, methode = ?, commentaire = ?
            WHERE id_immo = ?;
            """,
            (
                lib,
                c_immo,
                c_amort,
                c_dotation,
                str(date_acquisition).strip(),
                float(val_dec),
                int(duree_annees),
                methode_maj,
                (commentaire or "").strip(),
                id_immo,
            ),
        )
        cursor.execute(
            "DELETE FROM amortissements_plan WHERE id_immo = ?;", (id_immo,)
        )
        premier_ex = obtenir_premier_exercice_compta(cursor)
        for l in nouveau_plan:
            statut_l = _statut_initial_ligne_plan(l["annee_exercice"], premier_ex)
            cursor.execute(
                """
                INSERT INTO amortissements_plan (
                    id_immo, annee_exercice, base_amortissable, montant_annuite,
                    amort_cumule, vnc_fin, statut, id_op, est_manuel
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0);
                """,
                (
                    id_immo,
                    l["annee_exercice"],
                    l["base_amortissable"],
                    l["montant_annuite"],
                    l["amort_cumule"],
                    l["vnc_fin"],
                    statut_l,
                ),
            )
        _recalculer_statut_immobilisation(cursor, id_immo)
        conn.commit()
        return True, f"Immobilisation '{lib}' modifiée et plan PCG recalculé."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la modification : {exc}"
    finally:
        conn.close()


def supprimer_immobilisation(id_immo: int) -> tuple[bool, str]:
    """Supprime une immobilisation si aucune annuité n'a encore été comptabilisée."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT libelle FROM immobilisations WHERE id_immo = ?;", (id_immo,)
        )
        immo = cursor.fetchone()
        if not immo:
            return False, f"Immobilisation #{id_immo} introuvable."

        cursor.execute(
            """
            SELECT COUNT(*) AS nb FROM amortissements_plan
            WHERE id_immo = ? AND statut = 'COMPTABILISE';
            """,
            (id_immo,),
        )
        if cursor.fetchone()["nb"] > 0:
            return (
                False,
                "Suppression impossible : au moins une annuité a déjà été comptabilisée au journal.",
            )

        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute("DELETE FROM immobilisations WHERE id_immo = ?;", (id_immo,))
        conn.commit()
        return True, f"Immobilisation '{immo['libelle']}' supprimée."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la suppression : {exc}"
    finally:
        conn.close()


def recalculer_plan_pcg_immobilisation(id_immo: int) -> tuple[bool, str]:
    """Réinitialise le plan d'une immobilisation selon le calcul linéaire PCG (si rien n'est comptabilisé)."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT * FROM immobilisations WHERE id_immo = ?;", (id_immo,)
        )
        immo = cursor.fetchone()
        if not immo:
            return False, f"Immobilisation #{id_immo} introuvable."

        cursor.execute(
            """
            SELECT COUNT(*) AS nb FROM amortissements_plan
            WHERE id_immo = ? AND statut = 'COMPTABILISE';
            """,
            (id_immo,),
        )
        if cursor.fetchone()["nb"] > 0:
            return (
                False,
                "Recalcul complet interdit : au moins une annuité est déjà comptabilisée.",
            )

        plan = calculer_plan_amortissement_pcg(
            immo["valeur_origine"], immo["duree_annees"], immo["date_acquisition"]
        )
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            "DELETE FROM amortissements_plan WHERE id_immo = ?;", (id_immo,)
        )
        premier_ex = obtenir_premier_exercice_compta(cursor)
        for l in plan:
            statut_l = _statut_initial_ligne_plan(l["annee_exercice"], premier_ex)
            cursor.execute(
                """
                INSERT INTO amortissements_plan (
                    id_immo, annee_exercice, base_amortissable, montant_annuite,
                    amort_cumule, vnc_fin, statut, id_op, est_manuel
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0);
                """,
                (
                    id_immo,
                    l["annee_exercice"],
                    l["base_amortissable"],
                    l["montant_annuite"],
                    l["amort_cumule"],
                    l["vnc_fin"],
                    statut_l,
                ),
            )
        _recalculer_statut_immobilisation(cursor, id_immo)
        conn.commit()
        return True, "Plan d'amortissement recalculé selon la règle linéaire PCG."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors du recalcul : {exc}"
    finally:
        conn.close()


def mettre_a_jour_plan_amortissement(
    id_immo: int, montants_par_annee: dict[int, float | Decimal | str]
) -> tuple[bool, str]:
    """Met à jour les annuités modifiées par l'utilisateur avec contrôle strict de somme.

    Règles vérifiées :
      - Aucune annuité négative.
      - Aucune ligne déjà COMPTABILISE ou appartenant à un exercice clôturé ne peut être modifiée.
      - Somme(montant_annuite) == valeur_origine (au centime près).
    """
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT * FROM immobilisations WHERE id_immo = ?;", (id_immo,)
        )
        immo = cursor.fetchone()
        if not immo:
            return False, f"Immobilisation #{id_immo} introuvable."

        val_origine = arrondir_decimal(immo["valeur_origine"])
        lignes = cursor.execute(
            """
            SELECT * FROM amortissements_plan
            WHERE id_immo = ?
            ORDER BY annee_exercice ASC;
            """,
            (id_immo,),
        ).fetchall()
        if not lignes:
            return False, "Aucune ligne dans le plan d'amortissement."

        nouvelles_lignes: list[tuple[int, Decimal, int]] = []
        somme_totale = ZERO_DECIMAL

        for l in lignes:
            an = int(l["annee_exercice"])
            ancien_montant = arrondir_decimal(l["montant_annuite"])
            if an in montants_par_annee:
                nouveau_montant = arrondir_decimal(montants_par_annee[an])
            else:
                nouveau_montant = ancien_montant

            if nouveau_montant < ZERO_DECIMAL:
                return (
                    False,
                    f"Annuité négative interdite sur l'exercice {an} ({nouveau_montant:.2f} €).",
                )

            modifiee = not sont_equilibres(nouveau_montant, ancien_montant)
            if modifiee:
                if l["statut"] == "COMPTABILISE":
                    return (
                        False,
                        f"L'annuité {an} est déjà comptabilisée au journal et ne peut plus être modifiée.",
                    )
                if exercice_est_cloture(an):
                    return (
                        False,
                        f"L'exercice {an} est clôturé : l'annuité correspondante est verrouillée.",
                    )

            est_manuel = 1 if (modifiee or l["est_manuel"] == 1) else 0
            somme_totale = arrondir_decimal(somme_totale + nouveau_montant)
            nouvelles_lignes.append((int(l["id_ligne"]), nouveau_montant, est_manuel))

        if not sont_equilibres(somme_totale, val_origine):
            ecart = arrondir_decimal(somme_totale - val_origine)
            return (
                False,
                f"Contrôle échoué : somme des amortissements ({somme_totale:.2f} €) != valeur d'origine ({val_origine:.2f} €) [écart : {ecart:+.2f} €].",
            )

        cursor.execute("BEGIN IMMEDIATE;")
        cumul = ZERO_DECIMAL
        for id_ligne, montant_dec, est_manuel in nouvelles_lignes:
            cumul = arrondir_decimal(cumul + montant_dec)
            vnc = arrondir_decimal(val_origine - cumul)
            cursor.execute(
                """
                UPDATE amortissements_plan
                SET montant_annuite = ?, amort_cumule = ?, vnc_fin = ?, est_manuel = ?
                WHERE id_ligne = ?;
                """,
                (float(montant_dec), float(cumul), float(vnc), est_manuel, id_ligne),
            )
        _recalculer_statut_immobilisation(cursor, id_immo)
        conn.commit()
        return True, "Plan d'amortissement mis à jour (somme contrôlée et équilibrée)."
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la mise à jour du plan : {exc}"
    finally:
        conn.close()


def basculer_statut_anterieur_ligne(id_ligne: int) -> tuple[bool, str]:
    """Bascule une ligne non comptabilisée entre A_COMPTABILISER et ANTERIEUR (déjà amorti hors logiciel)."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        row = cursor.execute(
            "SELECT * FROM amortissements_plan WHERE id_ligne = ?;", (id_ligne,)
        ).fetchone()
        if not row:
            return False, "Ligne de plan introuvable."
        if row["statut"] == "COMPTABILISE":
            return (
                False,
                "Cette annuité est déjà comptabilisée au journal (statut verrouillé).",
            )

        premier_ex = obtenir_premier_exercice_compta(cursor)
        if (
            row["statut"] == "ANTERIEUR"
            and premier_ex is not None
            and int(row["annee_exercice"]) < premier_ex
        ):
            return (
                False,
                f"Impossible : l'année {row['annee_exercice']} est antérieure au premier exercice ({premier_ex}) et ne peut jamais être comptabilisée.",
            )

        nouveau = "ANTERIEUR" if row["statut"] == "A_COMPTABILISER" else "A_COMPTABILISER"
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            "UPDATE amortissements_plan SET statut = ? WHERE id_ligne = ?;",
            (nouveau, id_ligne),
        )
        _recalculer_statut_immobilisation(cursor, int(row["id_immo"]))
        conn.commit()
        return (
            True,
            f"Annuité {row['annee_exercice']} marquée '{nouveau}'.",
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur : {exc}"
    finally:
        conn.close()


def preparer_ecriture_amortissements_exercice(annee: int) -> dict:
    """Prépare (sans l'enregistrer) l'écriture d'inventaire des amortissements d'un exercice.

    Regroupe les crédits par compte 28xxx (et les débits par compte de dotation 68xxx,
    en pratique 68100).
    """
    conn = get_connection()
    try:
        premier_ex = obtenir_premier_exercice_compta(conn.cursor())
        if premier_ex is not None and int(annee) < premier_ex:
            return {
                "annee": annee,
                "a_comptabiliser": False,
                "deja_comptabilisees": 0,
                "date_op": f"31/12/{annee}",
                "libelle": f"Dotations aux amortissements de l'exercice {annee}",
                "total_dotation": 0.0,
                "lignes_ecriture": [],
                "detail_immobilisations": [],
                "comptes_manquants": [],
            }

        lignes_a_passer = conn.execute(
            """
            SELECT
                p.id_ligne,
                p.id_immo,
                p.annee_exercice,
                p.montant_annuite,
                i.libelle,
                i.id_compte_immo,
                i.id_compte_amort,
                i.id_compte_dotation
            FROM amortissements_plan p
            INNER JOIN immobilisations i ON p.id_immo = i.id_immo
            WHERE p.annee_exercice = ?
              AND p.statut = 'A_COMPTABILISER'
              AND i.statut != 'SORTI'
              AND p.montant_annuite >= 0.005
            ORDER BY i.id_compte_amort ASC, i.id_immo ASC;
            """,
            (annee,),
        ).fetchall()

        nb_deja_comp = conn.execute(
            """
            SELECT COUNT(*) AS nb
            FROM amortissements_plan
            WHERE annee_exercice = ? AND statut = 'COMPTABILISE';
            """,
            (annee,),
        ).fetchone()["nb"]

        if not lignes_a_passer:
            return {
                "annee": annee,
                "a_comptabiliser": False,
                "deja_comptabilisees": nb_deja_comp,
                "date_op": f"31/12/{annee}",
                "libelle": f"Dotations aux amortissements de l'exercice {annee}",
                "total_dotation": 0.0,
                "lignes_ecriture": [],
                "detail_immobilisations": [],
                "comptes_manquants": [],
            }

        # Récupération des libellés du plan de comptes de l'exercice
        rows_plan = conn.execute(
            "SELECT id_compte, libelle FROM plan_de_comptes WHERE annee = ?;",
            (annee,),
        ).fetchall()
        plan_map = {r["id_compte"]: r["libelle"] for r in rows_plan}

        totaux_debit: dict[str, Decimal] = {}
        totaux_credit: dict[str, Decimal] = {}
        detail_immos: list[dict] = []
        total_global = ZERO_DECIMAL

        for r in lignes_a_passer:
            montant = arrondir_decimal(r["montant_annuite"])
            c_dot = str(r["id_compte_dotation"]).strip()
            c_amort = str(r["id_compte_amort"]).strip()

            totaux_debit[c_dot] = arrondir_decimal(
                totaux_debit.get(c_dot, ZERO_DECIMAL) + montant
            )
            totaux_credit[c_amort] = arrondir_decimal(
                totaux_credit.get(c_amort, ZERO_DECIMAL) + montant
            )
            total_global = arrondir_decimal(total_global + montant)

            detail_immos.append(
                {
                    "id_ligne": int(r["id_ligne"]),
                    "id_immo": int(r["id_immo"]),
                    "libelle": r["libelle"],
                    "id_compte_immo": r["id_compte_immo"],
                    "id_compte_amort": c_amort,
                    "id_compte_dotation": c_dot,
                    "montant_annuite": float(montant),
                }
            )

        comptes_manquants: list[str] = []
        lignes_ecriture: list[dict] = []

        for c_dot in sorted(totaux_debit.keys()):
            if c_dot not in plan_map:
                comptes_manquants.append(c_dot)
            lignes_ecriture.append(
                {
                    "id_compte": c_dot,
                    "libelle_compte": plan_map.get(c_dot, "COMPTE MANQUANT AU PLAN"),
                    "debit": float(totaux_debit[c_dot]),
                    "credit": 0.0,
                }
            )

        for c_amort in sorted(totaux_credit.keys()):
            if c_amort not in plan_map:
                comptes_manquants.append(c_amort)
            lignes_ecriture.append(
                {
                    "id_compte": c_amort,
                    "libelle_compte": plan_map.get(c_amort, "COMPTE MANQUANT AU PLAN"),
                    "debit": 0.0,
                    "credit": float(totaux_credit[c_amort]),
                }
            )

        return {
            "annee": annee,
            "a_comptabiliser": True,
            "deja_comptabilisees": nb_deja_comp,
            "date_op": f"31/12/{annee}",
            "libelle": f"Dotations aux amortissements de l'exercice {annee}",
            "total_dotation": float(total_global),
            "lignes_ecriture": lignes_ecriture,
            "detail_immobilisations": detail_immos,
            "comptes_manquants": sorted(set(comptes_manquants)),
        }
    finally:
        conn.close()


def comptabiliser_amortissements_exercice(annee: int) -> tuple[bool, str, int | None]:
    """Passe en comptabilité (type_op = 'COURANTE') l'écriture d'inventaire des amortissements.

    Regroupe les crédits par compte 28xxx, lie les lignes du plan à la pièce créée (id_op)
    et marque les immobilisations entièrement amorties au statut AMORTI.
    """
    if exercice_est_cloture(annee):
        return (
            False,
            f"REFUS : L'exercice {annee} est déjà clôturé.",
            None,
        )

    prep = preparer_ecriture_amortissements_exercice(annee)
    if not prep["a_comptabiliser"]:
        return (
            False,
            f"Aucune dotation aux amortissements en attente pour l'exercice {annee}.",
            None,
        )

    if prep["comptes_manquants"]:
        return (
            False,
            f"Impossible de comptabiliser : compte(s) absent(s) du plan de comptes {annee} : {', '.join(prep['comptes_manquants'])}.",
            None,
        )

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        num_piece = obtenir_prochain_num_piece(cursor, annee)
        cursor.execute(
            """
            INSERT INTO operations (
                annee, num_piece, date_op, libelle,
                commentaire, commentaire_important, type_op
            )
            VALUES (?, ?, ?, ?, ?, 0, 'COURANTE');
            """,
            (
                annee,
                num_piece,
                prep["date_op"],
                prep["libelle"],
                f"Écriture d'inventaire automatique ({len(prep['detail_immobilisations'])} immobilisation(s)).",
            ),
        )
        id_op = cursor.lastrowid

        for l in prep["lignes_ecriture"]:
            cursor.execute(
                """
                INSERT INTO mouvements (id_op, id_compte, debit, credit)
                VALUES (?, ?, ?, ?);
                """,
                (
                    id_op,
                    l["id_compte"],
                    arrondir_montant(l["debit"]),
                    arrondir_montant(l["credit"]),
                ),
            )

        immos_touchees: set[int] = set()
        for det in prep["detail_immobilisations"]:
            cursor.execute(
                """
                UPDATE amortissements_plan
                SET statut = 'COMPTABILISE', id_op = ?
                WHERE id_ligne = ?;
                """,
                (id_op, det["id_ligne"]),
            )
            immos_touchees.add(det["id_immo"])

        for id_immo in immos_touchees:
            _recalculer_statut_immobilisation(cursor, id_immo)

        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "IMMOBILISATION",
            "DOTATION_AMORT",
            f"Dotations {annee} — Pièce #{num_piece} ({prep['total_dotation']:.2f} €)",
            id_op=id_op,
        )
        return (
            True,
            f"Écriture d'amortissements comptabilisée (Pièce #{num_piece}, {prep['total_dotation']:.2f} €).",
            id_op,
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la comptabilisation : {exc}", None
    finally:
        conn.close()


def preparer_ecriture_sortie_immos_amorties(annee: int) -> dict:
    """Prépare l'écriture de sortie du bilan (Débit 28xxx / Crédit 21xxx) des biens totalement amortis.

    Sélectionne les immobilisations au statut AMORTI (non encore sorties) dont la dernière
    annuité du plan est <= `annee` (VNC = 0,00 €).
    """
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT
                i.id_immo,
                i.libelle,
                i.id_compte_immo,
                i.id_compte_amort,
                i.valeur_origine,
                COALESCE(MAX(p.annee_exercice), 0) AS derniere_annee,
                COALESCE(SUM(CASE WHEN p.statut IN ('COMPTABILISE', 'ANTERIEUR') THEN p.montant_annuite ELSE 0 END), 0.0) AS amort_cumule
            FROM immobilisations i
            LEFT JOIN amortissements_plan p ON p.id_immo = i.id_immo
            WHERE i.statut = 'AMORTI' AND i.id_op_sortie IS NULL
            GROUP BY i.id_immo
            HAVING COALESCE(MAX(p.annee_exercice), 0) <= ?
            ORDER BY i.id_compte_immo ASC, i.id_immo ASC;
            """,
            (annee,),
        ).fetchall()

        eligibles = []
        for r in rows:
            val = arrondir_decimal(r["valeur_origine"])
            cum = arrondir_decimal(r["amort_cumule"])
            if sont_equilibres(val, cum):
                eligibles.append(dict(r))

        if not eligibles:
            return {
                "annee": annee,
                "a_sortir": False,
                "date_op": f"31/12/{annee}",
                "libelle": f"Sortie des immobilisations totalement amorties ({annee})",
                "total_sortie": 0.0,
                "lignes_ecriture": [],
                "detail_immobilisations": [],
                "comptes_manquants": [],
            }

        plan_map = {
            r["id_compte"]: r["libelle"]
            for r in conn.execute(
                "SELECT id_compte, libelle FROM plan_de_comptes WHERE annee = ?;",
                (annee,),
            ).fetchall()
        }

        tot_debit_28: dict[str, Decimal] = {}
        tot_credit_21: dict[str, Decimal] = {}
        total_global = ZERO_DECIMAL

        for im in eligibles:
            val = arrondir_decimal(im["valeur_origine"])
            c_28 = str(im["id_compte_amort"]).strip()
            c_21 = str(im["id_compte_immo"]).strip()
            tot_debit_28[c_28] = arrondir_decimal(
                tot_debit_28.get(c_28, ZERO_DECIMAL) + val
            )
            tot_credit_21[c_21] = arrondir_decimal(
                tot_credit_21.get(c_21, ZERO_DECIMAL) + val
            )
            total_global = arrondir_decimal(total_global + val)

        comptes_manquants: list[str] = []
        lignes_ecriture: list[dict] = []

        for c_28 in sorted(tot_debit_28.keys()):
            if c_28 not in plan_map:
                comptes_manquants.append(c_28)
            lignes_ecriture.append(
                {
                    "id_compte": c_28,
                    "libelle_compte": plan_map.get(c_28, "COMPTE MANQUANT AU PLAN"),
                    "debit": float(tot_debit_28[c_28]),
                    "credit": 0.0,
                }
            )
        for c_21 in sorted(tot_credit_21.keys()):
            if c_21 not in plan_map:
                comptes_manquants.append(c_21)
            lignes_ecriture.append(
                {
                    "id_compte": c_21,
                    "libelle_compte": plan_map.get(c_21, "COMPTE MANQUANT AU PLAN"),
                    "debit": 0.0,
                    "credit": float(tot_credit_21[c_21]),
                }
            )

        return {
            "annee": annee,
            "a_sortir": True,
            "date_op": f"31/12/{annee}",
            "libelle": f"Sortie des immobilisations totalement amorties ({annee})",
            "total_sortie": float(total_global),
            "lignes_ecriture": lignes_ecriture,
            "detail_immobilisations": eligibles,
            "comptes_manquants": sorted(set(comptes_manquants)),
        }
    finally:
        conn.close()


def comptabiliser_sortie_immos_amorties(annee: int) -> tuple[bool, str, int | None]:
    """Passe en comptabilité (COURANTE) la sortie du bilan des immobilisations totalement amorties."""
    if exercice_est_cloture(annee):
        return False, f"REFUS : L'exercice {annee} est déjà clôturé.", None

    prep = preparer_ecriture_sortie_immos_amorties(annee)
    if not prep["a_sortir"]:
        return (
            False,
            f"Aucune immobilisation totalement amortie à sortir pour {annee}.",
            None,
        )

    if prep["comptes_manquants"]:
        return (
            False,
            f"Impossible de sortir : compte(s) absent(s) du plan {annee} : {', '.join(prep['comptes_manquants'])}.",
            None,
        )

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        num_piece = obtenir_prochain_num_piece(cursor, annee)
        cursor.execute(
            """
            INSERT INTO operations (
                annee, num_piece, date_op, libelle,
                commentaire, commentaire_important, type_op
            )
            VALUES (?, ?, ?, ?, ?, 0, 'COURANTE');
            """,
            (
                annee,
                num_piece,
                prep["date_op"],
                prep["libelle"],
                f"Sortie automatique de {len(prep['detail_immobilisations'])} immobilisation(s) totalement amortie(s).",
            ),
        )
        id_op = cursor.lastrowid

        for l in prep["lignes_ecriture"]:
            cursor.execute(
                """
                INSERT INTO mouvements (id_op, id_compte, debit, credit)
                VALUES (?, ?, ?, ?);
                """,
                (
                    id_op,
                    l["id_compte"],
                    arrondir_montant(l["debit"]),
                    arrondir_montant(l["credit"]),
                ),
            )

        for im in prep["detail_immobilisations"]:
            cursor.execute(
                """
                UPDATE immobilisations
                SET statut = 'SORTI',
                    date_sortie = ?,
                    motif_sortie = 'FIN_AMORTISSEMENT',
                    vnc_sortie = 0.0,
                    id_op_sortie = ?
                WHERE id_immo = ?;
                """,
                (prep["date_op"], id_op, int(im["id_immo"])),
            )

        conn.commit()
        return (
            True,
            f"Sortie comptabilisée (Pièce #{num_piece}, {len(prep['detail_immobilisations'])} bien(s), {prep['total_sortie']:.2f} €).",
            id_op,
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la sortie : {exc}", None
    finally:
        conn.close()


def preparer_sortie_immobilisation(
    id_immo: int,
    date_sortie: str,
    motif: str = "REBUT",
) -> tuple[bool, str, dict | None]:
    """Prépare la sortie en cours d'année d'une immobilisation (cession ou mise au rebut).

    Calcule :
      1. La dotation complémentaire prorata temporis PCG (base 360 jours) sur l'exercice de sortie.
      2. L'écriture de sortie du bilan : Débit 28xxx (cumul amort.) + Débit 67500 (VNC résiduelle) / Crédit 21xxx.
    """
    motif_clean = (motif or "REBUT").strip().upper()
    if motif_clean not in ("REBUT", "CESSION"):
        motif_clean = "REBUT"

    try:
        dt_sortie = datetime.strptime(str(date_sortie).strip(), "%d/%m/%Y")
    except ValueError:
        return False, "Date de sortie invalide (format attendu : JJ/MM/AAAA).", None

    annee_sortie = dt_sortie.year
    if exercice_est_cloture(annee_sortie):
        return (
            False,
            f"REFUS : L'exercice {annee_sortie} est clôturé.",
            None,
        )

    conn = get_connection()
    try:
        ex_row = conn.execute(
            "SELECT 1 FROM exercices WHERE annee = ?;", (annee_sortie,)
        ).fetchone()
        if not ex_row:
            return (
                False,
                f"L'exercice {annee_sortie} n'existe pas en base de données.",
                None,
            )

        immo = conn.execute(
            "SELECT * FROM immobilisations WHERE id_immo = ?;", (id_immo,)
        ).fetchone()
        if not immo:
            return False, f"Immobilisation #{id_immo} introuvable.", None
        if immo["statut"] == "SORTI":
            return (
                False,
                f"L'immobilisation '{immo['libelle']}' est déjà sortie ({immo['date_sortie']}).",
                None,
            )

        dt_acq = datetime.strptime(immo["date_acquisition"], "%d/%m/%Y")
        if dt_sortie < dt_acq:
            return (
                False,
                f"La date de sortie ({date_sortie}) ne peut pas être antérieure à l'acquisition ({immo['date_acquisition']}).",
                None,
            )

        plan = conn.execute(
            "SELECT * FROM amortissements_plan WHERE id_immo = ? ORDER BY annee_exercice ASC;",
            (id_immo,),
        ).fetchall()

        # Vérifie qu'aucune annuité postérieure à annee_sortie n'a déjà été comptabilisée
        for lp in plan:
            if int(lp["annee_exercice"]) > annee_sortie and lp["statut"] == "COMPTABILISE":
                return (
                    False,
                    f"Impossible : l'annuité {lp['annee_exercice']} a déjà été comptabilisée au journal.",
                    None,
                )

        val_orig = arrondir_decimal(immo["valeur_origine"])
        duree = int(immo["duree_annees"])
        annuite_pleine = (
            val_orig / Decimal(duree) if duree > 0 else ZERO_DECIMAL
        )

        # Cumul des amortissements déjà comptabilisés ou antérieurs avant (ou y compris) annee_sortie
        amort_avant = ZERO_DECIMAL
        ligne_annee_sortie = None
        for lp in plan:
            an_l = int(lp["annee_exercice"])
            if an_l == annee_sortie:
                ligne_annee_sortie = dict(lp)
            if an_l < annee_sortie:
                if lp["statut"] in ("COMPTABILISE", "ANTERIEUR"):
                    amort_avant = arrondir_decimal(
                        amort_avant + arrondir_decimal(lp["montant_annuite"])
                    )
            elif an_l == annee_sortie and lp["statut"] in ("COMPTABILISE", "ANTERIEUR"):
                amort_avant = arrondir_decimal(
                    amort_avant + arrondir_decimal(lp["montant_annuite"])
                )

        vnc_avant = arrondir_decimal(val_orig - amort_avant)
        if vnc_avant < ZERO_DECIMAL:
            vnc_avant = ZERO_DECIMAL

        # Dotation complémentaire prorata temporis PCG (base 360 j) si bien amortissable et année non comptabilisée
        dotation_comp = ZERO_DECIMAL
        if (
            duree > 0
            and vnc_avant > ZERO_DECIMAL
            and (
                ligne_annee_sortie is None
                or ligne_annee_sortie["statut"] == "A_COMPTABILISER"
            )
        ):
            j_s = min(dt_sortie.day, 30)
            if dt_acq.year == annee_sortie:
                j_a = min(dt_acq.day, 30)
                jours = (dt_sortie.month - dt_acq.month) * 30 + (j_s - j_a + 1)
            else:
                jours = (dt_sortie.month - 1) * 30 + j_s
            jours = max(0, min(360, jours))
            dotation_comp = arrondir_decimal(
                annuite_pleine * Decimal(jours) / Decimal(360)
            )
            if dotation_comp > vnc_avant:
                dotation_comp = vnc_avant

        amort_cumule_final = arrondir_decimal(amort_avant + dotation_comp)
        vnc_residuelle = arrondir_decimal(val_orig - amort_cumule_final)

        plan_map = {
            r["id_compte"]: r["libelle"]
            for r in conn.execute(
                "SELECT id_compte, libelle FROM plan_de_comptes WHERE annee = ?;",
                (annee_sortie,),
            ).fetchall()
        }

        c_immo = str(immo["id_compte_immo"]).strip()
        c_amort = str(immo["id_compte_amort"]).strip()
        c_dot = str(immo["id_compte_dotation"]).strip()
        c_vnc = COMPTE_VNC_CESSION

        comptes_manquants: list[str] = []
        lignes_dotation: list[dict] = []
        if dotation_comp > ZERO_DECIMAL:
            for c in (c_dot, c_amort):
                if c not in plan_map:
                    comptes_manquants.append(c)
            lignes_dotation = [
                {
                    "id_compte": c_dot,
                    "libelle_compte": plan_map.get(c_dot, "COMPTE MANQUANT AU PLAN"),
                    "debit": float(dotation_comp),
                    "credit": 0.0,
                },
                {
                    "id_compte": c_amort,
                    "libelle_compte": plan_map.get(c_amort, "COMPTE MANQUANT AU PLAN"),
                    "debit": 0.0,
                    "credit": float(dotation_comp),
                },
            ]

        lignes_sortie: list[dict] = []
        if amort_cumule_final > ZERO_DECIMAL:
            if c_amort not in plan_map:
                comptes_manquants.append(c_amort)
            lignes_sortie.append(
                {
                    "id_compte": c_amort,
                    "libelle_compte": plan_map.get(c_amort, "COMPTE MANQUANT AU PLAN"),
                    "debit": float(amort_cumule_final),
                    "credit": 0.0,
                }
            )
        if vnc_residuelle > ZERO_DECIMAL:
            if c_vnc not in plan_map:
                comptes_manquants.append(c_vnc)
            lignes_sortie.append(
                {
                    "id_compte": c_vnc,
                    "libelle_compte": plan_map.get(c_vnc, "COMPTE MANQUANT AU PLAN"),
                    "debit": float(vnc_residuelle),
                    "credit": 0.0,
                }
            )
        if c_immo not in plan_map:
            comptes_manquants.append(c_immo)
        lignes_sortie.append(
            {
                "id_compte": c_immo,
                "libelle_compte": plan_map.get(c_immo, "COMPTE MANQUANT AU PLAN"),
                "debit": 0.0,
                "credit": float(val_orig),
            }
        )

        return (
            True,
            "Préparation de sortie prête.",
            {
                "id_immo": int(immo["id_immo"]),
                "libelle": immo["libelle"],
                "annee_sortie": annee_sortie,
                "date_sortie": str(date_sortie).strip(),
                "motif": motif_clean,
                "valeur_origine": float(val_orig),
                "dotation_complementaire": float(dotation_comp),
                "amort_cumule_final": float(amort_cumule_final),
                "vnc_residuelle": float(vnc_residuelle),
                "lignes_dotation": lignes_dotation,
                "lignes_sortie": lignes_sortie,
                "comptes_manquants": sorted(set(comptes_manquants)),
            },
        )
    finally:
        conn.close()


def executer_sortie_immobilisation(
    id_immo: int,
    date_sortie: str,
    motif: str = "REBUT",
) -> tuple[bool, str, dict | None]:
    """Comptabilise la sortie en cours d'année (dotation complémentaire + sortie du bilan)."""
    ok_p, msg_p, prep = preparer_sortie_immobilisation(id_immo, date_sortie, motif)
    if not ok_p or not prep:
        return False, msg_p, None

    if prep["comptes_manquants"]:
        return (
            False,
            f"Impossible de comptabiliser : compte(s) absent(s) du plan {prep['annee_sortie']} : {', '.join(prep['comptes_manquants'])}.",
            None,
        )

    annee = prep["annee_sortie"]
    date_s = prep["date_sortie"]
    val_orig = arrondir_decimal(prep["valeur_origine"])
    dot_comp = arrondir_decimal(prep["dotation_complementaire"])

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")

        id_op_dot = None
        num_piece_dot = None
        if prep["lignes_dotation"]:
            num_piece_dot = obtenir_prochain_num_piece(cursor, annee)
            cursor.execute(
                """
                INSERT INTO operations (
                    annee, num_piece, date_op, libelle,
                    commentaire, commentaire_important, type_op
                )
                VALUES (?, ?, ?, ?, ?, 0, 'COURANTE');
                """,
                (
                    annee,
                    num_piece_dot,
                    date_s,
                    f"Dotation complémentaire sortie — {prep['libelle']}",
                    f"Prorata temporis PCG avant sortie ({prep['motif']}).",
                ),
            )
            id_op_dot = cursor.lastrowid
            for l in prep["lignes_dotation"]:
                cursor.execute(
                    """
                    INSERT INTO mouvements (id_op, id_compte, debit, credit)
                    VALUES (?, ?, ?, ?);
                    """,
                    (
                        id_op_dot,
                        l["id_compte"],
                        arrondir_montant(l["debit"]),
                        arrondir_montant(l["credit"]),
                    ),
                )

            # Met à jour (ou insère) la ligne de plan pour l'année de sortie
            row_an = cursor.execute(
                "SELECT id_ligne FROM amortissements_plan WHERE id_immo = ? AND annee_exercice = ?;",
                (id_immo, annee),
            ).fetchone()
            if row_an:
                cursor.execute(
                    """
                    UPDATE amortissements_plan
                    SET montant_annuite = ?, statut = 'COMPTABILISE', id_op = ?, est_manuel = 1
                    WHERE id_ligne = ?;
                    """,
                    (float(dot_comp), id_op_dot, int(row_an["id_ligne"])),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO amortissements_plan (
                        id_immo, annee_exercice, base_amortissable, montant_annuite,
                        amort_cumule, vnc_fin, statut, id_op, est_manuel
                    )
                    VALUES (?, ?, ?, ?, 0.0, 0.0, 'COMPTABILISE', ?, 1);
                    """,
                    (id_immo, annee, float(val_orig), float(dot_comp), id_op_dot),
                )

        # Marque toutes les annuités futures (> annee_sortie) en ANNULE (réversible si suppression de la pièce)
        cursor.execute(
            """
            UPDATE amortissements_plan
            SET statut = 'ANNULE'
            WHERE id_immo = ? AND annee_exercice > ? AND statut != 'COMPTABILISE';
            """,
            (id_immo, annee),
        )

        # Recalcule proprement cumul et VNC sur les lignes non annulées du plan
        lignes_rest = cursor.execute(
            "SELECT id_ligne, montant_annuite, statut FROM amortissements_plan WHERE id_immo = ? ORDER BY annee_exercice ASC;",
            (id_immo,),
        ).fetchall()
        cumul = ZERO_DECIMAL
        for lr in lignes_rest:
            if lr["statut"] == "ANNULE":
                cursor.execute(
                    "UPDATE amortissements_plan SET amort_cumule = ?, vnc_fin = 0.0 WHERE id_ligne = ?;",
                    (float(cumul), int(lr["id_ligne"])),
                )
            else:
                cumul = arrondir_decimal(cumul + arrondir_decimal(lr["montant_annuite"]))
                vnc = arrondir_decimal(val_orig - cumul)
                cursor.execute(
                    "UPDATE amortissements_plan SET amort_cumule = ?, vnc_fin = ? WHERE id_ligne = ?;",
                    (float(cumul), float(vnc), int(lr["id_ligne"])),
                )

        # Écriture de sortie du bilan (28xxx + 67500 / 21xxx)
        num_piece_sortie = obtenir_prochain_num_piece(cursor, annee)
        lib_motif = "Cession" if prep["motif"] == "CESSION" else "Mise au rebut"
        cursor.execute(
            """
            INSERT INTO operations (
                annee, num_piece, date_op, libelle,
                commentaire, commentaire_important, type_op
            )
            VALUES (?, ?, ?, ?, ?, 0, 'COURANTE');
            """,
            (
                annee,
                num_piece_sortie,
                date_s,
                f"Sortie immobilisation ({lib_motif}) — {prep['libelle']}",
                f"Amort. cumulés : {prep['amort_cumule_final']:.2f} € | VNC (67500) : {prep['vnc_residuelle']:.2f} €.",
            ),
        )
        id_op_sortie = cursor.lastrowid
        for l in prep["lignes_sortie"]:
            cursor.execute(
                """
                INSERT INTO mouvements (id_op, id_compte, debit, credit)
                VALUES (?, ?, ?, ?);
                """,
                (
                    id_op_sortie,
                    l["id_compte"],
                    arrondir_montant(l["debit"]),
                    arrondir_montant(l["credit"]),
                ),
            )

        cursor.execute(
            """
            UPDATE immobilisations
            SET statut = 'SORTI',
                date_sortie = ?,
                motif_sortie = ?,
                vnc_sortie = ?,
                id_op_sortie = ?
            WHERE id_immo = ?;
            """,
            (
                date_s,
                prep["motif"],
                prep["vnc_residuelle"],
                id_op_sortie,
                id_immo,
            ),
        )

        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "IMMOBILISATION",
            "SORTIE_IMMO",
            f"Sortie ({prep['motif']}) '{prep['libelle']}' le {date_s} (VNC {prep['vnc_residuelle']:.2f} €)",
            id_op=id_op_sortie,
        )
        pieces_txt = (
            f"Pièces #{num_piece_dot} (dotation) & #{num_piece_sortie} (sortie)"
            if num_piece_dot
            else f"Pièce #{num_piece_sortie} (sortie)"
        )
        return (
            True,
            f"Immobilisation '{prep['libelle']}' sortie le {date_s} ({pieces_txt}).",
            {
                "id_op_dotation": id_op_dot,
                "id_op_sortie": id_op_sortie,
                "num_piece_dotation": num_piece_dot,
                "num_piece_sortie": num_piece_sortie,
            },
        )
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la sortie : {exc}", None
    finally:
        conn.close()


def resynchroniser_plan_apres_suppression_operation(cursor, id_op: int) -> None:
    """Resynchronise plans et immobilisations lorsqu'une pièce d'amortissement ou de sortie est supprimée."""
    # 1. Annuités d'amortissement liées à id_op -> repassent en A_COMPTABILISER
    rows = cursor.execute(
        "SELECT DISTINCT id_immo FROM amortissements_plan WHERE id_op = ?;", (id_op,)
    ).fetchall()
    if rows:
        cursor.execute(
            """
            UPDATE amortissements_plan
            SET statut = 'A_COMPTABILISER', id_op = NULL
            WHERE id_op = ?;
            """,
            (id_op,),
        )
        for r in rows:
            _recalculer_statut_immobilisation(cursor, int(r["id_immo"]))

    # 2. Immobilisations dont la pièce de sortie correspond à id_op -> réouverture propre & restauration ANNULE
    rows_sorties = cursor.execute(
        "SELECT id_immo, valeur_origine FROM immobilisations WHERE id_op_sortie = ?;", (id_op,)
    ).fetchall()
    premier_ex = obtenir_premier_exercice_compta(cursor) if rows_sorties else None
    for r in rows_sorties:
        id_immo = int(r["id_immo"])
        val_orig = arrondir_decimal(r["valeur_origine"])
        cursor.execute(
            """
            UPDATE immobilisations
            SET statut = 'ACTIF',
                date_sortie = NULL,
                motif_sortie = '',
                vnc_sortie = 0.0,
                id_op_sortie = NULL
            WHERE id_immo = ?;
            """,
            (id_immo,),
        )
        # Restaure les lignes annulées lors de la sortie
        lignes_ann = cursor.execute(
            "SELECT id_ligne, annee_exercice FROM amortissements_plan WHERE id_immo = ? AND statut = 'ANNULE';",
            (id_immo,),
        ).fetchall()
        for la in lignes_ann:
            statut_rest = _statut_initial_ligne_plan(int(la["annee_exercice"]), premier_ex)
            cursor.execute(
                "UPDATE amortissements_plan SET statut = ? WHERE id_ligne = ?;",
                (statut_rest, int(la["id_ligne"])),
            )
        # Recalcule cumul et VNC sur l'ensemble du plan restauré
        lignes_all = cursor.execute(
            "SELECT id_ligne, montant_annuite FROM amortissements_plan WHERE id_immo = ? ORDER BY annee_exercice ASC;",
            (id_immo,),
        ).fetchall()
        cumul = ZERO_DECIMAL
        for la in lignes_all:
            cumul = arrondir_decimal(cumul + arrondir_decimal(la["montant_annuite"]))
            vnc = arrondir_decimal(val_orig - cumul)
            cursor.execute(
                "UPDATE amortissements_plan SET amort_cumule = ?, vnc_fin = ? WHERE id_ligne = ?;",
                (float(cumul), float(vnc), int(la["id_ligne"])),
            )
        _recalculer_statut_immobilisation(cursor, id_immo)


def controler_concordance_actif(annee: int) -> dict:
    """Compare le registre des immobilisations (IMO) avec la comptabilité (21xxx & 28xxx) à fin `annee`.

    - Comptes 21xxx (Brut) : somme des valeurs d'origine des biens acquis <= annee et non sortis <= annee
      vs solde comptable (Débit - Crédit) sur `annee` (OUVERTURE + COURANTE, hors CLOTURE).
    - Comptes 28xxx (Amort.) : somme des annuités COMPTABILISE/ANTERIEUR (annee_exercice <= annee)
      des biens non sortis <= annee vs solde comptable (Crédit - Débit) sur `annee`.
    """
    conn = get_connection()
    try:
        # 1. Soldes comptables 21xxx et 28xxx sur l'exercice `annee` (hors CLOTURE)
        rows_compta = conn.execute(
            """
            SELECT
                TRIM(m.id_compte) AS id_compte,
                COALESCE(SUM(m.debit), 0.0) AS tot_d,
                COALESCE(SUM(m.credit), 0.0) AS tot_c
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ?
              AND o.type_op != 'CLOTURE'
              AND (TRIM(m.id_compte) LIKE '21%' OR TRIM(m.id_compte) LIKE '28%')
            GROUP BY TRIM(m.id_compte);
            """,
            (annee,),
        ).fetchall()

        compta_21: dict[str, Decimal] = {}
        compta_28: dict[str, Decimal] = {}
        for r in rows_compta:
            cid = r["id_compte"]
            deb = arrondir_decimal(r["tot_d"])
            cred = arrondir_decimal(r["tot_c"])
            if cid.startswith("21"):
                compta_21[cid] = arrondir_decimal(deb - cred)
            elif cid.startswith("28"):
                compta_28[cid] = arrondir_decimal(cred - deb)

        # 2. Totaux du registre IMO présents au bilan au 31/12/`annee`
        rows_immos = conn.execute("SELECT * FROM immobilisations;").fetchall()
        imo_21: dict[str, Decimal] = {}
        imo_28: dict[str, Decimal] = {}
        immos_actives_fin_annee: list[int] = []

        for im in rows_immos:
            try:
                an_acq = datetime.strptime(im["date_acquisition"], "%d/%m/%Y").year
            except ValueError:
                continue
            if an_acq > annee:
                continue

            # Exclure si le bien est déjà sorti au plus tard sur `annee`
            if im["statut"] == "SORTI" and im["date_sortie"]:
                try:
                    an_sortie = datetime.strptime(im["date_sortie"], "%d/%m/%Y").year
                    if an_sortie <= annee:
                        continue
                except ValueError:
                    pass

            c_21 = str(im["id_compte_immo"]).strip()
            imo_21[c_21] = arrondir_decimal(
                imo_21.get(c_21, ZERO_DECIMAL) + arrondir_decimal(im["valeur_origine"])
            )
            immos_actives_fin_annee.append(int(im["id_immo"]))

        if immos_actives_fin_annee:
            placeholders = ",".join("?" for _ in immos_actives_fin_annee)
            rows_plan = conn.execute(
                f"""
                SELECT i.id_compte_amort, SUM(p.montant_annuite) AS tot_amort
                FROM amortissements_plan p
                INNER JOIN immobilisations i ON p.id_immo = i.id_immo
                WHERE p.id_immo IN ({placeholders})
                  AND p.annee_exercice <= ?
                  AND p.statut IN ('COMPTABILISE', 'ANTERIEUR')
                GROUP BY i.id_compte_amort;
                """,
                (*immos_actives_fin_annee, annee),
            ).fetchall()
            for rp in rows_plan:
                c_28 = str(rp["id_compte_amort"]).strip()
                imo_28[c_28] = arrondir_decimal(rp["tot_amort"] or 0.0)

        plan_map = {
            r["id_compte"]: r["libelle"]
            for r in conn.execute(
                "SELECT id_compte, libelle FROM plan_de_comptes WHERE annee = ?;",
                (annee,),
            ).fetchall()
        }

        lignes_21: list[dict] = []
        tot_imo_21 = ZERO_DECIMAL
        tot_compta_21 = ZERO_DECIMAL
        for cid in sorted(set(imo_21.keys()) | set(compta_21.keys())):
            m_imo = imo_21.get(cid, ZERO_DECIMAL)
            m_cpt = compta_21.get(cid, ZERO_DECIMAL)
            ecart = arrondir_decimal(m_imo - m_cpt)
            tot_imo_21 = arrondir_decimal(tot_imo_21 + m_imo)
            tot_compta_21 = arrondir_decimal(tot_compta_21 + m_cpt)
            lignes_21.append(
                {
                    "id_compte": cid,
                    "libelle": plan_map.get(cid, ""),
                    "montant_imo": float(m_imo),
                    "montant_compta": float(m_cpt),
                    "ecart": float(ecart),
                    "est_conforme": sont_equilibres(m_imo, m_cpt),
                }
            )

        lignes_28: list[dict] = []
        tot_imo_28 = ZERO_DECIMAL
        tot_compta_28 = ZERO_DECIMAL
        for cid in sorted(set(imo_28.keys()) | set(compta_28.keys())):
            m_imo = imo_28.get(cid, ZERO_DECIMAL)
            m_cpt = compta_28.get(cid, ZERO_DECIMAL)
            ecart = arrondir_decimal(m_imo - m_cpt)
            tot_imo_28 = arrondir_decimal(tot_imo_28 + m_imo)
            tot_compta_28 = arrondir_decimal(tot_compta_28 + m_cpt)
            lignes_28.append(
                {
                    "id_compte": cid,
                    "libelle": plan_map.get(cid, ""),
                    "montant_imo": float(m_imo),
                    "montant_compta": float(m_cpt),
                    "ecart": float(ecart),
                    "est_conforme": sont_equilibres(m_imo, m_cpt),
                }
            )

        toutes_conformes = all(l["est_conforme"] for l in lignes_21) and all(
            l["est_conforme"] for l in lignes_28
        )
        return {
            "annee": annee,
            "lignes_21": lignes_21,
            "lignes_28": lignes_28,
            "total_imo_21": float(tot_imo_21),
            "total_compta_21": float(tot_compta_21),
            "ecart_21": float(arrondir_decimal(tot_imo_21 - tot_compta_21)),
            "total_imo_28": float(tot_imo_28),
            "total_compta_28": float(tot_compta_28),
            "ecart_28": float(arrondir_decimal(tot_imo_28 - tot_compta_28)),
            "est_conforme_global": toutes_conformes,
        }
    finally:
        conn.close()


def extraire_acquisitions_immo_operation(id_op: int) -> list[dict]:
    """Détecte les lignes débitant un compte 21xxx sur une opération COURANTE du Journal.

    Ignore les opérations OUVERTURE [AN] et CLOTURE, ainsi que les pièces déjà liées
    à une fiche immobilisation (id_op_acquisition == id_op).
    """
    conn = get_connection()
    try:
        op = conn.execute(
            "SELECT id_op, annee, date_op, libelle, type_op FROM operations WHERE id_op = ?;",
            (id_op,),
        ).fetchone()
        if not op or op["type_op"] != "COURANTE":
            return []

        deja_lie = conn.execute(
            "SELECT 1 FROM immobilisations WHERE id_op_acquisition = ?;",
            (id_op,),
        ).fetchone()
        if deja_lie:
            return []

        rows = conn.execute(
            """
            SELECT TRIM(id_compte) AS id_compte, debit
            FROM mouvements
            WHERE id_op = ?
              AND TRIM(id_compte) LIKE '21%'
              AND length(TRIM(id_compte)) = 5
              AND debit > 0.004
            ORDER BY id_mouvement ASC;
            """,
            (id_op,),
        ).fetchall()

        return [
            {
                "id_op_acquisition": int(op["id_op"]),
                "date_acquisition": op["date_op"],
                "libelle": op["libelle"],
                "id_compte_immo": r["id_compte"],
                "valeur_origine": float(arrondir_decimal(r["debit"])),
            }
            for r in rows
        ]
    finally:
        conn.close()
