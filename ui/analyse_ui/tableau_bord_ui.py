"""Écran Curses (TDB) : Tableau de bord synthétique (Menu 0)."""

import curses
from decimal import Decimal

from modules.analyse.controles_compta_data import (
    acquitter_alerte_controle,
    reactiver_alerte_controle,
)
from modules.analyse.tableau_bord_data import (
    NIVEAUX_NOTES,
    ajouter_note_tableau_bord,
    ajouter_ou_maj_poste_budget_xml,
    ajouter_ou_maj_solde_suivi_xml,
    basculer_niveau_note_tableau_bord,
    calculer_tableau_bord_complet,
    modifier_note_tableau_bord,
    supprimer_note_tableau_bord,
    supprimer_poste_budget_xml,
    supprimer_solde_suivi_xml,
)
from modules.plan_comptable.comptes_data import obtenir_plan_comptes_hierarchique
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import (
    afficher_message_bas,
    confirmer_action_popup,
    safe_addstr,
    saisir_texte_utf8,
)
from utils.montants import ZERO_DECIMAL


def _fmt_mnt(val: Decimal, signe: bool = False) -> str:
    """Formate un Decimal avec séparateur de milliers espace et 2 décimales."""
    if signe:
        return f"{val:+,.2f}".replace(",", " ")
    return f"{val:,.2f}".replace(",", " ")


def _dessiner_cadre(win, titre: str, actif: bool) -> None:
    """Dessine la bordure et le titre d'un panneau du tableau de bord."""
    win.erase()
    if actif:
        win.attron(curses.color_pair(2))
        win.box()
        win.attroff(curses.color_pair(2))
        safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(2) | curses.A_BOLD)
    else:
        win.attron(curses.color_pair(3))
        win.box()
        win.attroff(curses.color_pair(3))
        safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(3) | curses.A_BOLD)


