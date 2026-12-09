#!/usr/bin/env bash
# Script de mise à jour sécurisée de l'installation locale depuis GitHub.
# Usage :
#   ./maj.sh          -> vérifie le verrou, sauvegarde la BDD et met à jour via git pull
#   ./maj.sh --check  -> vérifie uniquement l'état (verrou + fichiers locaux) sans modifier

set -euo pipefail

cd "$(dirname "$0")"

MODE_CHECK=0
if [[ "${1:-}" == "--check" ]]; then
    MODE_CHECK=1
fi

echo "============================================================"
echo "  Mise à jour du logiciel comptable (Git)"
echo "============================================================"

# 1. Vérifier que c'est bien un dépôt Git
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "[ERREUR] Ce dossier n'est pas un dépôt Git."
    exit 1
fi

# 2. Vérifier qu'aucune instance du logiciel n'est en cours d'exécution
#    (même mécanisme noyau fcntl.flock que core/verrou.py sur data/.compta.lock)
if [[ -f "data/.compta.lock" ]]; then
    if ! python3 -c '
import fcntl, sys
with open("data/.compta.lock", "r+") as f:
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except BlockingIOError:
        sys.exit(1)
' 2>/dev/null; then
        echo "[ERREUR] Le logiciel comptable semble actuellement ouvert."
        echo "         Fermez toutes les instances avant de lancer la mise à jour."
        exit 1
    fi
fi
echo "[OK] Aucune session active détectée."

# 3. Vérifier la présence de modifications locales sur les fichiers suivis par Git
MODIFS_LOCALES="$(git status --porcelain --untracked-files=no)"
STASH_CREE=0

if [[ -n "$MODIFS_LOCALES" ]]; then
    echo ""
    echo "[ATTENTION] Des fichiers suivis par Git ont été modifiés localement :"
    echo "$MODIFS_LOCALES"
    echo ""
    if [[ "$MODE_CHECK" -eq 1 ]]; then
        echo "[INFO] Mode --check : aucune modification effectuée."
        exit 0
    fi
    read -r -p "Mettre ces modifications de côté (git stash) puis les réappliquer après ? [o/N] " REPONSE
    if [[ "$REPONSE" =~ ^[oOyY]$ ]]; then
        git stash push -m "maj_auto_$(date +%Y%m%d_%H%M%S)"
        STASH_CREE=1
    else
        echo "[ANNULÉ] Mise à jour annulée pour préserver vos modifications locales."
        exit 1
    fi
else
    echo "[OK] Aucune modification locale bloquante."
fi

if [[ "$MODE_CHECK" -eq 1 ]]; then
    echo "[OK] Tout est prêt pour lancer ./maj.sh"
    exit 0
fi

# 4. Copie de sécurité rapide de la base de données avant mise à jour
if [[ -f "data/compta_perso.db" ]]; then
    DOSSIER_SAVBDD="$(python3 -c '
import os, core.parametres as p
print(p.obtenir_dossier_savbdd())
' 2>/dev/null || echo "data/SAVBDD")"
    mkdir -p "$DOSSIER_SAVBDD"
    HORODATAGE="$(date +%Y%m%d_%H%M%S)"
    COPIE_SECOURS="${DOSSIER_SAVBDD}/sav_avant_maj_${HORODATAGE}.db"
    cp -p "data/compta_perso.db" "$COPIE_SECOURS"
    echo "[OK] Sauvegarde de précaution créée : $COPIE_SECOURS"
fi

# 5. Mise à jour du code depuis GitHub (fast-forward uniquement pour éviter les fusions surprises)
echo ""
echo "Récupération des mises à jour depuis GitHub..."
if ! git pull --ff-only; then
    echo ""
    echo "[ERREUR] La mise à jour (git pull --ff-only) a échoué."
    if [[ "$STASH_CREE" -eq 1 ]]; then
        echo "         Vos modifications locales sont conservées dans 'git stash list'."
    fi
    exit 1
fi

# 6. Réapplication éventuelle des modifications locales mises de côté
if [[ "$STASH_CREE" -eq 1 ]]; then
    echo ""
    echo "Réapplication de vos modifications locales..."
    if ! git stash pop; then
        echo "[ATTENTION] Conflit lors de la réapplication de vos modifications locales."
        echo "            Vérifiez 'git status' pour résoudre le conflit manuellement."
        exit 1
    fi
fi

echo ""
echo "============================================================"
echo "[OK] Mise à jour terminée !"
echo "Version installée : $(git log -1 --format='%h - %s (%ad)' --date=short)"
echo "Vous pouvez relancer le logiciel avec : python3 main.py"
echo "============================================================"
