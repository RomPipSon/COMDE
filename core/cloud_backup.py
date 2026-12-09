"""Gestion de la sauvegarde cloud via rclone (configuration XML, exécution et diagnostic).

Ce module complète la sauvegarde locale (core/bdd_security.py) sans jamais la bloquer :
en cas d'absence de rclone, d'erreur réseau ou de timeout, la sauvegarde locale reste valide.
"""

from datetime import datetime
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import core.bdd as bdd
import core.bdd_security as bdd_security

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_CLOUD_XML = os.path.join(BASE_DIR, "config", "sauvegarde_cloud.xml")

PERIMETRES_VALIDES = ("SAVBDD", "DERNIER_FICHIER", "TOUT_DATA")
MODES_VALIDES = ("copy", "sync")

LIBELLES_PERIMETRES = {
    "SAVBDD": "Dossier SAVBDD (historique local 10 fichiers / 15j)",
    "DERNIER_FICHIER": "Dernier fichier .db uniquement (toujours en mode copy)",
    "TOUT_DATA": "Tout data/ (SAVBDD + Clôtures + Plan + Analyse + Référentiels)",
}

LIBELLES_MODES = {
    "copy": "copy (ajoute les nouveaux fichiers sans rien supprimer sur le cloud)",
    "sync": "sync (miroir exact : supprime aussi sur le cloud ce qui est purgé en local)",
}

TIMEOUT_MIN = 5
TIMEOUT_MAX = 600

_REGEX_REMOTE = re.compile(r"^[A-Za-z0-9._\-]+$")


def config_cloud_par_defaut() -> dict:
    """Retourne une configuration cloud par défaut propre et sécurisée (SAVBDD + sync)."""
    return {
        "actif": False,
        "auto_fermeture": True,
        "remote": "",
        "dossier_distant": "ComptaPerso/SAVBDD",
        "perimetre": "SAVBDD",
        "mode": "sync",
        "timeout_secondes": 30,
        "derniere_synchro": "",
        "dernier_statut": "JAMAIS",
        "dernier_message": "Aucune sauvegarde cloud exécutée.",
    }


def _tracer_audit_sauvegarde(action: str, detail: str) -> None:
    """Enregistre une entrée d'audit (lettre S) sans jamais interrompre la sauvegarde."""
    try:
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit("SAUVEGARDE", action, detail)
    except Exception:
        pass


def charger_config_cloud(chemin_xml: str | None = None) -> dict:
    """Charge la configuration depuis config/sauvegarde_cloud.xml (valeurs par défaut si absent)."""
    cfg = config_cloud_par_defaut()
    cible = chemin_xml if chemin_xml is not None else CONFIG_CLOUD_XML

    if not os.path.exists(cible):
        return cfg

    try:
        tree = ET.parse(cible)
        racine = tree.getroot()
        if racine.tag != "sauvegarde_cloud":
            return cfg

        def _lire_texte(tag: str, defaut: str = "") -> str:
            elem = racine.find(tag)
            if elem is None or elem.text is None:
                return defaut
            return elem.text.strip()

        cfg["actif"] = _lire_texte("actif", "0") in ("1", "true", "True", "oui", "OUI")
        cfg["auto_fermeture"] = _lire_texte("auto_fermeture", "1") in (
            "1",
            "true",
            "True",
            "oui",
            "OUI",
        )
        cfg["remote"] = _lire_texte("remote", "").rstrip(":").strip()
        cfg["dossier_distant"] = _lire_texte("dossier_distant", "ComptaPerso/SAVBDD")

        perim = _lire_texte("perimetre", "SAVBDD").upper()
        cfg["perimetre"] = perim if perim in PERIMETRES_VALIDES else "SAVBDD"

        mode = _lire_texte("mode", "sync").lower()
        cfg["mode"] = mode if mode in MODES_VALIDES else "sync"

        try:
            timeout = int(_lire_texte("timeout_secondes", "30"))
            cfg["timeout_secondes"] = max(TIMEOUT_MIN, min(TIMEOUT_MAX, timeout))
        except ValueError:
            cfg["timeout_secondes"] = 30

        cfg["derniere_synchro"] = _lire_texte("derniere_synchro", "")
        statut = _lire_texte("dernier_statut", "JAMAIS").upper()
        cfg["dernier_statut"] = statut if statut in ("JAMAIS", "OK", "ERREUR") else "JAMAIS"
        cfg["dernier_message"] = _lire_texte(
            "dernier_message", "Aucune sauvegarde cloud exécutée."
        )
    except Exception:
        return config_cloud_par_defaut()

    return cfg


