# ==============================================================================
# FICHIER : ui/tiers_ui/tiers_suivi_ui.py
# RÔLE    : Écran Curses scindé haut/bas (TSU, Menu 1.3.3) d'analyse synthétique
#           par tiers (classes 4, 6 et 7), ventilation en temps réel des comptes
#           rattachés, drill-down des mouvements, réaffectation et maintenance
#           du référentiel (création, renommage, fusion, archivage).
# ==============================================================================
import curses

import core.session as session
from modules.comptabilite.journal_data import (
    obtenir_entete_operation,
    obtenir_mouvements_operation,
)
from modules.tiers.tiers_suivi_data import (
    archiver_ou_supprimer_partenaire,
    creer_partenaire,
    detecter_tiers_similaires,
    fusionner_partenaires,
    lister_comptes_partenaire,
    lister_doublons_potentiels,
    lister_mouvements_partenaire,
    lister_suggestions_tiers_pour_compte,
    lister_synthese_partenaires,
    reaffecter_partenaire_mouvement,
    renommer_partenaire,
)
from ui.composants_ui import (
    afficher_message_bas,
    confirmer_action_popup,
    safe_addstr,
    saisir_texte_popup_modal,
)
from ui.comptabilite_ui.journal_popups import (
    choisir_et_valider_tiers_mouvement_popup,
    confirmer_ou_choisir_doublon_tiers_popup,
    demander_tiers_mouvement_popup,
)
from ui.comptabilite_ui.journal_view import rafraichir_detail_bas_statique
from utils.montants import sommer_montants
from utils.periodes import (
    MODES_PERIODE_CYCLE,
    mois_initial_pour_exercice,
    obtenir_bornes_periode,
    trimestre_initial_pour_exercice,
)


def _formater_comptes_resumes(comptes: list[str]) -> str:
    """Formate de façon compacte la liste des comptes rattachés à un tiers."""
    if not comptes:
        return "—"
    if len(comptes) == 1:
        return comptes[0]
    if len(comptes) == 2:
        return f"{comptes[0]}, {comptes[1]}"
    return f"{comptes[0]} (+{len(comptes) - 1})"


