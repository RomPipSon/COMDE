# === MORCEAU 1/3 : IMPORTS & POPUP DÉTAIL PIÈCE ===
import curses

from modules.comptabilite.grand_livre_data import (
    lister_comptes_grand_livre,
    obtenir_detail_operation,
    obtenir_infos_compte,
    obtenir_mouvements_grand_livre,
)
from ui.composants_ui import selectionner_compte_depuis_plan


def _afficher_popup_detail_operation(stdscr, draw_header_fn, id_op):
    """Affiche le détail complet de la pièce comptable (contreparties, commentaire, banque)."""
    op, lignes = obtenir_detail_operation(id_op)
    if not op:
        return

    _, num_piece, date_op, libelle_op, commentaire, comm_imp = op
    num_affiche = num_piece if num_piece is not None else id_op
    from modules.comptabilite.journal_data import obtenir_auteurs_operation

    auteurs = obtenir_auteurs_operation(id_op)
    info_auteur = ""
    if auteurs["cree_par"]:
        if auteurs["modifie_par"] and auteurs["modifie_par"] != auteurs["cree_par"]:
            info_auteur = f"   |   Créée par : {auteurs['cree_par']} (modifiée par {auteurs['modifie_par']})"
        else:
            info_auteur = f"   |   Auteur : {auteurs['cree_par']}"

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "GLV", f"DÉTAIL DE LA PIÈCE COMPTABLE N° {num_affiche}")

        ligne_date = f"Date opération : {date_op}{info_auteur}"
        stdscr.addstr(4, 2, ligne_date[: max(10, w - 4)], curses.A_BOLD)
        stdscr.addstr(5, 2, f"Libellé pièce  : {libelle_op[: w - 20]}")

        if commentaire:
            attr_comm = (
                curses.color_pair(4) | curses.A_BOLD
                if comm_imp
                else curses.color_pair(1)
            )
            prefixe = "ALERTE NOTE    : " if comm_imp else "Commentaire    : "
            stdscr.addstr(6, 2, f"{prefixe}{commentaire[: w - 20]}", attr_comm)

        header_str = (
            f" {'COMPTE':<7} | {'LIBELLÉ DU COMPTE':<28} | {'DÉBIT':>11} | "
            f"{'CRÉDIT':>11} | {'RAPPROCHEMENT':<18}"
        )
        stdscr.addstr(
            8, 2, header_str[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        tot_d = 0.0
        tot_c = 0.0
        for idx, l in enumerate(lignes):
            cpt, lib_cpt, deb, cred, est_rap, type_rap, date_bq = l
            tot_d += deb
            tot_c += cred
            str_d = f"{deb:.2f}" if deb > 0 else ""
            str_c = f"{cred:.2f}" if cred > 0 else ""

            if est_rap:
                info_rap = f"Oui ({type_rap})" + (f" {date_bq}" if date_bq else "")
            else:
                info_rap = "Non pointé"

            row_str = (
                f" {cpt:<7} | {lib_cpt[:28]:<28} | {str_d:>11} | "
                f"{str_c:>11} | {info_rap[:18]:<18}"
            )
            if 10 + idx < h - 4:
                stdscr.addstr(10 + idx, 2, row_str[: w - 3], curses.color_pair(1))

        y_tot = min(11 + len(lignes), h - 4)
        tot_str = (
            f" {'TOTAL':<7} | {'ÉQUILIBRE DE LA PIÈCE':<28} | {tot_d:>11.2f} | "
            f"{tot_c:>11.2f} |"
        )
        stdscr.addstr(y_tot, 2, tot_str[: w - 3], curses.color_pair(4) | curses.A_BOLD)

        stdscr.addstr(
            h - 1, 2, " [Q / ÉCHAP / ENTRÉE] Revenir au Grand Livre", curses.A_DIM
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27, 10):
            break


# === MORCEAU 2/3 : ÉCRAN PRINCIPAL & RENDU DES LIGNES ===
def _trouver_index_compte(comptes, id_compte):
    """Retourne l'index du compte dans la liste des tuples Grand Livre, ou None."""
    if not id_compte or not comptes:
        return None
    cible = str(id_compte).strip()
    for i, c in enumerate(comptes):
        if str(c[0]).strip() == cible:
            return i
    return None


def afficher_grand_livre(stdscr, draw_header_fn, compte_initial=None):
    """Écran principal du Grand Livre des comptes (Option 1 : Plein écran)."""
    curses.curs_set(0)
    uniquement_mouvementes = True
    filtre_rappro = "TOUS"  # Cycle : TOUS -> NON_RAPPROCHES -> RAPPROCHES
    filtre_texte = ""
    current_row = 0
    scroll_offset = 0

    comptes = lister_comptes_grand_livre(uniquement_mouvementes)
    if not comptes:
        uniquement_mouvementes = False
        comptes = lister_comptes_grand_livre(False)

    idx_compte = 0
    compte_racine_actif = None
    if compte_initial:
        cible_init = str(compte_initial).strip()
        if 0 < len(cible_init) < 5:
            infos_rac = obtenir_infos_compte(cible_init)
            if infos_rac:
                compte_racine_actif = infos_rac
        elif comptes:
            idx_trouve = _trouver_index_compte(comptes, cible_init)
            if idx_trouve is not None:
                idx_compte = idx_trouve
            elif uniquement_mouvementes:
                uniquement_mouvementes = False
                comptes = lister_comptes_grand_livre(False)
                idx_trouve = _trouver_index_compte(comptes, cible_init)
                if idx_trouve is not None:
                    idx_compte = idx_trouve

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "GLV", "GRAND LIVRE DES COMPTES")

        if not comptes and not compte_racine_actif:
            stdscr.addstr(
                h // 2,
                4,
                "Aucun compte disponible pour l'exercice actif.",
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.addstr(h - 1, 2, " [Q] Quitter", curses.A_DIM)
            stdscr.refresh()
            if stdscr.getch() in (ord("q"), ord("Q"), 27):
                break
            continue

        if comptes and idx_compte >= len(comptes):
            idx_compte = max(0, len(comptes) - 1)

        mode_racine = compte_racine_actif is not None
        if mode_racine:
            id_compte, lib_compte, sens_naturel, classe_pcg = compte_racine_actif
        else:
            id_compte, lib_compte, sens_naturel, classe_pcg = comptes[idx_compte]
        lignes, totaux = obtenir_mouvements_grand_livre(
            id_compte,
            sens_naturel,
            filtre_rappro,
            filtre_texte,
            inclure_enfants=mode_racine,
        )

        if len(lignes) == 0:
            current_row = 0
        elif current_row >= len(lignes):
            current_row = len(lignes) - 1

        max_display_rows = max(1, h - 12)
        y_start = 8

        if current_row < scroll_offset:
            scroll_offset = current_row
        elif current_row >= scroll_offset + max_display_rows:
            scroll_offset = current_row - max_display_rows + 1

        # Bandeau d'information du compte actif
        sens_lib = "Débiteur" if sens_naturel == "D" else "Créditeur"
        if mode_racine:
            bandeau_cpt = (
                f" RACINE : {id_compte} - {lib_compte} "
                f"(Classe {classe_pcg} | Sens : {sens_lib} | Vue agrégée enfants)"
            )
        else:
            nav_pos = f"[{idx_compte + 1}/{len(comptes)}]"
            bandeau_cpt = (
                f" COMPTE {nav_pos} : {id_compte} - {lib_compte} "
                f"(Classe {classe_pcg} | Sens : {sens_lib})"
            )
        stdscr.addstr(4, 2, bandeau_cpt[: w - 3], curses.color_pair(4) | curses.A_BOLD)

        # Ligne d'état des filtres
        txt_rap = {
            "TOUS": "Tous",
            "NON_RAPPROCHES": "Non rapprochés",
            "RAPPROCHES": "Rapprochés",
        }[filtre_rappro]
        txt_mode_cpt = "Mouvementés" if uniquement_mouvementes else "Tous les comptes"
        txt_rech = f" | Recherche : '{filtre_texte}'" if filtre_texte else ""
        ligne_filtres = (
            f" Filtres -> Rappro : {txt_rap} | Périmètre : {txt_mode_cpt}{txt_rech}"
        )
        stdscr.addstr(5, 2, ligne_filtres[: w - 3], curses.A_DIM)

        # En-têtes de colonnes (colonne CPT supplémentaire en mode racine)
        if mode_racine:
            largeur_lib = max(10, w - 79)
            header_str = (
                f" {'DATE':<10} | {'N°OP':>5} | {'CPT':<5} | {'LIBELLÉ ÉCRITURE':<{largeur_lib}} | "
                f"{'R':^1} | {'DÉBIT':>10} | {'CRÉDIT':>10} | {'SOLDE':>11}"
            )
        else:
            largeur_lib = max(12, w - 71)
            header_str = (
                f" {'DATE':<10} | {'N°OP':>5} | {'LIBELLÉ ÉCRITURE':<{largeur_lib}} | "
                f"{'R':^1} | {'DÉBIT':>10} | {'CRÉDIT':>10} | {'SOLDE':>11}"
            )
        stdscr.addstr(
            7, 2, header_str[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        # Affichage des écritures
        if not lignes:
            stdscr.addstr(
                9,
                4,
                "Aucun mouvement enregistré pour ce compte avec les filtres actuels.",
                curses.A_DIM,
            )
        else:
            for idx in range(
                scroll_offset, min(scroll_offset + max_display_rows, len(lignes))
            ):
                mvt = lignes[idx]
                str_deb = f"{mvt['debit']:.2f}" if mvt["debit"] > 0 else ""
                str_crd = f"{mvt['credit']:.2f}" if mvt["credit"] > 0 else ""
                str_solde = f"{mvt['solde_progressif']:.2f}"

                # Indicateur compact R (Rapproché), F (Forcé) ou vide
                if mvt["est_rapproche"]:
                    flag_r = "F" if mvt["type_rappro"] == "FORCE" else "R"
                else:
                    flag_r = " "

                lib_aff = mvt["libelle"]
                if mvt["commentaire"]:
                    lib_aff = f"{lib_aff} [!]" if mvt["comm_imp"] else f"{lib_aff} [*]"

                if mode_racine:
                    row_str = (
                        f" {mvt['date_op']:<10} | {mvt['num_piece']:>5} | "
                        f"{mvt['id_compte']:<5} | {lib_aff[:largeur_lib]:<{largeur_lib}} | "
                        f"{flag_r:^1} | {str_deb:>10} | {str_crd:>10} | {str_solde:>11}"
                    )
                else:
                    row_str = (
                        f" {mvt['date_op']:<10} | {mvt['num_piece']:>5} | "
                        f"{lib_aff[:largeur_lib]:<{largeur_lib}} | {flag_r:^1} | "
                        f"{str_deb:>10} | {str_crd:>10} | {str_solde:>11}"
                    )
                row_y = y_start + (idx - scroll_offset)

                if row_y < h - 4:
                    if idx == current_row:
                        attr = curses.color_pair(2) | curses.A_BOLD
                    elif mvt["comm_imp"]:
                        attr = curses.color_pair(4)
                    else:
                        attr = curses.color_pair(1)
                    stdscr.addstr(row_y, 2, row_str[: w - 3], attr)

        # === MORCEAU 3/3 : TOTAUX, PIED DE PAGE & BOUCLE CLAVIER ===
        tot_d = totaux["total_debit"]
        tot_c = totaux["total_credit"]
        solde_fin = totaux["solde_final"]
        nb_mvt = totaux["nb_mouvements"]

        lbl_tot = f"TOTAUX PÉRIODE ({nb_mvt} mvt{'s' if nb_mvt > 1 else ''})"
        if mode_racine:
            tot_str = (
                f" {'TOTAL':<10} | {'':>5} | {'':<5} | {lbl_tot[:largeur_lib]:<{largeur_lib}} | "
                f"{' ':^1} | {tot_d:>10.2f} | {tot_c:>10.2f} | {solde_fin:>11.2f}"
            )
        else:
            tot_str = (
                f" {'TOTAL':<10} | {'':>5} | {lbl_tot[:largeur_lib]:<{largeur_lib}} | "
                f"{' ':^1} | {tot_d:>10.2f} | {tot_c:>10.2f} | {solde_fin:>11.2f}"
            )
        stdscr.addstr(h - 4, 2, tot_str[: w - 3], curses.color_pair(4) | curses.A_BOLD)

        # Barre de raccourcis clavier
        aide_1 = " [↑/↓] Lignes  [◄/►] Compte Préc/Suiv  [C] Choisir Compte/Racine  [ENTRÉE] Détail Pièce"
        aide_2 = " [F] Rechercher  [R] Filtre Rappro  [V] Comptes Vides  [Q] Quitter"
        stdscr.addstr(h - 2, 2, aide_1[: w - 3], curses.A_DIM)
        stdscr.addstr(h - 1, 2, aide_2[: w - 3], curses.A_DIM)

        stdscr.refresh()
        key = stdscr.getch()

        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == curses.KEY_UP and current_row > 0:
            current_row -= 1
        elif key == curses.KEY_DOWN and current_row < len(lignes) - 1:
            current_row += 1
        elif key == curses.KEY_LEFT and comptes:
            if mode_racine:
                compte_racine_actif = None
            elif len(comptes) > 1:
                idx_compte = (idx_compte - 1) % len(comptes)
            current_row = 0
            scroll_offset = 0
        elif key == curses.KEY_RIGHT and comptes:
            if mode_racine:
                compte_racine_actif = None
            elif len(comptes) > 1:
                idx_compte = (idx_compte + 1) % len(comptes)
            current_row = 0
            scroll_offset = 0
        elif key in (ord("c"), ord("C")):
            # Sélecteur de compte autorisant également les racines/classes en Grand Livre
            compte_choisi = selectionner_compte_depuis_plan(
                stdscr, draw_header_fn, autoriser_racines=True
            )
            if compte_choisi:
                cible = str(compte_choisi).strip()
                if len(cible) < 5:
                    infos_rac = obtenir_infos_compte(cible)
                    if infos_rac:
                        compte_racine_actif = infos_rac
                else:
                    compte_racine_actif = None
                    idx_trouve = _trouver_index_compte(comptes, cible)
                    if idx_trouve is not None:
                        idx_compte = idx_trouve
                    else:
                        # Si le compte choisi n'avait aucun mouvement, on bascule pour l'afficher
                        uniquement_mouvementes = False
                        comptes = lister_comptes_grand_livre(False)
                        idx_trouve = _trouver_index_compte(comptes, cible)
                        if idx_trouve is not None:
                            idx_compte = idx_trouve
                current_row = 0
                scroll_offset = 0
        elif key in (ord("r"), ord("R")):
            cycle = ["TOUS", "NON_RAPPROCHES", "RAPPROCHES"]
            filtre_rappro = cycle[(cycle.index(filtre_rappro) + 1) % len(cycle)]
            current_row = 0
            scroll_offset = 0
        elif key in (ord("v"), ord("V")):
            compte_courant_id = id_compte
            uniquement_mouvementes = not uniquement_mouvementes
            nouveaux_comptes = lister_comptes_grand_livre(uniquement_mouvementes)
            if nouveaux_comptes:
                comptes = nouveaux_comptes
                if not mode_racine:
                    idx_trouve = _trouver_index_compte(comptes, compte_courant_id)
                    idx_compte = idx_trouve if idx_trouve is not None else 0
            else:
                uniquement_mouvementes = not uniquement_mouvementes
            current_row = 0
            scroll_offset = 0
        elif key in (ord("f"), ord("F")):
            curses.curs_set(1)
            curses.echo()
            stdscr.move(h - 1, 2)
            stdscr.clrtoeol()
            stdscr.addstr(h - 1, 2, "Filtrer libellé / N°Op / Cpt (vide = effacer) : ")
            filtre_texte = (
                stdscr.getstr(h - 1, 50, 25).decode("utf-8", errors="replace").strip()
            )
            curses.noecho()
            curses.curs_set(0)
            current_row = 0
            scroll_offset = 0
        elif key == 10 and lignes:
            id_op_sel = lignes[current_row]["id_op"]
            _afficher_popup_detail_operation(stdscr, draw_header_fn, id_op_sel)
