"""Écran Curses de configuration de la sauvegarde locale et cloud via rclone (Menu 7.1, CFG)."""

import curses

from core.cloud_backup import (
    LIBELLES_MODES,
    LIBELLES_PERIMETRES,
    MODES_VALIDES,
    PERIMETRES_VALIDES,
    TIMEOUT_MAX,
    TIMEOUT_MIN,
    charger_config_cloud,
    construire_cible_distante,
    enregistrer_config_cloud,
    executer_sauvegarde_cloud,
    formater_taille_octets,
    lister_remotes_rclone,
    lister_sauvegardes_distantes,
    lister_sauvegardes_locales,
    rclone_est_installe,
    sauvegarder_local_et_cloud,
    tester_connexion_cloud,
)
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import afficher_message_bas, safe_addstr, saisir_texte_utf8


def _afficher_popup_info(stdscr, titre: str, lignes: list[tuple[str, int]]) -> None:
    """Affiche un pop-up centré multi-lignes avec attente d'une touche."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    h_pop = min(max(9, len(lignes) + 6), max(9, h_s - 4))
    w_pop = min(max(58, max((len(t) for t, _ in lignes), default=40) + 8), max(40, w_s - 6))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.clear()
    win.box()
    safe_addstr(win, 0, 2, f" {titre} ", curses.color_pair(3) | curses.A_BOLD)

    max_lignes = h_pop - 4
    for idx, (texte, attr) in enumerate(lignes[:max_lignes]):
        safe_addstr(win, 2 + idx, 3, texte[: max(1, w_pop - 6)], attr)

    safe_addstr(
        win,
        h_pop - 1,
        3,
        " Pressez une touche pour fermer ",
        curses.A_DIM,
    )
    stdscr.refresh()
    win.refresh()
    stdscr.getch()


def _afficher_popup_attente(stdscr, message: str) -> None:
    """Affiche un bandeau d'attente non bloquant pendant un appel réseau rclone."""
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = 5, min(max(len(message) + 8, 46), max(30, w_s - 4))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)
    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.clear()
    win.box()
    safe_addstr(win, 2, 3, message[: max(1, w_pop - 6)], curses.color_pair(4) | curses.A_BOLD)
    win.refresh()


def _selectionner_remote_popup(stdscr, remote_actuel: str) -> str | None:
    """Propose les remotes détectés par rclone ou une saisie libre. Retourne None si annulé."""
    ok_rem, remotes, _ = lister_remotes_rclone(timeout=8)
    if not ok_rem or not remotes:
        return "__SAISIE_MANUELLE__"

    options = list(remotes) + ["[Saisie manuelle d'un nom de remote]"]
    idx_sel = remotes.index(remote_actuel) if remote_actuel in remotes else 0

    h_s, w_s = stdscr.getmaxyx()
    h_pop = min(len(options) + 6, max(10, h_s - 6))
    w_pop = min(56, max(40, w_s - 8))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)
    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.keypad(True)

    scroll = 0
    max_vis = h_pop - 4

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " SÉLECTION DU REMOTE RCLONE ",
            curses.color_pair(3) | curses.A_BOLD,
        )

        if idx_sel < scroll:
            scroll = idx_sel
        elif idx_sel >= scroll + max_vis:
            scroll = idx_sel - max_vis + 1

        for i in range(scroll, min(len(options), scroll + max_vis)):
            y_row = 2 + (i - scroll)
            est_sel = i == idx_sel
            prefixe = "> " if est_sel else "  "
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else (
                    curses.color_pair(4)
                    if i == len(options) - 1
                    else curses.color_pair(1)
                )
            )
            safe_addstr(win, y_row, 2, f"{prefixe}{options[i]}"[: w_pop - 4], attr)

        safe_addstr(
            win,
            h_pop - 1,
            2,
            " [↑/↓] Choisir  [ENTRÉE] Valider  [ÉCHAP] Annuler ",
            curses.A_DIM,
        )
        win.refresh()

        key = win.getch()
        if key in (27, ord("q"), ord("Q")):
            return None
        elif key == curses.KEY_UP:
            idx_sel = (idx_sel - 1) % len(options)
        elif key == curses.KEY_DOWN:
            idx_sel = (idx_sel + 1) % len(options)
        elif key in (10, 13, curses.KEY_ENTER):
            if idx_sel == len(options) - 1:
                return "__SAISIE_MANUELLE__"
            return options[idx_sel]


