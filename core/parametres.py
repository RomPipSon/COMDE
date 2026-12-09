"""Gestion des paramètres locaux du poste, des dossiers de sauvegarde et de la clé USB.

Configuration stockée dans config/parametres_locaux.xml (ignoré par Git car propre à chaque poste).
Double authentification matérielle + logique pour la sauvegarde sur clé USB :
  1. UUID de la partition (résolu dynamiquement via /dev/disk/by-uuid et /proc/mounts),
  2. Fichier marqueur caché (.comde_cle_sauvegarde) contenant un jeton unique généré lors de l'association.
"""

from datetime import date, datetime, timedelta
import json
import os
import re
import secrets
import shutil
import xml.etree.ElementTree as ET

import core.bdd as bdd

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PARAMETRES_XML = os.path.join(BASE_DIR, "config", "parametres_locaux.xml")

FICHIER_MARQUEUR_USB = ".comde_cle_sauvegarde"

ENVIRONNEMENTS_VALIDES = ("PROD", "TEST", "DEV")
ENVIRONNEMENT_DEFAUT = "PROD"

PERIMETRES_USB_VALIDES = ("SAVBDD", "TOUT_DATA")
LIBELLES_PERIMETRES_USB = {
    "SAVBDD": "Sauvegardes BDD uniquement (SAVBDD)",
    "TOUT_DATA": "Complet (SAVBDD + Clôtures + Plan de comptes + Exports Analyse)",
}

RETENTION_FICHIERS_MIN = 1
RETENTION_FICHIERS_MAX = 500
RETENTION_JOURS_MIN = 1
RETENTION_JOURS_MAX = 3650
RETENTION_LIASSES_MIN = 0
RETENTION_LIASSES_MAX = 100
RETENTION_LIASSES_DEFAUT = 5

NOM_DOSSIER_SAVBDD_DEFAUT = "SAVBDD"
NOM_DOSSIER_CLOTURE_DEFAUT = "SAV_Cloture"
NOM_DOSSIER_PLAN_DEFAUT = "SAV_PlanCompte"
NOM_DOSSIER_EXPORTS_DEFAUT = "Exports_Analyse"

_PREFIXES_MONTAGE_AMOVIBLES = ("/run/media/", "/media/", "/mnt/")


def parametres_locaux_par_defaut() -> dict:
    """Retourne les paramètres locaux par défaut (environnement PROD par sécurité)."""
    return {
        "nom_environnement": ENVIRONNEMENT_DEFAUT,
        "auto_login_admin": False,
        "date_simulee": "",
        "dossier_savbdd": NOM_DOSSIER_SAVBDD_DEFAUT,
        "dossier_sav_cloture": NOM_DOSSIER_CLOTURE_DEFAUT,
        "dossier_sav_plan": NOM_DOSSIER_PLAN_DEFAUT,
        "dossier_exports_analyse": NOM_DOSSIER_EXPORTS_DEFAUT,
        "dossier_imports_defaut": "",
        "retention_nb_fichiers": 10,
        "retention_jours": 15,
        "sauvegarde_auto_fermeture": True,
        "usb_actif": False,
        "usb_auto_fermeture": True,
        "usb_uuid": "",
        "usb_label": "",
        "usb_token": "",
        "usb_sous_dossier": "COMDE_SAV",
        "usb_perimetre": "SAVBDD",
        "usb_derniere_synchro": "",
        "usb_dernier_statut": "JAMAIS",
        "usb_dernier_message": "Aucune sauvegarde USB exécutée.",
        "liasse_entite": "Comptabilité Personnelle",
        "liasse_dirigeant": "",
        "liasse_directeur_financier": "",
        "liasse_logo_entite": "",
        "retention_liasses_intermediaires": RETENTION_LIASSES_DEFAUT,
    }


def _tracer_audit_parametres(action: str, detail: str) -> None:
    """Enregistre une entrée d'audit (lettre S) sans jamais interrompre l'opération."""
    try:
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit("SAUVEGARDE", action, detail)
    except Exception:
        pass


def _normaliser_segment_chemin(valeur: str) -> str:
    """Nettoie un nom/chemin de dossier saisi par l'utilisateur."""
    return str(valeur or "").strip().replace("\\", "/")


def _contient_traversee_parent(chemin: str) -> bool:
    """Vérifie si un chemin contient un segment '..'."""
    parties = [p for p in _normaliser_segment_chemin(chemin).split("/") if p]
    return ".." in parties


