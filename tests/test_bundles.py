"""Synthetic package names exercise the packaging matrix without publishing fixtures."""
import sys
from pathlib import Path
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from bundles import bundle, LITE, STANDARD, FULL, MAP


class Bundles(unittest.TestCase):
    def test_matrix(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            packages = {name: root / (name + "_fixture.ipk") for name in FULL}
            for name, path in packages.items():
                path.write_bytes(name.encode())
            version = "0.4.0-1"
            with self.assertRaises(ValueError):
                bundle(root, version, packages, "v0.3.0")
            with self.assertRaises(ValueError):
                bundle(root, version, {k:v for k,v in packages.items() if k != MAP}, "v0.4.0")
            bundle(root, version, packages, "v0.4.0")
            for tier, keys in (("Lite", LITE), ("Standard", STANDARD), ("Full", FULL)):
                with zipfile.ZipFile(root / f"TPAC-{version}-{tier}.zip") as z:
                    self.assertEqual(z.namelist(), [packages[k].name for k in keys])
                    self.assertEqual(len(keys), {"Lite":3, "Standard":5, "Full":6}[tier])


if __name__ == "__main__":
    unittest.main()
