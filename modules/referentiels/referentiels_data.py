"""Export, import à chaud (Pack XML) et sauvegarde mensuelle des référentiels COMDE.

Sépare les données référentielles durables (Plan de comptes, Tiers, Banques/Caisses,
Abonnements & plans pluriannuels, Budget type, Immobilisations, Configs XML métier)
du moteur transactionnel (journal, relevés OFX, rapprochements, clôtures).

Toutes les relations sont sérialisées par clés métier naturelles (jamais d'IDs
AUTOINCREMENT) afin de permettre un chargement à chaud sûr entre DEV, TEST et PROD.
"""

import os
import xml.etree.ElementTree as ET
from datetime import datetime

import core.bdd as bdd
import core.session as session
from modules.comptabilite.abonnements_data import (
    _enregistrer_lignes_abonnement,
    _parser_montant_xml,
    _resoudre_ou_creer_partenaire_par_nom,
    generer_echeances_exercice,
    obtenir_premier_exercice_non_cloture,
)
from utils.montants import arrondir_montant

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_DIR = os.path.join(BASE_DIR, "config")

# Ordre strict des dépendances pour l'import atomique
BLOCS_REFERENTIELS: list[tuple[str, str]] = [
    ("plan_de_comptes", "Plan de comptes (exercice actif)"),
    ("tiers", "Base Tiers (classe 4 & répertoire élargi)"),
    ("banques", "Comptes bancaires, Caisses & liaisons"),
    ("abonnements", "Abonnements, multi-lignes & plans pluriannuels"),
    ("budget_modele", "Budget prévisionnel (modèle mensuel type)"),
    ("immobilisations", "Immobilisations corporelles & amortissements"),
    ("configs_xml", "Configurations XML (Enveloppes, TDB, Mapping immo)"),
]

BLOCS_CODES_VALIDES = [code for code, _ in BLOCS_REFERENTIELS]

FICHIERS_CONFIG_METIER: tuple[str, ...] = (
    "enveloppes_livret.xml",
    "tableau_bord.xml",
    "mapping_amortissements.xml",
)


def obtenir_dossier_sav_referentiels() -> str:
    """Retourne le chemin absolu du dossier data/SAV_Referentiels/."""
    return os.path.join(bdd.DATA_DIR, "SAV_Referentiels")


def _normaliser_blocs(blocs: list[str] | set[str] | None) -> list[str]:
    """Filtre et ordonne les blocs selon l'ordre strict des dépendances."""
    if blocs is None:
        return list(BLOCS_CODES_VALIDES)
    demandes = set(blocs)
    return [c for c in BLOCS_CODES_VALIDES if c in demandes]


def obtenir_compteurs_referentiels_bdd(annee: int | None = None) -> dict[str, int]:
    """Retourne le volume courant en BDD/config de chacun des 7 blocs référentiels."""
    ex = int(annee if annee is not None else session.obtenir_exercice_actif())
    compteurs = {code: 0 for code in BLOCS_CODES_VALIDES}

    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        compteurs["plan_de_comptes"] = int(
            cur.execute(
                "SELECT COUNT(*) FROM plan_de_comptes WHERE annee = ?;", (ex,)
            ).fetchone()[0]
        )
        nb_t_cl4 = int(cur.execute("SELECT COUNT(*) FROM tiers;").fetchone()[0])
        nb_t_rep = int(
            cur.execute(
                "SELECT COUNT(*) FROM repertoire_tiers WHERE est_divers = 0;"
            ).fetchone()[0]
        )
        compteurs["tiers"] = max(nb_t_cl4, nb_t_rep)
        compteurs["banques"] = int(
            cur.execute("SELECT COUNT(*) FROM comptes_bancaires;").fetchone()[0]
        )
        compteurs["abonnements"] = int(
            cur.execute("SELECT COUNT(*) FROM abonnements;").fetchone()[0]
        )
        compteurs["budget_modele"] = int(
            cur.execute(
                "SELECT COUNT(*) FROM budget_lignes WHERE annee = ? AND mois = 0;",
                (ex,),
            ).fetchone()[0]
        )
        compteurs["immobilisations"] = int(
            cur.execute("SELECT COUNT(*) FROM immobilisations;").fetchone()[0]
        )

    compteurs["configs_xml"] = sum(
        1
        for nom in FICHIERS_CONFIG_METIER
        if os.path.isfile(os.path.join(CONFIG_DIR, nom))
    )
    return compteurs


# ==============================================================================
# EXPORT PACK XML
# ==============================================================================


