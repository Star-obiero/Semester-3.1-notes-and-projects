"""Patch an EXISTING notebook with the Market Structure & Forward-Looking Context section (idempotent).

    python tools/add_market_structure.py                     # patches the shipped *Upgraded.ipynb in place (backup: .bak)
    python tools/add_market_structure.py my.ipynb --out new.ipynb
"""
import argparse, glob, os, shutil, sys
import nbformat

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ms_cells import apply_upgrade

ap = argparse.ArgumentParser()
ap.add_argument("notebook", nargs="?", default=None)
ap.add_argument("--out", default=None)
a = ap.parse_args()
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
path = a.notebook or (glob.glob(os.path.join(root, "*Upgraded.ipynb")) or [None])[0]
if not path:
    sys.exit("no notebook given and no *Upgraded.ipynb found")
nb = nbformat.read(path, as_version=4)
rep = apply_upgrade(nb.cells)
print(rep)
if rep["status"] == "upgraded":
    out = a.out or path
    if out == path:
        shutil.copyfile(path, path + ".bak")
    nbformat.validate(nb)
    nbformat.write(nb, out)
    print("written", out, "cells:", len(nb.cells))
