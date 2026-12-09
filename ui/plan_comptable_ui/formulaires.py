import curses

from modules.plan_comptable.comptes_data import est_ancetre_de


def selectionner_compte_parent_visuel(
    stdscr, id_compte_actif, get_comptes_fn, draw_header_fn
):
    """Affiche uniquement les comptes racines éligibles pour devenir le parent du compte actif."""
    curses.curs_set(0)
    current_row = 0
    scroll_offset = 0

    while True:
        tous_les_comptes = get_comptes_fn()

        comptes_eligibles = [
            c
            for c in tous_les_comptes
            if len(c[0]) < 5
            and c[0] != id_compte_actif
            and not est_ancetre_de(c[0], id_compte_actif)
        ]

        if current_row >= len(comptes_eligibles):
            current_row = max(0, len(comptes_eligibles) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "RCH",
            f"RATTACHEMENT : SÉLECTIONNER LE PARENT DE [{id_compte_actif}]",
        )

        header_table = f" {'RACINE TARGET':<15} | {'LIBELLÉ COMPTABLE':<50}"
        stdscr.addstr(
            5, 2, header_table[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_display_rows = h - 9
        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(comptes_eligibles))
        ):
            # CORRECTIF COPILOT : Dépaquetage flexible (*_) pour absorber les 9 éléments du tuple
            c_id, _, c_lib, niveau, *_ = comptes_eligibles[idx]

            indent = "  " * niveau
            line_str = f" {c_id:<15} | {indent + c_lib[: 50 - len(indent)]:<50}"
            row_y = 7 + (idx - scroll_offset)

            if row_y < h - 2:
                if idx == current_row:
                    stdscr.addstr(
                        row_y,
                        2,
                        line_str[: w - 3],
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    stdscr.addstr(row_y, 2, line_str[: w - 3], curses.color_pair(1))

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Naviguer   [ENTRÉE] Confirmer le choix du parent   [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            if current_row < scroll_offset:
                scroll_offset = current_row
        elif key == curses.KEY_DOWN and current_row < len(comptes_eligibles) - 1:
            current_row += 1
            if current_row >= scroll_offset + max_display_rows:
                scroll_offset = current_row - max_display_rows + 1
        elif key == 10:
            return comptes_eligibles[current_row][0] if comptes_eligibles else None
        elif key in (ord("q"), ord("Q")):
            return None


def afficher_formulaire_saisie(
    stdscr,
    titre,
    draw_header_fn,
    id_defaut="",
    anc_defaut="",
    lib_defaut="",
    racine_defaut=0,
):
    """Formulaire graphique d'édition de compte avec support robuste des accents français."""
    curses.curs_set(1)
    h, w = stdscr.getmaxyx()

    champs = [
        {
            "label": "1. NUMÉRO COMPTE (1-5 chiffres) : ",
            "val": str(id_defaut),
            "max": 5,
        },
        {
            "label": "2. ANCIEN NUMÉRO COMPTE       : ",
            "val": str(anc_defaut),
            "max": 10,
        },
        {"label": "3. LIBELLÉ DU COMPTE         : ", "val": str(lib_defaut), "max": 35},
        {"label": "4. TYPE (Automatique)        : ", "val": "Calculé", "max": 10},
    ]

    current_field = 0
    pos_x = 55

    while True:
        stdscr.clear()
        draw_header_fn(stdscr, "FRM", titre)

        for idx, champ in enumerate(champs):
            y = 5 + (idx * 2)
            if idx == current_field:
                stdscr.addstr(
                    y, 4, champ["label"], curses.color_pair(3) | curses.A_BOLD
                )
                if idx == 3:  # Le type est en lecture seule
                    stdscr.addstr(y, pos_x, f"[{champ['val']:<{champ['max']}}]")
                else:
                    stdscr.addstr(
                        y, pos_x, f"[{champ['val']:<{champ['max']}}]", curses.A_REVERSE
                    )
            else:
                stdscr.addstr(y, 4, champ["label"], curses.color_pair(1))
                stdscr.addstr(y, pos_x, f"[{champ['val']:<{champ['max']}}]")

        y_btn = 5 + (len(champs) * 2) + 2
        if current_field == len(champs) - 1:  # On saute le champ type bloqué
            current_field = len(champs)

        if current_field == len(champs):
            stdscr.addstr(
                y_btn,
                15,
                "[ ENREGISTRER LES MODIFICATIONS ]",
                curses.color_pair(2) | curses.A_BOLD,
            )
            stdscr.addstr(y_btn, 55, "[ Annuler ]", curses.color_pair(1))
        elif current_field == len(champs) + 1:
            stdscr.addstr(
                y_btn, 15, "[ Enregistrer les modifications ]", curses.color_pair(1)
            )
            stdscr.addstr(
                y_btn,
                55,
                "[ ANNULER L'OPÉRATION ]",
                curses.color_pair(2) | curses.A_BOLD,
            )
        else:
            stdscr.addstr(
                y_btn, 15, "[ Enregistrer les modifications ]", curses.color_pair(1)
            )
            stdscr.addstr(y_btn, 55, "[ Annuler ]", curses.color_pair(1))

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] ou [TAB] Naviguer   [ENTRÉE] Sélectionner / Enregistrer",
            curses.A_DIM,
        )

        if current_field < len(champs) - 1:
            stdscr.move(
                5 + (current_field * 2), pos_x + len(champs[current_field]["val"]) + 1
            )
        else:
            stdscr.move(y_btn, 16 if current_field == len(champs) else 56)

        stdscr.refresh()
        key = stdscr.getch()

        if key in (curses.KEY_DOWN, 9):
            current_field = (current_field + 1) % (len(champs) + 2)
            if current_field == 3:
                current_field = 4
        elif key == curses.KEY_UP:
            current_field = (current_field - 1) % (len(champs) + 2)
            if current_field == 3:
                current_field = 2
        elif key == 10:
            if current_field == len(champs):
                break
            elif current_field == len(champs) + 1:
                curses.curs_set(0)
                return id_defaut, anc_defaut, lib_defaut, racine_defaut
            else:
                curses.echo()
                y_actuel = 5 + (current_field * 2)
                stdscr.move(y_actuel, pos_x + 1)
                stdscr.clrtoeol()
                stdscr.addstr(
                    y_actuel, pos_x, f"[{' ' * champs[current_field]['max']}]"
                )
                stdscr.move(y_actuel, pos_x + 1)

                # Récupération des octets bruts saisis dans le terminal
                octets_saisis = stdscr.getstr(
                    y_actuel, pos_x + 1, champs[current_field]["max"]
                )

                # CORRECTIF : Essai de décodage UTF-8 tolérant, et repli vers latin-1 si un accent brut arrive
                try:
                    saisie = octets_saisis.decode("utf-8", errors="replace").strip()
                except Exception:
                    saisie = octets_saisis.decode("latin-1", errors="ignore").strip()

                curses.noecho()
                if saisie != "":
                    champs[current_field]["val"] = saisie

    curses.curs_set(0)
    val_id = champs[0]["val"]
    val_anc = champs[1]["val"]
    val_lib = champs[2]["val"]

    return val_id, val_anc, val_lib, racine_defaut


