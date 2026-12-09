# ==============================================================================
# FICHIER : ui/analyse_ui/financement_ui.py
# RÔLE    : Écran Curses générique d'affichage des états financiers pilotés par
#           XML (Tableau de financement, Compte de résultat, Bilan comptable),
#           avec filtres de période, drill-down par rubrique, rechargement XML
#           à chaud et contrôle automatique de bouclage.
# ==============================================================================
import curses
from decimal import Decimal
import os

import core.session as session
from modules.analyse.bilan_data import CONFIG_BILAN_PATH
from modules.analyse.compte_resultat_data import CONFIG_COMPTE_RESULTAT_PATH
from modules.analyse.financement_data import CONFIG_FINANCEMENT_PATH
from modules.analyse.moteur_etats import (
    executer_etat_financier,
    exporter_etat_financier_csv,
)
from ui.composants_ui import (
    afficher_message_bas,
    demander_periode_libre_popup,
    safe_addstr,
)
from utils.periodes import (
    mois_initial_pour_exercice,
    obtenir_bornes_periode,
    trimestre_initial_pour_exercice,
)


def _formater_montant(valeur: Decimal | float) -> str:
    """Formate un montant avec séparateur de milliers et 2 décimales."""
    val = float(valeur)
    if abs(val) < 0.005:
        val = 0.0
    return f"{val:,.2f} €".replace(",", " ")


def _resumer_regle_ligne(ligne: dict) -> str:
    """Résume de façon compacte le périmètre XML ou la formule d'une ligne."""
    if ligne["type"] == "section":
        return ""
    if ligne["type"] == "total":
        return f"Formule : {ligne.get('formule', '')}"
    incl = ",".join(ligne.get("inclure", ()))
    excl = ",".join(ligne.get("exclure", ()))
    excl_p = ",".join(ligne.get("exclure_si_piece_contient", ()))
    parties = [f"+[{incl}]"]
    if excl:
        parties.append(f"-[{excl}]")
    if excl_p:
        parties.append(f"hors pièce[{excl_p}]")
    sens = ligne.get("sens", "")
    code_sens = {
        "CREDIT_MOINS_DEBIT": "C-D",
        "DEBIT_MOINS_CREDIT": "D-C",
        "CREDIT_ONLY": "Créd",
        "DEBIT_ONLY": "Déb",
        "SOLDE_OUVERTURE": "Ouv",
        "SOLDE_CLOTURE": "Actif",
        "SOLDE_CLOTURE_PASSIF": "Passif",
        "RESULTAT_PERIODE": "Rés",
    }.get(sens, sens)
    return f"({code_sens}) {' '.join(parties)}"


