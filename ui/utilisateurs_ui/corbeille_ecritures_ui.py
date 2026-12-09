import curses
import os
from datetime import datetime

import core.session as session
from core.bdd import exercice_est_cloture
from core.parametres import obtenir_dossier_exports_analyse
from modules.comptabilite.journal_data import (
    exporter_operations_supprimees_csv,
    lister_operations_supprimees,
    restaurer_operation_supprimee,
)
from ui.composants_ui import safe_addstr, saisir_texte_utf8


def _formater_statut_court(item: dict) -> str:
    """Formate le statut court affiché dans la liste maître."""
    if item.get("statut") == "RESTAUREE":
        num_r = item.get("num_piece_restauree")
        return f"REST.→#{num_r}" if num_r is not None else "RESTAUREE"
    return "SUPPRIMEE"


def afficher_corbeille_ecritures(stdscr, draw_header_fn):
    """Écran Curses (COR) de consultation, export et restauration des écritures supprimées (Menu 7.2)."""
    curses.curs_set(0)
    statuts_cycle = [None, "SUPPRIMEE", "RESTAUREE"]
    idx_statut = 0
    recherche = ""
    idx = 0
    scroll = 0
    msg_bandeau = ""
    msg_erreur = False

    while True:
        ex_actif = session.obtenir_exercice_actif()
        ex_cloture = exercice_est_cloture(ex_actif)
        filtre_statut = statuts_cycle[idx_statut]
        items = lister_operations_supprimees(
            annee=ex_actif,
            statut=filtre_statut,
            recherche=recherche,
        )
        if idx >= len(items):
            idx = max(0, len(items) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "COR",
            "HISTORIQUE ET RESTAURATION DES ÉCRITURES SUPPRIMÉES",
        )

        statut_lbl = filtre_statut or "TOUTES"
        nb_suppr = sum(1 for it in items if it.get("statut") == "SUPPRIMEE")
        nb_rest = sum(1 for it in items if it.get("statut") == "RESTAUREE")
        bandeau_filtre = (
            f"Exercice : {ex_actif}{' [CLÔTURÉ]' if ex_cloture else ''}  |  "
            f"Statut : {statut_lbl}  |  Recherche : {recherche or 'Aucune'}  |  "
            f"{len(items)} archive(s) ({nb_suppr} supprimée(s), {nb_rest} restaurée(s))"
        )
        safe_addstr(
            stdscr,
            4,
            2,
            bandeau_filtre[: max(10, w - 4)],
            curses.color_pair(4),
        )

        # Répartition verticale maître (haut) / détail (bas)
        y_liste_entete = 6
        h_dispo = max(8, h - 10)
        h_liste = max(4, min(h_dispo // 2, 12))
        y_sep = y_liste_entete + 1 + h_liste

        col_lib = max(14, w - 76)
        entete_liste = (
            f" {'N°ORIG':>6} | {'DATE OP.':<10} | {'LIBELLÉ':<{col_lib}} | "
            f"{'MONTANT':>10} | {'SUPPRIMÉE LE':<16} | {'PAR':<8} | {'STATUT':<11}"
        )
        safe_addstr(
            stdscr,
            y_liste_entete,
            2,
            entete_liste[: max(10, w - 4)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        if idx < scroll:
            scroll = idx
        elif idx >= scroll + h_liste:
            scroll = idx - h_liste + 1

        if not items:
            safe_addstr(
                stdscr,
                y_liste_entete + 1,
                4,
                "Aucune écriture supprimée ne correspond aux filtres courants.",
                curses.A_DIM,
            )
        else:
            for i in range(scroll, min(scroll + h_liste, len(items))):
                it = items[i]
                y = y_liste_entete + 1 + (i - scroll)
                statut_txt = _formater_statut_court(it)
                suppr_le_court = str(it.get("supprime_le") or "")[:16]
                ligne_txt = (
                    f" {int(it['num_piece_origine']):>6} | "
                    f"{str(it['date_op'])[:10]:<10} | "
                    f"{str(it['libelle'])[:col_lib]:<{col_lib}} | "
                    f"{float(it['montant_total']):>10.2f} | "
                    f"{suppr_le_court:<16} | "
                    f"{str(it.get('supprime_par') or '')[:8]:<8} | "
                    f"{statut_txt:<11}"
                )
                if i == idx:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif it.get("statut") == "RESTAUREE":
                    attr = curses.color_pair(6)
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, y, 2, ligne_txt[: max(10, w - 4)], attr)

        # Séparateur et panneau de détail inférieur
        safe_addstr(
            stdscr,
            y_sep,
            2,
            "─" * max(10, w - 4),
            curses.color_pair(3),
        )

        item_sel = items[idx] if items else None
        if item_sel and y_sep + 2 < h - 2:
            y_det = y_sep + 1
            motif_txt = str(item_sel.get("motif_suppression") or "(non renseigné)")
            safe_addstr(
                stdscr,
                y_det,
                2,
                f"Détail pièce #{item_sel['num_piece_origine']} ({item_sel['date_op']}) — "
                f"Motif : {motif_txt}"[: max(10, w - 4)],
                curses.color_pair(4) | curses.A_BOLD,
            )
            y_det += 1

            infos_meta = (
                f"Créée par : {item_sel.get('cree_par') or '-'}  |  "
                f"Supprimée le {item_sel.get('supprime_le') or '-'} par {item_sel.get('supprime_par') or '-'}"
            )
            if item_sel.get("statut") == "RESTAUREE":
                infos_meta += (
                    f"  |  Restaurée le {item_sel.get('restaure_le') or '-'} "
                    f"par {item_sel.get('restaure_par') or '-'} → Pièce #{item_sel.get('num_piece_restauree')}"
                )
            if y_det < h - 3:
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    infos_meta[: max(10, w - 4)],
                    curses.color_pair(6)
                    if item_sel.get("statut") == "RESTAUREE"
                    else curses.color_pair(1),
                )
                y_det += 1

            comm = str(item_sel.get("commentaire") or "").strip()
            if comm and y_det < h - 3:
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    f"Commentaire : {comm}"[: max(10, w - 4)],
                    curses.color_pair(3),
                )
                y_det += 1

            if y_det < h - 3:
                entete_mvts = (
                    f" {'COMPTE':<7} | {'DÉBIT':>11} | {'CRÉDIT':>11} | "
                    f"{'MOYEN PAIEMENT':<16} | {'PARTENAIRE':<18} | {'ÉCHÉANCE':<10}"
                )
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    entete_mvts[: max(10, w - 4)],
                    curses.color_pair(3) | curses.A_UNDERLINE,
                )
                y_det += 1

            mvts = item_sel.get("mouvements", [])
            max_mvts = max(0, (h - 3) - y_det)
            for m in mvts[:max_mvts]:
                deb_str = f"{float(m.get('debit', 0.0)):>11.2f}" if float(m.get("debit", 0.0)) else f"{'':>11}"
                cred_str = f"{float(m.get('credit', 0.0)):>11.2f}" if float(m.get("credit", 0.0)) else f"{'':>11}"
                mp_str = str(m.get("moyen_paiement") or "-")[:16]
                part_str = str(m.get("nom_partenaire") or "-")[:18]
                ech_str = str(m.get("date_echeance") or "-")[:10]
                ligne_m = (
                    f" {str(m.get('id_compte', '')):<7} | {deb_str} | {cred_str} | "
                    f"{mp_str:<16} | {part_str:<18} | {ech_str:<10}"
                )
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    ligne_m[: max(10, w - 4)],
                    curses.color_pair(1),
                )
                y_det += 1

            if len(mvts) > max_mvts and y_det < h - 2:
                safe_addstr(
                    stdscr,
                    y_det,
                    4,
                    f"... (+{len(mvts) - max_mvts} autre(s) ligne(s))",
                    curses.A_DIM,
                )

        # Bandeau de message éventuel
        if msg_bandeau:
            attr_msg = (
                curses.color_pair(5) | curses.A_BOLD
                if msg_erreur
                else curses.color_pair(6) | curses.A_BOLD
            )
            safe_addstr(
                stdscr,
                h - 3,
                2,
                f" {msg_bandeau} "[: max(10, w - 4)],
                attr_msg,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Parcourir  [R] Restaurer  [F] Statut  [/] Rechercher  [X] Reset  [E] Export CSV  [Q] Retour"[: max(10, w - 4)],
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        msg_bandeau = ""
        msg_erreur = False

        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == curses.KEY_UP and idx > 0:
            idx -= 1
        elif key == curses.KEY_DOWN and idx < len(items) - 1:
            idx += 1
        elif key == curses.KEY_PPAGE:
            idx = max(0, idx - h_liste)
        elif key == curses.KEY_NPAGE and items:
            idx = min(len(items) - 1, idx + h_liste)
        elif key in (ord("f"), ord("F")):
            idx_statut = (idx_statut + 1) % len(statuts_cycle)
            idx, scroll = 0, 0
        elif key in (ord("x"), ord("X")):
            idx_statut = 0
            recherche = ""
            idx, scroll = 0, 0
        elif key == ord("/"):
            safe_addstr(stdscr, h - 3, 2, " " * max(10, w - 4))
            safe_addstr(
                stdscr,
                h - 3,
                2,
                "Recherche (libellé, motif, auteur, N°) : ",
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.refresh()
            val = saisir_texte_utf8(
                stdscr,
                h - 3,
                43,
                max(12, min(40, w - 46)),
                valeur_init=recherche,
                retourner_none_si_echap=True,
            )
            if val is not None:
                recherche = val.strip()
                idx, scroll = 0, 0
        elif key in (ord("e"), ord("E")):
            dossier_exp = obtenir_dossier_exports_analyse()
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            nom_fichier = f"ecritures_supprimees_{ex_actif}_{ts}.csv"
            chemin_csv = os.path.join(dossier_exp, nom_fichier)
            ok_exp, msg_exp = exporter_operations_supprimees_csv(
                annee=ex_actif,
                chemin_csv=chemin_csv,
                statut=filtre_statut,
            )
            msg_bandeau = msg_exp
            msg_erreur = not ok_exp
        elif key in (ord("r"), ord("R")) and item_sel:
            if item_sel.get("statut") == "RESTAUREE":
                msg_bandeau = (
                    f"Cette pièce a déjà été restaurée sous le N°{item_sel.get('num_piece_restauree')}."
                )
                msg_erreur = True
                continue
            if ex_cloture:
                msg_bandeau = f"REFUS : L'exercice {ex_actif} est clôturé."
                msg_erreur = True
                continue

            safe_addstr(stdscr, h - 3, 2, " " * max(10, w - 4))
            safe_addstr(
                stdscr,
                h - 3,
                2,
                (
                    f"Restaurer pièce #{item_sel['num_piece_origine']} sous un NOUVEAU numéro "
                    f"(non rapprochée/lettrée) ? [O] Confirmer / [N] Annuler"
                )[: max(10, w - 4)],
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.refresh()
            conf = stdscr.getch()
            if conf in (ord("o"), ord("O")):
                ok_r, msg_r, _res = restaurer_operation_supprimee(
                    int(item_sel["id_suppr"])
                )
                msg_bandeau = msg_r
                msg_erreur = not ok_r