def selectionner_enfants_en_masse_visuel(
    stdscr, id_racine_parent, get_comptes_fn, draw_header_fn
):
    """Affiche les comptes commençant par le même préfixe pour un cochage en masse."""
    curses.curs_set(0)
    current_row = 0
    scroll_offset = 0

    tous_les_comptes = get_comptes_fn()
    comptes_candidats = [
        c
        for c in tous_les_comptes
        if c[0].startswith(id_racine_parent) and c[0] != id_racine_parent
    ]

    if not comptes_candidats:
        return None

    etats_coches = {c[0]: False for c in comptes_candidats}

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "MAS", f"RAPPROCHEMENT EN MASSE POUR LA RACINE [{id_racine_parent}]"
        )

        header_table = f" {'STATUT':<6} | {'COMPTE':<9} | {'LIBELLÉ COMPTABLE':<50}"
        stdscr.addstr(
            5, 2, header_table[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_display_rows = h - 9
        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(comptes_candidats))
        ):
            # CORRECTIF COPILOT : Dépaquetage flexible (*_) pour absorber les 9 éléments du tuple
            c_id, _, c_lib, niveau, *_ = comptes_candidats[idx]

            symbole_coche = "[*]" if etats_coches[c_id] else "[ ]"
            indent = "  " * niveau
            line_str = f" {symbole_coche:<6} | {c_id:<9} | {indent + c_lib[: 50 - len(indent)]:<50}"
            row_y = 7 + (idx - scroll_offset)

            if row_y < h - 2:
                if idx == current_row:
                    stdscr.addstr(
                        row_y,
                        2,
                        line_str[: w - 3],
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    stdscr.addstr(row_y, 2, line_str[: w - 3], curses.color_pair(1))

        stdscr.addstr(
            h - 2,
            2,
            " [ESPACE] Cocher/Décocher   [ENTRÉE] Valider le groupement   [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            if current_row < scroll_offset:
                scroll_offset = current_row
        elif key == curses.KEY_DOWN and current_row < len(comptes_candidats) - 1:
            current_row += 1
            if current_row >= scroll_offset + max_display_rows:
                scroll_offset = current_row - max_display_rows + 1
        elif key == ord(" "):
            c_id_actif = comptes_candidats[current_row][0]
            etats_coches[c_id_actif] = not etats_coches[c_id_actif]
        elif key == 10:
            return [c_id for c_id, coche in etats_coches.items() if coche]
        elif key in (ord("q"), ord("Q")):
            return None


def chercher_et_selectionner_compte_saisie(stdscr, get_comptes_fn, draw_header_fn):
    """Affiche une liste filtrable pour chercher et sélectionner un compte à 5 chiffres."""
    curses.curs_set(0)
    current_row = 0
    scroll_offset = 0
    filtre_str = ""

    while True:
        # On récupère les comptes et on ne garde que les comptes mouvementables (longueur = 5)
        tous_les_comptes = get_comptes_fn(filtre_str)
        comptes_eligibles = [c for c in tous_les_comptes if len(c[0]) == 5]

        if current_row >= len(comptes_eligibles):
            current_row = max(0, len(comptes_eligibles) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "RCH", "RECHERCHE DE COMPTE POUR IMPUTATION")

        stdscr.addstr(
            4,
            2,
            f"Filtre actif : {filtre_str if filtre_str else 'Aucun (Pressez [F] pour chercher)'}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        header_table = f" {'COMPTE':<8} | {'LIBELLÉ COMPTABLE':<50}"
        stdscr.addstr(
            6, 2, header_table[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_display_rows = h - 11
        for idx in range(
            scroll_offset, min(scroll_offset + max_display_rows, len(comptes_eligibles))
        ):
            c_id, _, c_lib, _, _, _, _ = comptes_eligibles[idx]

            line_str = f" {c_id:<8} | {c_lib[:50]:<50}"
            row_y = 8 + (idx - scroll_offset)

            if row_y < h - 2:
                if idx == current_row:
                    stdscr.addstr(
                        row_y,
                        2,
                        line_str[: w - 3],
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    stdscr.addstr(row_y, 2, line_str[: w - 3], curses.color_pair(1))

        stdscr.addstr(
            h - 2,
            2,
            " [F] Filtrer/Chercher   [ENTRÉE] Sélectionner le compte   [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            if current_row < scroll_offset:
                scroll_offset = current_row
        elif key == curses.KEY_DOWN and current_row < len(comptes_eligibles) - 1:
            current_row += 1
            if current_row >= scroll_offset + max_display_rows:
                scroll_offset = current_row - max_display_rows + 1

        elif key in (ord("f"), ord("F")):
            curses.curs_set(1)
            curses.echo()
            stdscr.move(h - 1, 2)
            stdscr.clrtoeol()
            stdscr.addstr(h - 1, 2, "Chercher (N° ou Texte) : ")
            filtre_str = (
                stdscr.getstr(h - 1, 25, 20).decode("utf-8", errors="replace").strip()
            )
            curses.noecho()
            curses.curs_set(0)
            current_row = 0
            scroll_offset = 0

        elif key == 10:  # Entrée
            return comptes_eligibles[current_row][0] if comptes_eligibles else ""
        elif key in (ord("q"), ord("Q")):
            return ""
