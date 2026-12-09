# === MORCEAU 1/2 : IMPORTS, SÉLECTION & INITIALISATION ===
import curses

import core.session as session
from modules.exercices.exercice_data import (
    des_initialiser_exercice_contexte,
    initialiser_nouvel_exercice_contexte,
    obtenir_liste_exercices_enregistres,
)


def formulaire_changement_exercice(stdscr, draw_header_fn):
    """Affiche une liste déroulante interactive des exercices présents en BDD."""
    curses.curs_set(0)
    current_idx = 0
    scroll_offset = 0

    while True:
        liste_exercices = obtenir_liste_exercices_enregistres()

        if not liste_exercices:
            ex_actif = session.obtenir_exercice_actif()
            liste_exercices = [(ex_actif, 0)]

        if current_idx >= len(liste_exercices):
            current_idx = max(0, len(liste_exercices) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "EXO", "SELECTION DE L'EXERCICE DE TRAVAIL")

        ex_actuel = session.obtenir_exercice_actif()
        stdscr.addstr(
            5,
            4,
            f"Exercice actif de la session : {ex_actuel}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        stdscr.addstr(
            7,
            4,
            "Choisissez l'exercice de destination dans la liste :",
            curses.A_UNDERLINE,
        )

        max_display_rows = h - 11
        y_start = 9

        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(liste_exercices))
        ):
            annee_ex, cloture = liste_exercices[idx]
            statut_str = "[VERROUILLÉ / CLÔTURÉ]" if cloture == 1 else "[OUVERT]"
            line_str = f"  Exercice Comptable {annee_ex:<4}   {statut_str:<22}"
            row_y = y_start + (idx - scroll_offset)

            if idx == current_idx:
                stdscr.addstr(
                    row_y, 4, f"> {line_str} <", curses.color_pair(2) | curses.A_BOLD
                )
            else:
                attr = curses.color_pair(1) if cloture == 0 else curses.A_DIM
                stdscr.addstr(row_y, 4, f"  {line_str}  ", attr)

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Parcourir les années   [ENTRÉE] Valider la bascule   [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()

        if key in (ord("q"), ord("Q")):
            break
        elif key == curses.KEY_UP and current_idx > 0:
            current_idx -= 1
            if current_idx < scroll_offset:
                scroll_offset = current_idx
        elif key == curses.KEY_DOWN and current_idx < len(liste_exercices) - 1:
            current_idx += 1
            if current_idx >= scroll_offset + max_display_rows:
                scroll_offset = current_idx - max_display_rows + 1
        elif key == 10:
            annee_selectionnee, _ = liste_exercices[current_idx]
            session.définir_exercice_actif(annee_selectionnee)

            stdscr.move(h - 1, 2)
            stdscr.clrtoeol()
            stdscr.addstr(
                h - 1,
                2,
                f" Succès : Session basculée sur l'exercice {annee_selectionnee} ! ",
                curses.color_pair(2) | curses.A_BOLD,
            )
            stdscr.refresh()
            stdscr.getch()

            from core.parametres import est_mode_test
            from ui.debug_menu import exiger_date_simulee_mode_test
            from ui.ouverture_auto_ui import executer_traitements_ouverture_ui

            if est_mode_test():
                if (
                    not session.est_date_simulee()
                    or session.obtenir_date_du_jour().year != annee_selectionnee
                ):
                    exiger_date_simulee_mode_test(stdscr, draw_header_fn)
                    executer_traitements_ouverture_ui(stdscr)
            elif (
                session.est_date_simulee()
                and session.obtenir_date_du_jour().year != annee_selectionnee
            ):
                session.definir_date_simulee(None)
            break


def formulaire_initialisation_exercice(stdscr, draw_header_fn):
    """Initialise un nouvel exercice en appelant le module de persistance dédié."""
    h, w = stdscr.getmaxyx()
    curses.curs_set(1)

    while True:
        stdscr.clear()
        draw_header_fn(stdscr, "EXO", "INITIALISATION D'UN NOUVEL EXERCICE")

        stdscr.addstr(6, 4, "Saisissez l'année à initialiser (4 chiffres) : ")
        stdscr.addstr(
            8,
            4,
            "Action : La structure du plan comptable de l'année précédente sera reconduite.",
            curses.A_DIM,
        )
        stdscr.addstr(
            h - 2, 2, " [ENTRÉE] Confirmer et initialiser   [Q] Annuler", curses.A_DIM
        )

        x_pos = 4 + len("Saisissez l'année à initialiser (4 chiffres) : ")
        stdscr.move(6, x_pos)
        stdscr.refresh()

        curses.echo()
        saisie_octets = stdscr.getstr(6, x_pos, 4)
        curses.noecho()
        curses.curs_set(0)

        saisie = saisie_octets.decode("utf-8", errors="replace").strip()

        if saisie.lower() in ("q", ""):
            break
        if not saisie.isdigit() or len(saisie) != 4:
            stdscr.addstr(
                h - 1, 2, "!! ANNEE INVALIDE : Entrez 4 chiffres !!", curses.A_REVERSE
            )
            stdscr.refresh()
            stdscr.getch()
            continue

        annee_cible = int(saisie)
        annee_precedente = annee_cible - 1

        ok, msg = initialiser_nouvel_exercice_contexte(annee_cible, annee_precedente)

        stdscr.move(h - 1, 2)
        stdscr.clrtoeol()
        stdscr.addstr(
            h - 1, 2, f" {msg} ", curses.color_pair(2 if ok else 4) | curses.A_BOLD
        )
        stdscr.refresh()
        stdscr.getch()
        break

    curses.curs_set(0)


# === MORCEAU 2/2 : DÉS-INITIALISATION D'EXERCICE ===
def formulaire_des_initialisation_exercice(stdscr, draw_header_fn):
    """Masque de saisie pour supprimer la structure d'un exercice vierge."""
    h, w = stdscr.getmaxyx()
    curses.curs_set(1)

    while True:
        stdscr.clear()
        draw_header_fn(stdscr, "EXO", "DES-INITIALISATION D'UN EXERCICE VIERGE")

        stdscr.addstr(6, 4, "Saisissez l'année à dés-initialiser (4 chiffres) : ")
        stdscr.addstr(
            8,
            4,
            "Attention : Cela supprimera le plan de comptes et l'exercice de la base de données.",
            curses.A_DIM,
        )
        stdscr.addstr(
            9,
            4,
            "Sécurité : L'opération échouera si des écritures comptables existent.",
            curses.color_pair(4) | curses.A_BOLD,
        )
        stdscr.addstr(
            h - 2, 2, " [ENTRÉE] Confirmer la suppression   [Q] Annuler", curses.A_DIM
        )

        x_pos = 4 + len("Saisissez l'année à dés-initialiser (4 chiffres) : ")
        stdscr.move(6, x_pos)
        stdscr.refresh()

        curses.echo()
        saisie_octets = stdscr.getstr(6, x_pos, 4)
        curses.noecho()
        curses.curs_set(0)
        saisie = saisie_octets.decode("utf-8", errors="replace").strip()

        if saisie.lower() in ("q", ""):
            break
        if not saisie.isdigit() or len(saisie) != 4:
            stdscr.addstr(
                h - 1, 2, "!! ANNEE INVALIDE : Entrez 4 chiffres !!", curses.A_REVERSE
            )
            stdscr.refresh()
            stdscr.getch()
            continue

        annee_cible = int(saisie)

        if annee_cible == session.obtenir_exercice_actif():
            stdscr.addstr(
                h - 1,
                2,
                "!! REFUS : Impossible de dés-initialiser l'exercice actif de votre session !!",
                curses.A_REVERSE,
            )
            stdscr.refresh()
            stdscr.getch()
            break

        ok, msg = des_initialiser_exercice_contexte(annee_cible)

        stdscr.move(h - 1, 2)
        stdscr.clrtoeol()
        stdscr.addstr(
            h - 1, 2, f" {msg} ", curses.color_pair(2 if ok else 4) | curses.A_BOLD
        )
        stdscr.refresh()
        stdscr.getch()
        break

    curses.curs_set(0)