def exporter_pack_referentiels(
    chemin_xml: str,
    blocs: list[str] | set[str] | None = None,
    annee: int | None = None,
    enregistrer_dans_audit: bool = True,
) -> tuple[bool, str, dict | None]:
    """Exporte les blocs référentiels sélectionnés dans un fichier Pack XML unique."""
    blocs_actifs = _normaliser_blocs(blocs)
    if not blocs_actifs:
        return False, "Aucun bloc référentiel sélectionné pour l'export.", None

    ex = int(annee if annee is not None else session.obtenir_exercice_actif())
    horodatage = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    root = ET.Element("pack_referentiels", {"version": "1"})
    el_meta = ET.SubElement(root, "meta")
    ET.SubElement(el_meta, "date_export").text = horodatage
    ET.SubElement(el_meta, "exercice_source").text = str(ex)
    ET.SubElement(el_meta, "blocs").text = ",".join(blocs_actifs)

    stats: dict[str, int] = {}

    try:
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()

            # 1. Plan de comptes
            if "plan_de_comptes" in blocs_actifs:
                el_plan = ET.SubElement(root, "plan_de_comptes")
                rows = cur.execute(
                    """
                    SELECT id_compte, ancien_compte, libelle, compte_parent,
                           classe_pcg, description, est_racine, sens_naturel,
                           sens_force, est_budgetaire
                    FROM plan_de_comptes
                    WHERE annee = ?
                    ORDER BY LENGTH(id_compte) ASC, id_compte ASC;
                    """,
                    (ex,),
                ).fetchall()
                for r in rows:
                    ET.SubElement(
                        el_plan,
                        "compte",
                        {
                            "id": str(r["id_compte"]),
                            "libelle": str(r["libelle"] or ""),
                            "parent": str(r["compte_parent"] or ""),
                            "classe": str(int(r["classe_pcg"])),
                            "est_racine": str(int(r["est_racine"])),
                            "sens": str(r["sens_naturel"] or "D"),
                            "sens_force": str(int(r["sens_force"] or 0)),
                            "ancien_compte": str(r["ancien_compte"] or ""),
                            "description": str(r["description"] or ""),
                            "est_budgetaire": str(int(r["est_budgetaire"] or 0)),
                        },
                    )
                stats["plan_de_comptes"] = len(rows)

            # 2. Base Tiers (cl. 4 + répertoire élargi)
            if "tiers" in blocs_actifs:
                el_tiers = ET.SubElement(root, "tiers")
                el_cl4 = ET.SubElement(el_tiers, "auxiliaires_cl4")
                rows_cl4 = cur.execute(
                    """
                    SELECT id_tiers, type_tiers, nom, adresse, telephone,
                           email, iban, notes, delai_paiement_jours, actif
                    FROM tiers
                    ORDER BY id_tiers ASC;
                    """
                ).fetchall()
                for r in rows_cl4:
                    ET.SubElement(
                        el_cl4,
                        "tiers_cl4",
                        {
                            "id_tiers": str(r["id_tiers"]),
                            "type_tiers": str(r["type_tiers"] or "AUTRE"),
                            "nom": str(r["nom"] or ""),
                            "adresse": str(r["adresse"] or ""),
                            "telephone": str(r["telephone"] or ""),
                            "email": str(r["email"] or ""),
                            "iban": str(r["iban"] or ""),
                            "notes": str(r["notes"] or ""),
                            "delai_paiement_jours": str(int(r["delai_paiement_jours"] or 30)),
                            "actif": str(int(r["actif"] if r["actif"] is not None else 1)),
                        },
                    )

                el_rep = ET.SubElement(el_tiers, "repertoire")
                rows_rep = cur.execute(
                    """
                    SELECT nom, id_tiers_cl4, actif
                    FROM repertoire_tiers
                    WHERE est_divers = 0
                    ORDER BY nom ASC;
                    """
                ).fetchall()
                for r in rows_rep:
                    ET.SubElement(
                        el_rep,
                        "partenaire",
                        {
                            "nom": str(r["nom"] or ""),
                            "id_tiers_cl4": str(r["id_tiers_cl4"] or ""),
                            "actif": str(int(r["actif"] if r["actif"] is not None else 1)),
                        },
                    )
                stats["tiers"] = len(rows_cl4) + len(rows_rep)

            # 3. Comptes bancaires, Caisses & liaisons
            if "banques" in blocs_actifs:
                el_bnq = ET.SubElement(root, "banques")
                rows_b = cur.execute(
                    """
                    SELECT id_compte_banque, nom_banque, libelle, iban, bic,
                           code_banque_ofx, numero_compte_ofx, solde_initial,
                           actif, est_principal, type_compte
                    FROM comptes_bancaires
                    ORDER BY id_compte_banque ASC;
                    """
                ).fetchall()
                for rb in rows_b:
                    el_cb = ET.SubElement(
                        el_bnq,
                        "compte_bancaire",
                        {
                            "nom_banque": str(rb["nom_banque"] or ""),
                            "libelle": str(rb["libelle"] or ""),
                            "iban": str(rb["iban"] or ""),
                            "bic": str(rb["bic"] or ""),
                            "code_banque_ofx": str(rb["code_banque_ofx"] or ""),
                            "numero_compte_ofx": str(rb["numero_compte_ofx"] or ""),
                            "solde_initial": f"{arrondir_montant(rb['solde_initial']):.2f}",
                            "actif": str(int(rb["actif"] if rb["actif"] is not None else 1)),
                            "est_principal": str(int(rb["est_principal"] or 0)),
                            "type_compte": str(rb["type_compte"] or "BANQUE"),
                        },
                    )
                    rows_l = cur.execute(
                        """
                        SELECT id_compte
                        FROM comptes_bancaires_liaisons
                        WHERE id_compte_banque = ?
                        ORDER BY id_compte ASC;
                        """,
                        (int(rb["id_compte_banque"]),),
                    ).fetchall()
                    for rl in rows_l:
                        ET.SubElement(
                            el_cb, "liaison", {"id_compte": str(rl["id_compte"])}
                        )
                stats["banques"] = len(rows_b)

            # 4. Abonnements, multi-lignes & plans pluriannuels
            if "abonnements" in blocs_actifs:
                el_abos = ET.SubElement(root, "abonnements")
                rows_a = cur.execute(
                    """
                    SELECT a.*, rt.nom AS nom_partenaire
                    FROM abonnements a
                    LEFT JOIN repertoire_tiers rt ON a.id_partenaire = rt.id_partenaire
                    ORDER BY a.libelle ASC, a.id_abonnement ASC;
                    """
                ).fetchall()
                for ra in rows_a:
                    id_a = int(ra["id_abonnement"])
                    el_a = ET.SubElement(
                        el_abos,
                        "abonnement",
                        {
                            "libelle": str(ra["libelle"] or ""),
                            "date_debut": str(ra["date_debut"] or ""),
                            "date_fin": str(ra["date_fin"] or ""),
                            "jour_prelevement": str(int(ra["jour_prelevement"] or 1)),
                            "montant": f"{arrondir_montant(ra['montant']):.2f}",
                            "compte_debit": str(ra["compte_debit"] or ""),
                            "compte_credit": str(ra["compte_credit"] or ""),
                            "moyen_paiement": str(ra["moyen_paiement"] or "Prélèvement"),
                            "actif": str(int(ra["actif"] if ra["actif"] is not None else 1)),
                            "partenaire": str(ra["nom_partenaire"] or ""),
                            "commentaire": str(ra["commentaire"] or ""),
                        },
                    )
                    # Lignes modèle multi-lignes
                    rows_ml = cur.execute(
                        """
                        SELECT ordre, id_compte, debit, credit
                        FROM abonnements_lignes
                        WHERE id_abonnement = ?
                        ORDER BY ordre ASC, id_ligne ASC;
                        """,
                        (id_a,),
                    ).fetchall()
                    if rows_ml:
                        el_ml = ET.SubElement(el_a, "lignes_modele")
                        for rml in rows_ml:
                            ET.SubElement(
                                el_ml,
                                "ligne",
                                {
                                    "ordre": str(int(rml["ordre"])),
                                    "compte": str(rml["id_compte"]),
                                    "debit": f"{arrondir_montant(rml['debit']):.2f}",
                                    "credit": f"{arrondir_montant(rml['credit']):.2f}",
                                },
                            )

                    # Plan pluriannuel (tableaux d'amortissement, etc.)
                    rows_pl = cur.execute(
                        """
                        SELECT annee, mois, date_echeance, libelle, ordre,
                               id_compte, debit, credit
                        FROM abonnements_plan_pluriannuel
                        WHERE id_abonnement = ?
                        ORDER BY annee ASC, mois ASC, ordre ASC, id_plan_ligne ASC;
                        """,
                        (id_a,),
                    ).fetchall()
                    if rows_pl:
                        el_pl = ET.SubElement(el_a, "plan_pluriannuel")
                        groupes: dict[tuple[int, int], tuple[str, str, list]] = {}
                        for rpl in rows_pl:
                            cle = (int(rpl["annee"]), int(rpl["mois"]))
                            if cle not in groupes:
                                groupes[cle] = (
                                    str(rpl["date_echeance"]),
                                    str(rpl["libelle"] or ""),
                                    [],
                                )
                            groupes[cle][2].append(rpl)
                        for (an_p, m_p), (dt_p, lib_p, lgs) in sorted(groupes.items()):
                            attrs_e = {"date": dt_p}
                            if lib_p:
                                attrs_e["libelle"] = lib_p
                            el_ep = ET.SubElement(el_pl, "echeance", attrs_e)
                            for rpl in lgs:
                                ET.SubElement(
                                    el_ep,
                                    "ligne",
                                    {
                                        "compte": str(rpl["id_compte"]),
                                        "debit": f"{arrondir_montant(rpl['debit']):.2f}",
                                        "credit": f"{arrondir_montant(rpl['credit']):.2f}",
                                    },
                                )
                stats["abonnements"] = len(rows_a)

            # 5. Budget prévisionnel (modèle mensuel type mois = 0)
            if "budget_modele" in blocs_actifs:
                el_bud = ET.SubElement(root, "budget_modele")
                rows_bud = cur.execute(
                    """
                    SELECT id_rubrique, id_compte, montant
                    FROM budget_lignes
                    WHERE annee = ? AND mois = 0
                    ORDER BY id_rubrique ASC, id_compte ASC;
                    """,
                    (ex,),
                ).fetchall()
                for rb in rows_bud:
                    ET.SubElement(
                        el_bud,
                        "ligne_budget",
                        {
                            "id_rubrique": str(rb["id_rubrique"]),
                            "id_compte": str(rb["id_compte"]),
                            "montant": f"{arrondir_montant(rb['montant']):.2f}",
                        },
                    )
                stats["budget_modele"] = len(rows_bud)

            # 6. Immobilisations corporelles & plans d'amortissement
            if "immobilisations" in blocs_actifs:
                el_immos = ET.SubElement(root, "immobilisations")
                rows_i = cur.execute(
                    """
                    SELECT id_immo, libelle, id_compte_immo, id_compte_amort,
                           id_compte_dotation, date_acquisition, valeur_origine,
                           duree_annees, methode, statut, commentaire, date_creation,
                           date_sortie, motif_sortie, vnc_sortie
                    FROM immobilisations
                    ORDER BY date_acquisition ASC, libelle ASC;
                    """
                ).fetchall()
                for ri in rows_i:
                    id_i = int(ri["id_immo"])
                    el_i = ET.SubElement(
                        el_immos,
                        "immobilisation",
                        {
                            "libelle": str(ri["libelle"] or ""),
                            "id_compte_immo": str(ri["id_compte_immo"]),
                            "id_compte_amort": str(ri["id_compte_amort"]),
                            "id_compte_dotation": str(ri["id_compte_dotation"] or "68100"),
                            "date_acquisition": str(ri["date_acquisition"] or ""),
                            "valeur_origine": f"{arrondir_montant(ri['valeur_origine']):.2f}",
                            "duree_annees": str(int(ri["duree_annees"] or 0)),
                            "methode": str(ri["methode"] or "LINEAIRE_PCG"),
                            "statut": str(ri["statut"] or "ACTIF"),
                            "commentaire": str(ri["commentaire"] or ""),
                            "date_creation": str(ri["date_creation"] or horodatage),
                            "date_sortie": str(ri["date_sortie"] or ""),
                            "motif_sortie": str(ri["motif_sortie"] or ""),
                            "vnc_sortie": f"{arrondir_montant(ri['vnc_sortie'] or 0.0):.2f}",
                        },
                    )
                    rows_ap = cur.execute(
                        """
                        SELECT annee_exercice, base_amortissable, montant_annuite,
                               amort_cumule, vnc_fin, statut, est_manuel
                        FROM amortissements_plan
                        WHERE id_immo = ?
                        ORDER BY annee_exercice ASC;
                        """,
                        (id_i,),
                    ).fetchall()
                    for rap in rows_ap:
                        ET.SubElement(
                            el_i,
                            "annuite",
                            {
                                "annee_exercice": str(int(rap["annee_exercice"])),
                                "base_amortissable": f"{arrondir_montant(rap['base_amortissable']):.2f}",
                                "montant_annuite": f"{arrondir_montant(rap['montant_annuite']):.2f}",
                                "amort_cumule": f"{arrondir_montant(rap['amort_cumule']):.2f}",
                                "vnc_fin": f"{arrondir_montant(rap['vnc_fin']):.2f}",
                                "statut": str(rap["statut"] or "A_COMPTABILISER"),
                                "est_manuel": str(int(rap["est_manuel"] or 0)),
                            },
                        )
                stats["immobilisations"] = len(rows_i)

        # 7. Configurations XML métier
        if "configs_xml" in blocs_actifs:
            el_cfgs = ET.SubElement(root, "configs_xml")
            nb_cfg = 0
            for nom_fic in FICHIERS_CONFIG_METIER:
                chemin_src = os.path.join(CONFIG_DIR, nom_fic)
                if os.path.isfile(chemin_src):
                    with open(chemin_src, "r", encoding="utf-8") as f_cfg:
                        contenu = f_cfg.read()
                    el_c = ET.SubElement(el_cfgs, "fichier_config", {"nom": nom_fic})
                    el_c.text = contenu
                    nb_cfg += 1
            stats["configs_xml"] = nb_cfg

        # Écriture atomique du fichier Pack XML
        ET.indent(root, space="    ")
        dossier_dest = os.path.dirname(os.path.abspath(chemin_xml))
        if dossier_dest:
            os.makedirs(dossier_dest, exist_ok=True)
        chemin_tmp = f"{chemin_xml}.tmp"
        tree = ET.ElementTree(root)
        tree.write(chemin_tmp, encoding="utf-8", xml_declaration=True)
        os.replace(chemin_tmp, chemin_xml)

        if enregistrer_dans_audit:
            from modules.utilisateurs.utilisateurs_data import enregistrer_audit

            enregistrer_audit(
                "REFERENTIEL",
                "EXPORT_PACK_XML",
                f"Export Pack XML '{os.path.basename(chemin_xml)}' ({len(blocs_actifs)} bloc(s))",
            )

        return (
            True,
            f"Export Pack XML réussi : {os.path.basename(chemin_xml)} ({len(blocs_actifs)} bloc(s)).",
            {"chemin_xml": chemin_xml, "stats": stats, "blocs": blocs_actifs},
        )
    except Exception as exc:
        return False, f"Erreur lors de l'export des référentiels : {exc}", None


