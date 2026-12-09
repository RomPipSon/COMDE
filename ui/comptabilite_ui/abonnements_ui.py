"""Écran Curses scindé (code ABO) de gestion des écritures récurrentes / abonnements mensuels."""

import curses
import os
from datetime import date, datetime

import core.session as session
from core.bdd import exercice_est_cloture
from modules.comptabilite.abonnements_data import (
    analyser_xml_echeancier,
    arreter_abonnement,
    comptabiliser_echeance,
    comptabiliser_echeances_echues,
    creer_abonnement,
    enregistrer_commentaire_abonnement,
    importer_echeancier_xml,
    lister_abonnements,
    lister_echeances_abonnement,
    modifier_abonnement,
    modifier_echeance,
    modifier_lignes_abonnement,
    obtenir_lignes_abonnement,
    obtenir_lignes_echeance,
    supprimer_abonnement,
    synchroniser_echeances_exercice,
    valider_lignes_ecriture,
)
from utils.explorateur import selectionner_fichier
from modules.comptabilite.journal_data import (
    MOYENS_PAIEMENT_BANQUE,
    chercher_libelle_compte,
)
from modules.comptabilite.paie_data import (
    analyser_pdf_bulletin_paie,
    appliquer_import_paie,
    charger_config_mapping_paie,
    construire_bulletin_manuel,
    creer_comptes_paie_a_la_volee,
    extraire_valeurs_masque_depuis_lignes,
    lister_abonnements_paie,
    suggerer_libelle_abonnement_paie,
    ventiler_bulletin_paie,
)
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import (
    afficher_message_bas,
    confirmer_action_popup,
    safe_addstr,
    saisir_cellule_grille,
    saisir_date_intelligente,
    saisir_texte_utf8,
    selectionner_compte_depuis_plan,
)
from ui.comptabilite_ui.journal_ecritures import (
    appliquer_saisie_montant_et_avancer,
    calculer_equilibre_grille,
    calculer_suggestion_montant,
    determiner_colonne_apres_compte,
    supprimer_ligne_grille,
)


