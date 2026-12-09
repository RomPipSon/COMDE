# ==============================================================================
# FICHIER : ui/banque_ui/comptes_iban_ui.py
# RÔLE    : Écrans Curses (code BNQ) de gestion des comptes bancaires (IBAN),
#           liaisons multi-comptes comptables et sélecteur de compte actif.
# ==============================================================================
import curses

import core.session as session
from modules.banque.banques_data import (
    creer_ou_maj_compte_bancaire,
    definir_compte_principal,
    lister_comptes_bancaires,
    lister_comptes_comptables_imputables,
    obtenir_compte_bancaire,
    supprimer_compte_bancaire,
)
from ui.composants_ui import (
    afficher_message_bas as _afficher_message_bas,
    confirmer_action_popup as _demander_confirmation,
    saisir_champ_popup as _saisir_champ_popup,
)


def _selectionner_comptes_plan_multi(
    stdscr, draw_header_fn, comptes_deja_lies: list[str]
) -> list[str] | None:
    """Sélecteur multi-choix dans le plan comptable (sans restriction de classe)."""
    ex_actif = session.obtenir_exercice_actif()
    comptes = lister_comptes_comptables_imputables(annee=ex_actif)
    if not comptes:
        h, _ = stdscr.getmaxyx()
        _afficher_message_bas(
            stdscr,
            h,
            f"Aucun compte imputable (5 chiffres) trouvé dans le plan {ex_actif}.",
            est_erreur=True,
        )
        return None

    coches = set(comptes_deja_lies)
    idx_sel = 0
    scroll = 0
    filtre_512 = False

    while True:
        liste_aff = (
            [c for c in comptes if str(c["id_compte"]).startswith("5")]
            if filtre_512
            else comptes
        )
        if idx_sel >= len(liste_aff):
            idx_sel = max(0, len(liste_aff) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "BNQ",
            f"RATTACHEMENT COMPTES COMPTABLES (PLAN {ex_actif}) - {len(coches)} SÉLECTIONNÉ(S)",
        )

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        mode_txt = "CLASSE 5 UNIQUEMENT" if filtre_512 else "TOUT LE PLAN COMPTABLE"
        win.addstr(
            0,
            2,
            f" {mode_txt} ({len(liste_aff)} comptes) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        largeur_lib = max(20, w - 26)
        entete = f" {'SEL':<4} | {'COMPTE':<7} | {'LIBELLÉ DU COMPTE':<{largeur_lib}}"
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        for i, c in enumerate(liste_aff[scroll : scroll + max_rows]):
            idx_reel = scroll + i
            est_sel = idx_reel == idx_sel
            est_coche = c["id_compte"] in coches
            coche_txt = "[X]" if est_coche else "[ ]"
            lib_clean = str(c["libelle"]).replace("\n", " ").strip()
            ligne = f" {coche_txt:<4} | {c['id_compte']:<7} | {lib_clean[:largeur_lib]:<{largeur_lib}}"

            if est_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif est_coche:
                attr = curses.color_pair(4) | curses.A_BOLD
            else:
                attr = curses.color_pair(1)
            win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [ESPACE] Cocher/Décocher   [F] Filtrer Classe 5 / Tous   [ENTRÉE] Valider   [Q] Annuler ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(liste_aff) - 1:
            idx_sel += 1
        elif key in (ord("f"), ord("F")):
            filtre_512 = not filtre_512
            idx_sel, scroll = 0, 0
        elif key == ord(" ") and liste_aff:
            cid = liste_aff[idx_sel]["id_compte"]
            if cid in coches:
                coches.remove(cid)
            else:
                coches.add(cid)
        elif key == 10:
            return sorted(list(coches))


def selectionner_compte_bancaire_actif(
    stdscr, draw_header_fn, titre_ecran: str, exclure_caisse: bool = False
) -> dict | None:
    """Sélecteur d'un compte bancaire ou caisse actif avant import, rapprochement ou contrôle."""
    comptes = lister_comptes_bancaires(uniquement_actifs=True)
    if exclure_caisse:
        comptes = [
            c for c in comptes if str(c.get("type_compte") or "BANQUE").upper() != "CAISSE"
        ]
    if not comptes:
        h, _ = stdscr.getmaxyx()
        _afficher_message_bas(
            stdscr,
            h,
            "Aucun compte bancaire actif. Créez-en un dans 'Gestion des comptes bancaires (IBAN)'.",
            est_erreur=True,
        )
        return None

    if len(comptes) == 1:
        return next(iter(comptes))

    idx_sel = 0
    scroll = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "BNQ", titre_ecran)

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" SÉLECTIONNER UN COMPTE BANCAIRE ({len(comptes)}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        largeur_lib = max(16, w - 68)
        entete = (
            f" {'BANQUE':<18} | {'LIBELLÉ':<{largeur_lib}} | "
            f"{'IBAN':<29} | {'COMPTES COMPTA':<16}"
        )
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        for i, cb in enumerate(comptes[scroll : scroll + max_rows]):
            idx_reel = scroll + i
            est_sel = idx_reel == idx_sel
            cpts_str = ",".join(cb.get("comptes_lies", []))
            est_caisse = str(cb.get("type_compte") or "BANQUE").upper() == "CAISSE"
            ref_aff = "CAISSE (Liquide)" if est_caisse else cb["iban"]
            ligne = (
                f" {cb['nom_banque'][:18]:<18} | {cb['libelle'][:largeur_lib]:<{largeur_lib}} | "
                f"{ref_aff:<29} | {cpts_str[:16]:<16}"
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
            " [↑/↓] Naviguer   [ENTRÉE] Choisir ce compte   [Q] Retour ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(comptes) - 1:
            idx_sel += 1
        elif key == 10:
            return comptes[idx_sel]


def _formulaire_compte_bancaire(
    stdscr, draw_header_fn, id_compte_banque: int | None = None
):
    """Formulaire Curses de création ou modification d'un compte bancaire (IBAN) ou d'une caisse."""
    fiche = (
        obtenir_compte_bancaire(id_compte_banque)
        if id_compte_banque is not None
        else None
    )

    type_compte = str(fiche.get("type_compte") or "BANQUE").upper() if fiche else "BANQUE"
    nom_banque = fiche["nom_banque"] if fiche else ""
    libelle = fiche["libelle"] if fiche else ""
    iban = fiche["iban"] if fiche else ""
    bic = fiche["bic"] if fiche else ""
    comptes_lies = list(fiche["comptes_lies"]) if fiche else []
    actif = fiche["actif"] if fiche else 1

    champ_actif = 0
    nb_champs = 8

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        est_caisse = type_compte == "CAISSE"
        titre = (
            f"MODIFICATION {'CAISSE' if est_caisse else 'COMPTE BANCAIRE'} #{id_compte_banque}"
            if fiche
            else ("NOUVELLE CAISSE (LIQUIDE)" if est_caisse else "NOUVEAU COMPTE BANCAIRE (IBAN)")
        )
        draw_header_fn(stdscr, "BNQ", titre)

        win = curses.newwin(17, min(84, w - 4), 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            " PARAMÉTRAGE COMPTE BANCAIRE / CAISSE & LIAISONS COMPTABLES ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        cpts_aff = (
            ", ".join(comptes_lies) if comptes_lies else "(Aucun - appuyez sur ENTRÉE)"
        )
        lignes_form = [
            (
                "Type de compte (Espace)",
                "CAISSE (Liquide)" if est_caisse else "BANQUE (IBAN)",
            ),
            (
                "Nom banque / caisse",
                nom_banque or ("Caisse" if est_caisse else ""),
            ),
            ("Intitulé du compte", libelle),
            (
                "IBAN (27 car. FR)",
                "(Non requis — Caisse liquide)" if est_caisse else iban,
            ),
            (
                "BIC / SWIFT (optionnel)",
                "(Non requis — Caisse liquide)" if est_caisse else bic,
            ),
            ("Comptes compta rattachés", cpts_aff),
            ("Statut du compte (Espace)", "ACTIF" if actif == 1 else "INACTIF"),
            (
                "ACTION",
                "[ ENREGISTRER LA CAISSE ]"
                if est_caisse
                else "[ ENREGISTRER LE COMPTE BANCAIRE ]",
            ),
        ]

        for idx, (lbl, val) in enumerate(lignes_form):
            y_row = 2 + idx + (1 if idx == 7 else 0)
            est_sel = idx == champ_actif
            desactive = est_caisse and idx in (3, 4)
            if est_sel:
                attr_val = curses.color_pair(2) | curses.A_BOLD
            elif desactive:
                attr_val = curses.A_DIM
            else:
                attr_val = curses.color_pair(1)
            prefixe = "> " if est_sel else "  "
            win.addstr(y_row, 3, f"{prefixe}{lbl:<27} : ")
            win.addstr(y_row, 34, f"{str(val)[:44]:<44}", attr_val)

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Champ   [ENTRÉE] Éditer / Choisir comptes   [ESPACE] Type / Statut   [Q] Annuler ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP:
            champ_actif = (champ_actif - 1) % nb_champs
            if est_caisse and champ_actif in (3, 4):
                champ_actif = 2
        elif key in (curses.KEY_DOWN, 9):
            champ_actif = (champ_actif + 1) % nb_champs
            if est_caisse and champ_actif in (3, 4):
                champ_actif = 5
        elif key == ord(" ") and champ_actif == 0:
            type_compte = "CAISSE" if type_compte == "BANQUE" else "BANQUE"
            if type_compte == "CAISSE" and not nom_banque:
                nom_banque = "Caisse"
        elif key == ord(" ") and champ_actif == 6:
            actif = 0 if actif == 1 else 1
        elif key == 10:
            if champ_actif == 0:
                type_compte = "CAISSE" if type_compte == "BANQUE" else "BANQUE"
                if type_compte == "CAISSE" and not nom_banque:
                    nom_banque = "Caisse"
            elif champ_actif == 1:
                nom_banque = _saisir_champ_popup(win, 3, 34, 35, nom_banque)
            elif champ_actif == 2:
                libelle = _saisir_champ_popup(win, 4, 34, 40, libelle)
            elif champ_actif == 3 and not est_caisse:
                iban = _saisir_champ_popup(win, 5, 34, 34, iban).upper()
            elif champ_actif == 4 and not est_caisse:
                bic = _saisir_champ_popup(win, 6, 34, 15, bic).upper()
            elif champ_actif == 5:
                nouveaux_cpts = _selectionner_comptes_plan_multi(
                    stdscr, draw_header_fn, comptes_lies
                )
                if nouveaux_cpts is not None:
                    comptes_lies = nouveaux_cpts
            elif champ_actif == 6:
                actif = 0 if actif == 1 else 1
            elif champ_actif == 7:
                ok, msg, _ = creer_ou_maj_compte_bancaire(
                    nom_banque=nom_banque,
                    libelle=libelle,
                    iban="" if est_caisse else iban,
                    bic="" if est_caisse else bic,
                    comptes_lies=comptes_lies,
                    actif=actif,
                    id_compte_banque=id_compte_banque,
                    type_compte=type_compte,
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    return


def afficher_gestion_comptes_bancaires(stdscr, draw_header_fn):
    """Écran principal du sous-menu 1 : liste, création, édition et suppression des IBAN."""
    idx_sel = 0
    scroll = 0

    while True:
        comptes = lister_comptes_bancaires(uniquement_actifs=False)
        if idx_sel >= len(comptes):
            idx_sel = max(0, len(comptes) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "BNQ", "GESTION DES COMPTES BANCAIRES (IBAN & LIAISONS)")

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" {len(comptes)} COMPTE(S) BANCAIRE(S) PARAMÉTRÉ(S) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        largeur_lib = max(14, w - 82)
        entete = (
            f" {'P':<1} | {'BANQUE':<16} | {'INTITULÉ':<{largeur_lib}} | "
            f"{'IBAN':<29} | {'COMPTES LIÉS':<16} | {'STATUT':<7}"
        )
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        if not comptes:
            win.addstr(
                3,
                4,
                "Aucun compte enregistré. Appuyez sur [C] pour ajouter un IBAN ou une Caisse.",
                curses.A_DIM,
            )
        else:
            for i, cb in enumerate(comptes[scroll : scroll + max_rows]):
                idx_reel = scroll + i
                est_sel = idx_reel == idx_sel
                cpts_str = ",".join(cb.get("comptes_lies", []))
                statut_str = "ACTIF" if cb["actif"] == 1 else "INACTIF"
                princ_str = "★" if int(cb.get("est_principal") or 0) == 1 else " "
                est_caisse = str(cb.get("type_compte") or "BANQUE").upper() == "CAISSE"
                ref_aff = "CAISSE (Liquide)" if est_caisse else cb["iban"]
                ligne = (
                    f" {princ_str:<1} | {cb['nom_banque'][:16]:<16} | "
                    f"{cb['libelle'][:largeur_lib]:<{largeur_lib}} | "
                    f"{ref_aff:<29} | {cpts_str[:16]:<16} | {statut_str:<7}"
                )
                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif cb["actif"] == 0:
                    attr = curses.A_DIM
                elif int(cb.get("est_principal") or 0) == 1:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [C] Créer IBAN / Caisse   [ENTRÉE / M] Modifier   [P] Principal ★   [S] Supprimer   [Q] Retour ",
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
        elif key == curses.KEY_DOWN and idx_sel < len(comptes) - 1:
            idx_sel += 1
        elif key in (ord("c"), ord("C")):
            _formulaire_compte_bancaire(stdscr, draw_header_fn, id_compte_banque=None)
        elif key in (10, ord("m"), ord("M")) and comptes:
            _formulaire_compte_bancaire(
                stdscr,
                draw_header_fn,
                id_compte_banque=comptes[idx_sel]["id_compte_banque"],
            )
        elif key in (ord("p"), ord("P")) and comptes:
            cb_sel = comptes[idx_sel]
            ok, msg = definir_compte_principal(cb_sel["id_compte_banque"])
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
        elif key in (ord("s"), ord("S")) and comptes:
            cb_sel = comptes[idx_sel]
            if _demander_confirmation(
                stdscr, f"Supprimer le compte bancaire '{cb_sel['libelle']}' ?"
            ):
                ok, msg = supprimer_compte_bancaire(cb_sel["id_compte_banque"])
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
