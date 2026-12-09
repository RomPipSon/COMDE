# ==============================================================================
# FICHIER : ui/comptabilite_ui/journal_popups.py
# RÔLE    : Boîtes de dialogue modales Curses du Journal (moyen de paiement,
#           échéance tiers, suivi tiers, commentaire important et tri).
# ==============================================================================
import curses

from modules.comptabilite.journal_data import MOYENS_PAIEMENT_BANQUE


def demander_moyen_paiement_popup(
    stdscr,
    cpt: str,
    libelle_cpt: str,
    montant: float,
    sens: str,
    moyen_initial: str | None = None,
) -> str | None:
    """Pop-up curses optionnel pour choisir le moyen de paiement d'un mouvement bancaire."""
    choix = MOYENS_PAIEMENT_BANQUE
    idx_sel = (
        choix.index(moyen_initial)
        if (moyen_initial and moyen_initial in choix)
        else 0
    )

    while True:
        h, w = stdscr.getmaxyx()
        box_h = len(choix) + 8
        box_w = min(max(58, len(libelle_cpt) + 24), w - 4)
        start_y = max(1, (h - box_h) // 2)
        start_x = max(1, (w - box_w) // 2)

        win = curses.newwin(box_h, box_w, start_y, start_x)
        win.keypad(True)
        win.box()
        titre = " MOYEN DE PAIEMENT (OPTIONNEL) "
        win.addstr(
            0,
            max(2, (box_w - len(titre)) // 2),
            titre[: box_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        win.addstr(2, 2, f"Compte : {cpt} - {libelle_cpt}"[: box_w - 4], curses.A_BOLD)
        win.addstr(
            3,
            2,
            f"Mouvement : {sens} de {montant:,.2f} EUR"[: box_w - 4],
            curses.color_pair(3),
        )

        for i, lib in enumerate(choix):
            prefixe = " > " if i == idx_sel else "   "
            ligne_txt = f"{prefixe}{lib}".ljust(box_w - 4)[: box_w - 4]
            attr = (
                (curses.color_pair(2) | curses.A_BOLD)
                if i == idx_sel
                else curses.color_pair(1)
            )
            win.addstr(5 + i, 2, ligne_txt, attr)

        win.addstr(
            box_h - 2,
            2,
            "[↑/↓] Choisir  [Entrée] Valider  [Échap] Ignorer"[: box_w - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(choix)
        elif k == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(choix)
        elif k in (10, 13, curses.KEY_ENTER):
            return choix[idx_sel]
        elif k == 27:
            return None


def demander_echeance_tiers_popup(
    stdscr,
    id_mouvement: int,
    cpt: str,
    libelle_cpt: str,
    montant: float,
    sens: str,
    nom_tiers: str | None = None,
    echeance_initiale: str = "",
) -> None:
    """Popup Curses pour saisir la date d'échéance d'un mouvement classe 4 rattaché à un tiers."""
    from modules.tiers.tiers_data import definir_echeance_mouvement
    from ui.composants_ui import safe_addstr, saisir_date_intelligente

    while True:
        h, w = stdscr.getmaxyx()
        box_w = min(64, max(52, w - 4))
        box_h = 9 if nom_tiers else 8
        start_y = max(2, (h - box_h) // 2)
        start_x = max(2, (w - box_w) // 2)

        win_ech = curses.newwin(box_h, box_w, start_y, start_x)
        win_ech.box()
        safe_addstr(
            win_ech,
            0,
            2,
            f" ÉCHÉANCE TIERS : {cpt} "[: box_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            win_ech,
            1,
            2,
            f"{libelle_cpt}"[: box_w - 4],
            curses.color_pair(3),
        )
        safe_addstr(
            win_ech,
            2,
            2,
            f"Mouvement : {sens} de {montant:.2f} EUR"[: box_w - 4],
            curses.color_pair(1) | curses.A_BOLD,
        )
        ligne_prompt = 3
        if nom_tiers:
            safe_addstr(
                win_ech,
                3,
                2,
                f"Tiers     : {nom_tiers}"[: box_w - 4],
                curses.color_pair(3),
            )
            ligne_prompt = 4

        safe_addstr(
            win_ech,
            ligne_prompt,
            2,
            "Date d'échéance (JJ/MM/AAAA, vide = aucune) :"[: box_w - 4],
        )
        win_ech.refresh()

        date_ech_saisie = saisir_date_intelligente(
            win_ech,
            ligne_prompt + 1,
            2,
            valeur_initiale=echeance_initiale,
            autoriser_vide=True,
        )
        if date_ech_saisie is None:
            # Échap : conserver l'échéance précédente si elle existait
            if echeance_initiale:
                definir_echeance_mouvement(id_mouvement, echeance_initiale)
            return
        if not date_ech_saisie:
            return

        ok_ech, msg_ech = definir_echeance_mouvement(id_mouvement, date_ech_saisie)
        if ok_ech:
            return

        stdscr.move(h - 1, 2)
        stdscr.clrtoeol()
        safe_addstr(
            stdscr,
            h - 1,
            2,
            f" {msg_ech} "[: max(10, w - 4)],
            curses.color_pair(5) | curses.A_BOLD,
        )
        stdscr.refresh()
        stdscr.getch()
        stdscr.move(h - 1, 2)
        stdscr.clrtoeol()


def formulaire_popup_commentaire(stdscr, draw_header_fn, comm_init="", imp_init=False):
    """Boîte de dialogue pop-up curses pour la saisie d'un commentaire et de son importance."""
    curses.curs_set(1)
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = 11, 66
    y_pop, x_pop = (h_s - h_pop) // 2, (w_s - w_pop) // 2

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.keypad(True)

    txt_comm = comm_init
    est_imp = imp_init
    focus_zone = 0

    while True:
        win.clear()
        win.box()
        win.addstr(
            0, 2, " ANNOTATION DE L'OPÉRATION ", curses.color_pair(4) | curses.A_BOLD
        )

        win.addstr(2, 4, "1. Commentaire / Note de gestion :")
        attr_txt = curses.A_REVERSE if focus_zone == 0 else curses.A_NORMAL
        win.addstr(3, 6, f"[ {txt_comm:<50} ]", attr_txt)

        win.addstr(5, 4, "2. Marquer comme important ?")
        symbole_coche = "[X] OUI" if est_imp else "[ ] NON"
        attr_coche = (
            curses.color_pair(2) | curses.A_BOLD
            if focus_zone == 1
            else curses.color_pair(1)
        )
        win.addstr(
            6, 6, f"{symbole_coche}  (Pressez [ESPACE] pour basculer)", attr_coche
        )

        attr_val = (
            curses.color_pair(2) | curses.A_BOLD
            if focus_zone == 2
            else curses.color_pair(1)
        )
        attr_ann = (
            curses.color_pair(4) | curses.A_REVERSE
            if focus_zone == 3
            else curses.color_pair(1)
        )
        win.addstr(8, 8, "[ ENREGISTRER ]", attr_val)
        win.addstr(8, 38, "[ ANNULER ]", attr_ann)

        if focus_zone == 0:
            win.move(3, 8 + len(txt_comm))
        elif focus_zone == 1:
            win.move(6, 7)
        elif focus_zone == 2:
            win.move(8, 9)
        else:
            win.move(8, 39)

        win.refresh()
        stdscr.refresh()
        try:
            key = stdscr.get_wch()
        except curses.error:
            continue

        if key in (27, "\x1b") or (
            key in (10, 13, "\n", "\r", curses.KEY_ENTER) and focus_zone == 3
        ):
            curses.curs_set(0)
            return None
        elif key in (10, 13, "\n", "\r", curses.KEY_ENTER) and focus_zone == 2:
            curses.curs_set(0)
            return {"commentaire": txt_comm.strip(), "est_important": est_imp}
        elif key in (9, "\t"):
            focus_zone = (focus_zone + 1) % 4
        elif key == curses.KEY_UP:
            focus_zone = (focus_zone - 1) % 4
        elif key == curses.KEY_DOWN:
            focus_zone = (focus_zone + 1) % 4
        elif key in (ord(" "), " ") and focus_zone == 1:
            est_imp = not est_imp
        elif focus_zone == 0:
            if key in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
                txt_comm = txt_comm[:-1]
            elif isinstance(key, str) and key.isprintable() and len(txt_comm) < 48:
                txt_comm += key


def formulaire_popup_tri_journal(stdscr):
    """Affiche une boîte Pop-up interactive pour choisir le critère et l'ordre de tri du journal."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = 13, 60
    y_pop, x_pop = (h_s - h_pop) // 2, (w_s - w_pop) // 2

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)

    criteres = ["NUMÉRO OPÉRATION (N° OP)", "DATE DE L'OPÉRATION", "MONTANT GLOBAL"]
    ordres = ["ASCENDANT", "DESCENDANT"]

    sel_critere = 0
    sel_ordre = 1
    focus_zone = 0

    while True:
        win.clear()
        win.box()
        win.addstr(
            0,
            2,
            " CONFIGURATION DU TRI DU JOURNAL ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        win.addstr(2, 4, "1. Critère de tri principal :", curses.A_UNDERLINE)
        for idx, crit in enumerate(criteres):
            prefixe = "(*)" if idx == sel_critere else "( )"
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if (focus_zone == 0 and idx == sel_critere)
                else curses.color_pair(1)
            )
            win.addstr(4 + idx, 6, f"{prefixe} {crit}", attr)

        win.addstr(2, 36, "2. Sens du tri :", curses.A_UNDERLINE)
        for idx, ordr in enumerate(ordres):
            prefixe = "(*)" if idx == sel_ordre else "( )"
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if (focus_zone == 1 and idx == sel_ordre)
                else curses.color_pair(1)
            )
            win.addstr(4 + idx, 36, f"{prefixe} {ordr}", attr)

        attr_val = (
            curses.color_pair(2) | curses.A_BOLD
            if focus_zone == 2
            else curses.color_pair(1)
        )
        attr_ann = (
            curses.color_pair(4) | curses.A_REVERSE
            if focus_zone == 3
            else curses.color_pair(1)
        )

        win.addstr(10, 8, "[ CONFIRMER ]", attr_val)
        win.addstr(10, 36, "[ ANNULER ]", attr_ann)

        stdscr.refresh()
        win.refresh()

        key = stdscr.getch()

        if key in (ord("q"), ord("Q")):
            return None
        elif key == curses.KEY_UP:
            if focus_zone == 0:
                sel_critere = (sel_critere - 1) % len(criteres)
            elif focus_zone == 1:
                sel_ordre = (sel_ordre - 1) % len(ordres)
            elif focus_zone in (2, 3):
                focus_zone = 0
        elif key == curses.KEY_DOWN:
            if focus_zone == 0:
                sel_critere = (sel_critere + 1) % len(criteres)
            elif focus_zone == 1:
                sel_ordre = (sel_ordre + 1) % len(ordres)
            elif focus_zone in (2, 3):
                focus_zone = 2
        elif key == curses.KEY_LEFT:
            if focus_zone == 1:
                focus_zone = 0
            elif focus_zone == 3:
                focus_zone = 2
        elif key == curses.KEY_RIGHT:
            if focus_zone == 0:
                focus_zone = 1
            elif focus_zone == 2:
                focus_zone = 3
        elif key == 9:
            focus_zone = (focus_zone + 1) % 4
        elif key in (10, ord(" ")):
            if focus_zone == 2:
                crit_map = {0: "NUMERO", 1: "DATE", 2: "MONTANT"}
                ord_map = {0: False, 1: True}
                return {
                    "critere": crit_map[sel_critere],
                    "descendant": ord_map[sel_ordre],
                }
            elif focus_zone == 3:
                return None


def _filtre_correspond_tiers(filtre_texte: str, nom_tiers: str) -> bool:
    """Vérifie si un tiers correspond au filtre (normalisé sans accents/ponctuation + recherche floue >= 3 car.)."""
    if not filtre_texte or not filtre_texte.strip():
        return True
    from modules.tiers.tiers_suivi_data import (
        calculer_similarite_tiers,
        cle_canonique_tiers,
        normaliser_nom_tiers,
    )

    f_norm = normaliser_nom_tiers(filtre_texte)
    n_norm = normaliser_nom_tiers(nom_tiers)
    if not f_norm:
        return True
    if f_norm in n_norm:
        return True
    f_cle = cle_canonique_tiers(filtre_texte)
    n_cle = cle_canonique_tiers(nom_tiers)
    if f_cle and f_cle in n_cle:
        return True
    if len(f_cle) >= 3:
        score, _ = calculer_similarite_tiers(filtre_texte, nom_tiers)
        return score > 0.0
    return False


def confirmer_ou_choisir_doublon_tiers_popup(
    stdscr,
    nom_saisi: str,
    similaires: list[dict],
    mode_renommage: bool = False,
) -> dict | None:
    """
    Pop-up anti-doublon affiché lorsqu'un nom saisi est proche d'un ou plusieurs tiers existants.
    Retourne :
      - {'action': 'utiliser', 'id_partenaire': int, 'nom': str} si l'utilisateur choisit un existant (défaut)
      - {'action': 'creer'} si l'utilisateur choisit de créer/renommer quand même
      - None si [Échap] (annulation).
    """
    from ui.composants_ui import safe_addstr

    options: list[dict] = []
    for s in similaires[:5]:
        statut = " [sommeil]" if s.get("actif") == 0 else ""
        options.append(
            {
                "action": "utiliser",
                "id_partenaire": s["id_partenaire"],
                "nom": s["nom"],
                "label": f"Utiliser « {s['nom']} »{statut} ({s['motif']})",
            }
        )
    lbl_forcer = (
        f"Renommer quand même en « {nom_saisi} »"
        if mode_renommage
        else f"Créer quand même le nouveau tiers « {nom_saisi} »"
    )
    options.append({"action": "creer", "label": lbl_forcer})

    idx_sel = 0
    curses.curs_set(0)

    while True:
        h, w = stdscr.getmaxyx()
        box_w = min(max(66, max(len(o["label"]) for o in options) + 10), max(46, w - 4))
        box_h = min(h - 2, len(options) + 8)
        win = curses.newwin(
            box_h, box_w, max(1, (h - box_h) // 2), max(1, (w - box_w) // 2)
        )
        win.keypad(True)
        win.clear()
        win.box()

        titre = " ALERTE DOUBLON TIERS "
        safe_addstr(
            win,
            0,
            max(2, (box_w - len(titre)) // 2),
            titre,
            curses.color_pair(5) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            2,
            2,
            f"Tiers proche(s) déjà existant(s) pour « {nom_saisi} » :"[: box_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        for i, opt in enumerate(options):
            est_sel = i == idx_sel
            prefixe = " > " if est_sel else "   "
            txt = f"{prefixe}{opt['label']}"
            if est_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif opt["action"] == "creer":
                attr = curses.color_pair(4)
            else:
                attr = curses.color_pair(1)
            safe_addstr(win, 4 + i, 2, txt[: box_w - 4].ljust(box_w - 4), attr)

        safe_addstr(
            win,
            box_h - 2,
            2,
            "[↑/↓] Choisir   [Entrée] Valider   [Échap] Annuler"[: box_w - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k == 27:
            return None
        elif k == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(options)
        elif k == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(options)
        elif k in (10, 13, curses.KEY_ENTER):
            return options[idx_sel]


def _construire_items_tiers_popup(
    suggestions: dict,
    filtre_texte: str,
    tiers_precedent: dict | None = None,
    nb_restants: int = 0,
    autoriser_creation: bool = True,
    autoriser_aucun: bool = False,
    exclure_ids: set[int] | None = None,
    titre_section_prioritaire: str = "── Déjà utilisés sur ce compte ──",
    inclure_divers: bool = True,
) -> list[dict]:
    """Construit la liste filtrée des entrées sélectionnables et séparateurs pour le popup tiers."""
    excl = exclure_ids or set()
    filtre_low = filtre_texte.strip().lower()
    items: list[dict] = []

    if tiers_precedent and not filtre_low and tiers_precedent.get("id_partenaire") not in excl:
        items.append(
            {
                "type": "tiers",
                "id_partenaire": tiers_precedent["id_partenaire"],
                "nom": tiers_precedent["nom"],
                "label": f"★ Même tiers : {tiers_precedent['nom']}",
                "appliquer_tous": False,
            }
        )
        if nb_restants > 1:
            items.append(
                {
                    "type": "tiers",
                    "id_partenaire": tiers_precedent["id_partenaire"],
                    "nom": tiers_precedent["nom"],
                    "label": f"★★ Appliquer « {tiers_precedent['nom']} » aux {nb_restants} lignes restantes",
                    "appliquer_tous": True,
                }
            )

    utilises = [
        t
        for t in suggestions.get("utilises_compte", [])
        if t["id_partenaire"] not in excl
        and _filtre_correspond_tiers(filtre_texte, t["nom"])
    ]
    if utilises:
        items.append({"type": "sep", "label": titre_section_prioritaire})
        for t in utilises:
            nb = int(t.get("nb_utilisations", 0))
            if nb > 0:
                suffixe = f" ({nb}×)"
            elif t.get("id_tiers_cl4"):
                suffixe = f" (compte {t['id_tiers_cl4']})"
            else:
                suffixe = ""
            items.append(
                {
                    "type": "tiers",
                    "id_partenaire": t["id_partenaire"],
                    "nom": t["nom"],
                    "label": f"{t['nom']}{suffixe}",
                    "appliquer_tous": False,
                }
            )

    autres = [
        t
        for t in suggestions.get("autres_tiers", [])
        if t["id_partenaire"] not in excl
        and _filtre_correspond_tiers(filtre_texte, t["nom"])
    ]
    if autres:
        items.append({"type": "sep", "label": "── Autres tiers connus ──"})
        for t in autres:
            items.append(
                {
                    "type": "tiers",
                    "id_partenaire": t["id_partenaire"],
                    "nom": t["nom"],
                    "label": t["nom"],
                    "appliquer_tous": False,
                }
            )

    divers = suggestions.get("tiers_divers") if inclure_divers else None
    a_secours_ou_action = bool(
        (divers and divers["id_partenaire"] not in excl)
        or autoriser_creation
        or autoriser_aucun
    )
    if a_secours_ou_action:
        items.append({"type": "sep", "label": "── Secours & actions ──"})
    if divers and divers["id_partenaire"] not in excl:
        items.append(
            {
                "type": "tiers",
                "id_partenaire": divers["id_partenaire"],
                "nom": divers["nom"],
                "label": f"{divers['nom']} (tiers de secours)",
                "appliquer_tous": False,
            }
        )

    if autoriser_creation:
        if filtre_texte.strip():
            lbl_crea = f"+ Créer le nouveau tiers « {filtre_texte.strip()} »"
        else:
            lbl_crea = "+ Créer un nouveau tiers..."
        items.append({"type": "nouveau", "label": lbl_crea})

    if autoriser_aucun:
        items.append(
            {
                "type": "aucun",
                "id_partenaire": None,
                "nom": None,
                "label": "✕ Aucun tiers (retirer l'association)",
                "appliquer_tous": False,
            }
        )

    return items


def demander_tiers_mouvement_popup(
    stdscr,
    cpt: str | None = None,
    libelle_cpt: str = "",
    montant: float | None = None,
    sens: str = "",
    suggestions: dict | None = None,
    tiers_initial_id: int | None = None,
    tiers_precedent: dict | None = None,
    nb_restants: int = 0,
    titre_popup: str = " TIERS / PARTENAIRE (OPTIONNEL) ",
    autoriser_creation: bool = True,
    autoriser_aucun: bool = False,
    exclure_ids: set[int] | None = None,
    titre_section_prioritaire: str = "── Déjà utilisés sur ce compte ──",
    inclure_divers: bool = True,
) -> dict | None:
    """
    Pop-up curses interactif avec filtrage en direct pour choisir (ou créer) un tiers.
    Retourne {'id_partenaire': int | None, 'nom': str | None, 'appliquer_tous': bool}
    ou None si l'utilisateur appuie sur [Échap].
    """
    from modules.tiers.tiers_suivi_data import (
        creer_partenaire,
        lister_suggestions_tiers_pour_compte,
    )
    from ui.composants_ui import safe_addstr, saisir_texte_popup_modal

    if suggestions is None:
        suggestions = lister_suggestions_tiers_pour_compte(cpt or "")

    filtre = ""
    msg_err = ""

    def _indices_selectionnables(items_list: list[dict]) -> list[int]:
        return [i for i, it in enumerate(items_list) if it["type"] != "sep"]

    items = _construire_items_tiers_popup(
        suggestions,
        filtre,
        tiers_precedent=tiers_precedent,
        nb_restants=nb_restants,
        autoriser_creation=autoriser_creation,
        autoriser_aucun=autoriser_aucun,
        exclure_ids=exclure_ids,
        titre_section_prioritaire=titre_section_prioritaire,
        inclure_divers=inclure_divers,
    )
    sels = _indices_selectionnables(items)

    # Déterminer la pré-sélection initiale
    cible_id = tiers_initial_id
    if cible_id is None and suggestions.get("tiers_cl4_preselectionne"):
        cible_id = suggestions["tiers_cl4_preselectionne"]["id_partenaire"]

    idx_pos = 0
    if cible_id is not None:
        for pos, real_i in enumerate(sels):
            if (
                items[real_i]["type"] == "tiers"
                and items[real_i]["id_partenaire"] == cible_id
                and not items[real_i].get("appliquer_tous")
            ):
                idx_pos = pos
                break
    elif tiers_precedent is not None:
        idx_pos = 0  # Sur "★ Même tiers"

    def _creer_nouveau_tiers() -> tuple[dict | None, str]:
        """Crée un nouveau tiers (depuis le filtre ou une saisie modale) avec contrôle anti-doublon."""
        from modules.tiers.tiers_suivi_data import detecter_tiers_similaires

        nom_saisi = filtre.strip()
        if not nom_saisi:
            nom_saisi = saisir_texte_popup_modal(
                stdscr,
                "NOUVEAU TIERS",
                "Nom du tiers / partenaire :",
                valeur_init="",
                max_len=45,
            )
            if nom_saisi is None or not nom_saisi.strip():
                return None, ""
        similaires = detecter_tiers_similaires(nom_saisi)
        if similaires:
            choix_dup = confirmer_ou_choisir_doublon_tiers_popup(
                stdscr, nom_saisi.strip(), similaires, mode_renommage=False
            )
            if choix_dup is None:
                return None, ""
            if choix_dup["action"] == "utiliser":
                return (
                    {
                        "id_partenaire": choix_dup["id_partenaire"],
                        "nom": choix_dup["nom"],
                        "appliquer_tous": False,
                    },
                    "",
                )
        ok_c, msg_c, part_c = creer_partenaire(nom_saisi)
        if (ok_c and part_c is not None) or part_c is not None:
            return (
                {
                    "id_partenaire": part_c["id_partenaire"],
                    "nom": part_c["nom"],
                    "appliquer_tous": False,
                },
                "",
            )
        return None, msg_c

    scroll = 0
    curses.curs_set(0)

    while True:
        items = _construire_items_tiers_popup(
            suggestions,
            filtre,
            tiers_precedent=tiers_precedent,
            nb_restants=nb_restants,
            autoriser_creation=autoriser_creation,
            autoriser_aucun=autoriser_aucun,
            exclure_ids=exclure_ids,
            titre_section_prioritaire=titre_section_prioritaire,
            inclure_divers=inclure_divers,
        )
        sels = _indices_selectionnables(items)
        if not sels:
            idx_pos = 0
            idx_sel_reel = -1
        else:
            idx_pos = max(0, min(idx_pos, len(sels) - 1))
            idx_sel_reel = sels[idx_pos]

        h, w = stdscr.getmaxyx()
        box_w = min(max(76, len(libelle_cpt) + 26), max(40, w - 4))
        max_list_h = max(6, min(14, h - 12))
        entete_extra = 2 if cpt else 0
        box_h = min(h - 2, max_list_h + 7 + entete_extra)
        start_y = max(1, (h - box_h) // 2)
        start_x = max(1, (w - box_w) // 2)

        win = curses.newwin(box_h, box_w, start_y, start_x)
        win.keypad(True)
        win.clear()
        win.box()

        safe_addstr(
            win,
            0,
            max(2, (box_w - len(titre_popup)) // 2),
            titre_popup[: box_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )

        y_cur = 1
        if cpt:
            safe_addstr(
                win,
                y_cur,
                2,
                f"Compte : {cpt} - {libelle_cpt}"[: box_w - 4],
                curses.A_BOLD,
            )
            y_cur += 1
            if montant is not None:
                safe_addstr(
                    win,
                    y_cur,
                    2,
                    f"Mouvement : {sens} de {montant:,.2f} EUR"[: box_w - 4],
                    curses.color_pair(3),
                )
            y_cur += 1

        # Champ filtre en direct
        lbl_filtre = (
            f"Filtre : {filtre}_"
            if filtre
            else "Filtre (taper pour filtrer par nom) : _"
        )
        safe_addstr(
            win,
            y_cur,
            2,
            lbl_filtre[: box_w - 4].ljust(box_w - 4),
            curses.color_pair(3) | curses.A_BOLD,
        )
        y_cur += 1
        safe_addstr(win, y_cur, 1, "─" * max(1, box_w - 2), curses.A_DIM)
        y_cur += 1

        zone_h = max(1, box_h - y_cur - 2)
        if idx_sel_reel >= 0:
            if idx_sel_reel < scroll:
                scroll = idx_sel_reel
            elif idx_sel_reel >= scroll + zone_h:
                scroll = idx_sel_reel - zone_h + 1
        else:
            scroll = 0

        for i_vis in range(zone_h):
            i_item = scroll + i_vis
            if i_item >= len(items):
                break
            it = items[i_item]
            if it["type"] == "sep":
                safe_addstr(
                    win,
                    y_cur + i_vis,
                    2,
                    it["label"][: box_w - 4],
                    curses.color_pair(3) | curses.A_DIM,
                )
            else:
                est_sel = i_item == idx_sel_reel
                prefixe = " > " if est_sel else "   "
                txt = f"{prefixe}{it['label']}"
                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif it["type"] == "nouveau":
                    attr = curses.color_pair(6) | curses.A_BOLD
                elif it["type"] == "aucun":
                    attr = curses.color_pair(7)
                else:
                    attr = curses.color_pair(1)
                safe_addstr(
                    win,
                    y_cur + i_vis,
                    2,
                    txt[: box_w - 4].ljust(box_w - 4),
                    attr,
                )

        if msg_err:
            safe_addstr(
                win,
                box_h - 2,
                2,
                f"! {msg_err}"[: box_w - 4],
                curses.color_pair(5) | curses.A_BOLD,
            )
        else:
            aide_crea = "  [F3/+] +Tiers" if autoriser_creation else ""
            aide_f2 = "  [F2] Toute la pièce" if nb_restants > 1 else ""
            aide_txt = (
                f"[Taper] Filtrer  [↑/↓] Choisir  [Entrée] OK{aide_crea}{aide_f2}  [Échap] Annuler"
            )
            safe_addstr(
                win,
                box_h - 2,
                2,
                aide_txt[: box_w - 4],
                curses.A_DIM,
            )

        win.refresh()
        try:
            k = win.get_wch()
        except curses.error:
            continue

        msg_err = ""
        if k in (27, "\x1b"):
            return None
        elif k == curses.KEY_UP:
            if sels:
                idx_pos = (idx_pos - 1) % len(sels)
        elif k == curses.KEY_DOWN:
            if sels:
                idx_pos = (idx_pos + 1) % len(sels)
        elif k == curses.KEY_PPAGE:
            if sels:
                idx_pos = max(0, idx_pos - max(1, zone_h - 1))
        elif k == curses.KEY_NPAGE:
            if sels:
                idx_pos = min(len(sels) - 1, idx_pos + max(1, zone_h - 1))
        elif (
            autoriser_creation
            and (
                k in (curses.KEY_F3, "\x0e", 14)
                or (k == "+" and not filtre)
            )
        ):
            res_crea, err_crea = _creer_nouveau_tiers()
            if res_crea is not None:
                return res_crea
            if err_crea:
                msg_err = err_crea
        elif k == curses.KEY_F2 and nb_restants > 1 and idx_sel_reel >= 0:
            it_sel = items[idx_sel_reel]
            if it_sel["type"] == "tiers":
                return {
                    "id_partenaire": it_sel["id_partenaire"],
                    "nom": it_sel["nom"],
                    "appliquer_tous": True,
                }
        elif k in (10, 13, "\n", "\r", curses.KEY_ENTER):
            if idx_sel_reel < 0:
                continue
            it_sel = items[idx_sel_reel]
            if it_sel["type"] == "tiers":
                return {
                    "id_partenaire": it_sel["id_partenaire"],
                    "nom": it_sel["nom"],
                    "appliquer_tous": bool(it_sel.get("appliquer_tous", False)),
                }
            elif it_sel["type"] == "aucun":
                return {
                    "id_partenaire": None,
                    "nom": None,
                    "appliquer_tous": False,
                }
            elif it_sel["type"] == "nouveau":
                res_crea, err_crea = _creer_nouveau_tiers()
                if res_crea is not None:
                    return res_crea
                if err_crea:
                    msg_err = err_crea
        elif k in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
            if filtre:
                filtre = filtre[:-1]
                idx_pos = 0
                scroll = 0
        elif isinstance(k, str) and k.isprintable() and len(filtre) < 35:
            filtre += k
            idx_pos = 0
            scroll = 0


def alerte_compte_inhabituel_tiers_popup(stdscr, alerte: dict) -> dict | None:
    """
    Pop-up de sécurité lorsqu'un tiers est imputé sur un compte qu'il n'a jamais utilisé
    alors qu'il dispose déjà de comptes habituels.
    Retourne :
      - {'action': 'corriger', 'nouveau_compte': str}
      - {'action': 'confirmer'}
      - {'action': 'changer_tiers'}
      - None si [Échap].
    """
    from ui.composants_ui import safe_addstr

    nom_t = alerte["nom_tiers"]
    cpt_actuel = alerte["id_compte"]
    lib_actuel = alerte.get("libelle_compte") or ""
    habituels = alerte.get("comptes_habituels", [])[:4]

    options: list[dict] = []
    for h_cpt in habituels:
        options.append(
            {
                "action": "corriger",
                "nouveau_compte": h_cpt["id_compte"],
                "label": f"Corriger le compte → {h_cpt['id_compte']} - {h_cpt['libelle_compte']} ({h_cpt['nb_utilisations']}×)",
            }
        )
    options.append(
        {
            "action": "confirmer",
            "label": f"Confirmer quand même sur {cpt_actuel}" + (f" ({lib_actuel})" if lib_actuel else ""),
        }
    )
    options.append(
        {
            "action": "changer_tiers",
            "label": "Changer de tiers...",
        }
    )

    idx_sel = 0
    curses.curs_set(0)

    while True:
        h, w = stdscr.getmaxyx()
        box_w = min(max(68, max(len(o["label"]) for o in options) + 10), max(48, w - 4))
        box_h = min(h - 2, len(options) + 9)
        win = curses.newwin(
            box_h, box_w, max(1, (h - box_h) // 2), max(1, (w - box_w) // 2)
        )
        win.keypad(True)
        win.clear()
        win.box()

        titre = " ALERTE IMPUTATION INHABITUELLE "
        safe_addstr(
            win,
            0,
            max(2, (box_w - len(titre)) // 2),
            titre,
            curses.color_pair(5) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            2,
            2,
            f"« {nom_t} » n'a jamais été imputé sur {cpt_actuel}"[: box_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        if lib_actuel:
            safe_addstr(
                win,
                3,
                2,
                f"Libellé saisi : {lib_actuel}"[: box_w - 4],
                curses.color_pair(3),
            )

        for i, opt in enumerate(options):
            est_sel = i == idx_sel
            prefixe = " > " if est_sel else "   "
            txt = f"{prefixe}{opt['label']}"
            if est_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif opt["action"] == "corriger":
                attr = curses.color_pair(6) | curses.A_BOLD
            elif opt["action"] == "confirmer":
                attr = curses.color_pair(4)
            else:
                attr = curses.color_pair(1)
            safe_addstr(win, 5 + i, 2, txt[: box_w - 4].ljust(box_w - 4), attr)

        safe_addstr(
            win,
            box_h - 2,
            2,
            "[↑/↓] Choisir   [Entrée] Valider   [Échap] Annuler"[: box_w - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k == 27:
            return None
        elif k == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(options)
        elif k == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(options)
        elif k in (10, 13, curses.KEY_ENTER):
            return options[idx_sel]


def selectionner_compte_habituel_tiers_popup(
    stdscr, nom_tiers: str, comptes_habituels: list[dict]
) -> dict | None:
    """Mini-sélecteur des comptes habituels d'un tiers (pour la saisie guidée [T] Tiers -> Compte)."""
    from ui.composants_ui import safe_addstr

    if not comptes_habituels:
        return None
    if len(comptes_habituels) == 1:
        return comptes_habituels[0]

    idx_sel = 0
    curses.curs_set(0)

    while True:
        h, w = stdscr.getmaxyx()
        box_w = min(68, max(48, w - 4))
        box_h = min(h - 2, len(comptes_habituels) + 7)
        win = curses.newwin(
            box_h, box_w, max(1, (h - box_h) // 2), max(1, (w - box_w) // 2)
        )
        win.keypad(True)
        win.clear()
        win.box()

        titre = f" COMPTES HABITUELS DE « {nom_tiers} » "
        safe_addstr(
            win,
            0,
            max(2, (box_w - len(titre)) // 2),
            titre[: box_w - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            2,
            2,
            "Sélectionnez le compte à imputer :"[: box_w - 4],
            curses.color_pair(3),
        )

        max_vis = max(1, box_h - 6)
        for i, c in enumerate(comptes_habituels[:max_vis]):
            est_sel = i == idx_sel
            prefixe = " > " if est_sel else "   "
            txt = f"{prefixe}{c['id_compte']} - {c['libelle_compte']} ({c['nb_utilisations']}×)"
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            safe_addstr(win, 4 + i, 2, txt[: box_w - 4].ljust(box_w - 4), attr)

        safe_addstr(
            win,
            box_h - 2,
            2,
            "[↑/↓] Choisir   [Entrée] Imputer ce compte   [Échap] Annuler"[: box_w - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k == 27:
            return None
        elif k == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(comptes_habituels[:max_vis])
        elif k == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(comptes_habituels[:max_vis])
        elif k in (10, 13, curses.KEY_ENTER):
            return comptes_habituels[idx_sel]


def choisir_et_valider_tiers_mouvement_popup(
    stdscr,
    id_mouvement: int,
    cpt: str,
    libelle_cpt: str,
    montant: float,
    sens: str,
    annee: int,
    tiers_initial_id: int | None = None,
    tiers_precedent: dict | None = None,
    nb_restants: int = 0,
    titre_popup: str = " TIERS / PARTENAIRE (OPTIONNEL) ",
    autoriser_aucun: bool = False,
) -> dict | None:
    """
    Enchaîne le choix du tiers et le contrôle de cohérence Compte <-> Tiers.
    En cas de compte inhabituel, permet de corriger directement le compte, de confirmer
    ou de revenir choisir un autre tiers.
    """
    from modules.tiers.tiers_suivi_data import (
        corriger_compte_mouvement,
        lister_suggestions_tiers_pour_compte,
        verifier_coherence_compte_tiers,
    )

    suggestions = lister_suggestions_tiers_pour_compte(cpt)
    while True:
        res = demander_tiers_mouvement_popup(
            stdscr,
            cpt=cpt,
            libelle_cpt=libelle_cpt,
            montant=montant,
            sens=sens,
            suggestions=suggestions,
            tiers_initial_id=tiers_initial_id,
            tiers_precedent=tiers_precedent,
            nb_restants=nb_restants,
            titre_popup=titre_popup,
            autoriser_aucun=autoriser_aucun,
        )
        if res is None or res.get("id_partenaire") is None:
            return res

        alerte = verifier_coherence_compte_tiers(
            res["id_partenaire"],
            cpt,
            annee=annee,
            id_mouvement_exclu=id_mouvement,
        )
        if alerte is None:
            return res

        choix_al = alerte_compte_inhabituel_tiers_popup(stdscr, alerte)
        if choix_al is None or choix_al["action"] == "changer_tiers":
            continue
        if choix_al["action"] == "corriger":
            ok_corr, _ = corriger_compte_mouvement(
                id_mouvement, choix_al["nouveau_compte"]
            )
            if ok_corr:
                res["compte_corrige"] = choix_al["nouveau_compte"]
            return res
        return res
