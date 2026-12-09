import curses
import os
from datetime import datetime

import core.session as session
from core.parametres import obtenir_dossier_exports_analyse
from modules.comptabilite.journal_data import (
    exporter_modifications_operations_csv,
    lister_modifications_operations,
)
from ui.composants_ui import safe_addstr, saisir_texte_utf8


def _formater_mvt_compact(m: dict) -> str:
    """Formate une ligne comptable (compte, débit ou crédit) sur 28 caractères."""
    cpt = str(m.get("id_compte", ""))[:5]
    deb = float(m.get("debit", 0.0) or 0.0)
    cred = float(m.get("credit", 0.0) or 0.0)
    if deb > 0:
        return f"{cpt:<5} D {deb:>10.2f} €"
    return f"{cpt:<5} C {cred:>10.2f} €"


def afficher_historique_modifications(stdscr, draw_header_fn):
    """Écran Curses (MOD) d'historique Avant/Après des écritures modifiées (Menu 7.3)."""
    curses.curs_set(0)
    types_cycle = [None, "ENTETE", "MOUVEMENTS"]
    idx_type = 0
    recherche = ""
    idx = 0
    scroll = 0
    msg_bandeau = ""
    msg_erreur = False

    while True:
        ex_actif = session.obtenir_exercice_actif()
        filtre_type = types_cycle[idx_type]
        items = lister_modifications_operations(
            annee=ex_actif,
            type_modif=filtre_type,
            recherche=recherche,
        )
        if idx >= len(items):
            idx = max(0, len(items) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "MOD",
            "HISTORIQUE DES MODIFICATIONS D'ÉCRITURES (AVANT / APRÈS)",
        )

        type_lbl = filtre_type or "TOUTES"
        bandeau = (
            f"Exercice : {ex_actif}  |  Type : {type_lbl}  |  "
            f"Recherche : {recherche or 'Aucune'}  |  {len(items)} modification(s)"
        )
        safe_addstr(stdscr, 4, 2, bandeau[: max(10, w - 4)], curses.color_pair(4))

        y_liste_entete = 6
        h_dispo = max(8, h - 10)
        h_liste = max(4, min(h_dispo // 2, 11))
        y_sep = y_liste_entete + 1 + h_liste

        col_res = max(18, w - 54)
        entete_liste = (
            f" {'N°PCE':>6} | {'TYPE':<10} | {'MODIFIÉE LE':<16} | "
            f"{'PAR':<8} | {'RÉSUMÉ DES CHANGEMENTS':<{col_res}}"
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
                "Aucune modification enregistrée sur cet exercice.",
                curses.A_DIM,
            )
        else:
            for i in range(scroll, min(scroll + h_liste, len(items))):
                it = items[i]
                y = y_liste_entete + 1 + (i - scroll)
                modif_court = str(it.get("modifie_le") or "")[:16]
                ligne_txt = (
                    f" {int(it['num_piece']):>6} | "
                    f"{str(it['type_modif'])[:10]:<10} | "
                    f"{modif_court:<16} | "
                    f"{str(it.get('modifie_par') or '')[:8]:<8} | "
                    f"{str(it.get('resume_diff') or '')[:col_res]:<{col_res}}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if i == idx
                    else curses.color_pair(1)
                )
                safe_addstr(stdscr, y, 2, ligne_txt[: max(10, w - 4)], attr)

        safe_addstr(
            stdscr,
            y_sep,
            2,
            "─" * max(10, w - 4),
            curses.color_pair(3),
        )

        item_sel = items[idx] if items else None
        if item_sel and y_sep + 2 < h - 2:
            av = item_sel["avant"]
            ap = item_sel["apres"]
            y_det = y_sep + 1

            safe_addstr(
                stdscr,
                y_det,
                2,
                (
                    f"Pièce #{item_sel['num_piece']} — Modifiée le {item_sel['modifie_le']} "
                    f"par {item_sel['modifie_par']} ({item_sel['type_modif']})"
                )[: max(10, w - 4)],
                curses.color_pair(4) | curses.A_BOLD,
            )
            y_det += 1

            # Comparatif En-tête Avant vs Après
            if y_det < h - 3:
                av_ent = (
                    f"AVANT : {av.get('date_op', '')} | {av.get('libelle', '')} "
                    f"({float(av.get('montant_total', 0.0)):.2f} €)"
                )
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    av_ent[: max(10, w - 4)],
                    curses.color_pair(7),
                )
                y_det += 1
            if y_det < h - 3:
                ap_ent = (
                    f"APRÈS : {ap.get('date_op', '')} | {ap.get('libelle', '')} "
                    f"({float(ap.get('montant_total', 0.0)):.2f} €)"
                )
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    ap_ent[: max(10, w - 4)],
                    curses.color_pair(6),
                )
                y_det += 1

            # Comparatif côte à côte des mouvements
            demi_w = max(24, (w - 8) // 2)
            if y_det < h - 3:
                hdr_av = "LIGNES AVANT"
                hdr_ap = "LIGNES APRÈS"
                safe_addstr(
                    stdscr,
                    y_det,
                    2,
                    f" {hdr_av:<{demi_w}} | {hdr_ap:<{demi_w}}"[: max(10, w - 4)],
                    curses.color_pair(3) | curses.A_UNDERLINE,
                )
                y_det += 1

            mvts_av = av.get("mouvements", [])
            mvts_ap = ap.get("mouvements", [])
            nb_max = max(len(mvts_av), len(mvts_ap))
            max_lignes = max(0, (h - 3) - y_det)
            for k in range(min(nb_max, max_lignes)):
                txt_av = _formater_mvt_compact(mvts_av[k]) if k < len(mvts_av) else ""
                txt_ap = _formater_mvt_compact(mvts_ap[k]) if k < len(mvts_ap) else ""
                diff_ligne = txt_av != txt_ap
                safe_addstr(
                    stdscr,
                    y_det,
                    3,
                    txt_av[:demi_w].ljust(demi_w),
                    curses.color_pair(7) if diff_ligne and txt_av else curses.color_pair(1),
                )
                safe_addstr(stdscr, y_det, 3 + demi_w, " | ", curses.color_pair(3))
                safe_addstr(
                    stdscr,
                    y_det,
                    6 + demi_w,
                    txt_ap[:demi_w].ljust(demi_w),
                    curses.color_pair(6) if diff_ligne and txt_ap else curses.color_pair(1),
                )
                y_det += 1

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
            " [↑/↓] Parcourir  [F] Type  [/] Rechercher  [X] Reset  [E] Export CSV  [Q] Retour"[: max(10, w - 4)],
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
            idx_type = (idx_type + 1) % len(types_cycle)
            idx, scroll = 0, 0
        elif key in (ord("x"), ord("X")):
            idx_type = 0
            recherche = ""
            idx, scroll = 0, 0
        elif key == ord("/"):
            safe_addstr(stdscr, h - 3, 2, " " * max(10, w - 4))
            safe_addstr(
                stdscr,
                h - 3,
                2,
                "Recherche (N° pièce, compte, libellé, auteur) : ",
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.refresh()
            val = saisir_texte_utf8(
                stdscr,
                h - 3,
                50,
                max(12, min(40, w - 53)),
                valeur_init=recherche,
                retourner_none_si_echap=True,
            )
            if val is not None:
                recherche = val.strip()
                idx, scroll = 0, 0
        elif key in (ord("e"), ord("E")):
            dossier_exp = obtenir_dossier_exports_analyse()
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            chemin_csv = os.path.join(
                dossier_exp, f"ecritures_modifiees_{ex_actif}_{ts}.csv"
            )
            ok_exp, msg_exp = exporter_modifications_operations_csv(
                annee=ex_actif,
                chemin_csv=chemin_csv,
                type_modif=filtre_type,
            )
            msg_bandeau = msg_exp
            msg_erreur = not ok_exp
