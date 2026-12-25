"""Load Gateway credentials exclusively for the Backend process."""

import json
import os
import re

from pathlib import Path
from typing import Mapping


PROJECT_ROOT = Path(__file__).resolve().parents[3]

BACKEND_GATEWAY_ENV_FILE = (
    PROJECT_ROOT
    / "runtime"
    / "backend"
    / "config"
    / "gateway.env"
)

BACKEND_SERVICE = "backend"

# 每个 AI 进程只加载自身的网关身份。
AI_GATEWAY_CONFIG = {
    "orchestrator": ("orchestrator", "GATEWAY_SERVICE_TOKEN", "SVC-PLATFORM"),
    "org2-agents": ("org2", "ORG2_GATEWAY_TOKEN", "SVC-ORG2"),
    "org3-agents": ("org3", "ORG3_GATEWAY_TOKEN", "SVC-ORG3"),
    "ai-reviewer": ("org4", "ORG4_GATEWAY_TOKEN", "SVC-AI-REVIEWER"),
}

GATEWAY_SECRET_NAMES = frozenset({
    "BLOCKCHAIN_GATEWAY_TOKEN",
    "GATEWAY_USER_TOKENS",
})

EXPECTED_USER_IDS = frozenset({
    "USR-001",
    "USR-002",
    "USR-003",
    "USR-004",
    "USR-005",
})

TOKEN_PATTERN = re.compile(
    r"[a-f0-9]{64}"
)


class GatewayEnvironmentError(RuntimeError):
    """Invalid or unavailable Backend Gateway configuration."""


def reject_duplicate_json_keys(pairs):

    result = {}

    for key, value in pairs:

        if key in result:

            raise GatewayEnvironmentError(
                "Duplicate Gateway user credential entry."
            )

        result[key] = value

    return result


def validate_token(value):

    if (
        not isinstance(value, str)
        or TOKEN_PATTERN.fullmatch(value) is None
    ):

        raise GatewayEnvironmentError(
            "Invalid Gateway credential format."
        )

    return value


def validate_gateway_credentials(entries):

    if set(entries) != GATEWAY_SECRET_NAMES:

        raise GatewayEnvironmentError(
            "Unexpected Backend Gateway configuration fields."
        )

    platform_token = validate_token(
        entries["BLOCKCHAIN_GATEWAY_TOKEN"]
    )

    try:

        user_tokens = json.loads(
            entries["GATEWAY_USER_TOKENS"],
            object_pairs_hook=reject_duplicate_json_keys,
        )

    except (ValueError, TypeError):

        raise GatewayEnvironmentError(
            "Invalid Gateway user credential configuration."
        ) from None

    if not isinstance(user_tokens, dict):

        raise GatewayEnvironmentError(
            "Gateway user credentials must be an object."
        )

    if set(user_tokens) != EXPECTED_USER_IDS:

        raise GatewayEnvironmentError(
            "Unexpected Gateway user credential identities."
        )

    for token in user_tokens.values():

        validate_token(token)

    all_tokens = [
        platform_token,
        *user_tokens.values(),
    ]

    if len(set(all_tokens)) != len(all_tokens):

        raise GatewayEnvironmentError(
            "Duplicate Gateway credentials detected."
        )

    return {
        "BLOCKCHAIN_GATEWAY_TOKEN": platform_token,
        "GATEWAY_USER_TOKENS": json.dumps(
            user_tokens,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ),
    }


def read_backend_gateway_env(
    config_path: Path = BACKEND_GATEWAY_ENV_FILE,
):

    config_path = Path(config_path)

    try:

        content = config_path.read_text(
            encoding="utf-8-sig"
        )

    except (OSError, UnicodeError):

        raise GatewayEnvironmentError(
            "Backend Gateway credential file is unavailable."
        ) from None

    if len(content) > 16384:

        raise GatewayEnvironmentError(
            "Backend Gateway credential file is too large."
        )

    entries = {}

    for raw_line in content.splitlines():

        line = raw_line.strip()

        if not line or line.startswith("#"):

            continue

        name, separator, value = line.partition("=")

        if not separator:

            raise GatewayEnvironmentError(
                "Invalid Backend Gateway configuration entry."
            )

        name = name.strip()

        value = value.strip()

        if name not in GATEWAY_SECRET_NAMES:

            raise GatewayEnvironmentError(
                "Unexpected Backend Gateway configuration entry."
            )

        if name in entries:

            raise GatewayEnvironmentError(
                "Duplicate Backend Gateway configuration entry."
            )

        if value.startswith("'"):

            if (
                len(value) < 2
                or not value.endswith("'")
            ):

                raise GatewayEnvironmentError(
                    "Invalid quoted Gateway configuration value."
                )

            value = value[1:-1]

        entries[name] = value

    return validate_gateway_credentials(entries)