def sauvegarder_referentiels_mensuel(
    annee: int | None = None,
    forcer: bool = False,
    date_reference: datetime | None = None,
) -> tuple[bool, str, str | None]:
    """Assure la présence d'une sauvegarde mensuelle `referentiels_AAAA_MM.xml` dans SAV_Referentiels/.

    Appelé automatiquement à la fermeture de la dernière session (non bloquant).
    Si le fichier du mois courant existe déjà et `forcer=False`, aucune réécriture n'est faite.
    """
    dt_ref = date_reference or datetime.now()
    dossier = obtenir_dossier_sav_referentiels()
    nom_fic = f"referentiels_{dt_ref.year}_{dt_ref.month:02d}.xml"
    chemin = os.path.join(dossier, nom_fic)

    if not forcer and os.path.isfile(chemin):
        return (
            True,
            f"Sauvegarde mensuelle déjà présente ({nom_fic}).",
            chemin,
        )

    ok, msg, _ = exporter_pack_referentiels(
        chemin,
        blocs=BLOCS_CODES_VALIDES,
        annee=annee,
        enregistrer_dans_audit=forcer,
    )
    if ok:
        return True, f"Sauvegarde mensuelle des référentiels : {nom_fic}", chemin
    return False, msg, None


def lister_sauvegardes_referentiels() -> list[dict]:
    """Liste les Packs XML présents dans data/SAV_Referentiels/ du plus récent au plus ancien."""
    dossier = obtenir_dossier_sav_referentiels()
    if not os.path.isdir(dossier):
        return []
    fichiers = []
    for nom in os.listdir(dossier):
        if not nom.lower().endswith(".xml"):
            continue
        chemin = os.path.join(dossier, nom)
        if not os.path.isfile(chemin):
            continue
        st = os.stat(chemin)
        fichiers.append(
            {
                "nom": nom,
                "chemin": chemin,
                "taille_ko": round(st.st_size / 1024.0, 1),
                "date_modif": datetime.fromtimestamp(st.st_mtime).strftime(
                    "%d/%m/%Y %H:%M"
                ),
                "mtime": st.st_mtime,
            }
        )
    fichiers.sort(key=lambda x: x["mtime"], reverse=True)
    return fichiers


