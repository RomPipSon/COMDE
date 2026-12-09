# === DÉBUT FICHIER : ui/debug_menu.py ===
import curses
from datetime import date, datetime

from core.parametres import (
    BASE_DIR,
    est_mode_test,
    obtenir_date_simulee_persistee,
    sauvegarder_date_simulee_persistee,
)
import core.session as session
from modules.debug_data import (
    annuler_cloture_exercice_contexte,
    comparer_perimetre_ofx_compta,
    compter_operations_apres_date,
    diagnostiquer_reste_releve,
    etat_tables_banque,
    generer_budget_test_exercice,
    generer_operations_aleatoires_exercice,
    injecter_comptes_bancaires_debug,
    purger_budget_exercice,
    purger_tous_les_abonnements,
    reinitialiser_base_pour_tests,
    reinitialiser_echeances_abonnements_exercice,
    reinitialiser_usine_complete,
    supprimer_toutes_les_ecritures_contexte,
    verifier_configs_xml_analyse,
    vider_moyens_paiement,
    vider_rapprochements_bancaires,
)
from ui.composants_ui import (
    afficher_message_bas,
    safe_addstr as _safe_addstr,
    saisir_date_intelligente,
    saisir_texte_utf8,
)
from ui.ouverture_auto_ui import executer_traitements_ouverture_ui


class ArretLogicielSansSauvegarde(Exception):
    """Signal interne permettant de fermer proprement l'application sans recréer la BDD ni le hash."""


def _afficher_message_debug(stdscr, h: int, ok: bool, msg: str):
    """Affiche le bandeau de retour en bas d'écran et attend une touche."""
    afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


