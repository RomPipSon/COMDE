# === DÉBUT MORCEAU 1/4 : IMPORTS, HELPERS & SÉLECTEUR COMPTE CLASSE 4 ===
import curses

import core.session as session
from core.bdd import exercice_est_cloture
from modules.tiers.tiers_data import (
    appliquer_lots_simules,
    creer_ou_maj_tiers,
    definir_echeance_mouvement,
    delettrer_code,
    lettrer_mouvements_manuellement,
    lister_comptes_classe_4_disponibles,
    lister_echeancier_global,
    lister_mouvements_tiers,
    lister_tiers_avec_soldes,
    obtenir_details_tiers,
    simuler_lettrage_masse,
    synchroniser_tiers_depuis_plan,
)


from ui.composants_ui import (
    afficher_message_bas as _afficher_message_bas,
    saisir_cellule_grille as _saisir_cellule_grille,
    saisir_champ_popup as _saisir_champ_popup,
    saisir_date_intelligente,
)


def selectionner_compte_tiers_plan(stdscr, draw_header_fn) -> dict | None:
    """Affiche la liste des comptes imputables de classe 4 existants dans le plan comptable."""
    ex_actif = session.obtenir_exercice_actif()
    comptes = lister_comptes_classe_4_disponibles(annee=ex_actif)
    if not comptes:
        h, _ = stdscr.getmaxyx()
        _afficher_message_bas(
            stdscr,
            h,
            f"Aucun compte imputable (5 chiffres) de classe 4 trouvé dans le plan {ex_actif}.",
            est_erreur=True,
        )
        return None

    idx_sel = 0
    scroll = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "TRS", f"SÉLECTION D'UN COMPTE DE CLASSE 4 (PLAN {ex_actif})"
        )

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" {len(comptes)} COMPTE(S) IMPUTABLE(S) DE CLASSE 4 ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        largeur_lib = max(20, w - 48)
        entete = f" {'COMPTE':<7} | {'LIBELLÉ DANS LE PLAN':<{largeur_lib}} | {'STATUT TIERS':<22}"
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        for i, c in enumerate(comptes[scroll : scroll + max_rows]):
            idx_reel = scroll + i
            est_sel = idx_reel == idx_sel
            statut = (
                f"Déjà lié ({c['nom_tiers'][:11]})" if c["deja_tiers"] else "Disponible"
            )
            lib_clean = str(c["libelle"]).replace("\n", " ").strip()
            ligne = f" {c['id_compte']:<7} | {lib_clean[:largeur_lib]:<{largeur_lib}} | {statut:<22}"

            if est_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif c["deja_tiers"]:
                attr = curses.A_DIM
            else:
                attr = curses.color_pair(1)

            win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Naviguer   [ENTRÉE] Choisir ce compte   [Q] Annuler ",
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


# === FIN MORCEAU 1/4 : IMPORTS, HELPERS & SÉLECTEUR COMPTE CLASSE 4 ===


