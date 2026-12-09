"""Gestion des sessions concurrentes (verrou partagé fcntl.flock) pour l'accès simultané via SSH.

Principes :
  - Chaque session ouverte détient un verrou PARTAGÉ (`LOCK_SH`) sur `data/.compta.lock`,
    permettant à plusieurs utilisateurs (Local + SSH sur le même PC hôte Linux) de travailler
    simultanément sur la base SQLite en mode WAL.
  - Un verrou court de coordination (`data/.compta.meta.lock`) permet de savoir exactement
    si l'on est la PREMIÈRE session à ouvrir (contrôle d'intégrité SHA-256 au démarrage)
    ou la DERNIÈRE session à fermer (checkpoint WAL + sauvegarde + mise à jour `.bdd_hash`).
  - Les opérations critiques exclusives (Clôture d'exercice, Import CSV, Resets Debug)
    vérifient `est_session_unique()` (promotion temporaire `LOCK_SH -> LOCK_EX | LOCK_NB`)
    pour refuser de s'exécuter tant qu'une seconde session est ouverte.
  - Grâce au verrou noyau Linux (`fcntl.flock`), toute coupure SSH brutale ou crash libère
    instantanément le verrou sans laisser de verrou fantôme.
"""

import fcntl
import os

import core.bdd as bdd

_VERROU_GLOBAL: "VerrouSession | None" = None


def chemin_fichier_verrou(lock_path: str | None = None) -> str:
    """Retourne le chemin du fichier verrou actif (par défaut data/.compta.lock)."""
    if lock_path:
        return lock_path
    return os.path.join(bdd.DATA_DIR, ".compta.lock")


class VerrouSession:
    """Gestionnaire de verrou partagé multi-sessions basé sur fcntl.flock."""

    def __init__(self, lock_path: str | None = None):
        self.chemin = chemin_fichier_verrou(lock_path)
        self.chemin_meta = f"{self.chemin}.meta"
        self._fd = None
        self.est_premiere_session = True

    def acquerir_partage(self) -> tuple[bool, bool]:
        """Acquiert une session partagée (autorise plusieurs sessions simultanées).

        Retourne :
            (True, est_premiere_session)
        """
        dossier = os.path.dirname(self.chemin)
        if dossier:
            os.makedirs(dossier, exist_ok=True)

        # Coordination courte pour déterminer atomiquement si on est la 1re session
        with open(self.chemin_meta, "a+", encoding="utf-8") as fd_meta:
            fcntl.flock(fd_meta.fileno(), fcntl.LOCK_EX)
            try:
                fd = open(self.chemin, "a+", encoding="utf-8")
                try:
                    # Tente un verrou exclusif non bloquant : réussit ssi aucune autre session n'est active
                    fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.est_premiere_session = True
                    # Rétrograde immédiatement en verrou partagé pour autoriser d'autres sessions
                    fcntl.flock(fd.fileno(), fcntl.LOCK_SH)
                except BlockingIOError:
                    # Au moins une autre session est déjà ouverte -> rejoindre en verrou partagé
                    self.est_premiere_session = False
                    fcntl.flock(fd.fileno(), fcntl.LOCK_SH)
                self._fd = fd
            finally:
                fcntl.flock(fd_meta.fileno(), fcntl.LOCK_UN)

        return True, self.est_premiere_session

    def est_session_unique(self) -> bool:
        """Vérifie sans bloquer si la session courante est la seule ouverte.

        Sous Linux, une tentative de promotion `LOCK_SH -> LOCK_EX | LOCK_NB` qui échoue
        peut relâcher le verrou partagé : on ré-acquiert donc immédiatement `LOCK_SH`
        en cas de `BlockingIOError` (sous protection du verrou court `.meta`).
        """
        if self._fd is None:
            return True
        with open(self.chemin_meta, "a+", encoding="utf-8") as fd_meta:
            fcntl.flock(fd_meta.fileno(), fcntl.LOCK_EX)
            try:
                try:
                    fcntl.flock(self._fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(self._fd.fileno(), fcntl.LOCK_SH)
                    return True
                except BlockingIOError:
                    fcntl.flock(self._fd.fileno(), fcntl.LOCK_SH)
                    return False
            finally:
                fcntl.flock(fd_meta.fileno(), fcntl.LOCK_UN)

    def promouvoir_pour_fermeture(self) -> bool:
        """Tente de prendre le verrou exclusif lors de la fermeture (True ssi dernière session)."""
        if self._fd is None:
            return True
        with open(self.chemin_meta, "a+", encoding="utf-8") as fd_meta:
            fcntl.flock(fd_meta.fileno(), fcntl.LOCK_EX)
            try:
                try:
                    fcntl.flock(self._fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except BlockingIOError:
                    return False
            finally:
                fcntl.flock(fd_meta.fileno(), fcntl.LOCK_UN)

    def liberer(self) -> None:
        """Libère proprement le verrou noyau et ferme le descripteur."""
        if self._fd is not None:
            try:
                fcntl.flock(self._fd.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                self._fd.close()
            except Exception:
                pass
            self._fd = None


def definir_verrou_actif(verrou: VerrouSession | None) -> None:
    """Enregistre le verrou de session global pour les contrôleurs UI/métier."""
    global _VERROU_GLOBAL
    _VERROU_GLOBAL = verrou


def est_premiere_session_active() -> bool:
    """Indique si la session courante était la première à démarrer (contrôle SHA-256 requis)."""
    if _VERROU_GLOBAL is None:
        return True
    return bool(_VERROU_GLOBAL.est_premiere_session)


def est_session_unique_active() -> bool:
    """Indique si aucune autre session n'est actuellement ouverte (requis pour clôture/reset)."""
    if _VERROU_GLOBAL is None:
        return True
    return _VERROU_GLOBAL.est_session_unique()


def promouvoir_derniere_session_active() -> bool:
    """Promeut le verrou en exclusif pour la sauvegarde finale si on est la dernière session."""
    if _VERROU_GLOBAL is None:
        return True
    return _VERROU_GLOBAL.promouvoir_pour_fermeture()
