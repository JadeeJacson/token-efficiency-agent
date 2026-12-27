"""Verify the real Windows credential store across a fresh Control Code process."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from control.credentials import CredentialError, WindowsCredentialStore


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager integration")
def test_saved_credential_is_loaded_by_new_control_code_process(tmp_path):
    repo = Path(__file__).resolve().parents[2]
    name = "cc_test_" + uuid4().hex
    url = "https://example.invalid/v1"
    secret = "dummy-test-key-for-credential-check"
    config = tmp_path / "config.toml"
    config.write_text(
        f'default_profile = "{name}"\n[profiles.{name}]\n'
        f'base_url = "{url}"\nmodel = "example-model"\n', encoding="utf-8"
    )
    store = WindowsCredentialStore()
    created = False
    try:
        try:
            store.set(name, url, secret)
            created = True
        except CredentialError:
            pytest.skip("Windows credential store unavailable in this logon session")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", NO_COLOR="1")
        process = subprocess.run(
            [sys.executable, str(repo / "main.py"), "--config", str(config), "--plain", "--tea"],
            input="/status\n/exit\n", capture_output=True, text=True, encoding="utf-8",
            cwd=repo, env=env, timeout=20,
        )
        assert process.returncode == 0, process.stderr
        assert "control-tea" in process.stdout
        assert secret not in process.stdout and secret not in process.stderr
        assert secret not in config.read_text(encoding="utf-8")
    finally:
        if created:
            store.delete(name, url)
