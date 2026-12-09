"""Informations de version (basée sur la branche principale Git) et d'environnement."""

import os
import sqlite3
import subprocess
import sys

import core.bdd as bdd
import core.cloud_backup as cloud_backup

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOM_LOGICIEL = "COMDE"
SOUS_TITRE_LOGICIEL = "COMptabilité DÉmatérialisée"
AUTEUR_LOGICIEL = "Romain Pipart-Sonneck"
DEPOT_GITHUB = "https://github.com/RomPipSon/COMDE"
VERSION_MAJEURE = 1
BRANCHES_PROD_AUTORISEES = ("master", "main")


def est_environnement_prod(nom_env: str | None = None) -> bool:
    """Retourne True si l'étiquette d'environnement locale désigne une instance PROD (hors PREPROD)."""
    if nom_env is None:
        try:
            from core.parametres import obtenir_nom_environnement

            nom_env = obtenir_nom_environnement()
        except Exception:
            nom_env = ""
    env_up = str(nom_env or "").strip().upper()
    return "PROD" in env_up and "PRE" not in env_up


def obtenir_branche_git_active(cwd: str = BASE_DIR) -> str:
    """Retourne le nom de la branche Git active par lecture directe de .git/HEAD (sans sous-processus)."""
    try:
        git_path = os.path.join(cwd, ".git")
        if os.path.isfile(git_path):
            with open(git_path, "r", encoding="utf-8") as f:
                ligne = f.readline().strip()
            if ligne.startswith("gitdir:"):
                cible = ligne.split(":", 1)[1].strip()
                git_path = (
                    cible
                    if os.path.isabs(cible)
                    else os.path.normpath(os.path.join(cwd, cible))
                )
        head_path = os.path.join(git_path, "HEAD")
        if not os.path.isfile(head_path):
            return ""
        with open(head_path, "r", encoding="utf-8") as f:
            contenu = f.readline().strip()
        if contenu.startswith("ref: refs/heads/"):
            return contenu[len("ref: refs/heads/") :]
        if contenu.startswith("ref: "):
            return contenu.rsplit("/", 1)[-1]
        if len(contenu) >= 7:
            return contenu[:7]
    except OSError:
        pass
    return ""


def _executer_git(args: list[str], cwd: str = BASE_DIR, timeout: int = 3) -> str | None:
    """Exécute une commande git en lecture seule et retourne stdout nettoyé (ou None)."""
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return None


def verifier_etat_prod(
    cwd: str = BASE_DIR,
    nom_env: str | None = None,
    verifier_distant: bool = True,
    timeout_fetch: int = 5,
) -> dict:
    """Contrôle la conformité d'une instance PROD au démarrage (branche master + mise à jour Git).

    Statuts possibles :
      - ``NON_PROD``         : l'instance n'est pas étiquetée PROD.
      - ``HORS_GIT``         : dossier hors dépôt Git (aucun blocage).
      - ``MAUVAISE_BRANCHE`` : PROD lancée sur une branche autre que master/main (blocage strict).
      - ``MAJ_DISPONIBLE``   : branche master en retard sur origin/<branche> (proposition ./maj.sh).
      - ``A_JOUR``           : branche master synchronisée avec origin/<branche>.
      - ``HORS_LIGNE``       : impossible de joindre origin (démarrage non bloqué).
    """
    resultat = {
        "est_prod": False,
        "statut": "NON_PROD",
        "branche": "",
        "nb_commits_retard": 0,
        "dernier_commit_distant": "",
    }
    if not est_environnement_prod(nom_env):
        return resultat

    resultat["est_prod"] = True
    branche = obtenir_branche_git_active(cwd=cwd)
    resultat["branche"] = branche

    if not branche:
        resultat["statut"] = "HORS_GIT"
        return resultat

    if branche not in BRANCHES_PROD_AUTORISEES:
        resultat["statut"] = "MAUVAISE_BRANCHE"
        return resultat

    if not verifier_distant:
        resultat["statut"] = "A_JOUR"
        return resultat

    ref_distante = f"origin/{branche}"
    fetch_ok = _executer_git(
        ["fetch", "--quiet", "origin", branche], cwd=cwd, timeout=timeout_fetch
    )
    if fetch_ok is None:
        resultat["statut"] = "HORS_LIGNE"
        return resultat

    retard_str = _executer_git(
        ["rev-list", "--count", f"HEAD..{ref_distante}"], cwd=cwd
    )
    if retard_str is None or not retard_str.isdigit():
        resultat["statut"] = "HORS_LIGNE"
        return resultat

    nb_retard = int(retard_str)
    resultat["nb_commits_retard"] = nb_retard
    if nb_retard > 0:
        resultat["statut"] = "MAJ_DISPONIBLE"
        resultat["dernier_commit_distant"] = (
            _executer_git(
                ["log", "-1", "--format=%h - %s (%ad)", "--date=short", ref_distante],
                cwd=cwd,
            )
            or ""
        )
    else:
        resultat["statut"] = "A_JOUR"

    return resultat


