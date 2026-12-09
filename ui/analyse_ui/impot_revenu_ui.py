"""Écran Curses (code IMP) de suivi de l'impôt sur le revenu (Menu 3.6)."""

from __future__ import annotations

import curses
from decimal import Decimal

import core.session as session
from modules.analyse.impot_revenu_data import (
    ajouter_deduction_ir,
    calculer_synthese_impot_revenu,
    enregistrer_ligne_paie_fiscale,
    rechercher_ecritures_pour_ir,
    sauvegarder_parametres_ir_xml,
    supprimer_deduction_ir,
    supprimer_ligne_paie_fiscale,
)
from modules.comptabilite.paie_data import NUM_VERS_MOIS_FR
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import (
    afficher_message_bas,
    confirmer_action_popup,
    safe_addstr,
    saisir_texte_utf8,
)
from utils.montants import ZERO_DECIMAL, arrondir_decimal


def _popup_saisir_paie_fiscale(stdscr, annee: int) -> tuple[bool, str] | None:
    """Formulaire pop-up pour ajouter/corriger un mois de revenu imposable / PAS."""
    h, w = stdscr.getmaxyx()
    h_p, w_p = 14, min(68, max(50, w - 6))
    win = curses.newwin(h_p, w_p, max(2, (h - h_p) // 2), max(2, (w - w_p) // 2))
    win.keypad(True)

    dt_j = session.obtenir_date_du_jour()
    vals = {
        "mois": str(dt_j.month if dt_j.year == annee else 1),
        "agent": "",
        "imposable": "",
        "pas": "",
        "cumul_an": "",
    }
    champs = [
        ("mois", "Mois (1 à 12)                   : ", 2),
        ("agent", "Agent / Déclarant               : ", 28),
        ("imposable", "Montant imposable du mois (€)   : ", 12),
        ("pas", "PAS prélevé du mois (€)         : ", 12),
        ("cumul_an", "Cumul imposable année PDF (opt) : ", 12),
    ]
    idx = 0
    msg = ""

    while True:
        win.erase()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" SAISIE PAIE FISCALE ({annee}) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        for i, (cle, lbl, _) in enumerate(champs):
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if i == idx
                else curses.color_pair(1)
            )
            safe_addstr(win, 2 + i, 2, f"{lbl}{vals[cle]}"[: w_p - 4], attr)

        if msg:
            safe_addstr(
                win, h_p - 4, 2, f" {msg} "[: w_p - 4], curses.color_pair(5) | curses.A_BOLD
            )
        safe_addstr(
            win,
            h_p - 2,
            2,
            "[ENTRÉE] Éditer  [↑/↓] Naviguer  [V/F10] Enregistrer  [ÉCHAP] Annuler"[
                : w_p - 4
            ],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        msg = ""
        if k == 27:
            return None
        elif k == curses.KEY_UP and idx > 0:
            idx -= 1
        elif k == curses.KEY_DOWN and idx < len(champs) - 1:
            idx += 1
        elif k in (ord("v"), ord("V"), curses.KEY_F10):
            ok, m = enregistrer_ligne_paie_fiscale(
                annee=annee,
                mois=vals["mois"],
                agent=vals["agent"],
                montant_imposable_mois=vals["imposable"].replace(",", ".").replace(" ", "") or "0",
                pas_preleve=vals["pas"].replace(",", ".").replace(" ", "") or "0",
                montant_imposable_annee=vals["cumul_an"].replace(",", ".").replace(" ", "") or None,
                source="MANUEL",
            )
            if ok:
                return True, m
            msg = m
        elif k in (10, 13, curses.KEY_ENTER):
            cle, lbl, max_l = champs[idx]
            s = saisir_texte_utf8(
                win,
                2 + idx,
                2 + len(lbl),
                largeur=min(max_l, w_p - len(lbl) - 5),
                valeur_init=vals[cle],
                retourner_none_si_echap=True,
            )
            if s is not None:
                vals[cle] = s.strip()
                if idx < len(champs) - 1:
                    idx += 1


def _popup_selectionner_ecriture_et_ajouter_deduction(
    stdscr, draw_header_fn, annee: int, types_avantages: list[dict]
) -> tuple[bool, str] | None:
    """Sélectionne une écriture du Journal puis configure le pourcentage et le type d'avantage fiscal."""
    filtre = ""
    idx_ec = 0
    scroll_ec = 0
    ec_choisie = None

    while True:
        ecritures = rechercher_ecritures_pour_ir(annee, filtre=filtre, limite=120)
        if ecritures:
            idx_ec = max(0, min(idx_ec, len(ecritures) - 1))
        else:
            idx_ec = 0

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "IMP", f"RATTACHER UNE ÉCRITURE COMPTABLE À L'IMPÔT ({annee})"
        )
        safe_addstr(
            stdscr,
            4,
            2,
            f"Filtre (libellé/compte) : {filtre or '(aucun — [F] pour filtrer)'}",
            curses.color_pair(3) | curses.A_BOLD,
        )

        h_box = max(8, h - 9)
        win = stdscr.subwin(h_box, max(44, w - 4), 5, 2)
        win.box()
        ent = f"{'DATE':<11} {'N°':>5} {'COMPTE':<7} {'LIBELLÉ':<44} {'MONTANT (€)':>12}"
        safe_addstr(win, 1, 2, ent[: max(1, w - 8)], curses.color_pair(3) | curses.A_BOLD)

        vis = max(1, h_box - 3)
        if idx_ec < scroll_ec:
            scroll_ec = idx_ec
        elif idx_ec >= scroll_ec + vis:
            scroll_ec = idx_ec - vis + 1

        if not ecritures:
            safe_addstr(win, 3, 2, "(Aucune écriture trouvée)", curses.color_pair(4))
        else:
            for i in range(vis):
                pos = scroll_ec + i
                if pos >= len(ecritures):
                    break
                ec = ecritures[pos]
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if pos == idx_ec
                    else curses.color_pair(1)
                )
                l_txt = (
                    f"{ec['date_op']:<11} {ec['num_piece']:>5} {ec['id_compte']:<7} "
                    f"{ec['libelle_op'][:44]:<44} {ec['debit']:12.2f}"
                )
                safe_addstr(win, 2 + i, 2, l_txt[: max(1, w - 8)], attr)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            "[↑/↓] Choisir écriture   [ENTRÉE] Sélectionner   [F] Filtrer   [L] Saisie libre   [ÉCHAP/Q] Annuler"[
                : max(1, w - 4)
            ],
            curses.A_DIM,
        )
        win.refresh()
        stdscr.refresh()

        k = stdscr.getch()
        if k in (27, ord("q"), ord("Q")):
            return None
        elif k == curses.KEY_UP and idx_ec > 0:
            idx_ec -= 1
        elif k == curses.KEY_DOWN and idx_ec < len(ecritures) - 1:
            idx_ec += 1
        elif k in (ord("f"), ord("F")):
            s = saisir_texte_utf8(
                stdscr, 4, 28, largeur=30, valeur_init=filtre, retourner_none_si_echap=True
            )
            if s is not None:
                filtre = s.strip()
                idx_ec = 0
                scroll_ec = 0
        elif k in (ord("l"), ord("L")):
            ec_choisie = {
                "id_op": None,
                "id_compte": "",
                "date_op": session.obtenir_date_du_jour().strftime("%d/%m/%Y"),
                "libelle_op": "",
                "debit": 0.0,
            }
            break
        elif k in (10, 13, curses.KEY_ENTER) and ecritures:
            ec_choisie = ecritures[idx_ec]
            break

    # Étape 2 : Choix du préset / type d'avantage & pourcentage
    h, w = stdscr.getmaxyx()
    h_p, w_p = 16, min(74, max(54, w - 6))
    win2 = curses.newwin(h_p, w_p, max(2, (h - h_p) // 2), max(2, (w - w_p) // 2))
    win2.keypad(True)

    preset_idx = 0
    preset_def = (
        types_avantages[0]
        if types_avantages
        else {"type": "REDUCTION_IMPOT", "taux": Decimal("66"), "libelle": "Don (66 %)"}
    )
    type_av = preset_def["type"]
    taux_str = f"{preset_def['taux']:.0f}"
    lib_str = ec_choisie["libelle_op"] or preset_def["libelle"]
    mnt_str = f"{ec_choisie['debit']:.2f}" if ec_choisie["debit"] > 0 else ""
    com_str = ""

    champs2 = [
        ("preset", "Préset fiscal ([ESPACE] changer) : "),
        ("type", "Type ([ESPACE] Déduc / Réduc)    : "),
        ("taux", "Pourcentage autorisé (%)         : "),
        ("mnt", "Montant de base (€)              : "),
        ("lib", "Libellé                          : "),
        ("com", "Commentaire / justificatif       : "),
    ]
    idx2 = 0
    msg2 = ""

    while True:
        win2.erase()
        win2.box()
        safe_addstr(
            win2,
            0,
            2,
            " PARAMÉTRER LA DÉDUCTION / RÉDUCTION D'IMPÔT ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        ec_info = (
            f"Écriture : {ec_choisie['date_op']} | Compte {ec_choisie['id_compte']} | {ec_choisie['libelle_op'][:34]}"
            if ec_choisie["id_op"]
            else "Saisie libre (non liée à une écriture Journal)"
        )
        safe_addstr(win2, 1, 2, ec_info[: w_p - 4], curses.color_pair(4))

        vals_aff = {
            "preset": (
                types_avantages[preset_idx]["libelle"]
                if types_avantages
                else "(personnalisé)"
            ),
            "type": (
                "RÉDUCTION / CRÉDIT D'IMPÔT"
                if type_av == "REDUCTION_IMPOT"
                else "DÉDUCTION DU REVENU IMPOSABLE"
            ),
            "taux": f"{taux_str} %",
            "mnt": f"{mnt_str} €",
            "lib": lib_str,
            "com": com_str,
        }
        for i, (cle, lbl) in enumerate(champs2):
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if i == idx2
                else curses.color_pair(1)
            )
            safe_addstr(win2, 3 + i, 2, f"{lbl}{vals_aff[cle]}"[: w_p - 4], attr)

        # Prévisualisation montant avantage
        try:
            b_d = arrondir_decimal(mnt_str.replace(",", ".") or "0")
            t_d = arrondir_decimal(taux_str.replace(",", ".") or "0")
            av_prev = arrondir_decimal(b_d * t_d / Decimal("100"))
            safe_addstr(
                win2,
                10,
                2,
                f"Montant retenu : {b_d:.2f} € × {t_d:.0f} % = {av_prev:.2f} €"[: w_p - 4],
                curses.color_pair(6) | curses.A_BOLD,
            )
        except Exception:
            pass

        if msg2:
            safe_addstr(
                win2, h_p - 4, 2, f" {msg2} "[: w_p - 4], curses.color_pair(5) | curses.A_BOLD
            )
        safe_addstr(
            win2,
            h_p - 2,
            2,
            "[ENTRÉE] Éditer  [ESPACE] Changer  [V/F10] Enregistrer  [ÉCHAP] Annuler"[
                : w_p - 4
            ],
            curses.A_DIM,
        )
        win2.refresh()

        k = win2.getch()
        msg2 = ""
        if k == 27:
            return None
        elif k == curses.KEY_UP and idx2 > 0:
            idx2 -= 1
        elif k == curses.KEY_DOWN and idx2 < len(champs2) - 1:
            idx2 += 1
        elif k == ord(" "):
            cle = champs2[idx2][0]
            if cle == "preset" and types_avantages:
                preset_idx = (preset_idx + 1) % len(types_avantages)
                pr = types_avantages[preset_idx]
                type_av = pr["type"]
                taux_str = f"{pr['taux']:.0f}"
                if not ec_choisie["libelle_op"]:
                    lib_str = pr["libelle"]
            elif cle == "type":
                type_av = (
                    "DEDUCTION_REVENU"
                    if type_av == "REDUCTION_IMPOT"
                    else "REDUCTION_IMPOT"
                )
        elif k in (ord("v"), ord("V"), curses.KEY_F10):
            ok, m, _ = ajouter_deduction_ir(
                annee=annee,
                libelle=lib_str,
                type_avantage=type_av,
                montant_base=mnt_str.replace(",", ".").replace(" ", "") or "0",
                taux_pct=taux_str.replace(",", ".").replace(" ", "") or "0",
                id_op=ec_choisie["id_op"],
                id_compte=ec_choisie["id_compte"],
                date_op=ec_choisie["date_op"],
                commentaire=com_str,
            )
            if ok:
                return True, m
            msg2 = m
        elif k in (10, 13, curses.KEY_ENTER):
            cle, lbl = champs2[idx2]
            if cle in ("preset", "type"):
                # Même comportement qu'Espace
                if cle == "preset" and types_avantages:
                    preset_idx = (preset_idx + 1) % len(types_avantages)
                    pr = types_avantages[preset_idx]
                    type_av = pr["type"]
                    taux_str = f"{pr['taux']:.0f}"
                else:
                    type_av = (
                        "DEDUCTION_REVENU"
                        if type_av == "REDUCTION_IMPOT"
                        else "REDUCTION_IMPOT"
                    )
            else:
                init_v = {"taux": taux_str, "mnt": mnt_str, "lib": lib_str, "com": com_str}[cle]
                s = saisir_texte_utf8(
                    win2,
                    3 + idx2,
                    2 + len(lbl),
                    largeur=min(32, w_p - len(lbl) - 5),
                    valeur_init=init_v,
                    retourner_none_si_echap=True,
                )
                if s is not None:
                    if cle == "taux":
                        taux_str = s.strip()
                    elif cle == "mnt":
                        mnt_str = s.strip()
                    elif cle == "lib":
                        lib_str = s.strip()
                    elif cle == "com":
                        com_str = s.strip()
                    if idx2 < len(champs2) - 1:
                        idx2 += 1


def _popup_parametres_fiscaux(stdscr, params_actuels: dict) -> tuple[bool, str] | None:
    """Édite les paramètres fiscaux du foyer (config/impot_revenu.xml)."""
    h, w = stdscr.getmaxyx()
    h_p, w_p = 15, min(70, max(52, w - 6))
    win = curses.newwin(h_p, w_p, max(2, (h - h_p) // 2), max(2, (w - w_p) // 2))
    win.keypad(True)

    vals = {
        "nb_parts": str(params_actuels["nb_parts"]),
        "abattement_10pct": "1" if params_actuels["abattement_10pct"] else "0",
        "frais_reels": str(params_actuels["frais_reels"]),
        "plafond_pension_enfant": str(params_actuels["plafond_pension_enfant"]),
        "annee_bareme": str(params_actuels["annee_bareme"]),
        "revenus_annee": str(params_actuels["revenus_annee"]),
    }
    champs = [
        ("nb_parts", "Nombre de parts fiscales (ex. 2.0)         : "),
        ("abattement_10pct", "Abattement 10 % (1=Oui, 0=Frais réels)     : "),
        ("frais_reels", "Frais réels annuels (€, si 0 ci-dessus)    : "),
        ("plafond_pension_enfant", "Plafond pension/enfant (€, 0=illimité)     : "),
        ("annee_bareme", "Année du barème (ex. 2027)                 : "),
        ("revenus_annee", "Année des revenus couverts (ex. 2026)      : "),
    ]
    idx = 0
    msg = ""

    while True:
        win.erase()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " PARAMÈTRES FISCAUX (config/impot_revenu.xml) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        for i, (cle, lbl) in enumerate(champs):
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if i == idx
                else curses.color_pair(1)
            )
            safe_addstr(win, 2 + i, 2, f"{lbl}{vals[cle]}"[: w_p - 4], attr)

        safe_addstr(
            win,
            9,
            2,
            "Astuce : les tranches du barème sont modifiables dans config/impot_revenu.xml."[: w_p - 4],
            curses.color_pair(4),
        )
        if msg:
            safe_addstr(
                win, h_p - 4, 2, f" {msg} "[: w_p - 4], curses.color_pair(5) | curses.A_BOLD
            )
        safe_addstr(
            win,
            h_p - 2,
            2,
            "[ENTRÉE] Éditer  [V/F10] Sauvegarder XML  [ÉCHAP] Annuler"[: w_p - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        msg = ""
        if k == 27:
            return None
        elif k == curses.KEY_UP and idx > 0:
            idx -= 1
        elif k == curses.KEY_DOWN and idx < len(champs) - 1:
            idx += 1
        elif k in (ord("v"), ord("V"), curses.KEY_F10):
            try:
                maj = {
                    "nb_parts": arrondir_decimal(vals["nb_parts"].replace(",", ".")),
                    "abattement_10pct": vals["abattement_10pct"].strip() in ("1", "oui", "OUI", "true"),
                    "frais_reels": arrondir_decimal(vals["frais_reels"].replace(",", ".") or "0"),
                    "plafond_pension_enfant": arrondir_decimal(
                        vals["plafond_pension_enfant"].replace(",", ".") or "0"
                    ),
                    "annee_bareme": int(vals["annee_bareme"].strip()),
                    "revenus_annee": int(vals["revenus_annee"].strip()),
                }
            except Exception as exc:
                msg = f"Valeur invalide : {exc}"
                continue
            return sauvegarder_parametres_ir_xml(maj)
        elif k in (10, 13, curses.KEY_ENTER):
            cle, lbl = champs[idx]
            s = saisir_texte_utf8(
                win,
                2 + idx,
                2 + len(lbl),
                largeur=12,
                valeur_init=vals[cle],
                retourner_none_si_echap=True,
            )
            if s is not None:
                vals[cle] = s.strip()
                if idx < len(champs) - 1:
                    idx += 1


def afficher_suivi_impot_revenu(stdscr, draw_header_fn):
    """Écran principal de suivi de l'impôt sur le revenu (Menu 3.6 - code IMP)."""
    ex_actif = session.obtenir_exercice_actif()
    onglet = 0  # 0 = Paies fiscales, 1 = Pensions 6511x, 2 = Autres déductions & Réductions
    idx_sel = 0
    scroll = 0

    while True:
        synth = calculer_synthese_impot_revenu(annee=ex_actif)
        cfg = synth["config"]
        params = cfg["parametres"]

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "IMP", f"SUIVI DE L'IMPÔT SUR LE REVENU — EXERCICE {ex_actif}"
        )

        y_cur = 4
        # Bandeau de rappel barème XML si obsolète
        if synth["alerte_bareme"]:
            safe_addstr(
                stdscr,
                y_cur,
                2,
                f" ⚠ {synth['alerte_bareme']} "[: max(1, w - 4)],
                curses.color_pair(4) | curses.A_BOLD,
            )
            y_cur += 1

        # --- CADRE HAUT : SYNTHÈSE FISCALE DU FOYER ---
        h_syn = 9
        win_s = stdscr.subwin(h_syn, max(50, w - 4), y_cur, 2)
        win_s.box()
        safe_addstr(
            win_s,
            0,
            2,
            f" SYNTHÈSE FISCALE {ex_actif} (Barème {params['annee_bareme']} | {synth['nb_parts']} parts | TMI {synth['tmi_pct']:.0f}%) "[
                : max(1, w - 8)
            ],
            curses.color_pair(3) | curses.A_BOLD,
        )

        lignes_gauche = [
            (1, "Revenu imposable brut (paies)", synth["revenu_imposable_brut"], curses.color_pair(1)),
            (2, f"- {synth['mode_frais']}", synth["abattement_frais"], curses.color_pair(1)),
            (3, f"- Pensions ({params['prefixe_pensions']}x déduct.)", synth["pensions"]["total_deductible"], curses.color_pair(1)),
            (4, "- Autres déductions revenu", synth["autres_deductions_revenu"], curses.color_pair(1)),
            (6, "= REVENU NET IMPOSABLE", synth["revenu_net_imposable"], curses.color_pair(4) | curses.A_BOLD),
        ]
        for y_l, lbl_g, val_g, attr_g in lignes_gauche:
            safe_addstr(
                win_s,
                y_l,
                2,
                f"{lbl_g:<30} : {val_g:10.2f} €",
                attr_g,
            )

        col_d = max(49, min(56, (w - 6) // 2))
        largeur_d = max(1, (w - 4) - col_d - 2)
        if largeur_d >= 36:
            solde = synth["solde_estime"]
            lbl_solde = (
                "SOLDE ESTIMÉ À PAYER"
                if solde > ZERO_DECIMAL
                else "REMBOURSEMENT ESTIMÉ"
            )
            attr_solde = (
                curses.color_pair(7) | curses.A_BOLD
                if solde > ZERO_DECIMAL
                else curses.color_pair(6) | curses.A_BOLD
            )
            lignes_droite = [
                (1, "Impôt brut estimé (barème)", synth["impot_brut"], curses.color_pair(1)),
                (2, "- Réductions/Crédits (dons)", synth["reductions_impot"], curses.color_pair(6)),
                (3, "= Impôt net estimé", synth["impot_net"], curses.color_pair(4) | curses.A_BOLD),
                (4, f"- PAS déjà prélevé ({params['compte_pas']})", synth["pas_retenu"], curses.color_pair(1)),
                (6, lbl_solde, abs(solde), attr_solde),
            ]
            for y_l, lbl_d, val_d, attr_d in lignes_droite:
                safe_addstr(
                    win_s,
                    y_l,
                    col_d,
                    f"{lbl_d:<28} : {val_d:10.2f} €"[:largeur_d],
                    attr_d,
                )

        # --- CADRE BAS : 3 ONGLETS DÉTAILLÉS ---
        y_bas = y_cur + h_syn
        h_bas = max(8, h - y_bas - 3)
        win_b = stdscr.subwin(h_bas, max(50, w - 4), y_bas, 2)
        win_b.box()

        titres_onglets = [
            f"[1] Bulletins Paie ({len(synth['lignes_paie'])})",
            f"[2] Pensions {params['prefixe_pensions']}x ({len(synth['pensions']['details'])})",
            f"[3] Déductions & Dons ({len(synth['deductions'])})",
        ]
        x_t = 2
        for i, t_o in enumerate(titres_onglets):
            attr_o = (
                curses.color_pair(2) | curses.A_BOLD
                if i == onglet
                else curses.color_pair(3)
            )
            safe_addstr(win_b, 0, x_t, f" {t_o} ", attr_o)
            x_t += len(t_o) + 3

        vis = max(1, h_bas - 4)
        items = (
            synth["lignes_paie"]
            if onglet == 0
            else (synth["pensions"]["details"] if onglet == 1 else synth["deductions"])
        )
        if items:
            idx_sel = max(0, min(idx_sel, len(items) - 1))
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + vis:
                scroll = idx_sel - vis + 1
        else:
            idx_sel = 0
            scroll = 0

        if onglet == 0:
            ent = f"{'MOIS':<12} {'AGENT':<28} {'IMPOSABLE (€)':>14} {'PAS (€)':>11} {'CUMUL PDF':>13} {'SRC':<6}"
            safe_addstr(win_b, 1, 2, ent[: max(1, w - 8)], curses.color_pair(3) | curses.A_BOLD)
            if not items:
                safe_addstr(
                    win_b,
                    3,
                    2,
                    "Aucun bulletin enregistré. Importez un PDF dans Menu 4.1 [P] ou appuyez sur [A] ici.",
                    curses.color_pair(4),
                )
            else:
                for i in range(vis):
                    pos = scroll + i
                    if pos >= len(items):
                        break
                    it = items[pos]
                    attr = (
                        curses.color_pair(2) | curses.A_BOLD
                        if pos == idx_sel
                        else curses.color_pair(1)
                    )
                    m_lbl = f"{NUM_VERS_MOIS_FR.get(int(it['mois']), str(it['mois']))} {ex_actif}"
                    cum_s = (
                        f"{it['montant_imposable_annee']:13.2f}"
                        if it.get("montant_imposable_annee") is not None
                        else f"{'—':>13}"
                    )
                    l_t = (
                        f"{m_lbl[:12]:<12} {it['agent'][:28]:<28} "
                        f"{it['montant_imposable_mois']:14.2f} {it['pas_preleve']:11.2f} "
                        f"{cum_s} {it['source'][:6]:<6}"
                    )
                    safe_addstr(win_b, 2 + i, 2, l_t[: max(1, w - 8)], attr)

        elif onglet == 1:
            ent = f"{'COMPTE':<8} {'ENFANT / LIBELLÉ':<34} {'NB':>4} {'VERSÉ (€)':>13} {'DÉDUCTIBLE (€)':>15} {'PLAFOND':>11}"
            safe_addstr(win_b, 1, 2, ent[: max(1, w - 8)], curses.color_pair(3) | curses.A_BOLD)
            if not items:
                safe_addstr(
                    win_b,
                    3,
                    2,
                    f"Aucune écriture sur les comptes {params['prefixe_pensions']}x (les 6512x sont automatiquement exclus).",
                    curses.color_pair(4),
                )
            else:
                for i in range(vis):
                    pos = scroll + i
                    if pos >= len(items):
                        break
                    it = items[pos]
                    attr = (
                        curses.color_pair(2) | curses.A_BOLD
                        if pos == idx_sel
                        else curses.color_pair(1)
                    )
                    plaf_s = (
                        f"{it['plafond']:11.2f}" if it["plafond"] > ZERO_DECIMAL else f"{'Illimité':>11}"
                    )
                    l_t = (
                        f"{it['id_compte']:<8} {it['libelle'][:34]:<34} {it['nb_versements']:>4} "
                        f"{it['montant_verse']:13.2f} {it['montant_deductible']:15.2f} {plaf_s}"
                    )
                    safe_addstr(win_b, 2 + i, 2, l_t[: max(1, w - 8)], attr)

        else:
            ent = f"{'DATE':<11} {'CPT':<6} {'TYPE':<10} {'LIBELLÉ':<30} {'BASE (€)':>10} {'%':>5} {'AVANTAGE':>10}"
            safe_addstr(win_b, 1, 2, ent[: max(1, w - 8)], curses.color_pair(3) | curses.A_BOLD)
            if not items:
                safe_addstr(
                    win_b,
                    3,
                    2,
                    "Aucune déduction ou réduction (dons, garde...) enregistrée. Appuyez sur [A] pour rattacher une écriture.",
                    curses.color_pair(4),
                )
            else:
                for i in range(vis):
                    pos = scroll + i
                    if pos >= len(items):
                        break
                    it = items[pos]
                    attr = (
                        curses.color_pair(2) | curses.A_BOLD
                        if pos == idx_sel
                        else curses.color_pair(1)
                    )
                    t_short = "RÉDUC IR" if it["type_avantage"] == "REDUCTION_IMPOT" else "DÉDUC REV"
                    l_t = (
                        f"{(it['date_op'] or '—'):<11} {(it['id_compte'] or '—'):<6} {t_short:<10} "
                        f"{it['libelle'][:30]:<30} {it['montant_base']:10.2f} "
                        f"{it['taux_pct']:4.0f}% {it['montant_avantage']:10.2f}"
                    )
                    safe_addstr(win_b, 2 + i, 2, l_t[: max(1, w - 8)], attr)

        aide = (
            " [TAB/1/2/3] Onglets   [A] Ajouter   [S] Supprimer   "
            "[P] Paramètres & Barème XML   [F1] Aide   [Q] Retour"
        )
        safe_addstr(stdscr, h - 2, 2, aide[: max(1, w - 3)], curses.A_DIM)

        win_s.refresh()
        win_b.refresh()
        stdscr.refresh()

        k = stdscr.getch()
        if k in (27, ord("q"), ord("Q")):
            break
        elif k in (curses.KEY_F1, ord("?")):
            afficher_guide_utilisateur(stdscr, draw_header_fn, chapitre_initial="ANALYSE")
        elif k == 9:  # TAB
            onglet = (onglet + 1) % 3
            idx_sel = 0
            scroll = 0
        elif k == ord("1"):
            onglet, idx_sel, scroll = 0, 0, 0
        elif k == ord("2"):
            onglet, idx_sel, scroll = 1, 0, 0
        elif k == ord("3"):
            onglet, idx_sel, scroll = 2, 0, 0
        elif k == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif k == curses.KEY_DOWN and idx_sel < len(items) - 1:
            idx_sel += 1
        elif k in (ord("p"), ord("P")):
            res_p = _popup_parametres_fiscaux(stdscr, params)
            if res_p is not None:
                ok, msg = res_p
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif k in (ord("a"), ord("A")):
            if onglet == 0:
                res_a = _popup_saisir_paie_fiscale(stdscr, ex_actif)
                if res_a is not None:
                    ok, msg = res_a
                    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            elif onglet == 2:
                res_d = _popup_selectionner_ecriture_et_ajouter_deduction(
                    stdscr, draw_header_fn, ex_actif, cfg["types_avantages"]
                )
                if res_d is not None:
                    ok, msg = res_d
                    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            else:
                afficher_message_bas(
                    stdscr,
                    h,
                    f"Les pensions ({params['prefixe_pensions']}x) sont lues automatiquement depuis le Journal.",
                    est_erreur=False,
                )
        elif k in (ord("s"), ord("S")) and items:
            if onglet == 0:
                it = items[idx_sel]
                if confirmer_action_popup(
                    stdscr,
                    f"Supprimer la paie fiscale {it['mois']:02d}/{ex_actif} ({it['agent']}) ?",
                ):
                    ok, msg = supprimer_ligne_paie_fiscale(int(it["id_suivi"]))
                    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            elif onglet == 2:
                it = items[idx_sel]
                if confirmer_action_popup(
                    stdscr, f"Supprimer l'avantage fiscal '{it['libelle']}' ?"
                ):
                    ok, msg = supprimer_deduction_ir(int(it["id_deduction"]))
                    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