# ==============================================================================
# ANALYSE & IMPORT À CHAUD PACK XML
# ==============================================================================


def analyser_pack_referentiels(chemin_xml: str) -> tuple[bool, str, dict | None]:
    """Parse un fichier Pack XML et retourne le résumé des blocs disponibles sans modifier la BDD."""
    if not chemin_xml or not os.path.isfile(chemin_xml):
        return False, f"Fichier Pack XML introuvable : {chemin_xml}", None

    try:
        tree = ET.parse(chemin_xml)
        root = tree.getroot()
    except ET.ParseError as exc:
        return False, f"Fichier XML mal formé : {exc}", None
    except Exception as exc:
        return False, f"Impossible de lire le fichier XML : {exc}", None

    if root.tag != "pack_referentiels":
        return (
            False,
            f"Fichier non reconnu : balise racine '<{root.tag}>' (attendu '<pack_referentiels>').",
            None,
        )

    el_meta = root.find("meta")
    date_export = ""
    exercice_source = ""
    if el_meta is not None:
        date_export = (el_meta.findtext("date_export") or "").strip()
        exercice_source = (el_meta.findtext("exercice_source") or "").strip()

    blocs_presents: dict[str, int] = {}

    el_plan = root.find("plan_de_comptes")
    if el_plan is not None:
        blocs_presents["plan_de_comptes"] = len(el_plan.findall("compte"))

    el_tiers = root.find("tiers")
    if el_tiers is not None:
        n_cl4 = len(el_tiers.findall("./auxiliaires_cl4/tiers_cl4"))
        n_rep = len(el_tiers.findall("./repertoire/partenaire"))
        blocs_presents["tiers"] = n_cl4 + n_rep

    el_bnq = root.find("banques")
    if el_bnq is not None:
        blocs_presents["banques"] = len(el_bnq.findall("compte_bancaire"))

    el_abos = root.find("abonnements")
    if el_abos is not None:
        blocs_presents["abonnements"] = len(el_abos.findall("abonnement"))

    el_bud = root.find("budget_modele")
    if el_bud is not None:
        blocs_presents["budget_modele"] = len(el_bud.findall("ligne_budget"))

    el_immos = root.find("immobilisations")
    if el_immos is not None:
        blocs_presents["immobilisations"] = len(el_immos.findall("immobilisation"))

    el_cfgs = root.find("configs_xml")
    if el_cfgs is not None:
        blocs_presents["configs_xml"] = len(el_cfgs.findall("fichier_config"))

    if not blocs_presents:
        return False, "Le Pack XML ne contient aucun bloc référentiel exploitable.", None

    return (
        True,
        "Pack XML valide et prêt pour l'import à chaud.",
        {
            "chemin_xml": chemin_xml,
            "date_export": date_export,
            "exercice_source": exercice_source,
            "blocs_presents": blocs_presents,
        },
    )


