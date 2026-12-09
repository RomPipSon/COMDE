# ==============================================================================
# FICHIER : ui/analyse_ui/budget_ui.py
# RÔLE    : Interfaces Curses (BUD) du Budget Prévisionnel & Suivi :
#           - Vue Suivi (Prévu vs Réalisé vs Écart vs %) sur toute période
#           - Éditeur du Budget Mensuel Type (mois=0) avec duplication sur 12 mois
#             et pré-remplissage depuis les abonnements actifs
#           - Vue 12 mois (Excédent / Équilibré / Déficit mois par mois + Tréso)
#           - Saisie / affinage par compte à 5 chiffres (périmètre XML financement)
# ==============================================================================
import curses
from decimal import Decimal
import time

import core.session as session
from modules.analyse.budget_data import (
    appliquer_equilibrage_budget,
    auditer_causes_desalignement_tresorerie,
    calculer_atterrissage_exercice,
    calculer_budget_pour_mois,
    calculer_decomposition_budget_periode,
    calculer_lissage_enveloppes_exercice,
    calculer_matrice_budget_12_mois,
    calculer_resume_revisions_budget,
    calculer_suivi_budget,
    calculer_synthese_12_mois,
    charger_ajustements_budget_mois,
    charger_budget_mois,
    charger_commentaires_budget,
    charger_echeances_abonnements_exercice,
    charger_impact_transferts_mois,
    charger_libelles_racines_exercice,
    charger_moyennes_realise_n_moins_1,
    charger_reports_budget_janvier,
    construire_lignes_vue_comptes_budget,
    controler_alignement_budget_tresorerie,
    creer_ajustement_budget,
    creer_transfert_budget,
    definir_commentaire_budget,
    definir_montant_budget,
    definir_report_budget_initial,
    dupliquer_modele_sur_exercice,
    exporter_matrice_budget_csv,
    lister_ajustements_budget,
    lister_comptes_eligibles_rubrique,
    lister_transferts_budget,
    obtenir_rubriques_budgetables,
    proposer_equilibrage_budget_periode,
    supprimer_ajustement_budget,
    supprimer_transfert_budget,
)
from ui.composants_ui import (
    afficher_message_bas,
    demander_periode_libre_popup,
    safe_addstr,
    saisir_texte_utf8,
)
from ui.comptabilite_ui.grand_livre import afficher_grand_livre
from utils.montants import ZERO_DECIMAL, arrondir_decimal
from utils.periodes import (
    mois_initial_pour_exercice,
    obtenir_bornes_periode,
    trimestre_initial_pour_exercice,
)


def _fmt_mnt(val: Decimal | float) -> str:
    v = float(val)
    if abs(v) < 0.005:
        v = 0.0
    return f"{v:,.2f} €".replace(",", " ")


def _fmt_ecart(val: Decimal | float) -> str:
    v = float(val)
    if abs(v) < 0.005:
        return "0.00 €"
    return f"{v:+,.2f} €".replace(",", " ")


def _fmt_pct(pct: float | None) -> str:
    if pct is None:
        return "   —  "
    return f"{pct:5.1f}%"


def _attr_statut(statut: str) -> int:
    """Retourne la couleur de police seule (sans surlignage) selon le statut d'équilibre."""
    if statut == "EXCÉDENT":
        return curses.color_pair(6) | curses.A_BOLD
    if statut == "DÉFICIT":
        return curses.color_pair(7) | curses.A_BOLD
    return curses.color_pair(3) | curses.A_BOLD