def build_service_environment(
    service_name: str,
    *,
    parent_environment: Mapping[str, str] | None = None,
    config_path: Path = BACKEND_GATEWAY_ENV_FILE,
    require_backend_gateway: bool = False,
    ai_config_root: Path = PROJECT_ROOT / "runtime",
):

    if parent_environment is None:

        parent_environment = os.environ

    # Windows 环境变量名称不区分大小写。
    # 因此统一使用大写名称进行敏感字段过滤。

    environment = {
        name: value
        for name, value in parent_environment.items()
        if name.upper() not in GATEWAY_SECRET_NAMES | {entry[1] for entry in AI_GATEWAY_CONFIG.values()}
    }

    if service_name in AI_GATEWAY_CONFIG:
        folder, name, _ = AI_GATEWAY_CONFIG[service_name]
        path = Path(ai_config_root) / folder / "config" / "gateway.env"
        if not path.exists() and not require_backend_gateway:
            return environment
        try:
            content = path.read_text(encoding="utf-8").strip()
        except OSError:
            raise GatewayEnvironmentError(f"Gateway configuration missing for {service_name}.") from None
        match = re.fullmatch(re.escape(name) + r"=([a-f0-9]{64})", content)
        if not match:
            raise GatewayEnvironmentError(f"Invalid Gateway configuration for {service_name}.")
        environment[name] = validate_token(match[1])
        return environment

    # 非 Backend 服务不得读取 Backend 专用凭证文件。

    if service_name != BACKEND_SERVICE:

        return environment

    config_path = Path(config_path)

    if (
        not require_backend_gateway
        and not config_path.exists()
    ):

        return environment

    credentials = read_backend_gateway_env(
        config_path
    )

    environment.update(credentials)

    return environment

# Legacy shared environment migration
import argparse

import hmac

import subprocess

import tempfile

ROOT_ENV = PROJECT_ROOT / '.env'

ENTRY_PATTERN = re.compile(b'^[ \\t]*(?:export[ \\t]+)?(BLOCKCHAIN_GATEWAY_TOKEN|GATEWAY_USER_TOKENS)[ \\t]*=[^\\r\\n]*(?:\\r\\n|\\n|\\r|$)', re.MULTILINE | re.IGNORECASE)

def require_ignored(target):
    result = subprocess.run(['git', 'check-ignore', '-q', '--', str(target.relative_to(PROJECT_ROOT))], cwd=PROJECT_ROOT, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError('Configuration path is not protected by Git ignore.')

def remove_legacy_entries(content):
    matches = list(ENTRY_PATTERN.finditer(content))
    names = [match.group(1).decode('ascii').upper() for match in matches]
    if len(names) != len(set(names)):
        raise RuntimeError('Duplicate legacy Gateway entries detected.')
    updated = ENTRY_PATTERN.sub(b'', content)
    return (updated, len(matches))

def verify_legacy_credentials(values, dedicated):
    for name, value in values.items():
        if name.upper() not in GATEWAY_SECRET_NAMES:
            continue
        if not value:
            continue
        if name.upper() == 'BLOCKCHAIN_GATEWAY_TOKEN':
            if not hmac.compare_digest(value, dedicated['BLOCKCHAIN_GATEWAY_TOKEN']):
                raise RuntimeError('Legacy platform credential does not match.')
        else:
            old_users = json.loads(value)
            new_users = json.loads(dedicated['GATEWAY_USER_TOKENS'])
            if old_users != new_users:
                raise RuntimeError('Legacy user credentials do not match.')

def parse_env_bytes(content):
    from dotenv import dotenv_values
    from io import StringIO
    return dotenv_values(stream=StringIO(content.decode('utf-8-sig')), interpolate=False)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    require_ignored(ROOT_ENV)
    dedicated = read_backend_gateway_env()
    print('[PASS] Dedicated Backend credentials available')
    original = ROOT_ENV.read_bytes()
    bom = b''
    body = original
    if body.startswith(b'\xef\xbb\xbf'):
        bom = body[:3]
        body = body[3:]
    before_values = parse_env_bytes(original)
    verify_legacy_credentials(before_values, dedicated)
    print('[PASS] Existing legacy credentials verified')
    updated_body, removed = remove_legacy_entries(body)
    updated = bom + updated_body
    after_values = parse_env_bytes(updated)
    if any((name.upper() in GATEWAY_SECRET_NAMES for name in after_values)):
        raise RuntimeError('Legacy credential entries remain.')
    expected = {name: value for name, value in before_values.items() if name.upper() not in GATEWAY_SECRET_NAMES}
    if after_values != expected:
        raise RuntimeError('Unrelated environment configuration changed.')
    print('[PASS] Unrelated environment configuration preserved')
    print(f'Legacy entries to remove: {removed}')
    if not args.apply:
        print('CHECK MODE: Root .env not modified.')
        return
    if updated == original:
        print('Root .env already clean.')
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', prefix='.env.gateway-cleanup-', dir=PROJECT_ROOT, delete=False) as handle:
            temporary = Path(handle.name)
            require_ignored(temporary)
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        if ROOT_ENV.read_bytes() != original:
            raise RuntimeError('Root .env changed during cleanup.')
        os.replace(temporary, ROOT_ENV)
        if ROOT_ENV.read_bytes() != updated:
            raise RuntimeError('Root .env verification failed.')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print('[PASS] Legacy Gateway credentials removed')
    print('No credentials printed.')
    print('ROOT ENVIRONMENT CLEANUP COMPLETED')

if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('ROOT ENVIRONMENT CLEANUP FAILED:', type(error).__name__)
        raise SystemExit(1) from None
