# === MORCEAU 1/3 : IMPORTS, XML & ROUTAGE ===
import curses
import os
import xml.etree.ElementTree as ET

import core.session as session
from core.bdd import (
    DEFAULT_PLAN_COMPTES_CSV,
    compter_comptes_fichier_csv,
    creer_exercice_si_absent,
    exporter_plan_de_comptes_csv,
    init_database,
    plan_de_comptes_est_initialise,
    reinitialiser_et_importer_csv,
    supprimer_exercice_si_vide,
    synchroniser_exercice_actif_bdd,
)
from core.bdd_security import (
    figer_hash_bdd,
    sauvegarder_et_figer_hash,
    verifier_integrite_bdd,
)
from core.cloud_backup import charger_config_cloud, executer_sauvegarde_cloud
from core.parametres import charger_parametres_locaux, executer_sauvegarde_usb
from core.verrou import (
    est_premiere_session_active,
    est_session_unique_active,
    promouvoir_derniere_session_active,
)
from core.version import est_environnement_prod, verifier_etat_prod
from ui.aide_ui import afficher_guide_utilisateur
from ui.analyse_ui.budget_ui import (
    afficher_budget_atterrissage,
    afficher_budget_controle_tresorerie,
    afficher_budget_decomposition_couches,
    afficher_budget_matrice_12_mois,
    afficher_budget_modele_type,
    afficher_budget_synthese_12_mois,
    afficher_budget_transferts,
    afficher_suivi_budget,
)
from ui.analyse_ui.financement_ui import (
    afficher_bilan,
    afficher_compte_resultat,
    afficher_tableau_financement,
)
from ui.analyse_ui.impot_revenu_ui import afficher_suivi_impot_revenu
from ui.analyse_ui.liasse_ui import afficher_edition_liasse_pdf
from ui.analyse_ui.tableau_bord_ui import afficher_tableau_bord
from ui.composants_ui import (
    EcranRaccourciGlobal,
    confirmer_action_popup,
    draw_header,
    safe_addstr,
    saisir_texte_utf8,
)
from ui.banque_ui.banques_menu import (
    afficher_etat_et_controle_rapprochement,
    afficher_gestion_comptes_bancaires,
    afficher_import_releve_ofx,
    afficher_rapprochement_bancaire,
)
from ui.banque_ui.enveloppes_ui import afficher_enveloppes_livret
from ui.comptabilite_ui.abonnements_ui import afficher_abonnements
from ui.comptabilite_ui.balance import afficher_balance_comptable
from ui.comptabilite_ui.grand_livre import afficher_grand_livre
from ui.comptabilite_ui.immobilisations_ui import afficher_immobilisations_corporelles
from ui.comptabilite_ui.journal_ecritures import formulaire_saisie_ecriture
from ui.ouverture_auto_ui import executer_traitements_ouverture_ui
from ui.referentiels_ui.referentiels_ui import afficher_referentiels
from modules.referentiels.referentiels_data import sauvegarder_referentiels_mensuel
from ui.debug_menu import (
    ArretLogicielSansSauvegarde,
    afficher_diagnostic_reste_releve_debug,
    afficher_etat_et_perimetre_banque_debug,
    afficher_verification_xml_analyse_debug,
    exiger_date_simulee_mode_test,
    formulaire_annuler_cloture_debug,
    formulaire_annuler_rapprochements_debug,
    formulaire_generer_budget_test_debug,
    formulaire_generer_ecritures_debug,
    formulaire_init_base_test_realiste_debug,
    formulaire_injecter_compte_banque_debug,
    formulaire_purge_totale_banque_debug,
    formulaire_purger_abonnements_debug,
    formulaire_purger_budget_debug,
    formulaire_reset_complet_tests_debug,
    formulaire_reset_echeances_abonnements_debug,
    formulaire_reset_usine_debug,
    formulaire_simuler_date_systeme_debug,
    formulaire_simuler_ouverture_debug,
    formulaire_vider_journal_debug,
    formulaire_vider_moyens_paiement_debug,
)
from ui.exercices_ui.cloture_menu import formulaire_cloture_exercice
from ui.exercices_ui.exercice_menu import (
    formulaire_changement_exercice,
    formulaire_des_initialisation_exercice,
    formulaire_initialisation_exercice,
)
from ui.plan_comptable_ui.menu_comptes import consulter_plan_de_comptes
from ui.tiers_ui.tiers_menu import (
    afficher_echeancier_tiers,
    afficher_gestion_tiers,
)
from ui.tiers_ui.tiers_suivi_ui import afficher_analyse_tiers
from modules.utilisateurs.utilisateurs_data import est_administrateur
from ui.utilisateurs_ui.corbeille_ecritures_ui import afficher_corbeille_ecritures
from ui.utilisateurs_ui.historique_modifs_ui import afficher_historique_modifications
from ui.utilisateurs_ui.utilisateurs_ui import (
    afficher_gestion_utilisateurs,
    afficher_journal_audit,
    ecran_authentification_demarrage,
)
from ui.configuration_ui.parametres_locaux_ui import (
    afficher_configuration_parametres_locaux,
)
from ui.configuration_ui.sauvegarde_ui import afficher_config_sauvegarde
from utils.explorateur import formulaire_importation_pivot, selectionner_fichier_balance

CONFIG_MENUS_PATH = os.path.join("config", "menus.xml")

