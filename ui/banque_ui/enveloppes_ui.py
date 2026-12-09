"""Écran Curses (ENV) : Enveloppes Livret & Rapatriements (Menu 1.1.3)."""

import curses
from decimal import Decimal

import core.session as session
from core.bdd import exercice_est_cloture
from modules.banque.enveloppes_data import (
    ajouter_ou_maj_enveloppe_xml,
    calculer_etat_enveloppes,
    generer_ecriture_rapatriement_enveloppes,
    maj_parametres_enveloppes_xml,
    supprimer_enveloppe_xml,
)
from ui.aide_ui import afficher_guide_utilisateur
from ui.analyse_ui.tableau_bord_ui import _selectionner_comptes_plus_moins
from ui.composants_ui import (
    afficher_message_bas,
    confirmer_action_popup,
    safe_addstr,
    saisir_date_intelligente,
    saisir_texte_utf8,
    selectionner_compte_depuis_plan,
)
from utils.montants import ZERO_DECIMAL, arrondir_decimal


def _fmt_mnt(val: Decimal, signe: bool = False) -> str:
    if signe:
        return f"{val:+,.2f}".replace(",", " ")
    return f"{val:,.2f}".replace(",", " ")


def _formulaire_enveloppe(
    stdscr, draw_header_fn, env_existante: dict | None = None
) -> tuple[bool, str]:
    """Formulaire Curses de création / modification d'une liaison enveloppe <-> charges."""
    index_xml = env_existante.get("index_xml") if env_existante else None
    compte_env = str(env_existante.get("compte") or "") if env_existante else ""
    libelle = str(env_existante.get("libelle") or "") if env_existante else ""
    charges_inc = list(env_existante.get("charges") or []) if env_existante else []
    charges_exc = list(env_existante.get("exclure") or []) if env_existante else []

    champ = 0  # 0=compte enveloppe, 1=libelle, 2=charges +/-, 3=enregistrer
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        titre = (
            f"ÉDITER ENVELOPPE — {compte_env}"
            if env_existante
            else "NOUVELLE ENVELOPPE LIVRET"
        )
        draw_header_fn(stdscr, "ENV", titre)

        win_w = min(88, max(54, w - 4))
        win = curses.newwin(14, win_w, 4, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " LIAISON ENVELOPPE <-> CHARGES (config/enveloppes_livret.xml) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        inc_aff = ", ".join(charges_inc) if charges_inc else "(aucune — ENTRÉE pour choisir)"
        exc_aff = ", ".join(charges_exc) if charges_exc else "(aucune)"
        lignes = [
            ("1. Compte enveloppe (5 ch.)", compte_env if compte_env else "(ENTRÉE pour choisir)"),
            ("2. Intitulé affiché", libelle if libelle else "(auto depuis le Plan)"),
            ("3. Charges (+ incl. / - excl.)", f"+ {inc_aff}  |  - {exc_aff}"),
            ("ACTION", "[ ENREGISTRER LA LIAISON ]"),
        ]
        for idx, (lbl, val) in enumerate(lignes):
            y_r = 2 + idx * 2
            est_sel = idx == champ
            pref = "> " if est_sel else "  "
            attr_v = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            safe_addstr(win, y_r, 3, f"{pref}{lbl:<31} : ", curses.color_pair(3))
            safe_addstr(win, y_r, 38, val[: max(10, win_w - 41)], attr_v)

        if msg_err:
            safe_addstr(
                win,
                11,
                3,
                f"Erreur : {msg_err}"[: win_w - 6],
                curses.color_pair(7) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Champ   [ENTRÉE] Saisir / Choisir comptes   [V] Enregistrer   [Q/ÉCHAP] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        msg_err = ""
        if key in (ord("q"), ord("Q"), 27):
            return False, "Annulé."
        elif key == curses.KEY_UP:
            champ = (champ - 1) % 4
        elif key in (curses.KEY_DOWN, 9):
            champ = (champ + 1) % 4
        elif key in (10, 13, curses.KEY_ENTER):
            if champ == 0:
                choisi = selectionner_compte_depuis_plan(
                    stdscr, draw_header_fn, filtre_initial="517"
                )
                if choisi:
                    compte_env = choisi
                    champ = 1
            elif champ == 1:
                res = saisir_texte_utf8(
                    win,
                    4,
                    38,
                    min(40, max(15, win_w - 41)),
                    valeur_init=libelle,
                    retourner_none_si_echap=True,
                )
                if res is not None:
                    libelle = res
                    champ = 2
            elif champ == 2:
                sel = _selectionner_comptes_plus_moins(
                    stdscr, draw_header_fn, charges_inc, charges_exc
                )
                if sel is not None:
                    charges_inc, charges_exc = sel
                    champ = 3
            elif champ == 3:
                key = ord("v")

        if key in (ord("v"), ord("V")):
            ok, msg = ajouter_ou_maj_enveloppe_xml(
                compte_enveloppe=compte_env,
                libelle=libelle,
                charges_inclus=charges_inc,
                charges_exclus=charges_exc,
                index_existant=index_xml,
            )
            if ok:
                return True, msg
            msg_err = msg


def _formulaire_parametres_enveloppes(
    stdscr, draw_header_fn, compte_courant_init: str, seuil_init: Decimal
) -> tuple[bool, str]:
    """Popup Curses pour modifier le compte courant cible et le seuil d'alerte (€)."""
    cpt_cc = compte_courant_init
    seuil_str = str(int(seuil_init)) if seuil_init == int(seuil_init) else f"{seuil_init:.2f}"
    champ = 0
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "ENV", "PARAMÈTRES DES ENVELOPPES LIVRET")

        win_w = min(76, max(50, w - 4))
        win = curses.newwin(12, win_w, 4, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " PARAMÈTRES GLOBAUX (config/enveloppes_livret.xml) ",
            curses.color_pair(4) | curses.A_BOLD,
        )
        lignes = [
            ("1. Compte courant cible (5 ch.)", cpt_cc),
            ("2. Seuil d'alerte TDB (€)", f"{seuil_str} €"),
            ("ACTION", "[ ENREGISTRER LES PARAMÈTRES ]"),
        ]
        for idx, (lbl, val) in enumerate(lignes):
            y_r = 2 + idx * 2
            est_sel = idx == champ
            pref = "> " if est_sel else "  "
            attr_v = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            safe_addstr(win, y_r, 3, f"{pref}{lbl:<32} : ", curses.color_pair(3))
            safe_addstr(win, y_r, 39, val[: max(10, win_w - 42)], attr_v)

        if msg_err:
            safe_addstr(
                win, 9, 3, f"Erreur : {msg_err}"[: win_w - 6], curses.color_pair(7) | curses.A_BOLD
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Champ   [ENTRÉE] Modifier   [V] Valider   [Q/ÉCHAP] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        msg_err = ""
        if key in (ord("q"), ord("Q"), 27):
            return False, "Annulé."
        elif key == curses.KEY_UP:
            champ = (champ - 1) % 3
        elif key in (curses.KEY_DOWN, 9):
            champ = (champ + 1) % 3
        elif key in (10, 13, curses.KEY_ENTER):
            if champ == 0:
                choisi = selectionner_compte_depuis_plan(
                    stdscr, draw_header_fn, filtre_initial="512"
                )
                if choisi:
                    cpt_cc = choisi
                    champ = 1
            elif champ == 1:
                res = saisir_texte_utf8(
                    win,
                    4,
                    39,
                    12,
                    valeur_init=seuil_str,
                    filtre_chars="0123456789.,",
                    retourner_none_si_echap=True,
                )
                if res is not None and res.strip():
                    seuil_str = res.strip()
                    champ = 2
            elif champ == 2:
                key = ord("v")
        if key in (ord("v"), ord("V")):
            ok, msg = maj_parametres_enveloppes_xml(cpt_cc, seuil_str)
            if ok:
                return True, msg
            msg_err = msg


def afficher_enveloppes_livret(stdscr, draw_header_fn) -> None:
    """Écran principal (ENV) de suivi des enveloppes livret et génération d'écriture multi-lignes."""
    curses.curs_set(0)
    idx_sel = 0
    scroll = 0
    coches: set[str] | None = None
    msg_flash = ""
    msg_err = False

    while True:
        ex_actif = session.obtenir_exercice_actif()
        est_cloture = exercice_est_cloture(ex_actif)
        try:
            etat = calculer_etat_enveloppes(annee=ex_actif)
            err_xml = ""
        except Exception as exc:
            etat = None
            err_xml = str(exc)

        lignes = etat["lignes"] if etat else []
        if coches is None:
            coches = {l["compte"] for l in lignes if l["a_transferer"] != ZERO_DECIMAL}
        else:
            comptes_valides = {l["compte"] for l in lignes}
            coches &= comptes_valides

        if idx_sel >= len(lignes):
            idx_sel = max(0, len(lignes) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "ENV", f"ENVELOPPES LIVRET & RAPATRIEMENTS ({ex_actif})")

        if err_xml:
            safe_addstr(
                stdscr,
                5,
                4,
                f"Erreur config/enveloppes_livret.xml : {err_xml}"[: max(10, w - 8)],
                curses.color_pair(7) | curses.A_BOLD,
            )
            safe_addstr(stdscr, h - 2, 2, " [R] Recharger   [Q/ÉCHAP] Retour", curses.A_DIM)
            stdscr.refresh()
            key = stdscr.getch()
            if key in (ord("q"), ord("Q"), 27):
                return
            continue

        cc_code = etat["compte_courant"]
        cc_lib = etat["libelle_compte_courant"]
        seuil = etat["seuil_alerte"]
        safe_addstr(
            stdscr,
            4,
            2,
            f"Compte courant cible : {cc_code} ({cc_lib})   |   Seuil d'alerte TDB : {seuil:.2f} €"[: max(10, w - 4)],
            curses.color_pair(4) | curses.A_BOLD,
        )

        h_box = max(7, h - 10)
        w_box = max(60, w - 4)
        win = curses.newwin(h_box, w_box, 6, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" ENVELOPPES CONFIGURÉES ({len(lignes)}) ",
            curses.color_pair(3) | curses.A_BOLD,
        )

        w_in = w_box - 4
        w_env = max(16, w_in - 68)
        entete = (
            f" {'SEL':<3} | {'ENVELOPPE':<{w_env}} | {'SOLDE ENV':>10} | "
            f"{'CHARGES':>9} | {'RAPATRIÉ':>9} | {'À TRANSF.':>10} | {'STATUT':<13}"
        )
        safe_addstr(win, 1, 2, entete[:w_in], curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h_box - 3)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        if not lignes:
            safe_addstr(
                win,
                3,
                4,
                "Aucune enveloppe configurée. Appuyez sur [C] pour lier une enveloppe à ses charges.",
                curses.A_DIM,
            )
        else:
            for i, l in enumerate(lignes[scroll : scroll + max_rows]):
                idx_reel = scroll + i
                est_sel = idx_reel == idx_sel
                est_coche = l["compte"] in coches
                coche_txt = "[X]" if est_coche else "[ ]"
                nom_aff = f"{l['compte']} {l['libelle']}"[:w_env]
                stat = l["statut"]
                if stat == "A_JOUR":
                    stat_txt = "À jour"
                elif stat == "A_RAPATRIER":
                    stat_txt = "À rapatrier"
                elif stat == "DEPASSEMENT":
                    stat_txt = f"Négatif ({l['solde_apres']:.0f})"
                else:
                    stat_txt = "À reverser"

                ligne_txt = (
                    f" {coche_txt:<3} | {nom_aff:<{w_env}} | "
                    f"{_fmt_mnt(l['solde_enveloppe']):>10} | "
                    f"{_fmt_mnt(l['charges_payees']):>9} | "
                    f"{_fmt_mnt(l['deja_rapatrie']):>9} | "
                    f"{_fmt_mnt(l['a_transferer'], True):>10} | {stat_txt[:13]:<13}"
                )
                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif stat == "DEPASSEMENT":
                    attr = curses.color_pair(7) | curses.A_BOLD
                elif stat in ("A_RAPATRIER", "A_REVERSER"):
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(win, 2 + i, 2, ligne_txt[:w_in], attr)

        # Total sélectionné
        sel_lignes = [
            l for l in lignes if l["compte"] in coches and l["a_transferer"] != ZERO_DECIMAL
        ]
        total_sel = ZERO_DECIMAL
        for l in sel_lignes:
            total_sel = arrondir_decimal(total_sel + l["a_transferer"])

        sens_lbl = (
            f"Livret -> {cc_code}"
            if total_sel >= ZERO_DECIMAL
            else f"{cc_code} -> Livret"
        )
        badge_seuil = (
            f"  [SEUIL {seuil:.2f} € DÉPASSÉ]"
            if abs(total_sel) >= seuil and total_sel != ZERO_DECIMAL
            else ""
        )
        txt_tot = f" TOTAL SÉLECTIONNÉ ({sens_lbl}, {len(sel_lignes)} env.) : {_fmt_mnt(total_sel, True)} €{badge_seuil}"
        attr_tot = (
            curses.color_pair(4) | curses.A_BOLD
            if abs(total_sel) >= seuil and total_sel != ZERO_DECIMAL
            else curses.color_pair(6) | curses.A_BOLD
        )
        safe_addstr(stdscr, h - 4, 2, txt_tot[: max(10, w - 4)], attr_tot)

        if msg_flash:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                msg_flash[: max(10, w - 4)],
                (curses.color_pair(7) if msg_err else curses.color_pair(6))
                | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [ESPACE] Cocher  [V] Générer écriture  [C] Ajouter  [ENTRÉE/M] Éditer  [S] Suppr.  [P] Paramètres  [R] Recharger  [?] Aide  [Q] Retour"[: max(10, w - 4)],
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        msg_flash = ""
        msg_err = False

        if key in (ord("q"), ord("Q"), 27):
            return
        elif key in (curses.KEY_F1, ord("?"), 265):
            afficher_guide_utilisateur(stdscr, draw_header_fn)
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(lignes) - 1:
            idx_sel += 1
        elif key == ord(" ") and lignes:
            cpt = lignes[idx_sel]["compte"]
            if cpt in coches:
                coches.remove(cpt)
            else:
                coches.add(cpt)
        elif key in (ord("r"), ord("R")):
            coches = None
            msg_flash = "Configuration config/enveloppes_livret.xml rechargée."
        elif key in (ord("c"), ord("C"), ord("a"), ord("A")):
            ok, msg = _formulaire_enveloppe(stdscr, draw_header_fn, env_existante=None)
            msg_flash = msg
            msg_err = not ok
            if ok:
                coches = None
        elif key in (ord("m"), ord("M"), 10, 13, curses.KEY_ENTER) and lignes:
            ok, msg = _formulaire_enveloppe(
                stdscr, draw_header_fn, env_existante=lignes[idx_sel]
            )
            msg_flash = msg
            msg_err = not ok
            if ok:
                coches = None
        elif key in (ord("s"), ord("S")) and lignes:
            env_s = lignes[idx_sel]
            if confirmer_action_popup(
                stdscr, f"Supprimer la liaison '{env_s['compte']} {env_s['libelle']}' ?"
            ):
                ok, msg = supprimer_enveloppe_xml(int(env_s["index_xml"]))
                msg_flash = msg
                msg_err = not ok
                if ok:
                    coches = None
        elif key in (ord("p"), ord("P")):
            ok, msg = _formulaire_parametres_enveloppes(
                stdscr, draw_header_fn, cc_code, seuil
            )
            msg_flash = msg
            msg_err = not ok
        elif key in (ord("v"), ord("V")):
            if est_cloture:
                msg_flash = f"Exercice {ex_actif} clôturé : génération impossible."
                msg_err = True
                continue
            if not sel_lignes:
                msg_flash = "Cochez au moins une enveloppe ayant un montant à transférer."
                msg_err = True
                continue

            # Demande de la date de l'écriture
            win_d = curses.newwin(6, 56, max(4, h // 2 - 3), max(2, (w - 56) // 2))
            win_d.box()
            safe_addstr(
                win_d, 0, 2, " DATE DU TRANSFERT LIVRET ", curses.color_pair(4) | curses.A_BOLD
            )
            safe_addstr(win_d, 2, 2, "Date de l'écriture (JJ/MM/AAAA, ÉCHAP = annuler) :")
            win_d.refresh()
            dt_def = session.obtenir_date_du_jour()
            date_def = (
                dt_def.strftime("%d/%m/%Y")
                if dt_def.year == ex_actif
                else f"31/12/{ex_actif}"
            )
            date_saisie = saisir_date_intelligente(win_d, 4, 2, valeur_initiale=date_def)
            if not date_saisie:
                continue

            question = (
                f"Générer l'écriture multi-lignes ({len(sel_lignes)} env., "
                f"net {total_sel:+.2f} € {sens_lbl}) au {date_saisie} ?"
            )
            if confirmer_action_popup(stdscr, question):
                ok, msg, _ = generer_ecriture_rapatriement_enveloppes(
                    lignes_selectionnees=sel_lignes,
                    date_op=date_saisie,
                    annee=ex_actif,
                )
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    coches = None
