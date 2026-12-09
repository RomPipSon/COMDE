import curses


def rafraichir_liste_haut(win_haut, operations, current_row, scroll_offset, w):
    """Dessine la grille supérieure du journal en nettoyant les sauts de ligne."""
    win_haut.clear()
    win_haut.box()

    col_lib_hdr = "LIBELLÉ DE L'OPÉRATION"
    header_str = f"  {'N° OP':<5} | {'DATE':<10} | {col_lib_hdr:<35} | {'MONTANT GLOBAL':>14}"
    win_haut.addstr(
        1, 4, header_str[: w - 10], curses.color_pair(3) | curses.A_UNDERLINE
    )

    h_haut_win, _ = win_haut.getmaxyx()
    max_display_rows = max(1, h_haut_win - 3)
    y_start = 2

    for idx in range(
        scroll_offset, min(scroll_offset + max_display_rows, len(operations))
    ):
        op = operations[idx]

        id_op = op[0]
        date_op = op[1]
        libelle_op = str(op[2]).replace("\n", " ").replace("\r", "").strip()
        montant_op = op[3]
        num_piece = op[4] if len(op) > 4 and op[4] is not None else id_op

        str_montant = f"{montant_op:.2f}" if (montant_op and montant_op > 0) else ""
        ligne_donnees = f"{num_piece:<5} | {date_op:<10} | {libelle_op[:35]:<35} | {str_montant:>14}"
        row_y = y_start + (idx - scroll_offset)

        if idx == current_row:
            attr_select = curses.color_pair(2) | curses.A_BOLD
            win_haut.addstr(row_y, 4, f"> {ligne_donnees[: w - 14]} <", attr_select)
        else:
            win_haut.addstr(
                row_y, 4, f"  {ligne_donnees[: w - 14]}  ", curses.color_pair(1)
            )

    win_haut.refresh()


def rafraichir_detail_bas_statique(
    win,
    id_op,
    mouvements,
    w_width_ignore,
    date_op,
    libelle_op,
    label_titre="DETAIL DE L'IMPUTATION",
    index_mvt_actif=-1,
    num_piece=None,
):
    """Dessine le sous-panneau en surlignant et suivant le mouvement ciblé."""
    win.clear()
    win.box()

    h_win, w_win = win.getmaxyx()

    from modules.comptabilite.journal_data import (
        obtenir_auteurs_operation,
        obtenir_commentaire_operation,
    )

    auteurs = obtenir_auteurs_operation(id_op)
    badge_auteur = ""
    if auteurs["cree_par"]:
        if auteurs["modifie_par"] and auteurs["modifie_par"] != auteurs["cree_par"]:
            badge_auteur = f" [créé: {auteurs['cree_par']} | modif: {auteurs['modifie_par']}]"
        else:
            badge_auteur = f" [par {auteurs['cree_par']}]"

    num_affiche = num_piece if num_piece is not None else id_op
    lib_op_propre = str(libelle_op).replace("\n", " ").replace("\r", "").strip()
    titre_complet = (
        f" {label_titre} (OP N°{num_affiche}) : {date_op} - {lib_op_propre}{badge_auteur} "
    )
    win.addstr(
        0,
        2,
        titre_complet[: max(1, w_win - 4)],
        curses.color_pair(4) | curses.A_BOLD,
    )

    y_ligne = 1

    infos_comm = obtenir_commentaire_operation(id_op)

    if infos_comm and infos_comm["commentaire"]:
        prefixe = "[⚠️ IMPORTANT] " if infos_comm["est_important"] else "[NOTE] "
        texte_comm = f"{prefixe}{infos_comm['commentaire']}"
        win.addstr(y_ligne, 4, texte_comm[: max(1, w_win - 8)], curses.A_DIM)
        y_ligne += 2
    else:
        y_ligne += 1

    largeur_libelle = max(35, w_win - 44)

    header = f"   {'COMPTE':<7} | {'LIBELLÉ COMPTE':<{largeur_libelle}} | {'DÉBIT':>10} | {'CRÉDIT':>10}"
    win.addstr(y_ligne, 2, header[: max(1, w_win - 3)], curses.A_UNDERLINE)
    y_ligne += 1

    max_rows = max(1, h_win - y_ligne - 2)

    # Calcul de la fenêtre visible centrée/suivant l'index actif
    if len(mouvements) <= max_rows or index_mvt_actif < 0:
        decalage_index = 0
    elif index_mvt_actif < max_rows:
        decalage_index = 0
    else:
        decalage_index = min(
            index_mvt_actif - max_rows + 1,
            len(mouvements) - max_rows,
        )

    lignes_visibles = mouvements[decalage_index : decalage_index + max_rows]

    from modules.comptabilite.journal_data import (
        obtenir_moyens_paiement_operation,
        obtenir_rapprochements_operation,
    )
    from modules.tiers.tiers_suivi_data import obtenir_partenaires_operation

    moyens_op = obtenir_moyens_paiement_operation(id_op)
    rapprochements_op = obtenir_rapprochements_operation(id_op)
    partenaires_op = obtenir_partenaires_operation(id_op)

    for idx_rel, (cpt, db, cr, lb, id_mvt) in enumerate(lignes_visibles):
        idx_reel = decalage_index + idx_rel
        str_db = f"{db:.2f}" if db > 0 else ""
        str_cr = f"{cr:.2f}" if cr > 0 else ""
        lb_propre = str(lb).replace("\n", " ").replace("\r", "").strip()
        lot_rappr = rapprochements_op.get(id_mvt)
        if lot_rappr:
            lb_propre = f"{lb_propre} [{lot_rappr}]"
        mp = moyens_op.get(id_mvt)
        if mp:
            lb_propre = f"{lb_propre} [{mp}]"
        part = partenaires_op.get(id_mvt)
        if part:
            lb_propre = f"{lb_propre} [Tiers: {part['nom']}]"

        est_cible = idx_reel == index_mvt_actif
        prefixe_ligne = " > " if est_cible else "   "
        attr_ligne = (
            curses.color_pair(2) | curses.A_BOLD if est_cible else curses.color_pair(1)
        )

        line_str = f"{prefixe_ligne}[{cpt:<5}] | {lb_propre[:largeur_libelle]:<{largeur_libelle}} | {str_db:>10} | {str_cr:>10}"

        if y_ligne < h_win - 2:
            win.addstr(y_ligne, 2, line_str[: max(1, w_win - 3)], attr_ligne)
            y_ligne += 1

    tot_deb = sum(float(m[1]) for m in mouvements if m[1])
    tot_cred = sum(float(m[2]) for m in mouvements if m[2])
    solde = tot_deb - tot_cred
    txt_eq = "ÉQUILIBRÉ" if abs(solde) < 0.001 else f"ÉCART : {solde:+.2f}"

    if h_win - 2 >= 2:
        win.addstr(
            h_win - 2,
            4,
            f"TOTAUX PIÈCE -> Débit: {tot_deb:.2f} | Crédit: {tot_cred:.2f} | {txt_eq}"[
                : max(1, w_win - 6)
            ],
            curses.color_pair(4) | curses.A_BOLD,
        )
    win.refresh()