# === DÉBUT MORCEAU 2/4 : FORMULAIRE FICHE TIERS ===
def formulaire_fiche_tiers(stdscr, draw_header_fn, id_tiers_edit: str | None = None):
    """Formulaire Curses de rattachement ou mise à jour d'un tiers sur un compte existant du plan."""
    ex_actif = session.obtenir_exercice_actif()
    fiche = obtenir_details_tiers(id_tiers_edit) if id_tiers_edit else None

    if not fiche:
        choix_cpt = selectionner_compte_tiers_plan(stdscr, draw_header_fn)
        if not choix_cpt:
            return
        code = choix_cpt["id_compte"]
        nom = choix_cpt["libelle"]
        types_dispo = ["CLIENT", "FOURNISSEUR", "AUTRE"]
        idx_type = 1 if code.startswith("40") else (0 if code.startswith("41") else 2)
    else:
        code = fiche["id_tiers"]
        nom = fiche["nom"]
        types_dispo = ["CLIENT", "FOURNISSEUR", "AUTRE"]
        idx_type = types_dispo.index(fiche["type_tiers"])

    tel = fiche["telephone"] if fiche else ""
    email = fiche["email"] if fiche else ""
    delai = str(fiche["delai_paiement_jours"]) if fiche else "30"
    actif = fiche["actif"] if fiche else 1

    champ_actif = 1
    nb_champs = 8

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        titre = (
            f"MODIFICATION TIERS {code}"
            if fiche
            else f"NOUVEAU TIERS SUR COMPTE {code}"
        )
        draw_header_fn(stdscr, "TRS", titre)

        win = curses.newwin(16, min(76, w - 4), 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" FICHE IDENTITÉ TIERS (EXERCICE {ex_actif}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        lignes_form = [
            ("Compte du Plan Comptable", f"{code} (verrouillé)"),
            ("Type de partenaire (Espace)", types_dispo[idx_type]),
            ("Nom / Raison sociale", nom),
            ("Téléphone", tel),
            ("Email", email),
            ("Délai paiement défaut (jours)", delai),
            (
                "Statut fiche (Espace)",
                "ACTIF" if actif == 1 else "EN SOMMEIL (INACTIF)",
            ),
            ("ACTION", "[ ENREGISTRER LA FICHE ]"),
        ]

        for idx, (lbl, val) in enumerate(lignes_form):
            y_row = 2 + idx + (1 if idx == 7 else 0)
            est_sel = idx == champ_actif
            attr_val = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else (curses.A_DIM if idx == 0 else curses.color_pair(1))
            )
            prefixe = "> " if est_sel else "  "
            win.addstr(y_row, 3, f"{prefixe}{lbl:<31} : ")
            win.addstr(y_row, 38, f"{val[:32]:<32}", attr_val)

        stdscr.addstr(
            h - 2,
            2,
            " [↑/↓] Champ   [ENTRÉE] Éditer/Valider   [ESPACE] Basculer choix   [Q] Annuler ",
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
            if champ_actif == 0:
                champ_actif = nb_champs - 1
        elif key in (curses.KEY_DOWN, 9):
            champ_actif = (champ_actif + 1) % nb_champs
            if champ_actif == 0:
                champ_actif = 1
        elif key == ord(" "):
            if champ_actif == 1:
                idx_type = (idx_type + 1) % len(types_dispo)
            elif champ_actif == 6:
                actif = 0 if actif == 1 else 1
        elif key == 10:
            if champ_actif == 1:
                idx_type = (idx_type + 1) % len(types_dispo)
            elif champ_actif == 2:
                nom = _saisir_champ_popup(win, 4, 38, 32, nom)
            elif champ_actif == 3:
                tel = _saisir_champ_popup(win, 5, 38, 20, tel)
            elif champ_actif == 4:
                email = _saisir_champ_popup(win, 6, 38, 32, email)
            elif champ_actif == 5:
                delai = _saisir_champ_popup(win, 7, 38, 5, delai)
            elif champ_actif == 6:
                actif = 0 if actif == 1 else 1
            elif champ_actif == 7:
                if not delai.isdigit():
                    _afficher_message_bas(
                        stdscr,
                        h,
                        "Le délai doit être un nombre entier.",
                        est_erreur=True,
                    )
                    continue
                ok, msg = creer_ou_maj_tiers(
                    id_tiers=code,
                    type_tiers=types_dispo[idx_type],
                    nom=nom,
                    telephone=tel,
                    email=email,
                    delai_paiement_jours=int(delai),
                    actif=actif,
                    annee=ex_actif,
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    return


# === FIN MORCEAU 2/4 : FORMULAIRE FICHE TIERS ===


# ==============================================================================
# MORCEAU 3/4 : VUE DÉTAILLÉE & LETTRAGE D'UN TIERS (PARTIE 1/2)
# ==============================================================================
def _fenetre_apercu_auto_lettrage(
    stdscr, id_tiers: str, lots: list[dict]
) -> list[dict] | None:
    """Affiche une fenêtre Curses interactive des lots proposés et retourne ceux validés."""
    lots_coches = set(range(len(lots)))
    idx_lot = 0
    scroll = 0

    while True:
        h, w = stdscr.getmaxyx()
        win_h = max(12, h - 6)
        win_w = max(60, w - 8)
        win = curses.newwin(win_h, win_w, 3, 4)
        win.box()

        nb_sel = len(lots_coches)
        total_eur = sum(lots[i]["montant"] for i in lots_coches)
        win.addstr(
            0,
            2,
            f" APERÇU AUTO-LETTRAGE ({id_tiers}) | {nb_sel}/{len(lots)} lot(s) retenu(s) : {total_eur:.2f} EUR ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        lignes_visuelles = []
        for idx, lot in enumerate(lots):
            coche = "[X]" if idx in lots_coches else "[ ]"
            lignes_visuelles.append(
                (
                    idx,
                    True,
                    f" {coche} LOT #{idx + 1:<2} ({lot['type']:<11}) | Montant soldé : {lot['montant']:>10.2f} EUR",
                )
            )
            for m in lot["lignes"]:
                sens = (
                    f"D:{m['debit']:.2f}" if m["debit"] > 0 else f"C:{m['credit']:.2f}"
                )
                lib = str(m["libelle_op"]).replace("\n", " ").strip()
                lignes_visuelles.append(
                    (
                        idx,
                        False,
                        f"      └─ P.{m['num_piece']:<5} | {m['date_op']} | {sens:<12} | {lib}",
                    )
                )

        pos_lot_actif = next(
            (
                i
                for i, (l_idx, est_tete, _) in enumerate(lignes_visuelles)
                if l_idx == idx_lot and est_tete
            ),
            0,
        )
        max_rows = max(1, win_h - 4)
        if pos_lot_actif < scroll:
            scroll = pos_lot_actif
        elif pos_lot_actif >= scroll + max_rows:
            scroll = max(0, pos_lot_actif - max_rows + 3)

        for i, (l_idx, est_tete, texte) in enumerate(
            lignes_visuelles[scroll : scroll + max_rows]
        ):
            if l_idx == idx_lot and est_tete:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif est_tete:
                attr = (
                    curses.color_pair(4) | curses.A_BOLD
                    if l_idx in lots_coches
                    else curses.A_DIM
                )
            else:
                attr = curses.color_pair(1) if l_idx in lots_coches else curses.A_DIM
            win.addstr(1 + i, 2, texte[: max(1, win_w - 4)], attr)

        aide = " [↑/↓] Lot   [ESPACE] Cocher/Décocher   [T] Tout/Rien   [ENTRÉE] Valider   [Q] Annuler "
        win.addstr(win_h - 2, 2, aide[: max(1, win_w - 4)], curses.A_REVERSE)
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP and idx_lot > 0:
            idx_lot -= 1
        elif key == curses.KEY_DOWN and idx_lot < len(lots) - 1:
            idx_lot += 1
        elif key == ord(" "):
            if idx_lot in lots_coches:
                lots_coches.remove(idx_lot)
            else:
                lots_coches.add(idx_lot)
        elif key in (ord("t"), ord("T")):
            if len(lots_coches) == len(lots):
                lots_coches.clear()
            else:
                lots_coches = set(range(len(lots)))
        elif key == 10:
            return [lots[i] for i in sorted(lots_coches)]


# ==============================================================================
# MORCEAU 3/4 : VUE DÉTAILLÉE & LETTRAGE D'UN TIERS (PARTIE 2/2)
# ==============================================================================
def ecran_detail_et_lettrage_tiers(stdscr, draw_header_fn, id_tiers: str) -> None:
    """Affiche le relevé de compte d'un tiers et gère le lettrage manuel / automatique."""
    idx_courant = 0
    scroll_offset = 0
    uniquement_non_lettres = False
    selection_lettrage: set[int] = set()

    while True:
        ex_actif = session.obtenir_exercice_actif()
        details = obtenir_details_tiers(id_tiers)
        if not details:
            return

        mouvements = lister_mouvements_tiers(
            id_tiers, annee=ex_actif, uniquement_non_lettres=uniquement_non_lettres
        )
        stdscr.erase()
        h, w = stdscr.getmaxyx()

        # En-tête harmonisé avec le reste de l'application
        draw_header_fn(
            stdscr, "TRS", f"RELEVÉ & LETTRAGE : {id_tiers} - {details['nom']}"
        )

        # Barre d'état de la sélection courante (contrôle d'imputabilité)
        tot_deb_sel = sum(
            m["reste_a_lettrer"]
            for m in mouvements
            if m["id_mouvement"] in selection_lettrage and m["debit"] > 0
        )
        tot_cred_sel = sum(
            m["reste_a_lettrer"]
            for m in mouvements
            if m["id_mouvement"] in selection_lettrage and m["credit"] > 0
        )
        ecart_sel = round(tot_deb_sel - tot_cred_sel, 2)
        filtre_txt = (
            "NON LETTRÉS UNIQUEMENT" if uniquement_non_lettres else "TOUTES ÉCRITURES"
        )

        barre_info = (
            f" {filtre_txt} | Sél ({len(selection_lettrage)}) : "
            f"Imputable = {min(tot_deb_sel, tot_cred_sel):.2f} | Écart = {ecart_sel:+.2f} EUR "
        )
        coul_barre = (
            curses.color_pair(2)
            if (selection_lettrage and min(tot_deb_sel, tot_cred_sel) > 0)
            else curses.color_pair(1)
        )
        stdscr.addstr(4, 2, barre_info[: max(1, w - 4)], coul_barre | curses.A_BOLD)

        # En-têtes colonnes
        col_lib_w = max(20, w - 85)
        entete_cols = (
            f" {'SEL':<4} | {'PIÈCE':<6} | {'DATE':<10} | {'LIBELLÉ':<{col_lib_w}} | "
            f"{'ÉCHÉANCE':<10} | {'LET':<4} | {'DÉBIT':>10} | {'CRÉDIT':>10} | {'RESTE':>10}"
        )
        stdscr.addstr(
            5,
            2,
            entete_cols[: max(1, w - 4)],
            curses.color_pair(4) | curses.A_UNDERLINE,
        )

        max_lignes = max(1, h - 9)
        if idx_courant >= len(mouvements):
            idx_courant = max(0, len(mouvements) - 1)
        if idx_courant < scroll_offset:
            scroll_offset = idx_courant
        elif idx_courant >= scroll_offset + max_lignes:
            scroll_offset = idx_courant - max_lignes + 1

        if not mouvements:
            stdscr.addstr(
                7, 4, "Aucun mouvement à afficher avec ce filtre.", curses.A_DIM
            )
        else:
            for i in range(
                scroll_offset, min(len(mouvements), scroll_offset + max_lignes)
            ):
                m = mouvements[i]
                y = 6 + (i - scroll_offset)
                coche = "[X]" if m["id_mouvement"] in selection_lettrage else "[ ]"
                lib = str(m["libelle_op"]).replace("\n", " ").strip()[:col_lib_w]
                ech = m["date_echeance"] if m["date_echeance"] else "--/--/----"
                code_l = m["code_lettrage"] if m["code_lettrage"] else "----"
                deb_s = f"{m['debit']:>10.2f}" if m["debit"] > 0 else " " * 10
                cred_s = f"{m['credit']:>10.2f}" if m["credit"] > 0 else " " * 10
                reste_s = (
                    f"{m['reste_a_lettrer']:>10.2f}"
                    if m["reste_a_lettrer"] > 0
                    else " " * 10
                )

                ligne_str = (
                    f" {coche:<4} | {m['num_piece']:<6} | {m['date_op']:<10} | {lib:<{col_lib_w}} | "
                    f"{ech:<10} | {code_l:<4} | {deb_s} | {cred_s} | {reste_s}"
                )

                if i == idx_courant:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif m["code_lettrage"] and m["code_lettrage"].isupper():
                    attr = curses.A_DIM
                elif m["code_lettrage"] and m["code_lettrage"].islower():
                    attr = curses.color_pair(5)
                elif m["id_mouvement"] in selection_lettrage:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)

                stdscr.addstr(y, 2, ligne_str[: max(1, w - 4)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [ESPACE] Pointer  [L] Lettrer  [A] Auto-lettrer  [D] Délettrer  [E] Échéance  [F] Filtre  [Q] Retour ",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP and idx_courant > 0:
            idx_courant -= 1
        elif key == curses.KEY_DOWN and idx_courant < len(mouvements) - 1:
            idx_courant += 1
        elif key in (ord("f"), ord("F")):
            uniquement_non_lettres = not uniquement_non_lettres
            selection_lettrage.clear()
            idx_courant = 0
            scroll_offset = 0
        elif key == ord(" ") and mouvements:
            m_sel = mouvements[idx_courant]
            if m_sel["code_lettrage"] and m_sel["code_lettrage"].isupper():
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Écriture déjà totalement lettrée (délettrez d'abord avec [D]).",
                    est_erreur=True,
                )
            else:
                id_m = m_sel["id_mouvement"]
                if id_m in selection_lettrage:
                    selection_lettrage.remove(id_m)
                else:
                    selection_lettrage.add(id_m)
        elif key in (ord("l"), ord("L")):
            if len(selection_lettrage) < 2:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Pointez au moins 2 écritures avec [ESPACE] avant de lettrer.",
                    est_erreur=True,
                )
            else:
                ok, msg = lettrer_mouvements_manuellement(
                    id_tiers, list(selection_lettrage), annee=ex_actif
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    selection_lettrage.clear()
        elif key in (ord("a"), ord("A")):
            if exercice_est_cloture(ex_actif):
                _afficher_message_bas(
                    stdscr,
                    h,
                    f"REFUS : L'exercice {ex_actif} est clôturé.",
                    est_erreur=True,
                )
                continue
            lots_proposes = simuler_lettrage_masse(id_tiers, annee=ex_actif)
            if not lots_proposes:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Aucune correspondance exacte ou groupée trouvée.",
                    est_erreur=True,
                )
                continue
            lots_valides = _fenetre_apercu_auto_lettrage(
                stdscr, id_tiers, lots_proposes
            )
            if lots_valides is not None:
                ok, msg = appliquer_lots_simules(id_tiers, lots_valides, annee=ex_actif)
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    selection_lettrage.clear()
        elif key in (ord("d"), ord("D")):
            defaut_code = ""
            if mouvements and mouvements[idx_courant]["code_lettrage"]:
                defaut_code = mouvements[idx_courant]["code_lettrage"]
            win_del = curses.newwin(5, 48, max(2, h // 2 - 2), max(2, (w - 48) // 2))
            win_del.box()
            win_del.addstr(
                0, 2, " DÉLETTRAGE ", curses.color_pair(4) | curses.A_BOLD
            )
            win_del.addstr(1, 2, "Code lettrage à annuler (ÉCHAP = annuler) :")
            win_del.refresh()
            code_a_sup = _saisir_cellule_grille(
                win_del, 2, 2, 10, valeur_initiale=defaut_code
            )
            if code_a_sup:
                ok, msg = delettrer_code(id_tiers, code_a_sup.strip(), annee=ex_actif)
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    selection_lettrage.clear()
        elif key in (ord("e"), ord("E")) and mouvements:
            m_sel = mouvements[idx_courant]
            win_ech = curses.newwin(6, 56, max(2, h // 2 - 3), max(2, (w - 56) // 2))
            win_ech.box()
            win_ech.addstr(
                0,
                2,
                f" ÉCHÉANCE PIÈCE N°{m_sel['num_piece']} ",
                curses.color_pair(4) | curses.A_BOLD,
            )
            win_ech.addstr(1, 2, "Date d'échéance (JJ/MM/AAAA, vide = effacer) :")
            win_ech.refresh()
            nouvelle_ech = saisir_date_intelligente(
                win_ech,
                2,
                2,
                valeur_initiale=m_sel["date_echeance"] or "",
                autoriser_vide=True,
            )
            if nouvelle_ech is not None:
                ok, msg = definir_echeance_mouvement(
                    m_sel["id_mouvement"], nouvelle_ech
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


# === DÉBUT MORCEAU 4/4 : ÉCRANS PRINCIPAUX (RÉPERTOIRE TIERS & ÉCHÉANCIER) ===
def afficher_gestion_tiers(stdscr, draw_header_fn):
    """Écran principal du référentiel des tiers : soldes globaux, non lettrés et accès aux actions."""
    ex_actif = session.obtenir_exercice_actif()
    synchroniser_tiers_depuis_plan(annee=ex_actif)

    inclure_inactifs = False
    uniquement_non_nuls = False
    idx_sel = 0
    scroll = 0

    while True:
        tiers_bruts = lister_tiers_avec_soldes(
            annee=ex_actif, inclure_inactifs=inclure_inactifs
        )
        if uniquement_non_nuls:
            tiers_liste = [
                t
                for t in tiers_bruts
                if abs(t["solde_global"]) >= 0.005
                or abs(t["solde_non_lettre"]) >= 0.005
            ]
        else:
            tiers_liste = tiers_bruts

        if idx_sel >= len(tiers_liste):
            idx_sel = max(0, len(tiers_liste) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "TRS", f"GESTION DES TIERS & SOLDES (EXERCICE {ex_actif})"
        )

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        statut_filtre = "TOUS" if inclure_inactifs else "ACTIFS"
        filtre_solde_txt = " | SOLDES != 0 UNIQUEMENT" if uniquement_non_nuls else ""
        win.addstr(
            0,
            2,
            f" RÉPERTOIRE TIERS ({len(tiers_liste)}) - {statut_filtre}{filtre_solde_txt} ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        largeur_nom = max(18, w - 66)
        entete = (
            f" {'CODE':<6} | {'TYPE':<11} | {'NOM / RAISON SOCIALE':<{largeur_nom}} | "
            f"{'SOLDE GLOBAL':>13} | {'NON LETTRÉ':>13}"
        )
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        if not tiers_liste:
            msg_vide = (
                "Aucun tiers avec un solde non nul."
                if uniquement_non_nuls
                else "Aucun tiers enregistré. Appuyez sur [S] pour synchroniser le plan comptable."
            )
            win.addstr(3, 4, msg_vide, curses.A_DIM)
        else:
            for i, t in enumerate(tiers_liste[scroll : scroll + max_rows]):
                idx_reel = scroll + i
                est_sel = idx_reel == idx_sel
                nom_aff = t["nom"] if t["actif"] == 1 else f"[INACTIF] {t['nom']}"
                sg_str = f"{t['solde_global']:+.2f}"
                snl_str = f"{t['solde_non_lettre']:+.2f}"

                ligne = (
                    f" {t['id_tiers']:<6} | {t['type_tiers']:<11} | "
                    f"{nom_aff[:largeur_nom]:<{largeur_nom}} | {sg_str:>13} | {snl_str:>13}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else (curses.A_DIM if t["actif"] == 0 else curses.color_pair(1))
                )
                win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [ENTRÉE] Lettrage  [C] Créer  [M] Modif  [S] Sync Plan  [Z] Solde!=0  [E] Échéancier  [I] Inactifs  [Q] Retour ",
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
        elif key == curses.KEY_DOWN and idx_sel < len(tiers_liste) - 1:
            idx_sel += 1
        elif key in (ord("i"), ord("I")):
            inclure_inactifs = not inclure_inactifs
            idx_sel, scroll = 0, 0
        elif key in (ord("z"), ord("Z")):
            uniquement_non_nuls = not uniquement_non_nuls
            idx_sel, scroll = 0, 0
        elif key in (ord("s"), ord("S")):
            _, msg_sync = synchroniser_tiers_depuis_plan(annee=ex_actif)
            _afficher_message_bas(stdscr, h, msg_sync)
            idx_sel, scroll = 0, 0
        elif key in (ord("c"), ord("C")):
            formulaire_fiche_tiers(stdscr, draw_header_fn, id_tiers_edit=None)
        elif key in (ord("m"), ord("M")) and tiers_liste:
            formulaire_fiche_tiers(
                stdscr, draw_header_fn, id_tiers_edit=tiers_liste[idx_sel]["id_tiers"]
            )
        elif key == 10 and tiers_liste:
            ecran_detail_et_lettrage_tiers(
                stdscr, draw_header_fn, tiers_liste[idx_sel]["id_tiers"]
            )
        elif key in (ord("e"), ord("E")):
            afficher_echeancier_tiers(stdscr, draw_header_fn)


def afficher_echeancier_tiers(stdscr, draw_header_fn):
    """Écran global de suivi des échéances non lettrées (créances clients et dettes fournisseurs)."""
    ex_actif = session.obtenir_exercice_actif()
    idx_sel = 0
    scroll = 0

    while True:
        echeances = lister_echeancier_global(annee=ex_actif)
        if idx_sel >= len(echeances):
            idx_sel = max(0, len(echeances) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "ECH", f"ÉCHÉANCIER GLOBAL DES TIERS (EXERCICE {ex_actif})"
        )

        tot_creances = sum(
            e["debit"] - e["credit"] for e in echeances if e["type_tiers"] == "CLIENT"
        )
        tot_dettes = sum(
            e["credit"] - e["debit"]
            for e in echeances
            if e["type_tiers"] == "FOURNISSEUR"
        )
        nb_retards = sum(1 for e in echeances if e["est_en_retard"])

        win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
        win.box()
        win.addstr(
            0,
            2,
            f" Créances: {tot_creances:.2f} EUR | Dettes: {tot_dettes:.2f} EUR | Retards: {nb_retards} ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        espace_flex = max(30, w - 70)
        largeur_nom = min(46, max(18, int(espace_flex * 0.45)))
        largeur_lib = max(12, espace_flex - largeur_nom)
        entete = (
            f" {'ÉCHÉANCE':<10} | {'TIERS':<6} | {'NOM':<{largeur_nom}} | {'PIÈCE':<6} | "
            f"{'LIBELLÉ':<{largeur_lib}} | {'DÉBIT':>10} | {'CRÉDIT':>10}"
        )
        win.addstr(
            1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, (h - 7) - 4)
        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_rows:
            scroll = idx_sel - max_rows + 1

        if not echeances:
            win.addstr(
                3,
                4,
                "Aucune créance ou dette en attente de règlement sur cet exercice.",
                curses.A_DIM,
            )
        else:
            for i, e in enumerate(echeances[scroll : scroll + max_rows]):
                idx_reel = scroll + i
                est_sel = idx_reel == idx_sel
                ech_str = e["date_echeance"] or "Non fixée "
                deb_str = f"{e['debit']:.2f}" if e["debit"] > 0 else ""
                cred_str = f"{e['credit']:.2f}" if e["credit"] > 0 else ""
                lib_clean = str(e["libelle_op"]).replace("\n", " ").strip()

                ligne = (
                    f" {ech_str:<10} | {e['id_tiers']:<6} | {e['nom'][:largeur_nom]:<{largeur_nom}} | "
                    f"{e['num_piece']:<6} | {lib_clean[:largeur_lib]:<{largeur_lib}} | "
                    f"{deb_str:>10} | {cred_str:>10}"
                )

                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif e["est_en_retard"]:
                    attr = curses.A_REVERSE | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)

                win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [ENTRÉE] Ouvrir fiche & lettrage du tiers   [E] Modifier échéance   [Q] Retour ",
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
        elif key == curses.KEY_DOWN and idx_sel < len(echeances) - 1:
            idx_sel += 1
        elif key == 10 and echeances:
            ecran_detail_et_lettrage_tiers(
                stdscr, draw_header_fn, echeances[idx_sel]["id_tiers"]
            )
        elif key in (ord("e"), ord("E")) and echeances:
            if exercice_est_cloture(ex_actif):
                _afficher_message_bas(
                    stdscr,
                    h,
                    f"REFUS : L'exercice {ex_actif} est clôturé.",
                    est_erreur=True,
                )
                continue
            e_courant = echeances[idx_sel]
            win_ech = curses.newwin(6, 56, max(2, h // 2 - 3), max(2, (w - 56) // 2))
            win_ech.box()
            win_ech.addstr(1, 2, "Date d'échéance (JJ/MM/AAAA, vide=effacer) :")
            win_ech.refresh()
            nouvelle_ech = saisir_date_intelligente(
                win_ech,
                2,
                2,
                valeur_initiale=e_courant["date_echeance"] or "",
                autoriser_vide=True,
            )
            if nouvelle_ech is not None:
                ok, msg = definir_echeance_mouvement(
                    e_courant["id_mouvement"], nouvelle_ech
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)


# === FIN MORCEAU 4/4 : ÉCRANS PRINCIPAUX (RÉPERTOIRE TIERS & ÉCHÉANCIER) ===