def _afficher_piece_modale(stdscr, id_op: int, num_piece: int):
    """Affiche le détail complet d'une pièce comptable dans une fenêtre modale."""
    entete = obtenir_entete_operation(id_op)
    mvts = obtenir_mouvements_operation(id_op)
    if not entete:
        return
    date_op, lib_op = entete[0], entete[1]
    h, w = stdscr.getmaxyx()
    win_h = max(10, min(h - 6, len(mvts) + 9))
    win_w = max(56, w - 8)
    win = curses.newwin(win_h, win_w, max(2, (h - win_h) // 2), max(2, (w - win_w) // 2))
    rafraichir_detail_bas_statique(
        win,
        id_op,
        mvts,
        win_w,
        date_op,
        lib_op,
        label_titre="DÉTAIL DE LA PIÈCE",
        num_piece=num_piece,
    )
    safe_addstr(
        stdscr,
        h - 1,
        2,
        " Appuyez sur une touche pour fermer le détail de la pièce... ",
        curses.A_DIM,
    )
    stdscr.refresh()
    stdscr.getch()


def _afficher_detail_mouvements_tiers(
    stdscr,
    draw_header_fn,
    partenaire: dict,
    annee: int,
    date_debut: str,
    date_fin: str,
    lib_periode: str,
    id_compte: str | None = None,
):
    """Écran de drill-down listant les mouvements d'un tiers (tous ou filtrés par compte) avec réaffectation [R]."""
    idx_sel = 0
    scroll = 0
    pid = partenaire["id_partenaire"]
    nom_p = partenaire["nom"]
    suffixe_cpt = f" — Compte {id_compte}" if id_compte else ""

    while True:
        mvts = lister_mouvements_partenaire(
            pid,
            annee=annee,
            date_debut=date_debut,
            date_fin=date_fin,
            id_compte=id_compte,
        )
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "TSU",
            f"MOUVEMENTS DU TIERS : {nom_p}{suffixe_cpt} — {lib_periode}",
        )

        win_h = max(8, h - 7)
        win_w = max(40, w - 4)
        win = curses.newwin(win_h, win_w, 4, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" {len(mvts)} MOUVEMENT(S) — {nom_p}{suffixe_cpt} "[: win_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        larg_lib = max(18, win_w - 60)
        entete = (
            f" {'DATE':<10} | {'N°OP':<5} | {'CPT':<5} | "
            f"{'LIBELLÉ OPÉRATION':<{larg_lib}} | {'DÉBIT':>10} | {'CRÉDIT':>10}"
        )
        safe_addstr(
            win,
            1,
            2,
            entete[: win_w - 4],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows = max(1, win_h - 5)
        if not mvts:
            idx_sel = 0
            scroll = 0
            safe_addstr(
                win,
                3,
                4,
                "Aucun mouvement associé à ce tiers sur la sélection courante.",
                curses.color_pair(4),
            )
        else:
            idx_sel = max(0, min(idx_sel, len(mvts) - 1))
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            for i, m in enumerate(mvts[scroll : scroll + max_rows]):
                est_sel = (scroll + i) == idx_sel
                str_d = f"{float(m['debit']):.2f}" if float(m["debit"]) > 0 else ""
                str_c = f"{float(m['credit']):.2f}" if float(m["credit"]) > 0 else ""
                lib_clean = str(m["libelle_op"] or "").replace("\n", " ").strip()
                ligne = (
                    f" {m['date_op']:<10} | {m['num_piece']:<5} | {m['id_compte']:<5} | "
                    f"{lib_clean[:larg_lib]:<{larg_lib}} | {str_d:>10} | {str_c:>10}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else curses.color_pair(1)
                )
                safe_addstr(win, 2 + i, 2, ligne[: win_w - 4].ljust(win_w - 4), attr)

        tot_d = sommer_montants(m["debit"] for m in mvts)
        tot_c = sommer_montants(m["credit"] for m in mvts)
        safe_addstr(
            win,
            win_h - 2,
            2,
            f"TOTAUX -> Débit : {tot_d:,.2f} EUR  |  Crédit : {tot_c:,.2f} EUR"[: win_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Naviguer  [ENTRÉE] Voir pièce  [R] Réaffecter le tiers  [Q/ÉCHAP] Retour "[: w - 3],
            curses.A_DIM,
        )
        stdscr.refresh()
        win.refresh()

        k = stdscr.getch()
        if k in (ord("q"), ord("Q"), 27):
            break
        elif k == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif k == curses.KEY_DOWN and idx_sel < len(mvts) - 1:
            idx_sel += 1
        elif k in (10, 13, curses.KEY_ENTER) and mvts:
            m_cur = mvts[idx_sel]
            _afficher_piece_modale(stdscr, int(m_cur["id_op"]), int(m_cur["num_piece"]))
        elif k in (ord("r"), ord("R")) and mvts:
            m_cur = mvts[idx_sel]
            deb_m = float(m_cur["debit"] or 0.0)
            cred_m = float(m_cur["credit"] or 0.0)
            res = choisir_et_valider_tiers_mouvement_popup(
                stdscr,
                id_mouvement=int(m_cur["id_mouvement"]),
                cpt=str(m_cur["id_compte"]),
                libelle_cpt=str(m_cur["libelle_compte"] or ""),
                montant=deb_m if deb_m > 0 else cred_m,
                sens="Débit" if deb_m > 0 else "Crédit",
                annee=annee,
                tiers_initial_id=pid,
                titre_popup=" RÉAFFECTER LE TIERS DU MOUVEMENT ",
                autoriser_aucun=True,
            )
            if res is not None:
                ok_r, msg_r = reaffecter_partenaire_mouvement(
                    int(m_cur["id_mouvement"]), res["id_partenaire"]
                )
                afficher_message_bas(stdscr, h, msg_r, est_erreur=not ok_r)


def _afficher_audit_doublons_tiers(stdscr, draw_header_fn):
    """Écran d'audit des doublons potentiels dans le référentiel tiers avec fusion rapide."""
    idx_sel = 0
    scroll = 0
    sens_inverses: set[tuple[int, int]] = set()

    while True:
        paires = lister_doublons_potentiels()
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "TSU",
            "AUDIT & NETTOYAGE DES DOUBLONS TIERS",
        )

        win_h = max(8, h - 7)
        win_w = max(54, w - 4)
        win = curses.newwin(win_h, win_w, 4, 2)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" {len(paires)} PAIRE(S) SUSPECTE(S) DÉTECTÉE(S) "[: win_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        max_rows = max(1, win_h - 4)
        if not paires:
            idx_sel = 0
            scroll = 0
            safe_addstr(
                win,
                3,
                4,
                "Aucun doublon potentiel détecté : votre référentiel tiers est propre !",
                curses.color_pair(6) | curses.A_BOLD,
            )
        else:
            idx_sel = max(0, min(idx_sel, len(paires) - 1))
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            col_w = max(14, (win_w - 36) // 2)
            entete = (
                f" {'TIERS SOURCE (FUSIONNÉ)':<{col_w}} | {'TIERS CIBLE (CONSERVÉ)':<{col_w}} | "
                f"{'PROXIMITÉ':<18}"
            )
            safe_addstr(
                win,
                1,
                2,
                entete[: win_w - 4],
                curses.color_pair(3) | curses.A_UNDERLINE,
            )

            for i, p in enumerate(paires[scroll : scroll + max_rows]):
                est_sel = (scroll + i) == idx_sel
                cle_paire = (
                    min(p["source"]["id_partenaire"], p["cible"]["id_partenaire"]),
                    max(p["source"]["id_partenaire"], p["cible"]["id_partenaire"]),
                )
                if cle_paire in sens_inverses:
                    src, cib = p["cible"], p["source"]
                else:
                    src, cib = p["source"], p["cible"]

                txt_src = f"{src['nom']} ({src['nb_mvts']} mvt)"
                txt_cib = f"{cib['nom']} ({cib['nb_mvts']} mvt)"
                ligne = (
                    f" {txt_src[:col_w]:<{col_w}} | {txt_cib[:col_w]:<{col_w}} | "
                    f"{p['motif'][:18]:<18}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else curses.color_pair(1)
                )
                safe_addstr(win, 2 + i, 2, ligne[: win_w - 4].ljust(win_w - 4), attr)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Naviguer  [I] Inverser sens  [ENTRÉE] Fusionner Source -> Cible  [Q/ÉCHAP] Retour "[: w - 3],
            curses.A_DIM,
        )
        stdscr.refresh()
        win.refresh()

        k = stdscr.getch()
        if k in (ord("q"), ord("Q"), 27):
            break
        elif k == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif k == curses.KEY_DOWN and idx_sel < len(paires) - 1:
            idx_sel += 1
        elif k in (ord("i"), ord("I")) and paires:
            p_cur = paires[idx_sel]
            cle_paire = (
                min(p_cur["source"]["id_partenaire"], p_cur["cible"]["id_partenaire"]),
                max(p_cur["source"]["id_partenaire"], p_cur["cible"]["id_partenaire"]),
            )
            if cle_paire in sens_inverses:
                sens_inverses.remove(cle_paire)
            else:
                sens_inverses.add(cle_paire)
        elif k in (10, 13, curses.KEY_ENTER) and paires:
            p_cur = paires[idx_sel]
            cle_paire = (
                min(p_cur["source"]["id_partenaire"], p_cur["cible"]["id_partenaire"]),
                max(p_cur["source"]["id_partenaire"], p_cur["cible"]["id_partenaire"]),
            )
            if cle_paire in sens_inverses:
                src, cib = p_cur["cible"], p_cur["source"]
            else:
                src, cib = p_cur["source"], p_cur["cible"]
            if confirmer_action_popup(
                stdscr,
                f"Fusionner « {src['nom']} » dans « {cib['nom']} » ? (Irréversible)",
            ):
                ok_f, msg_f = fusionner_partenaires(
                    src["id_partenaire"], cib["id_partenaire"]
                )
                afficher_message_bas(stdscr, h, msg_f, est_erreur=not ok_f)


def afficher_analyse_tiers(stdscr, draw_header_fn):
    """Écran principal scindé haut/bas (Menu 1.3.3, TSU) : tous les tiers et leurs comptes rattachés."""
    ex_actif = session.obtenir_exercice_actif()
    mode_periode = "EXERCICE"
    mois_sel = mois_initial_pour_exercice(ex_actif)
    trim_sel = trimestre_initial_pour_exercice(ex_actif)
    inclure_inactifs = False
    filtre_nom = ""

    panneau_actif = 0  # 0 = haut (tiers), 1 = bas (comptes rattachés)
    idx_sel = 0
    scroll = 0
    idx_cpt = 0
    scroll_cpt = 0
    dernier_pid = None

    while True:
        valeur_per = (
            mois_sel
            if mode_periode == "MOIS"
            else (trim_sel if mode_periode == "TRIMESTRE" else None)
        )
        d_deb, d_fin, lib_periode = obtenir_bornes_periode(
            ex_actif, mode=mode_periode, valeur=valeur_per
        )

        lignes_brutes = lister_synthese_partenaires(
            annee=ex_actif,
            date_debut=d_deb,
            date_fin=d_fin,
            inclure_inactifs=inclure_inactifs,
        )
        if filtre_nom.strip():
            f_low = filtre_nom.strip().lower()
            lignes = [r for r in lignes_brutes if f_low in r["nom"].lower()]
        else:
            lignes = lignes_brutes

        if not lignes:
            idx_sel = 0
            scroll = 0
            tiers_sel = None
            comptes_tiers = []
            panneau_actif = 0
        else:
            idx_sel = max(0, min(idx_sel, len(lignes) - 1))
            tiers_sel = lignes[idx_sel]
            if tiers_sel["id_partenaire"] != dernier_pid:
                idx_cpt = 0
                scroll_cpt = 0
                dernier_pid = tiers_sel["id_partenaire"]
            comptes_tiers = lister_comptes_partenaire(
                tiers_sel["id_partenaire"],
                annee=ex_actif,
                date_debut=d_deb,
                date_fin=d_fin,
            )
            if not comptes_tiers and panneau_actif == 1:
                panneau_actif = 0

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        badge_filtre = f" | Filtre: « {filtre_nom} »" if filtre_nom.strip() else ""
        badge_inact = " | +Inactifs" if inclure_inactifs else ""
        draw_header_fn(
            stdscr,
            "TSU",
            f"TIERS & COMPTES RATTACHÉS (CL. 4/6/7) — {lib_periode}{badge_filtre}{badge_inact}",
        )

        h_dispo = max(12, h - 7)
        h_haut = max(7, int(h_dispo * 0.58))
        h_bas = max(5, h_dispo - h_haut)
        win_w = max(54, w - 4)

        # --- PANNEAU HAUT : LISTE DES TIERS ---
        win_haut = curses.newwin(h_haut, win_w, 4, 2)
        win_haut.box()
        titre_haut = f" {len(lignes)} TIERS — EXERCICE {ex_actif} "
        if panneau_actif == 0:
            titre_haut = f"▶{titre_haut}"
        safe_addstr(
            win_haut,
            0,
            2,
            titre_haut[: win_w - 4],
            curses.color_pair(4 if panneau_actif == 0 else 3) | curses.A_BOLD,
        )

        larg_nom = max(16, win_w - 71)
        entete_h = (
            f" {'TIERS / PARTENAIRE':<{larg_nom}} | {'COMPTES':<12} | {'OPS':>4} | "
            f"{'CHARGES (6)':>12} | {'PRODUITS (7)':>12} | {'SOLDE (4)':>11}"
        )
        safe_addstr(
            win_haut,
            1,
            2,
            entete_h[: win_w - 4],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows_h = max(1, h_haut - 5)
        if not lignes:
            safe_addstr(
                win_haut,
                3,
                4,
                "Aucun tiers ne correspond aux critères actuels. [N] Créer un tiers.",
                curses.color_pair(4),
            )
        else:
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows_h:
                scroll = idx_sel - max_rows_h + 1

            for i, row in enumerate(lignes[scroll : scroll + max_rows_h]):
                est_sel = (scroll + i) == idx_sel
                nom_aff = row["nom"]
                if row["actif"] == 0:
                    nom_aff = f"{nom_aff} [sommeil]"
                elif row["est_divers"] == 1:
                    nom_aff = f"{nom_aff} [secours]"

                cpts_str = _formater_comptes_resumes(row.get("comptes_rattaches", []))
                ch = float(row["total_charges"])
                pr = float(row["total_produits"])
                s4 = float(row["solde_cl4"])
                str_ch = f"{ch:,.2f}" if abs(ch) >= 0.005 else "—"
                str_pr = f"{pr:,.2f}" if abs(pr) >= 0.005 else "—"
                str_s4 = f"{s4:+,.2f}" if abs(s4) >= 0.005 else "—"

                ligne_txt = (
                    f" {nom_aff[:larg_nom]:<{larg_nom}} | {cpts_str[:12]:<12} | {row['nb_operations']:>4} | "
                    f"{str_ch:>12} | {str_pr:>12} | {str_s4:>11}"
                )
                if est_sel and panneau_actif == 0:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif est_sel:
                    attr = curses.color_pair(4) | curses.A_BOLD
                elif row["actif"] == 0:
                    attr = curses.A_DIM
                else:
                    attr = curses.color_pair(1)
                safe_addstr(
                    win_haut, 2 + i, 2, ligne_txt[: win_w - 4].ljust(win_w - 4), attr
                )

        tot_ch = sommer_montants(r["total_charges"] for r in lignes)
        tot_pr = sommer_montants(r["total_produits"] for r in lignes)
        tot_s4 = sommer_montants(r["solde_cl4"] for r in lignes)
        safe_addstr(
            win_haut,
            h_haut - 2,
            2,
            f"TOTAUX -> Charges (6): {tot_ch:,.2f}  |  Produits (7): {tot_pr:,.2f}  |  Solde (4): {tot_s4:+,.2f} EUR"[: win_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        # --- PANNEAU BAS : COMPTES RATTACHÉS AU TIERS SÉLECTIONNÉ ---
        win_bas = curses.newwin(h_bas, win_w, 4 + h_haut, 2)
        win_bas.box()
        nom_sel = tiers_sel["nom"] if tiers_sel else "—"
        titre_bas = f" COMPTES RATTACHÉS À « {nom_sel} » ({len(comptes_tiers)} compte(s)) "
        if panneau_actif == 1:
            titre_bas = f"▶{titre_bas}"
        safe_addstr(
            win_bas,
            0,
            2,
            titre_bas[: win_w - 4],
            curses.color_pair(4 if panneau_actif == 1 else 3) | curses.A_BOLD,
        )

        larg_lib_cpt = max(16, win_w - 61)
        entete_b = (
            f" {'COMPTE':<6} | {'LIBELLÉ DU COMPTE':<{larg_lib_cpt}} | "
            f"{'MVT (P/H)':>9} | {'DÉBIT':>10} | {'CRÉDIT':>10} | {'NET':>10}"
        )
        safe_addstr(
            win_bas,
            1,
            2,
            entete_b[: win_w - 4],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows_b = max(1, h_bas - 3)
        if not comptes_tiers:
            idx_cpt = 0
            scroll_cpt = 0
            safe_addstr(
                win_bas,
                2,
                4,
                "Aucun compte rattaché ou utilisé pour ce tiers.",
                curses.A_DIM,
            )
        else:
            idx_cpt = max(0, min(idx_cpt, len(comptes_tiers) - 1))
            if idx_cpt < scroll_cpt:
                scroll_cpt = idx_cpt
            elif idx_cpt >= scroll_cpt + max_rows_b:
                scroll_cpt = idx_cpt - max_rows_b + 1

            for i, c in enumerate(comptes_tiers[scroll_cpt : scroll_cpt + max_rows_b]):
                est_sel_c = (scroll_cpt + i) == idx_cpt and panneau_actif == 1
                lib_c = c["libelle_compte"] or "(Compte hors plan)"
                if c["est_compte_cl4_lie"]:
                    lib_c = f"{lib_c} [cl.4]"
                mvt_str = f"{c['nb_mouvements_periode']}/{c['nb_mouvements_total']}"
                d_val = float(c["total_debit"])
                c_val = float(c["total_credit"])
                n_val = float(c["montant_net"])
                str_d = f"{d_val:,.2f}" if abs(d_val) >= 0.005 else "—"
                str_c = f"{c_val:,.2f}" if abs(c_val) >= 0.005 else "—"
                str_n = f"{n_val:+,.2f}" if abs(n_val) >= 0.005 else "—"

                ligne_c = (
                    f" {c['id_compte']:<6} | {lib_c[:larg_lib_cpt]:<{larg_lib_cpt}} | "
                    f"{mvt_str:>9} | {str_d:>10} | {str_c:>10} | {str_n:>10}"
                )
                attr_c = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel_c
                    else curses.color_pair(1)
                )
                safe_addstr(
                    win_bas, 2 + i, 2, ligne_c[: win_w - 4].ljust(win_w - 4), attr_c
                )

        if panneau_actif == 0:
            barre = (
                " [↑/↓] Tiers [TAB] Comptes [ENTRÉE] Mvts [P] Pér [◄/►] Mois "
                "[/] Filtre [N] Nouv [E] Renom [F] Fusion [D] Doublons [S] Arch [I] Inact [Q] Quit"
            )
        else:
            barre = (
                " [↑/↓] Compte rattaché [ENTRÉE] Mouvements de ce compte [TAB] Retour Tiers "
                "[P] Période [◄/►] Mois/Trim [Q] Quit"
            )
        safe_addstr(stdscr, h - 2, 2, barre[: w - 3], curses.A_DIM)
        stdscr.refresh()
        win_haut.refresh()
        win_bas.refresh()

        k = stdscr.getch()
        if k in (ord("q"), ord("Q"), 27):
            break
        elif k == 9:  # TAB
            if panneau_actif == 0 and comptes_tiers:
                panneau_actif = 1
            else:
                panneau_actif = 0
        elif k == curses.KEY_UP:
            if panneau_actif == 0 and idx_sel > 0:
                idx_sel -= 1
            elif panneau_actif == 1 and idx_cpt > 0:
                idx_cpt -= 1
        elif k == curses.KEY_DOWN:
            if panneau_actif == 0 and idx_sel < len(lignes) - 1:
                idx_sel += 1
            elif panneau_actif == 1 and idx_cpt < len(comptes_tiers) - 1:
                idx_cpt += 1
        elif k in (ord("p"), ord("P")):
            pos = MODES_PERIODE_CYCLE.index(mode_periode)
            mode_periode = MODES_PERIODE_CYCLE[(pos + 1) % len(MODES_PERIODE_CYCLE)]
            idx_sel, scroll, idx_cpt, scroll_cpt = 0, 0, 0, 0
        elif k == curses.KEY_LEFT:
            if mode_periode == "MOIS":
                mois_sel = 12 if mois_sel == 1 else mois_sel - 1
            elif mode_periode == "TRIMESTRE":
                trim_sel = 4 if trim_sel == 1 else trim_sel - 1
        elif k == curses.KEY_RIGHT:
            if mode_periode == "MOIS":
                mois_sel = 1 if mois_sel == 12 else mois_sel + 1
            elif mode_periode == "TRIMESTRE":
                trim_sel = 1 if trim_sel == 4 else trim_sel + 1
        elif k == ord("/"):
            val = saisir_texte_popup_modal(
                stdscr,
                "FILTRE TIERS",
                "Rechercher un nom de tiers (vide = tout afficher) :",
                valeur_init=filtre_nom,
                max_len=40,
            )
            if val is not None:
                filtre_nom = val.strip()
                idx_sel, scroll, idx_cpt, scroll_cpt = 0, 0, 0, 0
                panneau_actif = 0
        elif k in (ord("i"), ord("I")):
            inclure_inactifs = not inclure_inactifs
            idx_sel, scroll, idx_cpt, scroll_cpt = 0, 0, 0, 0
            panneau_actif = 0
        elif k in (10, 13, curses.KEY_ENTER) and tiers_sel is not None:
            if panneau_actif == 1 and comptes_tiers:
                cpt_filtre = comptes_tiers[idx_cpt]["id_compte"]
                _afficher_detail_mouvements_tiers(
                    stdscr,
                    draw_header_fn,
                    tiers_sel,
                    ex_actif,
                    d_deb,
                    d_fin,
                    lib_periode,
                    id_compte=cpt_filtre,
                )
            else:
                _afficher_detail_mouvements_tiers(
                    stdscr,
                    draw_header_fn,
                    tiers_sel,
                    ex_actif,
                    d_deb,
                    d_fin,
                    lib_periode,
                )
        elif panneau_actif == 0 and k in (ord("n"), ord("N")):
            nom_new = saisir_texte_popup_modal(
                stdscr,
                "NOUVEAU TIERS",
                "Nom du nouveau tiers / partenaire :",
                valeur_init="",
                max_len=45,
            )
            if nom_new is not None and nom_new.strip():
                similaires = detecter_tiers_similaires(nom_new)
                if similaires:
                    choix_dup = confirmer_ou_choisir_doublon_tiers_popup(
                        stdscr, nom_new.strip(), similaires, mode_renommage=False
                    )
                    if choix_dup is None:
                        continue
                    if choix_dup["action"] == "utiliser":
                        afficher_message_bas(
                            stdscr,
                            h,
                            f"Création annulée : le tiers existant « {choix_dup['nom']} » est conservé.",
                            est_erreur=False,
                        )
                        continue
                ok_c, msg_c, _ = creer_partenaire(nom_new)
                afficher_message_bas(stdscr, h, msg_c, est_erreur=not ok_c)
        elif panneau_actif == 0 and k in (ord("e"), ord("E")) and tiers_sel is not None:
            nom_ed = saisir_texte_popup_modal(
                stdscr,
                "RENOMMER LE TIERS",
                f"Nouveau nom pour « {tiers_sel['nom']} » :",
                valeur_init=tiers_sel["nom"],
                max_len=45,
            )
            if nom_ed is not None and nom_ed.strip():
                similaires = detecter_tiers_similaires(
                    nom_ed, exclure_id=tiers_sel["id_partenaire"]
                )
                if similaires:
                    choix_dup = confirmer_ou_choisir_doublon_tiers_popup(
                        stdscr, nom_ed.strip(), similaires, mode_renommage=True
                    )
                    if choix_dup is None:
                        continue
                    if choix_dup["action"] == "utiliser":
                        if confirmer_action_popup(
                            stdscr,
                            f"Fusionner « {tiers_sel['nom']} » dans « {choix_dup['nom']} » ? (Irréversible)",
                        ):
                            ok_f, msg_f = fusionner_partenaires(
                                tiers_sel["id_partenaire"], choix_dup["id_partenaire"]
                            )
                            afficher_message_bas(stdscr, h, msg_f, est_erreur=not ok_f)
                        continue
                ok_e, msg_e = renommer_partenaire(tiers_sel["id_partenaire"], nom_ed)
                afficher_message_bas(stdscr, h, msg_e, est_erreur=not ok_e)
        elif panneau_actif == 0 and k in (ord("d"), ord("D")):
            _afficher_audit_doublons_tiers(stdscr, draw_header_fn)
        elif panneau_actif == 0 and k in (ord("f"), ord("F")) and tiers_sel is not None:
            if tiers_sel["est_divers"] == 1:
                afficher_message_bas(
                    stdscr,
                    h,
                    "Le tiers système « Divers » ne peut pas être fusionné en tant que source.",
                    est_erreur=True,
                )
                continue
            res_cible = demander_tiers_mouvement_popup(
                stdscr,
                titre_popup=f" FUSIONNER « {tiers_sel['nom']} » VERS... ",
                autoriser_creation=False,
                autoriser_aucun=False,
                exclure_ids={tiers_sel["id_partenaire"]},
            )
            if res_cible and res_cible.get("id_partenaire") is not None:
                if confirmer_action_popup(
                    stdscr,
                    f"Fusionner « {tiers_sel['nom']} » dans « {res_cible['nom']} » ? (Irréversible)",
                ):
                    ok_f, msg_f = fusionner_partenaires(
                        tiers_sel["id_partenaire"], res_cible["id_partenaire"]
                    )
                    afficher_message_bas(stdscr, h, msg_f, est_erreur=not ok_f)
        elif panneau_actif == 0 and k in (ord("s"), ord("S")) and tiers_sel is not None:
            if confirmer_action_popup(
                stdscr,
                f"Archiver / supprimer le tiers « {tiers_sel['nom']} » ?",
            ):
                ok_s, msg_s = archiver_ou_supprimer_partenaire(tiers_sel["id_partenaire"])
                afficher_message_bas(stdscr, h, msg_s, est_erreur=not ok_s)
