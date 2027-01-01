import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gamefoundry.settings import _Settings


class SettingsTests(unittest.TestCase):
    def test_shared_dotenv_can_contain_unused_settings(self):
        # A local .env copied from an older checkout must not prevent startup.
        with tempfile.TemporaryDirectory() as directory:
            dotenv = Path(directory) / ".env"
            dotenv.write_text(
                "GAMEFOUNDRY_LAYOUT=smallClassic\n"
                "GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8002/mcp\n"
                "GAMEFOUNDRY_UNUSED_LEGACY_SETTING=ignored\n"
                "UNRELATED_KEY=ignored\n"
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = _Settings(_env_file=dotenv)
            self.assertEqual(settings.layout, "smallClassic.lay")
            self.assertEqual(str(settings.mcp_server_url), "http://127.0.0.1:8002/mcp")
            self.assertNotIn("unused_legacy_setting", settings.model_dump())