ACTIONS_IMPLEMENTEES = {
    "JOURNAL_SAISIE",
    "GRAND_LIVRE",
    "BALANCE_GEN",
    "PLAN_CONSULTE",
    "DEBUG_GENERER",
    "DEBUG_VIDER",
    "DEBUG_ANNULER_CLOTURE",
    "DEBUG_PURGER_ABONNEMENTS",
    "DEBUG_RESET_ABONNEMENTS",
    "DEBUG_SIMULER_OUVERTURE",
    "DEBUG_SIMULER_DATE_SYSTEME",
    "DEBUG_BANQUE_ETAT",
    "DEBUG_BANQUE_DIAG",
    "DEBUG_BANQUE_RESET_RAPPRO",
    "DEBUG_BANQUE_PURGE_TOTALE",
    "DEBUG_BANQUE_VIDER_MP",
    "DEBUG_BANQUE_INJECTER_COMPTE",
    "DEBUG_PURGER_BUDGET",
    "DEBUG_GENERER_BUDGET",
    "DEBUG_VERIFIER_XML_ANALYSE",
    "DEBUG_INIT_BASE_TEST_REALISTE",
    "DEBUG_RESET_COMPLET_TESTS",
    "DEBUG_RESET_USINE",
    "DEBUG_IMPORT_PIVOT",
    "PLAN_EXPORT",
    "SUIVI_TIERS",
    "TIERS_ECHEANCIER",
    "TIERS_ANALYSE",
    "EXER_CLOTURE",
    "EXER_SELECTION",
    "EXER_INITIALISATION",
    "EXER_DESINIT",
    "BANQUE_COMPTES",
    "BANQUE_IMPORT",
    "BANQUE_RAPPRO",
    "BANQUE_CONTROLE",
    "ENVELOPPES_LIVRET",
    "ECRITURES_REC",
    "ACTIF_IMMO_CORP",
    "ANALYSE_FINANCEMENT",
    "ANALYSE_COMPTE_RESULTAT",
    "ANALYSE_BILAN",
    "BUDGET_MODELE_TYPE",
    "BUDGET_SYNTHESE_12M",
    "BUDGET_MATRICE_12M",
    "BUDGET_COUCHES",
    "SUIVI_BUDGET",
    "BUDGET_TRANSFERTS",
    "BUDGET_ATTERRISSAGE",
    "BUDGET_CONTROLE_TRESO",
    "TABLEAU_BORD",
    "ANALYSE_LIASSE_PDF",
    "ANALYSE_IMPOT_REVENU",
    "USR_GESTION",
    "USR_AUDIT",
    "AUDIT_SUPPR_ECRITURES",
    "AUDIT_MODIF_ECRITURES",
    "CONFIG_SAUVEGARDE",
    "CONFIG_PARAMETRES_LOCAUX",
    "CONFIG_REFERENTIELS",
}


ACTIONS_EN_DEVELOPPEMENT = set()


def init_colors():
    """Configure la palette graphique rétro de l'application."""
    if curses.has_colors():
        curses.start_color()
        curses.init_pair(1, curses.COLOR_WHITE, curses.COLOR_BLACK)
        curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_GREEN)
        curses.init_pair(3, curses.COLOR_CYAN, curses.COLOR_BLACK)
        curses.init_pair(4, curses.COLOR_YELLOW, curses.COLOR_BLACK)
        curses.init_pair(5, curses.COLOR_WHITE, curses.COLOR_RED)
        curses.init_pair(6, curses.COLOR_GREEN, curses.COLOR_BLACK)
        curses.init_pair(7, curses.COLOR_RED, curses.COLOR_BLACK)


def charger_arbre_menus_xml(chemin_xml=CONFIG_MENUS_PATH):
    """Charge et valide la structure hiérarchique des menus depuis le fichier XML."""
    if not os.path.exists(chemin_xml):
        raise FileNotFoundError(f"Fichier de configuration introuvable : {chemin_xml}")

    tree = ET.parse(chemin_xml)
    racine = tree.getroot()

    def parser_noeud(element):
        enfants = []
        for child in element:
            if child.tag in ("menu", "item"):
                noeud = {
                    "code": child.attrib.get("code", "").strip(),
                    "libelle": child.attrib.get("libelle", "Sans titre").strip(),
                    "action": child.attrib.get("action", None),
                    "enfants": parser_noeud(child) if child.tag == "menu" else [],
                }
                enfants.append(noeud)
        return sorted(enfants, key=lambda x: x["code"])

    return parser_noeud(racine)


def filtrer_arbre_menus_pour_utilisateur(arbre, est_admin: bool | None = None):
    """Filtre les entrées Debug (actions DEBUG_*) pour les comptes autres que 'admin'."""
    autorise_debug = est_administrateur() if est_admin is None else bool(est_admin)
    if autorise_debug:
        return arbre

    def _filtrer(noeuds):
        resultat = []
        for n in noeuds:
            act = n.get("action")
            if act:
                if not str(act).startswith("DEBUG_"):
                    resultat.append(dict(n))
            else:
                enfants_filtres = _filtrer(n.get("enfants", []))
                if enfants_filtres:
                    copie = dict(n)
                    copie["enfants"] = enfants_filtres
                    resultat.append(copie)
        return resultat

    return _filtrer(arbre)


