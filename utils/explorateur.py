# === DÉBUT MORCEAU 1/2 : EXPLORATEUR DE FICHIERS (CSV / OFX) ===
import curses
import os

from modules.comptabilite.journal_data import integrer_fichier_pivot_csv


def selectionner_fichier(
    stdscr,
    extensions_autorisees: list[str] | tuple[str, ...] = (".csv",),
    titre: str = "EXPLO_FICHIER : SÉLECTION DU FICHIER SOURCE",
    dossier_initial: str | None = None,
):
    """Explorateur de fichiers interactif en mode texte (curses) filtré par extension."""
    import core.parametres as parametres

    curses.curs_set(0)
    base_dir = (
        dossier_initial
        if dossier_initial and os.path.isdir(dossier_initial)
        else parametres.obtenir_dossier_imports_defaut()
    )
    dossier_courant = os.path.normpath(os.path.abspath(base_dir))
    exts_norm = tuple(
        ext.lower() if ext.startswith(".") else f".{ext.lower()}"
        for ext in extensions_autorisees
    )

    current_row = 0
    scroll_offset = 0

    while True:
        try:
            elements = sorted(os.listdir(dossier_courant))
            dossiers = [".."] + [
                e
                for e in elements
                if os.path.isdir(os.path.join(dossier_courant, e))
                and not e.startswith(".")
            ]
            fichiers = [
                e
                for e in elements
                if os.path.isfile(os.path.join(dossier_courant, e))
                and e.lower().endswith(exts_norm)
            ]
            liste_affichage = dossiers + fichiers
        except Exception:
            liste_affichage = [".."]

        if current_row >= len(liste_affichage):
            current_row = max(0, len(liste_affichage) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()

        header_text = f" {titre} "
        stdscr.addstr(0, 0, header_text[: w - 1], curses.A_REVERSE | curses.A_BOLD)

        dossier_affichage = f" Emplacement : {dossier_courant}"
        if h > 2:
            stdscr.addstr(2, 2, dossier_affichage[: w - 3], curses.A_BOLD)

        header_table = f" {'NOM DU FICHIER OU DOSSIER':<50} | {'TYPE':<10}"
        if h > 4:
            stdscr.addstr(4, 2, header_table[: w - 3], curses.A_UNDERLINE)

        max_display_rows = max(1, h - 9)

        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(liste_affichage))
        ):
            nom = liste_affichage[idx]
            chemin_complet = os.path.join(dossier_courant, nom)

            if nom == "..":
                type_str = "[PARENT]"
            elif os.path.isdir(chemin_complet):
                type_str = "[DOSSIER]"
            else:
                ext_aff = os.path.splitext(nom)[1].upper().lstrip(".") or "FICHIER"
                type_str = f"[{ext_aff}]"

            line_str = f" {nom:<50} | {type_str:<10}"

            row_y = 6 + (idx - scroll_offset)
            if row_y < h - 3:
                if idx == current_row:
                    stdscr.addstr(
                        row_y,
                        2,
                        line_str[: w - 3],
                        curses.color_pair(2) | curses.A_BOLD
                        if curses.has_colors()
                        else curses.A_REVERSE,
                    )
                else:
                    stdscr.addstr(
                        row_y,
                        2,
                        line_str[: w - 3],
                        curses.color_pair(1)
                        if curses.has_colors()
                        else curses.A_NORMAL,
                    )

        footer = (
            " [↑/↓] Naviguer   [ENTRÉE/→] Ouvrir/Sélectionner   [←/Ret.Arr] Remonter   [H/~] Home   [Q/ÉCHAP] Annuler"
        )
        stdscr.addstr(h - 2, 2, footer[: w - 3], curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()

        if key == curses.KEY_UP:
            if current_row > 0:
                current_row -= 1
                if current_row < scroll_offset:
                    scroll_offset = current_row
        elif key == curses.KEY_DOWN:
            if current_row < len(liste_affichage) - 1:
                current_row += 1
                if current_row >= scroll_offset + max_display_rows:
                    scroll_offset = current_row - max_display_rows + 1
        elif key in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8):
            parent = os.path.dirname(os.path.normpath(dossier_courant))
            if parent and parent != dossier_courant:
                dossier_courant = parent
                current_row = 0
                scroll_offset = 0
        elif key in (ord("h"), ord("H"), ord("~")):
            home_dir = os.path.normpath(os.path.expanduser("~"))
            if os.path.isdir(home_dir):
                dossier_courant = home_dir
                current_row = 0
                scroll_offset = 0
        elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT):
            if not liste_affichage:
                continue
            selection = liste_affichage[current_row]
            chemin_selection = os.path.normpath(
                os.path.join(dossier_courant, selection)
            )

            if selection == "..":
                parent = os.path.dirname(os.path.normpath(dossier_courant))
                if parent and parent != dossier_courant:
                    dossier_courant = parent
                current_row = 0
                scroll_offset = 0
            elif os.path.isdir(chemin_selection):
                dossier_courant = chemin_selection
                current_row = 0
                scroll_offset = 0
            elif os.path.isfile(chemin_selection) and key != curses.KEY_RIGHT:
                return chemin_selection
        elif key in (27, ord("q"), ord("Q")):
            return None


def selectionner_fichier_balance(stdscr):
    """Explorateur de fichiers CSV pour le plan de comptes ou la balance."""
    return selectionner_fichier(
        stdscr,
        extensions_autorisees=(".csv",),
        titre="EXPLO_FICHIER : SÉLECTION DU PLAN DE COMPTES SOURCE (CSV)",
    )


# === FIN MORCEAU 1/2 : EXPLORATEUR DE FICHIERS (CSV / OFX) ===
# === DÉBUT MORCEAU 2/2 : FORMULAIRE D'IMPORTATION FICHIER PIVOT CSV ===
def formulaire_importation_pivot(stdscr, draw_header_fn):
    """Sélectionne un fichier pivot CSV et déclenche l'intégration comptable anti-doublon."""
    chemin_csv = selectionner_fichier(
        stdscr,
        extensions_autorisees=(".csv",),
        titre="IMPORT_PIVOT : SÉLECTION DU FICHIER PIVOT CSV",
    )
    if not chemin_csv:
        return

    stdscr.clear()
    h, w = stdscr.getmaxyx()
    draw_header_fn(stdscr, "PIV", "IMPORTATION DEPUIS FICHIER PIVOT CSV")

    stdscr.addstr(
        5,
        2,
        f"Fichier sélectionné : {os.path.basename(chemin_csv)}"[: max(1, w - 4)],
        curses.A_BOLD,
    )
    stdscr.addstr(7, 2, "Analyse et intégration en cours...", curses.A_DIM)
    stdscr.refresh()

    ok, msg = integrer_fichier_pivot_csv(chemin_csv)

    stdscr.move(7, 2)
    stdscr.clrtoeol()
    attr = (
        curses.color_pair(2) | curses.A_BOLD
        if ok
        else (curses.A_REVERSE | curses.A_BOLD)
    )
    stdscr.addstr(7, 2, f" {msg} "[: max(1, w - 4)], attr)
    stdscr.addstr(
        h - 2,
        2,
        " Appuyez sur une touche pour revenir au menu... ",
        curses.A_DIM,
    )
    stdscr.refresh()
    stdscr.getch()


# === FIN MORCEAU 2/2 : FORMULAIRE D'IMPORTATION FICHIER PIVOT CSV ===