def valider_config_cloud(config: dict) -> tuple[bool, str]:
    """Valide la cohérence et la sécurité des paramètres de sauvegarde cloud."""
    remote = str(config.get("remote", "") or "").strip().rstrip(":")
    if remote and not _REGEX_REMOTE.match(remote):
        return (
            False,
            "Nom de remote invalide (utilisez uniquement lettres, chiffres, '.', '_' ou '-').",
        )

    if bool(config.get("actif", False)) and not remote:
        return False, "Veuillez renseigner un nom de remote rclone avant d'activer le cloud."

    dossier = str(config.get("dossier_distant", "") or "").strip()
    if ".." in dossier.split("/"):
        return False, "Le dossier distant ne peut pas contenir '..'."

    perimetre = str(config.get("perimetre", "SAVBDD") or "").strip().upper()
    if perimetre not in PERIMETRES_VALIDES:
        return False, f"Périmètre invalide : {perimetre}."

    mode = str(config.get("mode", "sync") or "").strip().lower()
    if mode not in MODES_VALIDES:
        return False, f"Mode rclone invalide : {mode}."

    try:
        timeout = int(config.get("timeout_secondes", 30))
    except (TypeError, ValueError):
        return False, "Le timeout doit être un entier (en secondes)."

    if timeout < TIMEOUT_MIN or timeout > TIMEOUT_MAX:
        return (
            False,
            f"Le timeout doit être compris entre {TIMEOUT_MIN} et {TIMEOUT_MAX} secondes.",
        )

    return True, "Configuration valide."


def enregistrer_config_cloud(
    config: dict,
    chemin_xml: str | None = None,
    tracer_audit: bool = True,
) -> tuple[bool, str]:
    """Valide et enregistre la configuration cloud de manière atomique dans le XML."""
    ok_val, msg_val = valider_config_cloud(config)
    if not ok_val:
        return False, msg_val

    cible = chemin_xml if chemin_xml is not None else CONFIG_CLOUD_XML
    dossier_parent = os.path.dirname(cible)
    if dossier_parent:
        os.makedirs(dossier_parent, exist_ok=True)

    racine = ET.Element("sauvegarde_cloud")

    champs = [
        ("actif", "1" if config.get("actif") else "0"),
        ("auto_fermeture", "1" if config.get("auto_fermeture", True) else "0"),
        ("remote", str(config.get("remote", "") or "").strip().rstrip(":")),
        (
            "dossier_distant",
            str(config.get("dossier_distant", "") or "").strip().strip("/"),
        ),
        ("perimetre", str(config.get("perimetre", "SAVBDD")).strip().upper()),
        ("mode", str(config.get("mode", "sync")).strip().lower()),
        ("timeout_secondes", str(int(config.get("timeout_secondes", 30)))),
        ("derniere_synchro", str(config.get("derniere_synchro", "") or "").strip()),
        ("dernier_statut", str(config.get("dernier_statut", "JAMAIS") or "JAMAIS").strip().upper()),
        ("dernier_message", str(config.get("dernier_message", "") or "").strip()),
    ]

    for tag, valeur in champs:
        elem = ET.SubElement(racine, tag)
        elem.text = valeur

    ET.indent(racine, space="    ")
    arbre = ET.ElementTree(racine)

    tmp_path = f"{cible}.tmp"
    try:
        arbre.write(tmp_path, encoding="UTF-8", xml_declaration=True)
        os.replace(tmp_path, cible)
    except OSError as exc:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False, f"Impossible d'enregistrer la configuration : {exc}"

    if tracer_audit:
        etat = "ACTIF" if config.get("actif") else "INACTIF"
        _tracer_audit_sauvegarde(
            "CONFIG_CLOUD",
            f"Config rclone maj ({etat}, remote={champs[2][1] or '-'}, "
            f"perimetre={champs[4][1]}, mode={champs[5][1]})",
        )

    return True, "Configuration cloud enregistrée."