def charger_parametres_locaux(chemin_xml: str | None = None) -> dict:
    """Charge config/parametres_locaux.xml ou retourne les valeurs par défaut si absent."""
    cfg = parametres_locaux_par_defaut()
    cible = chemin_xml if chemin_xml is not None else CONFIG_PARAMETRES_XML

    if not os.path.exists(cible):
        return cfg

    try:
        tree = ET.parse(cible)
        racine = tree.getroot()
        if racine.tag != "parametres_locaux":
            return cfg

        def _lire_texte(tag: str, defaut: str = "") -> str:
            elem = racine.find(tag)
            if elem is None or elem.text is None:
                return defaut
            return elem.text.strip()

        def _lire_bool(tag: str, defaut: bool) -> bool:
            txt = _lire_texte(tag, "1" if defaut else "0")
            return txt in ("1", "true", "True", "oui", "OUI")

        def _lire_int(tag: str, defaut: int, borne_min: int, borne_max: int) -> int:
            try:
                val = int(_lire_texte(tag, str(defaut)))
                return max(borne_min, min(borne_max, val))
            except ValueError:
                return defaut

        env_lu = _lire_texte("nom_environnement", ENVIRONNEMENT_DEFAUT).upper()
        cfg["nom_environnement"] = (
            env_lu if env_lu in ENVIRONNEMENTS_VALIDES else ENVIRONNEMENT_DEFAUT
        )
        cfg["auto_login_admin"] = _lire_bool("auto_login_admin", False)
        cfg["date_simulee"] = _lire_texte("date_simulee", "")
        cfg["dossier_savbdd"] = (
            _lire_texte("dossier_savbdd", NOM_DOSSIER_SAVBDD_DEFAUT)
            or NOM_DOSSIER_SAVBDD_DEFAUT
        )
        cfg["dossier_sav_cloture"] = (
            _lire_texte("dossier_sav_cloture", NOM_DOSSIER_CLOTURE_DEFAUT)
            or NOM_DOSSIER_CLOTURE_DEFAUT
        )
        cfg["dossier_sav_plan"] = (
            _lire_texte("dossier_sav_plan", NOM_DOSSIER_PLAN_DEFAUT)
            or NOM_DOSSIER_PLAN_DEFAUT
        )
        cfg["dossier_exports_analyse"] = (
            _lire_texte("dossier_exports_analyse", NOM_DOSSIER_EXPORTS_DEFAUT)
            or NOM_DOSSIER_EXPORTS_DEFAUT
        )
        cfg["dossier_imports_defaut"] = _lire_texte("dossier_imports_defaut", "")

        cfg["retention_nb_fichiers"] = _lire_int(
            "retention_nb_fichiers", 10, RETENTION_FICHIERS_MIN, RETENTION_FICHIERS_MAX
        )
        cfg["retention_jours"] = _lire_int(
            "retention_jours", 15, RETENTION_JOURS_MIN, RETENTION_JOURS_MAX
        )
        cfg["sauvegarde_auto_fermeture"] = _lire_bool("sauvegarde_auto_fermeture", True)

        cfg["usb_actif"] = _lire_bool("usb_actif", False)
        cfg["usb_auto_fermeture"] = _lire_bool("usb_auto_fermeture", True)
        cfg["usb_uuid"] = _lire_texte("usb_uuid", "")
        cfg["usb_label"] = _lire_texte("usb_label", "")
        cfg["usb_token"] = _lire_texte("usb_token", "")
        cfg["usb_sous_dossier"] = (
            _lire_texte("usb_sous_dossier", "COMDE_SAV").strip("/") or "COMDE_SAV"
        )

        perim = _lire_texte("usb_perimetre", "SAVBDD").upper()
        cfg["usb_perimetre"] = perim if perim in PERIMETRES_USB_VALIDES else "SAVBDD"

        cfg["usb_derniere_synchro"] = _lire_texte("usb_derniere_synchro", "")
        statut = _lire_texte("usb_dernier_statut", "JAMAIS").upper()
        cfg["usb_dernier_statut"] = (
            statut if statut in ("JAMAIS", "OK", "ABSENTE", "ERREUR") else "JAMAIS"
        )
        cfg["usb_dernier_message"] = _lire_texte(
            "usb_dernier_message", "Aucune sauvegarde USB exécutée."
        )
        cfg["liasse_entite"] = (
            _lire_texte("liasse_entite", "Comptabilité Personnelle")
            or "Comptabilité Personnelle"
        )
        cfg["liasse_dirigeant"] = _lire_texte("liasse_dirigeant", "")
        cfg["liasse_directeur_financier"] = _lire_texte("liasse_directeur_financier", "")
        cfg["liasse_logo_entite"] = _lire_texte("liasse_logo_entite", "")
        cfg["retention_liasses_intermediaires"] = _lire_int(
            "retention_liasses_intermediaires",
            RETENTION_LIASSES_DEFAUT,
            RETENTION_LIASSES_MIN,
            RETENTION_LIASSES_MAX,
        )
    except Exception:
        return parametres_locaux_par_defaut()

    return cfg


def environnement_autorise_auto_login(nom_env: str) -> bool:
    """Autorise la connexion auto admin uniquement si l'étiquette désigne DEV ou TEST."""
    env_up = str(nom_env or "").strip().upper()
    if not env_up:
        return False
    return ("DEV" in env_up) or ("TEST" in env_up)


def auto_login_admin_est_actif(chemin_xml: str | None = None) -> bool:
    """Retourne True uniquement si auto_login_admin est actif ET sur environnement DEV/TEST."""
    cfg = charger_parametres_locaux(chemin_xml)
    return bool(cfg.get("auto_login_admin", False)) and environnement_autorise_auto_login(
        cfg.get("nom_environnement", "")
    )


