"""Where the API wallet key comes from, and nothing else. Stdlib only.

Resolution order, first hit wins, and the source is reported without the value:

1. HYPERLIQUID_PRIVATE_KEY in the environment (Grok Bot's secret card, a systemd
   EnvironmentFile, a container secret).
2. HYPERGROK_KEY_COMMAND: a command line run without a shell whose stdout is the
   key. This is the secrets-manager hook; recipes in desk-operations. The command
   is split with shlex, given a 20 second budget, and its output is stripped.
3. HYPERGROK_KEY_FILE, else ~/.hyperliquid/api-wallet.key: a file the user created,
   which must be mode 600 (or 400) and owned by the current user, or it is refused.

The key never appears in logs, records or exceptions. `describe()` says which
source would be used; `load_key()` returns the key or raises KeyUnavailable.
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess

ENV_KEY = "HYPERLIQUID_PRIVATE_KEY"
ENV_COMMAND = "HYPERGROK_KEY_COMMAND"
ENV_FILE = "HYPERGROK_KEY_FILE"
DEFAULT_FILE = "~/.hyperliquid/api-wallet.key"
KEY_RE = re.compile(r"^(0x)?[0-9a-fA-F]{64}$")
COMMAND_TIMEOUT_S = 20

RECIPES = {
    "1password": "op read op://Trading/hyperliquid-api-wallet/private-key",
    "aws": "aws secretsmanager get-secret-value --secret-id hypergrok/api-wallet --query SecretString --output text",
    "gcp": "gcloud secrets versions access latest --secret hypergrok-api-wallet",
    "vault": "vault kv get -field=private_key secret/hypergrok/api-wallet",
    "doppler": "doppler secrets get HYPERLIQUID_PRIVATE_KEY --plain",
    "azure": "az keyvault secret show --vault-name hypergrok --name api-wallet --query value -o tsv",
}


class KeyUnavailable(Exception):
    pass


def _valid(key: str) -> str:
    key = key.strip()
    if not KEY_RE.match(key):
        raise KeyUnavailable("the value found is not a 32-byte hex private key")
    return key if key.startswith("0x") else "0x" + key


def _from_command(command: str) -> str:
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        raise KeyUnavailable(f"{ENV_COMMAND} could not be parsed: {exc}") from exc
    if not argv:
        raise KeyUnavailable(f"{ENV_COMMAND} is empty")
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise KeyUnavailable(f"{ENV_COMMAND} failed to run ({argv[0]}): {exc.__class__.__name__}") from exc
    if proc.returncode != 0:
        raise KeyUnavailable(f"{ENV_COMMAND} exited {proc.returncode} ({argv[0]}); stderr withheld")
    return _valid(proc.stdout)


def _from_file(path: str) -> str:
    path = os.path.expanduser(path)
    try:
        info = os.stat(path)
    except OSError as exc:
        raise KeyUnavailable(f"key file {path} not readable: {exc.__class__.__name__}") from exc
    if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise KeyUnavailable(f"key file {path} is group or world accessible; chmod 600 it")
    if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
        raise KeyUnavailable(f"key file {path} is not owned by the current user")
    with open(path, encoding="utf-8") as handle:
        return _valid(handle.read())


def describe() -> str:
    """Which source load_key() would use, without touching the value."""
    if os.environ.get(ENV_KEY):
        return f"environment ({ENV_KEY})"
    if os.environ.get(ENV_COMMAND):
        return f"command ({shlex.split(os.environ[ENV_COMMAND])[0] if os.environ[ENV_COMMAND].strip() else 'empty'})"
    path = os.path.expanduser(os.environ.get(ENV_FILE) or DEFAULT_FILE)
    return f"file ({path}, {'present' if os.path.exists(path) else 'absent'})"


def load_key() -> str:
    if os.environ.get(ENV_KEY):
        return _valid(os.environ[ENV_KEY])
    if os.environ.get(ENV_COMMAND, "").strip():
        return _from_command(os.environ[ENV_COMMAND])
    return _from_file(os.environ.get(ENV_FILE) or DEFAULT_FILE)
