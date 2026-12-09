# === MORCEAU 1/2 : IMPORTS & QUESTIONNAIRE D'INVENTAIRE ===
import curses

import core.session as session
from core.verrou import est_session_unique_active
from modules.comptabilite.immobilisations_data import (
    comptabiliser_amortissements_exercice,
    comptabiliser_sortie_immos_amorties,
    preparer_ecriture_amortissements_exercice,
    preparer_ecriture_sortie_immos_amorties,
)
from modules.exercices.cloture_data import (
    executer_cloture_definitive,
    simuler_cloture_exercice,
    verifier_prerequis_cloture,
)
from ui.composants_ui import safe_addstr

QUESTIONS_INVENTAIRE = [
    "Dotations aux amortissements et provisions enregistrées (comptes 68 / 28) ?",
    "Charges et produits constatés d'avance saisis (CCA 486 / PCA 487) ?",
    "Factures non parvenues et à établir enregistrées (FNP 408 / FAE 418) ?",
    "Soldes de trésorerie et rapprochements bancaires vérifiés (classe 5) ?",
    "Comptes d'attente et opérations diverses justifiés et soldés (471xx) ?",
]


def _ecran_validation_amortissements(
    stdscr, draw_header_fn, annee: int
) -> tuple[bool, bool]:
    """Étape d'inventaire : prévisualisation et validation de l'écriture d'amortissements.

    Retourne (continuer_cloture, amortissements_passes_ou_deja_passes).
    """
    prep = preparer_ecriture_amortissements_exercice(annee)
    if not prep["a_comptabiliser"]:
        return True, prep["deja_comptabilisees"] > 0

    msg_err = ""
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "CLO",
            f"CLÔTURE {annee} - INVENTAIRE : DOTATIONS AUX AMORTISSEMENTS",
        )

        safe_addstr(
            stdscr,
            4,
            4,
            f"Écriture d'inventaire proposée ({prep['date_op']}) : {prep['libelle']}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            stdscr,
            5,
            4,
            f"Immobilisations concernées : {len(prep['detail_immobilisations'])} bien(s)  |  "
            f"Total dotations : {prep['total_dotation']:.2f} EUR (regroupé par compte 28xxx)",
            curses.color_pair(3),
        )

        entete = f" {'COMPTE':<8} | {'LIBELLÉ DU COMPTE':<38} | {'DÉBIT (€)':>12} | {'CRÉDIT (€)':>12}"
        safe_addstr(
            stdscr,
            7,
            4,
            entete[: max(10, w - 6)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        y = 8
        for ligne in prep["lignes_ecriture"]:
            if y >= h - 7:
                break
            deb_s = f"{ligne['debit']:>12.2f}" if ligne["debit"] > 0 else f"{'':>12}"
            cred_s = f"{ligne['credit']:>12.2f}" if ligne["credit"] > 0 else f"{'':>12}"
            row_txt = (
                f" {ligne['id_compte']:<8} | {ligne['libelle_compte'][:38]:<38} | "
                f"{deb_s} | {cred_s}"
            )
            attr = (
                curses.color_pair(5) | curses.A_BOLD
                if ligne["id_compte"] in prep["comptes_manquants"]
                else curses.color_pair(1)
            )
            safe_addstr(stdscr, y, 4, row_txt[: max(10, w - 6)], attr)
            y += 1

        tot_txt = (
            f" {'TOTAL':<8} | {'ÉCRITURE ÉQUILIBRÉE (COURANTE)':<38} | "
            f"{prep['total_dotation']:>12.2f} | {prep['total_dotation']:>12.2f}"
        )
        safe_addstr(
            stdscr,
            min(y + 1, h - 6),
            4,
            tot_txt[: max(10, w - 6)],
            curses.color_pair(4) | curses.A_BOLD,
        )

        if prep["comptes_manquants"]:
            safe_addstr(
                stdscr,
                h - 5,
                4,
                f"Compte(s) manquant(s) au plan {annee} : {', '.join(prep['comptes_manquants'])}",
                curses.color_pair(5) | curses.A_BOLD,
            )
        elif msg_err:
            safe_addstr(
                stdscr,
                h - 5,
                4,
                msg_err[: max(10, w - 6)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [V/ENTRÉE] Valider et comptabiliser l'écriture   [I] Ignorer pour l'instant   [Q] Annuler clôture",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return False, False
        elif key in (ord("i"), ord("I")):
            return True, False
        elif key in (ord("v"), ord("V"), 10, curses.KEY_ENTER):
            ok, msg, _ = comptabiliser_amortissements_exercice(annee)
            if ok:
                stdscr.clear()
                draw_header_fn(
                    stdscr,
                    "CLO",
                    f"CLÔTURE {annee} - AMORTISSEMENTS COMPTABILISÉS",
                )
                safe_addstr(
                    stdscr,
                    h // 2,
                    max(2, (w - len(msg)) // 2),
                    msg[: max(10, w - 4)],
                    curses.color_pair(2) | curses.A_BOLD,
                )
                safe_addstr(
                    stdscr,
                    h - 2,
                    2,
                    "Pressez une touche pour passer au contrôle d'inventaire...",
                    curses.A_DIM,
                )
                stdscr.refresh()
                stdscr.getch()
                return True, True
            msg_err = msg


def _ecran_validation_sortie_immos_amorties(
    stdscr, draw_header_fn, annee: int
) -> bool:
    """Étape d'inventaire : proposition de sortie du bilan des immobilisations totalement amorties."""
    prep = preparer_ecriture_sortie_immos_amorties(annee)
    if not prep["a_sortir"]:
        return True

    msg_err = ""
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "CLO",
            f"CLÔTURE {annee} - INVENTAIRE : SORTIE IMMOBILISATIONS AMORTIES",
        )

        safe_addstr(
            stdscr,
            4,
            4,
            f"Écriture de sortie proposée ({prep['date_op']}) : {prep['libelle']}",
            curses.color_pair(4) | curses.A_BOLD,
        )
        noms_biens = ", ".join(im["libelle"] for im in prep["detail_immobilisations"])
        safe_addstr(
            stdscr,
            5,
            4,
            f"Biens à VNC = 0,00 € ({len(prep['detail_immobilisations'])}) : {noms_biens}"[: max(10, w - 6)],
            curses.color_pair(3),
        )

        entete = f" {'COMPTE':<8} | {'LIBELLÉ DU COMPTE':<38} | {'DÉBIT (€)':>12} | {'CRÉDIT (€)':>12}"
        safe_addstr(
            stdscr,
            7,
            4,
            entete[: max(10, w - 6)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        y = 8
        for ligne in prep["lignes_ecriture"]:
            if y >= h - 7:
                break
            deb_s = f"{ligne['debit']:>12.2f}" if ligne["debit"] > 0 else f"{'':>12}"
            cred_s = f"{ligne['credit']:>12.2f}" if ligne["credit"] > 0 else f"{'':>12}"
            row_txt = (
                f" {ligne['id_compte']:<8} | {ligne['libelle_compte'][:38]:<38} | "
                f"{deb_s} | {cred_s}"
            )
            attr = (
                curses.color_pair(5) | curses.A_BOLD
                if ligne["id_compte"] in prep["comptes_manquants"]
                else curses.color_pair(1)
            )
            safe_addstr(stdscr, y, 4, row_txt[: max(10, w - 6)], attr)
            y += 1

        tot_txt = (
            f" {'TOTAL':<8} | {'SORTIE BILANCIELLE (NEUTRE RÉSULTAT)':<38} | "
            f"{prep['total_sortie']:>12.2f} | {prep['total_sortie']:>12.2f}"
        )
        safe_addstr(
            stdscr,
            min(y + 1, h - 6),
            4,
            tot_txt[: max(10, w - 6)],
            curses.color_pair(4) | curses.A_BOLD,
        )

        if prep["comptes_manquants"]:
            safe_addstr(
                stdscr,
                h - 5,
                4,
                f"Compte(s) manquant(s) au plan {annee} : {', '.join(prep['comptes_manquants'])}",
                curses.color_pair(5) | curses.A_BOLD,
            )
        elif msg_err:
            safe_addstr(
                stdscr,
                h - 5,
                4,
                msg_err[: max(10, w - 6)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [V/ENTRÉE] Valider et sortir du bilan   [I] Conserver au bilan   [Q] Annuler clôture",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return False
        elif key in (ord("i"), ord("I")):
            return True
        elif key in (ord("v"), ord("V"), 10, curses.KEY_ENTER):
            ok, msg, _ = comptabiliser_sortie_immos_amorties(annee)
            if ok:
                stdscr.clear()
                draw_header_fn(
                    stdscr,
                    "CLO",
                    f"CLÔTURE {annee} - IMMOBILISATIONS SORTIES",
                )
                safe_addstr(
                    stdscr,
                    h // 2,
                    max(2, (w - len(msg)) // 2),
                    msg[: max(10, w - 4)],
                    curses.color_pair(2) | curses.A_BOLD,
                )
                safe_addstr(
                    stdscr,
                    h - 2,
                    2,
                    "Pressez une touche pour continuer...",
                    curses.A_DIM,
                )
                stdscr.refresh()
                stdscr.getch()
                return True
            msg_err = msg


def _ecran_checklist_inventaire(
    stdscr, draw_header_fn, annee: int, amort_deja_passes: bool = False
) -> bool:
    """Étape 1 : Questionnaire obligatoire de contrôle des écritures d'inventaire."""
    coches = [False] * len(QUESTIONS_INVENTAIRE)
    if amort_deja_passes:
        coches[0] = True
    idx_focus = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "CLO", f"CLÔTURE {annee} - ÉTAPE 1/2 : CONTRÔLE D'INVENTAIRE"
        )

        stdscr.addstr(
            4,
            4,
            "Validez chaque point de contrôle métier avec [ESPACE] avant de calculer le résultat :",
            curses.color_pair(4) | curses.A_BOLD,
        )

        y = 7
        for i, question in enumerate(QUESTIONS_INVENTAIRE):
            case = "[X]" if coches[i] else "[ ]"
            ligne = f"{case} {question}"
            if i == idx_focus:
                stdscr.addstr(
                    y, 4, f"> {ligne[: w - 10]} <", curses.color_pair(2) | curses.A_BOLD
                )
            else:
                attr = curses.color_pair(1) if coches[i] else curses.A_DIM
                stdscr.addstr(y, 4, f"  {ligne[: w - 10]}  ", attr)
            y += 2

        toutes_cochees = all(coches)
        statut = (
            "Toutes les vérifications sont validées. Appuyez sur [ENTRÉE] pour continuer."
            if toutes_cochees
            else "Cochez l'ensemble des points de contrôle pour débloquer la suite."
        )
        stdscr.addstr(
            h - 4,
            4,
            statut[: w - 6],
            (curses.color_pair(2) if toutes_cochees else curses.color_pair(4))
            | curses.A_BOLD,
        )
        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Naviguer   [ESPACE] Cocher/Décocher   [ENTRÉE] Suivant   [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return False
        elif key == curses.KEY_UP:
            idx_focus = (idx_focus - 1) % len(QUESTIONS_INVENTAIRE)
        elif key == curses.KEY_DOWN:
            idx_focus = (idx_focus + 1) % len(QUESTIONS_INVENTAIRE)
        elif key == ord(" "):
            coches[idx_focus] = not coches[idx_focus]
        elif key == 10 and toutes_cochees:
            return True


# === MORCEAU 2/2 : ASSISTANT PRINCIPAL & VALIDATION FINALE ===
def formulaire_cloture_exercice(stdscr, draw_header_fn):
    """Assistant complet de clôture définitive de l'exercice actif."""
    curses.curs_set(0)
    annee = session.obtenir_exercice_actif()

    # 1. Contrôle des prérequis bloquants
    ok_pre, erreurs = verifier_prerequis_cloture(annee)
    if not est_session_unique_active():
        ok_pre = False
        erreurs = list(erreurs) + [
            "Une autre session est actuellement ouverte (accès partagé SSH). Fermez l'autre session avant de clôturer."
        ]
    if not ok_pre:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "CLO", f"CLÔTURE DE L'EXERCICE {annee} - PRÉREQUIS")
        stdscr.addstr(
            5,
            4,
            "La clôture est bloquée pour les raisons suivantes :",
            curses.color_pair(4) | curses.A_BOLD,
        )
        y = 7
        for err in erreurs:
            if y < h - 4:
                stdscr.addstr(y, 6, f"- {err[: w - 10]}", curses.color_pair(1))
                y += 2
        stdscr.addstr(
            h - 2,
            2,
            "Corrigez ces points puis relancez l'assistant. [Q] Retour",
            curses.A_DIM,
        )
        stdscr.refresh()
        stdscr.getch()
        return

    # 2. Inventaire automatique : dotations aux amortissements (validation utilisateur)
    continuer, amort_passes = _ecran_validation_amortissements(
        stdscr, draw_header_fn, annee
    )
    if not continuer:
        return

    # 2bis. Inventaire automatique : sortie proposée des immobilisations totalement amorties
    if not _ecran_validation_sortie_immos_amorties(stdscr, draw_header_fn, annee):
        return

    # 3. Questionnaire d'inventaire
    if not _ecran_checklist_inventaire(
        stdscr, draw_header_fn, annee, amort_deja_passes=amort_passes
    ):
        return

    # 3. Simulation du résultat et validation finale
    sim = simuler_cloture_exercice(annee)
    reporter_budget = True

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "CLO", f"CLÔTURE {annee} - ÉTAPE 2/2 : RÉSULTAT & À-NOUVEAUX"
        )

        res_net = sim["resultat_net"]
        nature = "BÉNÉFICE" if res_net >= 0 else "PERTE"
        stdscr.addstr(
            4, 4, f"Total Produits (Classe 7) : {sim['total_produits']:>12.2f} EUR"
        )
        stdscr.addstr(
            5, 4, f"Total Charges  (Classe 6) : {sim['total_charges']:>12.2f} EUR"
        )
        stdscr.addstr(
            6,
            4,
            f"Résultat net ({nature})    : {abs(res_net):>12.2f} EUR -> Compte {sim['compte_resultat']}",
            curses.color_pair(2 if res_net >= 0 else 4) | curses.A_BOLD,
        )

        nb_an = len(sim["lignes_a_nouveaux"])
        nb_budg = len(sim["reliquats_budget"])
        stdscr.addstr(
            8,
            4,
            f"Comptes de bilan à reporter au 01/01/{annee + 1} : {nb_an} ligne(s)",
        )
        case_b = "[X]" if reporter_budget else "[ ]"
        stdscr.addstr(
            9,
            4,
            f"{case_b} Reporter les reliquats budgétaires sur {annee + 1} ({nb_budg} compte(s)) [Touche B]",
            curses.color_pair(3),
        )

        stdscr.addstr(
            11,
            4,
            f"ATTENTION : L'exercice {annee} sera définitivement VERROUILLÉ en lecture seule.",
            curses.A_REVERSE | curses.A_BOLD,
        )
        stdscr.addstr(
            h - 2,
            2,
            " [B] Basculer report budget   [V] VALIDER ET CLÔTURER DÉFINITIVEMENT   [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key in (ord("b"), ord("B")):
            reporter_budget = not reporter_budget
        elif key in (ord("v"), ord("V")):
            ok, msg = executer_cloture_definitive(
                annee, reporter_budget=reporter_budget
            )
            stdscr.clear()
            draw_header_fn(stdscr, "CLO", f"RÉSULTAT DE LA CLÔTURE {annee}")
            attr = curses.color_pair(2) | curses.A_BOLD if ok else curses.A_REVERSE
            stdscr.addstr(h // 2, max(2, (w - len(msg)) // 2), msg[: w - 4], attr)
            stdscr.addstr(
                h - 2, 2, "Pressez une touche pour continuer...", curses.A_DIM
            )
            stdscr.refresh()
            stdscr.getch()
            break