def valider_parametres_locaux(config: dict) -> tuple[bool, str]:
    """Valide la cohérence et la sécurité des paramètres locaux."""
    nom_env = str(config.get("nom_environnement", "") or "").strip().upper()
    if nom_env not in ENVIRONNEMENTS_VALIDES:
        return (
            False,
            f"Environnement invalide : valeurs autorisées {', '.join(ENVIRONNEMENTS_VALIDES)}.",
        )

    if bool(config.get("auto_login_admin", False)) and not environnement_autorise_auto_login(
        nom_env
    ):
        return (
            False,
            "Connexion auto admin réservée aux environnements DEV ou TEST (configurez d'abord l'étiquette).",
        )

    champs_dossiers = (
        ("dossier_savbdd", "Dossier sauvegardes BDD"),
        ("dossier_sav_cloture", "Dossier archives de clôture"),
        ("dossier_sav_plan", "Dossier exports plan de comptes"),
        ("dossier_exports_analyse", "Dossier exports d'analyse"),
    )
    for cle, libelle in champs_dossiers:
        val = _normaliser_segment_chemin(config.get(cle, ""))
        if not val:
            return False, f"{libelle} : le nom ou chemin ne peut pas être vide."
        if _contient_traversee_parent(val):
            return False, f"{libelle} : '..' est interdit dans le chemin."

    dossier_imp = _normaliser_segment_chemin(config.get("dossier_imports_defaut", ""))
    if dossier_imp and _contient_traversee_parent(dossier_imp):
        return False, "Dossier imports par défaut : '..' est interdit dans le chemin."

    try:
        nb_fic = int(config.get("retention_nb_fichiers", 10))
    except (TypeError, ValueError):
        return False, "Le nombre de fichiers protégés doit être un entier."
    if not (RETENTION_FICHIERS_MIN <= nb_fic <= RETENTION_FICHIERS_MAX):
        return (
            False,
            f"Le nombre de fichiers protégés doit être compris entre "
            f"{RETENTION_FICHIERS_MIN} et {RETENTION_FICHIERS_MAX}.",
        )

    try:
        nb_jours = int(config.get("retention_jours", 15))
    except (TypeError, ValueError):
        return False, "La durée de rétention en jours doit être un entier."
    if not (RETENTION_JOURS_MIN <= nb_jours <= RETENTION_JOURS_MAX):
        return (
            False,
            f"La durée de rétention doit être comprise entre "
            f"{RETENTION_JOURS_MIN} et {RETENTION_JOURS_MAX} jours.",
        )

    usb_sous = _normaliser_segment_chemin(config.get("usb_sous_dossier", "COMDE_SAV"))
    if not usb_sous or usb_sous.startswith("/") or _contient_traversee_parent(usb_sous):
        return (
            False,
            "Le sous-dossier sur clé USB doit être un chemin relatif valide (ex. COMDE_SAV).",
        )

    perim = str(config.get("usb_perimetre", "SAVBDD") or "").strip().upper()
    if perim not in PERIMETRES_USB_VALIDES:
        return False, f"Périmètre USB invalide : {perim}."

    if bool(config.get("usb_actif", False)):
        if not str(config.get("usb_uuid", "") or "").strip():
            return (
                False,
                "Veuillez d'abord associer une clé USB avant d'activer la sauvegarde USB.",
            )
        if not str(config.get("usb_token", "") or "").strip():
            return (
                False,
                "Jeton de sécurité USB manquant : réassociez la clé USB.",
            )

    return True, "Paramètres locaux valides."