def _afficher_detail_ligne(
    stdscr, draw_header_fn, code_ecran: str, ligne: dict, libelle_periode: str
):
    """Affiche le détail des comptes et mouvements composant une rubrique (ou formule d'un total)."""
    if ligne["type"] == "section":
        return

    mode_vue = "COMPTES"
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        draw_header_fn(stdscr, code_ecran, "DÉTAIL RUBRIQUE - ANALYSE FINANCIÈRE")

        safe_addstr(
            stdscr,
            4,
            2,
            f"Ligne   : {ligne['libelle']}   |   Montant : {_formater_montant(ligne['montant'])}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            stdscr,
            5,
            2,
            f"Période : {libelle_periode}   |   Règle XML : {_resumer_regle_ligne(ligne)}",
            curses.color_pair(3),
        )

        if ligne["type"] == "total":
            safe_addstr(
                stdscr,
                7,
                4,
                "Cette ligne est un sous-total calculé par la formule XML :",
                curses.A_BOLD,
            )
            safe_addstr(
                stdscr,
                9,
                6,
                f"{ligne['id']} = {ligne.get('formule', '')}",
                curses.color_pair(2) | curses.A_BOLD,
            )
            safe_addstr(
                stdscr,
                11,
                4,
                "Sélectionnez une rubrique (hors total) pour inspecter ses comptes et mouvements.",
                curses.A_DIM,
            )
            safe_addstr(
                stdscr, h - 2, 2, " [Q / ESC / ENTRÉE] Retour à l'état ", curses.A_BOLD
            )
            stdscr.refresh()
            k = stdscr.getch()
            if k in (ord("q"), ord("Q"), 27, 10, curses.KEY_ENTER):
                return
            continue

        comptes = ligne.get("details_comptes", [])
        mouvements = ligne.get("details_mouvements", [])
        items = comptes if mode_vue == "COMPTES" else mouvements

        onglet = (
            f"Vue : [{'COMPTES' if mode_vue == 'COMPTES' else 'comptes'}] ({len(comptes)})  /  "
            f"[{'MOUVEMENTS' if mode_vue == 'MOUVEMENTS' else 'mouvements'}] ({len(mouvements)})"
        )
        safe_addstr(stdscr, 6, 2, onglet, curses.A_BOLD)

        y_header = 8
        if mode_vue == "COMPTES":
            header = f"{'COMPTE':<8} | {'LIBELLÉ COMPTE':<42} | {'NB':>4} | {'DÉBIT':>12} | {'CRÉDIT':>12} | {'CONTRIB.':>13}"
        else:
            header = f"{'DATE':<10} | {'N°':>4} | {'TYPE':<4} | {'COMPTE':<6} | {'LIBELLÉ OPÉRATION':<34} | {'CONTRIB.':>13}"
        safe_addstr(
            stdscr, y_header, 2, header, curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_rows = max(1, h - y_header - 4)
        if not items:
            safe_addstr(
                stdscr,
                y_header + 2,
                4,
                "Aucun mouvement comptable sur cette rubrique pour la période sélectionnée.",
                curses.A_DIM,
            )
        else:
            if scroll > max(0, len(items) - max_rows):
                scroll = max(0, len(items) - max_rows)
            for idx_rel, item in enumerate(items[scroll : scroll + max_rows]):
                y = y_header + 1 + idx_rel
                if mode_vue == "COMPTES":
                    row_txt = (
                        f"{item['id_compte']:<8} | "
                        f"{item['libelle_compte'][:42]:<42} | "
                        f"{item['nb_mouvements']:>4} | "
                        f"{_formater_montant(item['debit']):>12} | "
                        f"{_formater_montant(item['credit']):>12} | "
                        f"{_formater_montant(item['montant']):>13}"
                    )
                else:
                    tag = "AN" if item["type_op"] == "OUVERTURE" else "OP"
                    row_txt = (
                        f"{item['date_op']:<10} | "
                        f"{item['num_piece']:>4} | "
                        f"{tag:<4} | "
                        f"{item['id_compte']:<6} | "
                        f"{item['libelle_op'][:34]:<34} | "
                        f"{_formater_montant(item['contribution']):>13}"
                    )
                safe_addstr(stdscr, y, 2, row_txt, curses.color_pair(1))

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Défiler  [TAB / V] Basculer Comptes/Mouvements  [Q / ESC] Retour ",
            curses.A_BOLD,
        )
        stdscr.refresh()

        k = stdscr.getch()
        if k in (ord("q"), ord("Q"), 27):
            return
        if k in (9, ord("v"), ord("V")):
            mode_vue = "MOUVEMENTS" if mode_vue == "COMPTES" else "COMPTES"
            scroll = 0
        elif k == curses.KEY_UP and scroll > 0:
            scroll -= 1
        elif k == curses.KEY_DOWN and scroll + max_rows < len(items):
            scroll += 1


def _afficher_detail_controle(
    stdscr, draw_header_fn, code_ecran: str, controle: dict, libelle_periode: str
):
    """Affiche le détail des comptes constituant le périmètre de contrôle (si basé sur des comptes)."""
    if not controle or controle.get("total_reference"):
        return
    ligne_ctrl = {
        "id": "perimetre_controle",
        "type": "rubrique",
        "libelle": controle["libelle"],
        "montant": controle["solde_reel"],
        "sens": controle.get("sens", "SOLDE_CLOTURE"),
        "inclure": controle.get("inclure", ()),
        "exclure": controle.get("exclure", ()),
        "details_comptes": controle.get("details_comptes", []),
        "details_mouvements": controle.get("details_mouvements", []),
    }
    _afficher_detail_ligne(
        stdscr, draw_header_fn, code_ecran, ligne_ctrl, libelle_periode
    )


