"""Écran Curses de configuration des paramètres locaux, dossiers et clé USB (Menu 7.2, PRM)."""

import curses

from core.bdd_security import sauvegarder_et_figer_hash
from core.parametres import (
    ENVIRONNEMENT_DEFAUT,
    ENVIRONNEMENTS_VALIDES,
    LIBELLES_PERIMETRES_USB,
    PERIMETRES_USB_VALIDES,
    RETENTION_FICHIERS_MAX,
    RETENTION_FICHIERS_MIN,
    RETENTION_JOURS_MAX,
    RETENTION_JOURS_MIN,
    RETENTION_LIASSES_DEFAUT,
    RETENTION_LIASSES_MAX,
    RETENTION_LIASSES_MIN,
    associer_cle_usb,
    charger_parametres_locaux,
    enregistrer_parametres_locaux,
    environnement_autorise_auto_login,
    executer_sauvegarde_usb,
    lister_volumes_usb_montes,
    obtenir_dossier_exports_analyse,
    obtenir_dossier_imports_defaut,
    obtenir_dossier_sav_cloture,
    obtenir_dossier_sav_plan,
    obtenir_dossier_savbdd,
    parametres_locaux_par_defaut,
    verifier_cle_usb_connectee,
)
from modules.liasse.pdf_core import charger_image
from modules.utilisateurs.utilisateurs_data import est_administrateur
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import afficher_message_bas, safe_addstr, saisir_texte_utf8
from utils.explorateur import selectionner_fichier


def _afficher_popup_info(stdscr, titre: str, lignes: list[tuple[str, int]]) -> None:
    """Affiche un pop-up centré multi-lignes avec attente d'une touche."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    h_pop = min(max(9, len(lignes) + 6), max(9, h_s - 4))
    w_pop = min(
        max(60, max((len(t) for t, _ in lignes), default=40) + 8),
        max(42, w_s - 6),
    )
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.clear()
    win.box()
    safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(3) | curses.A_BOLD)

    max_lignes = h_pop - 4
    for idx, (texte, attr) in enumerate(lignes[:max_lignes]):
        safe_addstr(win, 2 + idx, 3, texte[: max(1, w_pop - 6)], attr)

    safe_addstr(win, h_pop - 1, 3, " Pressez une touche pour fermer ", curses.A_DIM)
    stdscr.refresh()
    win.refresh()
    stdscr.getch()


def _selectionner_volume_usb_popup(stdscr) -> dict | None:
    """Affiche les volumes amovibles montés et laisse l'utilisateur choisir sa clé USB."""
    volumes = lister_volumes_usb_montes()
    if not volumes:
        _afficher_popup_info(
            stdscr,
            "AUCUNE CLÉ USB DÉTECTÉE",
            [
                ("Aucun support amovible monté n'a été détecté.", curses.color_pair(4) | curses.A_BOLD),
                ("", curses.color_pair(1)),
                ("Vérifiez que votre clé USB est bien branchée et montée", curses.color_pair(1)),
                ("(ex. /run/media/... ou /media/...) puis réessayez [U].", curses.color_pair(1)),
            ],
        )
        return None

    idx_sel = 0
    h_s, w_s = stdscr.getmaxyx()
    h_pop = min(len(volumes) + 7, max(11, h_s - 6))
    w_pop = min(84, max(54, w_s - 6))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)
    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.keypad(True)

    scroll = 0
    max_vis = h_pop - 5

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " ASSOCIER UNE CLÉ USB DE SAUVEGARDE ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            1,
            3,
            "Choisissez le volume à autoriser (UUID + fichier marqueur) :",
            curses.A_DIM,
        )

        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_vis:
            scroll = idx_sel - max_vis + 1

        for i in range(scroll, min(len(volumes), scroll + max_vis)):
            vol = volumes[i]
            y_row = 3 + (i - scroll)
            est_sel = i == idx_sel
            etat = "RW" if vol["accessible"] else "RO"
            ligne = (
                f"{'> ' if est_sel else '  '}"
                f"{vol['label']}  [{etat} | {vol['fstype']}]  "
                f"UUID:{vol['uuid']}  ({vol['point_montage']})"
            )
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else (curses.color_pair(1) if vol["accessible"] else curses.color_pair(5))
            )
            safe_addstr(win, y_row, 2, ligne[: max(1, w_pop - 4)], attr)

        safe_addstr(
            win,
            h_pop - 1,
            3,
            " [↑/↓] Choisir   [Entrée] Associer   [Échap/Q] Annuler ",
            curses.A_DIM,
        )
        stdscr.refresh()
        win.refresh()

        key = win.getch()
        if key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(volumes) - 1:
            idx_sel += 1
        elif key in (10, 13):
            return volumes[idx_sel]
        elif key in (27, ord("q"), ord("Q")):
            return None


