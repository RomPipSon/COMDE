# ==============================================================================
# FICHIER : ui/banque_ui/import_ofx_ui.py
# RÔLE    : Écrans Curses (code BNQ) d'importation des relevés OFX, gestion des
#           lots importés et édition unitaire / écartement / création manuelle.
# ==============================================================================
import curses
from datetime import datetime
import os

from modules.banque.banques_data import (
    basculer_ecartement_ligne_releve,
    creer_ligne_releve_manuelle,
    importer_releve_ofx,
    lister_imports_releves,
    lister_lignes_import,
    modifier_ligne_releve,
    previsualiser_import_ofx,
    supprimer_import_ofx,
    supprimer_ligne_releve_manuelle,
)
from ui.banque_ui.comptes_iban_ui import (
    selectionner_compte_bancaire_actif as _selectionner_compte_bancaire_actif,
)
from ui.composants_ui import (
    afficher_message_bas as _afficher_message_bas,
    confirmer_action_popup as _demander_confirmation,
    saisir_champ_popup as _saisir_champ_popup,
)
from utils.explorateur import selectionner_fichier


def _ecran_apercu_et_validation_ofx(
    stdscr, draw_header_fn, compte_banque: dict, chemin_fichier: str
):
    """Affiche la prévisualisation de l'analyse OFX (nouvelles lignes vs doublons) avant insertion."""
    h, w = stdscr.getmaxyx()
    id_cb = compte_banque["id_compte_banque"]
    try:
        apercu = previsualiser_import_ofx(id_cb, chemin_fichier)
    except Exception as exc:
        _afficher_message_bas(stdscr, h, f"Erreur lecture OFX : {exc}", est_erreur=True)
        return

    transactions = apercu.get("transactions", [])
    scroll = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "BNQ",
            f"APERÇU IMPORT OFX : {os.path.basename(chemin_fichier)}",
        )

        win = curses.newwin(max(10, h - 7), w - 4, 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" IBAN : {compte_banque['iban']} ({compte_banque['nom_banque']}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        resume = (
            f" Période : {apercu.get('date_debut', '?')} -> {apercu.get('date_fin', '?')} | "
            f"Total fichier : {len(transactions)} | "
            f"Nouvelles : {apercu['nb_nouvelles']} | Doublons ignorés : {apercu['nb_doublons']} "
        )
        win.addstr(1, 2, resume[: max(1, w - 8)], curses.color_pair(2) | curses.A_BOLD)

        y_table = 2
        if apercu.get("alerte_compte"):
            win.addstr(
                2,
                2,
                f" ALERTE : {apercu['alerte_compte']} "[: max(1, w - 8)],
                curses.A_REVERSE | curses.A_BOLD,
            )
            y_table = 3

        largeur_lib = max(18, w - 58)
        entete = (
            f" {'STATUT':<10} | {'DATE':<10} | {'EXERC.':<6} | "
            f"{'LIBELLÉ OPÉRATION':<{largeur_lib}} | {'MONTANT':>12}"
        )
        win.addstr(
            y_table,
            2,
            entete[: max(1, w - 8)],
            curses.A_UNDERLINE | curses.color_pair(3),
        )

        max_rows = max(1, (h - 7) - (y_table + 3))
        for i, t in enumerate(transactions[scroll : scroll + max_rows]):
            statut_t = "DOUBLON" if t.get("est_doublon") else "NOUVEAU"
            lib_clean = str(t.get("libelle", "")).replace("\n", " ").strip()
            ligne = (
                f" {statut_t:<10} | {t['date_operation']:<10} | {t['annee']:<6} | "
                f"{lib_clean[:largeur_lib]:<{largeur_lib}} | {t['montant']:>+12.2f}"
            )
            attr = (
                curses.A_DIM
                if t.get("est_doublon")
                else (curses.color_pair(1) | curses.A_BOLD)
            )
            win.addstr(y_table + 1 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Défiler   [ENTRÉE] Confirmer l'importation   [Q] Annuler ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and scroll > 0:
            scroll -= 1
        elif key == curses.KEY_DOWN and scroll + max_rows < len(transactions):
            scroll += 1
        elif key == 10:
            ok, msg, _ = importer_releve_ofx(id_cb, chemin_fichier)
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            return


def afficher_import_releve_ofx(stdscr, draw_header_fn):
    """Écran du sous-menu 2 : choix du compte bancaire, historique des imports et explorateur OFX."""
    compte_banque = _selectionner_compte_bancaire_actif(
        stdscr,
        draw_header_fn,
        "IMPORTATION RELEVÉ OFX - CHOIX DU COMPTE",
        exclure_caisse=True,
    )
    if not compte_banque:
        return

    id_cb = compte_banque["id_compte_banque"]
    idx_sel = 0
    scroll = 0

    while True:
        imports = lister_imports_releves(id_cb)
        if idx_sel >= len(imports):
            idx_sel = max(0, len(imports) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "BNQ",
            f"IMPORTS OFX : {compte_banque['nom_banque']} ({compte_banque['iban']})",
        )

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" HISTORIQUE DES FICHIERS IMPORTÉS ({len(imports)}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        largeur_fic = max(18, w - 76)
        entete = (
            f" {'ID':<5} | {'DATE IMPORT':<19} | {'FICHIER OFX':<{largeur_fic}} | "
            f"{'PÉRIODE':<25} | {'LIGNES':>6}"
        )
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        if not imports:
            win.addstr(
                3,
                4,
                "Aucun relevé OFX importé pour ce compte. Appuyez sur [I] pour importer un fichier.",
                curses.A_DIM,
            )
        else:
            for i, imp in enumerate(imports[scroll : scroll + max_rows]):
                idx_reel = scroll + i
                est_sel = idx_reel == idx_sel
                id_imp = imp.get("id_import") or imp.get("id")
                d_deb = (
                    imp.get("date_debut_releve")
                    or imp.get("date_debut")
                    or ""
                ).strip()
                d_fin = (
                    imp.get("date_fin_releve")
                    or imp.get("date_fin")
                    or ""
                ).strip()
                if d_deb and d_fin:
                    periode = f"{d_deb} -> {d_fin}"
                elif d_deb:
                    periode = f"Depuis {d_deb}"
                elif d_fin:
                    periode = f"Jusqu'au {d_fin}"
                else:
                    periode = "Non renseignée"

                ligne = (
                    f" #{id_imp:<4} | {str(imp['date_import'])[:19]:<19} | "
                    f"{str(imp['nom_fichier'])[:largeur_fic]:<{largeur_fic}} | "
                    f"{periode[:25]:<25} | {imp['nb_lignes_importees']:>6}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else curses.color_pair(1)
                )
                win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [ENTRÉE] Voir/Gérer lignes   [I] Importer fichier OFX   [S] Supprimer import   [Q] Retour ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(imports) - 1:
            idx_sel += 1
        elif key in (10, ord("v"), ord("V")) and imports:
            imp_sel = imports[idx_sel]
            _ecran_gestion_lignes_import(stdscr, draw_header_fn, compte_banque, imp_sel)
        elif key in (ord("i"), ord("I")):
            chemin = selectionner_fichier(
                stdscr,
                extensions_autorisees=[".ofx", ".OFX", ".sgml", ".SGML"],
                titre="Sélectionner un relevé bancaire OFX",
            )
            if chemin:
                _ecran_apercu_et_validation_ofx(
                    stdscr, draw_header_fn, compte_banque, chemin
                )
        elif key in (ord("s"), ord("S")) and imports:
            imp_sel = imports[idx_sel]
            id_imp = imp_sel.get("id_import") or imp_sel.get("id")
            if _demander_confirmation(
                stdscr,
                f"Supprimer l'import #{id_imp} ({imp_sel['nom_fichier']}) ?",
            ):
                ok, msg = supprimer_import_ofx(id_imp)
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


def _ecran_gestion_lignes_import(
    stdscr, draw_header_fn, compte_banque: dict, import_info: dict
):
    """Écran interactif de gestion des lignes d'un relevé : modification, écartement et création manuelle."""
    id_imp = import_info.get("id_import") or import_info.get("id")
    nom_fic = import_info.get("nom_fichier", "Relevé")
    idx_ligne = 0
    scroll_ligne = 0

    while True:
        lignes = lister_lignes_import(id_imp)
        if idx_ligne >= len(lignes):
            idx_ligne = max(0, len(lignes) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "BNQ",
            f"LIGNES DU RELEVÉ #{id_imp} ({nom_fic}) - {compte_banque['nom_banque']}",
        )

        nb_actives = sum(1 for l in lignes if l.get("est_ecarte") == 0)
        nb_ecartees = sum(1 for l in lignes if l.get("est_ecarte") == 1)
        total_net = sum(l["montant"] for l in lignes if l.get("est_ecarte") == 0)

        info_txt = (
            f" [Total lignes : {len(lignes)} | Actives : {nb_actives} | "
            f"Écartées : {nb_ecartees} | Solde cumulé actif : {total_net:+,.2f} €] "
        )
        stdscr.addstr(
            3,
            max(2, (w - len(info_txt)) // 2),
            info_txt[: w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        win_h = max(8, h - 8)
        win = curses.newwin(win_h, w - 4, 5, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" OPÉRATIONS DU RELEVÉ ({len(lignes)}) ",
            curses.color_pair(3) | curses.A_BOLD,
        )

        largeur_lib = max(18, w - 68)
        entete = (
            f" {'ID':<4} | {'DATE':<10} | {'SENS':<7} | {'MONTANT':>12} | "
            f"{'STATUT':<9} | {'TYPE':<7} | {'LIBELLÉ':<{largeur_lib}}"
        )
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, win_h - 3)
        if idx_ligne < scroll_ligne:
            scroll_ligne = idx_ligne
        elif idx_ligne >= scroll_ligne + max_rows:
            scroll_ligne = idx_ligne - max_rows + 1

        if not lignes:
            win.addstr(
                3,
                4,
                "Aucune transaction dans ce relevé. Appuyez sur [C] pour créer une ligne manuelle.",
                curses.A_DIM,
            )
        else:
            for i, l in enumerate(lignes[scroll_ligne : scroll_ligne + max_rows]):
                idx_reel = scroll_ligne + i
                est_sel = idx_reel == idx_ligne

                if l.get("est_ecarte") == 1:
                    statut_txt = "ÉCARTÉ"
                elif l.get("est_rapproche") == 1:
                    statut_txt = "POINTEE"
                else:
                    statut_txt = "ACTIF"

                sens_txt = "CRÉDIT" if l["montant"] > 0 else "DÉBIT"
                type_txt = str(l.get("type_op", "OFX"))[:7]

                ligne_str = (
                    f" #{l['id_releve_ligne']:<3} | {l['date_operation']:<10} | {sens_txt:<7} | "
                    f"{l['montant']:>+12.2f} | {statut_txt:<9} | {type_txt:<7} | "
                    f"{l['libelle'][:largeur_lib]:<{largeur_lib}}"
                )

                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif l.get("est_ecarte") == 1:
                    attr = curses.A_DIM
                else:
                    attr = curses.color_pair(1)

                win.addstr(2 + i, 2, ligne_str[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [C] Créer ligne   [M] Modifier   [X] Écarter/Rétablir   [S] Supprimer manuelle   [Q/ÉCHAP] Retour ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == curses.KEY_UP and idx_ligne > 0:
            idx_ligne -= 1
        elif key == curses.KEY_DOWN and idx_ligne < len(lignes) - 1:
            idx_ligne += 1
        elif key in (ord("x"), ord("X")) and lignes:
            ligne_sel = lignes[idx_ligne]
            ok, msg = basculer_ecartement_ligne_releve(ligne_sel["id_releve_ligne"])
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif key in (ord("c"), ord("C")):
            date_defaut = datetime.now().strftime("%d/%m/%Y")
            win_c = curses.newwin(12, 68, max(2, h // 2 - 6), max(2, (w - 68) // 2))
            win_c.box()
            win_c.addstr(
                1,
                2,
                "CRÉER UNE LIGNE DE RELEVÉ MANUELLE",
                curses.color_pair(4) | curses.A_BOLD,
            )
            win_c.addstr(2, 2, "Date de l'opération (JJ/MM/AAAA) :")
            date_op = _saisir_champ_popup(win_c, 3, 2, 12, date_defaut)

            win_c.addstr(4, 2, "Sens : [1] Entrée d'argent (+) / [2] Sortie d'argent (-) :")
            sens_choix = _saisir_champ_popup(win_c, 5, 2, 4, "1")

            win_c.addstr(6, 2, "Montant en euros (ex: 1500.00) :")
            montant_str = _saisir_champ_popup(win_c, 7, 2, 16, "0.00")

            win_c.addstr(8, 2, "Libellé de l'opération (ex: À-nouveau d'ouverture) :")
            libelle = _saisir_champ_popup(win_c, 9, 2, 62, "À-nouveau bancaire")

            try:
                montant_abs = abs(float(montant_str.replace(",", ".").replace(" ", "")))
                signe = 1.0 if sens_choix.strip() == "1" else -1.0
                montant_final = round(signe * montant_abs, 2)
            except ValueError:
                _afficher_message_bas(
                    stdscr, h, "Montant numérique invalide.", est_erreur=True
                )
                continue

            type_op = "A_NOUVEAU" if "nouveau" in libelle.lower() else "MANUEL"
            ok, msg, _ = creer_ligne_releve_manuelle(
                id_import=id_imp,
                date_operation=date_op,
                montant=montant_final,
                libelle=libelle,
                type_op=type_op,
            )
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif key in (ord("m"), ord("M")) and lignes:
            ligne_sel = lignes[idx_ligne]
            win_m = curses.newwin(10, 68, max(2, h // 2 - 5), max(2, (w - 68) // 2))
            win_m.box()
            win_m.addstr(
                1,
                2,
                f"MODIFIER LA LIGNE #{ligne_sel['id_releve_ligne']}",
                curses.color_pair(4) | curses.A_BOLD,
            )
            win_m.addstr(2, 2, "Date opération (JJ/MM/AAAA) :")
            date_op = _saisir_champ_popup(win_m, 3, 2, 12, ligne_sel["date_operation"])

            win_m.addstr(4, 2, "Montant signé (+/-) en euros :")
            montant_str = _saisir_champ_popup(
                win_m, 5, 2, 16, f"{ligne_sel['montant']:+.2f}"
            )

            win_m.addstr(6, 2, "Libellé de l'opération :")
            libelle = _saisir_champ_popup(win_m, 7, 2, 62, ligne_sel["libelle"])

            try:
                montant_final = round(
                    float(montant_str.replace(",", ".").replace(" ", "")), 2
                )
            except ValueError:
                _afficher_message_bas(
                    stdscr, h, "Montant numérique invalide.", est_erreur=True
                )
                continue

            synchro = False
            if ligne_sel.get("est_rapproche") == 1:
                synchro = _demander_confirmation(
                    stdscr,
                    "Cette ligne est rapprochée. Synchroniser l'écriture comptable liée ?",
                )

            ok, msg = modifier_ligne_releve(
                id_releve_ligne=ligne_sel["id_releve_ligne"],
                date_operation=date_op,
                montant=montant_final,
                libelle=libelle,
                synchroniser_ecriture_liee=synchro,
            )
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif key in (ord("s"), ord("S")) and lignes:
            ligne_sel = lignes[idx_ligne]
            if ligne_sel.get("est_manuel") != 1:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Ligne officielle importée. Utilisez [X] pour l'écarter au lieu de la supprimer.",
                    est_erreur=True,
                )
                continue
            if _demander_confirmation(
                stdscr,
                f"Supprimer définitivement la ligne #{ligne_sel['id_releve_ligne']} ?",
            ):
                ok, msg = supprimer_ligne_releve_manuelle(ligne_sel["id_releve_ligne"])
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
