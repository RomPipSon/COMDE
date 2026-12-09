import curses

import core.session as session
from core.bdd import exercice_est_cloture
from modules.comptabilite.balance_data import obtenir_donnees_balance
from ui.composants_ui import demander_periode_libre_popup, safe_addstr
from ui.comptabilite_ui.grand_livre import afficher_grand_livre
from utils.periodes import (
    mois_initial_pour_exercice,
    obtenir_bornes_periode,
    trimestre_initial_pour_exercice,
)


def afficher_balance_comptable(stdscr, draw_header_fn):
    """Fenêtre curses avancée dédiée UNIQUEMENT au rendu et à la navigation de la balance."""
    curses.curs_set(0)
    stdscr.keypad(True)

    current_row = 0
    scroll_offset = 0
    afficher_racines = True
    mode_recherche = False
    buffer_recherche = ""

    ex_init = session.obtenir_exercice_actif()
    mode_periode = "A_CE_JOUR"  # A_CE_JOUR | MOIS | TRIMESTRE | EXERCICE | LIBRE
    valeur_periode = mois_initial_pour_exercice(ex_init)
    date_debut_libre = None
    date_fin_libre = None
    avant_resultat = False

    while True:
        ex_actif = session.obtenir_exercice_actif()
        est_clos = exercice_est_cloture(ex_actif)
        if not est_clos:
            avant_resultat = False

        date_debut, date_fin, libelle_periode = obtenir_bornes_periode(
            ex_actif,
            mode=mode_periode,
            valeur=valeur_periode,
            date_debut_libre=date_debut_libre,
            date_fin_libre=date_fin_libre,
        )

        # Importation étanche des données calculées sur la période active
        lignes_toutes, totaux = obtenir_donnees_balance(
            date_debut=date_debut,
            date_fin=date_fin,
            exclure_cloture=avant_resultat,
        )
        tot_d, tot_c, tot_sd, tot_sc = totaux

        if afficher_racines:
            lignes = lignes_toutes
        else:
            lignes = [l for l in lignes_toutes if l[7] == 0]

        if mode_recherche and buffer_recherche:
            premier_caractere = buffer_recherche[0]
            if premier_caractere.isdigit():
                lignes = [l for l in lignes if l[0].startswith(buffer_recherche)]
            else:
                terme = buffer_recherche.lower()
                for idx, l in enumerate(lignes):
                    if terme in l[1].lower():
                        current_row = idx
                        break

        if len(lignes) == 0:
            current_row = 0
        elif current_row >= len(lignes):
            current_row = len(lignes) - 1

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        max_display_rows = max(1, h - 12)
        y_start = 8

        if current_row < scroll_offset:
            scroll_offset = current_row
        elif current_row >= scroll_offset + max_display_rows:
            scroll_offset = current_row - max_display_rows + 1

        mode_str = "VUE COMPLÈTE" if afficher_racines else "MOUVEMENTS SEULS"
        if est_clos:
            suffixe_clos = " | AVANT RÉSULTAT" if avant_resultat else " | APRÈS CLÔTURE"
        else:
            suffixe_clos = ""
        draw_header_fn(
            stdscr, "BAL", f"BALANCE GENERALE DES COMPTES ({mode_str}{suffixe_clos})"
        )

        safe_addstr(
            stdscr,
            4,
            2,
            f"Période : {libelle_periode} ({date_debut} → {date_fin})",
            curses.color_pair(3) | curses.A_BOLD,
        )

        header_str = f" {'COMPTE':<6} | {'LIBELLÉ COMPTABLE':<30} | {'MVT DÉBIT':<11} | {'MVT CRÉDIT':<11} | {'SOLDE DEB':<11} | {'SOLDE CRED':<11}"
        safe_addstr(
            stdscr,
            6,
            2,
            header_str,
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(lignes))
        ):
            cpt, lib, deb, cred, s_deb, s_cred, est_anormal, est_racine = lignes[idx]
            str_deb = f"{deb:.2f}" if deb > 0 else ""
            str_crd = f"{cred:.2f}" if cred > 0 else ""
            str_sdb = f"{s_deb:.2f}" if s_deb > 0 else ""
            str_scrd = f"{s_cred:.2f}" if s_cred > 0 else ""

            lib_affichage = f"  {lib}" if est_racine == 0 and afficher_racines else lib
            line_str = f" {cpt:<6} | {lib_affichage[:30]:<30} | {str_deb:>11} | {str_crd:>11} | {str_sdb:>11} | {str_scrd:>11}"
            row_y = y_start + (idx - scroll_offset)

            if row_y < h - 4:
                if idx == current_row:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif est_racine > 0:
                    attr = curses.A_DIM
                elif est_anormal:
                    attr = curses.color_pair(4) | curses.A_REVERSE
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, row_y, 2, line_str, attr)

        y_tot_mvt = h - 4
        ecart = abs(tot_d - tot_c)
        txt_eq = "ÉQUILIBRÉE" if ecart < 0.001 else f"!! EN ÉCART DE {ecart:.2f} EUR !!"
        pair_statut = curses.color_pair(2) if ecart < 0.001 else curses.color_pair(4)

        str_mvt = f" TOTAL  | {'MASSE DES IMPUTATIONS':<30} | {tot_d:>11.2f} | {tot_c:>11.2f} | {tot_sd:>11.2f} | {tot_sc:>11.2f}"
        safe_addstr(
            stdscr, y_tot_mvt, 2, str_mvt, curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(
            stdscr,
            h - 2,
            4,
            f"VÉRIFICATION DE LA PARTIE DOUBLE : {txt_eq}",
            pair_statut | curses.A_BOLD,
        )

        if mode_recherche:
            type_rech = (
                "COMPTE"
                if (buffer_recherche and buffer_recherche[0].isdigit())
                else "LIBELLÉ"
            )
            safe_addstr(
                stdscr,
                h - 1,
                2,
                f" RECHERCHE ({type_rech}) : {buffer_recherche}█ (Pressez [ENTRÉE] pour figer)",
                curses.color_pair(4) | curses.A_BOLD,
            )
        else:
            btn_clos = (
                ("  [B] Après clôt." if avant_resultat else "  [B] Avant rés.")
                if est_clos
                else ""
            )
            aide_barre = (
                f" [↑/↓] Défiler  [ENTRÉE] GL  [P] Période  [◄/►] Mois/Trim  "
                f"[D] Dates libres{btn_clos}  [R] Rech  [ESPACE] Racines  [Q] Quit"
            )
            safe_addstr(stdscr, h - 1, 2, aide_barre, curses.A_DIM)

        stdscr.refresh()
        if mode_recherche:
            try:
                key = stdscr.get_wch()
            except curses.error:
                continue
            if key in (10, 13, "\n", "\r", 27, "\x1b", curses.KEY_ENTER):
                mode_recherche = False
            elif key in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
                buffer_repr_old = buffer_recherche
                buffer_recherche = buffer_recherche[:-1]
                if buffer_repr_old and buffer_repr_old[0].isdigit():
                    current_row = 0
            elif isinstance(key, str) and key.isprintable():
                buffer_recherche += key
                if buffer_recherche[0].isdigit():
                    current_row = 0
            continue

        key = stdscr.getch()

        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == 10 and lignes:
            cpt_sel, _, _, _, _, _, _, est_racine = lignes[current_row]
            if est_racine == 0:
                afficher_grand_livre(stdscr, draw_header_fn, compte_initial=cpt_sel)
        elif key == ord(" "):
            afficher_racines = not afficher_racines
            current_row = 0
            scroll_offset = 0
        elif key in (ord("r"), ord("R")):
            mode_recherche = True
            buffer_recherche = ""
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
            current_row = 0
            scroll_offset = 0
        elif key in (ord("d"), ord("D")):
            res_dates = demander_periode_libre_popup(
                stdscr, ex_actif, date_debut, date_fin
            )
            if res_dates:
                date_debut_libre, date_fin_libre = res_dates
                mode_periode = "LIBRE"
                current_row = 0
                scroll_offset = 0
        elif key == curses.KEY_LEFT:
            if mode_periode == "MOIS":
                valeur_periode = 12 if valeur_periode == 1 else valeur_periode - 1
                current_row, scroll_offset = 0, 0
            elif mode_periode == "TRIMESTRE":
                valeur_periode = 4 if valeur_periode == 1 else valeur_periode - 1
                current_row, scroll_offset = 0, 0
        elif key == curses.KEY_RIGHT:
            if mode_periode == "MOIS":
                valeur_periode = 1 if valeur_periode == 12 else valeur_periode + 1
                current_row, scroll_offset = 0, 0
            elif mode_periode == "TRIMESTRE":
                valeur_periode = 1 if valeur_periode == 4 else valeur_periode + 1
                current_row, scroll_offset = 0, 0
        elif key in (ord("b"), ord("B")) and est_clos:
            avant_resultat = not avant_resultat
            current_row = 0
            scroll_offset = 0
        elif key == curses.KEY_UP and current_row > 0:
            current_row -= 1
        elif key == curses.KEY_DOWN and current_row < len(lignes) - 1:
            current_row += 1