def enregistrer_parametres_locaux(
    config: dict,
    chemin_xml: str | None = None,
    tracer_audit: bool = True,
) -> tuple[bool, str]:
    """Valide et enregistre de manière atomique config/parametres_locaux.xml."""
    ok_val, msg_val = valider_parametres_locaux(config)
    if not ok_val:
        return False, msg_val

    cible = chemin_xml if chemin_xml is not None else CONFIG_PARAMETRES_XML
    dossier_parent = os.path.dirname(cible)
    if dossier_parent:
        os.makedirs(dossier_parent, exist_ok=True)

    racine = ET.Element("parametres_locaux")

    champs = [
        (
            "nom_environnement",
            str(config.get("nom_environnement", ENVIRONNEMENT_DEFAUT) or ENVIRONNEMENT_DEFAUT)
            .strip()
            .upper(),
        ),
        ("auto_login_admin", "1" if config.get("auto_login_admin", False) else "0"),
        ("date_simulee", str(config.get("date_simulee", "") or "").strip()),
        ("dossier_savbdd", _normaliser_segment_chemin(config.get("dossier_savbdd", NOM_DOSSIER_SAVBDD_DEFAUT))),
        ("dossier_sav_cloture", _normaliser_segment_chemin(config.get("dossier_sav_cloture", NOM_DOSSIER_CLOTURE_DEFAUT))),
        ("dossier_sav_plan", _normaliser_segment_chemin(config.get("dossier_sav_plan", NOM_DOSSIER_PLAN_DEFAUT))),
        ("dossier_exports_analyse", _normaliser_segment_chemin(config.get("dossier_exports_analyse", NOM_DOSSIER_EXPORTS_DEFAUT))),
        ("dossier_imports_defaut", _normaliser_segment_chemin(config.get("dossier_imports_defaut", ""))),
        ("retention_nb_fichiers", str(int(config.get("retention_nb_fichiers", 10)))),
        ("retention_jours", str(int(config.get("retention_jours", 15)))),
        ("sauvegarde_auto_fermeture", "1" if config.get("sauvegarde_auto_fermeture", True) else "0"),
        ("usb_actif", "1" if config.get("usb_actif", False) else "0"),
        ("usb_auto_fermeture", "1" if config.get("usb_auto_fermeture", True) else "0"),
        ("usb_uuid", str(config.get("usb_uuid", "") or "").strip()),
        ("usb_label", str(config.get("usb_label", "") or "").strip()),
        ("usb_token", str(config.get("usb_token", "") or "").strip()),
        ("usb_sous_dossier", _normaliser_segment_chemin(config.get("usb_sous_dossier", "COMDE_SAV")).strip("/")),
        ("usb_perimetre", str(config.get("usb_perimetre", "SAVBDD")).strip().upper()),
        ("usb_derniere_synchro", str(config.get("usb_derniere_synchro", "") or "").strip()),
        ("usb_dernier_statut", str(config.get("usb_dernier_statut", "JAMAIS") or "JAMAIS").strip().upper()),
        ("usb_dernier_message", str(config.get("usb_dernier_message", "") or "").strip()),
        (
            "liasse_entite",
            str(config.get("liasse_entite", "Comptabilité Personnelle") or "Comptabilité Personnelle").strip(),
        ),
        ("liasse_dirigeant", str(config.get("liasse_dirigeant", "") or "").strip()),
        ("liasse_directeur_financier", str(config.get("liasse_directeur_financier", "") or "").strip()),
        ("liasse_logo_entite", str(config.get("liasse_logo_entite", "") or "").strip()),
        (
            "retention_liasses_intermediaires",
            str(
                max(
                    RETENTION_LIASSES_MIN,
                    min(
                        RETENTION_LIASSES_MAX,
                        int(config.get("retention_liasses_intermediaires", RETENTION_LIASSES_DEFAUT)),
                    ),
                )
            ),
        ),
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
        return False, f"Impossible d'enregistrer les paramètres locaux : {exc}"

    if tracer_audit:
        etat_usb = "USB ACTIF" if config.get("usb_actif") else "USB INACTIF"
        _tracer_audit_parametres(
            "CONFIG_LOCALE",
            f"Paramètres locaux maj (SAVBDD={champs[0][1]}, "
            f"rétention={champs[5][1]}f/{champs[6][1]}j, {etat_usb})",
        )

    return True, "Paramètres locaux enregistrés."


# ---------------------------------------------------------------------------
# Résolution dynamique des chemins configurés
# ---------------------------------------------------------------------------


_CACHE_ENV: dict[str, object] = {"chemin": None, "mtime": None, "valeur": ENVIRONNEMENT_DEFAUT}


def obtenir_nom_environnement(chemin_xml: str | None = None) -> str:
    """Retourne l'environnement configuré (PROD par défaut, avec cache léger basé sur mtime)."""
    cible = chemin_xml if chemin_xml is not None else CONFIG_PARAMETRES_XML
    if not os.path.exists(cible):
        return ENVIRONNEMENT_DEFAUT
    try:
        mtime = os.path.getmtime(cible)
    except OSError:
        return ENVIRONNEMENT_DEFAUT
    if _CACHE_ENV["chemin"] == cible and _CACHE_ENV["mtime"] == mtime:
        return str(_CACHE_ENV["valeur"] or ENVIRONNEMENT_DEFAUT)
    cfg = charger_parametres_locaux(cible)
    val = str(cfg.get("nom_environnement", ENVIRONNEMENT_DEFAUT) or ENVIRONNEMENT_DEFAUT).strip().upper()
    if val not in ENVIRONNEMENTS_VALIDES:
        val = ENVIRONNEMENT_DEFAUT
    _CACHE_ENV["chemin"] = cible
    _CACHE_ENV["mtime"] = mtime
    _CACHE_ENV["valeur"] = val
    return val


def est_mode_test(chemin_xml: str | None = None) -> bool:
    """Retourne True uniquement si l'environnement local configuré est exactement TEST."""
    return obtenir_nom_environnement(chemin_xml) == "TEST"


def obtenir_date_simulee_persistee(chemin_xml: str | None = None) -> date | None:
    """Retourne la date simulée persistée (uniquement en environnement TEST, sinon None)."""
    if not est_mode_test(chemin_xml):
        return None
    cfg = charger_parametres_locaux(chemin_xml)
    val = str(cfg.get("date_simulee", "") or "").strip()
    if not val:
        return None
    try:
        return datetime.strptime(val, "%d/%m/%Y").date()
    except ValueError:
        return None


def sauvegarder_date_simulee_persistee(
    nouvelle_date: date | None,
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Enregistre ou efface la date simulée persistée dans config/parametres_locaux.xml."""
    cfg = charger_parametres_locaux(chemin_xml)
    cfg["date_simulee"] = (
        nouvelle_date.strftime("%d/%m/%Y") if nouvelle_date is not None else ""
    )
    return enregistrer_parametres_locaux(cfg, chemin_xml=chemin_xml, tracer_audit=False)


def resoudre_chemin_dossier(
    valeur: str,
    nom_defaut: str,
    chemin_defaut_module: str | None = None,
) -> str:
    """Résout un dossier configuré (relatif à data/ ou absolu), en préservant les redirections de tests."""
    val = _normaliser_segment_chemin(valeur) or nom_defaut
    if val == nom_defaut and chemin_defaut_module:
        return chemin_defaut_module
    val_exp = os.path.expanduser(val)
    if os.path.isabs(val_exp):
        return os.path.normpath(val_exp)
    return os.path.normpath(os.path.join(bdd.DATA_DIR, val_exp))


def obtenir_dossier_savbdd(
    cfg: dict | None = None,
    chemin_defaut_module: str | None = None,
) -> str:
    """Retourne le chemin absolu du dossier de sauvegardes BDD."""
    if chemin_defaut_module is None:
        import core.bdd_security as bdd_security

        chemin_defaut_module = bdd_security.DIR_SAV
    conf = cfg if cfg is not None else charger_parametres_locaux()
    return resoudre_chemin_dossier(
        conf.get("dossier_savbdd", NOM_DOSSIER_SAVBDD_DEFAUT),
        NOM_DOSSIER_SAVBDD_DEFAUT,
        chemin_defaut_module,
    )


def obtenir_dossier_sav_cloture(cfg: dict | None = None) -> str:
    """Retourne le chemin absolu du dossier d'archives de clôture."""
    conf = cfg if cfg is not None else charger_parametres_locaux()
    return resoudre_chemin_dossier(
        conf.get("dossier_sav_cloture", NOM_DOSSIER_CLOTURE_DEFAUT),
        NOM_DOSSIER_CLOTURE_DEFAUT,
        bdd.SAV_CLOTURE_DIR,
    )


def obtenir_dossier_sav_plan(cfg: dict | None = None) -> str:
    """Retourne le chemin absolu du dossier d'export du plan de comptes."""
    conf = cfg if cfg is not None else charger_parametres_locaux()
    return resoudre_chemin_dossier(
        conf.get("dossier_sav_plan", NOM_DOSSIER_PLAN_DEFAUT),
        NOM_DOSSIER_PLAN_DEFAUT,
        bdd.SAV_PLAN_DIR,
    )


def obtenir_dossier_exports_analyse(cfg: dict | None = None) -> str:
    """Retourne le chemin absolu du dossier d'exports d'analyse financière et budget."""
    conf = cfg if cfg is not None else charger_parametres_locaux()
    defaut_mod = os.path.join(bdd.DATA_DIR, NOM_DOSSIER_EXPORTS_DEFAUT)
    return resoudre_chemin_dossier(
        conf.get("dossier_exports_analyse", NOM_DOSSIER_EXPORTS_DEFAUT),
        NOM_DOSSIER_EXPORTS_DEFAUT,
        defaut_mod,
    )


def obtenir_dossier_imports_defaut(cfg: dict | None = None) -> str:
    """Retourne le dossier de départ de l'explorateur de fichiers (ou cwd si non défini/absent)."""
    conf = cfg if cfg is not None else charger_parametres_locaux()
    brut = _normaliser_segment_chemin(conf.get("dossier_imports_defaut", ""))
    if not brut:
        return os.getcwd()
    candidat = os.path.expanduser(brut)
    if not os.path.isabs(candidat):
        candidat = os.path.normpath(os.path.join(BASE_DIR, candidat))
    if os.path.isdir(candidat):
        return candidat
    return os.getcwd()


# ---------------------------------------------------------------------------
# Détection, association et double sauvegarde sur clé USB (Linux)
# ---------------------------------------------------------------------------


def _decoder_chemin_proc_mounts(chemin: str) -> str:
    """Décode les séquences octales de /proc/mounts (ex. \\040 pour espace)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), chemin)


def _lire_table_montages() -> list[tuple[str, str, str]]:
    """Lit /proc/mounts et retourne [(device_realpath, point_montage, fstype), ...]."""
    resultats = []
    if not os.path.exists("/proc/mounts"):
        return resultats
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as f:
            for ligne in f:
                morceaux = ligne.split()
                if len(morceaux) < 3:
                    continue
                dev = _decoder_chemin_proc_mounts(morceaux[0])
                mnt = _decoder_chemin_proc_mounts(morceaux[1])
                fstype = morceaux[2]
                if not dev.startswith("/dev/"):
                    continue
                try:
                    dev_reel = os.path.realpath(dev)
                except OSError:
                    dev_reel = dev
                resultats.append((dev_reel, mnt, fstype))
    except OSError:
        pass
    return resultats


def _mapper_devices_par_dossier(dossier_by: str) -> dict[str, str]:
    """Mappe realpath(/dev/...) -> nom_entrée depuis /dev/disk/by-uuid ou by-label."""
    mapping: dict[str, str] = {}
    if not os.path.isdir(dossier_by):
        return mapping
    try:
        for entree in os.listdir(dossier_by):
            lien = os.path.join(dossier_by, entree)
            try:
                cible = os.path.realpath(lien)
                mapping[cible] = entree
            except OSError:
                continue
    except OSError:
        pass
    return mapping


def _est_peripherique_amovible(device_reel: str, point_montage: str) -> bool:
    """Détermine si un volume monté correspond à un support amovible / clé USB."""
    if any(point_montage.startswith(p) for p in _PREFIXES_MONTAGE_AMOVIBLES):
        return True
    nom_dev = os.path.basename(device_reel)
    # Ex. sdb1 -> sdb, mmcblk0p1 -> mmcblk0
    base_blk = re.sub(r"p?\d+$", "", nom_dev)
    chemin_rem = f"/sys/block/{base_blk}/removable"
    try:
        if os.path.exists(chemin_rem):
            with open(chemin_rem, "r", encoding="utf-8") as f:
                if f.read().strip() == "1":
                    return True
    except OSError:
        pass
    return False


def lister_volumes_usb_montes() -> list[dict]:
    """Liste les clés USB / volumes amovibles actuellement montés et disposant d'un UUID."""
    uuids = _mapper_devices_par_dossier("/dev/disk/by-uuid")
    labels = _mapper_devices_par_dossier("/dev/disk/by-label")
    volumes = []
    vus = set()

    for dev_reel, point_montage, fstype in _lire_table_montages():
        if not _est_peripherique_amovible(dev_reel, point_montage):
            continue
        uuid = uuids.get(dev_reel, "")
        if not uuid or uuid in vus:
            continue
        vus.add(uuid)
        label_brut = labels.get(dev_reel, "")
        label = _decoder_chemin_proc_mounts(label_brut) if label_brut else os.path.basename(point_montage)
        accessible = os.path.isdir(point_montage) and os.access(point_montage, os.W_OK)
        volumes.append(
            {
                "uuid": uuid,
                "label": label or uuid,
                "point_montage": point_montage,
                "device": dev_reel,
                "fstype": fstype,
                "accessible": accessible,
            }
        )

    volumes.sort(key=lambda v: (not v["accessible"], v["label"].lower()))
    return volumes


def trouver_point_montage_par_uuid(uuid: str) -> str | None:
    """Retourne le point de montage actuel d'une partition identifiée par son UUID, ou None."""
    uuid_propre = str(uuid or "").strip()
    if not uuid_propre or "/" in uuid_propre or ".." in uuid_propre:
        return None
    lien = os.path.join("/dev/disk/by-uuid", uuid_propre)
    if not os.path.exists(lien):
        return None
    try:
        dev_reel = os.path.realpath(lien)
    except OSError:
        return None

    for dev_mnt, point_montage, _ in _lire_table_montages():
        if dev_mnt == dev_reel and os.path.isdir(point_montage):
            return point_montage
    return None


def associer_cle_usb(
    point_montage: str,
    uuid: str,
    label: str,
    sous_dossier: str = "COMDE_SAV",
) -> tuple[bool, str, str]:
    """Crée le dossier cible et le fichier marqueur de sécurité sur la clé USB.

    Retourne (succes, token_genere, message).
    """
    uuid_propre = str(uuid or "").strip()
    sous_propre = _normaliser_segment_chemin(sous_dossier).strip("/") or "COMDE_SAV"
    if not uuid_propre:
        return False, "", "UUID de la clé USB manquant."
    if not point_montage or not os.path.isdir(point_montage):
        return False, "", "Point de montage de la clé USB introuvable."
    if _contient_traversee_parent(sous_propre):
        return False, "", "Sous-dossier USB invalide."

    dossier_cible = os.path.join(point_montage, sous_propre)
    try:
        os.makedirs(dossier_cible, exist_ok=True)
        token = secrets.token_hex(16)
        payload = {
            "app": "COMDE",
            "version": 1,
            "uuid": uuid_propre,
            "label": str(label or "").strip(),
            "token": token,
            "cree_le": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        }
        chemin_marqueur = os.path.join(dossier_cible, FICHIER_MARQUEUR_USB)
        tmp_marqueur = f"{chemin_marqueur}.tmp"
        with open(tmp_marqueur, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_marqueur, chemin_marqueur)
        return (
            True,
            token,
            f"Clé USB '{label or uuid_propre}' associée (marqueur écrit dans {sous_propre}/).",
        )
    except OSError as exc:
        return False, "", f"Impossible d'écrire le marqueur sur la clé USB : {exc}"


def verifier_cle_usb_connectee(
    cfg: dict | None = None,
    resolver_montage_fn=None,
) -> tuple[bool, str, str | None]:
    """Vérifie par double contrôle (UUID + fichier marqueur) que la bonne clé USB est montée.

    Retourne (reconnue, message, point_montage_ou_None).
    """
    conf = cfg if cfg is not None else charger_parametres_locaux()
    uuid = str(conf.get("usb_uuid", "") or "").strip()
    token = str(conf.get("usb_token", "") or "").strip()
    label = str(conf.get("usb_label", "") or uuid).strip()
    sous_dossier = _normaliser_segment_chemin(conf.get("usb_sous_dossier", "COMDE_SAV")).strip("/") or "COMDE_SAV"

    if not uuid or not token:
        return False, "Aucune clé USB associée.", None

    resolver = resolver_montage_fn or trouver_point_montage_par_uuid
    point_montage = resolver(uuid)
    if not point_montage or not os.path.isdir(point_montage):
        return False, f"Clé USB '{label}' non connectée.", None

    chemin_marqueur = os.path.join(point_montage, sous_dossier, FICHIER_MARQUEUR_USB)
    if not os.path.isfile(chemin_marqueur):
        return (
            False,
            f"Volume '{label}' monté, mais marqueur {FICHIER_MARQUEUR_USB} absent dans {sous_dossier}/.",
            None,
        )

    try:
        with open(chemin_marqueur, "r", encoding="utf-8") as f:
            donnees = json.load(f)
    except Exception:
        return False, "Fichier marqueur USB illisible ou corrompu.", None

    if donnees.get("app") != "COMDE" or donnees.get("token") != token:
        return (
            False,
            "Clé détectée mais jeton de sécurité non reconnu (copie refusée par sécurité).",
            None,
        )

    return True, f"Clé USB '{label}' reconnue sur {point_montage}.", point_montage


def _copier_fichier_atomique(source: str, destination: str) -> None:
    """Copie un fichier de façon atomique avec fsync (protection retrait rapide clé USB)."""
    dossier = os.path.dirname(destination)
    if dossier:
        os.makedirs(dossier, exist_ok=True)
    tmp_dest = f"{destination}.tmp"
    try:
        with open(source, "rb") as f_src, open(tmp_dest, "wb") as f_dst:
            shutil.copyfileobj(f_src, f_dst, length=1024 * 1024)
            f_dst.flush()
            os.fsync(f_dst.fileno())
        os.replace(tmp_dest, destination)
    except Exception:
        try:
            if os.path.exists(tmp_dest):
                os.remove(tmp_dest)
        except OSError:
            pass
        raise


def _nettoyer_dossier_savbdd(dossier: str, nb_fichiers: int, nb_jours: int) -> None:
    """Purge les sauvegardes secours_compta_*.db > nb_jours en protégeant les nb_fichiers plus récents."""
    if not os.path.isdir(dossier):
        return

    fichiers_sauvegarde = []
    for nom_fichier in os.listdir(dossier):
        if nom_fichier.startswith("secours_compta_") and nom_fichier.endswith(".db"):
            partie_nom = nom_fichier[:-3]
            segments = partie_nom.split("_")
            if len(segments) == 5:
                try:
                    date_heure_obj = datetime.strptime(
                        f"{segments[3]}_{segments[4]}", "%Y%m%d_%H%M%S"
                    )
                    fichiers_sauvegarde.append((date_heure_obj, nom_fichier))
                except ValueError:
                    continue

    fichiers_sauvegarde.sort(key=lambda x: x[0], reverse=True)
    date_limite = datetime.now() - timedelta(days=max(1, int(nb_jours)))
    garde_fou = max(1, int(nb_fichiers))

    for idx, (date_fichier, nom_fichier) in enumerate(fichiers_sauvegarde):
        if idx < garde_fou:
            continue
        if date_fichier < date_limite:
            try:
                os.remove(os.path.join(dossier, nom_fichier))
            except OSError:
                continue


def _synchroniser_dossier_vers_usb(source_dir: str, dest_dir: str) -> int:
    """Copie les fichiers nouveaux ou modifiés (nom/taille) de source_dir vers dest_dir."""
    if not os.path.isdir(source_dir):
        return 0
    os.makedirs(dest_dir, exist_ok=True)
    nb_copies = 0
    for nom in os.listdir(source_dir):
        if nom.endswith(".tmp") or nom.startswith("."):
            continue
        chemin_src = os.path.join(source_dir, nom)
        if not os.path.isfile(chemin_src):
            continue
        chemin_dst = os.path.join(dest_dir, nom)
        try:
            st_src = os.stat(chemin_src)
            if os.path.isfile(chemin_dst):
                st_dst = os.stat(chemin_dst)
                if st_dst.st_size == st_src.st_size and int(st_dst.st_mtime) >= int(st_src.st_mtime):
                    continue
            _copier_fichier_atomique(chemin_src, chemin_dst)
            nb_copies += 1
        except OSError:
            raise
    return nb_copies


def _enregistrer_statut_usb(
    cfg: dict,
    statut: str,
    message: str,
    chemin_xml: str | None = None,
) -> None:
    """Met à jour le dernier statut USB dans parametres_locaux.xml sans audit redondant."""
    cfg_maj = dict(cfg)
    cfg_maj["usb_derniere_synchro"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    cfg_maj["usb_dernier_statut"] = statut
    cfg_maj["usb_dernier_message"] = message[:300]
    enregistrer_parametres_locaux(cfg_maj, chemin_xml=chemin_xml, tracer_audit=False)


def executer_sauvegarde_usb(
    cfg: dict | None = None,
    chemin_xml: str | None = None,
    forcer: bool = False,
    resolver_montage_fn=None,
) -> tuple[bool, str, str]:
    """Exécute la copie de secours sur la clé USB associée si elle est connectée.

    Retourne (ok, statut, message) où statut ∈ ('OK', 'ABSENTE', 'INACTIF', 'ERREUR').
    Ne bloque jamais la sauvegarde locale sur disque dur.
    """
    conf = dict(cfg) if cfg is not None else charger_parametres_locaux(chemin_xml)
    if not forcer and not conf.get("usb_actif"):
        return True, "INACTIF", "Sauvegarde sur clé USB désactivée."

    uuid = str(conf.get("usb_uuid", "") or "").strip()
    token = str(conf.get("usb_token", "") or "").strip()
    label = str(conf.get("usb_label", "") or uuid).strip()
    if not uuid or not token:
        msg = "Aucune clé USB associée."
        _enregistrer_statut_usb(conf, "ERREUR", msg, chemin_xml=chemin_xml)
        return False, "ERREUR", msg

    resolver = resolver_montage_fn or trouver_point_montage_par_uuid
    point_montage = resolver(uuid)
    if not point_montage or not os.path.isdir(point_montage):
        msg = f"Clé USB '{label}' non connectée (ignorée)."
        _enregistrer_statut_usb(conf, "ABSENTE", msg, chemin_xml=chemin_xml)
        return True, "ABSENTE", msg

    reconnue, msg_verif, _ = verifier_cle_usb_connectee(
        conf, resolver_montage_fn=resolver
    )
    if not reconnue:
        _enregistrer_statut_usb(conf, "ERREUR", msg_verif, chemin_xml=chemin_xml)
        _tracer_audit_parametres("USB_ERREUR", msg_verif)
        return False, "ERREUR", msg_verif

    sous_dossier = _normaliser_segment_chemin(conf.get("usb_sous_dossier", "COMDE_SAV")).strip("/") or "COMDE_SAV"
    racine_usb = os.path.join(point_montage, sous_dossier)
    perimetre = str(conf.get("usb_perimetre", "SAVBDD")).strip().upper()
    nb_fichiers = int(conf.get("retention_nb_fichiers", 10))
    nb_jours = int(conf.get("retention_jours", 15))

    dossier_savbdd = obtenir_dossier_savbdd(conf)
    if not os.path.isdir(dossier_savbdd):
        msg = f"Dossier local introuvable ({dossier_savbdd})."
        _enregistrer_statut_usb(conf, "ERREUR", msg, chemin_xml=chemin_xml)
        return False, "ERREUR", msg

    # Contrôle PRAGMA integrity_check de la base active avant synchronisation USB
    import core.bdd_security as bdd_security

    if os.path.isfile(bdd_security.DB_NAME) and os.path.getsize(bdd_security.DB_NAME) > 0:
        ok_sante, msg_sante = bdd_security.verifier_sante_sqlite(bdd_security.DB_NAME)
        if not ok_sante:
            msg_bloc = f"Synchronisation USB annulée — {msg_sante}"
            _enregistrer_statut_usb(conf, "ERREUR", msg_bloc, chemin_xml=chemin_xml)
            _tracer_audit_parametres("USB_ERREUR", msg_bloc[:180])
            return False, "ERREUR", msg_bloc

    try:
        dest_savbdd = os.path.join(racine_usb, "SAVBDD")
        nb_total = _synchroniser_dossier_vers_usb(dossier_savbdd, dest_savbdd)
        _nettoyer_dossier_savbdd(dest_savbdd, nb_fichiers, nb_jours)
        sections = ["SAVBDD"]

        if perimetre == "TOUT_DATA":
            from modules.referentiels.referentiels_data import (
                obtenir_dossier_sav_referentiels,
            )

            couples = (
                ("SAV_Cloture", obtenir_dossier_sav_cloture(conf)),
                ("SAV_PlanCompte", obtenir_dossier_sav_plan(conf)),
                ("Exports_Analyse", obtenir_dossier_exports_analyse(conf)),
                ("SAV_Referentiels", obtenir_dossier_sav_referentiels()),
            )
            for nom_section, src_dir in couples:
                if os.path.isdir(src_dir):
                    nb_total += _synchroniser_dossier_vers_usb(
                        src_dir, os.path.join(racine_usb, nom_section)
                    )
                    sections.append(nom_section)

        detail_copies = (
            f"{nb_total} fichier(s) copié(s)" if nb_total > 0 else "déjà à jour"
        )
        msg_ok = (
            f"Clé USB '{label}' OK ({' + '.join(sections)} : {detail_copies})."
        )
        _enregistrer_statut_usb(conf, "OK", msg_ok, chemin_xml=chemin_xml)
        _tracer_audit_parametres("USB_OK", msg_ok)
        return True, "OK", msg_ok
    except Exception as exc:
        msg_err = f"Erreur copie clé USB '{label}' : {exc}"
        _enregistrer_statut_usb(conf, "ERREUR", msg_err, chemin_xml=chemin_xml)
        _tracer_audit_parametres("USB_ERREUR", msg_err)
        return False, "ERREUR", msg_err
