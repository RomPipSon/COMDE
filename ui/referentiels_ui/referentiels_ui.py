"""Écran Curses (code REF) — Export / Import à chaud des Référentiels (Pack XML)."""

import curses
import os
from datetime import datetime

import core.session as session
from core.bdd import exercice_est_cloture
from modules.referentiels.referentiels_data import (
    BLOCS_CODES_VALIDES,
    BLOCS_REFERENTIELS,
    analyser_pack_referentiels,
    exporter_pack_referentiels,
    importer_pack_referentiels,
    lister_sauvegardes_referentiels,
    obtenir_compteurs_referentiels_bdd,
    obtenir_dossier_sav_referentiels,
    sauvegarder_referentiels_mensuel,
)
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import afficher_message_bas, safe_addstr
from utils.explorateur import selectionner_fichier


def _popup_selection_import_pack(stdscr, resume: dict):
    """Pop-up à la carte pour choisir les blocs à charger à chaud et le mode (Fusion / MAJ).

    Retourne (blocs_selectionnes, mode_mise_a_jour) ou None si annulé.
    """
    presents = resume["blocs_presents"]
    blocs_dispo = [
        (code, lib, presents[code])
        for code, lib in BLOCS_REFERENTIELS
        if code in presents
    ]
    coches = {code: True for code, _, _ in blocs_dispo}
    idx = 0
    mode_maj = False

    h, w = stdscr.getmaxyx()
    h_pop = min(h - 2, max(15, 11 + len(blocs_dispo)))
    w_pop = min(w - 4, 86)
    y0 = max(1, (h - h_pop) // 2)
    x0 = max(2, (w - w_pop) // 2)

    win = curses.newwin(h_pop, w_pop, y0, x0)
    win.keypad(True)

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " IMPORT À CHAUD — SÉLECTION DES BLOCS RÉFÉRENTIELS ",
            curses.color_pair(3) | curses.A_BOLD,
        )

        nom_fic = os.path.basename(resume["chemin_xml"])
        meta_txt = (
            f"Source : {nom_fic}  | Exporté : {resume.get('date_export') or '?'}  "
            f"| Ex. source : {resume.get('exercice_source') or '?'}"
        )
        safe_addstr(win, 2, 2, meta_txt[: w_pop - 4], curses.color_pair(4))
        safe_addstr(
            win,
            3,
            2,
            "Ordre automatique : Plan -> Tiers -> Banques -> Abonnements -> Budget -> Immos -> Configs"[: w_pop - 4],
            curses.A_DIM,
        )

        y = 5
        for i, (code, lib, nb) in enumerate(blocs_dispo):
            est_sel = i == idx
            case = "[X]" if coches[code] else "[ ]"
            ligne = f" {case} {lib:<54} ({nb} élém.)"
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else (curses.color_pair(1) if coches[code] else curses.A_DIM)
            )
            safe_addstr(win, y + i, 2, ligne[: w_pop - 4].ljust(w_pop - 4), attr)

        mode_txt = (
            "Mode ([U] basculer) : [X] FUSION + MISE À JOUR (ajoute & met à jour les fiches)"
            if mode_maj
            else "Mode ([U] basculer) : [X] FUSION SÉCURISÉE (ajoute les manquants, sans écraser)"
        )
        safe_addstr(
            win,
            h_pop - 4,
            2,
            mode_txt[: w_pop - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            h_pop - 2,
            2,
            "[↑/↓] Naviguer  [ESPACE] Cocher  [A] Tous  [U] Mode  [ENTRÉE] Importer  [ÉCHAP] Annuler"[: w_pop - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k in (27, ord("q"), ord("Q")):
            return None
        elif k == curses.KEY_UP and blocs_dispo:
            idx = (idx - 1) % len(blocs_dispo)
        elif k == curses.KEY_DOWN and blocs_dispo:
            idx = (idx + 1) % len(blocs_dispo)
        elif k == ord(" ") and blocs_dispo:
            code_sel = blocs_dispo[idx][0]
            coches[code_sel] = not coches[code_sel]
        elif k in (ord("a"), ord("A")):
            tout_coche = all(coches.values())
            for c in coches:
                coches[c] = not tout_coche
        elif k in (ord("u"), ord("U")):
            mode_maj = not mode_maj
        elif k in (10, 13, curses.KEY_ENTER):
            selection = [c for c, _, _ in blocs_dispo if coches[c]]
            if not selection:
                continue
            return selection, mode_maj


def afficher_referentiels(stdscr, draw_header_fn):
    """Écran principal (code REF) d'export, de sauvegarde mensuelle et d'import à chaud."""
    ex_actif = session.obtenir_exercice_actif()
    coches_export = {code: True for code in BLOCS_CODES_VALIDES}
    panneau_actif = 0  # 0 = Haut (Blocs exportables), 1 = Bas (Historique SAV_Referentiels)
    idx_bloc = 0
    idx_sav = 0
    scroll_sav = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "REF", f"EXPORT / IMPORT DES RÉFÉRENTIELS — PACK XML (EXERCICE {ex_actif})"
        )

        compteurs = obtenir_compteurs_referentiels_bdd(ex_actif)
        sauvegardes = lister_sauvegardes_referentiels()
        dossier_sav = obtenir_dossier_sav_referentiels()

        if sauvegardes:
            idx_sav = max(0, min(idx_sav, len(sauvegardes) - 1))
        else:
            idx_sav = 0

        h_dispo = max(14, h - 7)
        h_haut = min(11, max(9, len(BLOCS_REFERENTIELS) + 3))
        h_bas = max(5, h_dispo - h_haut)

        win_haut = stdscr.subwin(h_haut, w - 4, 4, 2)
        win_bas = stdscr.subwin(h_bas, w - 4, 4 + h_haut, 2)

        # --- PANNEAU HAUT : 7 BLOCS RÉFÉRENTIELS ---
        win_haut.clear()
        win_haut.box()
        attr_t_haut = (
            curses.color_pair(2) | curses.A_BOLD
            if panneau_actif == 0
            else curses.color_pair(4) | curses.A_BOLD
        )
        nb_coches = sum(1 for v in coches_export.values() if v)
        safe_addstr(
            win_haut,
            0,
            2,
            f" 1. BLOCS RÉFÉRENTIELS À EXPORTER ({nb_coches}/{len(BLOCS_REFERENTIELS)} cochés) ",
            attr_t_haut,
        )

        for i, (code, lib) in enumerate(BLOCS_REFERENTIELS):
            if 2 + i >= h_haut - 1:
                break
            est_sel = panneau_actif == 0 and i == idx_bloc
            case = "[X]" if coches_export[code] else "[ ]"
            nb = compteurs.get(code, 0)
            ligne = f" {case} {lib:<56} | En base : {nb:>4}"
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else (curses.color_pair(1) if coches_export[code] else curses.A_DIM)
            )
            safe_addstr(win_haut, 2 + i, 2, ligne[: max(1, w - 8)].ljust(max(1, w - 8)), attr)

        # --- PANNEAU BAS : HISTORIQUE SAV_Referentiels ---
        win_bas.clear()
        win_bas.box()
        attr_t_bas = (
            curses.color_pair(2) | curses.A_BOLD
            if panneau_actif == 1
            else curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(
            win_bas,
            0,
            2,
            f" 2. SAUVEGARDES LOCALES ({len(sauvegardes)}) — {dossier_sav} "[: max(1, w - 8)],
            attr_t_bas,
        )
        safe_addstr(
            win_bas,
            1,
            2,
            f" {'FICHIER PACK XML':<44} | {'DATE':<16} | {'TAILLE':>9}"[: max(1, w - 8)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows_b = max(1, h_bas - 3)
        if idx_sav < scroll_sav:
            scroll_sav = idx_sav
        elif idx_sav >= scroll_sav + max_rows_b:
            scroll_sav = idx_sav - max_rows_b + 1

        if not sauvegardes:
            safe_addstr(
                win_bas,
                2,
                3,
                "Aucune sauvegarde de référentiels. Appuyez sur [E] pour exporter ou [M] pour la mensuelle.",
                curses.A_DIM,
            )
        else:
            for i, s in enumerate(sauvegardes[scroll_sav : scroll_sav + max_rows_b]):
                idx_r = scroll_sav + i
                est_sel = panneau_actif == 1 and idx_r == idx_sav
                ligne_s = (
                    f" {s['nom'][:44]:<44} | {s['date_modif']:<16} | {s['taille_ko']:>6.1f} Ko"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else curses.color_pair(1)
                )
                safe_addstr(win_bas, 2 + i, 2, ligne_s[: max(1, w - 8)], attr)

        if panneau_actif == 0:
            aide = (
                " [TAB] Historique  [ESPACE] Cocher  [A] Tous  [E] Exporter Pack XML  "
                "[M] Sav. mensuelle  [I] Importer XML  [F1] Aide  [Q] Retour"
            )
        else:
            aide = (
                " [TAB] Blocs  [ENTRÉE] Importer la sauvegarde sélectionnée  "
                "[I] Parcourir un autre XML  [M] Sav. mensuelle  [F1] Aide  [Q] Retour"
            )
        safe_addstr(stdscr, h - 2, 2, aide[: max(1, w - 3)], curses.A_DIM)

        win_haut.refresh()
        win_bas.refresh()
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key in (curses.KEY_F1, ord("?")):
            afficher_guide_utilisateur(stdscr, draw_header_fn, chapitre_initial="PARAMETRES")
        elif key == 9:  # TAB
            panneau_actif = 1 - panneau_actif
        elif key == curses.KEY_UP:
            if panneau_actif == 0:
                idx_bloc = (idx_bloc - 1) % len(BLOCS_REFERENTIELS)
            elif sauvegardes and idx_sav > 0:
                idx_sav -= 1
        elif key == curses.KEY_DOWN:
            if panneau_actif == 0:
                idx_bloc = (idx_bloc + 1) % len(BLOCS_REFERENTIELS)
            elif sauvegardes and idx_sav < len(sauvegardes) - 1:
                idx_sav += 1
        elif panneau_actif == 0 and key == ord(" "):
            code_c = BLOCS_REFERENTIELS[idx_bloc][0]
            coches_export[code_c] = not coches_export[code_c]
        elif panneau_actif == 0 and key in (ord("a"), ord("A")):
            tout = all(coches_export.values())
            for c in coches_export:
                coches_export[c] = not tout
        elif key in (ord("e"), ord("E")):
            blocs_sel = [c for c, _ in BLOCS_REFERENTIELS if coches_export[c]]
            if not blocs_sel:
                afficher_message_bas(
                    stdscr, h, "Cochez au moins un bloc référentiel à exporter.", est_erreur=True
                )
                continue
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            chemin_out = os.path.join(dossier_sav, f"referentiels_{ex_actif}_{ts}.xml")
            ok_e, msg_e, _ = exporter_pack_referentiels(
                chemin_out, blocs=blocs_sel, annee=ex_actif
            )
            afficher_message_bas(stdscr, h, msg_e, est_erreur=not ok_e)
        elif key in (ord("m"), ord("M")):
            ok_m, msg_m, _ = sauvegarder_referentiels_mensuel(
                annee=ex_actif, forcer=True
            )
            afficher_message_bas(stdscr, h, msg_m, est_erreur=not ok_m)
        elif key in (ord("i"), ord("I")) or (
            panneau_actif == 1 and key in (10, 13, curses.KEY_ENTER) and sauvegardes
        ):
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr,
                    h,
                    f"REFUS : L'exercice {ex_actif} est clôturé (lecture seule).",
                    est_erreur=True,
                )
                continue
            if panneau_actif == 1 and key in (10, 13, curses.KEY_ENTER) and sauvegardes:
                chemin_xml = sauvegardes[idx_sav]["chemin"]
            else:
                chemin_xml = selectionner_fichier(
                    stdscr,
                    extensions_autorisees=(".xml",),
                    titre="IMPORT À CHAUD : SÉLECTIONNER UN PACK RÉFÉRENTIELS (.XML)",
                )
            if not chemin_xml:
                continue
            ok_an, msg_an, resume = analyser_pack_referentiels(chemin_xml)
            if not ok_an or resume is None:
                afficher_message_bas(stdscr, h, msg_an, est_erreur=True)
                continue
            choix = _popup_selection_import_pack(stdscr, resume)
            if choix is not None:
                blocs_imp, mode_maj = choix
                ok_i, msg_i, _ = importer_pack_referentiels(
                    chemin_xml,
                    blocs=blocs_imp,
                    annee=ex_actif,
                    mode_mise_a_jour=mode_maj,
                )
                afficher_message_bas(stdscr, h, msg_i, est_erreur=not ok_i)
