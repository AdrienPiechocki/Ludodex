#!/usr/bin/env python3
"""Valide les dépôts communautaires (succès : achievements/, auto-splitters : speedrun/) et
(re)génère leur index.json.

    python3 tools/build_index.py           écrit les index
    python3 tools/build_index.py --check   échoue si un index est périmé (CI)

Sortie ≠ 0 si un YAML est invalide ; les avertissements (coquilles, descriptions manquantes)
sont affichés sans faire échouer."""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import community, splits_repo  # noqa: E402


def update(root, index, check):
    """Écrit (ou contrôle) `root/index.json` ; renvoie 0 si tout va bien."""
    text = community.index_json(index)
    target = root / "index.json"
    n = len(index["games"])
    if check:
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            print(f"{target} périmé : lancez python3 tools/build_index.py", file=sys.stderr)
            return 1
        print(f"{root.name}/index.json à jour ({n} entrées)")
        return 0
    target.write_text(text, encoding="utf-8")
    print(f"{target}: {n} entrées")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="vérifie que index.json est à jour sans l'écrire")
    ap.add_argument("--dir", help="dossier des succès seul (sinon les deux dépôts)")
    args = ap.parse_args()
    root = pathlib.Path(args.dir or ROOT / "achievements")
    try:
        index, warnings = community.build_index(root)
        splits = None if args.dir else splits_repo.build_index(ROOT / "speedrun")
    except ValueError as e:
        print(f"ERREUR: {e}", file=sys.stderr)
        return 1
    for w in warnings:
        print(f"avertissement: {w}")
    status = update(root, index, args.check)
    if splits is not None:
        status |= update(ROOT / "speedrun", splits, args.check)
    return status


if __name__ == "__main__":
    sys.exit(main())
