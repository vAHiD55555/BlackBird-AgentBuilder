"""Host runtime port compatibility tests."""

import os
import unittest
from unittest.mock import patch

from guardian.config import Settings


class HostPortConfigTests(unittest.TestCase):
    def test_generic_port_is_used_when_guardian_port_is_unset(self):
        with patch.dict(os.environ, {"PORT": "4312"}, clear=True):
            self.assertEqual(Settings.from_env().port, 4312)

    def test_bot_hosting_server_port_is_supported(self):
        with patch.dict(os.environ, {"SERVER_PORT": "4313"}, clear=True):
            self.assertEqual(Settings.from_env().port, 4313)

    def test_guardian_port_has_highest_priority(self):
        with patch.dict(os.environ, {
            "GUARDIAN_PORT": "4314",
            "PORT": "4312",
            "SERVER_PORT": "4313",
        }, clear=True):
            self.assertEqual(Settings.from_env().port, 4314)


if __name__ == "__main__":
    unittest.main()