def _saisir_montant_popup(
    stdscr,
    titre: str,
    libelle_ligne: str,
    valeur_init: Decimal,
    info_sup: str = "",
) -> Decimal | None:
    """Pop-up simple de saisie d'un montant budgétaire >= 0 (complément hors abonnements)."""
    h, w = stdscr.getmaxyx()
    pop_h = 9 if info_sup else 8
    pop_w = min(74, max(48, w - 4))
    y0 = max(1, (h - pop_h) // 2)
    x0 = max(1, (w - pop_w) // 2)

    init_str = f"{float(valeur_init):.2f}" if valeur_init > ZERO_DECIMAL else ""
    msg_err = ""
    y_input = 5 if info_sup else 4
    y_err = 6 if info_sup else 5

    while True:
        win = curses.newwin(pop_h, pop_w, y0, x0)
        win.box()
        safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(4) | curses.A_BOLD)
        safe_addstr(win, 2, 2, libelle_ligne[: pop_w - 4], curses.A_BOLD)
        if info_sup:
            safe_addstr(win, 3, 2, info_sup[: pop_w - 4], curses.color_pair(3))
        prompt = "Hors abonnement (€, 0 = effacer) :" if info_sup else "Montant mensuel (€, 0 = effacer) :"
        safe_addstr(win, y_input, 2, prompt)
        safe_addstr(win, pop_h - 2, 2, "[ENTRÉE] Valider   [ÉCHAP] Annuler", curses.A_DIM)
        if msg_err:
            safe_addstr(win, y_err, 2, msg_err[: pop_w - 4], curses.color_pair(5) | curses.A_BOLD)
        win.refresh()

        res = saisir_texte_utf8(
            win,
            y_input,
            2 + len(prompt) + 1,
            14,
            valeur_init=init_str,
            filtre_chars="0123456789.,",
            retourner_none_si_echap=True,
        )
        if res is None:
            return None
        txt = res.replace(",", ".").strip()
        if not txt:
            return ZERO_DECIMAL
        try:
            val = arrondir_decimal(txt)
            if val < ZERO_DECIMAL:
                msg_err = "Le montant doit être positif ou nul."
                continue
            return val
        except Exception:
            msg_err = "Montant invalide (ex. 450 ou 125.50)."


def _saisir_montant_signe_popup(
    stdscr,
    titre: str,
    libelle_ligne: str,
    valeur_init: Decimal,
    info_sup: str = "",
) -> Decimal | None:
    """Pop-up de saisie d'un montant signé (+/- ou 0 pour effacer), utilisé pour les reports initiaux Janvier."""
    h, w = stdscr.getmaxyx()
    pop_h = 9 if info_sup else 8
    pop_w = min(74, max(50, w - 4))
    y0 = max(1, (h - pop_h) // 2)
    x0 = max(1, (w - pop_w) // 2)

    init_str = f"{float(valeur_init):+.2f}" if valeur_init != ZERO_DECIMAL else ""
    msg_err = ""
    y_input = 5 if info_sup else 4
    y_err = 6 if info_sup else 5

    while True:
        win = curses.newwin(pop_h, pop_w, y0, x0)
        win.box()
        safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(4) | curses.A_BOLD)
        safe_addstr(win, 2, 2, libelle_ligne[: pop_w - 4], curses.A_BOLD)
        if info_sup:
            safe_addstr(win, 3, 2, info_sup[: pop_w - 4], curses.color_pair(3))
        prompt = "Report (+/- €, 0 = effacer) :"
        safe_addstr(win, y_input, 2, prompt)
        safe_addstr(win, pop_h - 2, 2, "[ENTRÉE] Valider   [ÉCHAP] Annuler", curses.A_DIM)
        if msg_err:
            safe_addstr(win, y_err, 2, msg_err[: pop_w - 4], curses.color_pair(5) | curses.A_BOLD)
        win.refresh()

        res = saisir_texte_utf8(
            win,
            y_input,
            2 + len(prompt) + 1,
            15,
            valeur_init=init_str,
            filtre_chars="0123456789.,+-",
            retourner_none_si_echap=True,
        )
        if res is None:
            return None
        txt = res.replace(",", ".").strip()
        if not txt:
            return ZERO_DECIMAL
        try:
            return arrondir_decimal(txt)
        except Exception:
            msg_err = "Montant invalide (ex. +350, -80.50 ou 0)."


def _afficher_detail_echeancier_compte(
    stdscr,
    draw_header_fn,
    annee: int,
    id_rubrique: str,
    id_compte: str | None,
    libelle_cible: str,
):
    """Affiche le détail mois par mois (Jan → Déc) des échéanciers d'abonnements pour un compte ou une rubrique."""
    from utils.periodes import NOMS_MOIS_FR

    ech_data = charger_echeances_abonnements_exercice(annee)
    valeurs_mois = [ZERO_DECIMAL] * 12
    abos_par_mois: dict[int, list[dict]] = {m: [] for m in range(1, 13)}

    if id_compte:
        info = ech_data["details"].get((id_rubrique, id_compte))
        if info:
            valeurs_mois = list(info["valeurs_mois"])
            for m in range(1, 13):
                abos_par_mois[m] = list(info["abonnements_par_mois"].get(m, []))
        est_var = bool(info["est_variable"]) if info else False
    else:
        for (rid, cpt), info in ech_data["details"].items():
            if rid != id_rubrique:
                continue
            for idx in range(12):
                valeurs_mois[idx] = arrondir_decimal(valeurs_mois[idx] + info["valeurs_mois"][idx])
            for m in range(1, 13):
                for ab in info["abonnements_par_mois"].get(m, []):
                    abos_par_mois[m].append({**ab, "id_compte": cpt})
        est_var = len(set(valeurs_mois)) > 1

    tot_an = arrondir_decimal(sum(valeurs_mois, ZERO_DECIMAL))
    moy_m = arrondir_decimal(tot_an / Decimal("12"))
    idx_sel = 0

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        titre = (
            f"ÉCHÉANCIER ABONNEMENTS — [{id_compte}] ({annee})"
            if id_compte
            else f"ÉCHÉANCIER ABONNEMENTS — RUBRIQUE ({annee})"
        )
        draw_header_fn(stdscr, "BUD", titre)

        badge_var = "[VAR]" if est_var else "[FIXE]"
        safe_addstr(stdscr, 4, 2, f"Cible : {libelle_cible[: max(20, w - 12)]}", curses.color_pair(4) | curses.A_BOLD)
        safe_addstr(
            stdscr,
            5,
            2,
            f"Total annuel : {_fmt_mnt(tot_an)}  |  Moyenne / mois : {_fmt_mnt(moy_m)}  |  Profil : {badge_var}",
            curses.color_pair(3) | curses.A_BOLD,
        )

        y_hdr = 7
        larg_det = max(20, w - 34)
        hdr = f"  {'MOIS':<11} | {'ÉCHÉANCIERS':>13} | {'DÉTAIL DES ABONNEMENTS DU MOIS':<{larg_det}}"
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        for idx in range(12):
            y = y_hdr + 1 + idx
            if y >= h - 4:
                break
            m_num = idx + 1
            pref = "> " if idx == idx_sel else "  "
            val_m = valeurs_mois[idx]
            val_s = _fmt_mnt(val_m) if val_m != ZERO_DECIMAL else "—"
            abos_m = abos_par_mois.get(m_num, [])
            if not abos_m:
                det_s = "Aucune échéance"
            else:
                parts = []
                for ab in abos_m:
                    tag_st = "✓" if ab["statut"] == "COMPTABILISEE" else "…"
                    cpt_pref = f"[{ab['id_compte']}] " if "id_compte" in ab else ""
                    parts.append(f"{tag_st} {cpt_pref}{ab['libelle']} ({_fmt_mnt(ab['montant'])})")
                det_s = " ; ".join(parts)

            row_txt = f"{pref}{NOMS_MOIS_FR[idx]:<11} | {val_s:>13} | {det_s[:larg_det]:<{larg_det}}"
            if idx == idx_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif val_m != ZERO_DECIMAL:
                attr = curses.color_pair(1)
            else:
                attr = curses.A_DIM
            safe_addstr(stdscr, y, 2, row_txt, attr)

        safe_addstr(
            stdscr,
            h - 3,
            2,
            " Légende : ✓ = Échéance comptabilisée (figée)   … = Échéance à venir (synchronisée) ",
            curses.A_DIM,
        )
        safe_addstr(stdscr, h - 2, 2, " [↑/↓] Parcourir les mois   [Q / ESC / I] Retour ", curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), ord("i"), ord("I"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < 11:
            idx_sel += 1


def _afficher_popup_synthese_budget(stdscr, annee: int, mois: int):
    """Pop-up informatif temps réel : CAF nette et Trésorerie finale (période en cours & année 12 mois)."""
    h, w = stdscr.getmaxyx()
    bm = calculer_budget_pour_mois(annee, mois)
    synth = calculer_synthese_12_mois(annee)
    rev = calculer_resume_revisions_budget(annee)

    caf_brute_p = bm["valeurs"].get("caf_brute", ZERO_DECIMAL)
    caf_nette_p = bm["valeurs"].get("caf_nette", ZERO_DECIMAL)
    flux_p = bm["flux_prevu"]
    statut_p = bm["statut"]

    caf_nette_an = arrondir_decimal(
        sum((m["caf_nette"] for m in synth["mois"]), ZERO_DECIMAL)
    )
    treso_init = synth["treso_initiale"]
    flux_an = synth["total_flux"]
    statut_an = synth["statut_annuel"]
    treso_fin_an = synth["treso_finale_prevue"]
    treso_fin_mois = (
        synth["mois"][mois - 1]["treso_fin_mois"]
        if 1 <= mois <= 12 and len(synth["mois"]) >= mois
        else None
    )
    env_actives = bool(synth.get("enveloppes_actives"))
    m_synth = (
        synth["mois"][mois - 1]
        if 1 <= mois <= 12 and len(synth["mois"]) >= mois
        else None
    )
    details_env_significatifs = (
        [
            d
            for d in m_synth.get("details_enveloppes", [])
            if d["ajustement"] != ZERO_DECIMAL or d["manque"] > ZERO_DECIMAL
        ]
        if (env_actives and m_synth is not None)
        else []
    )
    lignes_env_extra = (1 if (env_actives and m_synth is not None) else 0) + min(
        3, len(details_env_significatifs)
    )

    pop_h = min(
        h - 2,
        (21 if treso_fin_mois is not None else 20)
        + lignes_env_extra
        + (5 if (env_actives and treso_fin_mois is not None) else (3 if env_actives else 0)),
    )
    pop_w = min(80, max(62, w - 4))
    y0 = max(1, (h - pop_h) // 2)
    x0 = max(1, (w - pop_w) // 2)

    def _attr_val(v: Decimal) -> int:
        if v < ZERO_DECIMAL:
            return curses.color_pair(7) | curses.A_BOLD
        if v > ZERO_DECIMAL:
            return curses.color_pair(6) | curses.A_BOLD
        return curses.color_pair(3) | curses.A_BOLD

    win = curses.newwin(pop_h, pop_w, y0, x0)
    win.box()
    safe_addstr(
        win,
        0,
        2,
        f" SYNTHÈSE BUDGET & TRÉSORERIE ({annee}) ",
        curses.color_pair(4) | curses.A_BOLD,
    )

    # Bloc 1 : Période éditée (Modèle type ou Mois 1..12)
    safe_addstr(
        win,
        2,
        2,
        f"1. PÉRIODE EN COURS — {bm['libelle_mois'].upper()}",
        curses.color_pair(3) | curses.A_BOLD | curses.A_UNDERLINE,
    )
    safe_addstr(win, 3, 4, f"CAF brute          : {_fmt_mnt(caf_brute_p):>14}")
    safe_addstr(win, 4, 4, "CAF nette          : ")
    safe_addstr(win, 4, 25, f"{_fmt_mnt(caf_nette_p):>14}", _attr_val(caf_nette_p))
    safe_addstr(win, 5, 4, "Flux prévu         : ")
    safe_addstr(
        win,
        5,
        25,
        f"{_fmt_ecart(flux_p):>14}  [{statut_p}]",
        _attr_statut(statut_p),
    )
    y_cur = 6
    if env_actives and m_synth is not None:
        flux_lib = m_synth["flux_libre"]
        stat_lib = m_synth["statut_libre"]
        ajust_e = m_synth["ajustement_enveloppes"]
        safe_addstr(win, y_cur, 4, "Flux libre (env.)  : ")
        safe_addstr(
            win,
            y_cur,
            25,
            f"{_fmt_ecart(flux_lib):>14}  [{stat_lib}] ({_fmt_ecart(ajust_e)} env.)",
            _attr_statut(stat_lib),
        )
        y_cur += 1
        for d_e in details_env_significatifs[:3]:
            if d_e["manque"] > ZERO_DECIMAL:
                txt_d = (
                    f"⚠ {d_e['compte']} {d_e['libelle'][:18]} : "
                    f"manque {_fmt_mnt(d_e['manque'])} (solde env. insuffisant)"
                )
                safe_addstr(win, y_cur, 6, txt_d[: pop_w - 8], curses.color_pair(7) | curses.A_BOLD)
            else:
                sens_d = "reprise" if d_e["ajustement"] > ZERO_DECIMAL else "provisionné"
                txt_d = (
                    f"• {d_e['compte']} {d_e['libelle'][:20]} : "
                    f"{_fmt_ecart(d_e['ajustement'])} ({sens_d}, solde fin {_fmt_mnt(d_e['solde_fin_mois'])})"
                )
                safe_addstr(win, y_cur, 6, txt_d[: pop_w - 8], curses.color_pair(4))
            y_cur += 1
    if treso_fin_mois is not None:
        safe_addstr(win, y_cur, 4, "Tréso fin de mois  : ")
        safe_addstr(
            win,
            y_cur,
            25,
            f"{_fmt_mnt(treso_fin_mois):>14}",
            _attr_val(treso_fin_mois),
        )
        y_cur += 1
        if env_actives and m_synth is not None and y_cur + 1 < pop_h - 8:
            t_cour = m_synth.get("treso_courant_fin_mois", treso_fin_mois)
            t_env = m_synth.get("treso_env_fin_mois", ZERO_DECIMAL)
            safe_addstr(win, y_cur, 6, "dont Courant (512/53) : ")
            safe_addstr(win, y_cur, 30, f"{_fmt_mnt(t_cour):>13}", _attr_val(t_cour))
            y_cur += 1
            safe_addstr(win, y_cur, 6, "dont Enveloppes 517   : ")
            safe_addstr(win, y_cur, 30, f"{_fmt_mnt(t_env):>13}", curses.color_pair(3))
            y_cur += 1
    y_b2 = y_cur + 1

    # Bloc 2 : Exercice complet (12 mois)
    safe_addstr(
        win,
        y_b2,
        2,
        f"2. PROJECTION EXERCICE COMPLET ({annee} — 12 MOIS)",
        curses.color_pair(3) | curses.A_BOLD | curses.A_UNDERLINE,
    )
    safe_addstr(win, y_b2 + 1, 4, "CAF nette annuelle : ")
    safe_addstr(
        win,
        y_b2 + 1,
        25,
        f"{_fmt_mnt(caf_nette_an):>14}",
        _attr_val(caf_nette_an),
    )
    safe_addstr(win, y_b2 + 2, 4, f"Tréso initiale [AN]: {_fmt_mnt(treso_init):>14}")
    safe_addstr(win, y_b2 + 3, 4, "Flux annuel prévu  : ")
    safe_addstr(
        win,
        y_b2 + 3,
        25,
        f"{_fmt_ecart(flux_an):>14}  [{statut_an}]",
        _attr_statut(statut_an),
    )
    safe_addstr(win, y_b2 + 4, 4, "Tréso finale 31/12 : ")
    safe_addstr(
        win,
        y_b2 + 4,
        25,
        f"{_fmt_mnt(treso_fin_an):>14}",
        _attr_val(treso_fin_an),
    )
    y_b3 = y_b2 + 6
    if env_actives and y_b2 + 6 < pop_h - 2:
        t_cour_f = synth.get("treso_courant_finale", treso_fin_an)
        t_env_f = synth.get("treso_env_finale", ZERO_DECIMAL)
        safe_addstr(win, y_b2 + 5, 6, "dont Courant (512/53) : ")
        safe_addstr(win, y_b2 + 5, 30, f"{_fmt_mnt(t_cour_f):>13}", _attr_val(t_cour_f))
        safe_addstr(win, y_b2 + 6, 6, "dont Enveloppes 517   : ")
        safe_addstr(win, y_b2 + 6, 30, f"{_fmt_mnt(t_env_f):>13}", curses.color_pair(3))
        y_b3 = y_b2 + 8
    if y_b3 + 3 < pop_h - 1:
        safe_addstr(
            win,
            y_b3,
            2,
            f"3. RÉVISIONS EN COURS D'ANNÉE ({rev['nb_ajustements']} ajust. ponctuel(s), {rev['nb_transferts']} transfert(s))",
            curses.color_pair(3) | curses.A_BOLD | curses.A_UNDERLINE,
        )
        safe_addstr(
            win,
            y_b3 + 1,
            4,
            f"Flux initial (avant ajust.) : {_fmt_ecart(rev['flux_initial_annuel']):>13}  →  Révisé : {_fmt_ecart(rev['flux_revise_annuel']):>13}",
        )
        safe_addstr(win, y_b3 + 2, 4, "Impact net des ajustements  : ")
        safe_addstr(
            win,
            y_b3 + 2,
            34,
            f"{_fmt_ecart(rev['impact_flux_ajustements']):>13}",
            _attr_val(rev["impact_flux_ajustements"]),
        )

    safe_addstr(win, pop_h - 2, 2, " [ENTRÉE / S / Q / ESC] Fermer ", curses.A_DIM)
    win.refresh()
    win.getch()


def _gerer_ajustements_ponctuels(
    stdscr,
    draw_header_fn,
    annee: int,
    mois: int,
    id_rubrique: str,
    id_compte: str,
    libelle_compte: str,
):
    """Écran d'historique et de saisie des ajustements budgétaires ponctuels (+/-) avec commentaire."""
    from utils.periodes import NOMS_MOIS_FR

    idx_sel = 0
    scroll = 0
    nom_m = NOMS_MOIS_FR[mois - 1]

    while True:
        h, w = stdscr.getmaxyx()
        ajusts = lister_ajustements_budget(
            annee, mois=mois, id_rubrique=id_rubrique, id_compte=id_compte
        )
        tot_net = arrondir_decimal(sum((a["montant"] for a in ajusts), ZERO_DECIMAL))

        stdscr.clear()
        draw_header_fn(
            stdscr, "BUD", f"AJUSTEMENTS PONCTUELS — {nom_m.upper()} {annee}"
        )
        safe_addstr(
            stdscr,
            4,
            2,
            f"Compte : [{id_compte}] {libelle_compte}   |   Total ponctuel ({nom_m}) : {_fmt_ecart(tot_net)}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            stdscr,
            5,
            2,
            "Les ajustements ponctuels (+/-) sont tracés par commentaire et jamais écrasés par [G].",
            curses.color_pair(3),
        )

        y_hdr = 7
        larg_motif = max(20, w - 34)
        hdr = f"  {'DATE':<10} | {'MONTANT':>13} | {'COMMENTAIRE / MOTIF':<{larg_motif}}"
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 5)
        if not ajusts:
            idx_sel, scroll = 0, 0
            safe_addstr(
                stdscr,
                y_hdr + 2,
                4,
                "Aucun ajustement ponctuel sur ce mois. Appuyez sur [N] pour en ajouter un.",
                curses.A_DIM,
            )
        else:
            if idx_sel >= len(ajusts):
                idx_sel = len(ajusts) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1
            for rel, aj in enumerate(ajusts[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_hdr + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                row_txt = (
                    f"{pref}{aj['date_ajustement']:<10} | {_fmt_ecart(aj['montant']):>13} | "
                    f"{(aj['motif'] or '(sans motif)')[:larg_motif]:<{larg_motif}}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if reel == idx_sel
                    else curses.color_pair(1)
                )
                safe_addstr(stdscr, y, 2, row_txt, attr)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Naviguer  [N] Nouvel ajustement (+/-)  [S] Supprimer  [Q / ESC / P] Retour ",
            curses.A_BOLD,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), ord("p"), ord("P"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(ajusts) - 1:
            idx_sel += 1
        elif key in (ord("n"), ord("N")):
            val = _saisir_montant_signe_popup(
                stdscr,
                f"AJUSTEMENT PONCTUEL ({nom_m.upper()} {annee})",
                f"[{id_compte}] {libelle_compte}",
                ZERO_DECIMAL,
                info_sup="Montant positif (+ hausse / prime) ou négatif (- baisse ponctuelle)",
            )
            if val is None or val == ZERO_DECIMAL:
                continue
            pop_w = min(72, max(48, w - 4))
            win = curses.newwin(7, pop_w, max(1, (h - 7) // 2), max(1, (w - pop_w) // 2))
            win.box()
            safe_addstr(win, 0, 2, " COMMENTAIRE / MOTIF DE L'AJUSTEMENT ", curses.color_pair(4) | curses.A_BOLD)
            safe_addstr(win, 2, 2, f"Ajustement de {_fmt_ecart(val)} sur [{id_compte}] ({nom_m})")
            safe_addstr(win, 4, 2, "Motif :")
            win.refresh()
            motif = saisir_texte_utf8(
                win, 4, 10, pop_w - 14, valeur_init="", retourner_none_si_echap=True
            )
            if motif is None:
                continue
            ok, msg = creer_ajustement_budget(
                annee, mois, id_rubrique, id_compte, val, motif=motif
            )
            afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif key in (ord("s"), ord("S")) and ajusts:
            aj_sel = ajusts[idx_sel]
            safe_addstr(
                stdscr,
                h - 1,
                2,
                f" Supprimer l'ajustement #{aj_sel['id_ajustement']} ({_fmt_ecart(aj_sel['montant'])}) ? [O] Oui / [N] Non ",
                curses.color_pair(4) | curses.A_REVERSE,
            )
            stdscr.refresh()
            if stdscr.getch() in (ord("o"), ord("O")):
                ok, msg = supprimer_ajustement_budget(aj_sel["id_ajustement"])
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


def _proposer_duplication_modele(stdscr, h: int, annee: int):
    """Propose les 3 modes de duplication des compléments du modèle type sur les 12 mois."""
    m_dep = mois_initial_pour_exercice(annee)
    nom_dep = MOIS_COURTS[m_dep - 1]
    safe_addstr(
        stdscr,
        h - 1,
        2,
        f" Dupliquer hors abonnement : [1] 12 mois (écrase) | [2] Restants ({nom_dep}→Déc) | [3] Cases vides | [Autre] Annul ",
        curses.color_pair(4) | curses.A_REVERSE,
    )
    stdscr.refresh()
    choix_dup = stdscr.getch()
    if choix_dup == ord("1"):
        ok, msg = dupliquer_modele_sur_exercice(annee, ecraser=True)
        afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
    elif choix_dup == ord("2"):
        ok, msg = dupliquer_modele_sur_exercice(
            annee, mois_cibles=list(range(m_dep, 13)), ecraser=True
        )
        afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
    elif choix_dup == ord("3"):
        ok, msg = dupliquer_modele_sur_exercice(annee, ecraser=False)
        afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


def _editer_comptes_rubrique_mois(
    stdscr, draw_header_fn, annee: int, mois: int, rubrique: dict, libelle_mois: str
):
    """Édite les compléments prévisionnels compte par compte (5 chiffres) en affichant la couche Échéanciers."""
    idx_sel = 0
    scroll = 0
    uniquement_non_nuls = False
    filtre_texte = ""
    mode_vue = "5C"  # "5C" -> "RACINES" -> "COMPLET"
    etat_avant_zoom = None  # Tuple (mode_vue, filtre_texte, idx_sel, scroll) avant zoom [ENTRÉE] sur une racine
    libelles_racines = charger_libelles_racines_exercice(annee)

    while True:
        h, w = stdscr.getmaxyx()
        eligibles = lister_comptes_eligibles_rubrique(annee, rubrique)
        budget_map = charger_budget_mois(annee, mois)
        ech_data = charger_echeances_abonnements_exercice(annee)
        if mois == 0:
            ech_map = {
                cle: info["moyenne_mensuelle"]
                for cle, info in ech_data["details"].items()
                if info["moyenne_mensuelle"] != ZERO_DECIMAL
            }
        else:
            ech_map = ech_data["par_mois"].get(int(mois), {})
        vars_map = {
            cle: bool(info["est_variable"]) for cle, info in ech_data["details"].items()
        }
        reports_map = charger_reports_budget_janvier(annee) if mois == 1 else {}
        ajust_map = charger_ajustements_budget_mois(annee, mois) if mois >= 1 else {}
        trf_map = charger_impact_transferts_mois(annee, mois) if mois >= 1 else {}
        comm_map = charger_commentaires_budget(annee)
        moy_n1_map = charger_moyennes_realise_n_moins_1(annee) if mois == 0 else {}
        a_n1 = mois == 0 and bool(moy_n1_map)
        a_reports = mois == 1

        items_5c_bruts = []
        total_rub = ZERO_DECIMAL
        total_ech_rub = ZERO_DECIMAL
        total_rep_rub = ZERO_DECIMAL
        for c in eligibles:
            cle = (rubrique["id"], c["id_compte"])
            saisi = budget_map.get(cle, ZERO_DECIMAL)
            ech_v = ech_map.get(cle, ZERO_DECIMAL)
            est_var = vars_map.get(cle, False)
            rep = reports_map.get(cle, ZERO_DECIMAL)
            aju = ajust_map.get(cle, ZERO_DECIMAL)
            trf = trf_map.get(cle, ZERO_DECIMAL)
            ponct = arrondir_decimal(aju + trf)
            tot_c = arrondir_decimal(saisi + ech_v + rep + ponct)
            comm_c = comm_map.get(c["id_compte"], "")
            total_rub = arrondir_decimal(total_rub + tot_c)
            total_ech_rub = arrondir_decimal(total_ech_rub + ech_v)
            total_rep_rub = arrondir_decimal(total_rep_rub + rep)
            items_5c_bruts.append(
                {
                    "id_compte": c["id_compte"],
                    "libelle": c["libelle"],
                    "ech": ech_v,
                    "est_var": est_var,
                    "saisi": saisi,
                    "ajust": aju,
                    "trf": trf,
                    "ponct": ponct,
                    "report": rep,
                    "moy_n1": moy_n1_map.get(cle, ZERO_DECIMAL),
                    "montant": tot_c,
                    "commentaire": comm_c,
                }
            )

        items = construire_lignes_vue_comptes_budget(
            items_5c_bruts,
            libelles_racines,
            mode_vue=mode_vue,
            uniquement_non_nuls=uniquement_non_nuls,
            filtre_texte=filtre_texte,
        )

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", f"SAISIE PAR COMPTE — {libelle_mois.upper()}")
        txt_tot_rub = (
            f"Rubrique : {rubrique['libelle']}   |   Total : {_fmt_mnt(total_rub)} "
            f"(Abonn. : {_fmt_mnt(total_ech_rub)})"
        )
        if a_reports and total_rep_rub != ZERO_DECIMAL:
            txt_tot_rub += f"  (Report N-1 : {_fmt_ecart(total_rep_rub)})"
        safe_addstr(stdscr, 4, 2, txt_tot_rub, curses.color_pair(4) | curses.A_BOLD)
        lbl_vue = {
            "5C": "Imputables (5c)",
            "RACINES": "Racines",
            "COMPLET": "Complet (Rac.+5c)",
        }[mode_vue]
        filtre_txt = f"Vue : {lbl_vue}"
        if uniquement_non_nuls:
            filtre_txt += " [Non nuls]"
        if filtre_texte:
            filtre_txt += f" | Filtre : '{filtre_texte}'"
        txt_aff = f"{filtre_txt} ({len(items)})"
        safe_addstr(stdscr, 5, 2, txt_aff, curses.A_DIM)

        # Mini-rappel temps réel CAF nette & Trésorerie finale sur la ligne 5
        bm_cour = calculer_budget_pour_mois(annee, mois)
        synth_an = calculer_synthese_12_mois(annee)
        caf_n_cour = bm_cour["valeurs"].get("caf_nette", ZERO_DECIMAL)
        if 1 <= mois <= 12 and len(synth_an["mois"]) >= mois:
            lbl_tr = "Tréso fin mois"
            val_tr = synth_an["mois"][mois - 1]["treso_fin_mois"]
        else:
            lbl_tr = "Tréso 31/12"
            val_tr = synth_an["treso_finale_prevue"]
        x_kpi = 2 + len(txt_aff) + 3
        if x_kpi + 42 < w:
            safe_addstr(stdscr, 5, x_kpi, "|  CAF nette : ", curses.A_DIM)
            x_kpi += 15
            txt_caf = _fmt_mnt(caf_n_cour)
            attr_caf = (
                curses.color_pair(7) | curses.A_BOLD
                if caf_n_cour < ZERO_DECIMAL
                else curses.color_pair(6) | curses.A_BOLD
            )
            safe_addstr(stdscr, 5, x_kpi, txt_caf, attr_caf)
            x_kpi += len(txt_caf)
            lbl_tr_full = f"  |  {lbl_tr} : "
            safe_addstr(stdscr, 5, x_kpi, lbl_tr_full, curses.A_DIM)
            x_kpi += len(lbl_tr_full)
            attr_tr = (
                curses.color_pair(7) | curses.A_BOLD
                if val_tr < ZERO_DECIMAL
                else curses.color_pair(6) | curses.A_BOLD
            )
            safe_addstr(stdscr, 5, x_kpi, _fmt_mnt(val_tr), attr_tr)

        y_hdr = 7
        lbl_abo_hdr = "ABONN. (MOY/M)" if mois == 0 else "ABONN. (AUTO)"
        if a_reports:
            larg_lib = min(22, max(12, w - 102))
            hdr_cpts = (
                f"  {'COMPTE':<7} | {'LIBELLÉ COMPTE':<{larg_lib}} | "
                f"{'ABONN.':>10} | {'HORS AB.':>10} | {'AJUST.':>10} | {'TRANSF.':>10} | {'REP. N-1':>10} | {'TOTAL JANV.':>11}"
            )
        elif mois >= 1:
            larg_lib = min(30, max(14, w - 91))
            hdr_cpts = (
                f"  {'COMPTE':<7} | {'LIBELLÉ COMPTE':<{larg_lib}} | "
                f"{'ABONN.':>11} | {'HORS ABONN.':>11} | {'AJUST.':>11} | {'TRANSF.':>11} | {'TOTAL PRÉVU':>11}"
            )
        elif a_n1:
            larg_lib = min(30, max(16, w - 82))
            hdr_cpts = (
                f"  {'COMPTE':<7} | {'LIBELLÉ COMPTE':<{larg_lib}} | "
                f"{'RÉAL. N-1/M':>12} | {lbl_abo_hdr:>16} | {'HORS ABONN.':>12} | {'TOTAL PRÉVU':>13}"
            )
        else:
            larg_lib = min(40, max(20, w - 67))
            hdr_cpts = (
                f"  {'COMPTE':<7} | {'LIBELLÉ COMPTE':<{larg_lib}} | "
                f"{lbl_abo_hdr:>16} | {'HORS ABONN.':>12} | {'TOTAL PRÉVU':>13}"
            )
        safe_addstr(stdscr, y_hdr, 2, hdr_cpts, curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 5)
        if not items:
            safe_addstr(
                stdscr,
                y_hdr + 2,
                4,
                "Aucun compte à afficher ([F] modifier/effacer le filtre, [Z] tous les comptes).",
                curses.A_DIM,
            )
            idx_sel, scroll = 0, 0
        else:
            if idx_sel >= len(items):
                idx_sel = len(items) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            for rel, it in enumerate(items[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_hdr + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                est_sel = reel == idx_sel
                est_rac = bool(it.get("est_racine"))
                cpt_tag = (
                    f"{it['id_compte']} *" if it.get("commentaire") else it["id_compte"]
                )
                indent = ""
                if mode_vue in ("RACINES", "COMPLET"):
                    niv = int(it.get("niveau", 5))
                    indent = "  " * max(0, min(3, niv - 2)) if niv >= 2 else ""
                lib_aff = f"{indent}{it['libelle']}"
                if a_reports:
                    ech_s = _fmt_mnt(it["ech"]) if it["ech"] != ZERO_DECIMAL else "—"
                    saisi_s = _fmt_mnt(it["saisi"]) if it["saisi"] > ZERO_DECIMAL else "—"
                    aju_s = _fmt_ecart(it["ajust"]) if it["ajust"] != ZERO_DECIMAL else "—"
                    trf_s = _fmt_ecart(it["trf"]) if it["trf"] != ZERO_DECIMAL else "—"
                    rep_s = _fmt_ecart(it["report"]) if it["report"] != ZERO_DECIMAL else "—"
                    tot_s = (
                        _fmt_mnt(it["montant"])
                        if (
                            it["saisi"] > ZERO_DECIMAL
                            or it["ech"] != ZERO_DECIMAL
                            or it["ponct"] != ZERO_DECIMAL
                            or it["report"] != ZERO_DECIMAL
                        )
                        else "—"
                    )
                    row_txt = (
                        f"{pref}{cpt_tag:<7} | {lib_aff[:larg_lib]:<{larg_lib}} | "
                        f"{ech_s:>10} | {saisi_s:>10} | {aju_s:>10} | {trf_s:>10} | {rep_s:>10} | {tot_s:>11}"
                    )
                    if est_sel:
                        attr = curses.color_pair(2) | curses.A_BOLD
                    elif est_rac:
                        attr = curses.color_pair(3) | curses.A_BOLD
                    elif it["montant"] != ZERO_DECIMAL:
                        attr = curses.color_pair(1) | curses.A_BOLD
                    else:
                        attr = curses.color_pair(1)
                    safe_addstr(stdscr, y, 2, row_txt, attr)
                elif mois >= 1:
                    ech_s = _fmt_mnt(it["ech"]) if it["ech"] != ZERO_DECIMAL else "—"
                    saisi_s = _fmt_mnt(it["saisi"]) if it["saisi"] > ZERO_DECIMAL else "—"
                    aju_s = _fmt_ecart(it["ajust"]) if it["ajust"] != ZERO_DECIMAL else "—"
                    trf_s = _fmt_ecart(it["trf"]) if it["trf"] != ZERO_DECIMAL else "—"
                    tot_s = (
                        _fmt_mnt(it["montant"])
                        if (
                            it["saisi"] > ZERO_DECIMAL
                            or it["ech"] != ZERO_DECIMAL
                            or it["ponct"] != ZERO_DECIMAL
                        )
                        else "—"
                    )
                    row_txt = (
                        f"{pref}{cpt_tag:<7} | {lib_aff[:larg_lib]:<{larg_lib}} | "
                        f"{ech_s:>11} | {saisi_s:>11} | {aju_s:>11} | {trf_s:>11} | {tot_s:>11}"
                    )
                    if est_sel:
                        attr = curses.color_pair(2) | curses.A_BOLD
                    elif est_rac:
                        attr = curses.color_pair(3) | curses.A_BOLD
                    elif it["montant"] != ZERO_DECIMAL:
                        attr = curses.color_pair(1) | curses.A_BOLD
                    else:
                        attr = curses.color_pair(1)
                    safe_addstr(stdscr, y, 2, row_txt, attr)
                else:
                    if it["ech"] != ZERO_DECIMAL:
                        tag_v = " [VAR]" if (mois == 0 and it["est_var"]) else ""
                        ech_s = f"{_fmt_mnt(it['ech'])}{tag_v}"
                    else:
                        ech_s = "—"
                    saisi_s = _fmt_mnt(it["saisi"]) if it["saisi"] > ZERO_DECIMAL else "—"
                    tot_s = _fmt_mnt(it["montant"]) if it["montant"] != ZERO_DECIMAL else "—"

                    n1_col = (
                        f"{(_fmt_mnt(it['moy_n1']) if it['moy_n1'] != ZERO_DECIMAL else '—'):>12} | "
                        if a_n1
                        else ""
                    )
                    left_txt = f"{pref}{cpt_tag:<7} | {lib_aff[:larg_lib]:<{larg_lib}} | {n1_col}"
                    abo_col = f"{ech_s:>16}"
                    right_txt = f" | {saisi_s:>12} | {tot_s:>13}"

                    if est_sel:
                        attr_l = curses.color_pair(2) | curses.A_BOLD
                        attr_abo = attr_l
                        attr_r = attr_l
                    elif est_rac:
                        attr_l = curses.color_pair(3) | curses.A_BOLD
                        attr_abo = attr_l
                        attr_r = attr_l
                    else:
                        attr_l = curses.color_pair(1)
                        attr_abo = (
                            curses.color_pair(4) | curses.A_BOLD
                            if (mois == 0 and it["est_var"] and it["ech"] != ZERO_DECIMAL)
                            else (curses.color_pair(3) if it["ech"] != ZERO_DECIMAL else curses.color_pair(1))
                        )
                        attr_r = (
                            curses.color_pair(4) | curses.A_BOLD
                            if it["saisi"] > ZERO_DECIMAL
                            else curses.color_pair(1)
                        )
                    safe_addstr(stdscr, y, 2, left_txt, attr_l)
                    safe_addstr(stdscr, y, 2 + len(left_txt), abo_col, attr_abo)
                    safe_addstr(stdscr, y, 2 + len(left_txt) + len(abo_col), right_txt, attr_r)

        if items:
            c_cour = items[idx_sel]
            if c_cour.get("est_racine"):
                safe_addstr(
                    stdscr,
                    h - 3,
                    2,
                    f" Racine [{c_cour['id_compte']}] {c_cour['libelle']} — [ENTRÉE] ouvrir les comptes 5 chiffres | [V] changer de vue"[
                        : max(1, w - 4)
                    ],
                    curses.color_pair(3),
                )
            else:
                comm_cour = c_cour.get("commentaire", "")
                if comm_cour:
                    safe_addstr(
                        stdscr,
                        h - 3,
                        2,
                        f" Note [{c_cour['id_compte']}] : {comm_cour}"[: max(1, w - 4)],
                        curses.color_pair(3) | curses.A_BOLD,
                    )
                else:
                    safe_addstr(
                        stdscr,
                        h - 3,
                        2,
                        f" Note [{c_cour['id_compte']}] : (aucun commentaire — [N] pour ajouter)"[
                            : max(1, w - 4)
                        ],
                        curses.A_DIM,
                    )

        lbl_q = (
            "[Q] Retour vue"
            if etat_avant_zoom is not None
            else ("[Q] Retour liste" if filtre_texte else "[Q] Retour")
        )
        if mois == 0:
            aide_cpts = (
                f" [↑/↓] Cpt  [V] Vue  [ENTRÉE] Hors ab.  [N] Note  [0] Eff.  [I] Éch.  [S] Synth.  [G] Dupl.  [F] Filtre  [Z] Non nuls  {lbl_q} "
            )
        elif mois == 1:
            aide_cpts = (
                f" [↑/↓] Cpt  [V] Vue  [ENTRÉE] Hors ab.  [A] Ajust.  [T] Transf.  [R] Rep.  [N] Note  [I] Éch.  [F] Filtre  [Z] Non nuls  {lbl_q} "
            )
        else:
            aide_cpts = (
                f" [↑/↓] Cpt  [V] Vue  [ENTRÉE] Hors ab.  [A] Ajust.  [T] Transf.  [N] Note  [0] Eff.  [I] Éch.  [F] Filtre  [Z] Non nuls  {lbl_q} "
            )
        safe_addstr(stdscr, h - 2, 2, aide_cpts[: max(1, w - 3)], curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            if etat_avant_zoom is not None:
                mode_vue, filtre_texte, idx_sel, scroll = etat_avant_zoom
                etat_avant_zoom = None
                continue
            if filtre_texte:
                filtre_texte = ""
                idx_sel, scroll = 0, 0
                continue
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(items) - 1:
            idx_sel += 1
        elif key in (ord("v"), ord("V")):
            ordre_vues = ("5C", "RACINES", "COMPLET")
            mode_vue = ordre_vues[(ordre_vues.index(mode_vue) + 1) % len(ordre_vues)]
            etat_avant_zoom = None
            idx_sel, scroll = 0, 0
        elif key in (ord("n"), ord("N")) and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                afficher_message_bas(
                    stdscr,
                    h,
                    "Les commentaires portent sur les comptes à 5 chiffres ([ENTRÉE] pour ouvrir cette racine).",
                    est_erreur=False,
                )
                continue
            h_n, w_n = 7, min(78, max(50, w - 6))
            win_n = curses.newwin(h_n, w_n, max(2, (h - h_n) // 2), max(2, (w - w_n) // 2))
            win_n.box()
            safe_addstr(
                win_n,
                0,
                2,
                f" COMMENTAIRE BUDGET — {c_sel['id_compte']} {c_sel['libelle'][:34]} "[: w_n - 4],
                curses.color_pair(3) | curses.A_BOLD,
            )
            safe_addstr(
                win_n,
                2,
                2,
                "Commentaire (vide = effacer, ÉCHAP = annuler) :",
                curses.color_pair(1),
            )
            win_n.refresh()
            s_comm = saisir_texte_utf8(
                win_n,
                4,
                2,
                largeur=w_n - 5,
                valeur_init=c_sel.get("commentaire", ""),
                retourner_none_si_echap=True,
            )
            if s_comm is not None:
                ok_c, msg_c = definir_commentaire_budget(annee, c_sel["id_compte"], s_comm)
                afficher_message_bas(stdscr, h, msg_c, est_erreur=not ok_c)
        elif key in (ord("z"), ord("Z")):
            uniquement_non_nuls = not uniquement_non_nuls
            idx_sel, scroll = 0, 0
        elif key in (ord("f"), ord("F")):
            safe_addstr(stdscr, h - 1, 2, " Filtre compte/libellé (vide = tout) : ", curses.color_pair(4) | curses.A_BOLD)
            res_f = saisir_texte_utf8(
                stdscr,
                h - 1,
                41,
                28,
                valeur_init=filtre_texte,
                retourner_none_si_echap=True,
            )
            if res_f is not None:
                filtre_texte = res_f.strip()
                etat_avant_zoom = None
                idx_sel, scroll = 0, 0
        elif mois == 0 and key in (ord("g"), ord("G")):
            _proposer_duplication_modele(stdscr, h, annee)
        elif key in (ord("s"), ord("S")):
            _afficher_popup_synthese_budget(stdscr, annee, mois)
        elif mois == 1 and key in (ord("r"), ord("R")) and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                afficher_message_bas(stdscr, h, "Action réservée aux comptes à 5 chiffres ([ENTRÉE] pour ouvrir).", est_erreur=False)
                continue
            val_rep = _saisir_montant_signe_popup(
                stdscr,
                f"REPORT INITIAL JANVIER {annee}",
                f"[{c_sel['id_compte']}] {c_sel['libelle']}",
                c_sel["report"],
                info_sup="Reliquat N-1 (+ = bonus non consommé, - = dépassement, conservé lors de [G])",
            )
            if val_rep is not None:
                ok_r, msg_r = definir_report_budget_initial(
                    annee, rubrique["id"], c_sel["id_compte"], val_rep
                )
                afficher_message_bas(stdscr, h, msg_r, est_erreur=not ok_r)
        elif mois >= 1 and key in (ord("a"), ord("A"), ord("p"), ord("P")) and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                afficher_message_bas(stdscr, h, "Action réservée aux comptes à 5 chiffres ([ENTRÉE] pour ouvrir).", est_erreur=False)
                continue
            _gerer_ajustements_ponctuels(
                stdscr,
                draw_header_fn,
                annee,
                mois,
                rubrique["id"],
                c_sel["id_compte"],
                c_sel["libelle"],
            )
        elif mois >= 1 and key in (ord("t"), ord("T"), ord("b"), ord("B")) and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                afficher_message_bas(stdscr, h, "Action réservée aux comptes à 5 chiffres ([ENTRÉE] pour ouvrir).", est_erreur=False)
                continue
            _assistant_nouveau_transfert(
                stdscr,
                draw_header_fn,
                annee,
                mois_source_init=mois,
                rubrique_source_init=rubrique,
                compte_source_init={
                    "id_compte": c_sel["id_compte"],
                    "libelle": c_sel["libelle"],
                },
            )
        elif key in (ord("i"), ord("I")) and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                afficher_message_bas(stdscr, h, "Action réservée aux comptes à 5 chiffres ([ENTRÉE] pour ouvrir).", est_erreur=False)
                continue
            _afficher_detail_echeancier_compte(
                stdscr,
                draw_header_fn,
                annee,
                rubrique["id"],
                c_sel["id_compte"],
                f"[{c_sel['id_compte']}] {c_sel['libelle']}",
            )
        elif key == ord("0") and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                afficher_message_bas(stdscr, h, "Action réservée aux comptes à 5 chiffres ([ENTRÉE] pour ouvrir).", est_erreur=False)
                continue
            definir_montant_budget(annee, mois, rubrique["id"], c_sel["id_compte"], 0.0)
        elif key in (10, 13, curses.KEY_ENTER) and items:
            c_sel = items[idx_sel]
            if c_sel.get("est_racine"):
                etat_avant_zoom = (mode_vue, filtre_texte, idx_sel, scroll)
                filtre_texte = c_sel["id_compte"]
                mode_vue = "5C"
                idx_sel, scroll = 0, 0
                continue
            parts_info = []
            if c_sel["ech"] != ZERO_DECIMAL:
                lbl_e = "Moy. abonn." if mois == 0 else "Échéanciers auto"
                parts_info.append(f"{lbl_e} : {_fmt_mnt(c_sel['ech'])}")
            if mois == 0 and c_sel.get("moy_n1", ZERO_DECIMAL) != ZERO_DECIMAL:
                parts_info.append(f"Réalisé N-1/m : {_fmt_mnt(c_sel['moy_n1'])}")
            info_abo = "  |  ".join(parts_info)
            val = _saisir_montant_popup(
                stdscr,
                f"BUDGET ({libelle_mois})",
                f"[{c_sel['id_compte']}] {c_sel['libelle']}",
                c_sel["saisi"],
                info_sup=info_abo,
            )
            if val is not None:
                ok, msg = definir_montant_budget(
                    annee, mois, rubrique["id"], c_sel["id_compte"], val
                )
                if not ok:
                    afficher_message_bas(stdscr, h, msg, est_erreur=True)


def _editer_budget_mois(stdscr, draw_header_fn, annee: int, mois: int):
    """Éditeur du Budget Mensuel Type (mois=0) ou d'un mois calendaire précis (mois=1..12)."""
    idx_sel = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        bm = calculer_budget_pour_mois(annee, mois)
        lignes = [l for l in bm["lignes"] if l.get("sens") != "SOLDE_OUVERTURE" and l["id"] != "treso_nette"]

        stdscr.clear()
        titre = (
            f"MODÈLE MENSUEL TYPE ({annee})"
            if mois == 0
            else f"BUDGET DU MOIS : {bm['libelle_mois'].upper()}"
        )
        draw_header_fn(stdscr, "BUD", titre)

        a_reports_janv = mois == 1 and bm["nb_reports_janvier"] > 0
        nb_ech = bm.get("nb_echeances_actives", 0)
        nb_sans_ech = bm.get("nb_abonnements_actifs_sans_echeances", 0)

        if mois == 0:
            if nb_ech == 0:
                info = (
                    f"⚠ Aucun échéancier actif sur {annee} : saisissez d'abord vos abonnements "
                    "(Menu 4.1) avant de compléter votre budget."
                )
                attr_info = curses.color_pair(4) | curses.A_BOLD
            elif nb_sans_ech > 0:
                info = (
                    f"⚠ {nb_sans_ech} abonnement(s) actif(s) sans échéance sur {annee} (Menu 4.1). "
                    f"Les {nb_ech} échéances actives s'intègrent auto."
                )
                attr_info = curses.color_pair(4) | curses.A_BOLD
            else:
                info = (
                    f"Échéanciers ({nb_ech} échéances) intégrés auto chaque mois — "
                    "saisissez ici votre budget hors abonnement, puis [G]."
                )
                attr_info = curses.color_pair(3)
        elif a_reports_janv:
            info = (
                f"Janvier inclut les échéanciers auto + {bm['nb_reports_janvier']} reliquat(s) N-1 "
                "(conservés lors de [G])."
            )
            attr_info = curses.color_pair(4) | curses.A_BOLD
        else:
            info = "Les échéanciers de ce mois sont injectés automatiquement ; affinez ici le budget hors abonnement."
            attr_info = curses.color_pair(3)
        safe_addstr(stdscr, 4, 2, info[: max(20, w - 4)], attr_info)

        y_hdr = 6
        lbl_abo_hdr = "ABONN. (MOY/M)" if mois == 0 else "ABONN. (AUTO)"
        if a_reports_janv:
            larg_lib = min(26, max(14, w - 98))
            hdr_m = (
                f"  {'RUBRIQUE / SOUS-TOTAL':<{larg_lib}} | {'ABONN.':>10} | "
                f"{'HORS AB.':>10} | {'AJUST.':>10} | {'TRANSF.':>10} | {'REP. N-1':>10} | {'TOTAL PRÉVU':>11} | {'CPTS':>4}"
            )
        elif mois >= 1:
            larg_lib = min(34, max(18, w - 87))
            hdr_m = (
                f"  {'RUBRIQUE / SOUS-TOTAL':<{larg_lib}} | {'ABONN.':>11} | "
                f"{'HORS ABONN.':>11} | {'AJUST.':>11} | {'TRANSF.':>11} | {'TOTAL PRÉVU':>11} | {'CPTS':>4}"
            )
        else:
            larg_lib = min(44, max(22, w - 60))
            hdr_m = (
                f"  {'RUBRIQUE / SOUS-TOTAL':<{larg_lib}} | {lbl_abo_hdr:>16} | "
                f"{'HORS ABONN.':>12} | {'TOTAL PRÉVU':>13} | {'CPTS':>4}"
            )
        safe_addstr(stdscr, y_hdr, 2, hdr_m, curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 6)
        if idx_sel >= len(lignes):
            idx_sel = max(0, len(lignes) - 1)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        for rel, l in enumerate(lignes[scroll : scroll + max_rows]):
            reel = scroll + rel
            y = y_hdr + 1 + rel
            pref = "> " if reel == idx_sel else "  "
            est_sel = reel == idx_sel
            nb_cpts = str(len(l["details_comptes"])) if l["type"] == "rubrique" else "—"
            if a_reports_janv:
                if l["type"] == "rubrique":
                    ech_str = _fmt_mnt(l["echeances_abo"]) if l["echeances_abo"] != ZERO_DECIMAL else "—"
                    saisi_str = _fmt_mnt(l["saisi"]) if l["saisi"] != ZERO_DECIMAL else "—"
                    aju_v = l.get("ajustement_net", ZERO_DECIMAL)
                    trf_v = l.get("transfert_net", ZERO_DECIMAL)
                    aju_str = _fmt_ecart(aju_v) if aju_v != ZERO_DECIMAL else "—"
                    trf_str = _fmt_ecart(trf_v) if trf_v != ZERO_DECIMAL else "—"
                    rep_str = _fmt_ecart(l["report_n_moins_1"]) if l["report_n_moins_1"] != ZERO_DECIMAL else "—"
                else:
                    ech_str, saisi_str, aju_str, trf_str, rep_str = "—", "—", "—", "—", "—"
                row_txt = (
                    f"{pref}{l['libelle'][:larg_lib]:<{larg_lib}} | {ech_str:>10} | "
                    f"{saisi_str:>10} | {aju_str:>10} | {trf_str:>10} | {rep_str:>10} | {_fmt_mnt(l['montant']):>11} | {nb_cpts:>4}"
                )
                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif l["type"] == "total":
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, y, 2, row_txt, attr)
            elif mois >= 1:
                if l["type"] == "rubrique":
                    ech_str = _fmt_mnt(l["echeances_abo"]) if l["echeances_abo"] != ZERO_DECIMAL else "—"
                    saisi_str = _fmt_mnt(l["saisi"]) if l["saisi"] != ZERO_DECIMAL else "—"
                    aju_v = l.get("ajustement_net", ZERO_DECIMAL)
                    trf_v = l.get("transfert_net", ZERO_DECIMAL)
                    aju_str = _fmt_ecart(aju_v) if aju_v != ZERO_DECIMAL else "—"
                    trf_str = _fmt_ecart(trf_v) if trf_v != ZERO_DECIMAL else "—"
                else:
                    ech_str, saisi_str, aju_str, trf_str = "—", "—", "—", "—"
                row_txt = (
                    f"{pref}{l['libelle'][:larg_lib]:<{larg_lib}} | {ech_str:>11} | "
                    f"{saisi_str:>11} | {aju_str:>11} | {trf_str:>11} | {_fmt_mnt(l['montant']):>11} | {nb_cpts:>4}"
                )
                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif l["type"] == "total":
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, y, 2, row_txt, attr)
            else:
                if l["type"] == "rubrique":
                    if l["echeances_abo"] != ZERO_DECIMAL:
                        tag_v = " [VAR]" if (mois == 0 and l.get("est_variable_abo")) else ""
                        ech_str = f"{_fmt_mnt(l['echeances_abo'])}{tag_v}"
                    else:
                        ech_str = "—"
                    saisi_str = _fmt_mnt(l["saisi"]) if l["saisi"] != ZERO_DECIMAL else "—"
                else:
                    ech_str, saisi_str = "—", "—"

                left_txt = f"{pref}{l['libelle'][:larg_lib]:<{larg_lib}} | "
                abo_col = f"{ech_str:>16}"
                right_txt = f" | {saisi_str:>12} | {_fmt_mnt(l['montant']):>13} | {nb_cpts:>4}"

                if est_sel:
                    attr_base = curses.color_pair(2) | curses.A_BOLD
                    attr_abo = attr_base
                elif l["type"] == "total":
                    attr_base = curses.color_pair(4) | curses.A_BOLD
                    attr_abo = attr_base
                else:
                    attr_base = curses.color_pair(1)
                    attr_abo = (
                        curses.color_pair(4) | curses.A_BOLD
                        if (mois == 0 and l.get("est_variable_abo") and l["echeances_abo"] != ZERO_DECIMAL)
                        else (curses.color_pair(3) if l["echeances_abo"] != ZERO_DECIMAL else curses.color_pair(1))
                    )
                safe_addstr(stdscr, y, 2, left_txt, attr_base)
                safe_addstr(stdscr, y, 2 + len(left_txt), abo_col, attr_abo)
                safe_addstr(stdscr, y, 2 + len(left_txt) + len(abo_col), right_txt, attr_base)

        # Bandeau d'équilibre temps réel
        y_stat = h - 4
        safe_addstr(stdscr, y_stat - 1, 2, "─" * max(10, w - 4), curses.A_DIM)
        statut = bm["statut"]
        bloc_libre = ""
        if 1 <= mois <= 12:
            liss = calculer_lissage_enveloppes_exercice(annee)
            if liss["actif"]:
                lm = liss["par_mois"][mois]
                flux_lib = arrondir_decimal(bm["flux_prevu"] + lm["ajustement"])
                alerte_m = " ⚠" if lm["manque"] > ZERO_DECIMAL else ""
                bloc_libre = f"  |  Libre hors env. = {_fmt_ecart(flux_lib)}{alerte_m}"
        txt_eq = (
            f" ÉQUILIBRE ({bm['libelle_mois']}) : "
            f"Flux prévu = {_fmt_ecart(bm['flux_prevu'])}  [{statut}]{bloc_libre}  |  "
            f"CAF nette = {_fmt_mnt(bm['valeurs'].get('caf_nette', ZERO_DECIMAL))} "
        )
        safe_addstr(stdscr, y_stat, 2, txt_eq[: max(10, w - 3)], _attr_statut(statut))

        if mois == 0:
            aide = " [↑/↓] Rubrique  [ENTRÉE] Hors abonn.  [I] Échéancier  [S] Synthèse  [G] Dupliquer 12m  [Q] Retour"
        else:
            aide = " [↑/↓] Rubrique  [ENTRÉE] Hors abonn.  [I] Échéancier  [S] Synthèse  [Q / ESC] Retour"
        safe_addstr(stdscr, h - 2, 2, aide, curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(lignes) - 1:
            idx_sel += 1
        elif key in (ord("i"), ord("I")) and lignes:
            l_sel = lignes[idx_sel]
            if l_sel["type"] == "rubrique":
                _afficher_detail_echeancier_compte(
                    stdscr,
                    draw_header_fn,
                    annee,
                    l_sel["id"],
                    None,
                    l_sel["libelle"],
                )
        elif key in (10, curses.KEY_ENTER) and lignes:
            l_sel = lignes[idx_sel]
            if l_sel["type"] == "rubrique":
                _editer_comptes_rubrique_mois(
                    stdscr, draw_header_fn, annee, mois, l_sel, bm["libelle_mois"]
                )
        elif mois == 0 and key in (ord("g"), ord("G")):
            _proposer_duplication_modele(stdscr, h, annee)
        elif key in (ord("s"), ord("S")):
            _afficher_popup_synthese_budget(stdscr, annee, mois)


def _afficher_vue_12_mois(stdscr, draw_header_fn, annee: int):
    """Tableau annuel Janvier -> Décembre : Excédent / Équilibré / Déficit mois par mois + Trésorerie."""
    idx_sel = mois_initial_pour_exercice(annee) - 1
    vue_treso = False  # Bascule [D] : vue détaillée Trésorerie Courant (512) / Enveloppes Livret (517)

    while True:
        h, w = stdscr.getmaxyx()
        synth = calculer_synthese_12_mois(annee)
        mois_liste = synth["mois"]
        env_actives = bool(synth.get("enveloppes_actives"))
        if not env_actives:
            vue_treso = False

        stdscr.clear()
        titre_s = (
            f"SYNTHÈSE TRÉSORERIE 12 MOIS — COURANT / LIVRET ({annee})"
            if vue_treso
            else f"SYNTHÈSE BUDGÉTAIRE 12 MOIS ({annee})"
        )
        draw_header_fn(stdscr, "BUD", titre_s)
        if vue_treso:
            sous_t = (
                f"Tréso initiale [AN] : {_fmt_mnt(synth['treso_initiale'])} "
                f"(Courant {_fmt_mnt(synth['treso_courant_initiale'])} | Env. 517 {_fmt_mnt(synth['treso_env_initiale'])})   |   "
                f"Finale 31/12 : {_fmt_mnt(synth['treso_finale_prevue'])}"
            )
        else:
            sous_t = (
                f"Trésorerie initiale [AN] : {_fmt_mnt(synth['treso_initiale'])}   |   "
                f"Trésorerie finale prévue au 31/12 : {_fmt_mnt(synth['treso_finale_prevue'])}"
            )
        safe_addstr(stdscr, 4, 2, sous_t[: max(10, w - 3)], curses.color_pair(3) | curses.A_BOLD)

        y_hdr = 6
        if vue_treso:
            hdr = (
                f"  {'MOIS':<11} | {'FLUX PRÉVU':>12} | {'FLUX LIBRE':>12} | "
                f"{'STATUT':<10} | {'COURANT (512)':>14} | {'ENV. LIVRET 517':>15} | {'TRÉSO TOTALE':>14}"
            )
        elif env_actives:
            hdr = (
                f"  {'MOIS':<11} | {'PRODUITS':>12} | {'CHARGES':>12} | "
                f"{'CAF NETTE':>12} | {'FLUX PRÉVU':>12} | {'FLUX LIBRE':>12} | "
                f"{'STATUT':<10} | {'TRÉSO FIN MOIS':>14}"
            )
        else:
            hdr = (
                f"  {'MOIS':<11} | {'PRODUITS':>13} | {'CHARGES':>13} | "
                f"{'CAF NETTE':>13} | {'FLUX PRÉVU':>13} | {'STATUT':<10} | {'TRÉSO FIN MOIS':>14}"
            )
        safe_addstr(stdscr, y_hdr, 2, hdr[: max(10, w - 3)], curses.color_pair(3) | curses.A_UNDERLINE)

        def _attr_solde_col(val: Decimal) -> int:
            return (
                curses.color_pair(7) | curses.A_BOLD
                if val < ZERO_DECIMAL
                else curses.color_pair(1)
            )

        for idx, m in enumerate(mois_liste):
            y = y_hdr + 1 + idx
            if y >= h - 5:
                break
            pref = "> " if idx == idx_sel else "  "
            nom_aff = f"{m['nom_mois']} *" if m.get("nb_reports", 0) > 0 else m["nom_mois"]
            stat_aff = m["statut_libre"] if env_actives else m["statut"]
            if idx == idx_sel:
                attr_gauche = curses.color_pair(2) | curses.A_BOLD
            elif stat_aff == "DÉFICIT":
                attr_gauche = curses.color_pair(7) | curses.A_BOLD
            elif env_actives and m["statut"] == "DÉFICIT":
                attr_gauche = curses.color_pair(4) | curses.A_BOLD
            elif stat_aff == "EXCÉDENT":
                attr_gauche = curses.color_pair(1)
            else:
                attr_gauche = curses.color_pair(3)

            if vue_treso:
                gauche = (
                    f"{pref}{nom_aff:<11} | {_fmt_ecart(m['flux_prevu']):>12} | "
                    f"{_fmt_ecart(m['flux_libre']):>12} | {stat_aff:<10} | "
                )
                c_cour = f"{_fmt_mnt(m['treso_courant_fin_mois']):>14}"
                c_env = f"{_fmt_mnt(m['treso_env_fin_mois']):>15}"
                c_tot = f"{_fmt_mnt(m['treso_fin_mois']):>14}"
                if idx == idx_sel:
                    row_txt = f"{gauche}{c_cour} | {c_env} | {c_tot}"
                    safe_addstr(stdscr, y, 2, row_txt[: max(10, w - 3)], attr_gauche)
                else:
                    x_cur = 2
                    safe_addstr(stdscr, y, x_cur, gauche[: max(1, w - 1 - x_cur)], attr_gauche)
                    x_cur += len(gauche)
                    if x_cur < w - 1:
                        safe_addstr(stdscr, y, x_cur, c_cour[: max(1, w - 1 - x_cur)], _attr_solde_col(m["treso_courant_fin_mois"]))
                        x_cur += len(c_cour)
                    if x_cur < w - 1:
                        safe_addstr(stdscr, y, x_cur, " | "[: max(1, w - 1 - x_cur)], curses.color_pair(1))
                        x_cur += 3
                    if x_cur < w - 1:
                        safe_addstr(stdscr, y, x_cur, c_env[: max(1, w - 1 - x_cur)], _attr_solde_col(m["treso_env_fin_mois"]))
                        x_cur += len(c_env)
                    if x_cur < w - 1:
                        safe_addstr(stdscr, y, x_cur, " | "[: max(1, w - 1 - x_cur)], curses.color_pair(1))
                        x_cur += 3
                    if x_cur < w - 1:
                        safe_addstr(stdscr, y, x_cur, c_tot[: max(1, w - 1 - x_cur)], _attr_solde_col(m["treso_fin_mois"]))
            else:
                if env_actives:
                    gauche = (
                        f"{pref}{nom_aff:<11} | {_fmt_mnt(m['produits']):>12} | "
                        f"{_fmt_mnt(m['charges']):>12} | {_fmt_mnt(m['caf_nette']):>12} | "
                        f"{_fmt_ecart(m['flux_prevu']):>12} | {_fmt_ecart(m['flux_libre']):>12} | "
                        f"{stat_aff:<10} | "
                    )
                else:
                    gauche = (
                        f"{pref}{nom_aff:<11} | {_fmt_mnt(m['produits']):>13} | "
                        f"{_fmt_mnt(m['charges']):>13} | {_fmt_mnt(m['caf_nette']):>13} | "
                        f"{_fmt_ecart(m['flux_prevu']):>13} | {stat_aff:<10} | "
                    )
                c_tot = f"{_fmt_mnt(m['treso_fin_mois']):>14}"
                if idx == idx_sel:
                    row_txt = f"{gauche}{c_tot}"
                    safe_addstr(stdscr, y, 2, row_txt[: max(10, w - 3)], attr_gauche)
                else:
                    safe_addstr(stdscr, y, 2, gauche[: max(1, w - 3)], attr_gauche)
                    x_tot = 2 + len(gauche)
                    if x_tot < w - 1:
                        safe_addstr(
                            stdscr,
                            y,
                            x_tot,
                            c_tot[: max(1, w - 1 - x_tot)],
                            _attr_solde_col(m["treso_fin_mois"]),
                        )

        # Total annuel
        y_tot = min(h - 4, y_hdr + 14)
        safe_addstr(stdscr, y_tot - 1, 2, "─" * max(10, w - 4), curses.A_DIM)
        if vue_treso:
            tot_txt = (
                f"  {'TOTAL AN':<11} | {_fmt_ecart(synth['total_flux']):>12} | "
                f"{_fmt_ecart(synth['total_flux_libre']):>12} | {synth['statut_libre_annuel']:<10} | "
                f"{_fmt_mnt(synth['treso_courant_finale']):>14} | "
                f"{_fmt_mnt(synth['treso_env_finale']):>15} | "
                f"{_fmt_mnt(synth['treso_finale_prevue']):>14}"
            )
            attr_tot = _attr_statut(synth["statut_libre_annuel"])
        elif env_actives:
            tot_txt = (
                f"  {'TOTAL AN':<11} | {_fmt_mnt(synth['total_produits']):>12} | "
                f"{_fmt_mnt(synth['total_charges']):>12} | {'—':>12} | "
                f"{_fmt_ecart(synth['total_flux']):>12} | {_fmt_ecart(synth['total_flux_libre']):>12} | "
                f"{synth['statut_libre_annuel']:<10} | {_fmt_mnt(synth['treso_finale_prevue']):>14}"
            )
            attr_tot = _attr_statut(synth["statut_libre_annuel"])
        else:
            tot_txt = (
                f"  {'TOTAL AN':<11} | {_fmt_mnt(synth['total_produits']):>13} | "
                f"{_fmt_mnt(synth['total_charges']):>13} | {'—':>13} | "
                f"{_fmt_ecart(synth['total_flux']):>13} | {synth['statut_annuel']:<10} | "
                f"{_fmt_mnt(synth['treso_finale_prevue']):>14}"
            )
            attr_tot = _attr_statut(synth["statut_annuel"])
        safe_addstr(stdscr, y_tot, 2, tot_txt[: max(10, w - 3)], attr_tot)
        alertes_sp = synth.get("alertes_sous_provision", [])
        if alertes_sp:
            ex_a = alertes_sp[0]
            msg_sp = (
                f"⚠ Enveloppe sous-provisionnée ({len(alertes_sp)}) : "
                f"{ex_a['nom_mois']} [{ex_a['compte']} {ex_a['libelle']}] manque {_fmt_mnt(ex_a['manque'])} — [S] détail."
            )
            safe_addstr(stdscr, h - 3, 2, msg_sp[: max(10, w - 3)], curses.color_pair(4) | curses.A_BOLD)
        elif mois_liste and mois_liste[0].get("nb_reports", 0) > 0:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                f"* Janvier inclut {mois_liste[0]['nb_reports']} reliquat(s) budgétaire(s) N-1 (positifs/négatifs).",
                curses.color_pair(4) | curses.A_BOLD,
            )
        elif env_actives:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                "COURANT (512) + ENV. LIVRET 517 = TRÉSO TOTALE. Appuyez sur [D] pour basculer la vue ou [S] pour le détail.",
                curses.A_DIM,
            )

        lbl_d = "  [D] Vue Budget" if vue_treso else ("  [D] Tréso BNP/Liv." if env_actives else "")
        safe_addstr(
            stdscr,
            h - 2,
            2,
            f" [↑/↓] Mois  [ENTRÉE] Affiner ce mois  [S] Synthèse/Env.{lbl_d}  [V] Matrice  [T] Modèle  [Q] Retour "[: max(10, w - 3)],
            curses.A_BOLD,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(mois_liste) - 1:
            idx_sel += 1
        elif key in (ord("d"), ord("D")) and env_actives:
            vue_treso = not vue_treso
        elif key in (10, 13, curses.KEY_ENTER):
            _editer_budget_mois(stdscr, draw_header_fn, annee, idx_sel + 1)
        elif key in (ord("s"), ord("S")):
            _afficher_popup_synthese_budget(stdscr, annee, idx_sel + 1)
        elif key in (ord("v"), ord("V")):
            _afficher_matrice_12_mois(stdscr, draw_header_fn, annee)
        elif key in (ord("t"), ord("T")):
            _editer_budget_mois(stdscr, draw_header_fn, annee, 0)


MOIS_COURTS = ("Jan", "Fév", "Mar", "Avr", "Mai", "Jui", "Jul", "Aoû", "Sep", "Oct", "Nov", "Déc")


def _fmt_cellule_matrice(val: Decimal, largeur: int = 9, afficher_zero: bool = False) -> str:
    """Formate un montant compact pour une cellule de la matrice 12 mois."""
    v = float(val)
    if abs(v) < 0.005:
        return f"{'0.00':>{largeur}}" if afficher_zero else f"{'·':>{largeur}}"
    txt = f"{v:.2f}"
    if len(txt) > largeur:
        txt = f"{v:.0f}"
    return f"{txt:>{largeur}}"


def _afficher_matrice_12_mois(stdscr, draw_header_fn, annee: int):
    """Vue Matricielle 12 mois : Lignes = Rubriques / Racines / Comptes 5 ch., Colonnes = Jan..Déc + Total.

    Pied de tableau épinglé en bas : Flux du mois & Trésorerie fin de mois
    (Rouge = déficit < 0, Bleu/Cyan = équilibré ou excédentaire >= 0).
    """
    idx_sel = 0
    scroll_y = 0
    col_mois = mois_initial_pour_exercice(annee) - 1  # 0..11
    scroll_x = 0
    uniquement_non_nuls = False
    niveau_detail = 0  # 0 = Complet, 1 = Racines, 2 = Rubriques seules

    while True:
        h, w = stdscr.getmaxyx()
        mat = calculer_matrice_budget_12_mois(
            annee=annee, uniquement_non_nuls=uniquement_non_nuls
        )

        lignes_brutes = mat["lignes"]
        if niveau_detail == 0:
            lignes = lignes_brutes
        elif niveau_detail == 1:
            lignes = [l for l in lignes_brutes if l["type"] != "compte"]
        else:
            lignes = [l for l in lignes_brutes if l["type"] in ("rubrique", "total")]

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", f"MATRICE BUDGÉTAIRE 12 MOIS ({annee})")

        # Calcul dynamique de la largeur des colonnes pour afficher les 12 mois si l'écran le permet
        col_w = 9
        tot_w = 10
        larg_lib = min(34, max(24, w - (12 * (col_w + 1) + tot_w + 6)))
        espace_mois = max(col_w + 1, w - larg_lib - tot_w - 6)
        nb_mois_visibles = min(12, max(1, espace_mois // (col_w + 1)))

        if col_mois < scroll_x:
            scroll_x = col_mois
        elif col_mois >= scroll_x + nb_mois_visibles:
            scroll_x = col_mois - nb_mois_visibles + 1
        scroll_x = max(0, min(scroll_x, 12 - nb_mois_visibles))
        mois_visibles = list(range(scroll_x, scroll_x + nb_mois_visibles))

        niveaux_noms = ("Complet (5 ch.)", "Racines", "Rubriques")
        filtre_nom = "Non nuls" if uniquement_non_nuls else "Tous les comptes"
        info_hdr = (
            f"Tréso init. [AN] : {_fmt_mnt(mat['treso_initiale'])}  |  "
            f"Niveau : {niveaux_noms[niveau_detail]}  |  "
            f"Filtre : {filtre_nom}  |  "
            f"Mois actif : {MOIS_COURTS[col_mois]} {annee}"
        )
        safe_addstr(stdscr, 4, 2, info_hdr, curses.color_pair(3) | curses.A_BOLD)

        # En-tête des colonnes
        y_hdr = 6
        x_cur = 2
        safe_addstr(
            stdscr,
            y_hdr,
            x_cur,
            f"  {'RUBRIQUE / COMPTE':<{larg_lib}}",
            curses.color_pair(3) | curses.A_UNDERLINE,
        )
        x_cur += larg_lib + 2
        for m_idx in mois_visibles:
            lbl_m = f"{MOIS_COURTS[m_idx]}*" if (m_idx == 0 and mat["nb_reports_janvier"] > 0) else MOIS_COURTS[m_idx]
            attr_m = (
                curses.color_pair(4) | curses.A_BOLD | curses.A_UNDERLINE
                if m_idx == col_mois
                else curses.color_pair(3) | curses.A_UNDERLINE
            )
            safe_addstr(stdscr, y_hdr, x_cur, f"|{lbl_m:>{col_w}}", attr_m)
            x_cur += col_w + 1
        safe_addstr(
            stdscr,
            y_hdr,
            x_cur,
            f"|{'TOTAL':>{tot_w}}",
            curses.color_pair(4) | curses.A_BOLD | curses.A_UNDERLINE,
        )

        # Zone scrollable des lignes (réserve 6 lignes en bas pour Flux + Tréso + Aide)
        max_rows = max(1, h - y_hdr - 7)
        if not lignes:
            idx_sel, scroll_y = 0, 0
            safe_addstr(
                stdscr,
                y_hdr + 2,
                4,
                "Aucune ligne à afficher (appuyez sur [Z] pour afficher tous les comptes).",
                curses.A_DIM,
            )
        else:
            if idx_sel >= len(lignes):
                idx_sel = len(lignes) - 1
            if idx_sel < scroll_y:
                scroll_y = idx_sel
            elif idx_sel >= scroll_y + max_rows:
                scroll_y = idx_sel - max_rows + 1

            for rel, l in enumerate(lignes[scroll_y : scroll_y + max_rows]):
                reel = scroll_y + rel
                y = y_hdr + 1 + rel
                est_ligne_sel = reel == idx_sel

                # Formatage du libellé avec indentation hiérarchique
                ltype = l["type"]
                if ltype == "rubrique":
                    lib_txt = l["libelle"]
                    attr_base = curses.color_pair(3) | curses.A_BOLD
                elif ltype == "total":
                    lib_txt = l["libelle"]
                    attr_base = curses.color_pair(4) | curses.A_BOLD
                elif ltype == "racine":
                    indent = "  " * max(1, l.get("niveau", 1))
                    lib_txt = f"{indent}{l['code']} {l['libelle']}"
                    attr_base = curses.A_DIM | curses.A_BOLD
                else:
                    lib_txt = f"    {l['code']} {l['libelle']}"
                    attr_base = curses.color_pair(1)

                pref = "> " if est_ligne_sel else "  "
                attr_lib = (curses.color_pair(2) | curses.A_BOLD) if est_ligne_sel else attr_base
                x_cur = 2
                safe_addstr(stdscr, y, x_cur, f"{pref}{lib_txt[:larg_lib]:<{larg_lib}}", attr_lib)
                x_cur += larg_lib + 2

                vals_m = l["valeurs_mois"]
                for m_idx in mois_visibles:
                    val = vals_m[m_idx]
                    est_cell_sel = est_ligne_sel and m_idx == col_mois
                    if est_cell_sel:
                        attr_c = curses.color_pair(2) | curses.A_BOLD
                    elif ltype == "total" and l["id"] == "flux_attendu":
                        attr_c = (
                            curses.color_pair(5) | curses.A_BOLD
                            if val < ZERO_DECIMAL
                            else curses.color_pair(3) | curses.A_BOLD
                        )
                    elif est_ligne_sel:
                        attr_c = curses.A_BOLD
                    else:
                        attr_c = attr_base

                    cell_txt = _fmt_cellule_matrice(
                        val, largeur=col_w, afficher_zero=(ltype == "total")
                    )
                    safe_addstr(stdscr, y, x_cur, f"|{cell_txt}", attr_c)
                    x_cur += col_w + 1

                tot_txt = _fmt_cellule_matrice(
                    l["total"], largeur=tot_w, afficher_zero=(ltype in ("rubrique", "total"))
                )
                attr_tot = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_ligne_sel
                    else (curses.color_pair(4) | curses.A_BOLD if ltype in ("rubrique", "total") else attr_base)
                )
                safe_addstr(stdscr, y, x_cur, f"|{tot_txt}", attr_tot)

        # === PIED DE TABLEAU ÉPINGLÉ : FLUX DU MOIS & TRÉSORERIE FIN DE MOIS ===
        y_sep = h - 6
        safe_addstr(stdscr, y_sep, 2, "─" * max(10, w - 4), curses.A_DIM)

        for offset_y, titre_pied, serie_vals, val_tot in (
            (1, "= FLUX DU MOIS (Rouge=Déficit / Bleu=OK)", mat["flux_mois"], mat["flux_total"]),
            (2, "= TRÉSORERIE FIN DE MOIS", mat["treso_fin_mois"], mat["treso_finale"]),
        ):
            y_p = y_sep + offset_y
            x_cur = 2
            safe_addstr(
                stdscr,
                y_p,
                x_cur,
                f"  {titre_pied[:larg_lib]:<{larg_lib}}",
                curses.A_BOLD,
            )
            x_cur += larg_lib + 2
            for m_idx in mois_visibles:
                v = serie_vals[m_idx]
                attr_v = (
                    curses.color_pair(5) | curses.A_BOLD
                    if v < ZERO_DECIMAL
                    else curses.color_pair(3) | curses.A_BOLD
                )
                safe_addstr(
                    stdscr,
                    y_p,
                    x_cur,
                    f"|{_fmt_cellule_matrice(v, largeur=col_w, afficher_zero=True)}",
                    attr_v,
                )
                x_cur += col_w + 1
            attr_vt = (
                curses.color_pair(5) | curses.A_BOLD
                if val_tot < ZERO_DECIMAL
                else curses.color_pair(3) | curses.A_BOLD
            )
            safe_addstr(
                stdscr,
                y_p,
                x_cur,
                f"|{_fmt_cellule_matrice(val_tot, largeur=tot_w, afficher_zero=True)}",
                attr_vt,
            )

        aide_mat = (
            " [↑/↓] Ligne  [◄/►] Mois  [ENTRÉE] Hors ab.  [P] Ponctuel  [I] Éch.  [S] Synth.  "
            "[ESPACE] Niv.  [Z] Non nuls  [X] CSV  [V/Q] Retour"
        )
        safe_addstr(stdscr, h - 2, 2, aide_mat, curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), ord("v"), ord("V"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(lignes) - 1:
            idx_sel += 1
        elif key == curses.KEY_LEFT and col_mois > 0:
            col_mois -= 1
        elif key == curses.KEY_RIGHT and col_mois < 11:
            col_mois += 1
        elif key == ord(" "):
            niveau_detail = (niveau_detail + 1) % 3
            idx_sel, scroll_y = 0, 0
        elif key in (ord("z"), ord("Z")):
            uniquement_non_nuls = not uniquement_non_nuls
            idx_sel, scroll_y = 0, 0
        elif key in (ord("x"), ord("X")):
            ok_exp, msg_exp = exporter_matrice_budget_csv(
                annee=annee, uniquement_non_nuls=uniquement_non_nuls
            )
            afficher_message_bas(stdscr, h, msg_exp, est_erreur=not ok_exp)
        elif key in (ord("s"), ord("S")):
            _afficher_popup_synthese_budget(stdscr, annee, col_mois + 1)
        elif key in (ord("p"), ord("P")) and lignes:
            l_sel = lignes[idx_sel]
            if l_sel["type"] == "compte":
                _gerer_ajustements_ponctuels(
                    stdscr,
                    draw_header_fn,
                    annee,
                    col_mois + 1,
                    l_sel["id_rubrique"],
                    l_sel["id_compte"],
                    l_sel["libelle"],
                )
        elif key in (ord("i"), ord("I")) and lignes:
            l_sel = lignes[idx_sel]
            if l_sel["type"] == "compte":
                _afficher_detail_echeancier_compte(
                    stdscr,
                    draw_header_fn,
                    annee,
                    l_sel["id_rubrique"],
                    l_sel["id_compte"],
                    f"[{l_sel['id_compte']}] {l_sel['libelle']}",
                )
            elif l_sel["type"] == "rubrique":
                _afficher_detail_echeancier_compte(
                    stdscr,
                    draw_header_fn,
                    annee,
                    l_sel["id"],
                    None,
                    l_sel["libelle"],
                )
        elif key in (10, curses.KEY_ENTER) and lignes:
            l_sel = lignes[idx_sel]
            if l_sel["type"] == "compte":
                mois_num = col_mois + 1
                val_saisie_init = l_sel["saisis_mois"][col_mois]
                ech_mois = l_sel.get("echeances_mois", [ZERO_DECIMAL] * 12)[col_mois]
                info_abo = (
                    f"Échéanciers auto ({MOIS_COURTS[col_mois]}) : {_fmt_mnt(ech_mois)} — saisissez la part hors abonnement"
                    if ech_mois != ZERO_DECIMAL
                    else ""
                )
                val_new = _saisir_montant_popup(
                    stdscr,
                    f"BUDGET {MOIS_COURTS[col_mois].upper()} {annee}",
                    f"[{l_sel['id_compte']}] {l_sel['libelle']}",
                    val_saisie_init,
                    info_sup=info_abo,
                )
                if val_new is not None:
                    ok, msg = definir_montant_budget(
                        annee, mois_num, l_sel["id_rubrique"], l_sel["id_compte"], val_new
                    )
                    if not ok:
                        afficher_message_bas(stdscr, h, msg, est_erreur=True)


def _attr_alerte_pct(pct: float | None, est_sortie: bool = True) -> int:
    """Retourne la couleur d'alerte (police seule, sans surlignage) selon le taux de consommation budgétaire."""
    if pct is None:
        return curses.color_pair(1)
    if est_sortie:
        if pct > 100.0:
            return curses.color_pair(7) | curses.A_BOLD
        if pct >= 85.0:
            return curses.color_pair(4) | curses.A_BOLD
        return curses.color_pair(6) | curses.A_BOLD
    if pct >= 100.0:
        return curses.color_pair(6) | curses.A_BOLD
    if pct >= 85.0:
        return curses.color_pair(3) | curses.A_BOLD
    return curses.color_pair(4) | curses.A_BOLD


def _attr_ecart(ecart: Decimal | float, est_sortie: bool = False, gras: bool = False) -> int:
    """Retourne la couleur de police (sans surlignage) selon le sens favorable/défavorable de l'écart."""
    v = float(ecart)
    style = curses.A_BOLD if gras else 0
    if abs(v) < 0.005:
        return curses.color_pair(1) | style
    favorable = (v < 0) if est_sortie else (v > 0)
    pair = curses.color_pair(6) if favorable else curses.color_pair(7)
    return pair | style


def _selectionner_element_liste(stdscr, draw_header_fn, titre: str, items: list[tuple[str, str]]) -> int | None:
    """Sélecteur Curses simple avec filtre rapide [F] retournant l'index choisi ou None."""
    idx_sel = 0
    scroll = 0
    filtre = ""

    while True:
        h, w = stdscr.getmaxyx()
        terme = filtre.strip().lower()
        visibles = [
            (orig_i, code, lib)
            for orig_i, (code, lib) in enumerate(items)
            if not terme or terme in code.lower() or terme in lib.lower()
        ]

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", titre)
        if filtre:
            safe_addstr(stdscr, 4, 2, f"Filtre actif : '{filtre}' ({len(visibles)}/{len(items)})", curses.color_pair(4))
        else:
            safe_addstr(stdscr, 4, 2, f"{len(visibles)} élément(s) disponible(s)", curses.A_DIM)

        max_rows = max(1, h - 9)
        if not visibles:
            idx_sel, scroll = 0, 0
            safe_addstr(stdscr, 6, 4, "Aucun élément correspondant ([F] modifier filtre).", curses.A_DIM)
        else:
            if idx_sel >= len(visibles):
                idx_sel = len(visibles) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            for rel, (_, code, lib) in enumerate(visibles[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = 6 + rel
                pref = "> " if reel == idx_sel else "  "
                txt = f"{pref}{code:<10} | {lib}" if code else f"{pref}{lib}"
                attr = curses.color_pair(2) | curses.A_BOLD if reel == idx_sel else curses.color_pair(1)
                safe_addstr(stdscr, y, 2, txt[: max(1, w - 4)], attr)

        safe_addstr(stdscr, h - 2, 2, " [↑/↓] Choisir  [ENTRÉE] Valider  [F] Filtrer  [Q / ESC] Annuler ", curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(visibles) - 1:
            idx_sel += 1
        elif key in (ord("f"), ord("F")):
            safe_addstr(stdscr, h - 1, 2, " Filtre (vide = tout) : ", curses.color_pair(4) | curses.A_BOLD)
            res = saisir_texte_utf8(stdscr, h - 1, 26, 26, valeur_init=filtre, retourner_none_si_echap=True)
            if res is not None:
                filtre = res.strip()
                idx_sel, scroll = 0, 0
        elif key in (10, curses.KEY_ENTER) and visibles:
            return visibles[idx_sel][0]


def _assistant_nouveau_transfert(
    stdscr,
    draw_header_fn,
    annee: int,
    mois_source_init: int | None = None,
    rubrique_source_init: dict | None = None,
    compte_source_init: dict | None = None,
):
    """Assistant guidé pour créer un transfert budgétaire intra-mois ou inter-mois."""
    from utils.periodes import NOMS_MOIS_FR

    rubriques = obtenir_rubriques_budgetables()
    mois_items = [(f"{m:02d}", NOMS_MOIS_FR[m - 1]) for m in range(1, 13)]

    # 1. Mois source (pré-sélectionné si lancé depuis un compte d'un mois)
    if mois_source_init is not None:
        mois_src = int(mois_source_init)
    else:
        idx_ms = _selectionner_element_liste(stdscr, draw_header_fn, "TRANSFERT (1/5) : MOIS SOURCE", mois_items)
        if idx_ms is None:
            return
        mois_src = idx_ms + 1

    # 2. Rubrique + Compte source (pré-sélectionnés si lancés depuis un compte)
    rub_items = [("", r["libelle"]) for r in rubriques]
    if rubrique_source_init is not None and compte_source_init is not None:
        rub_src = rubrique_source_init
        cpt_src = compte_source_init
    else:
        idx_rs = _selectionner_element_liste(stdscr, draw_header_fn, "TRANSFERT (2/5) : RUBRIQUE SOURCE", rub_items)
        if idx_rs is None:
            return
        rub_src = rubriques[idx_rs]
        cpts_src = lister_comptes_eligibles_rubrique(annee, rub_src)
        b_src = charger_budget_mois(annee, mois_src)
        cpts_src_items = [
            (
                c["id_compte"],
                f"{c['libelle']}  (Prévu {MOIS_COURTS[mois_src-1]}: {_fmt_mnt(b_src.get((rub_src['id'], c['id_compte']), ZERO_DECIMAL))})",
            )
            for c in cpts_src
        ]
        idx_cs = _selectionner_element_liste(stdscr, draw_header_fn, "TRANSFERT (2/5) : COMPTE SOURCE À DIMINUER", cpts_src_items)
        if idx_cs is None:
            return
        cpt_src = cpts_src[idx_cs]

    # 3. Mois cible
    idx_mc = _selectionner_element_liste(stdscr, draw_header_fn, "TRANSFERT (3/5) : MOIS CIBLE", mois_items)
    if idx_mc is None:
        return
    mois_cib = idx_mc + 1

    # 4. Rubrique + Compte cible
    idx_rc = _selectionner_element_liste(stdscr, draw_header_fn, "TRANSFERT (4/5) : RUBRIQUE CIBLE", rub_items)
    if idx_rc is None:
        return
    rub_cib = rubriques[idx_rc]
    cpts_cib = lister_comptes_eligibles_rubrique(annee, rub_cib)
    b_cib = charger_budget_mois(annee, mois_cib)
    cpts_cib_items = [
        (
            c["id_compte"],
            f"{c['libelle']}  (Prévu {MOIS_COURTS[mois_cib-1]}: {_fmt_mnt(b_cib.get((rub_cib['id'], c['id_compte']), ZERO_DECIMAL))})",
        )
        for c in cpts_cib
    ]
    idx_cc = _selectionner_element_liste(stdscr, draw_header_fn, "TRANSFERT (4/5) : COMPTE CIBLE À AUGMENTER", cpts_cib_items)
    if idx_cc is None:
        return
    cpt_cib = cpts_cib[idx_cc]

    # 5. Montant + Motif
    mnt = _saisir_montant_popup(
        stdscr,
        "TRANSFERT (5/5) : MONTANT",
        f"{cpt_src['id_compte']} ({MOIS_COURTS[mois_src-1]}) → {cpt_cib['id_compte']} ({MOIS_COURTS[mois_cib-1]})",
        ZERO_DECIMAL,
    )
    if mnt is None or mnt <= ZERO_DECIMAL:
        return

    h, w = stdscr.getmaxyx()
    pop_w = min(68, max(46, w - 4))
    win = curses.newwin(7, pop_w, max(1, (h - 7) // 2), max(1, (w - pop_w) // 2))
    win.box()
    safe_addstr(win, 0, 2, " MOTIF DU TRANSFERT (FACULTATIF) ", curses.color_pair(4) | curses.A_BOLD)
    safe_addstr(win, 2, 2, f"Transfert de {_fmt_mnt(mnt)} : {cpt_src['id_compte']} → {cpt_cib['id_compte']}")
    safe_addstr(win, 4, 2, "Motif :")
    win.refresh()
    motif = saisir_texte_utf8(win, 4, 10, pop_w - 14, valeur_init="", retourner_none_si_echap=True)
    if motif is None:
        return

    ok, msg = creer_transfert_budget(
        annee=annee,
        mois_source=mois_src,
        id_rubrique_source=rub_src["id"],
        id_compte_source=cpt_src["id_compte"],
        mois_cible=mois_cib,
        id_rubrique_cible=rub_cib["id"],
        id_compte_cible=cpt_cib["id_compte"],
        montant=mnt,
        motif=motif,
    )
    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


def _afficher_assistant_equilibrage_auto(
    stdscr,
    draw_header_fn,
    annee: int,
    date_debut: str,
    date_fin: str,
    libelle_periode: str,
):
    """Propose des transferts d'équilibrage sur les charges décaissables (CAF brute) avec validation à la carte."""
    plan = proposer_equilibrage_budget_periode(
        annee=annee,
        date_debut=date_debut,
        date_fin=date_fin,
        libelle_periode=libelle_periode,
    )
    propositions = plan["propositions"]
    coches = [True] * len(propositions)
    idx_sel = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        draw_header_fn(
            stdscr,
            "BUD",
            f"ÉQUILIBRAGE AUTO (CHARGES DÉCAISSABLES) — {libelle_periode.upper()}",
        )
        safe_addstr(
            stdscr,
            4,
            2,
            f"Période : {libelle_periode} ({date_debut} → {date_fin})   |   "
            f"Imputation sur : {MOIS_COURTS[plan['mois_imputation'] - 1]} {annee}",
            curses.color_pair(3) | curses.A_BOLD,
        )
        safe_addstr(
            stdscr,
            5,
            2,
            f"Dépassements : {_fmt_mnt(plan['total_depassements'])}   |   "
            f"Fongibles dispo : {_fmt_mnt(plan['total_excedents'])}   |   "
            f"Couvert : {_fmt_mnt(plan['total_couvert'])}   |   "
            f"Reste non couvert : {_fmt_mnt(plan['reste_non_couvert'])}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        cpt_exc = plan.get("compte_excedent_treso", "51240")
        info_fong = (
            f"Sanctuarisés protégés : {plan.get('nb_comptes_sanctuarises', 0)} cpte(s) "
            f"({_fmt_mnt(plan.get('total_excedents_sanctuarises', ZERO_DECIMAL))})   |   "
            f"Réserve {cpt_exc} : {_fmt_mnt(plan.get('solde_excedent_treso', ZERO_DECIMAL))}"
        )
        if plan.get("utilise_excedent_treso", ZERO_DECIMAL) > ZERO_DECIMAL:
            info_fong += f" → {_fmt_mnt(plan.get('solde_excedent_treso_apres', ZERO_DECIMAL))}"
        safe_addstr(stdscr, 6, 2, info_fong[: max(1, w - 4)], curses.color_pair(3))

        y_hdr = 8
        larg_cpt = min(28, max(16, (w - 48) // 2))
        hdr = (
            f"      {'PASSE':<11} | {'SOURCE EXCÉDENTAIRE':<{larg_cpt}} | "
            f"{'CIBLE EN DÉPASSEMENT':<{larg_cpt}} | {'MONTANT':>12}"
        )
        safe_addstr(stdscr, y_hdr, 2, hdr[: max(1, w - 4)], curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 4)
        if not propositions:
            safe_addstr(
                stdscr,
                y_hdr + 2,
                4,
                "Aucun transfert d'équilibrage à proposer (0 dépassement ou 0 excédent fongible / réserve 51240).",
                curses.color_pair(6) | curses.A_BOLD,
            )
            idx_sel, scroll = 0, 0
        else:
            if idx_sel >= len(propositions):
                idx_sel = len(propositions) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1
            for rel, p in enumerate(propositions[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_hdr + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                chk = "[X]" if coches[reel] else "[ ]"
                tag_p = (p.get("tag_passe") or p.get("passe") or "TRANSFERT")[:11]
                src_s = f"{p['id_compte_source']} {p['libelle_source']}"[:larg_cpt]
                cib_s = f"{p['id_compte_cible']} {p['libelle_cible']}"[:larg_cpt]
                row_txt = (
                    f"{pref}{chk} {tag_p:<11} | {src_s:<{larg_cpt}} | "
                    f"{cib_s:<{larg_cpt}} | {_fmt_mnt(p['montant']):>12}"
                )
                if reel == idx_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif not coches[reel]:
                    attr = curses.A_DIM
                elif p.get("type_proposition") == "AJUSTEMENT_TRESO":
                    attr = curses.color_pair(4)
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, y, 2, row_txt[: max(1, w - 4)], attr)

        nb_sel = sum(1 for c in coches if c)
        aide = (
            f" [↑/↓] Naviguer  [ESPACE] Cocher/Décocher  [T] Tout  [V/ENTRÉE] Appliquer ({nb_sel})  [Q / ESC] Annuler "
            if propositions
            else " [Q / ESC] Retour "
        )
        safe_addstr(stdscr, h - 2, 2, aide, curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(propositions) - 1:
            idx_sel += 1
        elif key == ord(" ") and propositions:
            coches[idx_sel] = not coches[idx_sel]
        elif key in (ord("t"), ord("T")) and propositions:
            tout_coche = all(coches)
            coches = [not tout_coche] * len(propositions)
        elif key in (ord("v"), ord("V"), 10, 13, curses.KEY_ENTER) and propositions:
            sel = [p for p, c in zip(propositions, coches) if c]
            if not sel:
                afficher_message_bas(stdscr, h, "Aucun transfert coché.", est_erreur=True)
                continue
            tot_treso_sel = sum(
                (p["montant"] for p in sel if p.get("type_proposition") == "AJUSTEMENT_TRESO"),
                ZERO_DECIMAL,
            )
            gen_vir = False
            if tot_treso_sel > ZERO_DECIMAL:
                cpt_bq = plan.get("compte_banque_courant", "51210")
                gen_vir = confirmer_action_popup(
                    stdscr,
                    f"Générer aussi le virement comptable {cpt_exc} -> {cpt_bq} ({tot_treso_sel:.2f} €) au Journal ?",
                )
            ok, msg, _ = appliquer_equilibrage_budget(
                annee, sel, generer_virement_51240=gen_vir
            )
            afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            if ok:
                return


def _afficher_transferts_budget(
    stdscr,
    draw_header_fn,
    annee: int,
    date_debut: str | None = None,
    date_fin: str | None = None,
    libelle_periode: str = "",
):
    """Écran de gestion et d'historique des transferts budgétaires (virements de crédits)."""
    idx_sel = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        transferts = lister_transferts_budget(annee)

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", f"TRANSFERTS BUDGÉTAIRES & HISTORIQUE ({annee})")
        safe_addstr(
            stdscr,
            4,
            2,
            "Les transferts ajustent le budget révisé (intra-mois ou inter-mois) sans écraser votre budget de référence.",
            curses.color_pair(3),
        )

        y_hdr = 6
        larg_motif = max(14, w - 96)
        hdr = (
            f"  {'DATE':<10} | {'SOURCE (MOIS / CPT)':<26} | {'CIBLE (MOIS / CPT)':<26} | "
            f"{'MONTANT':>12} | {'MOTIF':<{larg_motif}}"
        )
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 5)
        if not transferts:
            idx_sel, scroll = 0, 0
            safe_addstr(
                stdscr,
                y_hdr + 2,
                4,
                "Aucun transfert budgétaire enregistré sur cet exercice. Appuyez sur [N] pour créer un transfert.",
                curses.A_DIM,
            )
        else:
            if idx_sel >= len(transferts):
                idx_sel = len(transferts) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            for rel, t in enumerate(transferts[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_hdr + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                src_s = f"{MOIS_COURTS[t['mois_source']-1]} {t['id_compte_source']} {t['libelle_compte_source']}"[:26]
                cib_s = f"{MOIS_COURTS[t['mois_cible']-1]} {t['id_compte_cible']} {t['libelle_compte_cible']}"[:26]
                row_txt = (
                    f"{pref}{t['date_transfert']:<10} | {src_s:<26} | {cib_s:<26} | "
                    f"{_fmt_mnt(t['montant']):>12} | {t['motif'][:larg_motif]:<{larg_motif}}"
                )
                attr = curses.color_pair(2) | curses.A_BOLD if reel == idx_sel else curses.color_pair(1)
                safe_addstr(stdscr, y, 2, row_txt, attr)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Naviguer  [N] Nouveau transfert  [E] Équilibrage auto (charges)  [S] Annuler/Supprimer  [Q / ESC] Retour ",
            curses.A_BOLD,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(transferts) - 1:
            idx_sel += 1
        elif key in (ord("n"), ord("N")):
            _assistant_nouveau_transfert(stdscr, draw_header_fn, annee)
        elif key in (ord("e"), ord("E")):
            _afficher_assistant_equilibrage_auto(
                stdscr,
                draw_header_fn,
                annee,
                date_debut or f"01/01/{annee}",
                date_fin or f"31/12/{annee}",
                libelle_periode or f"Exercice {annee}",
            )
        elif key in (ord("s"), ord("S")) and transferts:
            t_sel = transferts[idx_sel]
            safe_addstr(
                stdscr,
                h - 1,
                2,
                f" Supprimer le transfert #{t_sel['id_transfert']} de {_fmt_mnt(t_sel['montant'])} ? [O] Oui / [N] Non ",
                curses.color_pair(4) | curses.A_REVERSE,
            )
            stdscr.refresh()
            if stdscr.getch() in (ord("o"), ord("O")):
                ok, msg = supprimer_transfert_budget(t_sel["id_transfert"])
                afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


def _afficher_atterrissage_exercice(stdscr, draw_header_fn, annee: int):
    """Écran d'Atterrissage fin d'année (Forecast) : Réalisé à date + Prévu révisé restant."""
    idx_sel = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        att = calculer_atterrissage_exercice(annee)
        lignes = att["lignes"]

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", f"ATTERRISSAGE FIN D'ANNÉE / FORECAST ({annee})")
        safe_addstr(
            stdscr,
            4,
            2,
            f"Projection au 31/12/{annee} = Réalisé au {att['date_coupure']} + Budget révisé restant jusqu'au 31/12",
            curses.color_pair(3) | curses.A_BOLD,
        )

        y_hdr = 6
        larg_lib = min(44, max(20, w - 78))
        hdr = (
            f"  {'RUBRIQUE / SOUS-TOTAL':<{larg_lib}} | {'BUDGET AN':>12} | "
            f"{'RÉAL. DATE':>12} | {'RESTE PRÉV':>12} | {'ATTERR. 31/12':>13} | {'ÉCART':>12}"
        )
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        y_stat = h - 4
        max_rows = max(1, h - y_hdr - 7)
        if idx_sel >= len(lignes):
            idx_sel = max(0, len(lignes) - 1)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        y = y_hdr + 1
        for rel, l in enumerate(lignes[scroll : scroll + max_rows]):
            reel = scroll + rel
            if rel > 0 and l["type"] == "total" and l.get("niveau") == "final":
                y += 1
            if y >= y_stat - 1:
                break
            pref = "> " if reel == idx_sel else "  "
            row_left = (
                f"{pref}{l['libelle'][:larg_lib]:<{larg_lib}} | "
                f"{_fmt_mnt(l['budget_annuel']):>12} | {_fmt_mnt(l['realise_a_date']):>12} | "
                f"{_fmt_mnt(l['prevu_restant']):>12} | {_fmt_mnt(l['atterrissage']):>13} | "
            )
            ecart_txt = f"{_fmt_ecart(l['ecart']):>12}"
            if reel == idx_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif l["type"] == "total":
                attr = curses.color_pair(4) | curses.A_BOLD
            else:
                attr = curses.color_pair(1)
            if reel == idx_sel or l.get("sens") == "SOLDE_OUVERTURE":
                attr_ecart = attr
            else:
                est_sortie = (
                    l["type"] == "rubrique"
                    and l.get("sens") in ("DEBIT_MOINS_CREDIT", "DEBIT_ONLY")
                )
                attr_ecart = _attr_ecart(
                    l["ecart"], est_sortie=est_sortie, gras=(l["type"] == "total")
                )
            safe_addstr(stdscr, y, 2, row_left, attr)
            safe_addstr(stdscr, y, 2 + len(row_left), ecart_txt, attr_ecart)
            y += 1

        safe_addstr(stdscr, y_stat - 1, 2, "─" * max(10, w - 4), curses.A_DIM)
        txt_stat = (
            f" Tréso Budget 31/12 : {_fmt_mnt(att['treso_budget_fin_an'])}  |  "
            f"Tréso Estimée 31/12 : {_fmt_mnt(att['treso_atterrissage_fin_an'])} "
            f"({_fmt_ecart(att['ecart_treso_fin_an'])})  |  Flux estimé : [{att['statut_atterrissage']}] "
        )
        safe_addstr(stdscr, y_stat, 2, txt_stat, _attr_statut(att["statut_atterrissage"]))
        safe_addstr(stdscr, h - 2, 2, " [↑/↓] Défiler  [Q / ESC] Retour ", curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(lignes) - 1:
            idx_sel += 1


def _afficher_detail_suivi_rubrique(
    stdscr,
    draw_header_fn,
    annee: int,
    ligne: dict,
    libelle_periode: str,
    mois_editable: int | None = None,
):
    """Drill-down Prévu vs Réalisé compte par compte (5 chiffres) pour une rubrique."""
    idx_sel = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        comptes = ligne.get("details_comptes", [])

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", "DÉTAIL PAR COMPTE — PRÉVU VS RÉALISÉ")
        safe_addstr(
            stdscr,
            4,
            2,
            f"Rubrique : {ligne['libelle']}   |   Période : {libelle_periode}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        est_sortie_rub = ligne.get("sens") in ("DEBIT_MOINS_CREDIT", "DEBIT_ONLY")
        txt_res_gauche = (
            f"Prévu : {_fmt_mnt(ligne['prevu'])}   |   "
            f"Réalisé : {_fmt_mnt(ligne['realise'])}   |   Écart : "
        )
        txt_res_ecart = f"{_fmt_ecart(ligne['ecart'])} ({_fmt_pct(ligne['pct'])})"
        safe_addstr(stdscr, 5, 2, txt_res_gauche, curses.color_pair(3))
        safe_addstr(
            stdscr,
            5,
            2 + len(txt_res_gauche),
            txt_res_ecart,
            _attr_ecart(ligne["ecart"], est_sortie=est_sortie_rub),
        )

        y_hdr = 7
        larg_lib = min(40, max(20, w - 67))
        hdr = (
            f"  {'COMPTE':<7} | {'LIBELLÉ COMPTE':<{larg_lib}} | "
            f"{'PRÉVU':>13} | {'RÉALISÉ':>13} | {'% RÉAL':>7} | {'ÉCART':>13}"
        )
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 5)
        if not comptes:
            safe_addstr(
                stdscr,
                y_hdr + 2,
                4,
                "Aucun budget ni mouvement sur cette période. Appuyez sur [E] pour saisir les comptes de cette rubrique.",
                curses.color_pair(4) | curses.A_BOLD,
            )
            idx_sel, scroll = 0, 0
        else:
            if idx_sel >= len(comptes):
                idx_sel = len(comptes) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            for rel, c in enumerate(comptes[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_hdr + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                rep_c = c.get("report_n_moins_1", ZERO_DECIMAL)
                aju_c = c.get("ajustement_net", ZERO_DECIMAL)
                trf_c = c.get("transfert_net", ZERO_DECIMAL)
                lib_c = c["libelle_compte"]
                if rep_c != ZERO_DECIMAL:
                    lib_c = f"{lib_c} [Rep:{_fmt_ecart(rep_c)}]"
                if aju_c != ZERO_DECIMAL:
                    lib_c = f"{lib_c} [Aj:{_fmt_ecart(aju_c)}]"
                if trf_c != ZERO_DECIMAL:
                    lib_c = f"{lib_c} [Trf:{_fmt_ecart(trf_c)}]"
                est_sortie = ligne.get("sens") in ("DEBIT_MOINS_CREDIT", "DEBIT_ONLY")
                row_left = (
                    f"{pref}{c['id_compte']:<7} | {lib_c[:larg_lib]:<{larg_lib}} | "
                    f"{_fmt_mnt(c['prevu']):>13} | {_fmt_mnt(c['realise']):>13} | "
                )
                pct_txt = f"{_fmt_pct(c['pct']):>7}"
                sep_ecart = " | "
                ecart_txt = f"{_fmt_ecart(c['ecart']):>13}"
                attr = curses.color_pair(2) | curses.A_BOLD if reel == idx_sel else curses.color_pair(1)
                attr_pct = attr if reel == idx_sel else _attr_alerte_pct(c["pct"], est_sortie=est_sortie)
                attr_ecart = (
                    attr
                    if reel == idx_sel
                    else _attr_ecart(c["ecart"], est_sortie=est_sortie)
                )
                x_pct = 2 + len(row_left)
                x_sep = x_pct + len(pct_txt)
                safe_addstr(stdscr, y, 2, row_left, attr)
                safe_addstr(stdscr, y, x_pct, pct_txt, attr_pct)
                safe_addstr(stdscr, y, x_sep, sep_ecart, attr)
                safe_addstr(stdscr, y, x_sep + len(sep_ecart), ecart_txt, attr_ecart)

        btn_edit = (
            "  [E] Saisir/Éditer ce mois"
            if mois_editable is not None
            else "  [E] Saisir/Éditer modèle type"
        )
        safe_addstr(
            stdscr,
            h - 2,
            2,
            f" [↑/↓] Défiler  [ENTRÉE/G] Grand Livre{btn_edit}  [Q / ESC] Retour ",
            curses.A_BOLD,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(comptes) - 1:
            idx_sel += 1
        elif key in (10, 13, curses.KEY_ENTER, ord("g"), ord("G")) and comptes:
            afficher_grand_livre(
                stdscr, draw_header_fn, compte_initial=comptes[idx_sel]["id_compte"]
            )
        elif key in (ord("e"), ord("E")):
            mois_cible = mois_editable if mois_editable is not None else 0
            lib_cible = libelle_periode if mois_editable is not None else "Modèle mensuel type"
            _editer_comptes_rubrique_mois(
                stdscr, draw_header_fn, annee, mois_cible, ligne, lib_cible
            )
            return


def _afficher_detail_cause_audit(stdscr, item: dict):
    """Pop-up détaillant une cause de désalignement Budget <-> Trésorerie (lignes + piste de correction)."""
    h, w = stdscr.getmaxyx()
    lignes_ec = item.get("lignes") or []
    pop_h = min(h - 4, max(13, 12 + len(lignes_ec)))
    pop_w = min(w - 4, max(62, 86))
    y0 = max(1, (h - pop_h) // 2)
    x0 = max(1, (w - pop_w) // 2)

    win = curses.newwin(pop_h, pop_w, y0, x0)
    win.box()
    safe_addstr(
        win,
        0,
        2,
        f" DIAGNOSTIC AUDIT — {item['reference']} ({item['date']}) ",
        curses.color_pair(4) | curses.A_BOLD,
    )
    safe_addstr(win, 2, 2, f"Libellé : {item['libelle'][: pop_w - 14]}", curses.A_BOLD)
    safe_addstr(
        win,
        3,
        2,
        f"Impact Tréso : {_fmt_ecart(item['impact_treso'])}  |  "
        f"Impact Budget : {_fmt_ecart(item['impact_budget'])}  |  "
        f"Écart : {_fmt_ecart(item['ecart'])}",
        curses.color_pair(7) | curses.A_BOLD if item["ecart"] != ZERO_DECIMAL else curses.color_pair(4),
    )
    safe_addstr(win, 5, 2, f"Cause   : {item['cause'][: pop_w - 14]}", curses.color_pair(4) | curses.A_BOLD)
    safe_addstr(win, 6, 2, f"Conseil : {item['conseil'][: pop_w - 14]}", curses.color_pair(3))

    if lignes_ec:
        safe_addstr(win, 8, 2, f"  {'COMPTE':<8} | {'DÉBIT':>13} | {'CRÉDIT':>13}", curses.color_pair(3) | curses.A_UNDERLINE)
        y_l = 9
        for cpt, deb, cred in lignes_ec:
            if y_l >= pop_h - 2:
                break
            deb_s = _fmt_mnt(deb) if deb > ZERO_DECIMAL else "—"
            cred_s = _fmt_mnt(cred) if cred > ZERO_DECIMAL else "—"
            safe_addstr(win, y_l, 2, f"  {cpt:<8} | {deb_s:>13} | {cred_s:>13}")
            y_l += 1

    safe_addstr(win, pop_h - 2, 2, " [ENTRÉE / Q / ESC] Fermer ", curses.A_DIM)
    win.refresh()
    win.getch()


def _afficher_controle_alignement_tresorerie(
    stdscr, draw_header_fn, annee: int, date_debut: str, date_fin: str
):
    """Écran de contrôle et d'audit automatique d'alignement Budget <-> Échéanciers <-> Trésorerie."""
    idx_sel = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        audit = auditer_causes_desalignement_tresorerie(
            annee=annee, date_debut=date_debut, date_fin=date_fin
        )
        ctrl = audit["controle"]
        causes = audit["causes"]

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", f"CONTRÔLE & AUDIT ALIGNEMENT BUDGET ↔ TRÉSORERIE ({annee})")

        if ctrl["est_aligne"]:
            statut_txt = " [OK] Comptabilité budgétaire, échéanciers et trésorerie parfaitement alignés "
            attr_st = curses.color_pair(6) | curses.A_BOLD
        else:
            statut_txt = f" [!] Désalignement détecté — {len(causes)} cause(s) identifiée(s) par l'audit automatique "
            attr_st = curses.color_pair(7) | curses.A_BOLD
        safe_addstr(stdscr, 4, 2, statut_txt, attr_st)

        # Bloc 1 : Identité de bouclage Réalisé <-> Trésorerie
        safe_addstr(
            stdscr,
            6,
            2,
            f"1. BOUCLAGE RÉALISÉ ↔ TRÉSORERIE ({date_debut} → {date_fin})",
            curses.color_pair(3) | curses.A_BOLD | curses.A_UNDERLINE,
        )
        safe_addstr(
            stdscr,
            7,
            4,
            f"Tréso initiale [AN] : {_fmt_mnt(ctrl['treso_initiale']):>14}   |   "
            f"Flux prévu période : {_fmt_ecart(ctrl['flux_prevu']):>14}",
        )
        safe_addstr(
            stdscr,
            8,
            4,
            f"Écart (Réal - Prév) : {_fmt_ecart(ctrl['ecart_flux']):>14}   |   "
            f"Tréso attendue fin : {_fmt_mnt(ctrl['treso_attendue_fin']):>14}",
        )
        attr_ec = (
            curses.color_pair(6) | curses.A_BOLD
            if abs(ctrl["ecart_bouclage_treso"]) < Decimal("0.01")
            else curses.color_pair(7) | curses.A_BOLD
        )
        safe_addstr(
            stdscr,
            9,
            4,
            f"Solde réel Tréso    : {_fmt_mnt(ctrl['solde_reel_treso']):>14}   |   "
            f"Écart bouclage     : ",
        )
        safe_addstr(
            stdscr,
            9,
            64,
            f"{_fmt_ecart(ctrl['ecart_bouclage_treso']):>14}",
            attr_ec,
        )

        # Bloc 2 : Audit automatique des causes (Pièces Journal + Échéances + Abonnements sans échéances)
        titre_b2 = f"2. AUDIT DES CAUSES ({ctrl['nb_echeances_controlees']} échéance(s) contrôlée(s))"
        if abs(ctrl["ecart_bouclage_treso"]) >= Decimal("0.01"):
            if audit["ecart_reel_explique_100pct"]:
                titre_b2 += " — 100 % de l'écart expliqué"
            else:
                titre_b2 += f" — Pièces trouvées : {_fmt_ecart(audit['somme_ecarts_pieces'])}"
        safe_addstr(
            stdscr,
            11,
            2,
            titre_b2[: max(20, w - 4)],
            curses.color_pair(3) | curses.A_BOLD | curses.A_UNDERLINE,
        )

        y_list = 13
        max_rows = max(1, h - y_list - 4)
        if not causes:
            safe_addstr(
                stdscr,
                y_list,
                4,
                "✓ 0 anomalie : toutes les pièces du Journal et les échéances d'abonnements sont alignées sur la trésorerie.",
                curses.color_pair(6) | curses.A_BOLD,
            )
            idx_sel, scroll = 0, 0
        else:
            larg_lib = min(24, max(14, (w - 64) // 2))
            larg_cause = max(20, w - larg_lib - 46)
            hdr = (
                f"  {'SOURCE':<11} | {'DATE':<10} | {'LIBELLÉ':<{larg_lib}} | "
                f"{'ÉCART':>11} | {'CAUSE PROBABLE':<{larg_cause}}"
            )
            safe_addstr(stdscr, y_list, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)
            if idx_sel >= len(causes):
                idx_sel = len(causes) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1
            for rel, cs in enumerate(causes[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_list + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                ec_s = _fmt_ecart(cs["ecart"]) if cs["ecart"] != ZERO_DECIMAL else "—"
                row_txt = (
                    f"{pref}{cs['reference']:<11} | {cs['date'][:10]:<10} | "
                    f"{cs['libelle'][:larg_lib]:<{larg_lib}} | {ec_s:>11} | "
                    f"{cs['cause'][:larg_cause]:<{larg_cause}}"
                )
                if reel == idx_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif cs["categorie"] == "ABONNEMENT":
                    attr = curses.color_pair(4)
                else:
                    attr = curses.color_pair(7)
                safe_addstr(stdscr, y, 2, row_txt[: max(10, w - 4)], attr)

        aide_ctrl = (
            " [↑/↓] Naviguer  [ENTRÉE] Diagnostic & Conseil  [Q / ESC / C] Retour "
            if causes
            else " [Q / ESC / C] Retour "
        )
        safe_addstr(stdscr, h - 2, 2, aide_ctrl, curses.A_BOLD)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), ord("c"), ord("C"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(causes) - 1:
            idx_sel += 1
        elif key in (10, 13, curses.KEY_ENTER) and causes:
            _afficher_detail_cause_audit(stdscr, causes[idx_sel])


def _afficher_decomposition_budget_periode(
    stdscr,
    draw_header_fn,
    annee: int,
    mode_periode: str,
    valeur_periode: int,
    date_debut_libre: str | None = None,
    date_fin_libre: str | None = None,
):
    """Vue complète en 5 couches : Abonn., Hors abonn., Ajust. ponctuels, Transferts, Report N-1 -> Total."""
    idx_sel = 0
    scroll = 0
    tout_deplier = False
    rubriques_depliees: set[str] = set()

    while True:
        h, w = stdscr.getmaxyx()
        date_debut, date_fin, libelle_periode = obtenir_bornes_periode(
            annee,
            mode=mode_periode,
            valeur=valeur_periode,
            date_debut_libre=date_debut_libre,
            date_fin_libre=date_fin_libre,
        )
        decomp = calculer_decomposition_budget_periode(
            annee=annee, date_debut=date_debut, date_fin=date_fin
        )

        # Construction de la liste affichable (rubriques + comptes si dépliés + sous-totaux)
        lignes_aff: list[dict] = []
        for l in decomp["lignes"]:
            lignes_aff.append(l)
            if l["type"] == "rubrique" and (tout_deplier or l["id"] in rubriques_depliees):
                for c in l.get("details_comptes", []):
                    lignes_aff.append(
                        {
                            "type": "compte",
                            "id": f"{l['id']}__{c['id_compte']}",
                            "id_rubrique": l["id"],
                            "id_compte": c["id_compte"],
                            "libelle": f"  {c['id_compte']} {c['libelle_compte']}",
                            "echeances_abo": c["echeances_abo"],
                            "hors_abonn": c["hors_abonn"],
                            "ajustements": c["ajustements"],
                            "transferts": c["transferts"],
                            "report_n_moins_1": c["report_n_moins_1"],
                            "total": c["total"],
                        }
                    )

        stdscr.clear()
        draw_header_fn(
            stdscr, "BUD", f"DÉCOMPOSITION DU BUDGET (5 COUCHES) — {annee}"
        )
        mode_vue = "Déplié (comptes)" if tout_deplier else "Rubriques ([ENTRÉE] déplier)"
        safe_addstr(
            stdscr,
            4,
            2,
            f"Période : {libelle_periode} ({date_debut} → {date_fin}, {decomp['nb_mois']} mois)   |   Vue : {mode_vue}",
            curses.color_pair(3) | curses.A_BOLD,
        )

        y_hdr = 6
        col_w = 10
        tot_w = 11
        larg_lib = min(38, max(16, w - (5 * (col_w + 3) + tot_w + 8)))
        hdr = (
            f"  {'RUBRIQUE / COMPTE':<{larg_lib}} | {'ABONN.':>{col_w}} | "
            f"{'HORS AB.':>{col_w}} | {'AJUST.':>{col_w}} | {'TRANSF.':>{col_w}} | "
            f"{'REP. N-1':>{col_w}} | {'TOTAL PRÉVU':>{tot_w}}"
        )
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows = max(1, h - y_hdr - 6)
        if not lignes_aff:
            idx_sel, scroll = 0, 0
        else:
            if idx_sel >= len(lignes_aff):
                idx_sel = len(lignes_aff) - 1
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            def _c(v: Decimal, signe: bool = False, est_tot: bool = False) -> str:
                if est_tot:
                    return f"{'—':>{col_w}}"
                if abs(float(v)) < 0.005:
                    return f"{'—':>{col_w}}"
                txt = f"{float(v):+.2f}" if signe else f"{float(v):.2f}"
                if len(txt) > col_w:
                    txt = f"{float(v):+.0f}" if signe else f"{float(v):.0f}"
                return f"{txt:>{col_w}}"

            for rel, l in enumerate(lignes_aff[scroll : scroll + max_rows]):
                reel = scroll + rel
                y = y_hdr + 1 + rel
                pref = "> " if reel == idx_sel else "  "
                ltype = l["type"]
                est_tot = ltype == "total"
                if ltype == "rubrique":
                    marq = "▾ " if (tout_deplier or l["id"] in rubriques_depliees) else "▸ "
                    lib_s = f"{marq}{l['libelle']}"
                else:
                    lib_s = l["libelle"]
                tot_s = f"{float(l['total']):,.2f}".replace(",", " ")
                if len(tot_s) > tot_w:
                    tot_s = f"{float(l['total']):,.0f}".replace(",", " ")

                row_txt = (
                    f"{pref}{lib_s[:larg_lib]:<{larg_lib}} | "
                    f"{_c(l['echeances_abo'], False, est_tot)} | "
                    f"{_c(l['hors_abonn'], False, est_tot)} | "
                    f"{_c(l['ajustements'], True, est_tot)} | "
                    f"{_c(l['transferts'], True, est_tot)} | "
                    f"{_c(l['report_n_moins_1'], True, est_tot)} | "
                    f"{tot_s:>{tot_w}}"
                )
                if reel == idx_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif est_tot:
                    attr = curses.color_pair(4) | curses.A_BOLD
                elif ltype == "rubrique":
                    attr = curses.color_pair(3) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(stdscr, y, 2, row_txt[: max(10, w - 4)], attr)

        y_stat = h - 4
        safe_addstr(stdscr, y_stat - 1, 2, "─" * max(10, w - 4), curses.A_DIM)
        txt_eq = (
            f" Période : CAF brute = {_fmt_mnt(decomp['valeurs'].get('caf_brute', ZERO_DECIMAL))}  |  "
            f"CAF nette = {_fmt_mnt(decomp['valeurs'].get('caf_nette', ZERO_DECIMAL))}  |  "
            f"Flux prévu = {_fmt_ecart(decomp['flux_prevu'])} [{decomp['statut']}] "
        )
        safe_addstr(stdscr, y_stat, 2, txt_eq, _attr_statut(decomp["statut"]))

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Ligne  [ENTRÉE] Déplier rubrique  [ESPACE] Tout déplier  [P] Période  [◄/►]  [Q / ESC / L] Retour ",
            curses.A_BOLD,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), ord("l"), ord("L"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(lignes_aff) - 1:
            idx_sel += 1
        elif key == ord(" "):
            tout_deplier = not tout_deplier
            if not tout_deplier:
                rubriques_depliees.clear()
            idx_sel, scroll = 0, 0
        elif key in (10, 13, curses.KEY_ENTER) and lignes_aff:
            l_sel = lignes_aff[idx_sel]
            if l_sel["type"] == "rubrique":
                rid = l_sel["id"]
                if rid in rubriques_depliees:
                    rubriques_depliees.remove(rid)
                else:
                    rubriques_depliees.add(rid)
        elif key in (ord("p"), ord("P")):
            if mode_periode == "A_CE_JOUR":
                mode_periode = "MOIS"
                valeur_periode = mois_initial_pour_exercice(annee)
            elif mode_periode == "MOIS":
                mode_periode = "TRIMESTRE"
                valeur_periode = trimestre_initial_pour_exercice(annee)
            elif mode_periode == "TRIMESTRE":
                mode_periode = "EXERCICE"
                valeur_periode = 1
            else:
                mode_periode = "A_CE_JOUR"
                valeur_periode = 1
        elif key == curses.KEY_LEFT:
            if mode_periode == "MOIS":
                valeur_periode = 12 if valeur_periode == 1 else valeur_periode - 1
            elif mode_periode == "TRIMESTRE":
                valeur_periode = 4 if valeur_periode == 1 else valeur_periode - 1
        elif key == curses.KEY_RIGHT:
            if mode_periode == "MOIS":
                valeur_periode = 1 if valeur_periode == 12 else valeur_periode + 1
            elif mode_periode == "TRIMESTRE":
                valeur_periode = 1 if valeur_periode == 4 else valeur_periode + 1


def afficher_suivi_budget(stdscr, draw_header_fn):
    """Écran principal du Budget Prévisionnel & Suivi (Prévu vs Réalisé)."""
    curses.curs_set(0)
    stdscr.keypad(True)

    ex_init = session.obtenir_exercice_actif()
    mode_periode = "A_CE_JOUR"  # A_CE_JOUR | MOIS | TRIMESTRE | EXERCICE | LIBRE
    valeur_periode = mois_initial_pour_exercice(ex_init)
    date_debut_libre = None
    date_fin_libre = None
    idx_sel = 0
    scroll = 0
    fin_clignotement: float | None = time.monotonic() + 3.0

    while True:
        h, w = stdscr.getmaxyx()
        ex_actif = session.obtenir_exercice_actif()
        date_debut, date_fin, libelle_periode = obtenir_bornes_periode(
            ex_actif,
            mode=mode_periode,
            valeur=valeur_periode,
            date_debut_libre=date_debut_libre,
            date_fin_libre=date_fin_libre,
        )

        suivi = calculer_suivi_budget(
            annee=ex_actif, date_debut=date_debut, date_fin=date_fin
        )
        ctrl_treso = controler_alignement_budget_tresorerie(
            annee=ex_actif, date_debut=date_debut, date_fin=date_fin
        )
        lignes = suivi["lignes"]

        stdscr.clear()
        draw_header_fn(stdscr, "BUD", "BUDGET PRÉVISIONNEL & SUIVI (PRÉVU VS RÉALISÉ)")
        hdr_p = f"Période : {libelle_periode} ({date_debut} → {date_fin})   |   "
        safe_addstr(stdscr, 4, 2, hdr_p, curses.color_pair(3) | curses.A_BOLD)
        if ctrl_treso["est_aligne"]:
            safe_addstr(
                stdscr,
                4,
                2 + len(hdr_p),
                "[OK] Aligné Trésorerie",
                curses.color_pair(6) | curses.A_BOLD,
            )
        else:
            safe_addstr(
                stdscr,
                4,
                2 + len(hdr_p),
                "[!] Écart Trésorerie/Échéanciers ([C] détail)",
                curses.color_pair(7) | curses.A_BOLD,
            )
        nb_ech_an = ctrl_treso["nb_echeances_controlees"]
        nb_sans_ech_an = ctrl_treso["nb_abonnements_actifs_sans_echeances"]
        est_critique_ech = nb_ech_an == 0 or nb_sans_ech_an > 0
        if nb_ech_an == 0:
            bandeau_ech = (
                f" ⚠ CRITIQUE : Aucun échéancier actif sur {ex_actif} — "
                "renseignez vos abonnements (Menu 4.1) avant de bâtir le budget ! "
            )
        elif nb_sans_ech_an > 0:
            bandeau_ech = (
                f" ⚠ ATTENTION : {nb_sans_ech_an} abonnement(s) actif(s) sans échéance sur {ex_actif} "
                f"({nb_ech_an} intégrée(s)) — vérifiez Menu 4.1 ! "
            )
        else:
            bandeau_ech = (
                f" ℹ Échéanciers auto : {nb_ech_an} échéance(s) intégrée(s) sur {ex_actif} "
                "— vérifiez Menu 4.1 avant d'ajuster le budget. "
            )
        bandeau_aff = bandeau_ech[: max(20, w - 4)]
        if est_critique_ech:
            attr_ech_flash = curses.color_pair(5) | curses.A_BOLD
            attr_ech_alt = curses.color_pair(4) | curses.A_BOLD
            attr_ech_fixe = curses.color_pair(5) | curses.A_BOLD
        else:
            attr_ech_flash = curses.color_pair(4) | curses.A_REVERSE | curses.A_BOLD
            attr_ech_alt = curses.color_pair(4) | curses.A_BOLD
            attr_ech_fixe = curses.color_pair(4) | curses.A_BOLD
        safe_addstr(stdscr, 5, 2, bandeau_aff, attr_ech_fixe)

        y_hdr = 7
        larg_lib = min(52, max(24, w - 63))
        hdr = (
            f"  {'RUBRIQUE / SOUS-TOTAL':<{larg_lib}} | "
            f"{'PRÉVU':>13} | {'RÉALISÉ':>13} | {'% RÉAL':>7} | {'ÉCART':>13}"
        )
        safe_addstr(stdscr, y_hdr, 2, hdr, curses.color_pair(3) | curses.A_UNDERLINE)

        y_stat = h - 5
        max_rows = max(1, h - y_hdr - 7)
        if idx_sel >= len(lignes):
            idx_sel = max(0, len(lignes) - 1)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        y = y_hdr + 1
        for rel, l in enumerate(lignes[scroll : scroll + max_rows]):
            reel = scroll + rel
            if rel > 0 and l["type"] == "total" and l.get("niveau") == "final":
                y += 1
            if y >= y_stat:
                break
            pref = "> " if reel == idx_sel else "  "
            row_left = (
                f"{pref}{l['libelle'][:larg_lib]:<{larg_lib}} | "
                f"{_fmt_mnt(l['prevu']):>13} | {_fmt_mnt(l['realise']):>13} | "
            )
            pct_txt = f"{_fmt_pct(l['pct']):>7}"
            sep_ecart = " | "
            ecart_txt = f"{_fmt_ecart(l['ecart']):>13}"
            if reel == idx_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif l["type"] == "total":
                attr = curses.color_pair(4) | curses.A_BOLD
            else:
                attr = curses.color_pair(1)
            est_sortie = (
                l["type"] == "rubrique"
                and l.get("sens") in ("DEBIT_MOINS_CREDIT", "DEBIT_ONLY")
            )
            if reel == idx_sel or l["type"] == "total":
                attr_pct = attr
            else:
                attr_pct = _attr_alerte_pct(l["pct"], est_sortie=est_sortie)
            if reel == idx_sel or l.get("sens") == "SOLDE_OUVERTURE":
                attr_ecart = attr
            else:
                attr_ecart = _attr_ecart(
                    l["ecart"], est_sortie=est_sortie, gras=(l["type"] == "total")
                )
            x_pct = 2 + len(row_left)
            x_sep = x_pct + len(pct_txt)
            safe_addstr(stdscr, y, 2, row_left, attr)
            safe_addstr(stdscr, y, x_pct, pct_txt, attr_pct)
            safe_addstr(stdscr, y, x_sep, sep_ecart, attr)
            safe_addstr(stdscr, y, x_sep + len(sep_ecart), ecart_txt, attr_ecart)
            y += 1

        # Bandeau d'équilibre du budget sur la période (police seule, coloration indépendante Prévu / Réel)
        safe_addstr(stdscr, y_stat, 2, "─" * max(10, w - 4), curses.A_DIM)
        lbl_deb = " Budget Période : Flux prévu = "
        txt_prev = f"{_fmt_ecart(suivi['flux_prevu'])} [{suivi['statut_prevu']}]"
        sep_mid = "   |   Flux réel = "
        txt_reel = f"{_fmt_ecart(suivi['flux_reel'])} [{suivi['statut_reel']}] "
        x_cur = 2
        safe_addstr(stdscr, y_stat + 1, x_cur, lbl_deb, curses.color_pair(1) | curses.A_BOLD)
        x_cur += len(lbl_deb)
        safe_addstr(stdscr, y_stat + 1, x_cur, txt_prev, _attr_statut(suivi["statut_prevu"]))
        x_cur += len(txt_prev)
        safe_addstr(stdscr, y_stat + 1, x_cur, sep_mid, curses.color_pair(1) | curses.A_BOLD)
        x_cur += len(sep_mid)
        safe_addstr(stdscr, y_stat + 1, x_cur, txt_reel, _attr_statut(suivi["statut_reel"]))

        aide = (
            " [ENTRÉE] Cpts  [T] Type  [M] 12m  [V] Matr.  [L] Couches  [B] Transf.  "
            "[F] Atterr.  [C] Tréso  [P] Pér.  [◄/►]  [D] Dates  [Q] Quit"
        )
        safe_addstr(stdscr, h - 2, 2, aide, curses.A_BOLD)
        stdscr.refresh()

        if fin_clignotement is not None:
            try:
                stdscr.timeout(250)
                while True:
                    maintenant = time.monotonic()
                    if maintenant >= fin_clignotement:
                        fin_clignotement = None
                        safe_addstr(stdscr, 5, 2, bandeau_aff, attr_ech_fixe)
                        stdscr.refresh()
                        stdscr.timeout(-1)
                        key = stdscr.getch()
                        break
                    phase_on = int((fin_clignotement - maintenant) * 4) % 2 == 0
                    safe_addstr(
                        stdscr,
                        5,
                        2,
                        bandeau_aff,
                        attr_ech_flash if phase_on else attr_ech_alt,
                    )
                    stdscr.refresh()
                    key = stdscr.getch()
                    if key != -1:
                        fin_clignotement = None
                        break
            finally:
                stdscr.timeout(-1)
        else:
            key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(lignes) - 1:
            idx_sel += 1
        elif key in (10, curses.KEY_ENTER) and lignes:
            l_sel = lignes[idx_sel]
            if l_sel["type"] == "rubrique" and l_sel.get("sens") != "SOLDE_OUVERTURE":
                mois_ed = valeur_periode if mode_periode == "MOIS" else None
                _afficher_detail_suivi_rubrique(
                    stdscr,
                    draw_header_fn,
                    ex_actif,
                    l_sel,
                    libelle_periode,
                    mois_editable=mois_ed,
                )
        elif key in (ord("t"), ord("T")):
            _editer_budget_mois(stdscr, draw_header_fn, ex_actif, 0)
        elif key in (ord("m"), ord("M")):
            _afficher_vue_12_mois(stdscr, draw_header_fn, ex_actif)
        elif key in (ord("v"), ord("V")):
            _afficher_matrice_12_mois(stdscr, draw_header_fn, ex_actif)
        elif key in (ord("l"), ord("L")):
            _afficher_decomposition_budget_periode(
                stdscr,
                draw_header_fn,
                ex_actif,
                mode_periode,
                valeur_periode,
                date_debut_libre,
                date_fin_libre,
            )
        elif key in (ord("b"), ord("B")):
            _afficher_transferts_budget(
                stdscr,
                draw_header_fn,
                ex_actif,
                date_debut=date_debut,
                date_fin=date_fin,
                libelle_periode=libelle_periode,
            )
        elif key in (ord("f"), ord("F")):
            _afficher_atterrissage_exercice(stdscr, draw_header_fn, ex_actif)
        elif key in (ord("c"), ord("C")):
            _afficher_controle_alignement_tresorerie(
                stdscr, draw_header_fn, ex_actif, date_debut, date_fin
            )
        elif key in (ord("p"), ord("P")):
            if mode_periode == "A_CE_JOUR":
                mode_periode = "MOIS"
                valeur_periode = mois_initial_pour_exercice(ex_actif)
            elif mode_periode == "MOIS":
                mode_periode = "TRIMESTRE"
                valeur_periode = trimestre_initial_pour_exercice(ex_actif)
            elif mode_periode == "TRIMESTRE":
                mode_periode = "EXERCICE"
                valeur_periode = 1
            else:
                mode_periode = "A_CE_JOUR"
                valeur_periode = 1
        elif key in (ord("d"), ord("D")):
            res_dates = demander_periode_libre_popup(
                stdscr, ex_actif, date_debut, date_fin
            )
            if res_dates:
                date_debut_libre, date_fin_libre = res_dates
                mode_periode = "LIBRE"
        elif key == curses.KEY_LEFT:
            if mode_periode == "MOIS":
                valeur_periode = 12 if valeur_periode == 1 else valeur_periode - 1
            elif mode_periode == "TRIMESTRE":
                valeur_periode = 4 if valeur_periode == 1 else valeur_periode - 1
        elif key == curses.KEY_RIGHT:
            if mode_periode == "MOIS":
                valeur_periode = 1 if valeur_periode == 12 else valeur_periode + 1
            elif mode_periode == "TRIMESTRE":
                valeur_periode = 1 if valeur_periode == 4 else valeur_periode + 1


# ==============================================================================
# POINTS D'ENTRÉE DIRECTS DU MENU 4 — BUDGET PRÉVISIONNEL & SUIVI
# (Tous les raccourcis internes [T]/[M]/[V]/[L]/[B]/[F]/[C]/[S] restent actifs)
# ==============================================================================


def afficher_budget_modele_type(stdscr, draw_header_fn):
    """Menu 4.1 : Accès direct au Modèle mensuel type (mois=0) et duplication 12 mois."""
    curses.curs_set(0)
    stdscr.keypad(True)
    _editer_budget_mois(stdscr, draw_header_fn, session.obtenir_exercice_actif(), 0)


def afficher_budget_synthese_12_mois(stdscr, draw_header_fn):
    """Menu 4.2 : Accès direct à la Synthèse 12 mois & affinage mensuel."""
    curses.curs_set(0)
    stdscr.keypad(True)
    _afficher_vue_12_mois(stdscr, draw_header_fn, session.obtenir_exercice_actif())


def afficher_budget_matrice_12_mois(stdscr, draw_header_fn):
    """Menu 4.3 : Accès direct à la Matrice budgétaire 12 mois (Comptes × Mois & CSV)."""
    curses.curs_set(0)
    stdscr.keypad(True)
    _afficher_matrice_12_mois(stdscr, draw_header_fn, session.obtenir_exercice_actif())


def afficher_budget_decomposition_couches(stdscr, draw_header_fn):
    """Menu 4.4 : Accès direct à la Décomposition du budget en 5 couches."""
    curses.curs_set(0)
    stdscr.keypad(True)
    ex_actif = session.obtenir_exercice_actif()
    _afficher_decomposition_budget_periode(
        stdscr,
        draw_header_fn,
        ex_actif,
        "A_CE_JOUR",
        mois_initial_pour_exercice(ex_actif),
    )


def afficher_budget_transferts(stdscr, draw_header_fn):
    """Menu 4.6 : Accès direct aux Transferts budgétaires & Équilibrage automatique."""
    curses.curs_set(0)
    stdscr.keypad(True)
    ex_actif = session.obtenir_exercice_actif()
    date_debut, date_fin, libelle_periode = obtenir_bornes_periode(
        ex_actif, mode="A_CE_JOUR", valeur=mois_initial_pour_exercice(ex_actif)
    )
    _afficher_transferts_budget(
        stdscr,
        draw_header_fn,
        ex_actif,
        date_debut=date_debut,
        date_fin=date_fin,
        libelle_periode=libelle_periode,
    )


def afficher_budget_atterrissage(stdscr, draw_header_fn):
    """Menu 4.7 : Accès direct à l'Atterrissage fin d'année (Forecast au 31/12)."""
    curses.curs_set(0)
    stdscr.keypad(True)
    _afficher_atterrissage_exercice(stdscr, draw_header_fn, session.obtenir_exercice_actif())


def afficher_budget_controle_tresorerie(stdscr, draw_header_fn):
    """Menu 4.8 : Accès direct au Contrôle & Audit d'alignement Budget / Trésorerie."""
    curses.curs_set(0)
    stdscr.keypad(True)
    ex_actif = session.obtenir_exercice_actif()
    date_debut, date_fin, _ = obtenir_bornes_periode(
        ex_actif, mode="A_CE_JOUR", valeur=mois_initial_pour_exercice(ex_actif)
    )
    _afficher_controle_alignement_tresorerie(
        stdscr, draw_header_fn, ex_actif, date_debut, date_fin
    )