def _editeur_mode_journal(
    stdscr,
    draw_header_fn,
    titre_ecran: str,
    ex_actif: int,
    lignes_initiales: list[dict] | None = None,
    date_initiale: str = "",
    libelle_initial: str = "",
    editer_entete: bool = True,
    autoriser_zero: bool = False,
) -> dict | None:
    """Éditeur plein écran en mode 'Journal' (multi-lignes Débit/Crédit) pour abonnements/échéances."""
    lignes_grille: list[list] = []
    for l in lignes_initiales or []:
        cpt = str(l.get("id_compte") or "").strip()
        deb = float(l.get("debit") or 0.0)
        cred = float(l.get("credit") or 0.0)
        lib_c = chercher_libelle_compte(cpt, annee=ex_actif) if cpt else ""
        lignes_grille.append([cpt, deb, cred, lib_c or "", None])

    if not lignes_grille:
        lignes_grille.append(["", 0.0, 0.0, "", None])

    date_val = (date_initiale or "").strip()
    lib_val = (libelle_initial or "").strip()

    zone_focus = 0 if editer_entete else 1  # 0 = En-tête (Date/Libellé), 1 = Grille
    champ_entete = 0  # 0 = Date, 1 = Libellé
    focus_ligne = 0
    focus_col = 0  # 0 = Compte, 1 = Débit, 2 = Crédit
    scroll_lignes = 0
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "ABO", titre_ecran)

        # --- EN-TÊTE (Date & Libellé) ---
        y_entete = 4
        h_entete = 4
        win_ent = stdscr.subwin(h_entete, max(20, w - 4), y_entete, 2)
        win_ent.box()
        titre_ent = (
            " EN-TÊTE DE L'ÉCHÉANCE "
            if editer_entete
            else " MODÈLE COMPTABLE DE L'ABONNEMENT "
        )
        attr_t_ent = (
            curses.color_pair(2) | curses.A_BOLD
            if zone_focus == 0
            else curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(win_ent, 0, 2, titre_ent, attr_t_ent)

        if editer_entete:
            attr_d = (
                curses.color_pair(2) | curses.A_BOLD
                if (zone_focus == 0 and champ_entete == 0)
                else curses.color_pair(4)
            )
            attr_l = (
                curses.color_pair(2) | curses.A_BOLD
                if (zone_focus == 0 and champ_entete == 1)
                else curses.color_pair(4)
            )
            safe_addstr(win_ent, 1, 3, "Date échéance : ", curses.color_pair(3))
            safe_addstr(win_ent, 1, 19, f"{date_val:<12}", attr_d)
            safe_addstr(win_ent, 1, 35, "Libellé : ", curses.color_pair(3))
            max_lib = max(10, w - 52)
            safe_addstr(win_ent, 1, 45, f"{lib_val:<{max_lib}}"[:max_lib], attr_l)
            safe_addstr(
                win_ent,
                2,
                3,
                "Navigation : [←/→] Date/Libellé  [↓] Descendre dans la grille  [ENTRÉE] Éditer",
                curses.A_DIM,
            )
        else:
            safe_addstr(
                win_ent,
                1,
                3,
                f"Abonnement : {lib_val[: max(10, w - 30)]}   |   Exercice : {ex_actif}",
                curses.color_pair(3) | curses.A_BOLD,
            )
            safe_addstr(
                win_ent,
                2,
                3,
                "Saisissez toutes les lignes de l'écriture type (ex. Capital + Intérêts + Assurance / Banque).",
                curses.A_DIM,
            )

        # --- GRILLE MULTI-LIGNES ---
        y_grille = y_entete + h_entete
        h_grille = max(8, h - y_grille - 3)
        w_grille = max(40, w - 4)
        win_gr = stdscr.subwin(h_grille, w_grille, y_grille, 2)
        win_gr.box()

        attr_t_gr = (
            curses.color_pair(2) | curses.A_BOLD
            if zone_focus == 1
            else curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(
            win_gr,
            0,
            2,
            f" LIGNES D'ÉCRITURE MODE JOURNAL ({len(lignes_grille)} ligne(s)) ",
            attr_t_gr,
        )

        # Colonnes dynamiques
        col_cpt_x = 3
        col_lib_x = 12
        col_deb_x = max(36, w_grille - 30)
        col_cred_x = max(50, w_grille - 15)
        w_lib = max(10, col_deb_x - col_lib_x - 2)

        safe_addstr(win_gr, 1, col_cpt_x, f"{'COMPTE':<7}", curses.color_pair(3) | curses.A_UNDERLINE)
        safe_addstr(
            win_gr,
            1,
            col_lib_x,
            f"{'LIBELLÉ DU COMPTE':<{w_lib}}"[:w_lib],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )
        safe_addstr(win_gr, 1, col_deb_x, f"{'DÉBIT':>12}", curses.color_pair(3) | curses.A_UNDERLINE)
        safe_addstr(win_gr, 1, col_cred_x, f"{'CRÉDIT':>12}", curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h_grille - 5)
        if focus_ligne < scroll_lignes:
            scroll_lignes = focus_ligne
        elif focus_ligne >= scroll_lignes + max_rows:
            scroll_lignes = focus_ligne - max_rows + 1

        for idx_aff, l in enumerate(lignes_grille[scroll_lignes : scroll_lignes + max_rows]):
            idx_reel = scroll_lignes + idx_aff
            y_row = 2 + idx_aff
            est_ligne_active = zone_focus == 1 and idx_reel == focus_ligne

            cpt_txt = f"{(l[0] or ''):<7}"
            lib_txt = f"{(l[3] or ''):<{w_lib}}"[:w_lib]
            deb_txt = f"{float(l[1]):>12.2f}" if float(l[1] or 0.0) > 0 else f"{'':>12}"
            cred_txt = f"{float(l[2]):>12.2f}" if float(l[2] or 0.0) > 0 else f"{'':>12}"

            attr_base = curses.color_pair(4) if est_ligne_active else curses.color_pair(1)
            attr_c0 = curses.color_pair(2) | curses.A_BOLD if (est_ligne_active and focus_col == 0) else attr_base
            attr_c1 = curses.color_pair(2) | curses.A_BOLD if (est_ligne_active and focus_col == 1) else attr_base
            attr_c2 = curses.color_pair(2) | curses.A_BOLD if (est_ligne_active and focus_col == 2) else attr_base

            safe_addstr(win_gr, y_row, col_cpt_x, cpt_txt, attr_c0)
            safe_addstr(win_gr, y_row, col_lib_x, lib_txt, attr_base)
            safe_addstr(win_gr, y_row, col_deb_x, deb_txt, attr_c1)
            safe_addstr(win_gr, y_row, col_cred_x, cred_txt, attr_c2)

        # --- BANDEAU D'ÉQUILIBRE COLORÉ ---
        tot_deb, tot_cred, solde, est_eq = calculer_equilibre_grille(lignes_grille)
        y_tot = h_grille - 2
        safe_addstr(win_gr, y_tot - 1, 2, "─" * max(1, w_grille - 4), curses.A_DIM)
        safe_addstr(
            win_gr,
            y_tot,
            col_cpt_x,
            "TOTAUX :",
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(win_gr, y_tot, col_deb_x, f"{tot_deb:>12.2f}", curses.color_pair(4) | curses.A_BOLD)
        safe_addstr(win_gr, y_tot, col_cred_x, f"{tot_cred:>12.2f}", curses.color_pair(4) | curses.A_BOLD)

        if est_eq and (tot_deb > 0 or autoriser_zero):
            stat_eq = " ÉQUILIBRÉ " if tot_deb > 0 else " NEUTRALISÉ (0.00 EUR) "
            attr_eq = curses.color_pair(2) | curses.A_BOLD
        else:
            stat_eq = f" ÉCART : {abs(solde):.2f} EUR "
            attr_eq = curses.color_pair(5) | curses.A_BOLD
        safe_addstr(win_gr, y_tot, col_lib_x, stat_eq, attr_eq)

        aide = (
            " [↑/↓/←/→] Naviguer  [ENTRÉE] Éditer  [A] +Ligne  "
            "[S/Suppr] Suppr ligne  [V] Valider  [Q/ÉCHAP] Annuler"
        )
        safe_addstr(stdscr, h - 2, 2, aide[: max(1, w - 3)], curses.A_DIM)
        if msg_err:
            safe_addstr(stdscr, h - 1, 2, msg_err[: max(1, w - 3)], curses.color_pair(5) | curses.A_BOLD)

        win_ent.refresh()
        win_gr.refresh()
        stdscr.refresh()

        key = stdscr.getch()
        msg_err = ""

        if key in (ord("q"), ord("Q"), 27):
            return None

        elif key in (ord("v"), ord("V")):
            if editer_entete:
                try:
                    dt_check = datetime.strptime(date_val.strip(), "%d/%m/%Y").date()
                    if dt_check.year != ex_actif:
                        msg_err = f"La date doit appartenir à l'exercice {ex_actif}."
                        continue
                except ValueError:
                    msg_err = "Date invalide. Format JJ/MM/AAAA requis."
                    continue
                if not lib_val.strip():
                    msg_err = "Le libellé est obligatoire."
                    continue

            ok_l, err_l, lignes_propres, _ = valider_lignes_ecriture(
                lignes_grille, ex_actif, autoriser_zero=autoriser_zero
            )
            if not ok_l:
                msg_err = err_l
                continue
            return {
                "date_echeance": date_val.strip(),
                "libelle": lib_val.strip(),
                "lignes": lignes_propres,
            }

        elif key in (ord("a"), ord("A")):
            lignes_grille.append(["", 0.0, 0.0, "", None])
            zone_focus = 1
            focus_ligne = len(lignes_grille) - 1
            focus_col = 0

        elif zone_focus == 1 and key in (ord("s"), ord("S"), curses.KEY_DC):
            focus_ligne, focus_col, _ = supprimer_ligne_grille(lignes_grille, focus_ligne)

        elif key == curses.KEY_UP:
            if zone_focus == 1:
                if focus_ligne > 0:
                    focus_ligne -= 1
                elif editer_entete:
                    zone_focus = 0
        elif key == curses.KEY_DOWN:
            if zone_focus == 0:
                zone_focus = 1
            elif focus_ligne < len(lignes_grille) - 1:
                focus_ligne += 1
        elif key == curses.KEY_LEFT:
            if zone_focus == 0:
                champ_entete = 1 - champ_entete
            else:
                focus_col = (focus_col - 1) % 3
        elif key in (curses.KEY_RIGHT, 9):
            if zone_focus == 0:
                if key == 9 and champ_entete == 1:
                    zone_focus = 1
                    focus_col = 0
                else:
                    champ_entete = 1 - champ_entete
            else:
                focus_col = (focus_col + 1) % 3

        elif key == 10:
            if zone_focus == 0 and editer_entete:
                if champ_entete == 0:
                    d = saisir_date_intelligente(win_ent, 1, 19, valeur_initiale=date_val)
                    if d:
                        date_val = d
                        champ_entete = 1
                else:
                    max_lib = max(10, w - 52)
                    s = saisir_cellule_grille(win_ent, 1, 45, max_lib, valeur_initiale=lib_val)
                    if s is not None:
                        lib_val = s
                        zone_focus = 1
            elif zone_focus == 1:
                y_edit = 2 + (focus_ligne - scroll_lignes)
                if focus_col == 0:
                    s = saisir_cellule_grille(
                        win_gr,
                        y_edit,
                        col_cpt_x,
                        5,
                        filtre_chars="0123456789",
                        valeur_initiale=lignes_grille[focus_ligne][0],
                    )
                    if s is not None:
                        cpt_choisi = s
                        if len(s) < 5:
                            sel = selectionner_compte_depuis_plan(stdscr, draw_header_fn, s)
                            if sel:
                                cpt_choisi = sel
                            else:
                                continue
                        lib_c = chercher_libelle_compte(cpt_choisi, annee=ex_actif)
                        if not lib_c:
                            msg_err = f"Compte '{cpt_choisi}' introuvable ou non imputable sur {ex_actif}."
                            continue
                        lignes_grille[focus_ligne][0] = cpt_choisi
                        lignes_grille[focus_ligne][3] = lib_c
                        focus_col = determiner_colonne_apres_compte(lignes_grille, focus_ligne)
                else:
                    if not lignes_grille[focus_ligne][0]:
                        msg_err = "Sélectionnez d'abord un compte (colonne COMPTE)."
                        focus_col = 0
                        continue
                    x_edit = col_deb_x if focus_col == 1 else col_cred_x
                    sugg = calculer_suggestion_montant(lignes_grille, focus_ligne, focus_col)
                    s = saisir_cellule_grille(
                        win_gr,
                        y_edit,
                        x_edit,
                        12,
                        filtre_chars="0123456789.,",
                        valeur_initiale=sugg,
                    )
                    if s is not None:
                        txt_m = s.replace(",", ".").strip()
                        try:
                            mnt = float(txt_m) if txt_m else 0.0
                        except ValueError:
                            msg_err = "Montant invalide."
                            continue
                        if mnt < 0:
                            msg_err = "Le montant ne peut pas être négatif."
                            continue
                        focus_ligne, focus_col, _ = appliquer_saisie_montant_et_avancer(
                            lignes_grille, focus_ligne, focus_col, mnt
                        )


def _formulaire_abonnement(
    stdscr, draw_header_fn, ex_actif: int, abo_existant: dict | None = None
) -> dict | None:
    """Formulaire modal de création ou modification d'un abonnement mensuel (avec bascule [J] Mode Journal)."""
    est_modif = abo_existant is not None
    lignes_multi: list[dict] | None = None
    if est_modif and abo_existant.get("est_multi"):
        lignes_multi = obtenir_lignes_abonnement(abo_existant["id_abonnement"])

    valeurs = {
        "libelle": abo_existant["libelle"] if est_modif else "",
        "date_debut": abo_existant["date_debut"] if est_modif else f"01/01/{ex_actif}",
        "date_fin": (abo_existant["date_fin"] or "") if est_modif else "",
        "jour_prelevement": str(abo_existant["jour_prelevement"]) if est_modif else "5",
        "montant": f"{float(abo_existant['montant']):.2f}" if est_modif else "",
        "compte_debit": abo_existant["compte_debit"] if est_modif else "",
        "compte_credit": abo_existant["compte_credit"] if est_modif else "",
        "moyen_paiement": (
            abo_existant.get("moyen_paiement") or "Prélèvement"
            if est_modif
            else "Prélèvement"
        ),
        "id_partenaire": abo_existant.get("id_partenaire") if est_modif else None,
        "nom_partenaire": (abo_existant.get("nom_partenaire") or "") if est_modif else "",
        "lignes": lignes_multi,
    }

    champs = [
        ("libelle", "Libellé de l'abonnement"),
        ("date_debut", "Date début (JJ/MM/AAAA)"),
        ("date_fin", "Date fin (vide = illimité)"),
        ("jour_prelevement", "Jour prélèvement (1-31)"),
        ("montant", "Montant mensuel (EUR)"),
        ("compte_debit", "Compte à débiter (5 ch.)"),
        ("compte_credit", "Compte à créditer (5 ch.)"),
        ("moyen_paiement", "Moyen de paiement"),
        ("nom_partenaire", "Tiers par défaut (opt.)"),
    ]
    idx_champ = 0

    while True:
        h, w = stdscr.getmaxyx()
        h_pop = min(20, max(16, h - 4))
        w_pop = min(78, max(62, w - 4))
        win = curses.newwin(h_pop, w_pop, max(2, (h - h_pop) // 2), max(2, (w - w_pop) // 2))
        win.box()

        titre = (
            " MODIFIER L'ABONNEMENT MENSUEL "
            if est_modif
            else " NOUVEL ABONNEMENT MENSUEL "
        )
        safe_addstr(win, 0, 2, titre, curses.color_pair(4) | curses.A_BOLD)

        est_mode_multi = bool(valeurs["lignes"] and len(valeurs["lignes"]) > 2)
        for i, (cle, label) in enumerate(champs):
            y = 2 + i
            est_actif = i == idx_champ
            attr_lbl = curses.color_pair(3) | curses.A_BOLD if est_actif else curses.color_pair(1)
            attr_val = curses.color_pair(2) | curses.A_BOLD if est_actif else curses.color_pair(4)
            safe_addstr(win, y, 3, f"{label:<28} : ", attr_lbl)
            if est_mode_multi and cle in ("compte_debit", "compte_credit"):
                debs = [l["id_compte"] for l in valeurs["lignes"] if l["debit"] > 0]
                creds = [l["id_compte"] for l in valeurs["lignes"] if l["credit"] > 0]
                if cle == "compte_debit":
                    val_aff = f"MULTI ({len(debs)} comptes) [J]" if len(debs) > 1 else debs[0]
                else:
                    val_aff = f"MULTI ({len(creds)} comptes) [J]" if len(creds) > 1 else creds[0]
            elif est_mode_multi and cle == "montant":
                val_aff = f"{valeurs['montant']} (mode Journal {len(valeurs['lignes'])} lig.)"
            else:
                val_aff = valeurs[cle] if valeurs[cle] else "(vide)"
            safe_addstr(win, y, 34, f"{val_aff:<38}"[: w_pop - 36], attr_val)

        safe_addstr(
            win,
            h_pop - 3,
            3,
            "Astuce : [J] saisit une écriture multi-lignes (emprunt, TVA...) en plein écran.",
            curses.A_DIM,
        )
        safe_addstr(
            win,
            h_pop - 2,
            3,
            "[↑/↓] Champ  [ENTRÉE] Éditer  [J] Mode Journal  [V] Valider  [Q/ÉCHAP] Annuler",
            curses.color_pair(3),
        )

        win.touchwin()
        win.refresh()
        key = stdscr.getch()

        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP:
            idx_champ = (idx_champ - 1) % len(champs)
        elif key in (curses.KEY_DOWN, 9):
            idx_champ = (idx_champ + 1) % len(champs)
        elif key in (ord("v"), ord("V")):
            return valeurs
        elif key in (ord("j"), ord("J")):
            lignes_init = valeurs["lignes"]
            if not lignes_init:
                lignes_init = []
                try:
                    m_init = float(valeurs["montant"] or 0.0)
                except ValueError:
                    m_init = 0.0
                if valeurs["compte_debit"]:
                    lignes_init.append(
                        {"id_compte": valeurs["compte_debit"], "debit": m_init, "credit": 0.0}
                    )
                if valeurs["compte_credit"]:
                    lignes_init.append(
                        {"id_compte": valeurs["compte_credit"], "debit": 0.0, "credit": m_init}
                    )
            res_j = _editeur_mode_journal(
                stdscr,
                draw_header_fn,
                f"TRAME MODE JOURNAL : {valeurs['libelle'] or 'NOUVEL ABONNEMENT'}",
                ex_actif,
                lignes_initiales=lignes_init,
                libelle_initial=valeurs["libelle"] or "(Nouvel abonnement)",
                editer_entete=False,
                autoriser_zero=False,
            )
            if res_j is not None:
                ok_l, _, l_propres, resume = valider_lignes_ecriture(
                    res_j["lignes"], ex_actif, autoriser_zero=False
                )
                if ok_l:
                    valeurs["lignes"] = l_propres
                    valeurs["montant"] = f"{resume['montant']:.2f}"
                    valeurs["compte_debit"] = resume["compte_debit"]
                    valeurs["compte_credit"] = resume["compte_credit"]
        elif key == 10:
            cle, _ = champs[idx_champ]
            y_edit = 2 + idx_champ
            if cle in ("date_debut", "date_fin"):
                if cle == "date_fin":
                    s = saisir_cellule_grille(
                        win,
                        y_edit,
                        34,
                        10,
                        filtre_chars="0123456789/",
                        valeur_initiale=valeurs[cle],
                    )
                    if s is not None:
                        valeurs[cle] = s
                else:
                    d = saisir_date_intelligente(
                        win, y_edit, 34, valeur_initiale=valeurs[cle]
                    )
                    if d:
                        valeurs[cle] = d
            elif cle == "jour_prelevement":
                s = saisir_cellule_grille(
                    win,
                    y_edit,
                    34,
                    2,
                    filtre_chars="0123456789",
                    valeur_initiale=valeurs[cle],
                )
                if s is not None and s:
                    valeurs[cle] = s
            elif cle == "montant":
                s = saisir_cellule_grille(
                    win,
                    y_edit,
                    34,
                    12,
                    filtre_chars="0123456789.,",
                    valeur_initiale=valeurs[cle],
                )
                if s is not None:
                    valeurs[cle] = s.replace(",", ".")
                    valeurs["lignes"] = None
            elif cle in ("compte_debit", "compte_credit"):
                s = saisir_cellule_grille(
                    win,
                    y_edit,
                    34,
                    5,
                    filtre_chars="0123456789",
                    valeur_initiale=valeurs[cle],
                )
                if s is not None:
                    if len(s) < 5:
                        sel = selectionner_compte_depuis_plan(
                            stdscr, draw_header_fn, s
                        )
                        if sel:
                            valeurs[cle] = sel
                            valeurs["lignes"] = None
                    else:
                        valeurs[cle] = s
                        valeurs["lignes"] = None
            elif cle == "moyen_paiement":
                choix = [m for m in MOYENS_PAIEMENT_BANQUE if m != "Non renseigné"]
                try:
                    pos = choix.index(valeurs[cle])
                except ValueError:
                    pos = 0
                valeurs[cle] = choix[(pos + 1) % len(choix)]
            elif cle == "nom_partenaire":
                from ui.comptabilite_ui.journal_popups import (
                    demander_tiers_mouvement_popup,
                )

                cpt_sugg = (
                    valeurs["compte_debit"]
                    if str(valeurs["compte_debit"]).startswith(("4", "6", "7"))
                    else (
                        valeurs["compte_credit"]
                        if str(valeurs["compte_credit"]).startswith(("4", "6", "7"))
                        else None
                    )
                )
                res_t = demander_tiers_mouvement_popup(
                    stdscr,
                    cpt=cpt_sugg,
                    tiers_initial_id=valeurs["id_partenaire"],
                    titre_popup=" TIERS PAR DÉFAUT DE L'ABONNEMENT ",
                    autoriser_aucun=True,
                )
                if res_t is not None:
                    valeurs["id_partenaire"] = res_t["id_partenaire"]
                    valeurs["nom_partenaire"] = res_t["nom"] or ""
            else:
                s = saisir_cellule_grille(
                    win, y_edit, 34, min(34, w_pop - 36), valeur_initiale=valeurs[cle]
                )
                if s is not None:
                    valeurs[cle] = s

            if idx_champ < len(champs) - 1 and cle not in ("moyen_paiement", "nom_partenaire"):
                idx_champ += 1


def _formulaire_edition_echeance(
    stdscr, draw_header_fn, ech: dict
) -> dict | None:
    """Formulaire modal rapide de modification d'une échéance (avec bascule [J] Mode Journal)."""
    valeurs = {
        "date_echeance": ech["date_echeance"],
        "libelle": ech["libelle"],
        "montant": f"{float(ech['montant']):.2f}",
        "compte_debit": ech["compte_debit"],
        "compte_credit": ech["compte_credit"],
        "bascule_journal": False,
    }
    champs = [
        ("date_echeance", "Date échéance (JJ/MM/AAAA)"),
        ("libelle", "Libellé de l'écriture"),
        ("montant", "Montant (0.00 = neutralisé)"),
        ("compte_debit", "Compte à débiter (5 ch.)"),
        ("compte_credit", "Compte à créditer (5 ch.)"),
    ]
    idx_champ = 2  # Focus initial directement sur le montant (cas d'usage le plus fréquent)

    while True:
        h, w = stdscr.getmaxyx()
        h_pop = 14
        w_pop = min(76, max(62, w - 4))
        win = curses.newwin(h_pop, w_pop, max(2, (h - h_pop) // 2), max(2, (w - w_pop) // 2))
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" CORRIGER L'ÉCHÉANCE ({ech['mois']:02d}/{ech['annee']}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        for i, (cle, label) in enumerate(champs):
            y = 2 + i
            est_actif = i == idx_champ
            attr_lbl = curses.color_pair(3) | curses.A_BOLD if est_actif else curses.color_pair(1)
            attr_val = curses.color_pair(2) | curses.A_BOLD if est_actif else curses.color_pair(4)
            safe_addstr(win, y, 3, f"{label:<28} : ", attr_lbl)
            safe_addstr(win, y, 34, f"{valeurs[cle]:<36}"[: w_pop - 36], attr_val)

        safe_addstr(
            win,
            h_pop - 3,
            3,
            "Plusieurs débits/crédits (emprunt, TVA...) ? Appuyez sur [J] Mode Journal.",
            curses.A_DIM,
        )
        safe_addstr(
            win,
            h_pop - 2,
            3,
            "[↑/↓] Champ  [ENTRÉE] Éditer  [J] Mode Journal  [V] Valider  [Q/ÉCHAP] Annuler",
            curses.color_pair(3),
        )
        win.touchwin()
        win.refresh()
        key = stdscr.getch()

        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP:
            idx_champ = (idx_champ - 1) % len(champs)
        elif key in (curses.KEY_DOWN, 9):
            idx_champ = (idx_champ + 1) % len(champs)
        elif key in (ord("j"), ord("J")):
            valeurs["bascule_journal"] = True
            return valeurs
        elif key in (ord("v"), ord("V")):
            return valeurs
        elif key == 10:
            cle, _ = champs[idx_champ]
            y_edit = 2 + idx_champ
            if cle == "date_echeance":
                d = saisir_date_intelligente(
                    win, y_edit, 34, valeur_initiale=valeurs[cle]
                )
                if d:
                    valeurs[cle] = d
            elif cle == "montant":
                s = saisir_cellule_grille(
                    win,
                    y_edit,
                    34,
                    12,
                    filtre_chars="0123456789.,",
                    valeur_initiale=valeurs[cle],
                )
                if s is not None:
                    valeurs[cle] = s.replace(",", ".") if s else "0.00"
            elif cle in ("compte_debit", "compte_credit"):
                s = saisir_cellule_grille(
                    win,
                    y_edit,
                    34,
                    5,
                    filtre_chars="0123456789",
                    valeur_initiale=valeurs[cle],
                )
                if s is not None:
                    if len(s) < 5:
                        sel = selectionner_compte_depuis_plan(
                            stdscr, draw_header_fn, s
                        )
                        if sel:
                            valeurs[cle] = sel
                    else:
                        valeurs[cle] = s
            else:
                s = saisir_cellule_grille(
                    win, y_edit, 34, min(36, w_pop - 36), valeur_initiale=valeurs[cle]
                )
                if s is not None:
                    valeurs[cle] = s


def _popup_previsualisation_import_xml(stdscr, resume: dict, abo_sel: dict | None):
    """Affiche le récapitulatif d'un import XML d'échéancier avant confirmation.

    Retourne :
        - None si annulé,
        - (True, None) pour créer un nouvel abonnement,
        - (True, id_abonnement) pour mettre à jour l'abonnement sélectionné.
    """
    h, w = stdscr.getmaxyx()
    totaux_cpts = resume.get("totaux_comptes", [])
    max_cpts_aff = min(len(totaux_cpts), max(3, h - 18))
    h_pop = min(h - 2, 16 + max_cpts_aff)
    w_pop = min(w - 4, 88)
    y0 = max(1, (h - h_pop) // 2)
    x0 = max(2, (w - w_pop) // 2)

    mode_maj = False  # False = Créer nouveau, True = Mettre à jour abo_sel
    win = curses.newwin(h_pop, w_pop, y0, x0)
    win.keypad(True)

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " PRÉVISUALISATION — IMPORT XML D'ÉCHÉANCIER PLURIANNUEL ",
            curses.color_pair(3) | curses.A_BOLD,
        )

        y = 2
        nom_fic = os.path.basename(resume["chemin_xml"])
        part_txt = resume.get("partenaire") or "(Aucun)"
        safe_addstr(
            win,
            y,
            2,
            f"Fichier      : {nom_fic[: w_pop - 19]}",
            curses.color_pair(1),
        )
        y += 1
        safe_addstr(
            win,
            y,
            2,
            f"Libellé      : {resume['libelle'][: w_pop - 19]}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        y += 1
        safe_addstr(
            win,
            y,
            2,
            f"Période XML  : {resume['date_debut']} -> {resume['date_fin']}  "
            f"| Paiement : {resume['moyen_paiement']}  | Tiers : {part_txt}"[: w_pop - 4],
            curses.color_pair(1),
        )
        y += 1
        safe_addstr(
            win,
            y,
            2,
            f"Retenues     : {resume['nb_retenues']} échéance(s) "
            f"({resume['date_premiere_retenue']} -> {resume['date_derniere_retenue']}, "
            f"{resume['nb_exercices_couverts']} ex.)"[: w_pop - 4],
            curses.color_pair(6) | curses.A_BOLD,
        )
        y += 1
        if resume["nb_ignorees"] > 0:
            safe_addstr(
                win,
                y,
                2,
                f"Ignorées     : {resume['nb_ignorees']} échéance(s) antérieure(s) au 1er exercice "
                f"non clôturé ({resume['premier_exercice_ouvert']})"[: w_pop - 4],
                curses.color_pair(4),
            )
        else:
            safe_addstr(
                win,
                y,
                2,
                f"1er ex. ouvr.: {resume['premier_exercice_ouvert']} "
                f"| Exercice actif {resume['annee_plan']} : {resume['nb_exercice_actif']} échéance(s)"[: w_pop - 4],
                curses.color_pair(1),
            )
        y += 2

        # Tableau récapitulatif des totaux par compte sur la période retenue
        safe_addstr(
            win,
            y,
            2,
            f"{'COMPTE':<7} | {'LIBELLÉ':<34} | {'TOTAL DÉBIT':>13} | {'TOTAL CRÉDIT':>13}"[: w_pop - 4],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )
        y += 1
        for tc in totaux_cpts[:max_cpts_aff]:
            ligne_tc = (
                f"{tc['id_compte']:<7} | {tc['libelle'][:34]:<34} | "
                f"{float(tc['debit']):>13.2f} | {float(tc['credit']):>13.2f}"
            )
            safe_addstr(win, y, 2, ligne_tc[: w_pop - 4], curses.color_pair(1))
            y += 1

        # Sélecteur de destination si un abonnement est sélectionné
        y_mode = h_pop - 4
        if abo_sel:
            opt1 = f"[{'X' if not mode_maj else ' '}] Créer un nouvel abonnement"
            opt2 = f"[{'X' if mode_maj else ' '}] Mettre à jour : {abo_sel['libelle'][:24]}"
            safe_addstr(
                win,
                y_mode,
                2,
                f"Mode ([ESPACE] basculer) : {opt1}   {opt2}"[: w_pop - 4],
                curses.color_pair(4) | curses.A_BOLD,
            )
        else:
            safe_addstr(
                win,
                y_mode,
                2,
                "Mode : Création d'un nouvel abonnement (plan pluriannuel automatique)",
                curses.color_pair(4),
            )

        safe_addstr(
            win,
            h_pop - 2,
            2,
            "[ENTRÉE] Confirmer l'import   [ESPACE] Changer mode   [ÉCHAP/Q] Annuler"[: w_pop - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k in (27, ord("q"), ord("Q")):
            return None
        elif k in (ord(" "), curses.KEY_LEFT, curses.KEY_RIGHT, 9) and abo_sel:
            mode_maj = not mode_maj
        elif k in (10, 13, curses.KEY_ENTER):
            id_cible = int(abo_sel["id_abonnement"]) if (mode_maj and abo_sel) else None
            return True, id_cible


def _popup_choix_mode_paie(stdscr) -> str | None:
    """Pop-up de choix lors de l'appui sur [P] Paie : 'MANUEL' ou 'PDF' (None si annulé)."""
    h, w = stdscr.getmaxyx()
    h_pop, w_pop = 10, min(68, max(44, w - 6))
    y_pop = max(2, (h - h_pop) // 2)
    x_pop = max(2, (w - w_pop) // 2)
    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.keypad(True)

    options = [
        ("MANUEL", "1 - Saisie manuelle guidée (masque XML mapping_paie.xml)"),
        ("PDF", "2 - Import d'un bulletin de paie PDF (DGFIP / PAY18E)"),
    ]
    idx_sel = 0

    while True:
        win.erase()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " GESTION DES BULLETINS DE PAIE ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            2,
            2,
            "Choisissez le mode de saisie de votre fiche de paie :",
            curses.color_pair(1),
        )
        for i, (_, lib) in enumerate(options):
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if i == idx_sel
                else curses.color_pair(1)
            )
            prefixe = " > " if i == idx_sel else "   "
            safe_addstr(win, 4 + i, 2, f"{prefixe}{lib}"[: w_pop - 4], attr)

        safe_addstr(
            win,
            h_pop - 2,
            2,
            "[1/2 ou ENTRÉE] Valider   [↑/↓] Choisir   [ÉCHAP/Q] Annuler"[: w_pop - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k in (27, ord("q"), ord("Q")):
            return None
        elif k == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(options)
        elif k == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(options)
        elif k == ord("1"):
            return "MANUEL"
        elif k == ord("2"):
            return "PDF"
        elif k in (10, 13, curses.KEY_ENTER):
            return options[idx_sel][0]


def _ecran_saisie_manuelle_paie(
    stdscr,
    draw_header_fn,
    ex_actif: int,
    abo_sel: dict | None,
    ech_sel: dict | None,
) -> dict | None:
    """Masque de saisie manuelle guidée d'un bulletin de paie, piloté par config/mapping_paie.xml."""
    from decimal import Decimal
    from utils.montants import ZERO_DECIMAL, arrondir_decimal

    cfg = charger_config_mapping_paie()
    params = cfg["parametres"]
    regles = cfg["regles"]

    # Pré-remplissage intelligent uniquement si l'abonnement sélectionné est un abonnement de paie
    abos_paie_ids = {
        int(a["id_abonnement"]) for a in lister_abonnements_paie(annee=ex_actif)
    }
    est_abo_paie = bool(abo_sel and int(abo_sel["id_abonnement"]) in abos_paie_ids)
    lignes_init: list[dict] = []
    if est_abo_paie:
        if ech_sel is not None:
            lignes_init = obtenir_lignes_echeance(int(ech_sel["id_echeance"]))
        elif abo_sel is not None:
            lignes_init = obtenir_lignes_abonnement(int(abo_sel["id_abonnement"]))

    init_vals = extraire_valeurs_masque_depuis_lignes(lignes_init)
    dt_jour = session.obtenir_date_du_jour()
    mois_val = (
        int(ech_sel["mois"])
        if (est_abo_paie and ech_sel)
        else (dt_jour.month if dt_jour.year == ex_actif else 1)
    )
    jour_def = int(params["jour_paiement_defaut"])
    date_val = (
        str(ech_sel["date_echeance"])
        if (est_abo_paie and ech_sel and ech_sel.get("date_echeance"))
        else f"{min(jour_def, 28 if mois_val == 2 else 30):02d}/{mois_val:02d}/{ex_actif}"
    )
    compte_banque = init_vals["compte_banque"]
    net_val = init_vals["net_a_payer"]
    montants_regles: dict[str, Decimal] = dict(init_vals["montants_regles"])

    # Liste des champs navigables : 4 champs en-tête + N règles XML
    champs: list[dict] = [
        {"type": "MOIS", "libelle": "Mois du bulletin (1 à 12)"},
        {"type": "DATE", "libelle": "Date de paiement (JJ/MM/AAAA)"},
        {"type": "BANQUE", "libelle": "Compte bancaire (512xx) — [F4] Plan"},
        {"type": "NET", "libelle": "NET À PAYER (virement reçu en banque)"},
    ]
    for r in regles:
        champs.append({"type": "REGLE", "regle": r})

    idx_champ = 3  # Curseur directement sur Net à payer pour aller vite
    scroll = 0
    msg_err = ""

    def _calculer_residuel() -> tuple[Decimal, Decimal, Decimal]:
        tot_deb = net_val
        tot_aut_cred = ZERO_DECIMAL
        for r in regles:
            m = montants_regles.get(r["id"], ZERO_DECIMAL)
            if r["sens"] == "DEBIT":
                tot_deb = arrondir_decimal(tot_deb + m)
            else:
                tot_aut_cred = arrondir_decimal(tot_aut_cred + m)
        resid = arrondir_decimal(tot_deb - tot_aut_cred)
        return resid, tot_deb, arrondir_decimal(resid + tot_aut_cred)

    while True:
        residuel, tot_d, tot_c = _calculer_residuel()
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "ABO",
            f"SAISIE MANUELLE PAIE (MASQUE XML) — EXERCICE {ex_actif}",
        )

        y_top = 4
        h_box = max(10, h - 10)
        win = stdscr.subwin(h_box, max(50, w - 4), y_top, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " MASQUE DE SAISIE PAIE (config/mapping_paie.xml) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        entete = f"{'RUBRIQUE':<48} {'COMPTE':<10} {'VALEUR':>16}"
        safe_addstr(win, 1, 2, entete[: max(1, w - 8)], curses.color_pair(3) | curses.A_BOLD)

        vis = max(1, h_box - 4)
        if idx_champ < scroll:
            scroll = idx_champ
        elif idx_champ >= scroll + vis:
            scroll = idx_champ - vis + 1

        for i in range(vis):
            pos = scroll + i
            if pos >= len(champs):
                break
            ch = champs[pos]
            est_sel = pos == idx_champ
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            if ch["type"] == "MOIS":
                cpt_aff = "Période"
                val_aff = f"{mois_val:02d}/{ex_actif}"
                lib_aff = ch["libelle"]
            elif ch["type"] == "DATE":
                cpt_aff = "Date"
                val_aff = date_val
                lib_aff = ch["libelle"]
            elif ch["type"] == "BANQUE":
                cpt_aff = compte_banque
                val_aff = compte_banque
                lib_aff = ch["libelle"]
            elif ch["type"] == "NET":
                cpt_aff = f"{compte_banque} D"
                val_aff = f"{net_val:.2f} €"
                lib_aff = ch["libelle"]
            else:
                r = ch["regle"]
                sens_c = "D" if r["sens"] == "DEBIT" else "C"
                cpt_aff = f"{r['compte']} {sens_c}"
                tag_p = " [PONCT.]" if r["ponctuel"] else ""
                lib_aff = f"{r['libelle_masque']}{tag_p}"
                val_aff = f"{montants_regles.get(r['id'], ZERO_DECIMAL):.2f} €"

            ligne_txt = f"{lib_aff[:48]:<48} {cpt_aff:<10} {val_aff:>16}"
            safe_addstr(win, 2 + i, 2, ligne_txt[: max(1, w - 8)], attr)

        # Résumé temps réel du traitement résiduel (70110)
        y_res = y_top + h_box
        attr_res = (
            curses.color_pair(6) | curses.A_BOLD
            if residuel > ZERO_DECIMAL
            else curses.color_pair(7) | curses.A_BOLD
        )
        safe_addstr(
            stdscr,
            y_res,
            2,
            f"Traitement résiduel auto ({params['compte_traitement_residuel']} C) : {residuel:.2f} €"
            f"   |   Total écriture : {tot_d:.2f} € (Équilibre garanti)"[: max(1, w - 4)],
            attr_res,
        )
        safe_addstr(
            stdscr,
            y_res + 1,
            2,
            "[ENTRÉE] Éditer champ   [↑/↓] Naviguer   [F4] Plan (banque)   [Z] Remise à 0   [V/F10] Prévisualiser   [Q/ÉCHAP] Annuler"[
                : max(1, w - 4)
            ],
            curses.A_DIM,
        )
        if msg_err:
            safe_addstr(
                stdscr,
                h - 2,
                2,
                f" {msg_err} "[: max(1, w - 4)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        win.refresh()
        stdscr.refresh()

        k = stdscr.getch()
        msg_err = ""

        if k in (27, ord("q"), ord("Q")):
            return None
        elif k == curses.KEY_UP and idx_champ > 0:
            idx_champ -= 1
        elif k == curses.KEY_DOWN and idx_champ < len(champs) - 1:
            idx_champ += 1
        elif k in (ord("z"), ord("Z")):
            net_val = ZERO_DECIMAL
            for r in regles:
                montants_regles[r["id"]] = ZERO_DECIMAL
        elif k == curses.KEY_F4 and champs[idx_champ]["type"] == "BANQUE":
            cpt_choisi = selectionner_compte_depuis_plan(
                stdscr, draw_header_fn, filtre_initial="512"
            )
            if cpt_choisi:
                compte_banque = cpt_choisi
        elif k in (ord("v"), ord("V"), curses.KEY_F10):
            agent_lbl = abo_sel["libelle"] if (est_abo_paie and abo_sel) else ""
            ok_b, msg_b, bul = construire_bulletin_manuel(
                annee=ex_actif,
                mois=mois_val,
                net_a_payer=net_val,
                montants_par_regle=montants_regles,
                date_paiement=date_val,
                compte_banque=compte_banque,
                agent=agent_lbl,
            )
            if ok_b:
                return bul
            msg_err = msg_b
        elif k in (10, 13, curses.KEY_ENTER):
            ch = champs[idx_champ]
            y_edit = 2 + (idx_champ - scroll)
            x_edit = min(max(2, w - 24), 62)

            if ch["type"] == "MOIS":
                saisie = saisir_texte_utf8(
                    win,
                    y_edit,
                    x_edit,
                    largeur=2,
                    valeur_init=str(mois_val),
                    retourner_none_si_echap=True,
                )
                if saisie is not None:
                    try:
                        m_n = int(saisie.strip())
                        if 1 <= m_n <= 12:
                            mois_val = m_n
                            date_val = f"{min(jour_def, 28 if mois_val == 2 else 30):02d}/{mois_val:02d}/{ex_actif}"
                        else:
                            msg_err = "Le mois doit être compris entre 1 et 12."
                    except ValueError:
                        msg_err = "Mois invalide."
            elif ch["type"] == "DATE":
                saisie_d = saisir_date_intelligente(
                    win, y_edit, x_edit, valeur_initiale=date_val
                )
                if saisie_d:
                    date_val = saisie_d
            elif ch["type"] == "BANQUE":
                saisie_b = saisir_texte_utf8(
                    win,
                    y_edit,
                    x_edit,
                    largeur=5,
                    valeur_init=compte_banque,
                    retourner_none_si_echap=True,
                )
                if saisie_b is not None and saisie_b.strip():
                    compte_banque = saisie_b.strip()
            elif ch["type"] == "NET":
                saisie_n = saisir_texte_utf8(
                    win,
                    y_edit,
                    x_edit,
                    largeur=14,
                    valeur_init=f"{net_val:.2f}" if net_val > ZERO_DECIMAL else "",
                    retourner_none_si_echap=True,
                )
                if saisie_n is not None:
                    try:
                        v = arrondir_decimal(saisie_n.replace(",", ".").replace(" ", "") or "0")
                        if v >= ZERO_DECIMAL:
                            net_val = v
                            if idx_champ < len(champs) - 1:
                                idx_champ += 1
                        else:
                            msg_err = "Le montant ne peut pas être négatif."
                    except Exception:
                        msg_err = "Montant invalide."
            else:
                r = ch["regle"]
                cur_v = montants_regles.get(r["id"], ZERO_DECIMAL)
                saisie_r = saisir_texte_utf8(
                    win,
                    y_edit,
                    x_edit,
                    largeur=14,
                    valeur_init=f"{cur_v:.2f}" if cur_v > ZERO_DECIMAL else "",
                    retourner_none_si_echap=True,
                )
                if saisie_r is not None:
                    try:
                        v = arrondir_decimal(saisie_r.replace(",", ".").replace(" ", "") or "0")
                        if v >= ZERO_DECIMAL:
                            montants_regles[r["id"]] = v
                            if idx_champ < len(champs) - 1:
                                idx_champ += 1
                        else:
                            msg_err = "Le montant ne peut pas être négatif."
                    except Exception:
                        msg_err = "Montant invalide."


def _ecran_previsualisation_import_paie(
    stdscr, draw_header_fn, ex_actif: int, bulletin: dict, abo_sel: dict | None
) -> tuple[bool, str, int | None] | None:
    """Écran plein écran de prévisualisation et d'application d'un bulletin de paie DGFIP PDF.

    Permet de :
      - Créer à la volée les comptes manquants dans le Plan de comptes ([K]).
      - Basculer l'exclusion des éléments ponctuels (ex. Forfait télétravail) pour le modèle 12 mois ([O]).
      - Choisir l'abonnement paie cible ([A]) ou créer un nouveau modèle annuel au 01/01 ([1]).
      - Mettre à jour un modèle existant ([2]) ou l'échéance du mois ([3] / [4] + comptabiliser).
    """
    exclure_ponctuels = False
    abos_paie = lister_abonnements_paie(annee=ex_actif)

    idx_cible = 0
    if abo_sel and abos_paie:
        for i, a in enumerate(abos_paie):
            if int(a["id_abonnement"]) == int(abo_sel["id_abonnement"]):
                idx_cible = i
                break

    msg_flash = ""
    msg_flash_err = False
    idx_ligne = 0

    while True:
        vent = ventiler_bulletin_paie(
            bulletin, annee_cible=ex_actif, exclure_ponctuels=exclure_ponctuels
        )
        abo_cible = abos_paie[idx_cible] if abos_paie else None
        manquants = vent["comptes_manquants"]
        lignes_vent = vent["lignes"]
        if lignes_vent:
            idx_ligne = max(0, min(idx_ligne, len(lignes_vent) - 1))
        else:
            idx_ligne = 0

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "ABO",
            f"IMPORT PAIE DGFIP (PAY18E) — {bulletin['periode_libelle'].upper()}",
        )

        # --- CADRE MÉTADONNÉES DU BULLETIN ---
        y_meta = 4
        h_meta = 6
        win_m = stdscr.subwin(h_meta, max(40, w - 4), y_meta, 2)
        win_m.box()
        safe_addstr(
            win_m,
            0,
            2,
            " BULLETIN ANALYSÉ ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        agent_aff = bulletin.get("agent") or "(Agent non détecté)"
        date_aff = bulletin.get("date_paiement") or f"Jour {vent['jour_paiement_defaut']}"
        iban_aff = bulletin.get("iban") or "(absent)"
        safe_addstr(win_m, 1, 2, f"Agent    : {agent_aff[:36]:<36}", curses.color_pair(1))
        safe_addstr(
            win_m,
            1,
            min(52, max(2, w - 38)),
            f"Période : {bulletin['periode_libelle']} (paiement : {date_aff})"[: max(1, w - 58)],
            curses.color_pair(3),
        )
        imp_aff = ""
        if bulletin.get("montant_imposable_mois") is not None:
            imp_aff = f"  |  Imposable mois : {bulletin['montant_imposable_mois']:.2f} €"
            if bulletin.get("taux_pas") is not None:
                imp_aff += f" (PAS {bulletin['taux_pas']:.2f}%)"
        safe_addstr(
            win_m,
            2,
            2,
            f"Banque   : {vent['compte_banque']} — {vent['source_banque']}{imp_aff}"[: max(1, w - 8)],
            curses.color_pair(1),
        )
        safe_addstr(
            win_m,
            3,
            2,
            f"IBAN     : {iban_aff[:32]:<32}  Net bulletin : {vent['net_a_payer_brut']:.2f} €",
            curses.color_pair(1),
        )
        if exclure_ponctuels and vent["ponctuels_exclus"]:
            exclus_txt = ", ".join(
                f"{p['compte']} (-{p['montant']:.2f} €)" for p in vent["ponctuels_exclus"]
            )
            safe_addstr(
                win_m,
                4,
                2,
                f"Modèle 12m (ponctuels exclus : {exclus_txt}) -> Net mensuel type : {vent['net_a_payer_retenu']:.2f} €"[
                    : max(1, w - 8)
                ],
                curses.color_pair(4) | curses.A_BOLD,
            )
        else:
            cible_txt = (
                f"#{abo_cible['id_abonnement']} {abo_cible['libelle']}"
                if abo_cible
                else "Aucun abonnement paie existant (utilisez [1] pour créer le modèle annuel)"
            )
            safe_addstr(
                win_m,
                4,
                2,
                f"Abo cible: {cible_txt}"[: max(1, w - 8)],
                curses.color_pair(6) if abo_cible else curses.color_pair(4),
            )

        # --- CADRE VENTILATION COMPTABLE (NAVIGABLE ↑/↓) ---
        y_tab = y_meta + h_meta
        h_det = 7 if h >= 28 else 5
        h_tab = max(7, h - y_tab - h_det - 5)
        win_t = stdscr.subwin(h_tab, max(40, w - 4), y_tab, 2)
        win_t.box()
        titre_t = " VENTILATION EN PARTIE DOUBLE ([↑/↓] Inspecter le détail d'une ligne) "
        safe_addstr(win_t, 0, 2, titre_t, curses.color_pair(3) | curses.A_BOLD)

        entete = f"{'COMPTE':<8} {'LIBELLÉ':<38} {'INFO':<14} {'DÉBIT (€)':>13} {'CRÉDIT (€)':>13}"
        safe_addstr(
            win_t, 1, 2, entete[: max(1, w - 8)], curses.color_pair(3) | curses.A_BOLD
        )

        max_lignes = max(1, h_tab - 4)
        scroll_l = 0
        if idx_ligne >= max_lignes:
            scroll_l = idx_ligne - max_lignes + 1

        for i in range(max_lignes):
            pos = scroll_l + i
            if pos >= len(lignes_vent):
                break
            l = lignes_vent[pos]
            est_sel = pos == idx_ligne
            info_tag = ""
            if not l["compte_existe"]:
                info_tag = "[MANQUANT]"
            elif l.get("ponctuel"):
                info_tag = "[PONCTUEL]"

            deb_s = f"{l['debit']:13.2f}" if l["debit"] > 0 else f"{'':13}"
            cred_s = f"{l['credit']:13.2f}" if l["credit"] > 0 else f"{'':13}"
            ligne_complete = (
                f"{l['id_compte']:<8} {l['libelle_compte'][:38]:<38} "
                f"{info_tag:<14} {deb_s} {cred_s}"
            )
            if est_sel:
                safe_addstr(
                    win_t,
                    2 + i,
                    2,
                    ligne_complete[: max(1, w - 8)].ljust(max(1, min(len(ligne_complete), w - 8))),
                    curses.color_pair(2) | curses.A_BOLD,
                )
            else:
                base_g = f"{l['id_compte']:<8} {l['libelle_compte'][:38]:<38} "
                safe_addstr(win_t, 2 + i, 2, base_g[: max(1, w - 8)], curses.color_pair(1))
                attr_info = (
                    curses.color_pair(4) | curses.A_BOLD
                    if not l["compte_existe"]
                    else (curses.color_pair(4) if l.get("ponctuel") else curses.color_pair(1))
                )
                if 2 + len(base_g) < w - 6:
                    safe_addstr(
                        win_t, 2 + i, 2 + len(base_g), f"{info_tag:<14}", attr_info
                    )
                col_mnt = 2 + len(base_g) + 15
                if col_mnt < w - 6:
                    safe_addstr(
                        win_t,
                        2 + i,
                        col_mnt,
                        f"{deb_s} {cred_s}"[: max(1, w - col_mnt - 5)],
                        curses.color_pair(1),
                    )

        # Ligne de totaux + équilibre
        y_tot = h_tab - 2
        eq_txt = "ÉQUILIBRÉ" if vent["equilibre"] else "DÉSÉQUILIBRÉ"
        attr_eq = (
            curses.color_pair(6) | curses.A_BOLD
            if vent["equilibre"]
            else curses.color_pair(7) | curses.A_BOLD
        )
        tot_str = (
            f"{'TOTAUX':<8} {'':<38} {'':<14} "
            f"{vent['total_debit']:13.2f} {vent['total_credit']:13.2f}"
        )
        safe_addstr(
            win_t, y_tot, 2, tot_str[: max(1, w - 20)], curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(win_t, y_tot, max(2, w - 20), eq_txt, attr_eq)

        # --- CADRE DÉTAIL DU CALCUL DE LA LIGNE SÉLECTIONNÉE ---
        y_det = y_tab + h_tab
        win_d = stdscr.subwin(h_det, max(40, w - 4), y_det, 2)
        win_d.box()
        if lignes_vent:
            l_sel = lignes_vent[idx_ligne]
            sens_sel = "Débit" if l_sel["debit"] > 0 else "Crédit"
            mnt_sel = l_sel["debit"] if l_sel["debit"] > 0 else l_sel["credit"]
            safe_addstr(
                win_d,
                0,
                2,
                f" DÉTAIL DU CALCUL : {l_sel['id_compte']} — {l_sel['libelle_compte'][:30]} ({sens_sel} {mnt_sel:.2f} €) "[
                    : max(1, w - 8)
                ],
                curses.color_pair(4) | curses.A_BOLD,
            )
            details_l = l_sel.get("details_calcul") or ["(Aucun détail supplémentaire)"]
            for j, d_txt in enumerate(details_l[: max(1, h_det - 2)]):
                attr_d = (
                    curses.color_pair(6) | curses.A_BOLD
                    if d_txt.startswith("Agrégat") or d_txt.startswith("Solde d'équilibre")
                    else curses.color_pair(1)
                )
                safe_addstr(win_d, 1 + j, 2, d_txt[: max(1, w - 8)], attr_d)

        # --- ZONE ACTIONS & MESSAGES ---
        y_act = y_det + h_det
        if manquants:
            liste_m = ", ".join(f"{m['id_compte']} ({m['libelle']})" for m in manquants)
            safe_addstr(
                stdscr,
                y_act,
                2,
                f"⚠ Comptes absents du plan {ex_actif} : {liste_m}"[: max(1, w - 4)],
                curses.color_pair(4) | curses.A_BOLD,
            )
            safe_addstr(
                stdscr,
                y_act + 1,
                2,
                "Appuyez sur [K] pour créer automatiquement ces comptes à la volée dans le Plan de comptes."[: max(1, w - 4)],
                curses.color_pair(4),
            )
        else:
            safe_addstr(
                stdscr,
                y_act,
                2,
                f"[1] Créer modèle annuel (01/01/{ex_actif})   [2] MàJ modèle cible   [3] MàJ échéance {bulletin['periode_libelle']}   [4] MàJ + Comptabiliser"[
                    : max(1, w - 4)
                ],
                curses.color_pair(6) | curses.A_BOLD,
            )
            opts_supp = (
                f"[↑/↓] Détail ligne   [O] {'Inclure' if exclure_ponctuels else 'Exclure'} ponctuels (modèle 12m)"
                + ("   [A] Changer abo cible" if len(abos_paie) > 1 else "")
                + "   [Q/ÉCHAP] Annuler"
            )
            safe_addstr(stdscr, y_act + 1, 2, opts_supp[: max(1, w - 4)], curses.A_DIM)

        if manquants:
            safe_addstr(
                stdscr,
                y_act + 2,
                2,
                "[K] Créer comptes manquants   [O] Basculer ponctuels   [Q/ÉCHAP] Annuler"[: max(1, w - 4)],
                curses.A_DIM,
            )

        if msg_flash:
            attr_fl = (
                curses.color_pair(5) | curses.A_BOLD
                if msg_flash_err
                else curses.color_pair(6) | curses.A_BOLD
            )
            safe_addstr(stdscr, h - 2, 2, f" {msg_flash} "[: max(1, w - 4)], attr_fl)

        win_m.refresh()
        win_t.refresh()
        win_d.refresh()
        stdscr.refresh()

        k = stdscr.getch()
        msg_flash = ""
        msg_flash_err = False

        if k in (27, ord("q"), ord("Q")):
            return None

        elif k == curses.KEY_UP and idx_ligne > 0:
            idx_ligne -= 1

        elif k == curses.KEY_DOWN and idx_ligne < len(lignes_vent) - 1:
            idx_ligne += 1

        elif k in (ord("o"), ord("O")):
            exclure_ponctuels = not exclure_ponctuels

        elif k in (ord("a"), ord("A")) and len(abos_paie) > 1:
            idx_cible = (idx_cible + 1) % len(abos_paie)

        elif k in (ord("k"), ord("K")) and manquants:
            ok_c, msg_c, _ = creer_comptes_paie_a_la_volee(ex_actif, manquants)
            msg_flash = msg_c
            msg_flash_err = not ok_c

        elif k == ord("1"):
            if manquants:
                msg_flash = "Créez d'abord les comptes manquants avec [K]."
                msg_flash_err = True
                continue
            lib_def = suggerer_libelle_abonnement_paie(bulletin)
            win_lib = curses.newwin(6, 60, max(2, h // 2 - 3), max(2, (w - 60) // 2))
            win_lib.box()
            safe_addstr(
                win_lib,
                0,
                2,
                " CRÉER UN MODÈLE ANNUEL DE PAIE ",
                curses.color_pair(3) | curses.A_BOLD,
            )
            safe_addstr(
                win_lib,
                1,
                2,
                f"Début : 01/01/{ex_actif} (12 échéances, sans date de fin)",
                curses.color_pair(1),
            )
            safe_addstr(win_lib, 2, 2, "Libellé de l'abonnement (ÉCHAP = annuler) :")
            win_lib.refresh()
            lib_saisi = saisir_texte_utf8(
                win_lib,
                4,
                2,
                largeur=45,
                valeur_init=lib_def,
                retourner_none_si_echap=True,
            )
            if lib_saisi is None:
                continue
            ok_a, msg_a, res_a = appliquer_import_paie(
                bulletin=bulletin,
                ventilation=vent,
                mode="CREER_MODELE",
                annee_cible=ex_actif,
                libelle_abonnement=lib_saisi.strip() or lib_def,
                date_debut_modele=f"01/01/{ex_actif}",
            )
            if ok_a:
                return True, msg_a, res_a.get("id_abonnement")
            msg_flash = msg_a
            msg_flash_err = True

        elif k == ord("2"):
            if manquants:
                msg_flash = "Créez d'abord les comptes manquants avec [K]."
                msg_flash_err = True
                continue
            if not abo_cible:
                msg_flash = "Aucun abonnement cible existant. Utilisez [1] pour créer un modèle."
                msg_flash_err = True
                continue
            if not confirmer_action_popup(
                stdscr,
                f"Mettre à jour le modèle '{abo_cible['libelle']}' et ses échéances À VENIR ?",
            ):
                continue
            ok_a, msg_a, res_a = appliquer_import_paie(
                bulletin=bulletin,
                ventilation=vent,
                mode="MAJ_MODELE",
                annee_cible=ex_actif,
                id_abonnement=int(abo_cible["id_abonnement"]),
            )
            if ok_a:
                return True, msg_a, res_a.get("id_abonnement")
            msg_flash = msg_a
            msg_flash_err = True

        elif k in (ord("3"), ord("4")):
            if manquants:
                msg_flash = "Créez d'abord les comptes manquants avec [K]."
                msg_flash_err = True
                continue
            if not abo_cible:
                msg_flash = "Aucun abonnement cible existant. Utilisez [1] pour créer un modèle."
                msg_flash_err = True
                continue
            comptab = k == ord("4")
            ok_a, msg_a, res_a = appliquer_import_paie(
                bulletin=bulletin,
                ventilation=vent,
                mode="MAJ_ECHEANCE",
                annee_cible=ex_actif,
                id_abonnement=int(abo_cible["id_abonnement"]),
                comptabiliser=comptab,
            )
            if ok_a:
                return True, msg_a, res_a.get("id_abonnement")
            msg_flash = msg_a
            msg_flash_err = True


def _popup_commentaire_abonnement(stdscr, abo_sel: dict) -> str | None:
    """Ouvre un pop-up centré pour consulter, saisir ou effacer la note d'un abonnement."""
    h, w = stdscr.getmaxyx()
    ph = 8
    pw = max(44, min(w - 6, 86))
    py = max(2, (h - ph) // 2)
    px = max(2, (w - pw) // 2)

    pop = curses.newwin(ph, pw, py, px)
    pop.clear()
    pop.box()
    titre = f" NOTE / COMMENTAIRE — {abo_sel['libelle']} "
    safe_addstr(
        pop,
        0,
        2,
        titre[: max(10, pw - 4)],
        curses.color_pair(4) | curses.A_BOLD,
    )
    safe_addstr(
        pop,
        2,
        2,
        "Saisissez votre note (laisser vide + Entrée pour effacer) :",
        curses.color_pair(3),
    )
    safe_addstr(
        pop,
        6,
        2,
        "[Entrée] Enregistrer   [Échap] Annuler"[: max(10, pw - 4)],
        curses.A_DIM,
    )
    pop.refresh()
    return saisir_texte_utf8(
        pop,
        4,
        2,
        max(16, pw - 4),
        valeur_init=str(abo_sel.get("commentaire") or ""),
        retourner_none_si_echap=True,
    )


def afficher_abonnements(stdscr, draw_header_fn):
    """Écran principal scindé : Haut = Abonnements mensuels / Bas = Échéancier de l'abonnement."""
    ex_actif = session.obtenir_exercice_actif()
    synchroniser_echeances_exercice(ex_actif)

    panneau_actif = 0  # 0 = Haut (Abonnements), 1 = Bas (Échéancier)
    idx_abo = 0
    scroll_abo = 0
    idx_ech = 0
    scroll_ech = 0
    aujourdhui = session.obtenir_date_du_jour()

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "ABO", f"ÉCHÉANCIERS : ABONNEMENTS ET PAIES (EXERCICE {ex_actif})"
        )

        abonnements = lister_abonnements(annee=ex_actif, inclure_inactifs=True)
        if abonnements:
            idx_abo = max(0, min(idx_abo, len(abonnements) - 1))
            abo_sel = abonnements[idx_abo]
            echeances = lister_echeances_abonnement(
                abo_sel["id_abonnement"], annee=ex_actif
            )
        else:
            idx_abo = 0
            abo_sel = None
            echeances = []

        if echeances:
            idx_ech = max(0, min(idx_ech, len(echeances) - 1))
        else:
            idx_ech = 0

        # Répartition verticale : Haut ~ 40%, Bas ~ 60%
        h_dispo = max(12, h - 7)
        h_haut = max(6, min(12, h_dispo // 2 - 1))
        h_bas = max(6, h_dispo - h_haut)

        win_haut = stdscr.subwin(h_haut, w - 4, 4, 2)
        win_bas = stdscr.subwin(h_bas, w - 4, 4 + h_haut, 2)

        # --- PANNEAU HAUT : ABONNEMENTS ---
        win_haut.clear()
        win_haut.box()
        attr_t_haut = (
            curses.color_pair(2) | curses.A_BOLD
            if panneau_actif == 0
            else curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(
            win_haut,
            0,
            2,
            f" 1. ABONNEMENTS MENSUELS ({len(abonnements)}) ",
            attr_t_haut,
        )

        entete_h = (
            f" {'ÉTAT':<6} | {'LIBELLÉ':<24} | {'DÉBUT':<10} | {'FIN':<10} | "
            f"{'J':>2} | {'MONTANT':>10} | {'DÉBIT':<5} | {'CRÉD.':<5} | {'AV/CPT':<6}"
        )
        safe_addstr(
            win_haut,
            1,
            2,
            entete_h[: max(1, w - 8)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows_h = max(1, h_haut - 3)
        if idx_abo < scroll_abo:
            scroll_abo = idx_abo
        elif idx_abo >= scroll_abo + max_rows_h:
            scroll_abo = idx_abo - max_rows_h + 1

        if not abonnements:
            safe_addstr(
                win_haut,
                2,
                3,
                "Aucun abonnement configuré. Appuyez sur [C] pour créer un abonnement mensuel.",
                curses.A_DIM,
            )
        else:
            for i, ab in enumerate(abonnements[scroll_abo : scroll_abo + max_rows_h]):
                idx_r = scroll_abo + i
                est_sel = idx_r == idx_abo
                etat_txt = "ACTIF" if ab["actif"] == 1 else "ARRÊT"
                fin_txt = ab["date_fin"] or "Illimité"
                compteur = f"{ab['nb_a_venir']}/{ab['nb_comptabilisees']}"
                a_note = bool((ab.get("commentaire") or "").strip())
                lib_aff = f"* {ab['libelle']}" if a_note else str(ab["libelle"])
                ligne_h = (
                    f" {etat_txt:<6} | {lib_aff[:24]:<24} | {ab['date_debut']:<10} | "
                    f"{fin_txt[:10]:<10} | {int(ab['jour_prelevement']):>2} | "
                    f"{float(ab['montant']):>10.2f} | {ab['debit_affiche']:<5} | "
                    f"{ab['credit_affiche']:<5} | {compteur:<6}"
                )
                if est_sel and panneau_actif == 0:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif est_sel:
                    attr = curses.color_pair(4) | curses.A_BOLD
                elif ab["actif"] == 0:
                    attr = curses.A_DIM
                else:
                    attr = curses.color_pair(1)
                safe_addstr(win_haut, 2 + i, 2, ligne_h[: max(1, w - 8)], attr)

        # --- PANNEAU BAS : ÉCHÉANCIER DE L'ABONNEMENT COURANT ---
        win_bas.clear()
        win_bas.box()
        attr_t_bas = (
            curses.color_pair(2) | curses.A_BOLD
            if panneau_actif == 1
            else curses.color_pair(4) | curses.A_BOLD
        )
        if abo_sel:
            nb_pluri = int(abo_sel.get("nb_plan_pluriannuel") or 0)
            suffix_pluri = (
                f" | Plan XML {abo_sel['plan_annee_min']}-{abo_sel['plan_annee_max']} : {nb_pluri} éch."
                if nb_pluri > 0
                else ""
            )
            titre_bas = (
                f" 2. ÉCHÉANCIER {ex_actif} : {abo_sel['libelle']} "
                f"({len(echeances)} ligne(s){suffix_pluri}) "
            )
        else:
            titre_bas = f" 2. ÉCHÉANCIER {ex_actif} "
        safe_addstr(win_bas, 0, 2, titre_bas[: max(1, w - 8)], attr_t_bas)

        entete_b = (
            f" {'MOIS':<7} | {'DATE':<10} | {'LIBELLÉ':<28} | "
            f"{'DÉBIT':<5} | {'CRÉD.':<5} | {'MONTANT':>10} | {'STATUT':<14} | {'PIÈCE':<6}"
        )
        safe_addstr(
            win_bas,
            1,
            2,
            entete_b[: max(1, w - 8)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows_b = max(1, h_bas - 3)
        if idx_ech < scroll_ech:
            scroll_ech = idx_ech
        elif idx_ech >= scroll_ech + max_rows_b:
            scroll_ech = idx_ech - max_rows_b + 1

        if not echeances:
            safe_addstr(
                win_bas,
                2,
                3,
                "Aucune échéance sur cet exercice pour l'abonnement sélectionné.",
                curses.A_DIM,
            )
        else:
            for i, ec in enumerate(echeances[scroll_ech : scroll_ech + max_rows_b]):
                idx_r = scroll_ech + i
                est_sel = idx_r == idx_ech
                mnt_f = float(ec["montant"])
                if ec["statut"] == "COMPTABILISEE":
                    stat_txt = "COMPTABILISÉE"
                elif mnt_f <= 0.0:
                    stat_txt = "MOIS À 0 EUR"
                else:
                    try:
                        dt_e = datetime.strptime(ec["date_echeance"], "%d/%m/%Y").date()
                        stat_txt = "ÉCHUE" if dt_e <= aujourdhui else "À VENIR"
                    except ValueError:
                        stat_txt = "À VENIR"

                piece_txt = f"N°{ec['num_piece']}" if ec.get("num_piece") else "-"
                ligne_b = (
                    f" {ec['mois']:02d}/{ec['annee']} | {ec['date_echeance']:<10} | "
                    f"{ec['libelle'][:28]:<28} | {ec['debit_affiche']:<5} | "
                    f"{ec['credit_affiche']:<5} | {mnt_f:>10.2f} | {stat_txt:<14} | {piece_txt:<6}"
                )
                if est_sel and panneau_actif == 1:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif ec["statut"] == "COMPTABILISEE":
                    attr = curses.color_pair(3)
                elif mnt_f <= 0.0:
                    attr = curses.A_DIM
                elif stat_txt == "ÉCHUE":
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(win_bas, 2 + i, 2, ligne_b[: max(1, w - 8)], attr)

        note_sel = str(abo_sel.get("commentaire") or "").strip() if abo_sel else ""
        if note_sel:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                f" Note : {note_sel}"[: max(1, w - 3)],
                curses.color_pair(4),
            )

        if panneau_actif == 0:
            aide = (
                " [TAB] Échéancier  [C] +Abo  [I] XML  [P] Paie  [M] Modif  [J] Journal  "
                "[N] Note  [X] Arrêter  [S] Suppr  [G] Comptab.  [F1] Aide  [Q] Retour"
            )
        else:
            aide = (
                " [TAB] Abonnements  [ENTRÉE/M] Corriger  [J] Journal  [N] Note  [P] Paie  "
                "[0] 0 EUR  [E] Comptabiliser  [F1] Aide  [Q] Retour"
            )
        safe_addstr(stdscr, h - 2, 2, aide[: max(1, w - 3)], curses.A_DIM)

        win_haut.refresh()
        win_bas.refresh()
        stdscr.refresh()

        key = stdscr.getch()

        if key in (ord("q"), ord("Q"), 27):
            break
        elif key in (ord("n"), ord("N")) and abo_sel:
            nouvelle_note = _popup_commentaire_abonnement(stdscr, abo_sel)
            if nouvelle_note is not None:
                ok_n, msg_n = enregistrer_commentaire_abonnement(
                    int(abo_sel["id_abonnement"]), nouvelle_note
                )
                afficher_message_bas(stdscr, h, msg_n, est_erreur=not ok_n)
            continue
        elif key in (curses.KEY_F1, ord("?")):
            afficher_guide_utilisateur(stdscr, draw_header_fn, chapitre_initial="JOURNAL")
        elif key == 9:  # TAB
            panneau_actif = 1 - panneau_actif
        elif key == curses.KEY_UP:
            if panneau_actif == 0 and idx_abo > 0:
                idx_abo -= 1
                idx_ech = 0
                scroll_ech = 0
            elif panneau_actif == 1 and idx_ech > 0:
                idx_ech -= 1
        elif key == curses.KEY_DOWN:
            if panneau_actif == 0 and idx_abo < len(abonnements) - 1:
                idx_abo += 1
                idx_ech = 0
                scroll_ech = 0
            elif panneau_actif == 1 and idx_ech < len(echeances) - 1:
                idx_ech += 1

        # --- ACTIONS PANNEAU HAUT (ABONNEMENTS) ---
        elif panneau_actif == 0 and key in (ord("c"), ord("C")):
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            res = _formulaire_abonnement(stdscr, draw_header_fn, ex_actif)
            if res is not None:
                ok, msg, new_id = creer_abonnement(
                    libelle=res["libelle"],
                    date_debut=res["date_debut"],
                    date_fin=res["date_fin"] or None,
                    jour_prelevement=res["jour_prelevement"],
                    montant=res["montant"],
                    compte_debit=res["compte_debit"],
                    compte_credit=res["compte_credit"],
                    moyen_paiement=res["moyen_paiement"],
                    annee=ex_actif,
                    lignes=res.get("lignes"),
                    id_partenaire=res.get("id_partenaire"),
                )
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok and new_id is not None:
                    # Sélectionne le nouvel abonnement et bascule sur son échéancier généré
                    abos_maj = lister_abonnements(annee=ex_actif, inclure_inactifs=True)
                    idx_abo = next(
                        (i for i, a in enumerate(abos_maj) if a["id_abonnement"] == new_id),
                        0,
                    )
                    idx_ech = 0
                    panneau_actif = 1

        elif panneau_actif == 0 and key in (ord("i"), ord("I")):
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            chemin_xml = selectionner_fichier(
                stdscr,
                extensions_autorisees=(".xml",),
                titre="IMPORT XML : SÉLECTIONNER UN ÉCHÉANCIER PLURIANNUEL (.XML)",
            )
            if not chemin_xml:
                continue
            ok_an, msg_an, resume = analyser_xml_echeancier(
                chemin_xml, annee_plan=ex_actif
            )
            if not ok_an or resume is None:
                afficher_message_bas(stdscr, h, msg_an, est_erreur=True)
                continue
            decision = _popup_previsualisation_import_xml(stdscr, resume, abo_sel)
            if decision is not None:
                _, id_cible = decision
                ok_imp, msg_imp, id_res = importer_echeancier_xml(
                    chemin_xml, id_abonnement_cible=id_cible, annee=ex_actif
                )
                afficher_message_bas(stdscr, h, msg_imp, est_erreur=not ok_imp)
                if ok_imp and id_res is not None:
                    abos_maj = lister_abonnements(annee=ex_actif, inclure_inactifs=True)
                    idx_abo = next(
                        (i for i, a in enumerate(abos_maj) if a["id_abonnement"] == id_res),
                        0,
                    )
                    idx_ech = 0
                    panneau_actif = 1

        elif key in (ord("p"), ord("P")):
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            choix_paie = _popup_choix_mode_paie(stdscr)
            if not choix_paie:
                continue

            bulletin = None
            if choix_paie == "PDF":
                chemin_pdf = selectionner_fichier(
                    stdscr,
                    extensions_autorisees=(".pdf",),
                    titre="IMPORT PAIE DGFIP : SÉLECTIONNER UN BULLETIN DE PAIE (.PDF)",
                )
                if not chemin_pdf:
                    continue
                ok_an, msg_an, bulletin = analyser_pdf_bulletin_paie(chemin_pdf)
                if not ok_an or not bulletin:
                    afficher_message_bas(stdscr, h, msg_an, est_erreur=True)
                    continue
            else:
                ech_courante = (
                    echeances[idx_ech] if (panneau_actif == 1 and echeances) else None
                )
                bulletin = _ecran_saisie_manuelle_paie(
                    stdscr, draw_header_fn, ex_actif, abo_sel, ech_courante
                )
                if not bulletin:
                    continue

            res_paie = _ecran_previsualisation_import_paie(
                stdscr, draw_header_fn, ex_actif, bulletin, abo_sel
            )
            if res_paie is not None:
                ok_p, msg_p, id_res_p = res_paie
                afficher_message_bas(stdscr, h, msg_p, est_erreur=not ok_p)
                if ok_p and id_res_p is not None:
                    abos_maj = lister_abonnements(annee=ex_actif, inclure_inactifs=True)
                    idx_abo = next(
                        (
                            i
                            for i, a in enumerate(abos_maj)
                            if a["id_abonnement"] == id_res_p
                        ),
                        0,
                    )
                    idx_ech = 0
                    panneau_actif = 1

        elif panneau_actif == 0 and key in (ord("m"), ord("M"), 10) and abo_sel:
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            res = _formulaire_abonnement(
                stdscr, draw_header_fn, ex_actif, abo_existant=abo_sel
            )
            if res is not None:
                a_des_a_venir = any(e["statut"] == "A_VENIR" for e in echeances)
                propager = True
                if a_des_a_venir:
                    propager = confirmer_action_popup(
                        stdscr,
                        "Réappliquer le modèle sur les échéances À VENIR ? (écrase les modifs manuelles)",
                    )
                ok, msg = modifier_abonnement(
                    id_abonnement=abo_sel["id_abonnement"],
                    libelle=res["libelle"],
                    date_debut=res["date_debut"],
                    date_fin=res["date_fin"] or None,
                    jour_prelevement=res["jour_prelevement"],
                    montant=res["montant"],
                    compte_debit=res["compte_debit"],
                    compte_credit=res["compte_credit"],
                    moyen_paiement=res["moyen_paiement"],
                    annee=ex_actif,
                    lignes=res.get("lignes"),
                    propager_a_venir=propager,
                    id_partenaire=res.get("id_partenaire"),
                )
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        elif panneau_actif == 0 and key in (ord("j"), ord("J")) and abo_sel:
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            lignes_actuelles = obtenir_lignes_abonnement(abo_sel["id_abonnement"])
            res_j = _editeur_mode_journal(
                stdscr,
                draw_header_fn,
                f"TRAME MODE JOURNAL : {abo_sel['libelle']}",
                ex_actif,
                lignes_initiales=lignes_actuelles,
                libelle_initial=abo_sel["libelle"],
                editer_entete=False,
                autoriser_zero=False,
            )
            if res_j is not None:
                a_des_a_venir = any(e["statut"] == "A_VENIR" for e in echeances)
                propager = True
                if a_des_a_venir:
                    propager = confirmer_action_popup(
                        stdscr,
                        "Réappliquer cette écriture sur les échéances À VENIR ? (écrase les modifs manuelles)",
                    )
                ok, msg = modifier_lignes_abonnement(
                    id_abonnement=abo_sel["id_abonnement"],
                    lignes=res_j["lignes"],
                    annee=ex_actif,
                    propager_a_venir=propager,
                )
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        elif panneau_actif == 0 and key in (ord("x"), ord("X")) and abo_sel:
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            win_arr = curses.newwin(6, 58, max(2, h // 2 - 3), max(2, (w - 58) // 2))
            win_arr.box()
            safe_addstr(
                win_arr, 0, 2, " ARRÊTER L'ABONNEMENT ", curses.color_pair(4) | curses.A_BOLD
            )
            safe_addstr(
                win_arr, 1, 2, f"Abonnement : {abo_sel['libelle'][:40]}", curses.color_pair(3)
            )
            safe_addstr(
                win_arr, 2, 2, "Date d'arrêt (JJ/MM/AAAA, ÉCHAP = annuler) :"
            )
            win_arr.refresh()
            dt_def = session.obtenir_date_du_jour().strftime("%d/%m/%Y")
            d_arret = saisir_date_intelligente(win_arr, 4, 2, valeur_initiale=dt_def)
            if d_arret:
                ok, msg = arreter_abonnement(
                    abo_sel["id_abonnement"], d_arret, annee=ex_actif
                )
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        elif panneau_actif == 0 and key in (ord("s"), ord("S")) and abo_sel:
            if confirmer_action_popup(
                stdscr, f"Supprimer l'abonnement '{abo_sel['libelle']}' ?"
            ):
                ok, msg = supprimer_abonnement(abo_sel["id_abonnement"])
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        elif panneau_actif == 0 and key in (ord("g"), ord("G")):
            if exercice_est_cloture(ex_actif):
                afficher_message_bas(
                    stdscr, h, f"REFUS : L'exercice {ex_actif} est clôturé.", est_erreur=True
                )
                continue
            ok, msg, _ = comptabiliser_echeances_echues(ex_actif)
            afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        # --- ACTIONS PANNEAU BAS (ÉCHÉANCIER) ---
        elif panneau_actif == 1 and key in (ord("j"), ord("J")) and echeances:
            ec_sel = echeances[idx_ech]
            if ec_sel["statut"] == "COMPTABILISEE":
                afficher_message_bas(
                    stdscr,
                    h,
                    "Échéance déjà comptabilisée au journal (modification verrouillée).",
                    est_erreur=True,
                )
                continue
            lignes_ech = obtenir_lignes_echeance(ec_sel["id_echeance"])
            res_j = _editeur_mode_journal(
                stdscr,
                draw_header_fn,
                f"ÉCHÉANCE {ec_sel['mois']:02d}/{ec_sel['annee']} — MODE JOURNAL",
                ex_actif,
                lignes_initiales=lignes_ech,
                date_initiale=ec_sel["date_echeance"],
                libelle_initial=ec_sel["libelle"],
                editer_entete=True,
                autoriser_zero=True,
            )
            if res_j is not None:
                ok, msg = modifier_echeance(
                    id_echeance=ec_sel["id_echeance"],
                    date_echeance=res_j["date_echeance"],
                    libelle=res_j["libelle"],
                    montant=0.0,
                    compte_debit=ec_sel["compte_debit"],
                    compte_credit=ec_sel["compte_credit"],
                    lignes=res_j["lignes"],
                )
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        elif panneau_actif == 1 and key in (ord("m"), ord("M"), 10) and echeances:
            ec_sel = echeances[idx_ech]
            if ec_sel["statut"] == "COMPTABILISEE":
                afficher_message_bas(
                    stdscr,
                    h,
                    "Échéance déjà comptabilisée au journal (modification verrouillée).",
                    est_erreur=True,
                )
                continue

            if ec_sel.get("est_multi"):
                lignes_ech = obtenir_lignes_echeance(ec_sel["id_echeance"])
                res_j = _editeur_mode_journal(
                    stdscr,
                    draw_header_fn,
                    f"ÉCHÉANCE {ec_sel['mois']:02d}/{ec_sel['annee']} — MODE JOURNAL",
                    ex_actif,
                    lignes_initiales=lignes_ech,
                    date_initiale=ec_sel["date_echeance"],
                    libelle_initial=ec_sel["libelle"],
                    editer_entete=True,
                    autoriser_zero=True,
                )
                if res_j is not None:
                    ok, msg = modifier_echeance(
                        id_echeance=ec_sel["id_echeance"],
                        date_echeance=res_j["date_echeance"],
                        libelle=res_j["libelle"],
                        montant=0.0,
                        compte_debit=ec_sel["compte_debit"],
                        compte_credit=ec_sel["compte_credit"],
                        lignes=res_j["lignes"],
                    )
                    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            else:
                res_e = _formulaire_edition_echeance(stdscr, draw_header_fn, ec_sel)
                if res_e is not None:
                    if res_e.get("bascule_journal"):
                        try:
                            m_tmp = float(res_e["montant"] or 0.0)
                        except ValueError:
                            m_tmp = float(ec_sel["montant"])
                        lignes_init = [
                            {"id_compte": res_e["compte_debit"], "debit": m_tmp, "credit": 0.0},
                            {"id_compte": res_e["compte_credit"], "debit": 0.0, "credit": m_tmp},
                        ]
                        res_j = _editeur_mode_journal(
                            stdscr,
                            draw_header_fn,
                            f"ÉCHÉANCE {ec_sel['mois']:02d}/{ec_sel['annee']} — MODE JOURNAL",
                            ex_actif,
                            lignes_initiales=lignes_init,
                            date_initiale=res_e["date_echeance"],
                            libelle_initial=res_e["libelle"],
                            editer_entete=True,
                            autoriser_zero=True,
                        )
                        if res_j is not None:
                            ok, msg = modifier_echeance(
                                id_echeance=ec_sel["id_echeance"],
                                date_echeance=res_j["date_echeance"],
                                libelle=res_j["libelle"],
                                montant=0.0,
                                compte_debit=ec_sel["compte_debit"],
                                compte_credit=ec_sel["compte_credit"],
                                lignes=res_j["lignes"],
                            )
                            afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                    else:
                        ok, msg = modifier_echeance(
                            id_echeance=ec_sel["id_echeance"],
                            date_echeance=res_e["date_echeance"],
                            libelle=res_e["libelle"],
                            montant=res_e["montant"],
                            compte_debit=res_e["compte_debit"],
                            compte_credit=res_e["compte_credit"],
                        )
                        afficher_message_bas(stdscr, h, msg, est_erreur=not ok)

        elif panneau_actif == 1 and key == ord("0") and echeances:
            ec_sel = echeances[idx_ech]
            if ec_sel["statut"] == "COMPTABILISEE":
                afficher_message_bas(
                    stdscr,
                    h,
                    "Échéance déjà comptabilisée au journal.",
                    est_erreur=True,
                )
                continue
            ok, msg = modifier_echeance(
                id_echeance=ec_sel["id_echeance"],
                date_echeance=ec_sel["date_echeance"],
                libelle=ec_sel["libelle"],
                montant=0.0,
                compte_debit=ec_sel["compte_debit"],
                compte_credit=ec_sel["compte_credit"],
            )
            afficher_message_bas(
                stdscr,
                h,
                "Mois neutralisé à 0.00 EUR." if ok else msg,
                est_erreur=not ok,
            )

        elif panneau_actif == 1 and key in (ord("e"), ord("E")) and echeances:
            ec_sel = echeances[idx_ech]
            ok, msg, _ = comptabiliser_echeance(ec_sel["id_echeance"])
            afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