def construire_cible_distante(remote: str, dossier_distant: str) -> str:
    """Construit la cible rclone normalisée (ex. 'gdrive:ComptaPerso/SAVBDD')."""
    nom_remote = str(remote or "").strip().rstrip(":")
    dossier = str(dossier_distant or "").strip().strip("/")
    if not nom_remote:
        return ""
    return f"{nom_remote}:{dossier}" if dossier else f"{nom_remote}:"


def rclone_est_installe() -> tuple[bool, str]:
    """Vérifie la présence du binaire rclone et retourne sa version (1re ligne)."""
    chemin = shutil.which("rclone")
    if not chemin:
        return False, "rclone introuvable dans le PATH (installez-le via : sudo dnf install rclone)"

    try:
        proc = subprocess.run(
            ["rclone", "version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            premiere_ligne = (proc.stdout or "").strip().splitlines()
            version = premiere_ligne[0].strip() if premiere_ligne else "rclone installé"
            return True, version
        return True, f"rclone détecté ({chemin})"
    except Exception as exc:
        return False, f"Erreur lors de la vérification de rclone : {exc}"


def lister_remotes_rclone(timeout: int = 10) -> tuple[bool, list[str], str]:
    """Retourne la liste des remotes configurés dans rclone (sans le ':' final)."""
    installe, msg_inst = rclone_est_installe()
    if not installe:
        return False, [], msg_inst

    try:
        proc = subprocess.run(
            ["rclone", "listremotes"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "Erreur rclone listremotes").strip()
            return False, [], err

        remotes = [
            ligne.strip().rstrip(":")
            for ligne in (proc.stdout or "").splitlines()
            if ligne.strip()
        ]
        return True, remotes, f"{len(remotes)} remote(s) détecté(s)."
    except subprocess.TimeoutExpired:
        return False, [], f"Délai dépassé ({timeout}s) lors de la lecture des remotes rclone."
    except Exception as exc:
        return False, [], f"Erreur rclone listremotes : {exc}"


def tester_connexion_cloud(config: dict | None = None) -> tuple[bool, str]:
    """Teste la disponibilité de rclone, l'existence du remote et l'accès réseau distant."""
    cfg = config if config is not None else charger_config_cloud()
    remote = str(cfg.get("remote", "") or "").strip().rstrip(":")
    timeout = int(cfg.get("timeout_secondes", 30))

    if not remote:
        return False, "Aucun remote rclone configuré."

    ok_rem, remotes, msg_rem = lister_remotes_rclone(timeout=min(timeout, 15))
    if not ok_rem:
        return False, msg_rem

    if remote not in remotes:
        dispo = ", ".join(remotes) if remotes else "aucun"
        return (
            False,
            f"Le remote '{remote}' n'existe pas dans rclone (disponibles : {dispo}).",
        )

    cible_racine = f"{remote}:"
    try:
        proc = subprocess.run(
            ["rclone", "lsd", cible_racine],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            cible = construire_cible_distante(remote, cfg.get("dossier_distant", ""))
            return True, f"Connexion réussie au remote '{remote}' (cible : {cible})."
        err = (proc.stderr or proc.stdout or "Échec d'accès au remote").strip().splitlines()
        detail = err[-1] if err else "Erreur inconnue"
        return False, f"Échec de connexion à '{remote}' : {detail}"
    except subprocess.TimeoutExpired:
        return False, f"Délai dépassé ({timeout}s) lors du test de connexion vers '{remote}'."
    except Exception as exc:
        return False, f"Erreur lors du test de connexion : {exc}"


def lister_sauvegardes_locales() -> list[dict]:
    """Liste les sauvegardes locales dans le dossier SAVBDD configuré, triées de la plus récente à la plus ancienne."""
    import core.parametres as parametres

    dir_sav = parametres.obtenir_dossier_savbdd()
    if not os.path.exists(dir_sav):
        return []

    resultats = []
    for nom in os.listdir(dir_sav):
        if nom.startswith("secours_compta_") and nom.endswith(".db"):
            chemin = os.path.join(dir_sav, nom)
            if not os.path.isfile(chemin):
                continue
            try:
                stat = os.stat(chemin)
                dt = datetime.fromtimestamp(stat.st_mtime)
                resultats.append(
                    {
                        "nom": nom,
                        "chemin": chemin,
                        "taille": stat.st_size,
                        "date_tri": dt,
                        "date_str": dt.strftime("%d/%m/%Y %H:%M:%S"),
                    }
                )
            except OSError:
                continue

    resultats.sort(key=lambda x: x["date_tri"], reverse=True)
    return resultats


def formater_taille_octets(taille: int) -> str:
    """Formate une taille en octets de manière lisible (o, Ko, Mo, Go)."""
    try:
        val = float(taille)
    except (TypeError, ValueError):
        return "0 o"
    if val < 1024:
        return f"{int(val)} o"
    for unite in ("Ko", "Mo", "Go"):
        val /= 1024.0
        if val < 1024.0:
            return f"{val:.1f} {unite}"
    return f"{val:.1f} To"


def _formater_date_iso_rclone(date_iso: str) -> str:
    """Convertit un horodatage ISO-8601 retourné par rclone lsjson en JJ/MM/AAAA HH:MM:SS."""
    brut = str(date_iso or "").strip()
    if not brut:
        return ""
    try:
        normalise = brut.replace("Z", "+00:00")
        # Troncature des nanosecondes éventuelles à 6 chiffres pour fromisoformat
        if "." in normalise:
            avant, apres = normalise.split(".", 1)
            tz = ""
            for sep in ("+", "-"):
                if sep in apres:
                    frac, reste = apres.split(sep, 1)
                    tz = sep + reste
                    apres = frac
                    break
            normalise = f"{avant}.{apres[:6]}{tz}"
        dt = datetime.fromisoformat(normalise)
        return dt.strftime("%d/%m/%Y %H:%M:%S")
    except Exception:
        return brut[:19]


def lister_sauvegardes_distantes(
    config: dict | None = None,
) -> tuple[bool, list[dict], str]:
    """Liste les fichiers sauvegardés sur le cloud via `rclone lsjson --files-only`."""
    cfg = config if config is not None else charger_config_cloud()
    installe, msg_inst = rclone_est_installe()
    if not installe:
        return False, [], msg_inst

    cible = construire_cible_distante(
        cfg.get("remote", ""), cfg.get("dossier_distant", "")
    )
    if not cible:
        return False, [], "Aucun remote rclone configuré."

    timeout = int(cfg.get("timeout_secondes", 30))
    try:
        proc = subprocess.run(
            ["rclone", "lsjson", "--files-only", "-R", cible],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "Erreur rclone lsjson").strip().splitlines()
            detail = err[-1] if err else "Erreur inconnue"
            return False, [], f"Impossible de lister '{cible}' : {detail}"

        donnees = json.loads(proc.stdout or "[]")
        fichiers = []
        for item in donnees:
            if item.get("IsDir"):
                continue
            mod_iso = str(item.get("ModTime", ""))
            fichiers.append(
                {
                    "nom": str(item.get("Path") or item.get("Name") or ""),
                    "taille": int(item.get("Size", 0) or 0),
                    "mod_iso": mod_iso,
                    "date_str": _formater_date_iso_rclone(mod_iso),
                }
            )
        fichiers.sort(key=lambda x: x["mod_iso"], reverse=True)
        return True, fichiers, f"{len(fichiers)} fichier(s) sur {cible}."
    except subprocess.TimeoutExpired:
        return False, [], f"Délai dépassé ({timeout}s) lors du listage distant."
    except json.JSONDecodeError:
        return False, [], "Réponse JSON invalide reçue de rclone."
    except Exception as exc:
        return False, [], f"Erreur lors du listage cloud : {exc}"


def _enregistrer_resultat_synchro(
    cfg: dict, ok: bool, message: str, chemin_xml: str | None = None
) -> None:
    """Met à jour l'horodatage et le statut du dernier transfert dans le fichier XML."""
    copie = dict(cfg)
    copie["derniere_synchro"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    copie["dernier_statut"] = "OK" if ok else "ERREUR"
    copie["dernier_message"] = str(message)[:240]
    enregistrer_config_cloud(copie, chemin_xml=chemin_xml, tracer_audit=False)


def executer_sauvegarde_cloud(
    config: dict | None = None,
    dernier_fichier_local: str | None = None,
    enregistrer_historique: bool = True,
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Exécute le transfert de sauvegarde vers le cloud via rclone selon la configuration."""
    cfg = dict(config) if config is not None else charger_config_cloud(chemin_xml)
    remote = str(cfg.get("remote", "") or "").strip().rstrip(":")
    dossier_distant = str(cfg.get("dossier_distant", "") or "").strip().strip("/")
    perimetre = str(cfg.get("perimetre", "SAVBDD") or "SAVBDD").strip().upper()
    mode = str(cfg.get("mode", "copy") or "copy").strip().lower()
    timeout = int(cfg.get("timeout_secondes", 30))

    if not remote:
        msg = "Sauvegarde cloud impossible : aucun remote rclone configuré."
        if enregistrer_historique:
            _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
        return False, msg

    installe, msg_inst = rclone_est_installe()
    if not installe:
        if enregistrer_historique:
            _enregistrer_resultat_synchro(cfg, False, msg_inst, chemin_xml=chemin_xml)
        return False, msg_inst

    # Contrôle PRAGMA integrity_check de la base active avant tout envoi cloud
    if os.path.isfile(bdd_security.DB_NAME) and os.path.getsize(bdd_security.DB_NAME) > 0:
        ok_sante, msg_sante = bdd_security.verifier_sante_sqlite(bdd_security.DB_NAME)
        if not ok_sante:
            msg_bloc = f"Envoi cloud annulé — {msg_sante}"
            if enregistrer_historique:
                _enregistrer_resultat_synchro(cfg, False, msg_bloc, chemin_xml=chemin_xml)
            _tracer_audit_sauvegarde("SAUVEGARDE_CLOUD_ECHEC", msg_bloc[:180])
            return False, msg_bloc

    cible = construire_cible_distante(remote, dossier_distant)
    commandes: list[tuple[list[str], str]] = []

    if perimetre == "DERNIER_FICHIER":
        fichier_cible = dernier_fichier_local
        if not fichier_cible:
            locales = lister_sauvegardes_locales()
            fichier_cible = locales[0]["chemin"] if locales else None
        if not fichier_cible or not os.path.isfile(fichier_cible):
            msg = "Aucune sauvegarde locale .db trouvée à envoyer sur le cloud."
            if enregistrer_historique:
                _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
            return False, msg
        # Garde-fou : pour un fichier unique, on force toujours 'copy' (jamais 'sync')
        commandes.append((["rclone", "copy", fichier_cible, cible], os.path.basename(fichier_cible)))

    elif perimetre == "TOUT_DATA":
        import core.parametres as parametres
        from modules.referentiels.referentiels_data import obtenir_dossier_sav_referentiels

        dossiers = [
            ("SAVBDD", parametres.obtenir_dossier_savbdd()),
            ("SAV_Cloture", parametres.obtenir_dossier_sav_cloture()),
            ("SAV_PlanCompte", parametres.obtenir_dossier_sav_plan()),
            ("Exports_Analyse", parametres.obtenir_dossier_exports_analyse()),
            ("SAV_Referentiels", obtenir_dossier_sav_referentiels()),
        ]
        for nom_sous, chemin_local in dossiers:
            if os.path.isdir(chemin_local):
                cible_sous = f"{cible}/{nom_sous}" if not cible.endswith(":") else f"{cible}{nom_sous}"
                commandes.append((["rclone", mode, chemin_local, cible_sous], nom_sous))
        if not commandes:
            msg = "Aucun dossier de sauvegarde local trouvé dans data/."
            if enregistrer_historique:
                _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
            return False, msg

    else:  # SAVBDD (défaut)
        import core.parametres as parametres

        dir_sav = parametres.obtenir_dossier_savbdd()
        if not os.path.isdir(dir_sav):
            msg = f"Le dossier local '{dir_sav}' n'existe pas encore."
            if enregistrer_historique:
                _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
            return False, msg
        commandes.append((["rclone", mode, dir_sav, cible], "SAVBDD"))

    etapes_ok = []
    for cmd, label in commandes:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if proc.returncode != 0:
                lignes_err = (proc.stderr or proc.stdout or "Erreur rclone").strip().splitlines()
                detail = lignes_err[-1] if lignes_err else "Erreur inconnue"
                msg = f"Échec rclone ({label}) : {detail}"
                if enregistrer_historique:
                    _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
                _tracer_audit_sauvegarde("SAUVEGARDE_CLOUD_ECHEC", msg[:180])
                return False, msg
            etapes_ok.append(label)
        except subprocess.TimeoutExpired:
            msg = f"Délai dépassé ({timeout}s) pendant l'envoi cloud ({label})."
            if enregistrer_historique:
                _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
            _tracer_audit_sauvegarde("SAUVEGARDE_CLOUD_ECHEC", msg)
            return False, msg
        except Exception as exc:
            msg = f"Erreur lors du transfert rclone ({label}) : {exc}"
            if enregistrer_historique:
                _enregistrer_resultat_synchro(cfg, False, msg, chemin_xml=chemin_xml)
            _tracer_audit_sauvegarde("SAUVEGARDE_CLOUD_ECHEC", msg[:180])
            return False, msg

    mode_effectif = "copy" if perimetre == "DERNIER_FICHIER" else mode
    msg_ok = f"Cloud OK ({mode_effectif} -> {cible} : {', '.join(etapes_ok)})."
    if enregistrer_historique:
        _enregistrer_resultat_synchro(cfg, True, msg_ok, chemin_xml=chemin_xml)
    _tracer_audit_sauvegarde("SAUVEGARDE_CLOUD_OK", msg_ok[:180])
    return True, msg_ok


def sauvegarder_local_et_cloud(
    forcer_cloud: bool = False,
    chemin_xml: str | None = None,
    inclure_usb: bool = True,
) -> dict:
    """Enchaîne la sauvegarde locale (disque dur), la copie USB si active et la sauvegarde cloud."""
    import core.parametres as parametres

    local_ok, local_msg = bdd_security.sauvegarder_et_figer_hash()
    resultat = {
        "local_ok": local_ok,
        "local_msg": local_msg,
        "usb_execute": False,
        "usb_ok": True,
        "usb_statut": "INACTIF",
        "usb_msg": "",
        "cloud_execute": False,
        "cloud_ok": False,
        "cloud_msg": "",
    }
    if not local_ok:
        return resultat

    if inclure_usb:
        cfg_loc = parametres.charger_parametres_locaux()
        if cfg_loc.get("usb_actif"):
            resultat["usb_execute"] = True
            u_ok, u_statut, u_msg = parametres.executer_sauvegarde_usb(cfg=cfg_loc)
            resultat["usb_ok"] = u_ok
            resultat["usb_statut"] = u_statut
            resultat["usb_msg"] = u_msg

    cfg = charger_config_cloud(chemin_xml)
    doit_envoyer = forcer_cloud or (cfg.get("actif") and cfg.get("auto_fermeture"))
    if not doit_envoyer:
        return resultat

    resultat["cloud_execute"] = True
    cloud_ok, cloud_msg = executer_sauvegarde_cloud(
        config=cfg, enregistrer_historique=True, chemin_xml=chemin_xml
    )
    resultat["cloud_ok"] = cloud_ok
    resultat["cloud_msg"] = cloud_msg
    return resultat