def _afficher_popup_fichiers_cloud(stdscr, config: dict) -> None:
    """Interroge rclone lsjson et affiche la liste scrollable des sauvegardes distantes."""
    _afficher_popup_attente(stdscr, "Interrogation du cloud via rclone...")
    ok, fichiers, msg = lister_sauvegardes_distantes(config)

    if not ok:
        _afficher_popup_info(
            stdscr,
            "SAUVEGARDES DISTANTES (CLOUD)",
            [
                ("Impossible de récupérer la liste des sauvegardes :", curses.color_pair(5) | curses.A_BOLD),
                (msg, curses.color_pair(1)),
            ],
        )
        return

    h_s, w_s = stdscr.getmaxyx()
    h_pop = max(12, h_s - 6)
    w_pop = max(60, w_s - 8)
    win = curses.newwin(h_pop, w_pop, 3, 4)
    win.keypad(True)
    scroll = 0
    max_rows = h_pop - 6

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" SAUVEGARDES SUR LE CLOUD ({len(fichiers)}) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        safe_addstr(win, 2, 3, msg[: w_pop - 6], curses.color_pair(4))

        if not fichiers:
            safe_addstr(
                win,
                4,
                3,
                "Aucun fichier présent dans ce dossier distant.",
                curses.A_DIM,
            )
        else:
            col_nom = max(20, w_pop - 38)
            entete = f"{'FICHIER':<{col_nom}}  {'TAILLE':>10}  {'DATE MODIFICATION':<19}"
            safe_addstr(
                win,
                3,
                3,
                entete[: w_pop - 6],
                curses.color_pair(3) | curses.A_UNDERLINE,
            )
            for idx in range(scroll, min(len(fichiers), scroll + max_rows)):
                f = fichiers[idx]
                row_y = 4 + (idx - scroll)
                nom_aff = f["nom"][:col_nom]
                taille_aff = formater_taille_octets(f["taille"])
                date_aff = f["date_str"]
                ligne = f"{nom_aff:<{col_nom}}  {taille_aff:>10}  {date_aff:<19}"
                safe_addstr(win, row_y, 3, ligne[: w_pop - 6], curses.color_pair(1))

        safe_addstr(
            win,
            h_pop - 1,
            3,
            " [↑/↓] Défiler   [Q / ÉCHAP] Fermer ",
            curses.A_DIM,
        )
        win.refresh()

        key = win.getch()
        if key in (ord("q"), ord("Q"), 27):
            break
        elif key == curses.KEY_UP and scroll > 0:
            scroll -= 1
        elif key == curses.KEY_DOWN and scroll < max(0, len(fichiers) - max_rows):
            scroll += 1