def _editer_champ_texte(
    stdscr,
    titre: str,
    invite: str,
    valeur_actuelle: str,
    aide: str = "",
    max_len: int = 120,
) -> str | None:
    """Popup de saisie UTF-8 d'un champ texte. Retourne None si annulé."""
    h_s, w_s = stdscr.getmaxyx()
    h_pop = 9 if aide else 7
    w_pop = min(78, max(48, w_s - 6))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.clear()
    win.box()
    safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(3) | curses.A_BOLD)
    safe_addstr(win, 2, 3, invite[: max(1, w_pop - 6)], curses.color_pair(1))
    if aide:
        safe_addstr(win, 4, 3, aide[: max(1, w_pop - 6)], curses.A_DIM)

    y_saisie = 6 if aide else 4
    safe_addstr(win, y_saisie, 3, "> ", curses.color_pair(4) | curses.A_BOLD)
    stdscr.refresh()
    win.refresh()

    largeur_champ = max(12, min(max_len, w_pop - 8))
    return saisir_texte_utf8(
        win,
        y_saisie,
        5,
        largeur_champ,
        valeur_init=valeur_actuelle,
        retourner_none_si_echap=True,
    )


def _confirmer_popup(stdscr, titre: str, message: str) -> bool:
    """Demande une confirmation Oui/Non dans un pop-up centré."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = 8, min(72, max(46, len(message) + 8))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)
    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)

    while True:
        win.clear()
        win.box()
        safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(4) | curses.A_BOLD)
        safe_addstr(win, 2, 3, message[: max(1, w_pop - 6)], curses.color_pair(1))
        safe_addstr(
            win,
            5,
            3,
            "[O] Oui      [N] Non / Annuler",
            curses.color_pair(3) | curses.A_BOLD,
        )
        stdscr.refresh()
        win.refresh()
        k = stdscr.getch()
        if k in (ord("o"), ord("O")):
            return True
        if k in (ord("n"), ord("N"), 27):
            return False


def _construire_items_parametres(config: dict) -> list[tuple[str, str, str]]:
    """Construit la liste des lignes éditables : (cle, libelle, valeur_affichee)."""
    perim_usb = config.get("usb_perimetre", "SAVBDD")
    label_usb = config.get("usb_label") or config.get("usb_uuid") or "(non associée)"
    return [
        (
            "nom_environnement",
            "Environnement du poste (PROD/TEST/DEV)",
            config.get("nom_environnement") or ENVIRONNEMENT_DEFAUT,
        ),
        (
            "auto_login_admin",
            "Connexion auto en admin (DEV/TEST)",
            "OUI" if config.get("auto_login_admin", False) else "NON",
        ),
        (
            "dossier_savbdd",
            "Dossier sauvegardes BDD",
            str(config.get("dossier_savbdd", "SAVBDD")),
        ),
        (
            "dossier_sav_cloture",
            "Dossier archives de clôture",
            str(config.get("dossier_sav_cloture", "SAV_Cloture")),
        ),
        (
            "dossier_sav_plan",
            "Dossier exports plan de comptes",
            str(config.get("dossier_sav_plan", "SAV_PlanCompte")),
        ),
        (
            "dossier_exports_analyse",
            "Dossier exports d'analyse & budget",
            str(config.get("dossier_exports_analyse", "Exports_Analyse")),
        ),
        (
            "dossier_imports_defaut",
            "Dossier par défaut imports OFX/CSV",
            config.get("dossier_imports_defaut") or "(racine du projet)",
        ),
        (
            "retention_nb_fichiers",
            "Rétention locale : fichiers protégés",
            f"{config.get('retention_nb_fichiers', 10)} fichier(s) min.",
        ),
        (
            "retention_jours",
            "Rétention locale : durée avant purge",
            f"{config.get('retention_jours', 15)} jour(s)",
        ),
        (
            "sauvegarde_auto_fermeture",
            "Sauvegarde locale auto à la fermeture",
            "OUI" if config.get("sauvegarde_auto_fermeture", True) else "NON",
        ),
        (
            "usb_actif",
            f"Double sauvegarde clé USB [{label_usb}]",
            "ACTIVE" if config.get("usb_actif") else "INACTIVE",
        ),
        (
            "usb_auto_fermeture",
            "Copie clé USB auto à la fermeture",
            "OUI" if config.get("usb_auto_fermeture", True) else "NON",
        ),
        (
            "usb_sous_dossier",
            "Sous-dossier cible sur la clé USB",
            str(config.get("usb_sous_dossier", "COMDE_SAV")),
        ),
        (
            "usb_perimetre",
            "Périmètre de copie sur la clé USB",
            f"{perim_usb} — {LIBELLES_PERIMETRES_USB.get(perim_usb, perim_usb)}",
        ),
        (
            "liasse_entite",
            "Liasse PDF : Nom de l'entité",
            str(config.get("liasse_entite", "Comptabilité Personnelle") or "Comptabilité Personnelle"),
        ),
        (
            "liasse_dirigeant",
            "Liasse PDF : Nom du dirigeant",
            config.get("liasse_dirigeant") or "(non renseigné)",
        ),
        (
            "liasse_directeur_financier",
            "Liasse PDF : Nom du directeur financier",
            config.get("liasse_directeur_financier") or "(non renseigné)",
        ),
        (
            "liasse_logo_entite",
            "Liasse PDF : Logo de l'entité (PNG/JPEG)",
            config.get("liasse_logo_entite") or "(aucun — [Entrée] parcourir, [Suppr] retirer)",
        ),
        (
            "retention_liasses_intermediaires",
            "Liasse PDF : Intermédiaires conservés",
            (
                "Illimité (0)"
                if int(config.get("retention_liasses_intermediaires", RETENTION_LIASSES_DEFAUT)) == 0
                else f"{int(config.get('retention_liasses_intermediaires', RETENTION_LIASSES_DEFAUT))} dernier(s) fichier(s)"
            ),
        ),
    ]


def _dossiers_locaux_ont_change(ancien: dict, nouveau: dict) -> bool:
    """Indique si au moins un dossier local a été renommé ou déplacé."""
    cles = (
        "dossier_savbdd",
        "dossier_sav_cloture",
        "dossier_sav_plan",
        "dossier_exports_analyse",
    )
    return any(str(ancien.get(c, "")) != str(nouveau.get(c, "")) for c in cles)


def afficher_configuration_parametres_locaux(stdscr, draw_header_fn) -> None:
    """Écran principal de configuration des paramètres locaux, dossiers et clé USB (Menu 7.2)."""
    curses.curs_set(0)
    config_enregistree = charger_parametres_locaux()
    config = dict(config_enregistree)
    modifie = False
    idx_sel = 0
    scroll = 0
    msg_bas = ""
    est_err_bas = False

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "PRM", "CONFIGURATION : PARAMÈTRES LOCAUX, DOSSIERS & CLÉ USB"
        )

        # --- Bloc 1 : État synthétique & clé USB ---
        y_etat = 4
        h_etat = 7
        if h >= 18 and w >= 50:
            win_etat = stdscr.subwin(h_etat, w - 4, y_etat, 2)
            win_etat.box()
            safe_addstr(
                win_etat,
                0,
                2,
                " ÉTAT DES DOSSIERS & CLÉ USB ",
                curses.color_pair(3) | curses.A_BOLD,
            )

            chemin_sav = obtenir_dossier_savbdd(config)
            chemin_imp = obtenir_dossier_imports_defaut(config)
            safe_addstr(win_etat, 1, 3, "Dossier SAVBDD    : ", curses.color_pair(3))
            safe_addstr(
                win_etat,
                1,
                23,
                chemin_sav[: max(1, w - 28)],
                curses.color_pair(1),
            )

            safe_addstr(win_etat, 2, 3, "Imports OFX / CSV : ", curses.color_pair(3))
            safe_addstr(
                win_etat,
                2,
                23,
                chemin_imp[: max(1, w - 28)],
                curses.color_pair(1),
            )

            if config.get("usb_uuid") and config.get("usb_token"):
                reconnue, msg_usb, _ = verifier_cle_usb_connectee(config)
                attr_usb = (
                    curses.color_pair(2) | curses.A_BOLD
                    if reconnue
                    else curses.color_pair(4)
                )
            else:
                msg_usb = "Aucune clé USB associée (touche [U] pour associer)"
                attr_usb = curses.A_DIM

            safe_addstr(win_etat, 3, 3, "Clé USB associée  : ", curses.color_pair(3))
            safe_addstr(win_etat, 3, 23, msg_usb[: max(1, w - 28)], attr_usb)

            statut_usb = config.get("usb_dernier_statut", "JAMAIS")
            date_usb = config.get("usb_derniere_synchro", "")
            detail_usb = config.get("usb_dernier_message", "")
            resume_usb = f"[{statut_usb}] {date_usb} — {detail_usb}" if date_usb else f"[{statut_usb}] {detail_usb}"
            attr_stat = (
                curses.color_pair(2)
                if statut_usb == "OK"
                else (
                    curses.color_pair(5)
                    if statut_usb == "ERREUR"
                    else curses.color_pair(4)
                )
            )
            safe_addstr(win_etat, 4, 3, "Dernière copie USB: ", curses.color_pair(3))
            safe_addstr(win_etat, 4, 23, resume_usb[: max(1, w - 28)], attr_stat)

            autres = (
                f"Clôture: {obtenir_dossier_sav_cloture(config)} | "
                f"Plan: {obtenir_dossier_sav_plan(config)} | "
                f"Exports: {obtenir_dossier_exports_analyse(config)}"
            )
            safe_addstr(win_etat, 5, 3, autres[: max(1, w - 8)], curses.A_DIM)

        # --- Bloc 2 : Paramètres configurables ---
        items = _construire_items_parametres(config)
        y_cfg = y_etat + h_etat + 1 if h >= 18 else 4
        h_cfg = max(6, h - y_cfg - 3)
        max_vis = max(1, h_cfg - 2)

        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_vis:
            scroll = idx_sel - max_vis + 1

        if w >= 50:
            win_cfg = stdscr.subwin(h_cfg, w - 4, y_cfg, 2)
            win_cfg.box()
            titre_cfg = (
                " PARAMÈTRES LOCAUX (MODIFIÉ — [S] pour enregistrer) "
                if modifie
                else " PARAMÈTRES LOCAUX (config/parametres_locaux.xml) "
            )
            safe_addstr(
                win_cfg,
                0,
                2,
                titre_cfg[: max(1, w - 8)],
                (curses.color_pair(4) if modifie else curses.color_pair(3)) | curses.A_BOLD,
            )

            col_val = min(44, max(30, w // 2))
            for i in range(scroll, min(len(items), scroll + max_vis)):
                cle, libelle, val_aff = items[i]
                y_row = 1 + (i - scroll)
                est_sel = i == idx_sel
                prefixe = "> " if est_sel else "  "
                ligne_gauche = f"{prefixe}{libelle}"
                if est_sel:
                    attr_ligne = curses.color_pair(2) | curses.A_BOLD
                    texte_complet = f"{ligne_gauche:<{col_val}} : {val_aff}"
                    safe_addstr(
                        win_cfg, y_row, 2, texte_complet[: max(1, w - 8)], attr_ligne
                    )
                else:
                    safe_addstr(
                        win_cfg,
                        y_row,
                        2,
                        ligne_gauche[: max(1, col_val - 1)],
                        curses.color_pair(1),
                    )
                    attr_val = (
                        curses.color_pair(2) | curses.A_BOLD
                        if val_aff in ("ACTIVE", "OUI")
                        else (
                            curses.color_pair(4)
                            if val_aff in ("INACTIVE", "NON")
                            else curses.color_pair(1)
                        )
                    )
                    safe_addstr(
                        win_cfg,
                        y_row,
                        col_val + 2,
                        f": {val_aff}"[: max(1, w - col_val - 7)],
                        attr_val,
                    )

        # --- Barre de statut & raccourcis ---
        if msg_bas:
            afficher_message_bas(stdscr, msg_bas, est_erreur=est_err_bas)

        pied = (
            " [↑/↓] Naviguer  [Entrée] Modifier  [S] Enregistrer  "
            "[U] Associer USB  [D] Dissocier  [T] Tester USB  "
            "[B] Sauvegarder  [R] Défaut  [F1] Aide  [Q] Retour "
        )
        safe_addstr(stdscr, h - 1, 0, pied[: max(1, w - 1)], curses.A_REVERSE)
        stdscr.refresh()

        key = stdscr.getch()
        msg_bas = ""
        est_err_bas = False

        if key == curses.KEY_F1:
            afficher_guide_utilisateur(stdscr, draw_header_fn)
            continue

        if key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
            continue
        if key == curses.KEY_DOWN and idx_sel < len(items) - 1:
            idx_sel += 1
            continue

        if key in (curses.KEY_DC, curses.KEY_BACKSPACE, 127, 8):
            if items[idx_sel][0] == "liasse_logo_entite" and config.get("liasse_logo_entite"):
                config["liasse_logo_entite"] = ""
                modifie = True
                msg_bas = "Logo de l'entité retiré — appuyez sur [S] pour enregistrer."
                est_err_bas = False
            continue

        if key in (ord("q"), ord("Q"), 27):
            if modifie:
                if not _confirmer_popup(
                    stdscr,
                    "MODIFICATIONS NON ENREGISTRÉES",
                    "Quitter sans enregistrer vos modifications ?",
                ):
                    continue
            return

        if key in (10, 13):
            cle_act = items[idx_sel][0]
            if cle_act == "nom_environnement":
                env_actuel = str(
                    config.get("nom_environnement") or ENVIRONNEMENT_DEFAUT
                ).upper()
                idx_env = (
                    ENVIRONNEMENTS_VALIDES.index(env_actuel)
                    if env_actuel in ENVIRONNEMENTS_VALIDES
                    else 0
                )
                nouvel_env = ENVIRONNEMENTS_VALIDES[
                    (idx_env + 1) % len(ENVIRONNEMENTS_VALIDES)
                ]
                config["nom_environnement"] = nouvel_env
                if not environnement_autorise_auto_login(nouvel_env):
                    config["auto_login_admin"] = False
                modifie = True

            elif cle_act == "auto_login_admin":
                if not est_administrateur():
                    msg_bas = "Option réservée au compte 'admin'."
                    est_err_bas = True
                elif not config.get("auto_login_admin", False) and not environnement_autorise_auto_login(
                    config.get("nom_environnement", "")
                ):
                    msg_bas = "Définissez d'abord l'étiquette d'environnement sur DEV ou TEST."
                    est_err_bas = True
                else:
                    config["auto_login_admin"] = not config.get("auto_login_admin", False)
                    modifie = True

            elif cle_act in (
                "dossier_savbdd",
                "dossier_sav_cloture",
                "dossier_sav_plan",
                "dossier_exports_analyse",
            ):
                nv = _editer_champ_texte(
                    stdscr,
                    items[idx_sel][1].upper(),
                    "Nom dans data/ (ex. SAVBDD) ou chemin absolu (ex. ~/Backups/COMDE) :",
                    str(config.get(cle_act, "")),
                    aide="Les anciens fichiers restent intacts dans l'ancien dossier.",
                )
                if nv is not None and nv.strip():
                    config[cle_act] = nv.strip()
                    modifie = True

            elif cle_act == "dossier_imports_defaut":
                nv = _editer_champ_texte(
                    stdscr,
                    "DOSSIER IMPORTS PAR DÉFAUT (OFX / CSV)",
                    "Chemin de départ de l'explorateur (vide = racine du projet) :",
                    str(config.get("dossier_imports_defaut", "")),
                    aide="Exemple : ~/Téléchargements ou /home/utilisateur/Banque",
                )
                if nv is not None:
                    config["dossier_imports_defaut"] = nv.strip()
                    modifie = True

            elif cle_act in (
                "liasse_entite",
                "liasse_dirigeant",
                "liasse_directeur_financier",
            ):
                lib_invite = {
                    "liasse_entite": "Nom de l'entité affiché en page de garde de la liasse PDF :",
                    "liasse_dirigeant": "Nom du dirigeant (bloc signature de la liasse PDF) :",
                    "liasse_directeur_financier": "Nom du directeur financier (bloc signature de la liasse PDF) :",
                }[cle_act]
                nv = _editer_champ_texte(
                    stdscr,
                    items[idx_sel][1].upper(),
                    lib_invite,
                    str(config.get(cle_act, "")),
                    aide="Modifiable à la volée, repris sur la page de garde PDF.",
                    max_len=80,
                )
                if nv is not None:
                    val_n = nv.strip()
                    if cle_act == "liasse_entite" and not val_n:
                        val_n = "Comptabilité Personnelle"
                    config[cle_act] = val_n
                    modifie = True

            elif cle_act == "liasse_logo_entite":
                chemin_sel = selectionner_fichier(
                    stdscr,
                    extensions_autorisees=(".png", ".jpg", ".jpeg"),
                    titre="SÉLECTION DU LOGO DE L'ENTITÉ (PNG / JPEG)",
                )
                if chemin_sel:
                    info_img = charger_image(chemin_sel)
                    if info_img is None:
                        msg_bas = "Image PNG/JPEG non supportée ou illisible (utilisez un PNG 8-bit ou JPEG standard)."
                        est_err_bas = True
                    else:
                        config["liasse_logo_entite"] = chemin_sel
                        modifie = True
                        msg_bas = (
                            f"Logo sélectionné ({info_img['width']}x{info_img['height']} px) — "
                            f"appuyez sur [S] pour enregistrer."
                        )
                        est_err_bas = False

            elif cle_act == "retention_liasses_intermediaires":
                nv = _editer_champ_texte(
                    stdscr,
                    "RÉTENTION DES LIASSES INTERMÉDIAIRES PDF",
                    f"Nombre de liasses intermédiaires conservées ({RETENTION_LIASSES_MIN}-{RETENTION_LIASSES_MAX}, 0 = illimité) :",
                    str(config.get("retention_liasses_intermediaires", RETENTION_LIASSES_DEFAUT)),
                    aide="Les liasses définitives de clôture (SAV_Cloture) ne sont jamais purgées.",
                    max_len=4,
                )
                if nv is not None:
                    try:
                        val_i = int(nv.strip())
                        if RETENTION_LIASSES_MIN <= val_i <= RETENTION_LIASSES_MAX:
                            config["retention_liasses_intermediaires"] = val_i
                            modifie = True
                        else:
                            msg_bas = f"Valeur attendue entre {RETENTION_LIASSES_MIN} et {RETENTION_LIASSES_MAX}."
                            est_err_bas = True
                    except ValueError:
                        msg_bas = "Veuillez saisir un nombre entier valide."
                        est_err_bas = True

            elif cle_act == "retention_nb_fichiers":
                nv = _editer_champ_texte(
                    stdscr,
                    "RÉTENTION LOCALE : FICHIERS PROTÉGÉS",
                    f"Nombre minimum de sauvegardes conservées ({RETENTION_FICHIERS_MIN}-{RETENTION_FICHIERS_MAX}) :",
                    str(config.get("retention_nb_fichiers", 10)),
                    max_len=5,
                )
                if nv is not None:
                    try:
                        val_i = int(nv.strip())
                        if RETENTION_FICHIERS_MIN <= val_i <= RETENTION_FICHIERS_MAX:
                            config["retention_nb_fichiers"] = val_i
                            modifie = True
                        else:
                            msg_bas = f"Valeur attendue entre {RETENTION_FICHIERS_MIN} et {RETENTION_FICHIERS_MAX}."
                            est_err_bas = True
                    except ValueError:
                        msg_bas = "Veuillez saisir un nombre entier valide."
                        est_err_bas = True

            elif cle_act == "retention_jours":
                nv = _editer_champ_texte(
                    stdscr,
                    "RÉTENTION LOCALE : DURÉE AVANT PURGE",
                    f"Âge maximum en jours au-delà du garde-fou ({RETENTION_JOURS_MIN}-{RETENTION_JOURS_MAX}) :",
                    str(config.get("retention_jours", 15)),
                    max_len=5,
                )
                if nv is not None:
                    try:
                        val_i = int(nv.strip())
                        if RETENTION_JOURS_MIN <= val_i <= RETENTION_JOURS_MAX:
                            config["retention_jours"] = val_i
                            modifie = True
                        else:
                            msg_bas = f"Valeur attendue entre {RETENTION_JOURS_MIN} et {RETENTION_JOURS_MAX} jours."
                            est_err_bas = True
                    except ValueError:
                        msg_bas = "Veuillez saisir un nombre entier valide."
                        est_err_bas = True

            elif cle_act == "sauvegarde_auto_fermeture":
                config["sauvegarde_auto_fermeture"] = not config.get(
                    "sauvegarde_auto_fermeture", True
                )
                modifie = True

            elif cle_act == "usb_actif":
                if not config.get("usb_actif") and not (
                    config.get("usb_uuid") and config.get("usb_token")
                ):
                    msg_bas = "Associez d'abord une clé USB avec la touche [U]."
                    est_err_bas = True
                else:
                    config["usb_actif"] = not config.get("usb_actif", False)
                    modifie = True

            elif cle_act == "usb_auto_fermeture":
                config["usb_auto_fermeture"] = not config.get("usb_auto_fermeture", True)
                modifie = True

            elif cle_act == "usb_sous_dossier":
                nv = _editer_champ_texte(
                    stdscr,
                    "SOUS-DOSSIER CIBLE SUR LA CLÉ USB",
                    "Chemin relatif sur la clé USB (ex. COMDE_SAV) :",
                    str(config.get("usb_sous_dossier", "COMDE_SAV")),
                    aide="Si vous changez ce dossier, réassociez la clé avec [U] pour y écrire le marqueur.",
                )
                if nv is not None and nv.strip():
                    config["usb_sous_dossier"] = nv.strip().strip("/")
                    modifie = True

            elif cle_act == "usb_perimetre":
                idx_p = PERIMETRES_USB_VALIDES.index(
                    config.get("usb_perimetre", "SAVBDD")
                )
                config["usb_perimetre"] = PERIMETRES_USB_VALIDES[
                    (idx_p + 1) % len(PERIMETRES_USB_VALIDES)
                ]
                modifie = True

        elif key in (ord("s"), ord("S")):
            changement_dossiers = _dossiers_locaux_ont_change(config_enregistree, config)
            ok_sav, msg_sav = enregistrer_parametres_locaux(config)
            if ok_sav:
                config_enregistree = charger_parametres_locaux()
                config = dict(config_enregistree)
                modifie = False
                if changement_dossiers:
                    msg_bas = "Enregistré. Les anciens fichiers restent conservés dans leur ancien dossier."
                else:
                    msg_bas = msg_sav
            else:
                msg_bas = msg_sav
                est_err_bas = True

        elif key in (ord("u"), ord("U")):
            vol = _selectionner_volume_usb_popup(stdscr)
            if vol is not None:
                if not vol["accessible"]:
                    msg_bas = f"Le volume '{vol['label']}' est en lecture seule."
                    est_err_bas = True
                else:
                    ok_ass, token, msg_ass = associer_cle_usb(
                        vol["point_montage"],
                        vol["uuid"],
                        vol["label"],
                        sous_dossier=config.get("usb_sous_dossier", "COMDE_SAV"),
                    )
                    if ok_ass:
                        config["usb_uuid"] = vol["uuid"]
                        config["usb_label"] = vol["label"]
                        config["usb_token"] = token
                        config["usb_actif"] = True
                        ok_enr, msg_enr = enregistrer_parametres_locaux(config)
                        if ok_enr:
                            config_enregistree = charger_parametres_locaux()
                            config = dict(config_enregistree)
                            modifie = False
                            msg_bas = f"{msg_ass} Configuration enregistrée."
                        else:
                            modifie = True
                            msg_bas = f"Clé associée mais erreur d'enregistrement : {msg_enr}"
                            est_err_bas = True
                    else:
                        msg_bas = msg_ass
                        est_err_bas = True

        elif key in (ord("d"), ord("D")):
            if not config.get("usb_uuid"):
                msg_bas = "Aucune clé USB n'est actuellement associée."
                est_err_bas = True
            elif _confirmer_popup(
                stdscr,
                "DISSOCIER LA CLÉ USB",
                f"Dissocier la clé '{config.get('usb_label') or config.get('usb_uuid')}' ?",
            ):
                config["usb_actif"] = False
                config["usb_uuid"] = ""
                config["usb_label"] = ""
                config["usb_token"] = ""
                ok_enr, msg_enr = enregistrer_parametres_locaux(config)
                if ok_enr:
                    config_enregistree = charger_parametres_locaux()
                    config = dict(config_enregistree)
                    modifie = False
                    msg_bas = "Clé USB dissociée et désactivée."
                else:
                    msg_bas = msg_enr
                    est_err_bas = True

        elif key in (ord("t"), ord("T")):
            reconnue, msg_t, pt = verifier_cle_usb_connectee(config)
            lignes = [
                (
                    msg_t,
                    (curses.color_pair(2) if reconnue else curses.color_pair(4))
                    | curses.A_BOLD,
                ),
                ("", curses.color_pair(1)),
                (f"UUID configuré : {config.get('usb_uuid') or '(aucun)'}", curses.color_pair(1)),
                (
                    f"Sous-dossier   : {config.get('usb_sous_dossier', 'COMDE_SAV')}",
                    curses.color_pair(1),
                ),
                (
                    f"Point montage  : {pt or '(non monté)'}",
                    curses.color_pair(1),
                ),
            ]
            _afficher_popup_info(stdscr, "TEST DE RECONNAISSANCE CLÉ USB", lignes)

        elif key in (ord("b"), ord("B")):
            if modifie:
                ok_enr, msg_enr = enregistrer_parametres_locaux(config)
                if not ok_enr:
                    msg_bas = msg_enr
                    est_err_bas = True
                    continue
                config_enregistree = charger_parametres_locaux()
                config = dict(config_enregistree)
                modifie = False

            loc_ok, loc_msg = sauvegarder_et_figer_hash()
            lignes = [
                (
                    f"Disque dur : {'OK' if loc_ok else 'ERREUR'} — {loc_msg}",
                    (curses.color_pair(2) if loc_ok else curses.color_pair(5))
                    | curses.A_BOLD,
                ),
            ]
            if loc_ok and config.get("usb_uuid") and config.get("usb_token"):
                u_ok, u_stat, u_msg = executer_sauvegarde_usb(cfg=config, forcer=True)
                attr_u = (
                    curses.color_pair(2)
                    if u_stat == "OK"
                    else (
                        curses.color_pair(4)
                        if u_stat == "ABSENTE"
                        else curses.color_pair(5)
                    )
                )
                lignes.append(("", curses.color_pair(1)))
                lignes.append((f"Clé USB    : [{u_stat}] {u_msg}", attr_u | curses.A_BOLD))
                config_enregistree = charger_parametres_locaux()
                config = dict(config_enregistree)
            else:
                lignes.append(("", curses.color_pair(1)))
                lignes.append(("Clé USB    : Non associée (ignorée).", curses.A_DIM))

            _afficher_popup_info(stdscr, "DOUBLE SAUVEGARDE LOCALE", lignes)

        elif key in (ord("r"), ord("R")):
            if _confirmer_popup(
                stdscr,
                "VALEURS PAR DÉFAUT",
                "Rétablir les dossiers et la rétention par défaut (10 fichiers / 15j) ?",
            ):
                defaut = parametres_locaux_par_defaut()
                for cle_reset in (
                    "dossier_savbdd",
                    "dossier_sav_cloture",
                    "dossier_sav_plan",
                    "dossier_exports_analyse",
                    "dossier_imports_defaut",
                    "retention_nb_fichiers",
                    "retention_jours",
                    "sauvegarde_auto_fermeture",
                ):
                    config[cle_reset] = defaut[cle_reset]
                modifie = True
                msg_bas = "Valeurs par défaut chargées ([S] pour enregistrer)."
