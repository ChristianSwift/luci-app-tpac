"""A failed direct fetch must never be treated as a successful build."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ci'))
import components as c


class FetchTests(unittest.TestCase):
    def test_permission_failure_stops_and_redacts(self):
        error = subprocess.CalledProcessError(128, ['git'], stderr=b'job token denied: sensitive')
        with patch.dict(os.environ, {'GITHUB_ACTIONS': 'true', 'GITLAB_CI': ''}), \
                patch.object(c, 'git', side_effect=[b'', error]):
            with self.assertRaisesRegex(SystemExit, r'job token access denied') as result:
                c.download(c.DASH, 'a' * 40)
            self.assertNotIn('sensitive', str(result.exception))

    def test_no_unverified_source(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c, 'download', return_value=[]):
            dest = Path(tmp) / 'component'
            for name in c.NAMES:
                with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                    c.extract(name, dest)
                self.assertFalse(dest.exists())


if __name__ == '__main__':
    unittest.main()