def afficher_config_sauvegarde(stdscr, draw_header_fn) -> None:
    """Écran principal de configuration de la sauvegarde locale et cloud (rclone)."""
    curses.curs_set(0)
    stdscr.keypad(True)

    config = charger_config_cloud()
    rclone_ok, rclone_info = rclone_est_installe()
    idx_champ = 0
    message_bas = ""
    est_erreur = False

    champs_def = [
        ("actif", "Sauvegarde cloud active"),
        ("auto_fermeture", "Sauvegarde cloud auto à la fermeture"),
        ("remote", "Nom du remote rclone"),
        ("dossier_distant", "Dossier distant sur le cloud"),
        ("perimetre", "Périmètre sauvegardé"),
        ("mode", "Mode de transfert rclone"),
        ("timeout_secondes", f"Timeout réseau ({TIMEOUT_MIN}-{TIMEOUT_MAX} s)"),
    ]

    while True:
        h, w = stdscr.getmaxyx()
        locales = lister_sauvegardes_locales()
        derniere_locale = (
            f"{locales[0]['nom']} ({locales[0]['date_str']})"
            if locales
            else "Aucune sauvegarde locale"
        )
        cible = construire_cible_distante(
            config.get("remote", ""), config.get("dossier_distant", "")
        )

        stdscr.clear()
        draw_header_fn(stdscr, "CFG", "SAUVEGARDE LOCALE & CLOUD (RCLONE)")

        # --- PANNEAU 1 : ÉTAT DU SYSTÈME ---
        h_etat = 7
        w_pan = max(50, w - 4)
        win_etat = stdscr.derwin(h_etat, w_pan, 4, 2) if h > 16 and w > 54 else None
        if win_etat:
            win_etat.box()
            safe_addstr(
                win_etat,
                0,
                2,
                " ÉTAT DU SYSTÈME & DES SAUVEGARDES ",
                curses.color_pair(3) | curses.A_BOLD,
            )
            attr_rclone = (
                curses.color_pair(6) | curses.A_BOLD
                if rclone_ok
                else curses.color_pair(5) | curses.A_BOLD
            )
            safe_addstr(win_etat, 1, 3, "Binaire rclone    : ", curses.color_pair(3))
            safe_addstr(win_etat, 1, 23, rclone_info[: w_pan - 26], attr_rclone)

            safe_addstr(win_etat, 2, 3, "Sauvegardes SAVBDD: ", curses.color_pair(3))
            safe_addstr(
                win_etat,
                2,
                23,
                f"{len(locales)} fichier(s) — Dernière : {derniere_locale}"[: w_pan - 26],
                curses.color_pair(1),
            )

            safe_addstr(win_etat, 3, 3, "Cible cloud       : ", curses.color_pair(3))
            safe_addstr(
                win_etat,
                3,
                23,
                (cible if cible else "(non configurée)")[: w_pan - 26],
                curses.color_pair(4) | curses.A_BOLD if cible else curses.A_DIM,
            )

            statut = config.get("dernier_statut", "JAMAIS")
            date_sync = config.get("derniere_synchro", "") or "-"
            attr_statut = (
                curses.color_pair(6) | curses.A_BOLD
                if statut == "OK"
                else (
                    curses.color_pair(5) | curses.A_BOLD
                    if statut == "ERREUR"
                    else curses.A_DIM
                )
            )
            safe_addstr(win_etat, 4, 3, "Dernière synchro  : ", curses.color_pair(3))
            safe_addstr(
                win_etat,
                4,
                23,
                f"[{statut}] {date_sync} — {config.get('dernier_message', '')}"[: w_pan - 26],
                attr_statut,
            )

            safe_addstr(
                win_etat,
                5,
                3,
                "Fichier config    : config/sauvegarde_cloud.xml",
                curses.A_DIM,
            )

        # --- PANNEAU 2 : PARAMÈTRES ÉDITABLES ---
        y_param = 12 if win_etat else 5
        h_param = max(10, h - y_param - 3)
        win_param = stdscr.derwin(h_param, w_pan, y_param, 2) if h > y_param + 5 else None

        valeurs_affichees = {
            "actif": "OUI (Activée)" if config.get("actif") else "NON (Désactivée)",
            "auto_fermeture": (
                "OUI (Envoi automatique en quittant)"
                if config.get("auto_fermeture")
                else "NON (Uniquement en manuel)"
            ),
            "remote": config.get("remote") or "(aucun — pressez ENTRÉE pour choisir)",
            "dossier_distant": config.get("dossier_distant") or "(racine du remote)",
            "perimetre": f"{config.get('perimetre')} — {LIBELLES_PERIMETRES.get(config.get('perimetre'), '')}",
            "mode": f"{config.get('mode')} — {LIBELLES_MODES.get(config.get('mode'), '')}",
            "timeout_secondes": f"{config.get('timeout_secondes', 30)} secondes",
        }

        if win_param:
            win_param.box()
            safe_addstr(
                win_param,
                0,
                2,
                " PARAMÈTRES CLOUD RCLONE (ENTRÉE / M POUR MODIFIER) ",
                curses.color_pair(3) | curses.A_BOLD,
            )

            col_val = 42
            for idx, (cle, libelle) in enumerate(champs_def):
                row_y = 2 + idx
                if row_y >= h_param - 1:
                    break
                est_sel = idx == idx_champ
                prefixe = "> " if est_sel else "  "
                attr_lbl = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else curses.color_pair(1)
                )
                attr_val = (
                    curses.color_pair(2) | curses.A_BOLD
                    if est_sel
                    else (
                        curses.color_pair(6) | curses.A_BOLD
                        if cle == "actif" and config.get("actif")
                        else curses.color_pair(4)
                    )
                )
                safe_addstr(win_param, row_y, 2, f"{prefixe}{libelle:<36} :", attr_lbl)
                safe_addstr(
                    win_param,
                    row_y,
                    col_val,
                    f" {valeurs_affichees[cle]} "[: max(10, w_pan - col_val - 2)],
                    attr_val,
                )

            if h_param > len(champs_def) + 3:
                safe_addstr(
                    win_param,
                    h_param - 2,
                    3,
                    "Astuce : configurez votre remote une fois dans un terminal via `rclone config`.",
                    curses.A_DIM,
                )

        # --- PIED DE PAGE ---
        if message_bas:
            attr_msg = (
                curses.color_pair(5) | curses.A_BOLD
                if est_erreur
                else curses.color_pair(2) | curses.A_BOLD
            )
            safe_addstr(stdscr, h - 3, 2, f" {message_bas} "[: max(10, w - 4)], attr_msg)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Naviguer  [ENTRÉE/M] Modifier  [T] Tester rclone  [S] Sauvegarder maintenant  [L] Lister cloud  [F1] Aide  [Q] Retour ",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        message_bas = ""
        est_erreur = False

        if key in (ord("q"), ord("Q"), 27):
            break
        elif key in (curses.KEY_F1, ord("?"), 265):
            afficher_guide_utilisateur(stdscr, draw_header_fn)
            continue
        elif key == curses.KEY_UP:
            idx_champ = (idx_champ - 1) % len(champs_def)
        elif key == curses.KEY_DOWN:
            idx_champ = (idx_champ + 1) % len(champs_def)
        elif key in (ord("t"), ord("T")):
            _afficher_popup_attente(stdscr, "Test de connexion rclone en cours...")
            rclone_ok, rclone_info = rclone_est_installe()
            ok_test, msg_test = tester_connexion_cloud(config)
            _afficher_popup_info(
                stdscr,
                "TEST DE CONNEXION RCLONE",
                [
                    (
                        "STATUT : SUCCÈS" if ok_test else "STATUT : ÉCHEC",
                        (curses.color_pair(6) if ok_test else curses.color_pair(5))
                        | curses.A_BOLD,
                    ),
                    ("", curses.color_pair(1)),
                    (msg_test, curses.color_pair(1)),
                ],
            )
        elif key in (ord("s"), ord("S")):
            _afficher_popup_attente(stdscr, "Sauvegarde locale + transfert cloud (rclone)...")
            res = sauvegarder_local_et_cloud(forcer_cloud=bool(config.get("remote")))
            config = charger_config_cloud()
            lignes_res = [
                (
                    f"Local : {'OK' if res['local_ok'] else 'ÉCHEC'} — {res['local_msg']}",
                    (curses.color_pair(6) if res["local_ok"] else curses.color_pair(5))
                    | curses.A_BOLD,
                )
            ]
            if res["cloud_execute"]:
                lignes_res.append(
                    (
                        f"Cloud : {'OK' if res['cloud_ok'] else 'ÉCHEC'} — {res['cloud_msg']}",
                        (curses.color_pair(6) if res["cloud_ok"] else curses.color_pair(5))
                        | curses.A_BOLD,
                    )
                )
            else:
                lignes_res.append(
                    (
                        "Cloud : non exécuté (aucun remote rclone renseigné).",
                        curses.color_pair(4),
                    )
                )
            _afficher_popup_info(stdscr, "RÉSULTAT DE LA SAUVEGARDE", lignes_res)
        elif key in (ord("l"), ord("L")):
            _afficher_popup_fichiers_cloud(stdscr, config)
        elif key in (10, 13, curses.KEY_ENTER, ord(" "), ord("m"), ord("M")):
            cle = champs_def[idx_champ][0]
            nouvelle_cfg = dict(config)

            if cle == "actif":
                nouvelle_cfg["actif"] = not bool(config.get("actif"))
            elif cle == "auto_fermeture":
                nouvelle_cfg["auto_fermeture"] = not bool(config.get("auto_fermeture"))
            elif cle == "perimetre":
                idx_p = PERIMETRES_VALIDES.index(config.get("perimetre", "SAVBDD"))
                nouvelle_cfg["perimetre"] = PERIMETRES_VALIDES[
                    (idx_p + 1) % len(PERIMETRES_VALIDES)
                ]
            elif cle == "mode":
                idx_m = MODES_VALIDES.index(config.get("mode", "copy"))
                nouvelle_cfg["mode"] = MODES_VALIDES[(idx_m + 1) % len(MODES_VALIDES)]
            elif cle == "remote":
                choix = _selectionner_remote_popup(stdscr, config.get("remote", ""))
                if choix is None:
                    continue
                if choix == "__SAISIE_MANUELLE__":
                    y_saisie = (y_param + 2 + idx_champ) if win_param else h - 4
                    x_saisie = 44 if win_param else 4
                    saisie = saisir_texte_utf8(
                        stdscr,
                        y_saisie,
                        x_saisie,
                        min(35, max(12, w - x_saisie - 4)),
                        valeur_init=config.get("remote", ""),
                        retourner_none_si_echap=True,
                    )
                    curses.curs_set(0)
                    if saisie is None:
                        continue
                    nouvelle_cfg["remote"] = saisie.strip().rstrip(":")
                else:
                    nouvelle_cfg["remote"] = choix
            elif cle == "dossier_distant":
                y_saisie = (y_param + 2 + idx_champ) if win_param else h - 4
                x_saisie = 44 if win_param else 4
                saisie = saisir_texte_utf8(
                    stdscr,
                    y_saisie,
                    x_saisie,
                    min(45, max(15, w - x_saisie - 4)),
                    valeur_init=config.get("dossier_distant", ""),
                    retourner_none_si_echap=True,
                )
                curses.curs_set(0)
                if saisie is None:
                    continue
                nouvelle_cfg["dossier_distant"] = saisie.strip().strip("/")
            elif cle == "timeout_secondes":
                y_saisie = (y_param + 2 + idx_champ) if win_param else h - 4
                x_saisie = 44 if win_param else 4
                saisie = saisir_texte_utf8(
                    stdscr,
                    y_saisie,
                    x_saisie,
                    6,
                    valeur_init=str(config.get("timeout_secondes", 30)),
                    filtre_chars="0123456789",
                    retourner_none_si_echap=True,
                )
                curses.curs_set(0)
                if saisie is None:
                    continue
                if not saisie.strip().isdigit():
                    message_bas = "Timeout invalide : veuillez saisir un nombre entier."
                    est_erreur = True
                    continue
                nouvelle_cfg["timeout_secondes"] = int(saisie.strip())

            ok_save, msg_save = enregistrer_config_cloud(nouvelle_cfg)
            if ok_save:
                config = charger_config_cloud()
                message_bas = msg_save
                est_erreur = False
            else:
                message_bas = msg_save
                est_erreur = True