def formulaire_generer_ecritures_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_GENERER] : Injection d'opérations multi-comptes équilibrées."""
    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", f"INJECTION D'ÉCRITURES DE TEST ({ex_actif})")
    stdscr.addstr(
        6,
        4,
        "Chaque pièce générée comportera entre 2 et 7 lignes ventilées.",
        curses.A_DIM,
    )
    stdscr.addstr(8, 4, "Nombre d'opérations métiers souhaité : [      ]")
    stdscr.addstr(
        h - 2, 2, " [ENTRÉE] Lancer la génération   [Q] Annuler", curses.A_DIM
    )

    curses.curs_set(1)
    stdscr.move(8, 44)
    stdscr.refresh()

    curses.echo()
    saisie_octets = stdscr.getstr(8, 44, 6)
    curses.noecho()
    curses.curs_set(0)

    saisie = saisie_octets.decode("utf-8", errors="replace").strip()
    if saisie.lower() in ("q", ""):
        return

    if not saisie.isdigit() or int(saisie) <= 0:
        _afficher_message_debug(stdscr, h, False, "Saisie invalide ou annulée.")
        return

    ok, msg = generer_operations_aleatoires_exercice(int(saisie))
    _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_vider_journal_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_VIDER] : Purge totale des écritures de l'exercice actif."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "CONFIRMATION DE PURGE DU JOURNAL")
    stdscr.addstr(
        7,
        4,
        f"ATTENTION : Vous allez effacer TOUTES les écritures de l'exercice {ex_actif} !",
        curses.color_pair(4) | curses.A_BOLD,
    )
    stdscr.addstr(9, 4, "Cette action est irréversible en base de données.")
    stdscr.addstr(
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = supprimer_toutes_les_ecritures_contexte()
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_annuler_cloture_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_ANNULER_CLOTURE] : Déverrouille N et supprime résultat + à-nouveaux."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", f"ANNULATION CLÔTURE EXERCICE {ex_actif} (DEBUG)")
    stdscr.addstr(
        7,
        4,
        f"ATTENTION : Vous allez annuler la clôture de l'exercice {ex_actif} !",
        curses.color_pair(4) | curses.A_BOLD,
    )
    stdscr.addstr(
        9,
        4,
        f"Action : Supprime le résultat sur {ex_actif}, les à-nouveaux sur {ex_actif + 1} et déverrouille {ex_actif}.",
    )
    stdscr.addstr(
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = annuler_cloture_exercice_contexte()
        _afficher_message_debug(stdscr, h, ok, msg)


# ======================================================================
# ÉCRANS DEBUG : MODULE BANQUE & RAPPROCHEMENT
# ======================================================================


def afficher_etat_et_perimetre_banque_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_BANQUE_ETAT] : Affiche l'état des tables Banque et le périmètre OFX/Compta."""
    curses.curs_set(0)

    libelles_tables = [
        ("comptes_bancaires", "Comptes bancaires (IBAN)"),
        ("comptes_bancaires_liaisons", "Liaisons IBAN <-> Comptes 512"),
        ("releves_imports", "Lots d'importation OFX"),
        ("releves_lignes", "Lignes de relevés (total)"),
        ("lignes_releve_ecartees", "  dont lignes écartées (masquées)"),
        ("rapprochements_banque", "Liens de rapprochement validés"),
        ("mouvements_rapproches", "Mouvements comptables pointés"),
        ("controles_bancaires", "Contrôles de concordance archivés"),
        ("mouvements_gestion", "Métadonnées gestion bancaire"),
        ("mouvements_moyens_paiement", "Moyens de paiement enregistrés"),
    ]

    while True:
        h, w = stdscr.getmaxyx()
        ex_actif = session.obtenir_exercice_actif()
        stats = etat_tables_banque()
        perimetre = comparer_perimetre_ofx_compta(ex_actif)

        stdscr.clear()
        draw_header_fn(stdscr, "DEB", f"ÉTAT TABLES BANQUE & PÉRIMÈTRE ({ex_actif})")
        stdscr.refresh()

        # Cadre gauche : État des tables Banque
        h_box = max(14, h - 7)
        w_gauche = max(42, (w - 6) // 2)
        w_droite = max(32, w - 6 - w_gauche - 2)

        if h >= 18 and w >= 78:
            win_g = curses.newwin(h_box, w_gauche, 4, 2)
            win_g.box()
            _safe_addstr(
                win_g,
                0,
                2,
                " VOLUMÉTRIE DES TABLES BANQUE ",
                curses.color_pair(3) | curses.A_BOLD,
            )
            _safe_addstr(
                win_g,
                2,
                3,
                f"{'TABLE / INDICATEUR':<{w_gauche - 16}} | {'LIGNES':>8}",
                curses.color_pair(3) | curses.A_UNDERLINE,
            )
            for idx, (cle, titre) in enumerate(libelles_tables):
                row_y = 4 + idx
                if row_y >= h_box - 1:
                    break
                val = stats.get(cle, 0)
                attr = curses.color_pair(4) if val > 0 else curses.color_pair(1)
                _safe_addstr(
                    win_g,
                    row_y,
                    3,
                    f"{titre:<{w_gauche - 16}} | {val:>8}",
                    attr,
                )
            win_g.refresh()

            # Cadre droit : Périmètre OFX vs Compta de l'exercice actif
            win_d = curses.newwin(h_box, w_droite, 4, 4 + w_gauche)
            win_d.box()
            _safe_addstr(
                win_d,
                0,
                2,
                f" PÉRIMÈTRE OFX vs COMPTA (EX. {ex_actif}) ",
                curses.color_pair(3) | curses.A_BOLD,
            )

            _safe_addstr(
                win_d,
                2,
                3,
                "1. RELEVÉS BANCAIRES (OFX)",
                curses.color_pair(4) | curses.A_BOLD,
            )
            _safe_addstr(
                win_d,
                4,
                5,
                f"Lignes actives   : {perimetre['ofx_nb']}",
                curses.color_pair(1),
            )
            _safe_addstr(
                win_d,
                5,
                5,
                f"Lignes écartées  : {perimetre['ofx_ecartes']}",
                curses.A_DIM,
            )
            plage_ofx = (
                f"du {perimetre['ofx_debut']} au {perimetre['ofx_fin']}"
                if perimetre["ofx_debut"]
                else "Aucune donnée"
            )
            _safe_addstr(
                win_d,
                6,
                5,
                f"Plage de dates   : {plage_ofx}",
                curses.color_pair(1),
            )

            _safe_addstr(
                win_d,
                9,
                3,
                "2. COMPTABILITÉ (COMPTES LIÉS)",
                curses.color_pair(4) | curses.A_BOLD,
            )
            _safe_addstr(
                win_d,
                11,
                5,
                f"Mouvements 512   : {perimetre['compta_nb']}",
                curses.color_pair(1),
            )
            plage_cpt = (
                f"du {perimetre['compta_debut']} au {perimetre['compta_fin']}"
                if perimetre["compta_debut"]
                else "Aucune donnée"
            )
            _safe_addstr(
                win_d,
                12,
                5,
                f"Plage de dates   : {plage_cpt}",
                curses.color_pair(1),
            )
            win_d.refresh()
        else:
            _safe_addstr(
                stdscr,
                6,
                4,
                "Terminal trop étroit (minimum recommandé : 80x20).",
                curses.color_pair(4) | curses.A_BOLD,
            )

        _safe_addstr(
            stdscr,
            h - 2,
            2,
            " [R] Rafraîchir   [Q / ÉCHAP] Retour au menu Debug",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        if key in (ord("r"), ord("R")):
            continue


def afficher_diagnostic_reste_releve_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_BANQUE_DIAG] : Répartition par année et Top montants OFX non rapprochés."""
    curses.curs_set(0)
    scroll_idx = 0

    while True:
        h, w = stdscr.getmaxyx()
        diag = diagnostiquer_reste_releve(limite_lignes=50)
        par_annee = diag["par_annee"]
        top_lignes = diag["top_lignes"]
        nb_ecartes = diag["nb_ecartes"]

        stdscr.clear()
        draw_header_fn(
            stdscr, "DEB", "DIAGNOSTIC DU RESTE DE RELEVÉ NON RAPPROCHÉ"
        )

        # Zone 1 : Répartition par année
        _safe_addstr(
            stdscr,
            4,
            3,
            f"RÉPARTITION PAR ANNÉE (lignes actives non pointées | {nb_ecartes} écartée(s) ignorée(s)) :",
            curses.color_pair(3) | curses.A_BOLD,
        )

        y = 6
        if not par_annee:
            _safe_addstr(
                stdscr,
                y,
                5,
                "Aucune ligne OFX active en attente de rapprochement.",
                curses.color_pair(2) | curses.A_BOLD,
            )
            y += 2
        else:
            for r in par_annee[:5]:
                ligne_an = (
                    f"Année {r['annee']} : {r['nb_lignes']:>4} ligne(s) | "
                    f"Crédits: {r['total_credits']:+10.2f} € | "
                    f"Débits: {r['total_debits']:+10.2f} € | "
                    f"Net: {r['total_net']:+10.2f} €"
                )
                _safe_addstr(stdscr, y, 5, ligne_an, curses.color_pair(4))
                y += 1
            y += 1

        # Zone 2 : Top plus gros montants en attente (scrollable)
        _safe_addstr(
            stdscr,
            y,
            3,
            f"TOP PLUS GROS MONTANTS EN ATTENTE ({len(top_lignes)} affiché(s)) :",
            curses.color_pair(3) | curses.A_BOLD,
        )
        y += 1
        entete = f"{'ANNÉE':<6} | {'DATE':<10} | {'MONTANT':>12} | {'LIBELLÉ'}"
        _safe_addstr(stdscr, y, 3, entete, curses.color_pair(3) | curses.A_UNDERLINE)
        y += 1

        zone_h = max(1, h - 3 - y)
        max_scroll = max(0, len(top_lignes) - zone_h)
        scroll_idx = max(0, min(scroll_idx, max_scroll))

        if not top_lignes:
            _safe_addstr(stdscr, y, 5, "Aucune ligne en attente.", curses.A_DIM)
        else:
            for idx in range(scroll_idx, min(scroll_idx + zone_h, len(top_lignes))):
                l = top_lignes[idx]
                row_y = y + (idx - scroll_idx)
                lib_max = max(10, w - 42)
                texte = (
                    f"{l['annee']:<6} | {l['date_operation']:<10} | "
                    f"{l['montant']:+10.2f} € | {l['libelle'][:lib_max]}"
                )
                _safe_addstr(stdscr, row_y, 3, texte, curses.color_pair(1))

        _safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Défiler   [R] Rafraîchir   [Q / ÉCHAP] Retour",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == curses.KEY_UP and scroll_idx > 0:
            scroll_idx -= 1
        elif key == curses.KEY_DOWN and scroll_idx < max_scroll:
            scroll_idx += 1
        elif key == curses.KEY_PPAGE:
            scroll_idx = max(0, scroll_idx - zone_h)
        elif key == curses.KEY_NPAGE:
            scroll_idx = min(max_scroll, scroll_idx + zone_h)


def formulaire_annuler_rapprochements_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_BANQUE_RESET_RAPPRO] : Annule les rapprochements mais conserve les OFX."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "ANNULATION DES RAPPROCHEMENTS BANCAIRES")
    _safe_addstr(
        stdscr,
        7,
        4,
        "ATTENTION : Vous allez annuler TOUS les rapprochements bancaires validés !",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Les relevés OFX importés, les comptes IBAN et les écritures comptables sont CONSERVÉS.",
    )
    _safe_addstr(
        stdscr,
        10,
        4,
        "Utile pour re-tester le rapprochement automatique ou manuel depuis le début.",
        curses.A_DIM,
    )
    _safe_addstr(
        stdscr,
        12,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = vider_rapprochements_bancaires(supprimer_releves=False)
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_purge_totale_banque_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_BANQUE_PURGE_TOTALE] : Vide OFX, contrôles et rapprochements, IDs à 1."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "PURGE TOTALE DES RELEVÉS & RAPPROCHEMENTS")
    _safe_addstr(
        stdscr,
        7,
        4,
        "ATTENTION : Vous allez supprimer TOUS les relevés OFX, contrôles et rapprochements !",
        curses.color_pair(5) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Les séquenceurs AUTOINCREMENT seront remis à zéro (les prochains IDs repartiront à 1).",
    )
    _safe_addstr(
        stdscr,
        10,
        4,
        "Le paramétrage des comptes bancaires (IBAN) et les écritures du journal sont CONSERVÉS.",
        curses.A_DIM,
    )
    _safe_addstr(
        stdscr,
        12,
        4,
        "Appuyez sur [O] pour confirmer la purge totale ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = vider_rapprochements_bancaires(supprimer_releves=True)
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_vider_moyens_paiement_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_BANQUE_VIDER_MP] : Vide uniquement la table mouvements_moyens_paiement."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "PURGE DES MOYENS DE PAIEMENT DU JOURNAL")
    _safe_addstr(
        stdscr,
        7,
        4,
        "ATTENTION : Vous allez effacer tous les moyens de paiement associés aux écritures !",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Les écritures comptables elles-mêmes ne seront pas modifiées.",
    )
    _safe_addstr(
        stdscr,
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = vider_moyens_paiement()
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_purger_abonnements_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_PURGER_ABONNEMENTS] : Purge tous les abonnements et échéanciers."""
    curses.curs_set(0)
    h, _ = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "PURGE TOTALE DES ABONNEMENTS & ÉCHÉANCIERS")
    _safe_addstr(
        stdscr,
        7,
        4,
        "ATTENTION : Vous allez supprimer tous les abonnements et toutes leurs échéances !",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Les écritures déjà passées au journal comptable ne seront pas supprimées.",
    )
    _safe_addstr(
        stdscr,
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = purger_tous_les_abonnements()
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_reset_echeances_abonnements_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_RESET_ABONNEMENTS] : Repasse les échéances de l'exercice en A_VENIR."""
    curses.curs_set(0)
    h, _ = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(
        stdscr, "DEB", f"RÉINITIALISATION DES ÉCHÉANCIERS (EXERCICE {ex_actif})"
    )
    _safe_addstr(
        stdscr,
        7,
        4,
        f"Toutes les échéances de l'exercice {ex_actif} seront remises au statut A_VENIR.",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Les écritures comptables (et rapprochements) générées par ces échéances seront supprimées.",
    )
    _safe_addstr(
        stdscr,
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = reinitialiser_echeances_abonnements_exercice(
            annee=ex_actif, supprimer_ecritures_liees=True
        )
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_simuler_ouverture_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_SIMULER_OUVERTURE] : Simule les traitements d'ouverture à une date choisie."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(
        stdscr, "DEB", f"SIMULATION DU CONTRÔLE D'OUVERTURE (EXERCICE {ex_actif})"
    )
    _safe_addstr(
        stdscr,
        6,
        4,
        "Permet de tester la détection d'ouverture (ex: échéances échues) sans changer l'horloge.",
        curses.color_pair(3),
    )

    win = curses.newwin(6, 56, max(8, h // 2 - 3), max(2, (w - 56) // 2))
    win.box()
    _safe_addstr(
        win, 0, 2, " DATE DE SIMULATION ", curses.color_pair(4) | curses.A_BOLD
    )
    _safe_addstr(win, 2, 2, "Date de référence (JJ/MM/AAAA, ÉCHAP = annuler) :")
    win.refresh()

    date_def = datetime.now().strftime("%d/%m/%Y")
    date_saisie = saisir_date_intelligente(win, 4, 2, valeur_initiale=date_def)
    if not date_saisie:
        return

    dt_sim = datetime.strptime(date_saisie, "%d/%m/%Y").date()
    executer_traitements_ouverture_ui(
        stdscr, date_reference=dt_sim, afficher_si_vide=True
    )


def exiger_date_simulee_mode_test(stdscr, draw_header_fn) -> bool:
    """En environnement TEST uniquement, impose la saisie/confirmation d'une date simulée dans l'exercice actif."""
    if not est_mode_test():
        return True

    curses.curs_set(0)
    ex_actif = session.obtenir_exercice_actif()
    dt_persistee = obtenir_date_simulee_persistee()
    if dt_persistee is not None and dt_persistee.year == ex_actif:
        dt_defaut = dt_persistee
    elif date.today().year == ex_actif:
        dt_defaut = date.today()
    else:
        dt_defaut = date(ex_actif, 1, 1)

    msg_err = ""
    val_courante = dt_defaut.strftime("%d/%m/%Y")

    while True:
        h, w = stdscr.getmaxyx()
        stdscr.clear()
        draw_header_fn(
            stdscr, "TST", f"DATE SIMULÉE OBLIGATOIRE — MODE TEST (EXERCICE {ex_actif})"
        )
        _safe_addstr(
            stdscr,
            5,
            4,
            "Environnement TEST actif : vous devez confirmer ou saisir la date simulée du jour.",
            curses.color_pair(4) | curses.A_BOLD,
        )
        _safe_addstr(
            stdscr,
            6,
            4,
            f"La date doit impérativement appartenir à l'exercice actif ({ex_actif} : 01/01/{ex_actif} → 31/12/{ex_actif}).",
            curses.color_pair(3),
        )
        if dt_persistee is not None:
            _safe_addstr(
                stdscr,
                8,
                4,
                f"Dernière date simulée conservée : {dt_persistee.strftime('%d/%m/%Y')}",
                curses.color_pair(1),
            )
        if msg_err:
            _safe_addstr(stdscr, 10, 4, f" {msg_err} ", curses.color_pair(5) | curses.A_BOLD)

        pop_w = min(64, max(44, w - 4))
        win = curses.newwin(6, pop_w, max(12, h // 2 - 2), max(2, (w - pop_w) // 2))
        win.box()
        _safe_addstr(
            win, 0, 2, f" DATE SIMULÉE ({ex_actif}) ", curses.color_pair(4) | curses.A_BOLD
        )
        _safe_addstr(win, 2, 2, "Date du jour simulée (JJ/MM/AAAA, ENTRÉE = valider) :")
        stdscr.refresh()
        win.refresh()

        date_saisie = saisir_date_intelligente(win, 4, 2, valeur_initiale=val_courante)
        if not date_saisie:
            msg_err = f"Saisie obligatoire en mode TEST : validez une date de l'exercice {ex_actif}."
            continue

        try:
            dt_sim = datetime.strptime(date_saisie, "%d/%m/%Y").date()
        except ValueError:
            msg_err = "Format de date invalide (attendu JJ/MM/AAAA)."
            continue

        if dt_sim.year != ex_actif:
            val_courante = date_saisie
            msg_err = (
                f"Refusé : la date {date_saisie} est hors de l'exercice actif ({ex_actif})."
            )
            continue

        session.definir_date_simulee(dt_sim)
        sauvegarder_date_simulee_persistee(dt_sim)

        nb_post = compter_operations_apres_date(ex_actif, dt_sim)
        if nb_post > 0:
            _afficher_message_debug(
                stdscr,
                h,
                True,
                f"Date simulée fixée au {dt_sim.strftime('%d/%m/%Y')} "
                f"(attention : {nb_post} écriture(s) existent après cette date).",
            )
        return True


def formulaire_simuler_date_systeme_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_SIMULER_DATE_SYSTEME] : Simule la date du jour pour toute la session."""
    curses.curs_set(0)

    while True:
        h, w = stdscr.getmaxyx()
        dt_courante = session.obtenir_date_du_jour()
        est_sim = session.est_date_simulee()
        ex_actif = session.obtenir_exercice_actif()
        mode_test = est_mode_test()

        stdscr.clear()
        draw_header_fn(
            stdscr, "DEB", f"SIMULATION DE LA DATE SYSTÈME (EXERCICE {ex_actif})"
        )
        _safe_addstr(
            stdscr,
            5,
            4,
            "Permet de tester le Tableau de bord, les budgets, l'atterrissage, les états financiers",
            curses.color_pair(3),
        )
        _safe_addstr(
            stdscr,
            6,
            4,
            f"et les échéances à n'importe quelle date de l'exercice {ex_actif} (sans modifier l'horloge du PC).",
            curses.color_pair(3),
        )

        etat_str = (
            f"Date active : {dt_courante.strftime('%d/%m/%Y')}  [DATE SIMULÉE]"
            if est_sim
            else f"Date active : {dt_courante.strftime('%d/%m/%Y')}  (date système réelle)"
        )
        _safe_addstr(
            stdscr,
            8,
            4,
            etat_str,
            (curses.color_pair(5) if (est_sim and dt_courante != date.today()) else curses.color_pair(6))
            | curses.A_BOLD,
        )
        if mode_test:
            _safe_addstr(
                stdscr,
                9,
                4,
                "Mode TEST : la date simulée est conservée automatiquement entre les sessions.",
                curses.color_pair(4),
            )

        _safe_addstr(
            stdscr,
            11,
            4,
            f"[ENTRÉE] Définir une nouvelle date simulée (dans l'exercice {ex_actif})",
            curses.color_pair(1) | curses.A_BOLD,
        )
        _safe_addstr(
            stdscr,
            13,
            4,
            "[R]      Revenir à la date système réelle",
            curses.color_pair(1),
        )
        _safe_addstr(
            stdscr,
            h - 2,
            2,
            " [ENTRÉE] Choisir date   [R] Date réelle   [Q/ÉCHAP] Retour",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key in (ord("r"), ord("R")):
            if mode_test and date.today().year != ex_actif:
                _afficher_message_debug(
                    stdscr,
                    h,
                    False,
                    f"En mode TEST, la date réelle ({date.today().strftime('%d/%m/%Y')}) est hors de l'exercice {ex_actif}.",
                )
                continue
            session.definir_date_simulee(None)
            if mode_test:
                sauvegarder_date_simulee_persistee(date.today())
            _afficher_message_debug(
                stdscr, h, True, "Retour à la date système réelle effectué."
            )
            executer_traitements_ouverture_ui(stdscr, date_reference=session.obtenir_date_du_jour())
        elif key in (10, 13, curses.KEY_ENTER):
            win = curses.newwin(6, 58, max(8, h // 2 - 3), max(2, (w - 58) // 2))
            win.box()
            _safe_addstr(
                win,
                0,
                2,
                f" DATE SYSTÈME SIMULÉE ({ex_actif}) ",
                curses.color_pair(4) | curses.A_BOLD,
            )
            _safe_addstr(win, 2, 2, "Date souhaitée (JJ/MM/AAAA, ÉCHAP = annuler) :")
            win.refresh()

            date_def = (
                dt_courante.strftime("%d/%m/%Y")
                if dt_courante.year == ex_actif
                else f"01/01/{ex_actif}"
            )
            date_saisie = saisir_date_intelligente(win, 4, 2, valeur_initiale=date_def)
            if not date_saisie:
                continue
            dt_sim = datetime.strptime(date_saisie, "%d/%m/%Y").date()
            if dt_sim.year != ex_actif:
                _afficher_message_debug(
                    stdscr,
                    h,
                    False,
                    f"Refusé : la date {date_saisie} est extérieure à l'exercice actif ({ex_actif}).",
                )
                continue
            session.definir_date_simulee(dt_sim)
            if mode_test:
                sauvegarder_date_simulee_persistee(dt_sim)
            nb_post = compter_operations_apres_date(ex_actif, dt_sim)
            msg_ok = (
                f"Date simulée fixée au {dt_sim.strftime('%d/%m/%Y')}."
                + (
                    f" Attention : {nb_post} écriture(s) existent après cette date."
                    if nb_post > 0
                    else ""
                )
            )
            _afficher_message_debug(stdscr, h, True, msg_ok)
            executer_traitements_ouverture_ui(stdscr, date_reference=dt_sim)


def formulaire_reset_complet_tests_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_RESET_COMPLET_TESTS] : Efface tout sauf le plan de comptes et les comptes bancaires."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "RÉINITIALISATION COMPLÈTE POUR TESTS")
    _safe_addstr(
        stdscr,
        6,
        4,
        "ATTENTION : Réinitialisation globale de la base de données !",
        curses.color_pair(5) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        8,
        4,
        "SERONT EFFACÉS (sur tous les exercices) :",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(stdscr, 9, 6, "- Toutes les écritures comptables (journal, mouvements, moyens de paiement)")
    _safe_addstr(stdscr, 10, 6, "- Tous les relevés OFX, rapprochements et contrôles bancaires")
    _safe_addstr(stdscr, 11, 6, "- Tous les abonnements, échéanciers, tiers, lettrages et clôtures")
    _safe_addstr(stdscr, 12, 6, "- Tout le budget prévisionnel (modèle mensuel type et trame des 12 mois)")

    _safe_addstr(
        stdscr,
        14,
        4,
        "SERONT CONSERVÉS INTACTS :",
        curses.color_pair(2) | curses.A_BOLD,
    )
    _safe_addstr(stdscr, 15, 6, "+ Le plan de comptes complet (et les exercices, remis ouverts)")
    _safe_addstr(stdscr, 16, 6, "+ Les comptes bancaires (IBAN) et leurs liaisons comptables")

    _safe_addstr(
        stdscr,
        19,
        4,
        "Appuyez sur [O] pour CONFIRMER la réinitialisation ou une autre touche pour annuler.",
        curses.A_BOLD,
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = reinitialiser_base_pour_tests()
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_purger_budget_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_PURGER_BUDGET] : Purge le budget prévisionnel de l'exercice actif."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", f"PURGE DU BUDGET PRÉVISIONNEL ({ex_actif})")
    _safe_addstr(
        stdscr,
        7,
        4,
        f"ATTENTION : Effacer tout le budget prévisionnel de {ex_actif} (modèle type + 12 mois) ?",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Les écritures comptables et le plan de comptes ne sont pas affectés.",
    )
    _safe_addstr(
        stdscr,
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = purger_budget_exercice(ex_actif)
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_generer_budget_test_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_GENERER_BUDGET] : Génère un budget mensuel type + 12 mois de test."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", f"GÉNÉRATION D'UN BUDGET DE TEST ({ex_actif})")
    _safe_addstr(
        stdscr,
        7,
        4,
        f"Remplacer le budget de {ex_actif} par un modèle mensuel type équilibré + 12 mois de test ?",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Injecte des montants types (produits, charges, emprunt, épargne) et ajuste août en déficit.",
    )
    _safe_addstr(
        stdscr,
        11,
        4,
        "Appuyez sur [O] pour confirmer ou sur une autre touche pour annuler.",
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = generer_budget_test_exercice(ex_actif)
        _afficher_message_debug(stdscr, h, ok, msg)


def afficher_verification_xml_analyse_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_VERIFIER_XML_ANALYSE] : Contrôle syntaxique et fonctionnel des 3 XML."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()
    resultats = verifier_configs_xml_analyse()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "VÉRIFICATION DES CONFIGURATIONS XML D'ANALYSE")

    y = 6
    for res in resultats:
        attr = (
            curses.color_pair(2) | curses.A_BOLD
            if res["ok"]
            else curses.color_pair(5) | curses.A_BOLD
        )
        _safe_addstr(stdscr, y, 4, f"config/{res['fichier']}", curses.color_pair(3) | curses.A_BOLD)
        _safe_addstr(stdscr, y + 1, 6, f"Alimente : {res['usage']}", curses.A_DIM)
        _safe_addstr(stdscr, y + 2, 6, f"Statut   : {res['detail']}", attr)
        y += 4

    _safe_addstr(
        stdscr,
        h - 2,
        2,
        " Appuyez sur une touche pour revenir au menu Debug ",
        curses.A_BOLD,
    )
    stdscr.refresh()
    stdscr.getch()


def formulaire_injecter_compte_banque_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_BANQUE_INJECTER_COMPTE] : Injecte le(s) compte(s) bancaire(s) de référence."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "INJECTION DU COMPTE BANCAIRE DE RÉFÉRENCE")
    _safe_addstr(
        stdscr,
        6,
        4,
        "Cette action va injecter le(s) compte(s) bancaire(s) défini(s) dans :",
        curses.color_pair(3) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        7,
        6,
        "config/comptes_bancaires_debug.json (IBAN, identifiants OFX et liaison comptable).",
        curses.color_pair(1),
    )
    _safe_addstr(
        stdscr,
        9,
        4,
        "Si un IBAN existe déjà en base, aucun doublon ne sera créé (seules les liaisons",
        curses.A_DIM,
    )
    _safe_addstr(
        stdscr,
        10,
        4,
        "manquantes seront rétablies).",
        curses.A_DIM,
    )
    _safe_addstr(
        stdscr,
        13,
        4,
        "Appuyez sur [O] pour injecter maintenant ou sur une autre touche pour annuler.",
        curses.color_pair(4) | curses.A_BOLD,
    )
    stdscr.refresh()

    if stdscr.getch() in (ord("o"), ord("O")):
        ok, msg = injecter_comptes_bancaires_debug()
        _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_reset_usine_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_RESET_USINE] : Sauvegarde de secours obligatoire, effacement total et arrêt propre."""
    curses.curs_set(0)
    h, w = stdscr.getmaxyx()

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "REMISE À ZÉRO COMPLÈTE DU LOGICIEL (USINE)")
    _safe_addstr(
        stdscr,
        5,
        4,
        "ATTENTION : EFFACEMENT COMPLET DE LA BASE DE DONNÉES !",
        curses.color_pair(5) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        7,
        4,
        "Cette action supprime intégralement data/compta_perso.db (plan de comptes,",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        8,
        4,
        "exercices, écritures, banques, OFX, tiers, abonnements, budget) et le hash.",
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        10,
        4,
        "SÉCURITÉ : Une sauvegarde de secours complète sera automatiquement créée",
        curses.color_pair(3) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        11,
        4,
        "avant suppression dans data/SAVBDD/ (<horodatage>_SAV_SECOURS_AVANT_RESET_USINE.db).",
        curses.color_pair(3),
    )
    _safe_addstr(
        stdscr,
        13,
        4,
        "Le logiciel s'arrêtera proprement : vous devrez tout réinitialiser au prochain lancement.",
        curses.color_pair(1),
    )
    _safe_addstr(
        stdscr,
        16,
        4,
        "Pour confirmer, saisissez exactement RAZ puis [ENTRÉE] (ÉCHAP pour annuler) : ",
        curses.color_pair(4) | curses.A_BOLD,
    )
    stdscr.refresh()

    saisie = saisir_texte_utf8(
        stdscr,
        16,
        82,
        6,
        valeur_init="",
        retourner_none_si_echap=True,
    )
    if saisie is None or saisie.strip().upper() != "RAZ":
        _afficher_message_debug(stdscr, h, False, "Remise à zéro usine annulée.")
        return

    ok, msg = reinitialiser_usine_complete()
    if not ok:
        _afficher_message_debug(stdscr, h, False, msg)
        return

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "REMISE À ZÉRO USINE TERMINÉE")
    _safe_addstr(
        stdscr,
        h // 2 - 1,
        max(2, (w - len(msg)) // 2),
        f" {msg} ",
        curses.color_pair(2) | curses.A_BOLD,
    )
    note = "Le logiciel va maintenant se fermer proprement. Relancez-le pour repartir à zéro."
    _safe_addstr(
        stdscr,
        h // 2 + 1,
        max(2, (w - len(note)) // 2),
        note,
        curses.color_pair(4) | curses.A_BOLD,
    )
    _safe_addstr(
        stdscr,
        h - 2,
        4,
        "Appuyez sur une touche pour quitter le logiciel...",
        curses.A_DIM,
    )
    stdscr.refresh()
    stdscr.getch()
    raise ArretLogicielSansSauvegarde()


def _creer_fichier_profil_perso_ui(stdscr, draw_header_fn) -> None:
    """Assistant pour compiler un Pack XML (+ ODS optionnel) en un fichier unique dans data/."""
    import os

    from modules.debug_profil_perso import construire_fichier_profil_perso

    h, w = stdscr.getmaxyx()
    ex_actif = session.obtenir_exercice_actif()
    chemin_defaut = os.path.join(BASE_DIR, "data", "profil_debug_perso.json")

    stdscr.clear()
    draw_header_fn(stdscr, "DEB", "CRÉATION D'UN PROFIL UNIQUE PERSONNALISÉ (.JSON)")
    _safe_addstr(
        stdscr,
        5,
        4,
        "Fusionne votre Pack XML de référentiels (+ .ods optionnel) en un seul fichier",
        curses.color_pair(1),
    )
    _safe_addstr(
        stdscr,
        6,
        4,
        "portable à déposer dans data/ (ignoré par Git) et réutilisable partout.",
        curses.color_pair(1),
    )
    largeur_champ = max(30, min(110, w - 8))

    _safe_addstr(
        stdscr,
        8,
        4,
        "1. Chemin du Pack XML de référentiels (referentiels_*.xml) [obligatoire] :",
        curses.color_pair(3) | curses.A_BOLD,
    )
    stdscr.refresh()
    s_ref = saisir_texte_utf8(
        stdscr, 9, 4, largeur_champ, valeur_init="", retourner_none_si_echap=True
    )
    if s_ref is None or not s_ref.strip():
        return

    _safe_addstr(
        stdscr,
        11,
        4,
        "2. Chemin du tableur .ods de l'exercice précédent [optionnel, vide = XML seul] :",
        curses.color_pair(3) | curses.A_BOLD,
    )
    stdscr.refresh()
    s_ods = saisir_texte_utf8(
        stdscr, 12, 4, largeur_champ, valeur_init="", retourner_none_si_echap=True
    )
    if s_ods is None:
        return

    _safe_addstr(
        stdscr,
        14,
        4,
        "3. Fichier unique de sortie (.json) :",
        curses.color_pair(3) | curses.A_BOLD,
    )
    stdscr.refresh()
    s_out = saisir_texte_utf8(
        stdscr, 15, 4, largeur_champ, valeur_init=chemin_defaut, retourner_none_si_echap=True
    )
    if s_out is None or not s_out.strip():
        return

    ok, msg, _ = construire_fichier_profil_perso(
        chemin_ref_xml=s_ref.strip(),
        chemin_ods=s_ods.strip(),
        chemin_sortie=s_out.strip(),
        annee=ex_actif,
    )
    _afficher_message_debug(stdscr, h, ok, msg)


def formulaire_init_base_test_realiste_debug(stdscr, draw_header_fn):
    """Action XML [DEBUG_INIT_BASE_TEST_REALISTE] : Initialisation d'une base de test réaliste + Défi d'audit."""
    from modules.debug_test_seeder import (
        NB_ERREURS_CONTROLE_MAX,
        NB_ERREURS_DEFI_MAX,
        NB_ERREURS_SILENCIEUSES_MAX,
        evaluer_defi_anomalies,
        initialiser_base_test_realiste,
    )

    curses.curs_set(0)
    idx_sel = 0
    scroll_offset = 0
    indices_reveles: set[int] = set()
    solutions_revelees: set[int] = set()

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        ex_actif = session.obtenir_exercice_actif()
        draw_header_fn(
            stdscr, "DEB", f"BASE DE TEST RÉALISTE & DÉFI D'AUDIT (EX. {ex_actif})"
        )

        defi = evaluer_defi_anomalies(ex_actif)
        anomalies = defi["anomalies"]
        max_rows = max(1, h - 13)
        if anomalies:
            idx_sel = max(0, min(idx_sel, len(anomalies) - 1))
            if idx_sel < scroll_offset:
                scroll_offset = idx_sel
            elif idx_sel >= scroll_offset + max_rows:
                scroll_offset = idx_sel - max_rows + 1
        else:
            idx_sel = 0
            scroll_offset = 0

        _safe_addstr(
            stdscr,
            4,
            3,
            "Générez en un clic une base réaliste sur une période choisie : banque principale ★,",
            curses.color_pair(1),
        )
        _safe_addstr(
            stdscr,
            5,
            3,
            "caisse, bilan d'ouverture équilibré, moyens de paiement, tiers avec échéances,",
            curses.color_pair(1),
        )
        _safe_addstr(
            stdscr,
            6,
            3,
            "abonnements, immobilisation, budget cohérent et relevé bancaire assorti.",
            curses.color_pair(1),
        )

        # --- Bloc Défi d'audit en cours ---
        y_defi = 8
        if defi["actif"]:
            total = defi["total"]
            corr = defi["corrigees"]
            bravo = corr == total
            nb_sil_total = sum(1 for a in anomalies if a.get("est_silencieuse"))
            nb_ctrl_total = total - nb_sil_total
            repart = f" — {nb_ctrl_total} contrôle(s) / {nb_sil_total} silencieuse(s)"
            titre_defi = (
                f" DÉFI D'AUDIT TERMINÉ ! ({corr}/{total} erreurs corrigées{repart}) "
                if bravo
                else f" DÉFI D'AUDIT EN COURS : {corr}/{total} corrigée(s){repart} "
            )
            attr_titre = (
                curses.color_pair(6) | curses.A_BOLD
                if bravo
                else curses.color_pair(4) | curses.A_BOLD
            )
            _safe_addstr(stdscr, y_defi, 3, titre_defi[: max(1, w - 4)], attr_titre)

            y_row = y_defi + 2
            fin_aff = min(len(anomalies), scroll_offset + max_rows)
            for idx_zero in range(scroll_offset, fin_aff):
                an = anomalies[idx_zero]
                if y_row >= h - 3:
                    break
                idx = idx_zero + 1
                cle_an = an["id_defi"]
                est_sel = idx_zero == idx_sel
                est_sil = bool(an.get("est_silencieuse"))
                tag_type = "[SILENCIEUSE]" if est_sil else "[CONTRÔLE]   "
                attr_tag = (
                    curses.color_pair(3) | curses.A_BOLD if est_sil else curses.A_DIM
                )

                if an["corrigee"]:
                    badge = "[CORRIGÉE ✓]"
                    attr_b = curses.color_pair(6) | curses.A_BOLD
                else:
                    badge = "[À TROUVER ?]"
                    attr_b = curses.color_pair(4) | curses.A_BOLD

                if cle_an in solutions_revelees or an["corrigee"]:
                    detail = an["solution"]
                elif cle_an in indices_reveles:
                    detail = f"{an['titre']} — Indice : {an['indice']}"
                else:
                    nature_txt = "silencieuse" if est_sil else "mystère"
                    detail = f"Anomalie {nature_txt} #{idx} ([I] indice / [R] solution)"

                if est_sel:
                    ligne_sel = f" > {badge:<13} {tag_type} {detail}"
                    _safe_addstr(
                        stdscr,
                        y_row,
                        2,
                        f"{ligne_sel:<{max(1, w - 4)}}"[: max(1, w - 4)],
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    _safe_addstr(stdscr, y_row, 2, "   ", curses.color_pair(1))
                    _safe_addstr(stdscr, y_row, 5, f"{badge:<13}", attr_b)
                    _safe_addstr(stdscr, y_row, 19, tag_type, attr_tag)
                    _safe_addstr(
                        stdscr,
                        y_row,
                        33,
                        detail[: max(1, w - 35)],
                        curses.color_pair(1),
                    )
                y_row += 1
        else:
            _safe_addstr(
                stdscr,
                y_defi,
                3,
                "Aucun défi d'audit actif sur cet exercice (pressez [G] pour initialiser une base de test).",
                curses.color_pair(3),
            )

        pied = (
            " [↑/↓] Choisir  [I] Indice  [R] Solution  "
            "[G] Générer base  [C] Créer profil  [A] Actualiser  [Q/ÉCHAP] Retour "
        )
        _safe_addstr(stdscr, h - 1, 0, pied[: max(1, w - 1)], curses.A_REVERSE)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        if key == curses.KEY_UP and anomalies and idx_sel > 0:
            idx_sel -= 1
            continue
        if key == curses.KEY_DOWN and anomalies and idx_sel < len(anomalies) - 1:
            idx_sel += 1
            continue
        if key in (ord("i"), ord("I")) and anomalies:
            cle_an = anomalies[idx_sel]["id_defi"]
            if cle_an in indices_reveles:
                indices_reveles.discard(cle_an)
            else:
                indices_reveles.add(cle_an)
                solutions_revelees.discard(cle_an)
            continue
        if key in (ord("r"), ord("R")) and anomalies:
            cle_an = anomalies[idx_sel]["id_defi"]
            if cle_an in solutions_revelees:
                solutions_revelees.discard(cle_an)
            else:
                solutions_revelees.add(cle_an)
            continue
        if key in (ord("a"), ord("A")):
            continue
        if key in (ord("c"), ord("C")):
            _creer_fichier_profil_perso_ui(stdscr, draw_header_fn)
            continue

        if key in (ord("g"), ord("G")):
            import os

            from utils.explorateur import selectionner_fichier

            stdscr.clear()
            draw_header_fn(
                stdscr, "DEB", f"PARAMÉTRAGE DE LA BASE DE TEST (EX. {ex_actif})"
            )
            _safe_addstr(
                stdscr,
                4,
                4,
                "ATTENTION : les écritures, banques (relevés), tiers, abonnements et budget actuels seront remplacés.",
                curses.color_pair(4) | curses.A_BOLD,
            )
            _safe_addstr(
                stdscr,
                6,
                4,
                "0. Mode de génération : [A] Anonyme (générique)  |  [P] Personnalisé (fichier .json)  [Q] Annuler",
                curses.color_pair(3) | curses.A_BOLD,
            )
            stdscr.refresh()
            curses.curs_set(0)
            k_mode = stdscr.getch()
            if k_mode in (ord("q"), ord("Q"), 27):
                continue
            chemin_profil_json = ""
            if k_mode in (ord("p"), ord("P")):
                mode_choisi = "personnalise"
                dossier_data = os.path.join(BASE_DIR, "data")
                chemin_profil_json = selectionner_fichier(
                    stdscr,
                    extensions_autorisees=(".json",),
                    titre="SÉLECTIONNER LE PROFIL PERSONNALISÉ (.JSON DANS DATA/)",
                    dossier_initial=dossier_data if os.path.isdir(dossier_data) else None,
                )
                if not chemin_profil_json:
                    continue
                stdscr.clear()
                draw_header_fn(
                    stdscr, "DEB", f"PARAMÉTRAGE BASE PERSONNALISÉE (EX. {ex_actif})"
                )
                _safe_addstr(
                    stdscr,
                    4,
                    4,
                    f"Profil sélectionné : {os.path.basename(chemin_profil_json)}",
                    curses.color_pair(6) | curses.A_BOLD,
                )
            elif k_mode in (ord("a"), ord("A"), 10, 13):
                mode_choisi = "anonyme"
            else:
                _afficher_message_debug(
                    stdscr, h, False, "Choix de mode invalide (tapez A ou P)."
                )
                continue

            lbl_mode = "PERSONNALISÉ" if mode_choisi == "personnalise" else "ANONYME"
            _safe_addstr(
                stdscr,
                6,
                4,
                f"Mode sélectionné : {lbl_mode:<70}",
                curses.color_pair(6) | curses.A_BOLD,
            )
            _safe_addstr(
                stdscr,
                8,
                4,
                "1. Mois de début (1 à 12) [défaut 1] : ",
                curses.color_pair(3) | curses.A_BOLD,
            )
            stdscr.refresh()
            s_deb = saisir_texte_utf8(
                stdscr, 8, 43, 4, valeur_init="1", retourner_none_si_echap=True
            )
            if s_deb is None:
                continue
            try:
                m_deb = int(s_deb.strip() or "1")
                if not (1 <= m_deb <= 12):
                    raise ValueError
            except ValueError:
                _afficher_message_debug(
                    stdscr, h, False, "Mois de début invalide (entier entre 1 et 12)."
                )
                continue

            def_fin = str(min(12, max(m_deb, 3)))
            _safe_addstr(
                stdscr,
                10,
                4,
                f"2. Mois de fin ({m_deb} à 12) [défaut {def_fin}] : ",
                curses.color_pair(3) | curses.A_BOLD,
            )
            stdscr.refresh()
            s_fin = saisir_texte_utf8(
                stdscr, 10, 43, 4, valeur_init=def_fin, retourner_none_si_echap=True
            )
            if s_fin is None:
                continue
            try:
                m_fin = int(s_fin.strip() or def_fin)
                if not (m_deb <= m_fin <= 12):
                    raise ValueError
            except ValueError:
                _afficher_message_debug(
                    stdscr, h, False, f"Mois de fin invalide (entre {m_deb} et 12)."
                )
                continue

            _safe_addstr(
                stdscr,
                12,
                4,
                f"3. Nombre total d'anomalies (0 à {NB_ERREURS_DEFI_MAX}) [0 = base 100% propre] : ",
                curses.color_pair(3) | curses.A_BOLD,
            )
            stdscr.refresh()
            s_err = saisir_texte_utf8(
                stdscr, 12, 71, 4, valeur_init="0", retourner_none_si_echap=True
            )
            if s_err is None:
                continue
            try:
                nb_err = int(s_err.strip() or "0")
                if not (0 <= nb_err <= NB_ERREURS_DEFI_MAX):
                    raise ValueError
            except ValueError:
                _afficher_message_debug(
                    stdscr,
                    h,
                    False,
                    f"Nombre d'erreurs invalide (entre 0 et {NB_ERREURS_DEFI_MAX}).",
                )
                continue

            nb_sil = 0
            if nb_err > 0:
                sil_min = max(0, nb_err - NB_ERREURS_CONTROLE_MAX)
                sil_max = min(nb_err, NB_ERREURS_SILENCIEUSES_MAX)
                def_sil = str(max(sil_min, min(sil_max, nb_err // 2)))
                lbl_sil = f"4. Dont anomalies silencieuses ({sil_min} à {sil_max}) [défaut {def_sil}] : "
                _safe_addstr(
                    stdscr,
                    14,
                    4,
                    lbl_sil,
                    curses.color_pair(3) | curses.A_BOLD,
                )
                stdscr.refresh()
                s_sil = saisir_texte_utf8(
                    stdscr,
                    14,
                    4 + len(lbl_sil),
                    4,
                    valeur_init=def_sil,
                    retourner_none_si_echap=True,
                )
                if s_sil is None:
                    continue
                try:
                    nb_sil = int(s_sil.strip() or def_sil)
                    if not (sil_min <= nb_sil <= sil_max):
                        raise ValueError
                except ValueError:
                    _afficher_message_debug(
                        stdscr,
                        h,
                        False,
                        f"Nombre d'anomalies silencieuses invalide (entre {sil_min} et {sil_max}).",
                    )
                    continue

            nb_ctrl = nb_err - nb_sil
            _safe_addstr(
                stdscr,
                17,
                4,
                f"Confirmer [{lbl_mode}] M{m_deb:02d}->M{m_fin:02d} avec {nb_err} anomalie(s) ({nb_ctrl} contrôle / {nb_sil} silencieuse) ? [O/N] : ",
                curses.color_pair(4) | curses.A_BOLD,
            )
            stdscr.refresh()
            curses.curs_set(0)
            k_conf = stdscr.getch()
            if k_conf not in (ord("o"), ord("O")):
                _afficher_message_debug(stdscr, h, False, "Opération annulée.")
                continue

            ok, msg, _ = initialiser_base_test_realiste(
                mois_debut=m_deb,
                mois_fin=m_fin,
                nb_erreurs=nb_err,
                annee=ex_actif,
                nb_erreurs_silencieuses=nb_sil,
                mode=mode_choisi,
                chemin_profil_json=chemin_profil_json if mode_choisi == "personnalise" else "",
            )
            idx_sel = 0
            scroll_offset = 0
            indices_reveles.clear()
            solutions_revelees.clear()
            _afficher_message_debug(stdscr, h, ok, msg)


# === FIN FICHIER : ui/debug_menu.py ===