def _popup_saisie_note(
    stdscr, titre: str, valeur_init: str = "", niveau_init: str = "NORMAL"
) -> tuple[str, str] | None:
    """Popup Curses centré pour saisir/modifier une note libre et sa couleur (Normal/Jaune/Rouge)."""
    h, w = stdscr.getmaxyx()
    pop_w = min(78, max(50, w - 8))
    pop_h = 10
    y0 = max(2, (h - pop_h) // 2)
    x0 = max(2, (w - pop_w) // 2)

    texte = valeur_init or ""
    niveau = niveau_init if niveau_init in NIVEAUX_NOTES else "NORMAL"
    champ = 0  # 0=Texte, 1=Niveau, 2=Valider

    labels_niv = {
        "NORMAL": ("Normal (Blanc)", curses.color_pair(1) | curses.A_BOLD),
        "ALERTE": ("À surveiller (Jaune)", curses.color_pair(4) | curses.A_BOLD),
        "CRITIQUE": ("Critique (Rouge)", curses.color_pair(7) | curses.A_BOLD),
    }

    while True:
        win = curses.newwin(pop_h, pop_w, y0, x0)
        win.box()
        safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(4) | curses.A_BOLD)

        pref0 = "> " if champ == 0 else "  "
        safe_addstr(win, 2, 2, f"{pref0}1. Texte  : ", curses.color_pair(3))
        val_txt = texte if texte else "(appuyez sur ENTRÉE)"
        safe_addstr(
            win,
            2,
            15,
            val_txt[: max(10, pop_w - 18)],
            curses.color_pair(2) | curses.A_BOLD if champ == 0 else curses.color_pair(1),
        )

        pref1 = "> " if champ == 1 else "  "
        lbl_n, attr_n = labels_niv[niveau]
        safe_addstr(win, 4, 2, f"{pref1}2. Niveau : ", curses.color_pair(3))
        safe_addstr(
            win,
            4,
            15,
            f"[ {lbl_n} ]",
            curses.color_pair(2) | curses.A_BOLD if champ == 1 else attr_n,
        )

        pref2 = "> " if champ == 2 else "  "
        safe_addstr(
            win,
            6,
            2,
            f"{pref2}[ ENREGISTRER LA NOTE ]",
            curses.color_pair(2) | curses.A_BOLD if champ == 2 else curses.color_pair(1),
        )
        safe_addstr(
            win,
            pop_h - 2,
            2,
            "[↑/↓] Champ  [ENTRÉE] Saisir  [ESPACE] Couleur  [V] Valider  [ÉCHAP] Annuler"[: pop_w - 4],
            curses.A_DIM,
        )
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (27, ord("q"), ord("Q")):
            return None
        elif key == curses.KEY_UP:
            champ = (champ - 1) % 3
        elif key in (curses.KEY_DOWN, 9):
            champ = (champ + 1) % 3
        elif key == ord(" "):
            niveau = NIVEAUX_NOTES[(NIVEAUX_NOTES.index(niveau) + 1) % len(NIVEAUX_NOTES)]
        elif key in (10, 13, curses.KEY_ENTER):
            if champ == 0:
                res = saisir_texte_utf8(
                    win,
                    2,
                    15,
                    min(120, pop_w - 18),
                    valeur_init=texte,
                    retourner_none_si_echap=True,
                )
                if res is not None:
                    texte = res
                    champ = 1
            elif champ == 1:
                niveau = NIVEAUX_NOTES[(NIVEAUX_NOTES.index(niveau) + 1) % len(NIVEAUX_NOTES)]
            elif champ == 2:
                key = ord("v")
        if key in (ord("v"), ord("V")):
            if texte.strip():
                return texte.strip(), niveau
            champ = 0


def _selectionner_comptes_plus_moins(
    stdscr,
    draw_header_fn,
    inclus_init: list[str],
    exclus_init: list[str],
) -> tuple[list[str], list[str]] | None:
    """Sélecteur dans le Plan de comptes permettant de marquer chaque compte/racine en [+] ou [-]."""
    inclus = set(str(c).strip() for c in (inclus_init or []) if str(c).strip())
    exclus = set(str(c).strip() for c in (exclus_init or []) if str(c).strip())
    exclus -= inclus

    filtre_str = ""
    current_row = 0
    scroll_offset = 0

    while True:
        comptes = obtenir_plan_comptes_hierarchique(filtre_str)
        if current_row >= len(comptes):
            current_row = max(0, len(comptes) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "TDB", "CHOIX DES COMPTES DE L'AGRÉGAT (+ INCLURE / - EXCLURE)")

        recap_inc = ", ".join(sorted(inclus)) if inclus else "(aucun)"
        recap_exc = ", ".join(sorted(exclus)) if exclus else "(aucun)"
        safe_addstr(
            stdscr,
            4,
            2,
            f"Inclus (+) : {recap_inc}   |   Exclus (-) : {recap_exc}"[: max(10, w - 4)],
            curses.color_pair(4) | curses.A_BOLD,
        )
        filtre_aff = f"Filtre actif : '{filtre_str}'" if filtre_str else "Filtre : Tous les comptes (racines + 5 chiffres)"
        safe_addstr(stdscr, 5, 2, filtre_aff[: max(10, w - 4)], curses.color_pair(3))

        w_lib = max(20, w - 34)
        header_table = f" {'+/-':<5} | {'COMPTE':<8} | {'LIBELLÉ COMPTABLE':<{w_lib}} | {'TYPE':<8}"
        safe_addstr(
            stdscr, 6, 2, header_table[: max(10, w - 4)], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_display_rows = max(3, h - 10)
        if current_row < scroll_offset:
            scroll_offset = current_row
        elif current_row >= scroll_offset + max_display_rows:
            scroll_offset = current_row - max_display_rows + 1

        if not comptes:
            safe_addstr(stdscr, 8, 4, "Aucun compte ne correspond au filtre.", curses.A_DIM)
        else:
            for idx in range(
                scroll_offset, min(scroll_offset + max_display_rows, len(comptes))
            ):
                c_id, _, c_lib, niveau, _, _, type_racine, *_ = comptes[idx]
                c_id_str = str(c_id).strip()
                if c_id_str in inclus:
                    marque = "[+]"
                elif c_id_str in exclus:
                    marque = "[-]"
                else:
                    marque = "[ ]"

                indent = "  " * (niveau - 1) + "└── " if niveau > 0 else ""
                statut = (
                    "CLASSE"
                    if niveau == 0
                    else (f"RAC {type_racine}" if type_racine > 0 else "Mouvemt.")
                )
                lib_txt = (indent + str(c_lib))[:w_lib]
                line_str = f" {marque:<5} | {c_id_str:<8} | {lib_txt:<{w_lib}} | {statut:<8}"
                row_y = 7 + (idx - scroll_offset)

                if idx == current_row:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif c_id_str in inclus:
                    attr = curses.color_pair(6) | curses.A_BOLD
                elif c_id_str in exclus:
                    attr = curses.color_pair(7) | curses.A_BOLD
                elif niveau == 0 or type_racine > 0:
                    attr = curses.color_pair(3)
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, row_y, 2, line_str[: max(10, w - 4)], attr)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [+] Inclure  [-] Exclure  [ESPACE] Cycler  [F] Filtrer  [R] Reset filtre  [ENTRÉE] Valider  [Q/ÉCHAP] Annuler"[: max(10, w - 4)],
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP and current_row > 0:
            current_row -= 1
        elif key == curses.KEY_DOWN and current_row < len(comptes) - 1:
            current_row += 1
        elif key == curses.KEY_PPAGE:
            current_row = max(0, current_row - max_display_rows)
        elif key == curses.KEY_NPAGE and comptes:
            current_row = min(len(comptes) - 1, current_row + max_display_rows)
        elif key == ord("+") and comptes:
            cid = str(comptes[current_row][0]).strip()
            exclus.discard(cid)
            if cid in inclus:
                inclus.remove(cid)
            else:
                inclus.add(cid)
        elif key == ord("-") and comptes:
            cid = str(comptes[current_row][0]).strip()
            inclus.discard(cid)
            if cid in exclus:
                exclus.remove(cid)
            else:
                exclus.add(cid)
        elif key == ord(" ") and comptes:
            cid = str(comptes[current_row][0]).strip()
            if cid in inclus:
                inclus.remove(cid)
                exclus.add(cid)
            elif cid in exclus:
                exclus.remove(cid)
            else:
                inclus.add(cid)
        elif key in (ord("f"), ord("F")):
            safe_addstr(stdscr, h - 3, 2, "Filtrer (numéro ou texte) : ", curses.color_pair(3))
            res = saisir_texte_utf8(
                stdscr, h - 3, 30, 24, valeur_init=filtre_str, retourner_none_si_echap=True
            )
            if res is not None:
                filtre_str = res.strip()
                current_row = 0
                scroll_offset = 0
        elif key in (ord("r"), ord("R")):
            filtre_str = ""
            current_row = 0
            scroll_offset = 0
        elif key in (10, 13, curses.KEY_ENTER):
            return sorted(inclus), sorted(exclus)


def _formulaire_agregat_budget(
    stdscr,
    draw_header_fn,
    poste_existant: dict | None = None,
    mode: str = "BUDGET",
) -> tuple[bool, str]:
    """Formulaire Curses de création ou modification d'un agrégat XML (BUDGET ou SOLDE)."""
    est_solde = mode == "SOLDE"
    index_xml = poste_existant.get("index_xml") if poste_existant else None
    libelle = str(poste_existant.get("libelle") or "") if poste_existant else ""
    codes_inclus = list(poste_existant.get("codes") or []) if poste_existant else []
    codes_exclus = list(poste_existant.get("exclure") or []) if poste_existant else []
    seuil_init = (
        str(int(poste_existant["seuil_alerte_pct"]))
        if poste_existant and poste_existant.get("seuil_alerte_pct") is not None
        else "85"
    )
    seuil_str = seuil_init

    champ_actif = 0
    nb_champs = 3 if est_solde else 4
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        type_lbl = "SUIVI DE SOLDE" if est_solde else "AGRÉGAT BUDGÉTAIRE"
        titre = (
            f"ÉDITER LE {type_lbl} — {libelle or '(sans titre)'}"
            if poste_existant
            else f"NOUVEAU {type_lbl}"
        )
        draw_header_fn(stdscr, "TDB", titre)

        win_w = min(88, max(54, w - 4))
        win = curses.newwin(13 if est_solde else 14, win_w, 4, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" PARAMÉTRAGE {type_lbl} (config/tableau_bord.xml) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        inc_aff = ", ".join(codes_inclus) if codes_inclus else "(aucun — ENTRÉE pour choisir)"
        exc_aff = ", ".join(codes_exclus) if codes_exclus else "(aucun)"
        lignes_form = [
            ("1. Intitulé de l'agrégat", libelle if libelle else "(vide)"),
            ("2. Comptes (+ inclus / - exclus)", f"+ {inc_aff}  |  - {exc_aff}"),
        ]
        if not est_solde:
            lignes_form.append(("3. Seuil alerte jaune (%)", f"{seuil_str} %"))
        lignes_form.append(("ACTION", "[ ENREGISTRER ET RECHARGER LE TABLEAU DE BORD ]"))

        for idx, (lbl, val) in enumerate(lignes_form):
            y_r = 2 + idx * 2
            est_sel = idx == champ_actif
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
                win,
                10 if est_solde else 11,
                3,
                f"Erreur : {msg_err}"[: win_w - 6],
                curses.color_pair(5) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Champ   [ENTRÉE] Éditer / Choisir comptes (+/-)   [V] Enregistrer   [Q/ÉCHAP] Annuler",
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
            champ_actif = (champ_actif - 1) % nb_champs
        elif key in (curses.KEY_DOWN, 9):
            champ_actif = (champ_actif + 1) % nb_champs
        elif key in (10, 13, curses.KEY_ENTER):
            if champ_actif == 0:
                res = saisir_texte_utf8(
                    win,
                    2,
                    39,
                    min(45, max(15, win_w - 42)),
                    valeur_init=libelle,
                    retourner_none_si_echap=True,
                )
                if res is not None:
                    libelle = res
                    champ_actif = 1
            elif champ_actif == 1:
                sel = _selectionner_comptes_plus_moins(
                    stdscr, draw_header_fn, codes_inclus, codes_exclus
                )
                if sel is not None:
                    codes_inclus, codes_exclus = sel
                    champ_actif = nb_champs - 1
            elif not est_solde and champ_actif == 2:
                res_s = saisir_texte_utf8(
                    win,
                    6,
                    39,
                    6,
                    valeur_init=seuil_str,
                    filtre_chars="0123456789.,",
                    retourner_none_si_echap=True,
                )
                if res_s is not None and res_s.strip():
                    seuil_str = res_s.strip()
                    champ_actif = 3
            elif champ_actif == nb_champs - 1:
                key = ord("v")

        if key in (ord("v"), ord("V")):
            if est_solde:
                ok, msg = ajouter_ou_maj_solde_suivi_xml(
                    libelle=libelle,
                    codes_inclus=codes_inclus,
                    codes_exclus=codes_exclus,
                    index_existant=index_xml,
                )
            else:
                ok, msg = ajouter_ou_maj_poste_budget_xml(
                    libelle=libelle,
                    codes_inclus=codes_inclus,
                    codes_exclus=codes_exclus,
                    index_existant=index_xml,
                    seuil_alerte_pct=seuil_str,
                )
            if ok:
                return True, msg
            msg_err = msg


def afficher_tableau_bord(stdscr, draw_header_fn) -> None:
    """Écran principal (TDB) du Tableau de bord synthétique."""
    from ui.composants_ui import marquer_tableau_bord_actif

    with marquer_tableau_bord_actif(stdscr):
        _boucle_tableau_bord(stdscr, draw_header_fn)


def _boucle_tableau_bord(stdscr, draw_header_fn) -> None:
    """Boucle Curses interne du Tableau de bord synthétique."""
    curses.curs_set(0)

    # Panneaux navigables par TAB : 0=Banques, 1=Budgets, 2=Suivi soldes, 3=Notes, 4=Anomalies
    bloc_actif = 1  # Focus par défaut sur Budgets restants
    scrolls = {0: 0, 1: 0, 2: 0, 3: 0, 4: 0}
    idx_budget = 0
    idx_solde = 0
    idx_note = 0
    idx_ano = 0
    afficher_acquittees = False
    horizon_budget = "MOIS"  # "MOIS" -> "TRIMESTRE" -> "ANNUEL"
    msg_flash = ""
    msg_err = False

    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        titre_tdb = f"TABLEAU DE BORD — {donnees['nom_mois'].upper()} {donnees['annee']}"
        draw_header_fn(stdscr, "TDB", titre_tdb)

        if h < 20 or w < 72:
            safe_addstr(
                stdscr,
                6,
                4,
                "Terminal trop petit pour afficher le Tableau de bord (minimum 72x20).",
                curses.color_pair(4) | curses.A_BOLD,
            )
            safe_addstr(
                stdscr, h - 2, 2, " [R] Rafraîchir   [Q/ÉCHAP] Retour", curses.A_DIM
            )
            stdscr.refresh()
            key = stdscr.getch()
            if key in (ord("q"), ord("Q"), 27):
                return
            if key in (ord("r"), ord("R")):
                donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
            continue

        # Découpage vertical (entre ligne 4 et h - 3)
        zone_h = h - 7
        h_haut = max(7, min(9, zone_h // 3))
        h_bas = max(5, min(8, zone_h // 4))
        h_mil = max(6, zone_h - h_haut - h_bas)
        y_haut = 4
        y_mil = y_haut + h_haut
        y_bas = y_mil + h_mil

        # Découpage horizontal (2 colonnes)
        w_tot = w - 4
        w_gauche = (w_tot - 1) // 2
        w_droite = w_tot - 1 - w_gauche
        x_gauche = 2
        x_droite = 2 + w_gauche + 1

        # ==================================================================
        # 1. HAUT GAUCHE : COMPTES BANCAIRES
        # ==================================================================
        win_bnq = curses.newwin(h_haut, w_gauche, y_haut, x_gauche)
        _dessiner_cadre(win_bnq, "1. COMPTES BANCAIRES", bloc_actif == 0)

        comptes_bnq = donnees["banques"]["comptes"]
        w_in_g = w_gauche - 4
        w_nom_b = max(10, w_in_g - 34)
        ent_b = f"{'COMPTE':<{w_nom_b}} {'COMPTA €':>11} │ {'RELEVÉ OFX':>18}"
        safe_addstr(win_bnq, 1, 2, ent_b[:w_in_g], curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows_b = max(1, h_haut - 4)
        scrolls[0] = max(0, min(scrolls[0], max(0, len(comptes_bnq) - max_rows_b)))

        if not comptes_bnq:
            safe_addstr(
                win_bnq, 2, 2, "Aucun compte bancaire actif (Menu 2.1).", curses.A_DIM
            )
        else:
            for i, cb in enumerate(comptes_bnq[scrolls[0] : scrolls[0] + max_rows_b]):
                marq = "★ " if cb["est_principal"] else "  "
                nom_aff = f"{marq}{cb['libelle']}"[:w_nom_b]
                s_cpt = _fmt_mnt(cb["solde_compta"])
                if cb["solde_ofx"] is not None:
                    d_courte = cb["date_ofx"][:5] if cb["date_ofx"] else ""
                    s_ofx = f"{_fmt_mnt(cb['solde_ofx'])}"
                    if d_courte:
                        s_ofx = f"{s_ofx} ({d_courte})"
                else:
                    s_ofx = "—"
                ligne = f"{nom_aff:<{w_nom_b}} {s_cpt:>11} │ {s_ofx:>18}"
                if cb["solde_compta"] < ZERO_DECIMAL:
                    attr = curses.color_pair(5) | curses.A_BOLD
                elif cb["est_principal"]:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(win_bnq, 2 + i, 2, ligne[:w_in_g], attr)

        tot_b = f"{'TOTAL TRÉSORERIE'[:w_nom_b]:<{w_nom_b}} {_fmt_mnt(donnees['banques']['total_compta']):>11}"
        safe_addstr(
            win_bnq, h_haut - 2, 2, tot_b[:w_in_g], curses.color_pair(4) | curses.A_BOLD
        )

        # ==================================================================
        # 2. HAUT DROITE : TRÉSORERIE DU PIRE
        # ==================================================================
        treso = donnees["tresorerie_pire"]
        win_pire = curses.newwin(h_haut, w_droite, y_haut, x_droite)
        _dessiner_cadre(
            win_pire, f"2. TRÉSORERIE DU PIRE ({treso['fin_mois']})", False
        )
        w_in_d = w_droite - 4

        if not treso["compte_principal"]:
            safe_addstr(
                win_pire,
                2,
                2,
                "Aucun compte principal défini.",
                curses.color_pair(4) | curses.A_BOLD,
            )
            safe_addstr(
                win_pire,
                3,
                2,
                "Allez dans Menu 2.1 et appuyez sur [P] pour choisir",
                curses.A_DIM,
            )
            safe_addstr(win_pire, 4, 2, "votre compte bancaire principal ★.", curses.A_DIM)
        else:
            cp = treso["compte_principal"]
            w_lbl_p = max(14, w_in_d - 14)
            safe_addstr(
                win_pire,
                1,
                2,
                f"Principal ★ : {cp['nom_banque']} - {cp['libelle']}"[:w_in_d],
                curses.color_pair(4) | curses.A_BOLD,
            )
            safe_addstr(
                win_pire,
                2,
                2,
                f"{'  Solde comptable actuel':<{w_lbl_p}} {_fmt_mnt(treso['solde_principal'], True):>12} €"[:w_in_d],
                curses.color_pair(1),
            )
            lbl_det = f"- Dettes tiers ({treso['nb_dettes_tiers']})"
            safe_addstr(
                win_pire,
                3,
                2,
                f"{lbl_det:<{w_lbl_p}} {_fmt_mnt(-treso['dettes_tiers'], True):>12} €"[:w_in_d],
                curses.color_pair(4) if treso["dettes_tiers"] > ZERO_DECIMAL else curses.A_DIM,
            )
            lbl_abo = f"- Abonnements à venir ({treso['nb_abonnements']})"
            safe_addstr(
                win_pire,
                4,
                2,
                f"{lbl_abo:<{w_lbl_p}} {_fmt_mnt(-treso['abonnements_a_venir'], True):>12} €"[:w_in_d],
                curses.color_pair(4)
                if treso["abonnements_a_venir"] > ZERO_DECIMAL
                else curses.A_DIM,
            )
            attr_pire = (
                curses.color_pair(7) | curses.A_BOLD
                if treso["tresorerie_pire"] < ZERO_DECIMAL
                else curses.color_pair(6) | curses.A_BOLD
            )
            safe_addstr(
                win_pire,
                h_haut - 2,
                2,
                f"{'= TRÉSORERIE DU PIRE':<{w_lbl_p}} {_fmt_mnt(treso['tresorerie_pire'], True):>12} €"[:w_in_d],
                attr_pire,
            )

        # ==================================================================
        # 3. MILIEU GAUCHE : BUDGETS RESTANTS (MOIS / TRIMESTRE / ANNUEL)
        # ==================================================================
        win_bud = curses.newwin(h_mil, w_gauche, y_mil, x_gauche)
        lbl_hor = {"MOIS": "MOIS", "TRIMESTRE": "TRIM.", "ANNUEL": "ANNUEL"}.get(
            donnees.get("horizon_budget", "MOIS"), "MOIS"
        )
        _dessiner_cadre(
            win_bud,
            f"3. BUDGETS RESTANTS ({lbl_hor} · AU {donnees['fin_budget']}) [P/C/M/S]",
            bloc_actif == 1,
        )

        budgets = donnees["budgets"]
        if idx_budget >= len(budgets):
            idx_budget = max(0, len(budgets) - 1)
        w_lib_bud = max(10, w_in_g - 45)
        ent_bud = (
            f"      {'LIBELLÉ':<{w_lib_bud}} {'RÉAL.':>10} │ {'À VENIR':>10} │ {'DISPO €':>11}"
        )
        safe_addstr(win_bud, 1, 2, ent_bud[:w_in_g], curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows_bud = max(1, h_mil - 3)
        if idx_budget < scrolls[1]:
            scrolls[1] = idx_budget
        elif idx_budget >= scrolls[1] + max_rows_bud:
            scrolls[1] = idx_budget - max_rows_bud + 1

        if donnees["erreur_xml"]:
            safe_addstr(
                win_bud,
                2,
                2,
                f"XML invalide : {donnees['erreur_xml']}"[:w_in_g],
                curses.color_pair(5) | curses.A_BOLD,
            )
        elif not budgets:
            safe_addstr(
                win_bud,
                2,
                2,
                "Aucun agrégat. Appuyez sur [C] pour en ajouter un.",
                curses.A_DIM,
            )
        else:
            for i, b in enumerate(budgets[scrolls[1] : scrolls[1] + max_rows_bud]):
                idx_reel = scrolls[1] + i
                est_sel = bloc_actif == 1 and idx_reel == idx_budget
                statut_b = b["statut"]
                marq_dep = "!" if statut_b == "DEPASSE" else " "
                tag_b = (
                    "[!] "
                    if statut_b == "DEPASSE"
                    else ("[~] " if statut_b == "ALERTE" else "    ")
                )
                a_venir_val = b.get("a_venir", ZERO_DECIMAL)
                a_venir_str = f"{_fmt_mnt(a_venir_val):>10}" if a_venir_val != ZERO_DECIMAL else f"{'—':>10}"
                corps = (
                    f"{tag_b}{b['libelle'][:w_lib_bud]:<{w_lib_bud}} "
                    f"{_fmt_mnt(b['realise']):>10} │ {a_venir_str} │ "
                    f"{_fmt_mnt(b['reste'], True):>10}{marq_dep}"
                )
                if est_sel and statut_b in ("DEPASSE", "ALERTE"):
                    attr_etat = (
                        curses.color_pair(7) | curses.A_BOLD
                        if statut_b == "DEPASSE"
                        else curses.color_pair(4) | curses.A_BOLD
                    )
                    safe_addstr(
                        win_bud, 2 + i, 2, "> ", curses.color_pair(2) | curses.A_BOLD
                    )
                    safe_addstr(
                        win_bud, 2 + i, 4, corps[: max(1, w_in_g - 2)], attr_etat
                    )
                elif est_sel:
                    safe_addstr(
                        win_bud,
                        2 + i,
                        2,
                        f"> {corps}"[:w_in_g],
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    if statut_b == "DEPASSE":
                        attr = curses.color_pair(7) | curses.A_BOLD
                    elif statut_b == "ALERTE":
                        attr = curses.color_pair(4) | curses.A_BOLD
                    else:
                        attr = curses.color_pair(1)
                    safe_addstr(win_bud, 2 + i, 2, f"  {corps}"[:w_in_g], attr)

        # ==================================================================
        # 4. MILIEU DROITE HAUT : SUIVI D'ÉVOLUTION DES SOLDES (XML)
        # ==================================================================
        h_soldes = max(4, h_mil // 2)
        h_notes = max(4, h_mil - h_soldes)
        y_notes = y_mil + h_soldes

        soldes_suivis = donnees["soldes_suivis"]
        if idx_solde >= len(soldes_suivis):
            idx_solde = max(0, len(soldes_suivis) - 1)
        win_sol = curses.newwin(h_soldes, w_droite, y_mil, x_droite)
        _dessiner_cadre(
            win_sol, f"4. SUIVI DE SOLDES ({len(soldes_suivis)}) [C/M/S]", bloc_actif == 2
        )
        w_lib_s = max(10, w_in_d - 31)
        ent_s = f"{'LIBELLÉ':<{w_lib_s}} {'SOLDE €':>10} {'VAR. €':>10} {'VAR. %':>8}"
        safe_addstr(win_sol, 1, 2, ent_s[:w_in_d], curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows_s = max(1, h_soldes - 3)
        if idx_solde < scrolls[2]:
            scrolls[2] = idx_solde
        elif idx_solde >= scrolls[2] + max_rows_s:
            scrolls[2] = idx_solde - max_rows_s + 1

        if not soldes_suivis:
            safe_addstr(
                win_sol, 2, 2, "Aucun compte suivi. [C] pour ajouter.", curses.A_DIM
            )
        else:
            for i, s in enumerate(soldes_suivis[scrolls[2] : scrolls[2] + max_rows_s]):
                idx_reel = scrolls[2] + i
                est_sel = bloc_actif == 2 and idx_reel == idx_solde
                var = s["variation"]
                pct_val = s["variation_pct"]
                pct_txt = f"{pct_val:+.1f}%" if pct_val is not None else "—"
                sol_txt = _fmt_mnt(s["solde_actuel"])
                var_txt = _fmt_mnt(var, True)
                ligne_base = f"{s['libelle'][:w_lib_s]:<{w_lib_s}} {sol_txt:>10} "
                ligne_var = f"{var_txt:>10} {pct_txt:>8}"
                if est_sel:
                    attr_base = curses.color_pair(2) | curses.A_BOLD
                    attr_var = attr_base
                else:
                    attr_base = curses.color_pair(1)
                    if var > ZERO_DECIMAL:
                        attr_var = curses.color_pair(6) | curses.A_BOLD
                    elif var < ZERO_DECIMAL:
                        attr_var = curses.color_pair(7) | curses.A_BOLD
                    else:
                        attr_var = curses.color_pair(1)
                safe_addstr(win_sol, 2 + i, 2, ligne_base[:w_in_d], attr_base)
                x_var = 2 + len(ligne_base)
                if x_var < w_droite - 2:
                    safe_addstr(win_sol, 2 + i, x_var, ligne_var[: max(0, w_droite - 2 - x_var)], attr_var)

        # ==================================================================
        # 5. MILIEU DROITE BAS : NOTES & COMMENTAIRES LIBRES (COULEURS)
        # ==================================================================
        notes = donnees["notes"]
        if idx_note >= len(notes):
            idx_note = max(0, len(notes) - 1)
        win_notes = curses.newwin(h_notes, w_droite, y_notes, x_droite)
        _dessiner_cadre(
            win_notes, f"5. NOTES & COMMENTAIRES ({len(notes)}) [N/M/ESP]", bloc_actif == 3
        )

        max_rows_n = max(1, h_notes - 2)
        if idx_note < scrolls[3]:
            scrolls[3] = idx_note
        elif idx_note >= scrolls[3] + max_rows_n:
            scrolls[3] = idx_note - max_rows_n + 1

        if not notes:
            safe_addstr(
                win_notes,
                1,
                2,
                "Aucune note. Appuyez sur [N] pour ajouter.",
                curses.A_DIM,
            )
        else:
            for i, note in enumerate(notes[scrolls[3] : scrolls[3] + max_rows_n]):
                idx_reel = scrolls[3] + i
                est_sel = bloc_actif == 3 and idx_reel == idx_note
                niv = str(note.get("niveau") or "NORMAL").upper()
                tag_n = "[!] " if niv == "CRITIQUE" else ("[~] " if niv == "ALERTE" else "")
                d_courte = (note.get("date_maj") or "")[:5]
                corps_n = f"{tag_n}{d_courte} : {note['contenu']}"
                if est_sel and niv in ("CRITIQUE", "ALERTE"):
                    attr_n = (
                        curses.color_pair(7) | curses.A_BOLD
                        if niv == "CRITIQUE"
                        else curses.color_pair(4) | curses.A_BOLD
                    )
                    safe_addstr(
                        win_notes, 1 + i, 2, "> ", curses.color_pair(2) | curses.A_BOLD
                    )
                    safe_addstr(
                        win_notes, 1 + i, 4, corps_n[: max(1, w_in_d - 2)], attr_n
                    )
                elif est_sel:
                    safe_addstr(
                        win_notes,
                        1 + i,
                        2,
                        f"> {corps_n}"[:w_in_d],
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    if niv == "CRITIQUE":
                        attr = curses.color_pair(7) | curses.A_BOLD
                    elif niv == "ALERTE":
                        attr = curses.color_pair(4) | curses.A_BOLD
                    else:
                        attr = curses.color_pair(1)
                    safe_addstr(win_notes, 1 + i, 2, f"  {corps_n}"[:w_in_d], attr)

        # ==================================================================
        # 6. BAS PLEINE LARGEUR : ALERTES & ANOMALIES COMPTABLES
        # ==================================================================
        anomalies_actives = donnees["anomalies"]
        anomalies_acq = donnees.get("anomalies_acquittees", [])
        anomalies = anomalies_acq if afficher_acquittees else anomalies_actives
        if afficher_acquittees:
            titre_ano = f"6. ALERTES ACQUITTÉES ({len(anomalies_acq)}) — [V] Réactiver  [H] Actives"
        else:
            suffixe_acq = (
                f" [{len(anomalies_acq)} acquittée(s) — H]"
                if anomalies_acq
                else " [V/H]"
            )
            titre_ano = f"6. ALERTES & ANOMALIES COMPTABLES ({len(anomalies_actives)}){suffixe_acq}"

        win_ano = curses.newwin(h_bas, w_tot, y_bas, x_gauche)
        _dessiner_cadre(win_ano, titre_ano, bloc_actif == 4)
        w_in_bas = w_tot - 4
        max_rows_a = max(1, h_bas - 2)
        if anomalies:
            idx_ano = max(0, min(idx_ano, len(anomalies) - 1))
            if idx_ano < scrolls[4]:
                scrolls[4] = idx_ano
            elif idx_ano >= scrolls[4] + max_rows_a:
                scrolls[4] = idx_ano - max_rows_a + 1
            scrolls[4] = max(0, min(scrolls[4], max(0, len(anomalies) - max_rows_a)))
        else:
            idx_ano = 0
            scrolls[4] = 0

        if not anomalies:
            msg_vide = (
                "Aucune alerte acquittée sur l'exercice (pressez [H] pour revenir aux alertes actives)."
                if afficher_acquittees
                else "✓ Aucune anomalie comptable détectée sur l'exercice."
            )
            safe_addstr(
                win_ano,
                1,
                2,
                msg_vide[:w_in_bas],
                curses.color_pair(6 if not afficher_acquittees else 3) | curses.A_BOLD,
            )
        else:
            for i, ano in enumerate(anomalies[scrolls[4] : scrolls[4] + max_rows_a]):
                idx_reel = scrolls[4] + i
                est_sel_a = bloc_actif == 4 and idx_reel == idx_ano
                if afficher_acquittees:
                    motif_txt = f" — Motif: {ano['motif_acquittement']}" if ano.get("motif_acquittement") else ""
                    ligne = f"[✓] {ano['titre']:<20} : {ano['detail']}{motif_txt}"
                    attr = curses.color_pair(6) if not est_sel_a else (curses.color_pair(2) | curses.A_BOLD)
                else:
                    sev = ano["severite"]
                    tag = "[!]" if sev == "ERREUR" else ("[~]" if sev == "ALERTE" else "[i]")
                    ligne = f"{tag} {ano['titre']:<20} : {ano['detail']}"
                    if est_sel_a:
                        attr = curses.color_pair(2) | curses.A_BOLD
                    elif sev == "ERREUR":
                        attr = curses.color_pair(7) | curses.A_BOLD
                    elif sev == "ALERTE":
                        attr = curses.color_pair(4) | curses.A_BOLD
                    else:
                        attr = curses.color_pair(3)
                if est_sel_a:
                    safe_addstr(
                        win_ano,
                        1 + i,
                        2,
                        f"{ligne:<{w_in_bas}}"[:w_in_bas],
                        attr,
                    )
                else:
                    safe_addstr(win_ano, 1 + i, 2, ligne[:w_in_bas], attr)

        # Messages et pied de page
        if msg_flash:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                msg_flash[: max(10, w - 4)],
                (curses.color_pair(5) if msg_err else curses.color_pair(4))
                | curses.A_BOLD,
            )
        if bloc_actif == 1:
            barre_aide = (
                " [TAB] Bloc  [↑/↓] Ligne  [P] Période  [C] Nouv. agrégat  [ENTRÉE/M] Éditer  [S] Suppr.  [N] Note  [R] Recharger  [?] Aide  [Q] Menu"
            )
        elif bloc_actif == 2:
            barre_aide = (
                " [TAB] Bloc  [↑/↓] Ligne  [C] Nouveau suivi  [ENTRÉE/M] Éditer  [S] Supprimer  [N] Note  [R] Recharger  [?] Aide  [Q] Menu"
            )
        elif bloc_actif == 3:
            barre_aide = (
                " [TAB] Bloc  [↑/↓] Note  [N] Nouvelle note  [ENTRÉE/M] Modif.  [ESPACE] Couleur  [S] Suppr.  [R] Recharger  [?] Aide  [Q] Menu"
            )
        elif bloc_actif == 4:
            act_v = "[V] Réactiver" if afficher_acquittees else "[V] Acquitter"
            act_h = "[H] Voir actives" if afficher_acquittees else "[H] Voir acquittées"
            barre_aide = (
                f" [TAB] Bloc  [↑/↓] Alerte  {act_v}  {act_h}  [R] Recharger  [?] Aide  [Q] Menu"
            )
        else:
            barre_aide = (
                " [TAB] Changer bloc  [↑/↓] Défiler  [P] Période  [C] Agrégat  [N] Note  [R] Recharger XML  [?] Aide  [Q] Menu"
            )
        safe_addstr(stdscr, h - 2, 2, barre_aide[: max(10, w - 4)], curses.A_DIM)

        stdscr.refresh()
        for win in (win_bnq, win_pire, win_bud, win_sol, win_notes, win_ano):
            win.touchwin()
            win.refresh()

        key = stdscr.getch()
        msg_flash = ""
        msg_err = False

        if key in (ord("q"), ord("Q"), 27):
            return
        elif key in (curses.KEY_F1, ord("?"), 265):
            afficher_guide_utilisateur(stdscr, draw_header_fn)
        elif key == 9:  # TAB
            bloc_actif = (bloc_actif + 1) % 5
        elif key in (ord("r"), ord("R")):
            donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
            msg_flash = "Tableau de bord et config/tableau_bord.xml rechargés."
        elif key in (ord("p"), ord("P")):
            ordre_h = ("MOIS", "TRIMESTRE", "ANNUEL")
            horizon_budget = ordre_h[(ordre_h.index(horizon_budget) + 1) % len(ordre_h)]
            donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
            msg_flash = f"Budgets restants : horizon {horizon_budget} (au {donnees['fin_budget']})."
        elif key == curses.KEY_UP:
            if bloc_actif == 1:
                if idx_budget > 0:
                    idx_budget -= 1
            elif bloc_actif == 2:
                if idx_solde > 0:
                    idx_solde -= 1
            elif bloc_actif == 3:
                if idx_note > 0:
                    idx_note -= 1
            elif bloc_actif == 4:
                if idx_ano > 0:
                    idx_ano -= 1
            elif scrolls[bloc_actif] > 0:
                scrolls[bloc_actif] -= 1
        elif key == curses.KEY_DOWN:
            if bloc_actif == 1:
                if idx_budget < len(budgets) - 1:
                    idx_budget += 1
            elif bloc_actif == 2:
                if idx_solde < len(soldes_suivis) - 1:
                    idx_solde += 1
            elif bloc_actif == 3:
                if idx_note < len(notes) - 1:
                    idx_note += 1
            elif bloc_actif == 4:
                if idx_ano < len(anomalies) - 1:
                    idx_ano += 1
            else:
                scrolls[bloc_actif] += 1
        elif key in (ord("h"), ord("H")):
            afficher_acquittees = not afficher_acquittees
            bloc_actif = 4
            idx_ano = 0
            scrolls[4] = 0
            msg_flash = (
                "Affichage des alertes acquittées ([V] pour réactiver, [H] retour actives)."
                if afficher_acquittees
                else "Retour aux alertes comptables actives."
            )
        elif key in (ord("v"), ord("V")) and bloc_actif == 4 and anomalies:
            ano_sel = anomalies[idx_ano]
            if afficher_acquittees:
                ok_r, msg_r = reactiver_alerte_controle(
                    id_acquittement=ano_sel.get("id_acquittement"),
                    controle_id=ano_sel.get("controle_id", ""),
                    empreinte=ano_sel.get("empreinte", ""),
                    annee=donnees["annee"],
                )
                msg_flash = msg_r
                msg_err = not ok_r
                if ok_r:
                    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
            else:
                if not ano_sel.get("acquittable", True):
                    msg_flash = "Erreur structurelle critique : impossible de l'acquitter, elle doit être corrigée."
                    msg_err = True
                else:
                    # Saisie rapide d'un motif optionnel dans la barre basse
                    safe_addstr(
                        stdscr,
                        h - 3,
                        2,
                        " " * max(10, w - 4),
                        curses.color_pair(1),
                    )
                    lbl_m = "Motif d'acquittement (Entrée = Vérifié OK, Échap = Annuler) : "
                    safe_addstr(
                        stdscr,
                        h - 3,
                        2,
                        lbl_m[: max(10, w - 4)],
                        curses.color_pair(3) | curses.A_BOLD,
                    )
                    stdscr.refresh()
                    s_motif = saisir_texte_utf8(
                        stdscr,
                        h - 3,
                        min(w - 10, 2 + len(lbl_m)),
                        max(10, min(50, w - len(lbl_m) - 4)),
                        valeur_init="Vérifié OK",
                        retourner_none_si_echap=True,
                    )
                    curses.curs_set(0)
                    if s_motif is not None:
                        ok_a, msg_a = acquitter_alerte_controle(
                            ano_sel,
                            motif=s_motif.strip() or "Vérifié OK",
                            annee=donnees["annee"],
                        )
                        msg_flash = msg_a
                        msg_err = not ok_a
                        if ok_a:
                            donnees = calculer_tableau_bord_complet(
                                horizon_budget=horizon_budget
                            )
        elif key in (ord("c"), ord("C"), ord("a"), ord("A")):
            mode_cible = "SOLDE" if bloc_actif == 2 else "BUDGET"
            ok, msg = _formulaire_agregat_budget(
                stdscr, draw_header_fn, poste_existant=None, mode=mode_cible
            )
            msg_flash = msg
            msg_err = not ok
            if ok:
                donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
                if mode_cible == "SOLDE":
                    bloc_actif = 2
                    idx_solde = max(0, len(donnees["soldes_suivis"]) - 1)
                else:
                    bloc_actif = 1
                    idx_budget = max(0, len(donnees["budgets"]) - 1)
        elif key in (ord("m"), ord("M"), ord("e"), ord("E"), 10, 13, curses.KEY_ENTER) and bloc_actif == 1 and budgets:
            poste_sel = budgets[idx_budget]
            ok, msg = _formulaire_agregat_budget(
                stdscr, draw_header_fn, poste_existant=poste_sel, mode="BUDGET"
            )
            msg_flash = msg
            msg_err = not ok
            if ok:
                donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
        elif key in (ord("s"), ord("S")) and bloc_actif == 1 and budgets:
            poste_sel = budgets[idx_budget]
            if confirmer_action_popup(
                stdscr, f"Supprimer l'agrégat '{poste_sel['libelle']}' du fichier XML ?"
            ):
                ok, msg = supprimer_poste_budget_xml(int(poste_sel["index_xml"]))
                msg_flash = msg
                msg_err = not ok
                if ok:
                    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
        elif key in (ord("m"), ord("M"), ord("e"), ord("E"), 10, 13, curses.KEY_ENTER) and bloc_actif == 2 and soldes_suivis:
            sol_sel = soldes_suivis[idx_solde]
            ok, msg = _formulaire_agregat_budget(
                stdscr, draw_header_fn, poste_existant=sol_sel, mode="SOLDE"
            )
            msg_flash = msg
            msg_err = not ok
            if ok:
                donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
        elif key in (ord("s"), ord("S")) and bloc_actif == 2 and soldes_suivis:
            sol_sel = soldes_suivis[idx_solde]
            if confirmer_action_popup(
                stdscr, f"Supprimer le suivi '{sol_sel['libelle']}' du fichier XML ?"
            ):
                ok, msg = supprimer_solde_suivi_xml(int(sol_sel["index_xml"]))
                msg_flash = msg
                msg_err = not ok
                if ok:
                    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
        elif key in (ord("n"), ord("N")):
            res_n = _popup_saisie_note(stdscr, "NOUVELLE NOTE")
            if res_n is not None:
                texte_n, niv_n = res_n
                ok, msg, _ = ajouter_note_tableau_bord(texte_n, niveau=niv_n)
                msg_flash = msg
                msg_err = not ok
                if ok:
                    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
                    bloc_actif = 3
                    idx_note = 0
        elif key == ord(" ") and bloc_actif == 3 and notes:
            note_sel = notes[idx_note]
            ok, msg, _ = basculer_niveau_note_tableau_bord(int(note_sel["id_note"]))
            msg_flash = msg
            msg_err = not ok
            if ok:
                donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
        elif key in (ord("m"), ord("M"), 10, 13, curses.KEY_ENTER) and bloc_actif == 3 and notes:
            note_sel = notes[idx_note]
            res_n = _popup_saisie_note(
                stdscr,
                "MODIFIER LA NOTE",
                valeur_init=note_sel["contenu"],
                niveau_init=str(note_sel.get("niveau") or "NORMAL"),
            )
            if res_n is not None:
                texte_n, niv_n = res_n
                ok, msg = modifier_note_tableau_bord(
                    int(note_sel["id_note"]), texte_n, niveau=niv_n
                )
                msg_flash = msg
                msg_err = not ok
                if ok:
                    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
        elif key in (ord("s"), ord("S")) and bloc_actif == 3 and notes:
            note_sel = notes[idx_note]
            if confirmer_action_popup(stdscr, "Supprimer cette note du tableau de bord ?"):
                ok, msg = supprimer_note_tableau_bord(int(note_sel["id_note"]))
                msg_flash = msg
                msg_err = not ok
                if ok:
                    donnees = calculer_tableau_bord_complet(horizon_budget=horizon_budget)
