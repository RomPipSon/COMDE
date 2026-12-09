# ==============================================================================
# FICHIER : ui/analyse_ui/liasse_ui.py
# RÔLE    : Écran Curses (LIA, Menu 3.6) de paramétrage et d'édition PDF de la
#           liasse comptable et patrimoniale (Intermédiaire ou Clôture).
#           Aucune requête SQL directe : tout passe par modules/liasse/.
# ==============================================================================
from __future__ import annotations

import curses
from datetime import date

import core.session as session
from core.bdd import exercice_est_cloture
from modules.liasse.liasse_builder import (
    NOMS_MOIS_FR,
    PROFILS_LIASSE,
    SECTIONS_LIASSE,
    calculer_bornes_fin_de_mois,
    generer_liasse_pdf,
)
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import safe_addstr


def afficher_edition_liasse_pdf(stdscr, draw_header) -> None:
    """Écran interactif Curses d'édition de la liasse comptable au format PDF 1.4."""
    annee = session.obtenir_exercice_actif()
    est_cloture = exercice_est_cloture(annee)

    # Mois par défaut : décembre si clôturé ou exercice passé, sinon mois courant
    aujourd_hui = date.today()
    if est_cloture or annee < aujourd_hui.year:
        mois = 12
    elif annee == aujourd_hui.year:
        mois = aujourd_hui.month
    else:
        mois = 1

    profil = "complet"
    sections_actives: set[str] = set(PROFILS_LIASSE["complet"])
    inclure_n1 = True
    idx_sel = 0
    message_info = ""
    message_erreur = ""

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        draw_header(stdscr, "LIA", "ÉDITION DE LA LIASSE COMPTABLE & PATRIMONIALE (PDF)")

        date_deb, date_fin, _ = calculer_bornes_fin_de_mois(annee, 12 if est_cloture else mois)
        mode_txt = (
            f"CLÔTURE OFFICIELLE (sans filigrane)"
            if est_cloture
            else "SITUATION INTERMÉDIAIRE (filigrane non définitif)"
        )
        coul_mode = curses.color_pair(6) if est_cloture else curses.color_pair(4)

        # Panneau haut : paramètres de l'édition
        y = 4
        safe_addstr(
            stdscr,
            y,
            2,
            f"Exercice actif : {annee}   |   Mode : ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        safe_addstr(stdscr, y, 39, mode_txt, coul_mode | curses.A_BOLD)

        y += 1
        safe_addstr(
            stdscr,
            y,
            2,
            f"Période cumulée : du {date_deb} au {date_fin} "
            f"(arrêté fin {NOMS_MOIS_FR[12 if est_cloture else mois]})",
            curses.color_pair(1) | curses.A_BOLD,
        )
        if not est_cloture:
            safe_addstr(
                stdscr,
                y,
                min(w - 28, 72),
                "[<-/->] Changer le mois",
                curses.A_DIM,
            )

        y += 1
        lib_profil = {
            "complet": "Complet (9 sections)",
            "mensuel": "Mensuel rapide (5 sections)",
            "perso": f"Personnalisé ({len(sections_actives)}/9)",
        }.get(profil, profil)
        safe_addstr(
            stdscr,
            y,
            2,
            f"Profil : {lib_profil}   |   Comparatif N-1 : {'OUI' if inclure_n1 else 'NON'}",
            curses.color_pair(1),
        )

        # Liste des sections cochables
        y_liste = 9
        safe_addstr(
            stdscr,
            y_liste - 1,
            2,
            "SECTIONS INCLUSES DANS LA LIASSE PDF :",
            curses.color_pair(3) | curses.A_UNDERLINE | curses.A_BOLD,
        )

        for i, (code, libelle) in enumerate(SECTIONS_LIASSE):
            ligne_y = y_liste + i
            if ligne_y >= h - 4:
                break
            est_coche = True if est_cloture else (code in sections_actives)
            marque = "[X]" if est_coche else "[ ]"
            txt = f"  {marque}  {libelle}"
            if i == idx_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
                safe_addstr(stdscr, ligne_y, 2, txt.ljust(min(w - 4, 78)), attr)
            else:
                attr = curses.color_pair(1) if est_coche else curses.A_DIM
                safe_addstr(stdscr, ligne_y, 2, txt[: max(10, w - 4)], attr)

        # Zone de statut / feedback
        if message_erreur:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                f"ERREUR : {message_erreur}"[: max(10, w - 4)],
                curses.color_pair(5) | curses.A_BOLD,
            )
        elif message_info:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                message_info[: max(10, w - 4)],
                curses.color_pair(6) | curses.A_BOLD,
            )

        aide_barre = (
            "[G/ENTRÉE] Générer PDF  [C] Comparatif N-1  [F1/?] Aide  [ESC/Q] Retour"
            if est_cloture
            else "[G/ENTRÉE] Générer PDF  [<-/->] Mois  [P] Profil  [ESPACE] Cocher  [C] N-1  [ESC/Q] Retour"
        )
        safe_addstr(stdscr, h - 2, 2, aide_barre[: max(10, w - 4)], curses.A_DIM)
        stdscr.refresh()

        ch = stdscr.getch()
        message_erreur = ""

        if ch in (27, ord("q"), ord("Q")):
            return
        elif ch in (curses.KEY_F1, ord("?")):
            afficher_guide_utilisateur(stdscr, draw_header)
        elif ch == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(SECTIONS_LIASSE)
        elif ch == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(SECTIONS_LIASSE)
        elif ch == curses.KEY_LEFT and not est_cloture:
            mois = 12 if mois == 1 else mois - 1
            message_info = ""
        elif ch == curses.KEY_RIGHT and not est_cloture:
            mois = 1 if mois == 12 else mois + 1
            message_info = ""
        elif ch in (ord("c"), ord("C")):
            inclure_n1 = not inclure_n1
        elif ch in (ord("p"), ord("P")) and not est_cloture:
            if profil == "complet":
                profil = "mensuel"
                sections_actives = set(PROFILS_LIASSE["mensuel"])
            else:
                profil = "complet"
                sections_actives = set(PROFILS_LIASSE["complet"])
        elif ch == ord(" ") and not est_cloture:
            code_sel = SECTIONS_LIASSE[idx_sel][0]
            if code_sel in sections_actives:
                if len(sections_actives) > 1:
                    sections_actives.remove(code_sel)
                    profil = "perso"
                else:
                    message_erreur = "Au moins une section doit rester sélectionnée."
            else:
                sections_actives.add(code_sel)
                profil = "perso"
        elif ch in (10, 13, curses.KEY_ENTER, ord("g"), ord("G")):
            safe_addstr(
                stdscr,
                h - 3,
                2,
                "Génération de la liasse PDF en cours...".ljust(min(w - 4, 70)),
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.refresh()
            try:
                ok, msg, _ = generer_liasse_pdf(
                    annee=annee,
                    mois=12 if est_cloture else mois,
                    est_cloture=est_cloture,
                    sections=None if est_cloture else list(sections_actives),
                    inclure_comparatif_n1=inclure_n1,
                )
                if ok:
                    message_info = msg
                else:
                    message_erreur = msg
            except Exception as exc:
                message_erreur = f"Échec génération PDF : {exc}"
