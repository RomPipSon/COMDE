import curses

import core.session as session
from modules.plan_comptable.comptes_data import (
    inserer_nouveau_compte,
    inverser_sens_naturel_compte,
    mass_lier_enfants,
    mettre_a_jour_compte,
    mettre_a_jour_parent_lien,
    obtenir_budg_compte,
    obtenir_plan_comptes_hierarchique,
    supprimer_compte_et_detacher,
    verifier_mouvements_et_compte,
)
from ui.plan_comptable_ui.formulaires import (
    afficher_formulaire_saisie,
    selectionner_compte_parent_visuel,
    selectionner_enfants_en_masse_visuel,
)


def consulter_plan_de_comptes(stdscr, draw_header_fn):
    """Tableau de bord interactif du plan de comptes - Interface Curses épurée."""
    filtre_str = ""
    current_row = 0
    scroll_offset = 0

    while True:
        comptes = obtenir_plan_comptes_hierarchique(filtre_str)
        if current_row >= len(comptes):
            current_row = max(0, len(comptes) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "CPC", "MAINTENANCE PLAN DE COMPTES")

        header_table = f" {'NOUVEAU':<8} | {'ANCIEN':<7} | {'LIBELLE COMPTABLE':<44} | {'PARENT':<7} | {'TYPE':<8} | {'SENS':<4}"
        stdscr.addstr(
            5, 2, header_table[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_display_rows = h - 11
        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(comptes))
        ):
            (
                c_id_item,
                c_anc,
                c_lib,
                niveau,
                c_classe,
                c_parent,
                type_racine,
                sns,
                budg,
            ) = comptes[idx]
            parent_affichage = c_parent if c_parent else "-"

            # Récupération du sens naturel (colonne budget retirée : pilotée par XML)
            sns_cpt, _ = obtenir_budg_compte(c_id_item, sns, budg)

            indent = (
                "  " * (niveau - 1) + "└── "
                if niveau > 0 and parent_affichage != "-"
                else ("" if niveau == 0 else "    ")
            )
            statut = (
                "CLASSE"
                if niveau == 0
                else (f"RAC {type_racine}" if type_racine > 0 else "Mouvemt.")
            )
            ancien_affichage = str(c_anc) if c_anc else ""

            line_str = f" {c_id_item:<8} | {ancien_affichage:<7} | {indent + c_lib[: max(0, 44 - len(indent))]:<44} | {parent_affichage:<7} | {statut:<8} | {sns_cpt:^4}"
            row_y = 7 + (idx - scroll_offset)
            if row_y < h - 3:
                attr = (
                    curses.color_pair(3) | curses.A_BOLD
                    if niveau == 0
                    else (
                        curses.color_pair(4) | curses.A_BOLD
                        if type_racine > 0
                        else curses.color_pair(1)
                    )
                )
                stdscr.addstr(
                    row_y,
                    2,
                    line_str[: w - 3],
                    curses.color_pair(2) | curses.A_BOLD
                    if idx == current_row
                    else attr,
                )

        stdscr.addstr(
            h - 3,
            2,
            " [C] Créer   [M] Modifier   [S] Supprimer   [O] Inverser Sens   [R] Rattacher",
            curses.A_BOLD,
        )
        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Défiler   [F] Filtrer   [Q] Retour au Menu Général",
            curses.A_DIM,
        )
        stdscr.refresh()
        key = stdscr.getch()

        if key in (ord("q"), ord("Q")):
            break
        elif key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            if current_row < scroll_offset:
                scroll_offset = current_row
        elif key == curses.KEY_DOWN and current_row < len(comptes) - 1:
            current_row += 1
            if current_row >= scroll_offset + max_display_rows:
                scroll_offset = current_row - max_display_rows + 1

        elif key in (ord("o"), ord("O")) and comptes:
            c_id = comptes[current_row][0]
            inverser_sens_naturel_compte(c_id)

        elif key in (ord("f"), ord("F")):
            curses.curs_set(1)
            curses.echo()
            stdscr.move(h - 1, 2)
            stdscr.clrtoeol()
            stdscr.addstr(h - 1, 2, "Recherche textuelle : ")
            filtre_str = (
                stdscr.getstr(h - 1, 24, 20).decode("utf-8", errors="replace").strip()
            )
            curses.noecho()
            curses.curs_set(0)
            current_row = 0
            scroll_offset = 0

        elif key in (ord("c"), ord("C")):
            nid, nanc, nlib, _ = afficher_formulaire_saisie(
                stdscr, "AJOUT D'UN COMPTE (1 À 5 CHIFFRES)", draw_header_fn
            )
            if nid and nid.isdigit() and (1 <= len(nid) <= 5):
                ok, err = inserer_nouveau_compte(nid, nanc, nlib)
                if not ok:
                    stdscr.addstr(h - 1, 2, f"Erreur : {err}", curses.A_REVERSE)
                    stdscr.getch()

        elif key in (ord("m"), ord("M")) and comptes:
            c_id, c_anc, c_lib, _, _, _, type_racine, _, _ = comptes[current_row]
            deja_mouvemente = verifier_mouvements_et_compte(c_id)

            titre_formulaire = f"MODIFICATION DU COMPTE {c_id}"
            if deja_mouvemente:
                titre_formulaire += " (MOUVEMENTS TROUVÉS : LIBELLÉ UNIQUEMENT)"

            nid, nanc, nlib, _ = afficher_formulaire_saisie(
                stdscr,
                titre_formulaire,
                draw_header_fn,
                c_id,
                str(c_anc or ""),
                c_lib,
                type_racine,
            )

            if deja_mouvemente:
                nid = c_id
            nid = nid if nid != "" else c_id
            nanc = nanc if nanc != "" else (str(c_anc) if c_anc else "")
            nlib = nlib if nlib != "" else c_lib

            if nid and nid.isdigit() and (1 <= len(nid) <= 5):
                ok, err = mettre_a_jour_compte(nid, nanc, nlib, c_id)
                if not ok:
                    stdscr.addstr(h - 1, 2, f"Erreur : {err}", curses.A_REVERSE)
                    stdscr.getch()

        elif key in (ord("s"), ord("S")) and comptes:
            c_id = comptes[current_row][0]
            if verifier_mouvements_et_compte(c_id):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! REFUS : Mouvements existants. Suppression interdite !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                continue
            supprimer_compte_et_detacher(c_id)

        elif key in (ord("r"), ord("R")) and comptes:
            c_id, _, _, _, _, _, type_racine, _, _ = comptes[current_row]
            if type_racine == 0:
                nouveau_parent = selectionner_compte_parent_visuel(
                    stdscr,
                    c_id,
                    lambda: obtenir_plan_comptes_hierarchique(""),
                    draw_header_fn,
                )
                if nouveau_parent:
                    mettre_a_jour_parent_lien(nouveau_parent, c_id)
            else:
                enfants_coches = selectionner_enfants_en_masse_visuel(
                    stdscr,
                    c_id,
                    lambda: obtenir_plan_comptes_hierarchique(""),
                    draw_header_fn,
                )
                if enfants_coches:
                    mass_lier_enfants(c_id, enfants_coches)