def _detecter_branche_principale(cwd: str = BASE_DIR) -> str | None:
    """Détecte la branche principale du dépôt ('main' prioritaire, sinon 'master')."""
    for ref in ("main", "master", "origin/main", "origin/master"):
        if _executer_git(["rev-parse", "--verify", "--quiet", ref], cwd=cwd) is not None:
            return ref
    return None


def obtenir_infos_version(cwd: str = BASE_DIR) -> dict:
    """Retourne un dictionnaire complet sur la version Git et l'environnement d'exécution.

    Numéro de version :
      - Basé sur le nombre de commits de la branche principale (`main` ou `master`),
        au format `v1.<nb_commits>` (ex. `v1.130`).
      - Si un tag exact existe sur HEAD, il est conservé dans `tag_exact`.
      - Si la branche active diffère ou comporte des modifications locales, un suffixe
        explicite (`+dev`, `*`) est ajouté à `version_affichee`.
    """
    infos = {
        "nom": NOM_LOGICIEL,
        "sous_titre": SOUS_TITRE_LOGICIEL,
        "auteur": AUTEUR_LOGICIEL,
        "depot": DEPOT_GITHUB,
        "git_disponible": False,
        "branche_principale": "main",
        "branche_active": "inconnue",
        "nb_commits_main": None,
        "commits_avance": 0,
        "tag_exact": "",
        "commit_court": "",
        "date_commit": "",
        "message_commit": "",
        "modifs_locales": False,
        "version": f"v{VERSION_MAJEURE}.0",
        "version_affichee": f"v{VERSION_MAJEURE}.0 (hors dépôt Git)",
        "dossier_installation": cwd,
        "python_version": sys.version.split()[0],
        "sqlite_version": sqlite3.sqlite_version,
        "chemin_bdd": bdd.DB_NAME,
        "taille_bdd_ko": None,
        "cloud_resume": "Désactivée",
    }

    # 1. Informations Git
    est_git = _executer_git(["rev-parse", "--is-inside-work-tree"], cwd=cwd)
    if est_git == "true":
        infos["git_disponible"] = True
        branche_princ = _detecter_branche_principale(cwd=cwd)
        branche_act = _executer_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd) or "HEAD"
        infos["branche_active"] = branche_act

        ref_comptage = branche_princ or "HEAD"
        infos["branche_principale"] = (
            branche_princ.replace("origin/", "") if branche_princ else branche_act
        )

        nb_str = _executer_git(["rev-list", "--count", ref_comptage], cwd=cwd)
        if nb_str and nb_str.isdigit():
            nb_commits = int(nb_str)
            infos["nb_commits_main"] = nb_commits
            infos["version"] = f"v{VERSION_MAJEURE}.{nb_commits}"

        if branche_princ:
            avance_str = _executer_git(["rev-list", "--count", f"{branche_princ}..HEAD"], cwd=cwd)
            if avance_str and avance_str.isdigit():
                infos["commits_avance"] = int(avance_str)

        tag = _executer_git(["describe", "--tags", "--exact-match", "HEAD"], cwd=cwd)
        if tag:
            infos["tag_exact"] = tag

        infos["commit_court"] = _executer_git(["rev-parse", "--short", "HEAD"], cwd=cwd) or ""
        infos["date_commit"] = (
            _executer_git(["log", "-1", "--format=%cd", "--date=format:%d/%m/%Y"], cwd=cwd) or ""
        )
        infos["message_commit"] = _executer_git(["log", "-1", "--format=%s"], cwd=cwd) or ""

        statut_git = _executer_git(["status", "--porcelain", "--untracked-files=no"], cwd=cwd)
        infos["modifs_locales"] = bool(statut_git)

        # Construction de la chaîne affichée
        base_ver = infos["tag_exact"] or infos["version"]
        details = []
        if branche_act not in ("main", "master"):
            if infos["commits_avance"] > 0:
                base_ver = f"{base_ver}+dev.{infos['commits_avance']}"
            details.append(f"branche {branche_act}")
        if infos["commit_court"]:
            if infos["date_commit"]:
                details.append(f"commit {infos['commit_court']} du {infos['date_commit']}")
            else:
                details.append(f"commit {infos['commit_court']}")
        if infos["modifs_locales"]:
            details.append("modifs locales")

        infos["version_affichee"] = (
            f"{base_ver} ({', '.join(details)})" if details else base_ver
        )

    # 2. Informations BDD
    if os.path.exists(bdd.DB_NAME):
        try:
            infos["taille_bdd_ko"] = round(os.path.getsize(bdd.DB_NAME) / 1024.0, 1)
        except OSError:
            infos["taille_bdd_ko"] = None

    # 3. Statut sauvegarde cloud
    try:
        cfg_cloud = cloud_backup.charger_config_cloud()
        if cfg_cloud.get("actif"):
            remote = cfg_cloud.get("remote") or "(non défini)"
            dossier = cfg_cloud.get("dossier_distant") or ""
            mode = cfg_cloud.get("mode") or "sync"
            cible = f"{remote}:{dossier}" if dossier else f"{remote}:"
            infos["cloud_resume"] = f"Active ({mode} -> {cible})"
        else:
            infos["cloud_resume"] = "Désactivée"
    except Exception:
        infos["cloud_resume"] = "Indisponible"

    return infos
