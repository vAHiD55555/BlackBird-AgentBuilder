import os
import unittest
from unittest import mock

from guardian.config import Settings


class PortFromEnvironmentTest(unittest.TestCase):
    def _port(self, **env):
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("GUARDIAN_PORT", "PORT", "SERVER_PORT")}
        clean.update(env)
        with mock.patch.dict(os.environ, clean, clear=True):
            return Settings.from_env().port

    def test_default_is_8080(self):
        self.assertEqual(self._port(), 8080)

    def test_hostless_port_variable(self):
        self.assertEqual(self._port(PORT="8000"), 8000)

    def test_bot_hosting_server_port_variable(self):
        self.assertEqual(self._port(SERVER_PORT="20123"), 20123)

    def test_guardian_port_wins(self):
        self.assertEqual(
            self._port(GUARDIAN_PORT="9090", PORT="8000", SERVER_PORT="20123"),
            9090,
        )


if __name__ == "__main__":
    unittest.main()
