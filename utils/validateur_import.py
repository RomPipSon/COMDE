#!/usr/bin/env python3
import csv
import os
import sqlite3

DB_NAME = os.path.join("data", "compta_perso.db")
FICHIER_PIVOT = "nouvelle_compta_pivot.csv"
EXERCICE_TEST = 2026  # Modifiez l'année selon l'exercice sur lequel vous importez


def tester_integration():
    """Vérifie à blanc si 100% des anciens comptes du fichier pivot possèdent

    une correspondance valide et nettoyée dans le plan de comptes de la BDD.
    """
    if not os.path.exists(FICHIER_PIVOT):
        print(f"❌ Erreur : Fichier pivot '{FICHIER_PIVOT}' introuvable.")
        print("Assurez-vous de générer d'abord ce fichier avec le convertisseur.")
        return

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    try:
        # 1. Chargement de la table de correspondance avec nettoyage TRIM() des espaces
        cursor.execute(
            """
            SELECT TRIM(ancien_compte), id_compte, libelle
            FROM plan_de_comptes
            WHERE annee = ? AND ancien_compte IS NOT NULL AND TRIM(ancien_compte) != '' AND est_racine = 0;
        """,
            (EXERCICE_TEST,),
        )

        # Indexation stricte en nettoyant les chaînes avec .strip()
        mapping_comptes = {
            str(row[0]).strip(): (row[1], row[2]) for row in cursor.fetchall()
        }
        print(
            f"ℹ️  {len(mapping_comptes)} correspondances chargées depuis la BDD pour l'exercice {EXERCICE_TEST}."
        )

        # 2. Analyse ligne par ligne du fichier pivot converti
        with open(FICHIER_PIVOT, mode="r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter=";")

            comptes_manquants = set()
            lignes_analysees = 0

            print("⏳ Analyse du fichier pivot en cours...")
            for idx, ln in enumerate(reader):
                lignes_analysees += 1
                # On applique également un .strip() sur la ligne lue par sécurité
                anc_cpt = ln["COMPTE_ANCIEN"].strip()

                # Test de transcodage
                if anc_cpt not in mapping_comptes:
                    comptes_manquants.add(anc_cpt)

        # 3. Édition du bilan comptable de contrôle
        print("\n================ BAC À SABLE COMPTABLE ================")
        print(f"   - Total des lignes analysées : {lignes_analysees}")

        if comptes_manquants:
            print(
                "   - Statut du contrôle         : ❌ ÉCHEC (Correspondances manquantes)"
            )
            print(
                f"\n⚠️  Les {len(comptes_manquants)} anciens comptes suivants n'ont pas d'équivalent pour {EXERCICE_TEST} :"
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
    tester_integration()
