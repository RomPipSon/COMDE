"""Interface Curses des traitements et contrôles automatiques exécutés à l'ouverture."""

import curses

from modules.ouverture_auto import analyser_taches_ouverture
from ui.composants_ui import afficher_message_bas, safe_addstr


def _afficher_popup_tache_ouverture(stdscr, tache: dict) -> bool:
    """Affiche un pop-up récapitulatif d'une tâche d'ouverture et retourne True si confirmée."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    elements = tache.get("elements") or []
    nb_apercu = min(5, len(elements))

    h_pop = min(max(11, 9 + nb_apercu), max(11, h_s - 2))
    w_pop = min(74, max(54, w_s - 4))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" {tache['titre']} "[: w_pop - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            win, 2, 3, tache["resume"][: w_pop - 6], curses.color_pair(3) | curses.A_BOLD
        )

        y_cur = 4
        for idx, el in enumerate(elements[:nb_apercu]):
            if y_cur >= h_pop - 4:
                break
            ligne = (
                f" • {el['date_echeance']} | {el['libelle'][:32]:<32} | "
                f"{float(el['montant']):>9.2f} EUR"
            )
            safe_addstr(win, y_cur, 3, ligne[: w_pop - 6], curses.color_pair(1))
            y_cur += 1

        if len(elements) > nb_apercu and y_cur < h_pop - 4:
            safe_addstr(
                win,
                y_cur,
                3,
                f"   ... et {len(elements) - nb_apercu} autre(s) échéance(s).",
                curses.A_DIM,
            )

        safe_addstr(
            win,
            h_pop - 3,
            3,
            tache["question"][: w_pop - 6],
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            h_pop - 2,
            3,
            "[O] Oui (Comptabiliser maintenant)    [N] Non (Plus tard)",
            curses.A_BOLD,
        )

        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("o"), ord("O"), 10):
            return True
        if key in (ord("n"), ord("N"), ord("q"), ord("Q"), 27):
            return False


def executer_traitements_ouverture_ui(
    stdscr, date_reference=None, afficher_si_vide: bool = False
) -> None:
    """Lance les contrôles d'ouverture et propose à l'utilisateur d'exécuter les tâches détectées."""
    taches = analyser_taches_ouverture(date_reference=date_reference)
    h_s, _ = stdscr.getmaxyx()
    if not taches:
        if afficher_si_vide:
            afficher_message_bas(
                stdscr,
                h_s,
                "Aucun traitement ou contrôle automatique à exécuter pour cette date.",
                est_erreur=False,
            )
        return

    for tache in taches:
        if _afficher_popup_tache_ouverture(stdscr, tache):
            ok, msg, _ = tache["executer"]()
            afficher_message_bas(stdscr, h_s, msg, est_erreur=not ok)