def formulaire_exportation_plan_integre(stdscr, draw_header_fn):
    """Gère l'affichage Curses complet pour la sauvegarde du plan."""
    h, w = stdscr.getmaxyx()
    curses.curs_set(1)
    curses.echo()
    stdscr.clear()
    draw_header_fn(stdscr, "EXP", "SAUVEGARDE COMPLÈTE")
    stdscr.addstr(6, 4, "Nom du fichier (Laissez VIDE pour horodatage auto) :")
    stdscr.move(6, 56)

    nom = stdscr.getstr(6, 56, 30).decode("utf-8", errors="replace").strip()
    curses.noecho()
    curses.curs_set(0)

    nom_final = nom if nom else None
    ok, msg = exporter_plan_de_comptes_csv(nom_final)

    stdscr.clear()
    draw_header_fn(stdscr, "EXP", "RÉSULTAT DE L'EXPORTATION")
    attr = curses.color_pair(2) | curses.A_BOLD if ok else curses.A_REVERSE
    stdscr.addstr(h // 2, max(0, (w - len(msg)) // 2), msg, attr)
    stdscr.refresh()
    stdscr.getch()


def executer_routage_action(stdscr, action_key, h, w):
    """Registre d'actions explicite reliant les clés XML aux écrans Python."""
    if not action_key:
        return

    if str(action_key).startswith("DEBUG_") and not est_administrateur():
        stdscr.clear()
        draw_header(stdscr, "ERR", "ACCÈS RÉSERVÉ")
        msg_refus = "ACCÈS REFUSÉ : LES FONCTIONS DEBUG SONT RÉSERVÉES AU COMPTE 'admin'."
        safe_addstr(
            stdscr,
            h // 2,
            max(0, (w - len(msg_refus)) // 2),
            msg_refus,
            curses.color_pair(5) | curses.A_BOLD,
        )
        safe_addstr(
            stdscr,
            h - 2,
            2,
            "Pressez une touche pour revenir au menu...",
            curses.A_DIM,
        )
        stdscr.refresh()
        stdscr.getch()
        return

    REGISTRE_FONCTIONS = {
        "JOURNAL_SAISIE": lambda: formulaire_saisie_ecriture(stdscr, draw_header),
        "GRAND_LIVRE": lambda: afficher_grand_livre(stdscr, draw_header),
        "BALANCE_GEN": lambda: afficher_balance_comptable(stdscr, draw_header),
        "PLAN_CONSULTE": lambda: consulter_plan_de_comptes(stdscr, draw_header),
        "DEBUG_GENERER": lambda: formulaire_generer_ecritures_debug(
            stdscr, draw_header
        ),
        "DEBUG_VIDER": lambda: formulaire_vider_journal_debug(stdscr, draw_header),
        "DEBUG_ANNULER_CLOTURE": lambda: formulaire_annuler_cloture_debug(
            stdscr, draw_header
        ),
        "DEBUG_PURGER_ABONNEMENTS": lambda: formulaire_purger_abonnements_debug(
            stdscr, draw_header
        ),
        "DEBUG_RESET_ABONNEMENTS": lambda: formulaire_reset_echeances_abonnements_debug(
            stdscr, draw_header
        ),
        "DEBUG_SIMULER_OUVERTURE": lambda: formulaire_simuler_ouverture_debug(
            stdscr, draw_header
        ),
        "DEBUG_SIMULER_DATE_SYSTEME": lambda: formulaire_simuler_date_systeme_debug(
            stdscr, draw_header
        ),
        "DEBUG_BANQUE_ETAT": lambda: afficher_etat_et_perimetre_banque_debug(
            stdscr, draw_header
        ),
        "DEBUG_BANQUE_DIAG": lambda: afficher_diagnostic_reste_releve_debug(
            stdscr, draw_header
        ),
        "DEBUG_BANQUE_RESET_RAPPRO": lambda: formulaire_annuler_rapprochements_debug(
            stdscr, draw_header
        ),
        "DEBUG_BANQUE_PURGE_TOTALE": lambda: formulaire_purge_totale_banque_debug(
            stdscr, draw_header
        ),
        "DEBUG_BANQUE_VIDER_MP": lambda: formulaire_vider_moyens_paiement_debug(
            stdscr, draw_header
        ),
        "DEBUG_BANQUE_INJECTER_COMPTE": lambda: formulaire_injecter_compte_banque_debug(
            stdscr, draw_header
        ),
        "DEBUG_PURGER_BUDGET": lambda: formulaire_purger_budget_debug(
            stdscr, draw_header
        ),
        "DEBUG_GENERER_BUDGET": lambda: formulaire_generer_budget_test_debug(
            stdscr, draw_header
        ),
        "DEBUG_VERIFIER_XML_ANALYSE": lambda: afficher_verification_xml_analyse_debug(
            stdscr, draw_header
        ),
        "DEBUG_INIT_BASE_TEST_REALISTE": lambda: formulaire_init_base_test_realiste_debug(
            stdscr, draw_header
        ),
        "DEBUG_RESET_COMPLET_TESTS": lambda: formulaire_reset_complet_tests_debug(
            stdscr, draw_header
        ),
        "DEBUG_RESET_USINE": lambda: formulaire_reset_usine_debug(
            stdscr, draw_header
        ),
        "DEBUG_IMPORT_PIVOT": lambda: formulaire_importation_pivot(stdscr, draw_header),
        "PLAN_EXPORT": lambda: formulaire_exportation_plan_integre(stdscr, draw_header),
        "SUIVI_TIERS": lambda: afficher_gestion_tiers(stdscr, draw_header),
        "TIERS_ECHEANCIER": lambda: afficher_echeancier_tiers(stdscr, draw_header),
        "TIERS_ANALYSE": lambda: afficher_analyse_tiers(stdscr, draw_header),
        "EXER_CLOTURE": lambda: formulaire_cloture_exercice(stdscr, draw_header),
        "EXER_SELECTION": lambda: formulaire_changement_exercice(stdscr, draw_header),
        "EXER_INITIALISATION": lambda: formulaire_initialisation_exercice(
            stdscr, draw_header
        ),
        "BANQUE_COMPTES": lambda: afficher_gestion_comptes_bancaires(
            stdscr, draw_header
        ),
        "BANQUE_IMPORT": lambda: afficher_import_releve_ofx(stdscr, draw_header),
        "BANQUE_RAPPRO": lambda: afficher_rapprochement_bancaire(stdscr, draw_header),
        "BANQUE_CONTROLE": lambda: afficher_etat_et_controle_rapprochement(
            stdscr, draw_header
        ),
        "ENVELOPPES_LIVRET": lambda: afficher_enveloppes_livret(stdscr, draw_header),
        "EXER_DESINIT": lambda: formulaire_des_initialisation_exercice(
            stdscr, draw_header
        ),
        "ECRITURES_REC": lambda: afficher_abonnements(stdscr, draw_header),
        "ACTIF_IMMO_CORP": lambda: afficher_immobilisations_corporelles(
            stdscr, draw_header
        ),
        "ANALYSE_FINANCEMENT": lambda: afficher_tableau_financement(
            stdscr, draw_header
        ),
        "ANALYSE_COMPTE_RESULTAT": lambda: afficher_compte_resultat(
            stdscr, draw_header
        ),
        "ANALYSE_BILAN": lambda: afficher_bilan(stdscr, draw_header),
        "BUDGET_MODELE_TYPE": lambda: afficher_budget_modele_type(stdscr, draw_header),
        "BUDGET_SYNTHESE_12M": lambda: afficher_budget_synthese_12_mois(stdscr, draw_header),
        "BUDGET_MATRICE_12M": lambda: afficher_budget_matrice_12_mois(stdscr, draw_header),
        "BUDGET_COUCHES": lambda: afficher_budget_decomposition_couches(stdscr, draw_header),
        "SUIVI_BUDGET": lambda: afficher_suivi_budget(stdscr, draw_header),
        "BUDGET_TRANSFERTS": lambda: afficher_budget_transferts(stdscr, draw_header),
        "BUDGET_ATTERRISSAGE": lambda: afficher_budget_atterrissage(stdscr, draw_header),
        "BUDGET_CONTROLE_TRESO": lambda: afficher_budget_controle_tresorerie(
            stdscr, draw_header
        ),
        "TABLEAU_BORD": lambda: afficher_tableau_bord(stdscr, draw_header),
        "ANALYSE_LIASSE_PDF": lambda: afficher_edition_liasse_pdf(stdscr, draw_header),
        "ANALYSE_IMPOT_REVENU": lambda: afficher_suivi_impot_revenu(stdscr, draw_header),
        "USR_GESTION": lambda: afficher_gestion_utilisateurs(stdscr, draw_header),
        "USR_AUDIT": lambda: afficher_journal_audit(stdscr, draw_header),
        "AUDIT_SUPPR_ECRITURES": lambda: afficher_corbeille_ecritures(stdscr, draw_header),
        "AUDIT_MODIF_ECRITURES": lambda: afficher_historique_modifications(stdscr, draw_header),
        "CONFIG_SAUVEGARDE": lambda: afficher_config_sauvegarde(stdscr, draw_header),
        "CONFIG_PARAMETRES_LOCAUX": lambda: afficher_configuration_parametres_locaux(
            stdscr, draw_header
        ),
        "CONFIG_REFERENTIELS": lambda: afficher_referentiels(stdscr, draw_header),
    }

    if action_key in REGISTRE_FONCTIONS:
        REGISTRE_FONCTIONS[action_key]()
    else:
        stdscr.clear()
        draw_header(stdscr, "ERR", "ACTION NON IMPLÉMENTÉE")
        stdscr.addstr(
            h // 2,
            max(0, (w - 60) // 2),
            f"L'ÉCRAN APPLICATIF [{action_key}] EST EN COURS DE DÉVELOPPEMENT",
            curses.color_pair(4) | curses.A_BOLD,
        )
        stdscr.addstr(
            h - 2, 2, "Pressez une touche pour revenir au menu...", curses.A_DIM
        )
        stdscr.refresh()
        stdscr.getch()


# === MORCEAU 2/3 : PLAN DES MENUS & MOTEUR DE NAVIGATION ===
def generer_arbre_deplie_xml(noeuds, prefixe_code="", niveau=0):
    """Construit l'aperçu visuel de l'arborescence pour la touche [P]."""
    lignes_arbre = []
    for i, item in enumerate(noeuds):
        code = item["code"]
        libelle = item["libelle"]
        act = item["action"]
        enfants = item["enfants"]

        code_complet = f"{prefixe_code}.{code}" if prefixe_code else code
        prefixe_graphique = (
            "■ "
            if niveau == 0
            else ("│   " * (niveau - 1) + ("└── " if i == len(noeuds) - 1 else "├── "))
        )
        attr_type = 1 if niveau == 0 else (4 if act else 3)
        texte_ligne = (
            f"{prefixe_graphique}{libelle} (Accès direct: {code_complet}) [ÉCRAN]"
            if act
            else f"{prefixe_graphique}{libelle} (Raccourci: {code_complet})"
        )
        lignes_arbre.append((texte_ligne, attr_type))
        if enfants:
            lignes_arbre.extend(
                generer_arbre_deplie_xml(enfants, code_complet, niveau + 1)
            )
    return lignes_arbre


def afficher_popup_plan_des_menus(stdscr, arbre_racine):
    """Affiche le plan complet des transactions en lecture seule."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = h_s - 6, w_s - 10
    win = curses.newwin(h_pop, w_pop, 3, 5)
    scroll_offset = 0
    lignes_arbre = generer_arbre_deplie_xml(arbre_racine)

    while True:
        win.clear()
        win.box()
        win.addstr(
            0,
            2,
            " PLAN ARCHITECTURAL DES TRANSACTIONS ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        max_rows = h_pop - 4
        for idx in range(
            scroll_offset, min(scroll_offset + max_rows, len(lignes_arbre))
        ):
            texte, type_couleur = lignes_arbre[idx]
            row_y = 2 + (idx - scroll_offset)
            attr = (
                curses.color_pair(1) | curses.A_BOLD
                if type_couleur == 1
                else (
                    curses.color_pair(4) if type_couleur == 4 else curses.color_pair(3)
                )
            )
            win.addstr(row_y, 3, texte[: w_pop - 6], attr)
        win.addstr(h_pop - 1, 3, " [↑/↓] Défiler   [Q / ÉCHAP] Fermer ", curses.A_DIM)
        win.refresh()
        key = stdscr.getch()
        if key == curses.KEY_UP and scroll_offset > 0:
            scroll_offset -= 1
        elif key == curses.KEY_DOWN and scroll_offset < len(lignes_arbre) - max_rows:
            scroll_offset += 1
        elif key in (ord("q"), ord("Q"), 27):
            break


def afficher_moteur_menu_xml(
    stdscr, options, arbre_racine, est_racine=True, fil_ariane="MENU GENERAL"
):
    """Moteur récursif de navigation basé uniquement sur l'arbre XML chargé en mémoire."""
    current_idx = 0
    buffer_saisie = ""

    while True:
        label_retour = (
            "QUITTER L'APPLICATION" if est_racine else "RETOUR AU NIVEAU PRÉCÉDENT"
        )
        code_retour = str(len(options) + 1)
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header(stdscr, "MTR", fil_ariane)

        y = 7
        for idx, item in enumerate(options):
            code = item["code"]
            label = item["libelle"]
            is_active = idx == current_idx
            stdscr.addstr(
                y,
                4,
                f"> {code} - {label} <" if is_active else f"  {code} - {label}",
                curses.color_pair(2) | curses.A_BOLD
                if is_active
                else curses.color_pair(1),
            )
            y += 2

        is_retour_active = current_idx == len(options)
        stdscr.addstr(
            y,
            4,
            f"> {code_retour} - {label_retour} <"
            if is_retour_active
            else f"  {code_retour} - {label_retour}",
            curses.color_pair(4) | curses.A_REVERSE
            if is_retour_active
            else curses.color_pair(1),
        )

        stdscr.addstr(
            h - 3,
            4,
            f"CODE SOUHAITÉ : [{buffer_saisie:<6}]",
            curses.color_pair(4) | curses.A_BOLD,
        )
        aide_barre = (
            " [↑/↓] Naviguer   [²/F2] Tableau de bord   [F1/?] Guide   [P] Plan   [Q] Retour   [ENTRÉE] Valider"
            if est_racine
            else " [↑/↓] Naviguer   [²/F2] TDB   [F1/?] Guide   [P] Plan   [M/00] Menu   [Q] Retour   [ENTRÉE] Valider"
        )
        safe_addstr(stdscr, h - 2, 4, aide_barre, curses.A_DIM)
        stdscr.refresh()
        key = stdscr.getch()

        if key in (ord("q"), ord("Q")):
            if not est_racine or confirmer_action_popup(
                stdscr, "Voulez-vous vraiment quitter COMDE ?"
            ):
                break
            continue

        elif key in (ord("m"), ord("M")):
            buffer_saisie = ""
            if not est_racine:
                return "RETOUR_RACINE"
            continue

        elif key in (curses.KEY_F1, ord("?"), 265):
            afficher_guide_utilisateur(stdscr, draw_header)
            continue

        elif key in (ord("p"), ord("P")):
            afficher_popup_plan_des_menus(stdscr, arbre_racine)
            continue

        if (chr(key).isdigit() or chr(key) == ".") if 0 <= key < 256 else False:
            if len(buffer_saisie) < 6:
                buffer_saisie += chr(key)
            continue

        elif key in (curses.KEY_BACKSPACE, 127, 8):
            buffer_saisie = buffer_saisie[:-1]
            continue

        elif key == 10:  # Touche ENTRÉE
            if buffer_saisie:
                choix_code = buffer_saisie
            elif current_idx == len(options):
                choix_code = code_retour
            else:
                choix_code = str(options[current_idx]["code"])

            buffer_saisie = ""
            if choix_code == "00":
                if not est_racine:
                    return "RETOUR_RACINE"
                continue

            if choix_code == code_retour:
                if not est_racine or confirmer_action_popup(
                    stdscr, "Voulez-vous vraiment quitter COMDE ?"
                ):
                    break
                continue

            # Gestion de l'accès rapide multi-niveaux (ex: 41 ou 1.2.2) depuis n'importe quel écran
            chaine_chemin = choix_code.replace(".", "")
            if len(chaine_chemin) > 1:
                niveau_courant = arbre_racine
                erreur_routage = False
                fil_ariane_temp = "MENU GENERAL"

                for chiffre in chaine_chemin:
                    cible_rapide = next(
                        (opt for opt in niveau_courant if opt["code"] == chiffre), None
                    )
                    if cible_rapide:
                        if cible_rapide["action"]:
                            executer_routage_action(
                                stdscr, cible_rapide["action"], h, w
                            )
                            niveau_courant = None
                            break
                        else:
                            niveau_courant = cible_rapide["enfants"]
                            fil_ariane_temp += f" > {cible_rapide['libelle']}"
                    else:
                        erreur_routage = True
                        break

                if not erreur_routage and niveau_courant is not None:
                    retour = afficher_moteur_menu_xml(
                        stdscr,
                        niveau_courant,
                        arbre_racine,
                        est_racine=False,
                        fil_ariane=fil_ariane_temp,
                    )
                    if retour == "RETOUR_RACINE" and not est_racine:
                        return "RETOUR_RACINE"
                elif erreur_routage:
                    stdscr.addstr(
                        h - 3, 45, "!! ACCÈS RAPIDE INVALIDE !!", curses.A_REVERSE
                    )
                    stdscr.refresh()
                    curses.napms(800)
                continue

            # Navigation standard sur le niveau courant
            cible = next((opt for opt in options if opt["code"] == choix_code), None)
            if cible:
                if cible["action"]:
                    executer_routage_action(stdscr, cible["action"], h, w)
                else:
                    retour = afficher_moteur_menu_xml(
                        stdscr,
                        cible["enfants"],
                        arbre_racine,
                        est_racine=False,
                        fil_ariane=f"{fil_ariane} > {cible['libelle']}",
                    )
                    if retour == "RETOUR_RACINE" and not est_racine:
                        return "RETOUR_RACINE"
            else:
                stdscr.addstr(h - 3, 45, "!! CODE INCONNU !!", curses.A_REVERSE)
                stdscr.refresh()
                curses.napms(800)
            continue

        if key == curses.KEY_UP:
            buffer_saisie = ""
            current_idx = (current_idx - 1) % (len(options) + 1)
        elif key == curses.KEY_DOWN:
            buffer_saisie = ""
            current_idx = (current_idx + 1) % (len(options) + 1)


# === MORCEAU 3/3 : PREMIER LANCEMENT & POINT D'ENTRÉE ===
def verifier_et_forcer_premier_lancement(stdscr, h, w) -> bool:
    """Assistant de premier lancement lorsque le plan de comptes est vide.

    Demande uniquement l'année d'exercice à initialiser, puis charge automatiquement
    le plan de comptes par défaut (`config/plan_comptes_defaut.csv`). L'utilisateur
    peut ensuite charger un Pack XML complet via Menu 7.4 (REF) s'il le souhaite.
    Retourne True si l'initialisation est validée (ou déjà faite), False si sortie.
    """
    if plan_de_comptes_est_initialise():
        return True

    curses.curs_set(0)
    annee_init_bdd = session.obtenir_exercice_actif()
    annee_cible = annee_init_bdd
    nb_defaut = compter_comptes_fichier_csv(DEFAULT_PLAN_COMPTES_CSV)
    defaut_disponible = nb_defaut > 0

    message_statut = ""
    est_erreur = False

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        draw_header(stdscr, "INI", "PREMIER LANCEMENT - INITIALISATION")
        safe_addstr(
            stdscr,
            5,
            4,
            "Bienvenue ! Choisissez l'année de l'exercice comptable à initialiser.",
            curses.color_pair(3) | curses.A_BOLD,
        )
        info_plan = (
            f"Le plan de comptes par défaut ({nb_defaut} comptes) sera chargé automatiquement."
            if defaut_disponible
            else "ERREUR : fichier config/plan_comptes_defaut.csv introuvable ou vide."
        )
        safe_addstr(
            stdscr,
            7,
            4,
            info_plan,
            curses.color_pair(4) if defaut_disponible else curses.color_pair(5) | curses.A_BOLD,
        )
        safe_addstr(
            stdscr,
            8,
            4,
            "Astuce : vous pourrez ensuite charger vos référentiels (Pack XML) via Menu 7.4.",
            curses.A_DIM,
        )
        safe_addstr(
            stdscr,
            10,
            4,
            "Année de l'exercice (4 chiffres) : ",
            curses.color_pair(1) | curses.A_BOLD,
        )
        if message_statut:
            attr_msg = (
                curses.color_pair(5) | curses.A_BOLD
                if est_erreur
                else curses.color_pair(2) | curses.A_BOLD
            )
            safe_addstr(stdscr, h - 4, 4, f" {message_statut} ", attr_msg)

        safe_addstr(
            stdscr,
            h - 2,
            4,
            " [ENTRÉE] Initialiser l'exercice   [ÉCHAP] Quitter le logiciel",
            curses.A_DIM,
        )
        stdscr.refresh()

        saisie = saisir_texte_utf8(
            stdscr,
            10,
            39,
            4,
            valeur_init=str(annee_cible),
            filtre_chars="0123456789",
            retourner_none_si_echap=True,
        )
        message_statut = ""
        est_erreur = False

        if saisie is None:
            return False

        if not (saisie.isdigit() and len(saisie) == 4 and 1900 <= int(saisie) <= 2100):
            message_statut = (
                "Année invalide : veuillez saisir 4 chiffres entre 1900 et 2100."
            )
            est_erreur = True
            continue

        if not defaut_disponible:
            message_statut = (
                "Fichier config/plan_comptes_defaut.csv introuvable ou vide."
            )
            est_erreur = True
            continue

        annee_cible = int(saisie)
        creer_exercice_si_absent(annee_cible)
        ok, msg = reinitialiser_et_importer_csv(DEFAULT_PLAN_COMPTES_CSV, annee_cible)
        if ok:
            session.definir_exercice_actif(annee_cible)
            if annee_cible != annee_init_bdd:
                supprimer_exercice_si_vide(annee_init_bdd)
            stdscr.clear()
            draw_header(stdscr, "INI", "INITIALISATION TERMINEE")
            safe_addstr(
                stdscr,
                h // 2 - 1,
                max(2, (w - len(msg)) // 2),
                f" {msg} ",
                curses.color_pair(2) | curses.A_BOLD,
            )
            rappel_pack = "Pour charger vos référentiels complets (Pack XML) : Menu 7.4"
            safe_addstr(
                stdscr,
                h // 2 + 1,
                max(2, (w - len(rappel_pack)) // 2),
                rappel_pack,
                curses.color_pair(3),
            )
            safe_addstr(
                stdscr,
                h - 2,
                4,
                "Appuyez sur une touche pour accéder au logiciel...",
                curses.A_DIM,
            )
            stdscr.refresh()
            stdscr.getch()
            return True

        message_statut = msg
        est_erreur = True


class LancementMiseAJourDemandee(Exception):
    """Signal remonté à main.py pour libérer le verrou et exécuter ./maj.sh."""


def verifier_garde_fou_prod_demarrage(stdscr) -> bool:
    """Contrôle de sécurité au démarrage en environnement PROD.

    - Blocage strict si la branche Git active n'est pas master/main.
    - Vérification de mise à jour distante : si des commits sont disponibles sur origin,
      propose de lancer ./maj.sh (en libérant proprement le verrou via main.py).
    Retourne True si le démarrage peut continuer, False si bloqué.
    """
    if not est_environnement_prod():
        return True

    h, w = stdscr.getmaxyx()
    stdscr.clear()
    draw_header(stdscr, "PRD", "CONTRÔLE D'OUVERTURE PROD")
    msg_wait = "⏳ Vérification de la branche Git et des mises à jour PROD..."
    safe_addstr(
        stdscr,
        h // 2,
        max(2, (w - len(msg_wait)) // 2),
        msg_wait,
        curses.color_pair(3) | curses.A_BOLD,
    )
    stdscr.refresh()

    etat = verifier_etat_prod()
    statut = etat["statut"]

    if statut == "MAUVAISE_BRANCHE":
        stdscr.clear()
        draw_header(stdscr, "PRD", "BLOCAGE DE SÉCURITÉ PROD")
        lignes = [
            (" BLOCAGE DE SÉCURITÉ : INSTANCE PROD HORS BRANCHE MASTER ", curses.color_pair(5) | curses.A_BOLD),
            ("", curses.color_pair(1)),
            (f"Branche Git détectée : {etat['branche']}   (attendue : master)", curses.color_pair(4) | curses.A_BOLD),
            ("L'ouverture de la comptabilité PROD est interdite sur une branche de travail.", curses.color_pair(1)),
            ("Basculez sur master avant de relancer :  git checkout master", curses.color_pair(3) | curses.A_BOLD),
        ]
        y0 = max(5, (h - len(lignes)) // 2)
        for i, (txt, attr) in enumerate(lignes):
            if txt:
                safe_addstr(stdscr, y0 + i, max(2, (w - len(txt)) // 2), txt, attr)
        safe_addstr(
            stdscr,
            h - 2,
            4,
            "Appuyez sur une touche pour quitter sans ouvrir la base...",
            curses.A_DIM,
        )
        stdscr.refresh()
        stdscr.getch()
        return False

    if statut == "MAJ_DISPONIBLE":
        nb = etat["nb_commits_retard"]
        branche = etat["branche"]
        dernier = etat["dernier_commit_distant"]
        message_erreur = ""

        while True:
            h, w = stdscr.getmaxyx()
            stdscr.clear()
            draw_header(stdscr, "MAJ", "MISE À JOUR PROD DISPONIBLE")
            lignes = [
                (" MISE À JOUR DU LOGICIEL DISPONIBLE (PROD) ", curses.color_pair(4) | curses.A_BOLD),
                ("", curses.color_pair(1)),
                (
                    f"{nb} nouveau(x) commit(s) disponible(s) sur origin/{branche}.",
                    curses.color_pair(3) | curses.A_BOLD,
                ),
            ]
            if dernier:
                lignes.append((f"Dernier commit : {dernier}", curses.color_pair(1)))
            lignes.extend(
                [
                    ("", curses.color_pair(1)),
                    (
                        "Voulez-vous lancer le script de mise à jour (./maj.sh) maintenant ?",
                        curses.color_pair(2) | curses.A_BOLD,
                    ),
                    (
                        "[O] Oui, lancer ./maj.sh maintenant    [N] Non, continuer sans mettre à jour",
                        curses.A_BOLD,
                    ),
                ]
            )
            y0 = max(5, (h - len(lignes)) // 2)
            for i, (txt, attr) in enumerate(lignes):
                if txt:
                    safe_addstr(stdscr, y0 + i, max(2, (w - len(txt)) // 2), txt, attr)
            if message_erreur:
                safe_addstr(
                    stdscr,
                    h - 4,
                    max(2, (w - len(message_erreur)) // 2),
                    f" {message_erreur} ",
                    curses.color_pair(5) | curses.A_BOLD,
                )
            safe_addstr(
                stdscr,
                h - 2,
                4,
                " [O / ENTRÉE] Mettre à jour via ./maj.sh   [N / ÉCHAP] Continuer sans mise à jour",
                curses.A_DIM,
            )
            stdscr.refresh()
            key = stdscr.getch()
            if key in (ord("o"), ord("O"), 10, 13, curses.KEY_ENTER):
                if not est_session_unique_active():
                    message_erreur = (
                        "Impossible de lancer ./maj.sh : une autre session COMDE est ouverte."
                    )
                    continue
                raise LancementMiseAJourDemandee()
            if key in (ord("n"), ord("N"), ord("q"), ord("Q"), 27):
                return True

    return True


def menu_principal(stdscr):
    init_colors()
    curses.curs_set(0)

    if not verifier_garde_fou_prod_demarrage(stdscr):
        return

    if est_premiere_session_active():
        if not verifier_integrite_bdd(stdscr):
            return

    init_database()
    if not ecran_authentification_demarrage(stdscr, draw_header):
        if promouvoir_derniere_session_active():
            figer_hash_bdd()
        return
    synchroniser_exercice_actif_bdd()
    arbre_menus = filtrer_arbre_menus_pour_utilisateur(charger_arbre_menus_xml())
    h, w = stdscr.getmaxyx()
    if not verifier_et_forcer_premier_lancement(stdscr, h, w):
        return
    exiger_date_simulee_mode_test(stdscr, draw_header)
    executer_traitements_ouverture_ui(stdscr)
    stdscr_global = EcranRaccourciGlobal(
        stdscr,
        ouvrir_tableau_bord_fn=lambda scr: afficher_tableau_bord(scr, draw_header),
        ouvrir_aide_fn=lambda scr: afficher_guide_utilisateur(scr, draw_header),
    )
    afficher_tableau_bord(stdscr_global, draw_header)

    try:
        afficher_moteur_menu_xml(
            stdscr_global,
            arbre_menus,
            arbre_menus,
            est_racine=True,
            fil_ariane="MENU GENERAL",
        )
    except ArretLogicielSansSauvegarde:
        return

    stdscr.clear()
    if not promouvoir_derniere_session_active():
        msg_multi = "Session fermée (une autre session reste active, sauvegarde différée)."
        stdscr.addstr(
            h // 2,
            max(0, (w - len(msg_multi)) // 2),
            msg_multi[: max(10, w - 4)],
            curses.color_pair(3) | curses.A_BOLD,
        )
        stdscr.refresh()
        curses.napms(1200)
        return

    cfg_loc = charger_parametres_locaux()
    if not cfg_loc.get("sauvegarde_auto_fermeture", True):
        figer_hash_bdd()
        msg_skip = "Session fermée (sauvegarde automatique à la fermeture désactivée)."
        safe_addstr(
            stdscr,
            h // 2,
            max(0, (w - len(msg_skip)) // 2),
            msg_skip[: max(10, w - 4)],
            curses.color_pair(4) | curses.A_BOLD,
        )
        stdscr.refresh()
        curses.napms(1200)
        return

    stdscr.addstr(
        h // 2,
        max(0, (w - 45) // 2),
        "⏳ Sécurisation et sauvegarde locale de la BDD...",
        curses.color_pair(4) | curses.A_BOLD,
    )
    stdscr.refresh()

    # Sauvegarde mensuelle automatique des référentiels (1 fichier Pack XML par mois, non bloquant)
    try:
        sauvegarder_referentiels_mensuel(forcer=False)
    except Exception:
        pass

    ok, msg = sauvegarder_et_figer_hash()

    usb_execute = False
    usb_statut = "INACTIF"
    usb_msg = ""
    if ok and cfg_loc.get("usb_actif") and cfg_loc.get("usb_auto_fermeture", True):
        usb_execute = True
        stdscr.clear()
        safe_addstr(
            stdscr,
            h // 2 - 1,
            max(0, (w - len(msg)) // 2),
            msg[: max(10, w - 4)],
            curses.color_pair(2) | curses.A_BOLD,
        )
        msg_wait_usb = "💾 Copie de la sauvegarde sur la clé USB..."
        safe_addstr(
            stdscr,
            h // 2 + 1,
            max(0, (w - len(msg_wait_usb)) // 2),
            msg_wait_usb[: max(10, w - 4)],
            curses.color_pair(4) | curses.A_BOLD,
        )
        stdscr.refresh()
        _, usb_statut, usb_msg = executer_sauvegarde_usb(cfg=cfg_loc)

    cloud_execute = False
    cloud_ok = False
    cloud_msg = ""
    if ok:
        cfg_cloud = charger_config_cloud()
        if cfg_cloud.get("actif") and cfg_cloud.get("auto_fermeture"):
            cloud_execute = True
            stdscr.clear()
            safe_addstr(
                stdscr,
                h // 2 - 1,
                max(0, (w - len(msg)) // 2),
                msg[: max(10, w - 4)],
                curses.color_pair(2) | curses.A_BOLD,
            )
            msg_wait_cloud = "☁️  Transfert de la sauvegarde vers le cloud (rclone)..."
            safe_addstr(
                stdscr,
                h // 2 + 1,
                max(0, (w - len(msg_wait_cloud)) // 2),
                msg_wait_cloud[: max(10, w - 4)],
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.refresh()
            cloud_ok, cloud_msg = executer_sauvegarde_cloud(
                config=cfg_cloud, enregistrer_historique=True
            )

    # Les sauvegardes USB et Cloud tracent dans journal_audit (donc modifient la BDD) :
    # on re-gèle l'empreinte SHA-256 en toute fin de fermeture après WAL checkpoint.
    if ok and (usb_execute or cloud_execute):
        figer_hash_bdd()

    stdscr.clear()
    lignes_fin = [
        (msg, curses.color_pair(2) | curses.A_BOLD if ok else curses.A_REVERSE)
    ]
    if usb_execute:
        attr_usb = (
            curses.color_pair(2) | curses.A_BOLD
            if usb_statut == "OK"
            else (
                curses.color_pair(3)
                if usb_statut == "ABSENTE"
                else curses.color_pair(4) | curses.A_BOLD
            )
        )
        prefixe_usb = "USB : " if usb_statut in ("OK", "ABSENTE") else "⚠️ USB (non bloquant) : "
        lignes_fin.append((f"{prefixe_usb}{usb_msg}", attr_usb))

    if cloud_execute:
        attr_cloud = (
            curses.color_pair(2) | curses.A_BOLD
            if cloud_ok
            else curses.color_pair(4) | curses.A_BOLD
        )
        prefixe_cloud = "Cloud : " if cloud_ok else "⚠️ Cloud (non bloquant) : "
        lignes_fin.append((f"{prefixe_cloud}{cloud_msg}", attr_cloud))

    y_depart = max(1, (h // 2) - (len(lignes_fin) - 1))
    for i, (texte, attr_l) in enumerate(lignes_fin):
        y_pos = y_depart + (i * 2)
        if y_pos < h - 1:
            safe_addstr(
                stdscr,
                y_pos,
                max(0, (w - len(texte)) // 2),
                texte[: max(10, w - 4)],
                attr_l,
            )
    stdscr.refresh()
    a_alerte = (cloud_execute and not cloud_ok) or (usb_execute and usb_statut == "ERREUR")
    curses.napms(2200 if a_alerte else 1500)
