# ==============================================================================
# FICHIER : ui/banque_ui/controle_ui.py
# RÔLE    : Écran Curses (code BNQ) d'état de rapprochement bilatéral, calcul de
#           concordance bancaire et historique horodaté des contrôles en BDD.
# ==============================================================================
import curses
from datetime import datetime

import core.session as session
from modules.banque.banques_data import (
    calculer_etat_concordance_bancaire,
    diagnostiquer_ecart_concordance,
    enregistrer_controle_bancaire,
    lister_historique_controles_bancaires,
    supprimer_controle_bancaire,
)
from ui.banque_ui.comptes_iban_ui import (
    selectionner_compte_bancaire_actif as _selectionner_compte_bancaire_actif,
)
from ui.composants_ui import (
    afficher_message_bas as _afficher_message_bas,
    confirmer_action_popup as _demander_confirmation,
    saisir_champ_popup as _saisir_champ_popup,
    saisir_texte_utf8,
)


def afficher_etat_et_controle_rapprochement(stdscr, draw_header_fn):
    """Écran complet d'état de rapprochement bancaire (concordance) et d'historique des contrôles."""
    ex_actif = session.obtenir_exercice_actif()
    compte = _selectionner_compte_bancaire_actif(
        stdscr,
        draw_header_fn,
        f"ÉTAT DE RAPPROCHEMENT & CONTRÔLE (EXERCICE {ex_actif}) - CHOIX DU COMPTE",
    )
    if not compte:
        return

    id_cb = compte["id_compte_banque"]
    solde_releve_manuel = None
    idx_hist = 0
    scroll_hist = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()

        titre = (
            f"ÉTAT DE RAPPROCHEMENT & CONTRÔLE - {compte['nom_banque']} "
            f"({compte['iban']}) - EX. {ex_actif}"
        )
        draw_header_fn(stdscr, "BNQ", titre)

        # Calcul des montants de concordance
        etat = calculer_etat_concordance_bancaire(
            id_compte_banque=id_cb,
            annee=ex_actif,
            solde_releve_manuel=solde_releve_manuel,
        )
        historique = lister_historique_controles_bancaires(
            id_compte_banque=id_cb, annee=ex_actif
        )

        if idx_hist >= len(historique):
            idx_hist = max(0, len(historique) - 1)

        # --- PANNEAU DU HAUT : TABLEAU BILATÉRAL D'ÉTAT DE RAPPROCHEMENT ---
        h_haut = 11
        w_box = max(38, (w - 6) // 2)

        # 1. Panneau Comptabilité (Gauche)
        win_cpt = curses.newwin(h_haut, w_box, 4, 2)
        win_cpt.box()
        win_cpt.addstr(
            0,
            2,
            " 1. CÔTÉ COMPTABILITÉ (COMPTE 512) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        win_cpt.addstr(2, 2, "Solde comptable (512) :")
        win_cpt.addstr(2, w_box - 18, f"{etat['solde_compta']:>14.2f} €", curses.A_BOLD)

        win_cpt.addstr(3, 2, "+ Crédits relevé non pointés :")
        win_cpt.addstr(
            3, w_box - 18, f"{etat['credits_releve_nr']:>+14.2f} €", curses.color_pair(4)
        )

        win_cpt.addstr(4, 2, "- Débits relevé non pointés :")
        win_cpt.addstr(
            4, w_box - 18, f"{-etat['debits_releve_nr']:>+14.2f} €", curses.color_pair(4)
        )

        win_cpt.addstr(5, 2, "-" * (w_box - 4), curses.A_DIM)
        win_cpt.addstr(6, 2, "SOLDE COMPTABILITÉ RECTIFIÉ :", curses.A_BOLD)
        win_cpt.addstr(
            6,
            w_box - 18,
            f"{etat['solde_compta_rectifie']:>14.2f} €",
            curses.color_pair(2) | curses.A_BOLD,
        )

        win_cpt.addstr(
            8, 2, f"Écritures relevé en suspens : {etat['nb_releve_nr']}", curses.A_DIM
        )
        win_cpt.touchwin()
        win_cpt.refresh()

        # 2. Panneau Relevé bancaire (Droite)
        x_droit = 2 + w_box + 2
        win_rel = curses.newwin(h_haut, w_box, 4, x_droit)
        win_rel.box()
        win_rel.addstr(
            0,
            2,
            " 2. CÔTÉ RELEVÉ BANCAIRE (EXTRAIT) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        tag_manuel = " [MODIFIÉ]" if solde_releve_manuel is not None else ""
        win_rel.addstr(2, 2, f"Solde relevé de banque{tag_manuel} :")
        win_rel.addstr(2, w_box - 18, f"{etat['solde_releve']:>14.2f} €", curses.A_BOLD)

        win_rel.addstr(3, 2, "+ Débits compta non pointés :")
        win_rel.addstr(
            3, w_box - 18, f"{etat['debits_compta_nr']:>+14.2f} €", curses.color_pair(4)
        )

        win_rel.addstr(4, 2, "- Crédits compta non pointés :")
        win_rel.addstr(
            4, w_box - 18, f"{-etat['credits_compta_nr']:>+14.2f} €", curses.color_pair(4)
        )

        win_rel.addstr(5, 2, "-" * (w_box - 4), curses.A_DIM)
        win_rel.addstr(6, 2, "SOLDE RELEVÉ RECTIFIÉ :", curses.A_BOLD)
        win_rel.addstr(
            6,
            w_box - 18,
            f"{etat['solde_releve_rectifie']:>14.2f} €",
            curses.color_pair(2) | curses.A_BOLD,
        )

        win_rel.addstr(
            8, 2, f"Mouvements compta en suspens : {etat['nb_compta_nr']}", curses.A_DIM
        )

        # --- BANNIÈRE D'ÉQUILIBRE ET DE CONCORDANCE ---
        y_banniere = 4 + h_haut
        if etat["est_conforme"]:
            msg_banniere = (
                " ✓ RAPPROCHEMENT CONFORME (ÉCART : 0.00 EUR) "
                "— LES DEUX SOLDES RECTIFIÉS SONT STRICTEMENT ÉGAUX "
            )
            attr_banniere = curses.color_pair(2) | curses.A_BOLD
        else:
            signe = "+" if etat["ecart"] > 0 else ""
            msg_banniere = (
                f" ⚠ ATTENTION : ÉCART DÉTECTÉ DE {signe}{etat['ecart']:.2f} EUR "
                f"(Compta rectifiée : {etat['solde_compta_rectifie']:.2f} € | Relevé rectifié : {etat['solde_releve_rectifie']:.2f} €) "
            )
            attr_banniere = curses.color_pair(5) | curses.A_BOLD

        stdscr.addstr(
            y_banniere,
            max(2, (w - len(msg_banniere)) // 2),
            msg_banniere[: w - 4],
            attr_banniere,
        )

        # Diagnostic automatique de l'écart si non conforme
        y_hist = y_banniere + 2
        if not etat["est_conforme"]:
            pistes_diag = diagnostiquer_ecart_concordance(
                id_compte_banque=id_cb,
                annee=ex_actif,
                solde_releve_manuel=solde_releve_manuel,
            )
            max_diag = 2 if h >= 26 else 1
            for idx_d, piste in enumerate(pistes_diag[:max_diag]):
                txt_d = f" Diagnostic : {piste}"
                stdscr.addstr(
                    y_banniere + 1 + idx_d,
                    2,
                    txt_d[: max(10, w - 4)],
                    curses.color_pair(4) | curses.A_BOLD,
                )
            y_hist = y_banniere + 1 + min(len(pistes_diag), max_diag) + 1

        # --- PANNEAU DU BAS : HISTORIQUE DES CONTRÔLES ENREGISTRÉS ---
        h_hist = max(6, h - y_hist - 2)
        win_hist = curses.newwin(h_hist, w - 4, y_hist, 2)
        win_hist.box()
        win_hist.addstr(
            0,
            2,
            f" HISTORIQUE DES CONTRÔLES ENREGISTRÉS ({len(historique)}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        entete_hist = (
            f" {'ID':<4} | {'DATE & HEURE':<19} | {'SOLDE REL':>12} | {'SOLDE CPT':>12} "
            f"| {'REL RECT':>12} | {'CPT RECT':>12} | {'ÉCART':>10} | {'STATUT':<8} | {'COMMENTAIRE'}"
        )
        win_hist.addstr(
            1, 2, entete_hist[: w - 8], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_lignes_hist = max(1, h_hist - 3)
        if idx_hist < scroll_hist:
            scroll_hist = idx_hist
        elif idx_hist >= scroll_hist + max_lignes_hist:
            scroll_hist = idx_hist - max_lignes_hist + 1

        if not historique:
            win_hist.addstr(
                3,
                4,
                "Aucun contrôle enregistré. Appuyez sur [E] pour enregistrer ce contrôle.",
                curses.A_DIM,
            )
        else:
            for i, ctrl in enumerate(
                historique[scroll_hist : scroll_hist + max_lignes_hist]
            ):
                idx_reel = scroll_hist + i
                est_sel = idx_reel == idx_hist
                statut_txt = "CONFORME" if ctrl.get("est_conforme") else "ÉCART"

                ligne_txt = (
                    f" #{ctrl['id_controle']:<3} | {ctrl['date_controle']:<19} "
                    f"| {ctrl['solde_releve']:>12.2f} | {ctrl['solde_compta']:>12.2f} "
                    f"| {ctrl['solde_releve_rectifie']:>12.2f} | {ctrl['solde_compta_rectifie']:>12.2f} "
                    f"| {ctrl['ecart']:>+10.2f} | {statut_txt:<8} | {ctrl.get('commentaire', '')}"
                )
                attr_ligne = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else curses.color_pair(1)
                )
                win_hist.addstr(2 + i, 2, ligne_txt[: w - 8], attr_ligne)

        aide = "[E] Enregistrer contrôle   [M] Modifier solde relevé   [S] Supprimer de l'historique   [Q/ÉCHAP] Retour"
        stdscr.addstr(h - 2, 2, aide[: w - 4], curses.A_DIM)

        stdscr.refresh()
        win_cpt.touchwin()
        win_cpt.refresh()
        win_rel.touchwin()
        win_rel.refresh()
        win_hist.touchwin()
        win_hist.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key in (curses.KEY_UP, ord("k"), ord("K")):
            if idx_hist > 0:
                idx_hist -= 1
        elif key in (curses.KEY_DOWN, ord("j"), ord("J")):
            if idx_hist < len(historique) - 1:
                idx_hist += 1
        elif key in (ord("m"), ord("M")):
            win_pop = curses.newwin(7, 56, max(2, h // 2 - 3), max(2, (w - 56) // 2))
            win_pop.box()
            win_pop.addstr(
                1,
                2,
                "SAISIR LE SOLDE ACTUEL DU RELEVÉ BANCAIRE",
                curses.color_pair(4) | curses.A_BOLD,
            )
            win_pop.addstr(
                2,
                2,
                f"Solde actuel affiché : {etat['solde_releve']:.2f} €",
                curses.color_pair(3),
            )
            win_pop.addstr(3, 2, "Nouveau solde (Échap = annuler) :")
            win_pop.refresh()
            saisie = saisir_texte_utf8(
                win_pop, 4, 2, 24, valeur_init="", retourner_none_si_echap=True
            )
            curses.curs_set(0)
            if saisie is None or not saisie.strip():
                continue
            try:
                nouveau_solde = round(
                    float(saisie.replace(",", ".").replace(" ", "")), 2
                )
                solde_releve_manuel = nouveau_solde
                _afficher_message_bas(
                    stdscr, h, f"Solde relevé mis à jour : {nouveau_solde:.2f} € (appuyez sur [E] pour enregistrer)."
                )
            except ValueError:
                _afficher_message_bas(
                    stdscr, h, "Montant numérique invalide.", est_erreur=True
                )
        elif key in (ord("e"), ord("E")):
            horodatage_auto = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            win_e = curses.newwin(7, 68, max(2, h // 2 - 3), max(2, (w - 68) // 2))
            win_e.box()
            win_e.addstr(
                1,
                2,
                "ENREGISTRER LE CONTRÔLE DE RAPPROCHEMENT",
                curses.color_pair(4) | curses.A_BOLD,
            )
            win_e.addstr(
                2,
                2,
                f"Horodatage automatique : {horodatage_auto}",
                curses.color_pair(2) | curses.A_BOLD,
            )
            win_e.addstr(3, 2, "Commentaire / Note explicative (optionnel) :")
            motif = _saisir_champ_popup(win_e, 4, 2, 62, "")

            ok, msg, _ = enregistrer_controle_bancaire(
                id_compte_banque=id_cb,
                solde_releve=etat["solde_releve"],
                commentaire=motif,
                date_controle=horodatage_auto,
                annee=ex_actif,
            )
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif key in (ord("s"), ord("S")):
            if not historique:
                _afficher_message_bas(
                    stdscr, h, "Aucun contrôle à supprimer.", est_erreur=True
                )
                continue
            ctrl_sel = historique[idx_hist]
            q = f"Supprimer le contrôle #{ctrl_sel['id_controle']} du {ctrl_sel['date_controle']} ?"
            if _demander_confirmation(stdscr, q):
                ok, msg = supprimer_controle_bancaire(ctrl_sel["id_controle"])
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if idx_hist > 0:
                    idx_hist -= 1