def importer_pack_referentiels(
    chemin_xml: str,
    blocs: list[str] | set[str] | None = None,
    annee: int | None = None,
    mode_mise_a_jour: bool = False,
) -> tuple[bool, str, dict | None]:
    """Charge à chaud les blocs sélectionnés d'un Pack XML dans la BDD et les configs.

    - Respecte l'ordre strict des dépendances (Plan -> Tiers -> Banques -> Abonnements
      -> Budget type -> Immobilisations -> Configs XML).
    - Transaction atomique `BEGIN IMMEDIATE` pour la BDD ; les configs XML ne sont écrites
      qu'après commit réussi.
    - Mode Fusion par défaut (`mode_mise_a_jour=False`) : ajoute les éléments manquants
      sans jamais écraser les données ni les écritures existantes.
    """
    ex = int(annee if annee is not None else session.obtenir_exercice_actif())
    if bdd.exercice_est_cloture(ex):
        return False, f"REFUS : L'exercice {ex} est clôturé (lecture seule).", None

    ok_an, msg_an, resume = analyser_pack_referentiels(chemin_xml)
    if not ok_an or resume is None:
        return False, msg_an, None

    blocs_voulus = [
        b for b in _normaliser_blocs(blocs) if b in resume["blocs_presents"]
    ]
    if not blocs_voulus:
        return False, "Aucun bloc sélectionné n'est présent dans ce Pack XML.", None

    root = ET.parse(chemin_xml).getroot()
    bilan: dict[str, dict[str, int]] = {}
    configs_a_ecrire: list[tuple[str, str]] = []

    # Pré-validation des configs XML avant même d'ouvrir la transaction BDD
    if "configs_xml" in blocs_voulus:
        el_cfgs = root.find("configs_xml")
        if el_cfgs is not None:
            for el_c in el_cfgs.findall("fichier_config"):
                nom_f = os.path.basename((el_c.attrib.get("nom") or "").strip())
                if nom_f not in FICHIERS_CONFIG_METIER:
                    continue
                contenu = (el_c.text or "").strip()
                if not contenu:
                    continue
                try:
                    ET.fromstring(contenu)
                except ET.ParseError as exc:
                    return (
                        False,
                        f"Configuration XML '{nom_f}' invalide dans le Pack : {exc}",
                        None,
                    )
                configs_a_ecrire.append((nom_f, contenu + "\n"))

    with bdd.connexion_bdd() as conn:
        cur = conn.cursor()
        premier_ex_ouvert = obtenir_premier_exercice_non_cloture(conn=conn)
        exercices_ouverts = [
            int(r["annee"])
            for r in cur.execute(
                "SELECT annee FROM exercices WHERE est_cloture = 0 ORDER BY annee ASC;"
            ).fetchall()
        ]

        cur.execute("BEGIN IMMEDIATE;")
        try:
            # 1. Plan de comptes
            if "plan_de_comptes" in blocs_voulus:
                aj, maj, ign = 0, 0, 0
                el_plan = root.find("plan_de_comptes")
                comptes_nodes = sorted(
                    el_plan.findall("compte"),
                    key=lambda n: (len((n.attrib.get("id") or "").strip()), n.attrib.get("id") or ""),
                )
                for n in comptes_nodes:
                    cid = (n.attrib.get("id") or "").strip()
                    if not cid or not cid.isdigit() or not (1 <= len(cid) <= 5):
                        continue
                    parent = (n.attrib.get("parent") or "").strip() or None
                    if parent is not None:
                        p_ok = cur.execute(
                            "SELECT 1 FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
                            (parent, ex),
                        ).fetchone()
                        if not p_ok:
                            parent = None
                    existe = cur.execute(
                        "SELECT 1 FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
                        (cid, ex),
                    ).fetchone()
                    lib = (n.attrib.get("libelle") or cid).strip()
                    cl = int(n.attrib.get("classe") or cid[0])
                    est_rac = int(n.attrib.get("est_racine") or (len(cid) if len(cid) < 5 else 0))
                    sens = (n.attrib.get("sens") or "D").strip()
                    if sens not in ("D", "C", "A"):
                        sens = "D"
                    sens_f = int(n.attrib.get("sens_force") or 0)
                    anc = (n.attrib.get("ancien_compte") or "").strip() or None
                    desc = (n.attrib.get("description") or "").strip() or None
                    est_b = int(n.attrib.get("est_budgetaire") or 0)

                    if not existe:
                        cur.execute(
                            """
                            INSERT INTO plan_de_comptes
                            (id_compte, annee, ancien_compte, libelle, compte_parent,
                             classe_pcg, description, est_racine, sens_naturel, sens_force, est_budgetaire)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (cid, ex, anc, lib, parent, cl, desc, est_rac, sens, sens_f, est_b),
                        )
                        aj += 1
                    elif mode_mise_a_jour:
                        cur.execute(
                            """
                            UPDATE plan_de_comptes
                            SET libelle = ?, description = ?, sens_naturel = ?, sens_force = ?
                            WHERE id_compte = ? AND annee = ?;
                            """,
                            (lib, desc, sens, sens_f, cid, ex),
                        )
                        maj += 1
                    else:
                        ign += 1
                bilan["plan_de_comptes"] = {"ajoutes": aj, "maj": maj, "ignores": ign}

            # 2. Base Tiers (cl. 4 + répertoire élargi)
            if "tiers" in blocs_voulus:
                aj, maj, ign = 0, 0, 0
                el_tiers = root.find("tiers")
                for n in el_tiers.findall("./auxiliaires_cl4/tiers_cl4"):
                    tid = (n.attrib.get("id_tiers") or "").strip()
                    if len(tid) != 5 or not tid.startswith("4") or not tid.isdigit():
                        continue
                    existe = cur.execute(
                        "SELECT 1 FROM tiers WHERE id_tiers = ?;", (tid,)
                    ).fetchone()
                    vals = (
                        (n.attrib.get("type_tiers") or "AUTRE").strip(),
                        (n.attrib.get("nom") or tid).strip(),
                        (n.attrib.get("adresse") or "").strip(),
                        (n.attrib.get("telephone") or "").strip(),
                        (n.attrib.get("email") or "").strip(),
                        (n.attrib.get("iban") or "").strip(),
                        (n.attrib.get("notes") or "").strip(),
                        int(n.attrib.get("delai_paiement_jours") or 30),
                        int(n.attrib.get("actif") or 1),
                    )
                    if not existe:
                        cur.execute(
                            """
                            INSERT INTO tiers
                            (id_tiers, type_tiers, nom, adresse, telephone, email,
                             iban, notes, delai_paiement_jours, actif)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (tid, *vals),
                        )
                        aj += 1
                    elif mode_mise_a_jour:
                        cur.execute(
                            """
                            UPDATE tiers
                            SET type_tiers = ?, nom = ?, adresse = ?, telephone = ?, email = ?,
                                iban = ?, notes = ?, delai_paiement_jours = ?, actif = ?
                            WHERE id_tiers = ?;
                            """,
                            (*vals, tid),
                        )
                        maj += 1
                    else:
                        ign += 1

                for n in el_tiers.findall("./repertoire/partenaire"):
                    nom_p = (n.attrib.get("nom") or "").strip()
                    if not nom_p:
                        continue
                    tid_cl4 = (n.attrib.get("id_tiers_cl4") or "").strip() or None
                    if tid_cl4 is not None:
                        t_ok = cur.execute(
                            "SELECT 1 FROM tiers WHERE id_tiers = ?;", (tid_cl4,)
                        ).fetchone()
                        if not t_ok:
                            tid_cl4 = None
                    actif_p = int(n.attrib.get("actif") or 1)
                    existe_p = cur.execute(
                        "SELECT id_partenaire, est_divers FROM repertoire_tiers WHERE nom = ? COLLATE NOCASE;",
                        (nom_p,),
                    ).fetchone()
                    if not existe_p:
                        # Vérifie l'unicité de id_tiers_cl4
                        if tid_cl4 is not None:
                            dup_cl4 = cur.execute(
                                "SELECT 1 FROM repertoire_tiers WHERE id_tiers_cl4 = ?;",
                                (tid_cl4,),
                            ).fetchone()
                            if dup_cl4:
                                tid_cl4 = None
                        cur.execute(
                            """
                            INSERT INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
                            VALUES (?, ?, 0, ?);
                            """,
                            (nom_p, tid_cl4, actif_p),
                        )
                        aj += 1
                    elif mode_mise_a_jour and int(existe_p["est_divers"]) == 0:
                        cur.execute(
                            "UPDATE repertoire_tiers SET actif = ? WHERE id_partenaire = ?;",
                            (actif_p, int(existe_p["id_partenaire"])),
                        )
                        maj += 1
                    else:
                        ign += 1
                bilan["tiers"] = {"ajoutes": aj, "maj": maj, "ignores": ign}

            # 3. Banques, Caisses & liaisons
            if "banques" in blocs_voulus:
                aj, maj, ign = 0, 0, 0
                el_bnq = root.find("banques")
                a_deja_principal = (
                    cur.execute(
                        "SELECT 1 FROM comptes_bancaires WHERE est_principal = 1 LIMIT 1;"
                    ).fetchone()
                    is not None
                )
                for n in el_bnq.findall("compte_bancaire"):
                    iban = (n.attrib.get("iban") or "").strip()
                    if not iban:
                        continue
                    row_ex = cur.execute(
                        "SELECT id_compte_banque FROM comptes_bancaires WHERE iban = ?;",
                        (iban,),
                    ).fetchone()
                    nom_b = (n.attrib.get("nom_banque") or "Banque").strip()
                    lib_b = (n.attrib.get("libelle") or nom_b).strip()
                    bic_b = (n.attrib.get("bic") or "").strip()
                    cb_ofx = (n.attrib.get("code_banque_ofx") or "").strip()
                    nc_ofx = (n.attrib.get("numero_compte_ofx") or "").strip()
                    solde_i = arrondir_montant(_parser_montant_xml(n.attrib.get("solde_initial")))
                    actif_b = int(n.attrib.get("actif") or 1)
                    est_p = int(n.attrib.get("est_principal") or 0)
                    type_c = (n.attrib.get("type_compte") or "BANQUE").strip()
                    if type_c not in ("BANQUE", "CAISSE"):
                        type_c = "BANQUE"

                    if not row_ex:
                        est_p_eff = 1 if (est_p == 1 and not a_deja_principal) else 0
                        if est_p_eff == 1:
                            a_deja_principal = True
                        cur.execute(
                            """
                            INSERT INTO comptes_bancaires
                            (nom_banque, libelle, iban, bic, code_banque_ofx,
                             numero_compte_ofx, solde_initial, actif, est_principal, type_compte)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (nom_b, lib_b, iban, bic_b, cb_ofx, nc_ofx, solde_i, actif_b, est_p_eff, type_c),
                        )
                        id_cb = int(cur.lastrowid)
                        aj += 1
                    else:
                        id_cb = int(row_ex["id_compte_banque"])
                        if mode_mise_a_jour:
                            cur.execute(
                                """
                                UPDATE comptes_bancaires
                                SET nom_banque = ?, libelle = ?, bic = ?,
                                    code_banque_ofx = ?, numero_compte_ofx = ?, actif = ?
                                WHERE id_compte_banque = ?;
                                """,
                                (nom_b, lib_b, bic_b, cb_ofx, nc_ofx, actif_b, id_cb),
                            )
                            maj += 1
                        else:
                            ign += 1

                    # Liaisons comptables (toujours complétées en INSERT OR IGNORE)
                    for el_l in n.findall("liaison"):
                        cpt_l = (el_l.attrib.get("id_compte") or "").strip()
                        if len(cpt_l) == 5 and cpt_l.isdigit():
                            cur.execute(
                                """
                                INSERT OR IGNORE INTO comptes_bancaires_liaisons
                                (id_compte_banque, id_compte) VALUES (?, ?);
                                """,
                                (id_cb, cpt_l),
                            )
                bilan["banques"] = {"ajoutes": aj, "maj": maj, "ignores": ign}

            # 4. Abonnements, multi-lignes & plans pluriannuels
            if "abonnements" in blocs_voulus:
                aj, maj, ign = 0, 0, 0
                el_abos = root.find("abonnements")
                for n in el_abos.findall("abonnement"):
                    lib_a = (n.attrib.get("libelle") or "").strip()
                    dt_deb = (n.attrib.get("date_debut") or "").strip()
                    if not lib_a or not dt_deb:
                        continue
                    dt_fin = (n.attrib.get("date_fin") or "").strip() or None
                    jour_p = max(1, min(31, int(n.attrib.get("jour_prelevement") or 1)))
                    mnt_a = arrondir_montant(_parser_montant_xml(n.attrib.get("montant")))
                    cpt_d = (n.attrib.get("compte_debit") or "").strip()
                    cpt_c = (n.attrib.get("compte_credit") or "").strip()
                    if len(cpt_d) != 5 or len(cpt_c) != 5:
                        continue
                    mp_a = (n.attrib.get("moyen_paiement") or "Prélèvement").strip()
                    actif_a = int(n.attrib.get("actif") or 1)
                    comm_a = " ".join((n.attrib.get("commentaire") or "").split())
                    id_part = _resoudre_ou_creer_partenaire_par_nom(
                        cur, n.attrib.get("partenaire")
                    )

                    row_ex = cur.execute(
                        """
                        SELECT id_abonnement FROM abonnements
                        WHERE libelle = ? COLLATE NOCASE AND date_debut = ?
                        LIMIT 1;
                        """,
                        (lib_a, dt_deb),
                    ).fetchone()

                    if row_ex and not mode_mise_a_jour:
                        ign += 1
                        continue

                    if not row_ex:
                        cur.execute(
                            """
                            INSERT INTO abonnements
                            (libelle, date_debut, date_fin, jour_prelevement, montant,
                             compte_debit, compte_credit, moyen_paiement, actif, id_partenaire, commentaire)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (lib_a, dt_deb, dt_fin, jour_p, mnt_a, cpt_d, cpt_c, mp_a, actif_a, id_part, comm_a),
                        )
                        id_abo = int(cur.lastrowid)
                        mois_compta: set[tuple[int, int]] = set()
                        aj += 1
                    else:
                        id_abo = int(row_ex["id_abonnement"])
                        cur.execute(
                            """
                            UPDATE abonnements
                            SET date_fin = ?, jour_prelevement = ?, montant = ?,
                                compte_debit = ?, compte_credit = ?, moyen_paiement = ?,
                                actif = ?, id_partenaire = COALESCE(?, id_partenaire),
                                commentaire = CASE WHEN ? != '' THEN ? ELSE commentaire END
                            WHERE id_abonnement = ?;
                            """,
                            (dt_fin, jour_p, mnt_a, cpt_d, cpt_c, mp_a, actif_a, id_part, comm_a, comm_a, id_abo),
                        )
                        mois_compta = {
                            (int(r["annee"]), int(r["mois"]))
                            for r in cur.execute(
                                """
                                SELECT annee, mois FROM abonnements_echeances
                                WHERE id_abonnement = ? AND statut = 'COMPTABILISEE';
                                """,
                                (id_abo,),
                            ).fetchall()
                        }
                        if exercices_ouverts:
                            ph = ",".join("?" for _ in exercices_ouverts)
                            cur.execute(
                                f"""
                                DELETE FROM abonnements_echeances
                                WHERE id_abonnement = ? AND statut = 'A_VENIR'
                                  AND annee IN ({ph});
                                """,
                                (id_abo, *exercices_ouverts),
                            )
                        cur.execute(
                            "DELETE FROM abonnements_plan_pluriannuel WHERE id_abonnement = ?;",
                            (id_abo,),
                        )
                        maj += 1

                    # Lignes modèle multi-lignes
                    lignes_ml = []
                    for el_l in n.findall("./lignes_modele/ligne"):
                        cpt_l = (el_l.attrib.get("compte") or "").strip()
                        if len(cpt_l) == 5 and cpt_l.isdigit():
                            lignes_ml.append(
                                {
                                    "ordre": int(el_l.attrib.get("ordre") or len(lignes_ml)),
                                    "id_compte": cpt_l,
                                    "debit": arrondir_montant(_parser_montant_xml(el_l.attrib.get("debit"))),
                                    "credit": arrondir_montant(_parser_montant_xml(el_l.attrib.get("credit"))),
                                }
                            )
                    if lignes_ml:
                        _enregistrer_lignes_abonnement(cur, id_abo, lignes_ml)

                    # Plan pluriannuel (ignore les années < premier_ex_ouvert)
                    for el_ep in n.findall("./plan_pluriannuel/echeance"):
                        dt_ep = (el_ep.attrib.get("date") or "").strip()
                        try:
                            dt_obj = datetime.strptime(dt_ep, "%d/%m/%Y").date()
                        except ValueError:
                            continue
                        if dt_obj.year < premier_ex_ouvert:
                            continue
                        if (dt_obj.year, dt_obj.month) in mois_compta:
                            continue
                        lib_ep = (el_ep.attrib.get("libelle") or "").strip()
                        for ordre_ep, el_lp in enumerate(el_ep.findall("ligne")):
                            cpt_lp = (el_lp.attrib.get("compte") or "").strip()
                            if len(cpt_lp) == 5 and cpt_lp.isdigit():
                                cur.execute(
                                    """
                                    INSERT INTO abonnements_plan_pluriannuel
                                    (id_abonnement, annee, mois, date_echeance, libelle,
                                     ordre, id_compte, debit, credit)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                                    """,
                                    (
                                        id_abo,
                                        dt_obj.year,
                                        dt_obj.month,
                                        dt_ep,
                                        lib_ep,
                                        ordre_ep,
                                        cpt_lp,
                                        arrondir_montant(_parser_montant_xml(el_lp.attrib.get("debit"))),
                                        arrondir_montant(_parser_montant_xml(el_lp.attrib.get("credit"))),
                                    ),
                                )

                    # Génère les échéances sur tous les exercices ouverts
                    if actif_a == 1:
                        for ex_ouv in exercices_ouverts:
                            generer_echeances_exercice(id_abo, ex_ouv, conn=conn)
                bilan["abonnements"] = {"ajoutes": aj, "maj": maj, "ignores": ign}

            # 5. Budget prévisionnel (modèle mensuel type mois = 0)
            if "budget_modele" in blocs_voulus:
                aj, maj, ign = 0, 0, 0
                el_bud = root.find("budget_modele")
                for n in el_bud.findall("ligne_budget"):
                    rub = (n.attrib.get("id_rubrique") or "").strip()
                    cpt_b = (n.attrib.get("id_compte") or "").strip()
                    if not rub or len(cpt_b) != 5 or not cpt_b.isdigit():
                        continue
                    mnt_b = arrondir_montant(_parser_montant_xml(n.attrib.get("montant")))
                    existe_b = cur.execute(
                        """
                        SELECT id_budget_ligne FROM budget_lignes
                        WHERE annee = ? AND mois = 0 AND id_rubrique = ? AND id_compte = ?;
                        """,
                        (ex, rub, cpt_b),
                    ).fetchone()
                    if not existe_b:
                        cur.execute(
                            """
                            INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
                            VALUES (?, 0, ?, ?, ?);
                            """,
                            (ex, rub, cpt_b, mnt_b),
                        )
                        aj += 1
                    elif mode_mise_a_jour:
                        cur.execute(
                            "UPDATE budget_lignes SET montant = ? WHERE id_budget_ligne = ?;",
                            (mnt_b, int(existe_b["id_budget_ligne"])),
                        )
                        maj += 1
                    else:
                        ign += 1
                bilan["budget_modele"] = {"ajoutes": aj, "maj": maj, "ignores": ign}

            # 6. Immobilisations corporelles & plans d'amortissement
            if "immobilisations" in blocs_voulus:
                aj, maj, ign = 0, 0, 0
                el_immos = root.find("immobilisations")
                for n in el_immos.findall("immobilisation"):
                    lib_i = (n.attrib.get("libelle") or "").strip()
                    cpt_immo = (n.attrib.get("id_compte_immo") or "").strip()
                    cpt_am = (n.attrib.get("id_compte_amort") or "").strip()
                    cpt_dot = (n.attrib.get("id_compte_dotation") or "68100").strip()
                    dt_acq = (n.attrib.get("date_acquisition") or "").strip()
                    if not lib_i or len(cpt_immo) != 5 or len(cpt_am) != 5 or not dt_acq:
                        continue
                    val_orig = arrondir_montant(_parser_montant_xml(n.attrib.get("valeur_origine")))
                    if val_orig <= 0:
                        continue
                    duree = max(0, int(n.attrib.get("duree_annees") or 0))
                    methode = (n.attrib.get("methode") or "LINEAIRE_PCG").strip()
                    statut_i = (n.attrib.get("statut") or "ACTIF").strip()
                    if statut_i not in ("ACTIF", "AMORTI", "SORTI"):
                        statut_i = "ACTIF"
                    comm_i = (n.attrib.get("commentaire") or "").strip()
                    dt_crea = (
                        (n.attrib.get("date_creation") or "").strip()
                        or datetime.now().strftime("%d/%m/%Y %H:%M:%S")
                    )
                    dt_sort = (n.attrib.get("date_sortie") or "").strip() or None
                    motif_s = (n.attrib.get("motif_sortie") or "").strip()
                    vnc_s = arrondir_montant(_parser_montant_xml(n.attrib.get("vnc_sortie")))

                    existe_i = cur.execute(
                        """
                        SELECT id_immo FROM immobilisations
                        WHERE libelle = ? COLLATE NOCASE
                          AND id_compte_immo = ?
                          AND date_acquisition = ?
                        LIMIT 1;
                        """,
                        (lib_i, cpt_immo, dt_acq),
                    ).fetchone()
                    if existe_i:
                        ign += 1
                        continue

                    cur.execute(
                        """
                        INSERT INTO immobilisations
                        (libelle, id_compte_immo, id_compte_amort, id_compte_dotation,
                         date_acquisition, valeur_origine, duree_annees, methode, statut,
                         commentaire, date_creation, date_sortie, motif_sortie, vnc_sortie,
                         id_op_sortie, id_op_acquisition)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL);
                        """,
                        (
                            lib_i, cpt_immo, cpt_am, cpt_dot, dt_acq, val_orig,
                            duree, methode, statut_i, comm_i, dt_crea, dt_sort,
                            motif_s, vnc_s,
                        ),
                    )
                    id_immo = int(cur.lastrowid)
                    for el_an in n.findall("annuite"):
                        an_ex = int(el_an.attrib.get("annee_exercice") or ex)
                        st_an = (el_an.attrib.get("statut") or "A_COMPTABILISER").strip()
                        if st_an == "COMPTABILISE":
                            st_an = "ANTERIEUR" if an_ex < premier_ex_ouvert else "A_COMPTABILISER"
                        elif an_ex < premier_ex_ouvert and st_an == "A_COMPTABILISER":
                            st_an = "ANTERIEUR"
                        cur.execute(
                            """
                            INSERT OR IGNORE INTO amortissements_plan
                            (id_immo, annee_exercice, base_amortissable, montant_annuite,
                             amort_cumule, vnc_fin, statut, id_op, est_manuel)
                            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?);
                            """,
                            (
                                id_immo,
                                an_ex,
                                arrondir_montant(_parser_montant_xml(el_an.attrib.get("base_amortissable"))),
                                arrondir_montant(_parser_montant_xml(el_an.attrib.get("montant_annuite"))),
                                arrondir_montant(_parser_montant_xml(el_an.attrib.get("amort_cumule"))),
                                arrondir_montant(_parser_montant_xml(el_an.attrib.get("vnc_fin"))),
                                st_an,
                                int(el_an.attrib.get("est_manuel") or 0),
                            ),
                        )
                    aj += 1
                bilan["immobilisations"] = {"ajoutes": aj, "maj": maj, "ignores": ign}

            conn.commit()
        except Exception as exc:
            conn.rollback()
            return False, f"Import annulé (erreur atomique) : {exc}", None

    # 7. Écriture atomique des configs XML métier (uniquement après commit SQLite réussi)
    if "configs_xml" in blocs_voulus:
        aj_c = 0
        os.makedirs(CONFIG_DIR, exist_ok=True)
        for nom_f, contenu in configs_a_ecrire:
            cible = os.path.join(CONFIG_DIR, nom_f)
            tmp = f"{cible}.tmp"
            with open(tmp, "w", encoding="utf-8") as f_out:
                f_out.write(contenu)
            os.replace(tmp, cible)
            aj_c += 1
        bilan["configs_xml"] = {"ajoutes": aj_c, "maj": 0, "ignores": 0}

    total_aj = sum(v["ajoutes"] for v in bilan.values())
    total_maj = sum(v["maj"] for v in bilan.values())
    total_ign = sum(v["ignores"] for v in bilan.values())

    from modules.utilisateurs.utilisateurs_data import enregistrer_audit

    enregistrer_audit(
        "REFERENTIEL",
        "IMPORT_PACK_XML",
        f"Import Pack XML '{os.path.basename(chemin_xml)}' : "
        f"{total_aj} ajouté(s), {total_maj} mis à jour, {total_ign} ignoré(s) "
        f"({', '.join(blocs_voulus)})",
    )

    return (
        True,
        f"Import à chaud terminé : {total_aj} ajouté(s), {total_maj} mis à jour, {total_ign} ignoré(s).",
        {"bilan": bilan, "blocs_importes": blocs_voulus},
    )