def afficher_etat_financier_xml(
    stdscr,
    draw_header_fn,
    chemin_xml: str,
    code_ecran: str,
    titre_ecran: str,
):
    """Écran générique d'affichage d'un état financier piloté par fichier XML."""
    curses.curs_set(0)
    stdscr.keypad(True)

    ex_init = session.obtenir_exercice_actif()
    mode_periode = "A_CE_JOUR"  # A_CE_JOUR | MOIS | TRIMESTRE | EXERCICE | LIBRE
    valeur_periode = mois_initial_pour_exercice(ex_init)
    date_debut_libre = None
    date_fin_libre = None
    index_sel = 0
    scroll = 0
    message_flash = ""
    nom_fichier_xml = os.path.basename(chemin_xml)

    while True:
        h, w = stdscr.getmaxyx()
        ex_actif = session.obtenir_exercice_actif()
        date_debut, date_fin, libelle_periode = obtenir_bornes_periode(
            ex_actif,
            mode=mode_periode,
            valeur=valeur_periode,
            date_debut_libre=date_debut_libre,
            date_fin_libre=date_fin_libre,
        )

        try:
            etat = executer_etat_financier(
                chemin_xml=chemin_xml,
                annee=ex_actif,
                date_debut=date_debut,
                date_fin=date_fin,
            )
            erreur_xml = None
        except Exception as exc:
            etat = None
            erreur_xml = str(exc)

        stdscr.clear()
        draw_header_fn(stdscr, code_ecran, titre_ecran)

        if erreur_xml:
            safe_addstr(
                stdscr,
                6,
                4,
                f"Erreur lors du chargement de config/{nom_fichier_xml} :",
                curses.color_pair(5) | curses.A_BOLD,
            )
            safe_addstr(stdscr, 8, 4, erreur_xml, curses.A_BOLD)
            safe_addstr(
                stdscr,
                h - 2,
                2,
                " [R] Recharger XML  [Q / ESC] Quitter ",
                curses.A_BOLD,
            )
            stdscr.refresh()
            key = stdscr.getch()
            if key in (ord("q"), ord("Q"), 27):
                return
            continue

        lignes = etat["lignes"]
        controle = etat["controle"]
        nb_an = etat["nb_pieces_ouverture"]

        # Bandeau période & statut À-Nouveaux
        info_an = f"Pièces d'ouverture [AN] : {nb_an}  |  Config : config/{nom_fichier_xml}"
        if nb_an == 0:
            info_an += "  ([O] dans le Journal pour marquer le bilan d'ouverture)"
        if code_ecran == "BIL":
            txt_periode = f"Situation cumulée au {date_fin}  —  {libelle_periode}"
        else:
            txt_periode = f"Période : {libelle_periode} ({date_debut} → {date_fin})"
        safe_addstr(
            stdscr,
            4,
            2,
            txt_periode,
            curses.color_pair(3) | curses.A_BOLD,
        )
        safe_addstr(stdscr, 5, 2, info_an, curses.A_DIM)

        # En-tête du tableau (2 colonnes : Rubrique large + Montant)
        y_table_header = 7
        largeur_lib = min(72, max(40, w - 26))
        header_txt = f"  {'RUBRIQUE / SOUS-TOTAL':<{largeur_lib}} | {'MONTANT':>16}"
        safe_addstr(
            stdscr,
            y_table_header,
            2,
            header_txt,
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        # Hauteur disponible pour le tableau (réserve 6 lignes en bas pour le contrôle + aide)
        max_rows = max(1, h - y_table_header - 7)
        if index_sel >= len(lignes):
            index_sel = max(0, len(lignes) - 1)
        if index_sel < scroll:
            scroll = index_sel
        elif index_sel >= scroll + max_rows:
            scroll = index_sel - max_rows + 1

        for idx_rel, ligne in enumerate(lignes[scroll : scroll + max_rows]):
            idx_reel = scroll + idx_rel
            y = y_table_header + 1 + idx_rel

            if ligne["type"] == "section":
                prefixe = "> " if idx_reel == index_sel else "  "
                row_txt = f"{prefixe}── {ligne['libelle']} ──"
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if idx_reel == index_sel
                    else curses.color_pair(3) | curses.A_BOLD
                )
                safe_addstr(stdscr, y, 2, row_txt, attr)
                continue

            lib = ligne["libelle"][:largeur_lib]
            mnt_str = _formater_montant(ligne["montant"])
            prefixe = "> " if idx_reel == index_sel else "  "
            row_txt = f"{prefixe}{lib:<{largeur_lib}} | {mnt_str:>16}"

            if idx_reel == index_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif ligne["type"] == "total" and ligne.get("niveau") == "final":
                attr = curses.color_pair(2) | curses.A_BOLD
            elif ligne["type"] == "total":
                attr = curses.color_pair(4) | curses.A_BOLD
            else:
                attr = curses.color_pair(1)

            safe_addstr(stdscr, y, 2, row_txt, attr)

        # Bandeau de contrôle de bouclage
        y_ctrl = h - 5
        safe_addstr(stdscr, y_ctrl, 2, "─" * max(10, w - 4), curses.A_DIM)
        if controle:
            statut = "BOUCLÉ ✓" if controle["est_boucle"] else "ÉCART !"
            attr_ctrl = (
                curses.color_pair(2) | curses.A_BOLD
                if controle["est_boucle"]
                else curses.color_pair(5) | curses.A_BOLD
            )
            if controle.get("total_reference"):
                ligne_ctrl_1 = (
                    f"Contrôle : {controle['libelle']} -> "
                    f"{_formater_montant(controle['valeur_calculee'])} vs "
                    f"{_formater_montant(controle['solde_reel'])}  |  "
                    f"Écart = {_formater_montant(controle['ecart'])}  [{statut}]"
                )
            else:
                ligne_ctrl_1 = (
                    f"Contrôle : {controle['libelle']} = {_formater_montant(controle['solde_reel'])}  |  "
                    f"Calculé = {_formater_montant(controle['valeur_calculee'])}  |  "
                    f"Écart = {_formater_montant(controle['ecart'])}  [{statut}]"
                )
            safe_addstr(stdscr, y_ctrl + 1, 2, f" {ligne_ctrl_1} ", attr_ctrl)

        if message_flash:
            safe_addstr(
                stdscr, h - 3, 2, message_flash, curses.color_pair(4) | curses.A_BOLD
            )
            message_flash = ""

        a_detail_ctrl = bool(controle and not controle.get("total_reference"))
        btn_ctrl = "  [C] Contrôle" if a_detail_ctrl else ""
        barre_aide = (
            f" [↑/↓] Ligne  [ENTRÉE] Détail{btn_ctrl}  "
            "[P] Période  [◄/►] Mois/Trim  [D] Dates  [X] CSV  [R] XML  [Q] Quit"
        )
        safe_addstr(stdscr, h - 2, 2, barre_aide, curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and index_sel > 0:
            index_sel -= 1
        elif key == curses.KEY_DOWN and index_sel < len(lignes) - 1:
            index_sel += 1
        elif key in (10, curses.KEY_ENTER) and lignes:
            _afficher_detail_ligne(
                stdscr, draw_header_fn, code_ecran, lignes[index_sel], libelle_periode
            )
        elif key in (ord("c"), ord("C")) and a_detail_ctrl:
            _afficher_detail_controle(
                stdscr, draw_header_fn, code_ecran, controle, libelle_periode
            )
        elif key in (ord("p"), ord("P")):
            if mode_periode == "A_CE_JOUR":
                mode_periode = "MOIS"
                valeur_periode = mois_initial_pour_exercice(ex_actif)
            elif mode_periode == "MOIS":
                mode_periode = "TRIMESTRE"
                valeur_periode = trimestre_initial_pour_exercice(ex_actif)
            elif mode_periode == "TRIMESTRE":
                mode_periode = "EXERCICE"
                valeur_periode = 1
            else:
                mode_periode = "A_CE_JOUR"
                valeur_periode = 1
        elif key in (ord("d"), ord("D")):
            res_dates = demander_periode_libre_popup(
                stdscr, ex_actif, date_debut, date_fin
            )
            if res_dates:
                date_debut_libre, date_fin_libre = res_dates
                mode_periode = "LIBRE"
        elif key == curses.KEY_LEFT:
            if mode_periode == "TRIMESTRE":
                valeur_periode = 4 if valeur_periode == 1 else valeur_periode - 1
            elif mode_periode == "MOIS":
                valeur_periode = 12 if valeur_periode == 1 else valeur_periode - 1
        elif key == curses.KEY_RIGHT:
            if mode_periode == "TRIMESTRE":
                valeur_periode = 1 if valeur_periode == 4 else valeur_periode + 1
            elif mode_periode == "MOIS":
                valeur_periode = 1 if valeur_periode == 12 else valeur_periode + 1
        elif key in (ord("r"), ord("R")):
            message_flash = f"Configuration XML rechargée depuis config/{nom_fichier_xml}."
        elif key in (ord("x"), ord("X")):
            ok_exp, msg_exp = exporter_etat_financier_csv(etat)
            afficher_message_bas(stdscr, h, msg_exp, est_erreur=not ok_exp)


def afficher_tableau_financement(stdscr, draw_header_fn):
    """Écran du Tableau de financement (Flux de trésorerie)."""
    afficher_etat_financier_xml(
        stdscr,
        draw_header_fn,
        CONFIG_FINANCEMENT_PATH,
        "FIN",
        "TABLEAU DE FINANCEMENT",
    )


def afficher_compte_resultat(stdscr, draw_header_fn):
    """Écran du Compte de Résultat (Classes 6 & 7)."""
    afficher_etat_financier_xml(
        stdscr,
        draw_header_fn,
        CONFIG_COMPTE_RESULTAT_PATH,
        "CDR",
        "COMPTE DE RÉSULTAT",
    )


def afficher_bilan(stdscr, draw_header_fn):
    """Écran du Bilan comptable (Actif / Passif)."""
    afficher_etat_financier_xml(
        stdscr,
        draw_header_fn,
        CONFIG_BILAN_PATH,
        "BIL",
        "BILAN COMPTABLE (ACTIF / PASSIF)",
    )
