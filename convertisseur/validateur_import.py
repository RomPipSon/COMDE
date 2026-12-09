# === DÉBUT MORCEAU 1/1 : VALIDATEUR D'IMPORT PIVOT ===
#!/usr/bin/env python3
import csv
import os
import sys

# Répertoire où se trouve le script de validation actuel
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Ajout de la racine du projet au PYTHONPATH pour importer core.bdd
BASE_DIR = os.path.dirname(SCRIPT_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from core.bdd import get_connection

FICHIER_PIVOT_DEFAUT = os.path.join(SCRIPT_DIR, "nouvelle_compta_pivot.csv")
EXERCICE_DEFAUT = 2026


def tester_integration(
    fichier_pivot: str = FICHIER_PIVOT_DEFAUT, exercice_cible: int = EXERCICE_DEFAUT
):
    """Vérifie à blanc si 100% des anciens comptes du fichier pivot possèdent
    une correspondance valide dans le plan de comptes de la BDD.
    """
    if not os.path.exists(fichier_pivot):
        print(f"❌ Erreur : Fichier pivot '{fichier_pivot}' introuvable.")
        print("Assurez-vous de générer d'abord ce fichier avec le convertisseur.")
        return

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            SELECT TRIM(ancien_compte) AS anc, id_compte, libelle
            FROM plan_de_comptes
            WHERE annee = ? AND ancien_compte IS NOT NULL AND TRIM(ancien_compte) != '' AND est_racine = 0;
        """,
            (exercice_cible,),
        )

        mapping_comptes = {
            str(row["anc"]).strip(): (row["id_compte"], row["libelle"])
            for row in cursor.fetchall()
        }
        print(
            f"ℹ️  {len(mapping_comptes)} correspondances chargées depuis la BDD pour l'exercice {exercice_cible}."
        )

        with open(fichier_pivot, mode="r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f, delimiter=";")

            comptes_manquants = set()
            lignes_analysees = 0

            print("⏳ Analyse du fichier pivot en cours...")
            for ln in reader:
                lignes_analysees += 1
                anc_cpt = (ln.get("COMPTE_ANCIEN") or "").strip()

                if anc_cpt not in mapping_comptes:
                    comptes_manquants.add(anc_cpt)

        print("\n================ BAC À SABLE COMPTABLE ================")
        print(f"   - Total des lignes analysées : {lignes_analysees}")

        if comptes_manquants:
            print(
                "   - Statut du contrôle         : ❌ ÉCHEC (Correspondances manquantes)"
            )
            print(
                f"\n⚠️  Les {len(comptes_manquants)} anciens comptes suivants n'ont pas d'équivalent pour {exercice_cible} :"
            )
            for cpt in sorted(comptes_manquants):
                print(f"     👉 Ancien compte : [{cpt}]")
            print(
                "\n💡 Solution : Ouvrez votre logiciel, allez dans 'Maintenance plan de comptes',"
            )
            print(
                "   sélectionnez le compte à 5 chiffres cible et utilisez la touche [M] pour lui"
            )
            print(
                "   associer cet ancien numéro. Les espaces masqués seront automatiquement gérés."
            )
        else:
            print(
                "   - Statut du contrôle         : ✅ VALIDÉ (100% des comptes sont prêts !)"
            )
            print(
                "\n🎉 Félicitations, le transcodage est parfait ! Vous pouvez ouvrir votre logiciel"
            )
            print(
                "   principal, aller dans le menu 'Opérations Diverses' [Code: 50] et lancer"
            )
            print("   l'intégration définitive en toute sécurité.")

    except Exception as e:
        print(f"❌ Erreur critique durant la phase de test : {e}")
    finally:
        conn.close()


if __name__ == "__main__":
    fichier = sys.argv[1] if len(sys.argv) >= 2 else FICHIER_PIVOT_DEFAUT
    annee = int(sys.argv[2]) if len(sys.argv) >= 3 else EXERCICE_DEFAUT
    tester_integration(fichier, annee)
# === FIN MORCEAU 1/1 : VALIDATEUR D'IMPORT PIVOT ===
