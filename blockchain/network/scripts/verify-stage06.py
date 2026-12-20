from upgrade_chaincode import Source, Build, Artifacts, PackageIntegrity, Packaging, Authorization, OperationState, Guard, History, Runner, Baseline, Preflight
from backend_gateway_env import BACKEND_GATEWAY_ENV_FILE, PROJECT_ROOT, GatewayEnvironmentError, build_service_environment, read_backend_gateway_env
from backend_gateway_env import PROJECT_ROOT, BACKEND_GATEWAY_ENV_FILE, EXPECTED_USER_IDS, read_backend_gateway_env
from backend_gateway_env import PROJECT_ROOT, GATEWAY_SECRET_NAMES, read_backend_gateway_env
def dotenv_values(*args, **kwargs):
    from dotenv import dotenv_values as load
    return load(*args, **kwargs)
from pathlib import Path
from unittest.mock import patch
import base64
import copy
import hashlib
import hmac
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile


class TestCredentials:
    'Verify Backend Gateway environment isolation using synthetic tokens.'

    json = json

    tempfile = tempfile

    Path = Path

    BACKEND_GATEWAY_ENV_FILE = BACKEND_GATEWAY_ENV_FILE

    PROJECT_ROOT = PROJECT_ROOT

    GatewayEnvironmentError = GatewayEnvironmentError

    build_service_environment = build_service_environment

    read_backend_gateway_env = read_backend_gateway_env

    PASSED = 0

    PLATFORM_TOKEN = 'a' * 64

    USER_TOKENS = {'USR-001': 'b' * 64, 'USR-002': 'c' * 64, 'USR-003': 'd' * 64, 'USR-004': 'e' * 64, 'USR-005': 'f' * 64}

    PARENT_ENV = {'PATH': 'synthetic-path', 'POSTGRES_HOST': '127.0.0.1', 'BLOCKCHAIN_GATEWAY_TOKEN': 'inherited-token', 'GATEWAY_USER_TOKENS': 'inherited-users', 'blockchain_gateway_token': 'lowercase-token'}

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestCredentials.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_error(action, name):
        try:
            action()
        except TestCredentials.GatewayEnvironmentError:
            TestCredentials.check(True, name)
            return
        raise AssertionError(f'{name}: expected GatewayEnvironmentError')

    @staticmethod
    def write_config(target, platform_token=PLATFORM_TOKEN, user_tokens=None, extra=''):
        if user_tokens is None:
            user_tokens = TestCredentials.USER_TOKENS
        user_json = TestCredentials.json.dumps(user_tokens, separators=(',', ':'))
        target.write_text(f"BLOCKCHAIN_GATEWAY_TOKEN={platform_token}\nGATEWAY_USER_TOKENS='{user_json}'\n{extra}", encoding='utf-8')

    @staticmethod
    def main():
        print('\n===== BACKEND GATEWAY ENVIRONMENT TESTS =====')
        with TestCredentials.tempfile.TemporaryDirectory() as directory:
            root = TestCredentials.Path(directory)
            config = root / 'gateway.env'
            missing = root / 'missing.env'
            TestCredentials.write_config(config)
            credentials = TestCredentials.read_backend_gateway_env(config)
            TestCredentials.check(credentials['BLOCKCHAIN_GATEWAY_TOKEN'] == TestCredentials.PLATFORM_TOKEN, 'Platform credential loaded')
            TestCredentials.check(TestCredentials.json.loads(credentials['GATEWAY_USER_TOKENS']) == TestCredentials.USER_TOKENS, 'Five user credentials loaded')
            TestCredentials.check(len(credentials) == 2, 'Only expected configuration fields loaded')
            backend = TestCredentials.build_service_environment('backend', parent_environment=TestCredentials.PARENT_ENV, config_path=config, require_backend_gateway=True)
            TestCredentials.check(backend['BLOCKCHAIN_GATEWAY_TOKEN'] == TestCredentials.PLATFORM_TOKEN, 'Backend receives dedicated platform credential')
            TestCredentials.check(TestCredentials.json.loads(backend['GATEWAY_USER_TOKENS']) == TestCredentials.USER_TOKENS, 'Backend receives dedicated user credentials')
            TestCredentials.check(backend['PATH'] == TestCredentials.PARENT_ENV['PATH'] and backend['POSTGRES_HOST'] == TestCredentials.PARENT_ENV['POSTGRES_HOST'], 'Common environment preserved')
            TestCredentials.check('blockchain_gateway_token' not in backend, 'Inherited lowercase credential removed')
            TestCredentials.check(TestCredentials.PARENT_ENV['BLOCKCHAIN_GATEWAY_TOKEN'] == 'inherited-token', 'Parent environment not modified')
            for service in ('frontend', 'orchestrator', 'org2-agents', 'org3-agents', 'ai-reviewer', 'blockchain-gateway'):
                environment = TestCredentials.build_service_environment(service, parent_environment=TestCredentials.PARENT_ENV, config_path=missing, require_backend_gateway=True)
                TestCredentials.check(not any((key.upper() in {'BLOCKCHAIN_GATEWAY_TOKEN', 'GATEWAY_USER_TOKENS'} for key in environment)), f'{service}: Backend credentials excluded')
            offline = TestCredentials.build_service_environment('backend', parent_environment=TestCredentials.PARENT_ENV, config_path=missing)
            TestCredentials.check(not any((key.upper() in {'BLOCKCHAIN_GATEWAY_TOKEN', 'GATEWAY_USER_TOKENS'} for key in offline)), 'Offline Backend does not inherit credentials')
            TestCredentials.expect_error(lambda: TestCredentials.build_service_environment('backend', parent_environment=TestCredentials.PARENT_ENV, config_path=missing, require_backend_gateway=True), 'Required Backend credentials fail closed')
            TestCredentials.write_config(config, platform_token='invalid')
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Invalid platform credential rejected')
            TestCredentials.write_config(config, user_tokens={**TestCredentials.USER_TOKENS, 'USR-001': 'invalid'})
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Invalid user credential rejected')
            incomplete = dict(TestCredentials.USER_TOKENS)
            del incomplete['USR-005']
            TestCredentials.write_config(config, user_tokens=incomplete)
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Missing user identity rejected')
            TestCredentials.write_config(config, user_tokens={**TestCredentials.USER_TOKENS, 'SVC-ORG2': '1' * 64})
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Unexpected service identity rejected')
            TestCredentials.write_config(config, user_tokens={**TestCredentials.USER_TOKENS, 'USR-001': TestCredentials.PLATFORM_TOKEN})
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Duplicate platform and user credential rejected')
            TestCredentials.write_config(config, user_tokens={**TestCredentials.USER_TOKENS, 'USR-002': TestCredentials.USER_TOKENS['USR-001']})
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Duplicate user credentials rejected')
            TestCredentials.write_config(config, extra=f'BLOCKCHAIN_GATEWAY_TOKEN={TestCredentials.PLATFORM_TOKEN}\n')
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Duplicate environment entry rejected')
            TestCredentials.write_config(config, extra='UNEXPECTED_FIELD=value\n')
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Unexpected environment entry rejected')
            config.write_text(f"BLOCKCHAIN_GATEWAY_TOKEN={TestCredentials.PLATFORM_TOKEN}\nGATEWAY_USER_TOKENS='{{invalid-json}}'\n", encoding='utf-8')
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Malformed JSON rejected')
            duplicate_json = TestCredentials.json.dumps(TestCredentials.USER_TOKENS)
            duplicate_json = duplicate_json[:-1] + f''', "USR-001": "{TestCredentials.USER_TOKENS['USR-001']}"''' + '}'
            config.write_text(f"BLOCKCHAIN_GATEWAY_TOKEN={TestCredentials.PLATFORM_TOKEN}\nGATEWAY_USER_TOKENS='{duplicate_json}'\n", encoding='utf-8')
            TestCredentials.expect_error(lambda: TestCredentials.read_backend_gateway_env(config), 'Duplicate JSON identity rejected')
            TestCredentials.check(TestCredentials.BACKEND_GATEWAY_ENV_FILE == TestCredentials.PROJECT_ROOT / 'runtime' / 'backend' / 'config' / 'gateway.env', 'Dedicated configuration path correct')
        print('\n===== TEST SUMMARY =====')
        if TestCredentials.PASSED != 27:
            raise AssertionError(f'Unexpected test count: {TestCredentials.PASSED}')
        print(f'Backend Gateway environment tests: {TestCredentials.PASSED}/27')
        print('ALL BACKEND GATEWAY ENVIRONMENT TESTS PASSED')


class TestStartup:
    'Verify actual dev.py service environment injection.'

    importlib = importlib

    os = os

    sys = sys

    patch = patch

    dotenv_values = dotenv_values

    PROJECT_ROOT = PROJECT_ROOT

    GATEWAY_SECRET_NAMES = GATEWAY_SECRET_NAMES

    read_backend_gateway_env = read_backend_gateway_env

    PASSED = 0

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestStartup.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def load_dev_module():
        spec = TestStartup.importlib.util.spec_from_file_location('trustagent_dev', TestStartup.PROJECT_ROOT / 'dev.py')
        if spec is None or spec.loader is None:
            raise RuntimeError('Cannot load dev.py')
        module = TestStartup.importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    @staticmethod
    def contains_gateway_credentials(environment):
        return any((name.upper() in TestStartup.GATEWAY_SECRET_NAMES for name in environment))

    class MockProcess:

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    @staticmethod
    def main():
        print('\n===== BACKEND STARTUP ISOLATION TESTS =====')
        root_values = TestStartup.dotenv_values(TestStartup.PROJECT_ROOT / '.env', interpolate=False, encoding='utf-8-sig')
        TestStartup.check(not TestStartup.contains_gateway_credentials(root_values), 'Root .env contains no legacy Gateway credentials')
        credentials = TestStartup.read_backend_gateway_env()
        dev = TestStartup.load_dev_module()
        captured = {}

        def fake_popen(command, *, cwd, env):
            if cwd == TestStartup.PROJECT_ROOT / 'frontend':
                service = 'frontend'
            elif cwd == TestStartup.PROJECT_ROOT / 'blockchain/gateway':
                service = 'blockchain-gateway'
            else:
                module_name = command[3].split(':')[0]
                service = next((name for name, module in dev.MODULES.items() if module == module_name))
            captured[service] = dict(env)
            return TestStartup.MockProcess()
        with TestStartup.patch.dict(TestStartup.os.environ, {'BLOCKCHAIN_GATEWAY_TOKEN': 'synthetic-inherited-platform', 'GATEWAY_USER_TOKENS': 'synthetic-inherited-users'}):
            with TestStartup.patch.object(TestStartup.sys, 'argv', ['dev.py', '--check', '--external-gateway']), TestStartup.patch.object(dev, 'require_external_gateway'), TestStartup.patch.object(dev, 'require_free_port'), TestStartup.patch.object(dev, 'check'), TestStartup.patch.object(dev.subprocess, 'Popen', side_effect=fake_popen):
                dev.main()
        expected_services = {'backend', 'orchestrator', 'org2-agents', 'org3-agents', 'ai-reviewer', 'frontend'}
        TestStartup.check(set(captured) == expected_services, 'External Gateway startup selects six local processes')
        backend = captured['backend']
        TestStartup.check(backend['BLOCKCHAIN_GATEWAY_TOKEN'] == credentials['BLOCKCHAIN_GATEWAY_TOKEN'], 'Actual Backend launch receives dedicated platform token')
        TestStartup.check(backend['GATEWAY_USER_TOKENS'] == credentials['GATEWAY_USER_TOKENS'], 'Actual Backend launch receives dedicated user tokens')
        for service in sorted(expected_services - {'backend'}):
            TestStartup.check(not TestStartup.contains_gateway_credentials(captured[service]), f'{service}: Backend credentials not inherited')
        TestStartup.check('blockchain-gateway' not in captured, 'External Gateway process is not recreated')
        with TestStartup.patch.object(TestStartup.sys, 'argv', ['dev.py', '--check', '--external-gateway']), TestStartup.patch.object(dev, 'require_external_gateway'), TestStartup.patch.object(dev, 'require_free_port'), TestStartup.patch.object(dev, 'build_service_environment', side_effect=dev.GatewayEnvironmentError('Synthetic missing credentials')), TestStartup.patch.object(dev.subprocess, 'Popen') as popen:
            rejected = False
            try:
                dev.main()
            except SystemExit:
                rejected = True
            TestStartup.check(rejected and popen.call_count == 0, 'Invalid configuration stops startup before child creation')
        if TestStartup.PASSED != 11:
            raise AssertionError(f'Unexpected test count: {TestStartup.PASSED}')
        print(f'\nBackend startup isolation tests: {TestStartup.PASSED}/11')
        print('ALL BACKEND STARTUP ISOLATION TESTS PASSED')


class TestMigration:
    'Verify dedicated Backend credentials without exposing token values.'

    hmac = hmac

    json = json

    re = re

    subprocess = subprocess

    PROJECT_ROOT = PROJECT_ROOT

    BACKEND_GATEWAY_ENV_FILE = BACKEND_GATEWAY_ENV_FILE

    EXPECTED_USER_IDS = EXPECTED_USER_IDS

    read_backend_gateway_env = read_backend_gateway_env

    ACTOR_FILE = PROJECT_ROOT / 'runtime' / 'gateway' / 'config' / 'actors.env'

    PASSED = 0

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestMigration.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def main():
        print('\n===== BACKEND CREDENTIAL MIGRATION TESTS =====')
        TestMigration.check(TestMigration.BACKEND_GATEWAY_ENV_FILE.is_file(), 'Dedicated Backend credential file exists')
        ignored = TestMigration.subprocess.run(['git', 'check-ignore', '-q', '--', str(TestMigration.BACKEND_GATEWAY_ENV_FILE.relative_to(TestMigration.PROJECT_ROOT))], cwd=TestMigration.PROJECT_ROOT, capture_output=True)
        TestMigration.check(ignored.returncode == 0, 'Dedicated credential file protected by Git ignore')
        credentials = TestMigration.read_backend_gateway_env()
        TestMigration.check(set(credentials) == {'BLOCKCHAIN_GATEWAY_TOKEN', 'GATEWAY_USER_TOKENS'}, 'Dedicated file contains only Backend configuration')
        actor_content = TestMigration.ACTOR_FILE.read_text(encoding='utf-8-sig').strip()
        match = TestMigration.re.fullmatch("GATEWAY_ACTOR_TOKENS='(.+)'", actor_content)
        TestMigration.check(match is not None, 'Gateway actor configuration readable')
        actors = TestMigration.json.loads(match.group(1))
        TestMigration.check(TestMigration.hmac.compare_digest(credentials['BLOCKCHAIN_GATEWAY_TOKEN'], actors['SVC-PLATFORM']), 'Existing platform credential preserved')
        users = TestMigration.json.loads(credentials['GATEWAY_USER_TOKENS'])
        for user_id in sorted(TestMigration.EXPECTED_USER_IDS):
            TestMigration.check(TestMigration.hmac.compare_digest(users[user_id], actors[user_id]), f'{user_id}: existing credential preserved')
        TestMigration.check(set(users) == TestMigration.EXPECTED_USER_IDS, 'No AI service identities included')
        directory = TestMigration.BACKEND_GATEWAY_ENV_FILE.parent
        leftovers = [item for item in directory.iterdir() if item.name.startswith('gateway.env.tmp-') or item.name.startswith('gateway.env.backup-')]
        TestMigration.check(not leftovers, 'No temporary credential copies remain')
        if TestMigration.PASSED != 12:
            raise AssertionError('Unexpected migration test count')
        print(f'\nBackend credential migration tests: {TestMigration.PASSED}/12')
        print('ALL BACKEND CREDENTIAL MIGRATION TESTS PASSED')


class TestSource:
    'Test upgrade source integrity with synthetic archives.'

    importlib = importlib

    tempfile = tempfile

    zipfile = zipfile

    Path = Path

    patch = patch

    MODULE_PATH = Path(__file__).resolve().parent / 'upgrade_chaincode.py'

    integrity = Source

    PASSED = 0

    SOURCE_FILE = 'blockchain/chaincode/index.ts'

    SOURCE_CONTENT = b'synthetic source\n'

    OBJECT_ID = 'a' * 40

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestSource.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except TestSource.integrity.SourceIntegrityError:
            TestSource.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def write_archive(path, entries):
        with TestSource.zipfile.ZipFile(path, 'w') as archive:
            for filename, content in entries:
                archive.writestr(filename, content)

    @staticmethod
    def main():
        print('\n===== UPGRADE SOURCE INTEGRITY TESTS =====')
        manifest = {'schema_version': 1, 'source_ref': 'origin/main', 'main_commit_at_export': 'a' * 40, 'source_commit': 'b' * 40, 'baseline_commit': 'c' * 40, 'chaincode_tree': 'd' * 40, 'archive_sha256': 'e' * 64, 'exported_at': '2026-01-01T00:00:00Z'}
        TestSource.check(TestSource.integrity.validate_manifest(manifest) == manifest, 'Valid source manifest accepted')
        for field, value, label in (('schema_version', 2, 'Unsupported manifest version rejected'), ('source_ref', 'personal-branch', 'Personal source reference rejected'), ('source_commit', 'invalid', 'Invalid source commit rejected'), ('chaincode_tree', 'invalid', 'Invalid tree hash rejected'), ('archive_sha256', 'invalid', 'Invalid archive hash rejected')):
            TestSource.expect_rejected(lambda: TestSource.integrity.validate_manifest({**manifest, field: value}), label)
        TestSource.expect_rejected(lambda: TestSource.integrity.validate_manifest({**manifest, 'unexpected': True}), 'Unexpected manifest field rejected')
        TestSource.expect_rejected(lambda: TestSource.integrity.reject_duplicate_keys([('source_commit', 'a'), ('source_commit', 'b')]), 'Duplicate manifest field rejected')
        TestSource.check(TestSource.integrity.validate_archive_path(TestSource.SOURCE_FILE) == TestSource.SOURCE_FILE, 'Valid chaincode path accepted')
        for path, label in (('../index.ts', 'Parent traversal rejected'), ('/blockchain/chaincode/index.ts', 'Absolute path rejected'), ('C:/blockchain/chaincode/index.ts', 'Windows drive path rejected'), ('blockchain\\chaincode\\index.ts', 'Backslash path rejected'), ('backend/app/main.py', 'Unrelated source directory rejected'), ('blockchain/chaincode/dist/index.js', 'Committed dist artifact rejected'), ('blockchain/chaincode/node_modules/a.js', 'Committed dependency directory rejected'), ('blockchain/chaincode/index.ts.', 'Unsafe Windows trailing dot rejected')):
            TestSource.expect_rejected(lambda: TestSource.integrity.validate_archive_path(path), label)
        with TestSource.tempfile.TemporaryDirectory() as directory:
            archive_path = TestSource.Path(directory) / 'source.zip'
            committed_files = {TestSource.SOURCE_FILE: TestSource.OBJECT_ID}
            with TestSource.patch.object(TestSource.integrity, 'git_bytes', return_value=TestSource.SOURCE_CONTENT):
                TestSource.write_archive(archive_path, [(TestSource.SOURCE_FILE, TestSource.SOURCE_CONTENT)])
                TestSource.check(TestSource.integrity.verify_archive_contents(archive_path, committed_files) == 1, 'Archive matches committed source')
                original_hash = TestSource.integrity.sha256_file(archive_path)
                TestSource.write_archive(archive_path, [(TestSource.SOURCE_FILE, b'modified source')])
                TestSource.check(TestSource.integrity.sha256_file(archive_path) != original_hash, 'Archive modification changes SHA256')
                TestSource.expect_rejected(lambda: TestSource.integrity.verify_archive_contents(archive_path, committed_files), 'Modified source rejected independently of archive hash')
                TestSource.write_archive(archive_path, [(TestSource.SOURCE_FILE, TestSource.SOURCE_CONTENT), ('blockchain/chaincode/extra.ts', b'extra')])
                TestSource.expect_rejected(lambda: TestSource.integrity.verify_archive_contents(archive_path, committed_files), 'Unexpected archive file rejected')
                TestSource.write_archive(archive_path, [])
                TestSource.expect_rejected(lambda: TestSource.integrity.verify_archive_contents(archive_path, committed_files), 'Missing committed file rejected')
                TestSource.write_archive(archive_path, [(TestSource.SOURCE_FILE, TestSource.SOURCE_CONTENT), ('blockchain/chaincode/INDEX.ts', TestSource.SOURCE_CONTENT)])
                TestSource.expect_rejected(lambda: TestSource.integrity.verify_archive_contents(archive_path, committed_files), 'Windows case-conflicting paths rejected')
                with TestSource.zipfile.ZipFile(archive_path, 'w') as archive:
                    entry = TestSource.zipfile.ZipInfo(TestSource.SOURCE_FILE)
                    entry.create_system = 3
                    entry.external_attr = 41471 << 16
                    archive.writestr(entry, 'target.ts')
                TestSource.expect_rejected(lambda: TestSource.integrity.verify_archive_contents(archive_path, committed_files), 'Symbolic link archive entry rejected')
        TestSource.expect_rejected(lambda: TestSource.integrity.verify_source('feat/05-fabric-gateway'), 'Non-commit source identifier rejected')
        if TestSource.PASSED != 25:
            raise AssertionError(f'Unexpected test count: {TestSource.PASSED}')
        print(f'\nUpgrade source integrity tests: {TestSource.PASSED}/25')
        print('ALL UPGRADE SOURCE INTEGRITY TESTS PASSED')


class TestBuild:
    'Test isolated chaincode build execution without installing dependencies.'

    hashlib = hashlib

    importlib = importlib

    io = io

    json = json

    os = os

    tempfile = tempfile

    zipfile = zipfile

    Path = Path

    patch = patch

    builder = Build

    PASSED = 0

    COMMIT = 'a' * 40

    CHAINCODE = 'blockchain/chaincode'

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestBuild.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestBuild.builder.BuildError, TestBuild.builder.integrity.SourceIntegrityError):
            TestBuild.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def make_archive(entries):
        buffer = TestBuild.io.BytesIO()
        with TestBuild.zipfile.ZipFile(buffer, 'w') as archive:
            for filename, content in entries:
                archive.writestr(filename, content)
        return buffer.getvalue()

    @staticmethod
    def main():
        print('\n===== ISOLATED CHAINCODE BUILD TESTS =====')
        TestBuild.check(TestBuild.builder.validate_windows_path(f'{TestBuild.CHAINCODE}/index.ts') == f'{TestBuild.CHAINCODE}/index.ts', 'Valid Windows source path accepted')
        for filename in ('CON.ts', 'NUL.json', 'COM1.txt', 'LPT9.js', 'invalid?.ts', 'invalid|name.ts', 'COM¹.ts'):
            TestBuild.expect_rejected(lambda: TestBuild.builder.validate_windows_path(f'{TestBuild.CHAINCODE}/{filename}'), f'Unsafe Windows filename rejected: {filename}')
        with TestBuild.patch.dict(TestBuild.os.environ, {'BLOCKCHAIN_GATEWAY_TOKEN': 'synthetic', 'GATEWAY_USER_TOKENS': 'synthetic', 'GATEWAY_ACTOR_TOKENS': 'synthetic', 'SIGNER_INTERNAL_TOKEN': 'synthetic', 'JWT_SECRET': 'synthetic', 'LLM_API_KEY': 'synthetic', 'NODE_OPTIONS': '--require unwanted.js'}):
            environment = TestBuild.builder.build_environment()
            for name in ('BLOCKCHAIN_GATEWAY_TOKEN', 'GATEWAY_USER_TOKENS', 'GATEWAY_ACTOR_TOKENS', 'SIGNER_INTERNAL_TOKEN', 'JWT_SECRET', 'LLM_API_KEY', 'NODE_OPTIONS'):
                TestBuild.check(name not in environment, f'Build environment excludes {name}')
        TestBuild.check(environment['NPM_CONFIG_IGNORE_SCRIPTS'] == 'true', 'Dependency lifecycle scripts disabled')
        entries = [(f'{TestBuild.CHAINCODE}/package.json', TestBuild.json.dumps({'main': 'dist/index.js', 'scripts': {'build': 'tsc'}})), (f'{TestBuild.CHAINCODE}/package-lock.json', '{}'), (f'{TestBuild.CHAINCODE}/tsconfig.json', '{}'), (f'{TestBuild.CHAINCODE}/index.ts', 'synthetic source')]
        content = TestBuild.make_archive(entries)
        verified = {'source_commit': TestBuild.COMMIT, 'chaincode_tree': 'b' * 40, 'archive_sha256': TestBuild.hashlib.sha256(content).hexdigest(), 'verified_files': len(entries)}
        with TestBuild.tempfile.TemporaryDirectory() as root:
            root = TestBuild.Path(root)
            destination = root / 'extract'
            destination.mkdir()
            TestBuild.builder.extract_verified_archive(content, destination)
            TestBuild.check((destination / TestBuild.CHAINCODE / 'index.ts').read_text() == 'synthetic source', 'Verified archive extracted correctly')
            TestBuild.expect_rejected(lambda: TestBuild.builder.extract_verified_archive(content, destination), 'Nonempty extraction directory rejected')
            unsafe_destination = root / 'unsafe'
            unsafe_destination.mkdir()
            unsafe_archive = TestBuild.make_archive([(f'{TestBuild.CHAINCODE}/CON.ts', 'invalid')])
            TestBuild.expect_rejected(lambda: TestBuild.builder.extract_verified_archive(unsafe_archive, unsafe_destination), 'Unsafe archive rejected before extraction')
            TestBuild.check(not any(unsafe_destination.iterdir()), 'Rejected archive created no extracted files')
            limited_destination = root / 'limited'
            limited_destination.mkdir()
            with TestBuild.patch.object(TestBuild.builder, 'MAX_EXTRACTED_BYTES', 1):
                TestBuild.expect_rejected(lambda: TestBuild.builder.extract_verified_archive(content, limited_destination), 'Oversized extraction rejected')
            upgrade_root = root / 'upgrade'
            source_directory = upgrade_root / TestBuild.COMMIT
            source_directory.mkdir(parents=True)
            build_directory = source_directory / 'build'

            def fake_build(chaincode_directory):
                dist = chaincode_directory / 'dist'
                dist.mkdir()
                (dist / 'index.js').write_text('synthetic compiled output', encoding='utf-8')
            with TestBuild.patch.object(TestBuild.builder, 'UPGRADE_ROOT', upgrade_root), TestBuild.patch.object(TestBuild.builder, 'read_verified_archive', return_value=(verified, content)), TestBuild.patch.object(TestBuild.builder, 'assert_ignored'), TestBuild.patch.object(TestBuild.builder, 'run_build_commands', side_effect=fake_build) as build_commands:
                TestBuild.builder.execute_build(TestBuild.COMMIT, apply=False)
                TestBuild.check(build_commands.call_count == 0 and (not build_directory.exists()), 'Check mode performs no build')
                TestBuild.builder.execute_build(TestBuild.COMMIT, apply=True)
                TestBuild.check(build_commands.call_count == 1, 'Apply mode executes build exactly once')
                TestBuild.check((build_directory / TestBuild.CHAINCODE / 'dist/index.js').is_file(), 'Successful build published')
                manifest = TestBuild.json.loads((build_directory / 'build-manifest.json').read_text(encoding='utf-8'))
                TestBuild.check(manifest['source_commit'] == TestBuild.COMMIT and manifest['archive_sha256'] == verified['archive_sha256'], 'Build manifest preserves source provenance')
                TestBuild.check(set(manifest['artifacts']) == {'package.json', 'package-lock.json', 'dist/index.js'}, 'Build manifest records packaging artifacts')
                artifact = build_directory / TestBuild.CHAINCODE / 'dist/index.js'
                TestBuild.check(manifest['artifacts']['dist/index.js']['sha256'] == TestBuild.builder.integrity.sha256_file(artifact), 'Compiled artifact hash verified')
                TestBuild.expect_rejected(lambda: TestBuild.builder.execute_build(TestBuild.COMMIT, apply=True), 'Existing build cannot be overwritten')
            failed_commit = 'c' * 40
            failed_directory = upgrade_root / failed_commit
            failed_directory.mkdir()
            with TestBuild.patch.object(TestBuild.builder, 'UPGRADE_ROOT', upgrade_root), TestBuild.patch.object(TestBuild.builder, 'read_verified_archive', return_value=({**verified, 'source_commit': failed_commit}, content)), TestBuild.patch.object(TestBuild.builder, 'assert_ignored'), TestBuild.patch.object(TestBuild.builder, 'run_build_commands', side_effect=TestBuild.builder.BuildError('Synthetic compilation failure')):
                TestBuild.expect_rejected(lambda: TestBuild.builder.execute_build(failed_commit, apply=True), 'Compilation failure propagated')
                TestBuild.check(not (failed_directory / 'build').exists(), 'Failed build not published')
                TestBuild.check(not list(failed_directory.glob('build-staging-*')), 'Failed build staging directory cleaned')
        TestBuild.expect_rejected(lambda: TestBuild.builder.read_verified_archive('feat/05-fabric-gateway'), 'Invalid source reference rejected before build')
        if TestBuild.PASSED != 32:
            raise AssertionError(f'Unexpected test count: {TestBuild.PASSED}')
        print(f'\nIsolated chaincode build tests: {TestBuild.PASSED}/32')
        print('ALL ISOLATED CHAINCODE BUILD TESTS PASSED')


class TestArtifacts:
    'Verify runtime-only chaincode packaging preparation.'

    hashlib = hashlib

    importlib = importlib

    json = json

    tempfile = tempfile

    Path = Path

    patch = patch

    package = Artifacts

    PASSED = 0

    COMMIT = 'a' * 40

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestArtifacts.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestArtifacts.package.PackageError, TestArtifacts.package.builder.BuildError, TestArtifacts.package.integrity.SourceIntegrityError):
            TestArtifacts.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def artifact_record(content):
        return {'sha256': TestArtifacts.hashlib.sha256(content).hexdigest(), 'size_bytes': len(content)}

    @staticmethod
    def main():
        print('\n===== UPGRADE PACKAGE INPUT TESTS =====')
        files = {'package.json': b'{"main":"dist/index.js"}', 'package-lock.json': b'{}', 'dist/index.js': b'synthetic compiled code'}
        records = {name: TestArtifacts.artifact_record(content) for name, content in files.items()}
        TestArtifacts.check(TestArtifacts.package.validate_artifact_records(records) == records, 'Valid runtime artifact records accepted')
        for filename in ('index.ts', 'node_modules/test.js', 'dist/../outside.js', 'dist/.env', 'dist/.env.local', 'dist/private.key', 'dist/certificate.pem', 'dist/CON.js'):
            TestArtifacts.expect_rejected(lambda: TestArtifacts.package.validate_artifact_path(filename), f'Forbidden artifact rejected: {filename}')
        TestArtifacts.expect_rejected(lambda: TestArtifacts.package.validate_artifact_records({name: record for name, record in records.items() if name != 'dist/index.js'}), 'Missing runtime entry point rejected')
        TestArtifacts.expect_rejected(lambda: TestArtifacts.package.validate_artifact_records({**records, 'dist/INDEX.js': records['dist/index.js']}), 'Case-conflicting runtime files rejected')
        TestArtifacts.expect_rejected(lambda: TestArtifacts.package.validate_artifact_records({**records, 'dist/index.js': {'sha256': 'invalid', 'size_bytes': 10}}), 'Invalid artifact hash rejected')
        TestArtifacts.expect_rejected(lambda: TestArtifacts.package.validate_artifact_records({**records, 'dist/index.js': {'sha256': 'a' * 64, 'size_bytes': -1}}), 'Negative artifact size rejected')
        with TestArtifacts.patch.object(TestArtifacts.package, 'MAX_ARTIFACT_BYTES', 1):
            TestArtifacts.expect_rejected(lambda: TestArtifacts.package.validate_artifact_records(records), 'Oversized packaging input rejected')
        with TestArtifacts.tempfile.TemporaryDirectory() as root:
            root = TestArtifacts.Path(root)
            source = root / 'compiled'
            source.mkdir()
            for filename, content in files.items():
                target = source / filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            (source / 'index.ts').write_text('synthetic TypeScript source')
            (source / 'node_modules').mkdir()
            destination = root / 'runtime'
            destination.mkdir()
            TestArtifacts.package.copy_verified_artifacts(source, destination, records)
            TestArtifacts.check(all(((destination / name).read_bytes() == content for name, content in files.items())), 'Runtime artifacts copied correctly')
            TestArtifacts.check(not (destination / 'index.ts').exists() and (not (destination / 'node_modules').exists()), 'Source and dependencies excluded')
            TestArtifacts.expect_rejected(lambda: TestArtifacts.package.copy_verified_artifacts(source, destination, records), 'Nonempty packaging destination rejected')
            artifact = source / 'dist/index.js'
            artifact.write_bytes(b'x' * len(files['dist/index.js']))
            tampered_destination = root / 'tampered'
            tampered_destination.mkdir()
            TestArtifacts.expect_rejected(lambda: TestArtifacts.package.copy_verified_artifacts(source, tampered_destination, records), 'Same-size artifact modification rejected')
            artifact.write_bytes(files['dist/index.js'])
            upgrade_root = root / 'upgrade'
            commit_directory = upgrade_root / TestArtifacts.COMMIT
            commit_directory.mkdir(parents=True)
            verified = {'source_commit': TestArtifacts.COMMIT, 'chaincode_tree': 'b' * 40, 'archive_sha256': 'c' * 64, 'verified_files': 5}
            output = commit_directory / 'package'
            with TestArtifacts.patch.object(TestArtifacts.package, 'UPGRADE_ROOT', upgrade_root), TestArtifacts.patch.object(TestArtifacts.package, 'verify_build', return_value=(verified, source, records)), TestArtifacts.patch.object(TestArtifacts.package.builder, 'assert_ignored'):
                TestArtifacts.package.prepare_package(TestArtifacts.COMMIT, apply=False)
                TestArtifacts.check(not output.exists(), 'Check mode creates no packaging files')
                TestArtifacts.package.prepare_package(TestArtifacts.COMMIT, apply=True)
                TestArtifacts.check((output / 'chaincode/dist/index.js').is_file(), 'Packaging directory published')
                manifest = TestArtifacts.json.loads((output / 'package-input-manifest.json').read_text(encoding='utf-8'))
                TestArtifacts.check(manifest['source_commit'] == TestArtifacts.COMMIT and manifest['artifacts'] == records, 'Packaging manifest preserves provenance')
                TestArtifacts.check(not (output / 'chaincode/package-input-manifest.json').exists(), 'Provenance manifest excluded from runtime')
                TestArtifacts.expect_rejected(lambda: TestArtifacts.package.prepare_package(TestArtifacts.COMMIT, apply=True), 'Existing packaging output cannot be overwritten')
            failed_commit = 'd' * 40
            failed_directory = upgrade_root / failed_commit
            failed_directory.mkdir()
            with TestArtifacts.patch.object(TestArtifacts.package, 'UPGRADE_ROOT', upgrade_root), TestArtifacts.patch.object(TestArtifacts.package, 'verify_build', return_value=({**verified, 'source_commit': failed_commit}, source, records)), TestArtifacts.patch.object(TestArtifacts.package.builder, 'assert_ignored'), TestArtifacts.patch.object(TestArtifacts.package, 'copy_verified_artifacts', side_effect=TestArtifacts.package.PackageError('Synthetic packaging failure')):
                TestArtifacts.expect_rejected(lambda: TestArtifacts.package.prepare_package(failed_commit, apply=True), 'Packaging failure propagated')
                TestArtifacts.check(not (failed_directory / 'package').exists(), 'Failed packaging not published')
                TestArtifacts.check(not list(failed_directory.glob('package-staging-*')), 'Failed packaging staging cleaned')
        if TestArtifacts.PASSED != 26:
            raise AssertionError(f'Unexpected test count: {TestArtifacts.PASSED}')
        print(f'\nUpgrade package input tests: {TestArtifacts.PASSED}/26')
        print('ALL UPGRADE PACKAGE INPUT TESTS PASSED')


class TestPackage:
    'Test package integrity and real offline Fabric CLI packaging.'

    hashlib = hashlib

    importlib = importlib

    io = io

    json = json

    tarfile = tarfile

    tempfile = tempfile

    Path = Path

    patch = patch

    packager = Packaging

    integrity = packager.integrity

    PASSED = 0

    LABEL = 'trustagent_fixture'

    FILES = {'package.json': b'{"name":"trustagent-fixture","version":"1.0.0","main":"dist/index.js"}', 'package-lock.json': b'{}', 'dist/index.js': b'// Packaging fixture only\n'}

    RECORDS = {name: {'sha256': hashlib.sha256(data).hexdigest(), 'size_bytes': len(data)} for name, data in FILES.items()}

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestPackage.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestPackage.integrity.PackageIntegrityError, TestPackage.packager.package.PackageError, TestPackage.packager.builder.BuildError, TestPackage.packager.package.integrity.SourceIntegrityError):
            TestPackage.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def make_tar(files):
        buffer = TestPackage.io.BytesIO()
        with TestPackage.tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            for name, data in files.items():
                entry = TestPackage.tarfile.TarInfo(name)
                entry.size = len(data)
                archive.addfile(entry, TestPackage.io.BytesIO(data))
        return buffer.getvalue()

    @staticmethod
    def make_package(files=None, label=LABEL, language='node', extra=None):
        if files is None:
            files = TestPackage.FILES
        metadata = {'path': '/input', 'type': language, 'label': label}
        outer = {'metadata.json': TestPackage.json.dumps(metadata).encode('utf-8'), 'code.tar.gz': TestPackage.make_tar({f'src/{name}': data for name, data in files.items()})}
        if extra:
            outer.update(extra)
        return TestPackage.make_tar(outer)

    @staticmethod
    def main(offline=False):
        print('\n===== FABRIC UPGRADE PACKAGE TESTS =====')
        content = TestPackage.make_package()
        result = TestPackage.integrity.verify_package_bytes(content, TestPackage.LABEL, TestPackage.RECORDS)
        TestPackage.check(result['artifact_count'] == 3, 'Valid Fabric package accepted')
        expected_id = f'{TestPackage.LABEL}:' + TestPackage.hashlib.sha256(content).hexdigest()
        TestPackage.check(result['package_id'] == expected_id, 'Package ID independently calculated')
        TestPackage.check(TestPackage.integrity.verify_cli_package_id(expected_id, expected_id + '\n') == expected_id, 'Matching CLI Package ID accepted')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_cli_package_id(expected_id, TestPackage.LABEL + ':' + '0' * 64), 'Incorrect CLI Package ID rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_package_bytes(TestPackage.make_package(label='other_label'), TestPackage.LABEL, TestPackage.RECORDS), 'Incorrect package label rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_package_bytes(TestPackage.make_package(language='golang'), TestPackage.LABEL, TestPackage.RECORDS), 'Incorrect chaincode language rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_package_bytes(TestPackage.make_package(extra={'unexpected.txt': b'extra'}), TestPackage.LABEL, TestPackage.RECORDS), 'Unexpected outer package file rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_package_bytes(TestPackage.make_package(files={**TestPackage.FILES, 'dist/index.js': b'modified'}), TestPackage.LABEL, TestPackage.RECORDS), 'Modified runtime artifact rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_package_bytes(TestPackage.make_package(files={name: data for name, data in TestPackage.FILES.items() if name != 'dist/index.js'}), TestPackage.LABEL, TestPackage.RECORDS), 'Missing runtime artifact rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.verify_package_bytes(TestPackage.make_package(files={**TestPackage.FILES, 'dist/.env': b'synthetic secret'}), TestPackage.LABEL, TestPackage.RECORDS), 'Sensitive runtime filename rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.read_tar_files(TestPackage.make_tar({'../outside': b'invalid'}), 1024), 'Archive traversal rejected')
        buffer = TestPackage.io.BytesIO()
        with TestPackage.tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            entry = TestPackage.tarfile.TarInfo('src/link')
            entry.type = TestPackage.tarfile.SYMTYPE
            entry.linkname = '/outside'
            archive.addfile(entry)
        TestPackage.expect_rejected(lambda: TestPackage.integrity.read_tar_files(buffer.getvalue(), 1024), 'Archive symbolic link rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.read_tar_files(TestPackage.make_tar({'large': b'12345'}), 1), 'Oversized archive content rejected')
        TestPackage.expect_rejected(lambda: TestPackage.integrity.validate_label('../invalid'), 'Unsafe package label rejected')
        with TestPackage.tempfile.TemporaryDirectory() as root:
            root = TestPackage.Path(root)
            source = root / 'input'
            output = root / 'output'
            source.mkdir()
            output.mkdir()
            for name, data in TestPackage.FILES.items():
                target = source / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            with TestPackage.patch.object(TestPackage.packager.shutil, 'which', return_value='docker'), TestPackage.patch.object(TestPackage.packager.subprocess, 'run') as run:
                run.return_value.returncode = 0
                run.return_value.stdout = 'synthetic'
                TestPackage.packager.docker_command(['version'], source, output)
                command = run.call_args.args[0]
                TestPackage.check('--network' in command and command[command.index('--network') + 1] == 'none', 'Packaging container has no network access')
                TestPackage.check(command.count('--mount') == 2 and (not any(('docker.sock' in value for value in command))), 'Only packaging input and output mounted')
                TestPackage.check(any(('target=/input,readonly' in value for value in command)), 'Packaging input mounted read-only')
            if not offline:
                print('\n===== REAL OFFLINE FABRIC CLI TEST =====')
                result = TestPackage.packager.create_fabric_package(source, output, TestPackage.RECORDS, label=TestPackage.LABEL)
                TestPackage.check((output / f'{TestPackage.LABEL}.tar.gz').is_file(), 'Real Fabric CLI package generated')
                TestPackage.check(result['artifact_count'] == len(TestPackage.FILES), 'Real package contains expected runtime files')
                TestPackage.check(result['package_id'].startswith(TestPackage.LABEL + ':') and len(result['package_sha256']) == 64, 'Real Fabric CLI Package ID cross-verified')
                print(f"Fixture Package ID: {result['package_id']}")
                print('Fixture package will be deleted.')
        if TestPackage.PASSED != (17 if offline else 20):
            raise AssertionError(f'Unexpected test count: {TestPackage.PASSED}')
        print(f'\nFabric upgrade package tests: {TestPackage.PASSED}/{(17 if offline else 20)}')
        print('ALL FABRIC UPGRADE PACKAGE TESTS PASSED')


class TestAuthorization:
    'Verify upgrade authorization without deploying chaincode.'

    copy = copy

    hashlib = hashlib

    importlib = importlib

    json = json

    tempfile = tempfile

    Path = Path

    patch = patch

    auth = Authorization

    PASSED = 0

    SOURCE_COMMIT = 'a' * 40

    MAIN_COMMIT = 'b' * 40

    CHAINCODE_TREE = 'c' * 40

    PACKAGE_HASH = 'd' * 64

    PROVENANCE = {'source_commit': SOURCE_COMMIT, 'chaincode_tree': CHAINCODE_TREE, 'archive_sha256': 'e' * 64, 'verified_files': 5}

    FILES = {'package.json': b'{}', 'package-lock.json': b'{}', 'dist/index.js': b'// fixture'}

    RECORDS = {name: {'sha256': hashlib.sha256(data).hexdigest(), 'size_bytes': len(data)} for name, data in FILES.items()}

    PACKAGE_RESULT = {'package_id': f'{auth.PACKAGE_LABEL}:{PACKAGE_HASH}', 'package_label': auth.PACKAGE_LABEL, 'package_sha256': PACKAGE_HASH, 'package_size_bytes': 1024, 'artifact_count': len(RECORDS)}

    MANIFEST = {'schema_version': 1, **PROVENANCE, **PACKAGE_RESULT, 'tools_image': auth.packager.TOOLS_IMAGE, 'package_filename': auth.PACKAGE_FILENAME, 'packaged_at': '2026-01-01T00:00:00Z', 'artifacts': RECORDS}

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestAuthorization.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestAuthorization.auth.AuthorizationError, TestAuthorization.auth.integrity.PackageIntegrityError, TestAuthorization.auth.package.PackageError, TestAuthorization.auth.builder.BuildError, TestAuthorization.auth.source_integrity.SourceIntegrityError):
            TestAuthorization.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def changed_manifest(field, value):
        manifest = TestAuthorization.copy.deepcopy(TestAuthorization.MANIFEST)
        manifest[field] = value
        return manifest

    @staticmethod
    def validate(manifest):
        TestAuthorization.auth.validate_package_manifest(manifest, TestAuthorization.PROVENANCE, TestAuthorization.RECORDS)

    @staticmethod
    def main():
        print('\n===== UPGRADE AUTHORIZATION TESTS =====')
        TestAuthorization.check(TestAuthorization.auth.validate_source_commit(TestAuthorization.SOURCE_COMMIT) == TestAuthorization.SOURCE_COMMIT, 'Full source commit accepted')
        for value in ('origin/main', 'feat/05-fabric-gateway', 'a' * 7, '../invalid'):
            TestAuthorization.expect_rejected(lambda: TestAuthorization.auth.validate_source_commit(value), f'Invalid source reference rejected: {value}')
        TestAuthorization.validate(TestAuthorization.MANIFEST)
        TestAuthorization.check(True, 'Matching package manifest accepted')
        for field, value in (('schema_version', True), ('source_commit', 'f' * 40), ('chaincode_tree', 'f' * 40), ('archive_sha256', 'f' * 64), ('verified_files', 99), ('package_label', 'wrong_label'), ('package_filename', '../wrong.tar.gz'), ('tools_image', 'untrusted-image'), ('packaged_at', ''), ('package_sha256', 'invalid'), ('package_id', 'wrong-package'), ('package_size_bytes', 0), ('artifact_count', 99)):
            TestAuthorization.expect_rejected(lambda: TestAuthorization.validate(TestAuthorization.changed_manifest(field, value)), f'Invalid manifest field rejected: {field}')
        modified_records = TestAuthorization.copy.deepcopy(TestAuthorization.RECORDS)
        modified_records['dist/index.js']['sha256'] = 'f' * 64
        TestAuthorization.expect_rejected(lambda: TestAuthorization.validate(TestAuthorization.changed_manifest('artifacts', modified_records)), 'Modified artifact manifest rejected')
        with TestAuthorization.patch.object(TestAuthorization.auth.source_integrity, 'git_text', side_effect=[TestAuthorization.MAIN_COMMIT, TestAuthorization.CHAINCODE_TREE]), TestAuthorization.patch.object(TestAuthorization.auth.source_integrity, 'require_ancestor') as ancestor:
            result = TestAuthorization.auth.verify_current_main_tree(TestAuthorization.SOURCE_COMMIT, TestAuthorization.CHAINCODE_TREE)
            TestAuthorization.check(result == TestAuthorization.MAIN_COMMIT, 'Matching current main tree accepted')
            TestAuthorization.check(ancestor.call_args.args == (TestAuthorization.SOURCE_COMMIT, TestAuthorization.MAIN_COMMIT), 'Source ancestry checked against main')
        with TestAuthorization.patch.object(TestAuthorization.auth.source_integrity, 'git_text', side_effect=[TestAuthorization.MAIN_COMMIT, 'f' * 40]), TestAuthorization.patch.object(TestAuthorization.auth.source_integrity, 'require_ancestor'):
            TestAuthorization.expect_rejected(lambda: TestAuthorization.auth.verify_current_main_tree(TestAuthorization.SOURCE_COMMIT, TestAuthorization.CHAINCODE_TREE), 'Stale chaincode package rejected')
        with TestAuthorization.tempfile.TemporaryDirectory() as directory:
            root = TestAuthorization.Path(directory)
            package_directory = root / TestAuthorization.SOURCE_COMMIT / 'fabric-package'
            package_directory.mkdir(parents=True)
            manifest_path = package_directory / 'fabric-package-manifest.json'
            manifest_path.write_text(TestAuthorization.json.dumps(TestAuthorization.MANIFEST), encoding='utf-8')
            package_path = package_directory / TestAuthorization.auth.PACKAGE_FILENAME
            package_path.write_bytes(b'synthetic package')
            with TestAuthorization.patch.object(TestAuthorization.auth, 'UPGRADE_ROOT', root), TestAuthorization.patch.object(TestAuthorization.auth.package, 'verify_build', return_value=(TestAuthorization.PROVENANCE, root, TestAuthorization.RECORDS)), TestAuthorization.patch.object(TestAuthorization.auth, 'verify_current_main_tree', return_value=TestAuthorization.MAIN_COMMIT) as verify_main, TestAuthorization.patch.object(TestAuthorization.auth.builder, 'assert_ignored'), TestAuthorization.patch.object(TestAuthorization.auth.integrity, 'verify_package_file', return_value=TestAuthorization.PACKAGE_RESULT) as verify_package:
                result = TestAuthorization.auth.authorize_upgrade(TestAuthorization.SOURCE_COMMIT)
                TestAuthorization.check(result['package_id'] == TestAuthorization.PACKAGE_RESULT['package_id'], 'Complete authorization accepted')
                TestAuthorization.check(verify_main.call_count == 2, 'Main reference checked before and after verification')
                TestAuthorization.check(verify_package.call_args.args == (package_path, TestAuthorization.auth.PACKAGE_LABEL, TestAuthorization.RECORDS), 'Actual package content verification required')
                verify_package.return_value = {**TestAuthorization.PACKAGE_RESULT, 'package_size_bytes': 2048}
                TestAuthorization.expect_rejected(lambda: TestAuthorization.auth.authorize_upgrade(TestAuthorization.SOURCE_COMMIT), 'Actual package mismatch rejected')
                verify_package.return_value = TestAuthorization.PACKAGE_RESULT
                verify_main.side_effect = [TestAuthorization.MAIN_COMMIT, 'f' * 40]
                TestAuthorization.expect_rejected(lambda: TestAuthorization.auth.authorize_upgrade(TestAuthorization.SOURCE_COMMIT), 'Main reference change during authorization rejected')
        if TestAuthorization.PASSED != 28:
            raise AssertionError(f'Unexpected test count: {TestAuthorization.PASSED}')
        print(f'\nUpgrade authorization tests: {TestAuthorization.PASSED}/28')
        print('ALL UPGRADE AUTHORIZATION TESTS PASSED')


class TestState:
    'Offline verification of persistent upgrade operation state.'

    importlib = importlib

    json = json

    subprocess = subprocess

    sys = sys

    tempfile = tempfile

    Path = Path

    MODULE_PATH = Path(__file__).resolve().parent / 'upgrade_chaincode.py'

    state = OperationState

    PASSED = 0

    SOURCE_COMMIT = 'a' * 40

    PACKAGE_ID = 'trustagent_2.0:' + 'b' * 64

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestState.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except TestState.state.OperationStateError:
            TestState.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def execute(root, action, mode='commit'):
        return TestState.state.execute_tracked_operation(mode, TestState.SOURCE_COMMIT, TestState.PACKAGE_ID, action, root=root)

    @staticmethod
    def main():
        print('\n===== UPGRADE OPERATION STATE TESTS =====')
        with TestState.tempfile.TemporaryDirectory() as directory:
            base = TestState.Path(directory)
            root = base / 'successful'
            result = TestState.execute(root, lambda: 0)
            TestState.check(result['status'] == 'COMPLETED', 'Successful operation completed')
            TestState.check(result['exit_code'] == 0, 'Successful exit code preserved')
            records = TestState.state.list_records(root)
            TestState.check(len(records) == 1, 'Operation record persisted')
            TestState.check(records[0]['source_commit'] == TestState.SOURCE_COMMIT, 'Source commit persisted')
            TestState.check(records[0]['package_id'] == TestState.PACKAGE_ID, 'Package ID persisted')
            second = TestState.execute(root, lambda: 0, mode='approve')
            TestState.check(second['operation_id'] != result['operation_id'], 'Each operation has a unique ID')
            TestState.check(len(TestState.state.list_records(root)) == 2, 'Previous operation history retained')
            root = base / 'failed'
            result = TestState.execute(root, lambda: 17)
            TestState.check(result['status'] == 'UNKNOWN', 'Nonzero exit remains unknown')
            TestState.check(result['exit_code'] == 17, 'Failure exit code preserved')
            calls = []
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: calls.append('called')), 'Unknown operation blocks new writes')
            TestState.check(not calls, 'Blocked action was not executed')
            root = base / 'interrupted'

            def interrupted():
                raise KeyboardInterrupt()
            try:
                TestState.execute(root, interrupted)
            except KeyboardInterrupt:
                TestState.check(True, 'Interrupt propagated')
            else:
                raise AssertionError('Interrupt was swallowed')
            records = TestState.state.list_records(root)
            TestState.check(records[0]['status'] == 'UNKNOWN', 'Interrupted operation remains unknown')
            TestState.check(records[0]['exit_code'] is None, 'Interrupt does not invent an exit code')
            root = base / 'abandoned'
            with TestState.state.exclusive_upgrade_lock(root):
                operation_id = TestState.state.begin_operation(root, 'commit', TestState.SOURCE_COMMIT, TestState.PACKAGE_ID)
            TestState.check(TestState.state.list_records(root)[0]['status'] == 'STARTED', 'Abandoned operation remains started')
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: 0), 'Abandoned operation blocks new writes')
            root = base / 'locking'
            child_code = '\nimport importlib.util\nimport sys\nfrom pathlib import Path\n\nspec = importlib.util.spec_from_file_location(\n    "operation_state",\n    sys.argv[1],\n)\nmodule = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\nmodule = module.OperationState\n\ntry:\n    with module.exclusive_upgrade_lock(\n        Path(sys.argv[2])\n    ):\n        pass\nexcept module.OperationStateError:\n    raise SystemExit(7)\n'
            command = [TestState.sys.executable, '-B', '-c', child_code, str(TestState.MODULE_PATH), str(root)]
            with TestState.state.exclusive_upgrade_lock(root):
                child = TestState.subprocess.run(command, capture_output=True, timeout=15)
                TestState.check(child.returncode == 7, 'Concurrent process cannot acquire lock')
            child = TestState.subprocess.run(command, capture_output=True, timeout=15)
            TestState.check(child.returncode == 0, 'Lock released after owner exits')
            root = base / 'crash'
            crash_code = '\nimport importlib.util\nimport os\nimport sys\nfrom pathlib import Path\n\nspec = importlib.util.spec_from_file_location(\n    "operation_state",\n    sys.argv[1],\n)\nmodule = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\nmodule = module.OperationState\n\nwith module.exclusive_upgrade_lock(\n    Path(sys.argv[2])\n) as root:\n    module.begin_operation(\n        root,\n        "commit",\n        "a" * 40,\n        "trustagent_2.0:" + "b" * 64,\n    )\n    os._exit(19)\n'
            child = TestState.subprocess.run([TestState.sys.executable, '-B', '-c', crash_code, str(TestState.MODULE_PATH), str(root)], capture_output=True, timeout=15)
            TestState.check(child.returncode == 19, 'Synthetic process crash reproduced')
            TestState.check(TestState.state.list_records(root)[0]['status'] == 'STARTED', 'Started record survives process crash')
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: 0), 'Crash recovery blocks automatic resubmission')
            root = base / 'invalid'
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: 0, mode='unknown'), 'Unsupported operation rejected')
            TestState.expect_rejected(lambda: TestState.state.validate_identity('commit', 'origin/main', TestState.PACKAGE_ID), 'Unresolved source reference rejected')
            TestState.expect_rejected(lambda: TestState.state.validate_identity('commit', TestState.SOURCE_COMMIT, 'invalid-package'), 'Invalid package rejected')
            root = base / 'invalid-result'
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: True), 'Boolean exit code rejected')
            TestState.check(TestState.state.list_records(root)[0]['status'] == 'UNKNOWN', 'Invalid action result remains unknown')
            root = base / 'corrupted'
            result = TestState.execute(root, lambda: 0)
            path = root / f"{result['operation_id']}.json"
            record = TestState.state.read_record(path)
            record['status'] = 'INVALID'
            path.write_text(TestState.json.dumps(record), encoding='utf-8')
            TestState.expect_rejected(lambda: TestState.state.list_records(root), 'Corrupted record rejected')
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: 0), 'Corrupted history blocks new writes')
            root = base / 'unexpected-file'
            root.mkdir()
            (root / 'unexpected.tmp').write_text('fixture', encoding='utf-8')
            TestState.expect_rejected(lambda: TestState.execute(root, lambda: 0), 'Unexpected state file blocks operation')
            root = base / 'duplicate-fields'
            result = TestState.execute(root, lambda: 0)
            path = root / f"{result['operation_id']}.json"
            original = path.read_text(encoding='utf-8')
            path.write_text(original.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'), encoding='utf-8')
            TestState.expect_rejected(lambda: TestState.state.read_record(path), 'Duplicate journal fields rejected')
            root = base / 'terminal'
            result = TestState.execute(root, lambda: 0)
            with TestState.state.exclusive_upgrade_lock(root):
                TestState.expect_rejected(lambda: TestState.state.finish_operation(root, result['operation_id'], 17), 'Completed operation cannot be overwritten')
            TestState.check(not list(root.glob('*.tmp')), 'Atomic write leaves no temporary files')
        if TestState.PASSED != 32:
            raise AssertionError(f'Unexpected test count: {TestState.PASSED}')
        print(f'\nUpgrade operation state tests: {TestState.PASSED}/32')
        print('ALL UPGRADE OPERATION STATE TESTS PASSED')


class TestGuard:
    'Verify guarded lifecycle execution using temporary state.'

    importlib = importlib

    tempfile = tempfile

    Path = Path

    patch = patch

    SCRIPT_DIR = Path(__file__).resolve().parent

    guard = Guard

    state = guard.state

    PASSED = 0

    SOURCE_COMMIT = 'a' * 40

    PACKAGE_ID = 'trustagent_2.0:' + 'b' * 64

    OTHER_PACKAGE = 'trustagent_2.0:' + 'c' * 64

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestGuard.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestGuard.guard.ExecutionGuardError, TestGuard.state.OperationStateError):
            TestGuard.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def authorize(source_commit):
        return {'source_commit': source_commit, 'package_id': TestGuard.PACKAGE_ID}

    @staticmethod
    def execute(root, mode='install', authorization=authorize, action=lambda approved, operation_id: 0):
        return TestGuard.guard.execute_guarded_write(mode, TestGuard.SOURCE_COMMIT, authorization, action, root=root)

    @staticmethod
    def main():
        print('\n===== UPGRADE EXECUTION GUARD TESTS =====')
        with TestGuard.tempfile.TemporaryDirectory() as directory:
            base = TestGuard.Path(directory)
            root = base / 'empty'
            result = TestGuard.guard.inspect_operation_history(root)
            TestGuard.check(result['total_operations'] == 0, 'Empty operation history recognized')
            TestGuard.check(not root.exists(), 'Empty history inspection creates no state directory')
            root = base / 'authorization'
            calls = []

            def denied(source_commit):
                raise TestGuard.guard.ExecutionGuardError('Synthetic authorization rejection.')
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, authorization=denied, action=lambda approved, operation_id: calls.append(operation_id)), 'Authorization failure blocks execution')
            TestGuard.check(not calls, 'Rejected authorization never invokes action')
            TestGuard.check(not TestGuard.state.list_records(root), 'Rejected authorization creates no started record')
            root = base / 'mismatch'
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, authorization=lambda source_commit: {'source_commit': 'f' * 40, 'package_id': TestGuard.PACKAGE_ID}), 'Mismatched authorized commit rejected')
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, authorization=lambda source_commit: {'source_commit': source_commit, 'package_id': 'invalid'}), 'Invalid authorized package rejected')
            root = base / 'success'
            observed = []

            def successful_action(approved, operation_id):
                records = TestGuard.state.list_records(root)
                observed.append((approved['package_id'], operation_id, records[-1]['status']))
                return 0
            result = TestGuard.execute(root, action=successful_action)
            TestGuard.check(result['status'] == 'COMPLETED', 'Successful guarded operation completed')
            TestGuard.check(observed[0][2] == 'STARTED', 'Started record exists before action execution')
            TestGuard.check(observed[0][0] == TestGuard.PACKAGE_ID, 'Action receives authorized package')
            TestGuard.check(observed[0][1] == result['operation_id'], 'Action receives persisted operation ID')
            history = TestGuard.guard.inspect_operation_history(root)
            TestGuard.check(history['total_operations'] == 1 and (not history['write_blocked']), 'Completed history reported correctly')
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, mode='approve', authorization=lambda source_commit: {'source_commit': source_commit, 'package_id': TestGuard.OTHER_PACKAGE}), 'Package switching blocked')
            result = TestGuard.execute(root, mode='approve')
            TestGuard.check(result['status'] == 'COMPLETED', 'Same-package approval permitted')
            result = TestGuard.execute(root, mode='commit')
            TestGuard.check(result['status'] == 'COMPLETED', 'Same-package commit permitted')
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, mode='commit'), 'Repeated completed commit blocked')
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, mode='install'), 'Further first-upgrade installation blocked')
            root = base / 'unknown'
            result = TestGuard.execute(root, action=lambda approved, operation_id: 3)
            TestGuard.check(result['status'] == 'UNKNOWN', 'Uncertain execution remains unknown')
            history = TestGuard.guard.inspect_operation_history(root)
            TestGuard.check(history['write_blocked'] and history['unresolved_operations'] == 1, 'Unresolved history blocks writes')
            calls = []

            def tracked_authorization(source_commit):
                calls.append(source_commit)
                return TestGuard.authorize(source_commit)
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, authorization=tracked_authorization), 'Unknown operation blocks subsequent execution')
            TestGuard.check(not calls, 'Unresolved state checked before authorization')
            root = base / 'exception'

            def interrupted_action(approved, operation_id):
                raise KeyboardInterrupt()
            try:
                TestGuard.execute(root, action=interrupted_action)
            except KeyboardInterrupt:
                TestGuard.check(True, 'Execution interruption propagated')
            else:
                raise AssertionError('Execution interruption swallowed.')
            TestGuard.check(TestGuard.guard.inspect_operation_history(root)['write_blocked'], 'Interrupted operation blocks later writes')
            root = base / 'invalid-result'
            TestGuard.expect_rejected(lambda: TestGuard.execute(root, action=lambda approved, operation_id: True), 'Boolean execution result rejected')
            TestGuard.check(TestGuard.guard.inspect_operation_history(root)['write_blocked'], 'Invalid result preserves uncertain state')
            root = base / 'history-order'
            TestGuard.execute(root, mode='install')
            TestGuard.execute(root, mode='approve')
            history = TestGuard.guard.inspect_operation_history(root)
            TestGuard.check(history['total_operations'] == 2, 'Operation history retained')
            TestGuard.check([item['mode'] for item in history['operations']] == ['install', 'approve'], 'Operation history ordered by start time')
        runner = Runner
        with TestGuard.patch.object(runner.execution_guard, 'inspect_operation_history', return_value={'write_blocked': True}) as inspect_history, TestGuard.patch.object(runner, 'build_docker_command', return_value=['docker', 'fixture']), TestGuard.patch.object(runner.subprocess, 'run') as docker:
            result = runner.execute_upgrade('inspect')
            TestGuard.check(inspect_history.call_count == 1, 'Host runner checks operation history')
            TestGuard.check(result == 0, 'Unknown history permits read-only inspection')
            TestGuard.check(docker.call_count == 0, 'Inspection dry run does not start Docker')
            try:
                runner.execute_upgrade('commit', TestGuard.SOURCE_COMMIT, execute=True)
            except runner.UpgradeExecutionError:
                TestGuard.check(True, 'Real write mode remains disabled')
            else:
                raise AssertionError('Write mode unexpectedly enabled.')
        if TestGuard.PASSED != 31:
            raise AssertionError(f'Unexpected test count: {TestGuard.PASSED}')
        print(f'\nUpgrade execution guard tests: {TestGuard.PASSED}/31')
        print('ALL UPGRADE EXECUTION GUARD TESTS PASSED')


class TestRunner:
    'Test host-side upgrade execution restrictions.'

    importlib = importlib

    tempfile = tempfile

    Path = Path

    patch = patch

    runner = Runner

    PASSED = 0

    SOURCE_COMMIT = 'a' * 40

    PACKAGE_ID = 'trustagent_2.0:' + 'b' * 64

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestRunner.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestRunner.runner.UpgradeExecutionError, TestRunner.runner.authorization.AuthorizationError):
            TestRunner.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def main():
        print('\n===== UPGRADE HOST RUNNER TESTS =====')
        for mode in ('check', 'readiness', 'commit-check', 'inspect'):
            TestRunner.check(len(TestRunner.runner.validate_mode(mode)) == 2, f'Read-only mode accepted: {mode}')
        for mode in ('install', 'approve', 'commit', 'unknown'):
            TestRunner.expect_rejected(lambda: TestRunner.runner.validate_mode(mode), f'Disabled mode rejected: {mode}')
        TestRunner.expect_rejected(lambda: TestRunner.runner.validate_arguments('inspect', TestRunner.SOURCE_COMMIT), 'Inspect rejects source commit')
        TestRunner.expect_rejected(lambda: TestRunner.runner.validate_arguments('check', None), 'Package check requires source commit')
        TestRunner.expect_rejected(lambda: TestRunner.runner.validate_arguments('check', 'origin/main'), 'Unresolved source reference rejected')
        with TestRunner.tempfile.TemporaryDirectory() as root:
            root = TestRunner.Path(root)
            fixture = root / 'fixture.txt'
            fixture.write_text('synthetic', encoding='utf-8')
            mount = TestRunner.runner.readonly_mount(fixture, '/workspace/fixture.txt')
            TestRunner.check(mount[0] == '--mount' and mount[1].endswith(',readonly'), 'Mount is explicitly read-only')
            TestRunner.expect_rejected(lambda: TestRunner.runner.readonly_mount(root / 'missing', '/workspace/missing'), 'Missing mount source rejected')
            TestRunner.expect_rejected(lambda: TestRunner.runner.readonly_mount(fixture, '/workspace/../outside'), 'Unsafe mount destination rejected')
        with TestRunner.patch.object(TestRunner.runner, 'readonly_mount', side_effect=lambda source, target: ['--mount', f'{source}=>{target},readonly']):
            mounts = TestRunner.runner.collect_mounts(TestRunner.SOURCE_COMMIT)
            joined = '\n'.join(mounts)
            TestRunner.check(mounts.count('--mount') == 16, 'Exactly 16 restricted mounts selected')
            TestRunner.check(sum(('/users/Admin@' in mount.split('=>')[-1] for mount in mounts)) == 4, 'Only four organization admin MSPs selected')
            TestRunner.check(all((value not in joined for value in ('buyer1', 'buyer2', 'initializer', 'ai-reviewer', 'supervisor', 'actors.env', 'gateway.env', 'docker.sock', 'fabric-ca/'))), 'Business credentials and Docker socket excluded')
            TestRunner.check('network.env.example' in joined, 'Public network configuration selected')
            TestRunner.check(TestRunner.runner.authorization.PACKAGE_FILENAME in joined, 'Only specified upgrade package selected')
            inspect_mounts = TestRunner.runner.collect_mounts()
            TestRunner.check(inspect_mounts.count('--mount') == 14, 'Inspect requires no package mounts')
        with TestRunner.patch.object(TestRunner.runner.shutil, 'which', return_value='docker'), TestRunner.patch.object(TestRunner.runner, 'collect_mounts', return_value=[]):
            command = TestRunner.runner.build_docker_command('check', TestRunner.SOURCE_COMMIT, TestRunner.PACKAGE_ID)
            TestRunner.check('--read-only' in command and '--privileged' not in command and ('--cap-drop' in command), 'Restricted container security options applied')
            TestRunner.check(command[-4:] == ['scripts/upgrade-chaincode.sh', 'check', TestRunner.SOURCE_COMMIT, TestRunner.PACKAGE_ID], 'Authorized package passed to lifecycle executor')
            TestRunner.check(command[command.index('--network') + 1] == TestRunner.runner.FABRIC_NETWORK, 'Expected Fabric network selected')
            inspect = TestRunner.runner.build_docker_command('inspect')
            TestRunner.check(inspect[-2:] == ['scripts/upgrade-chaincode.sh', 'inspect'], 'Inspect routes to read-only definition query')
            TestRunner.expect_rejected(lambda: TestRunner.runner.build_docker_command('check', TestRunner.SOURCE_COMMIT, 'invalid-package'), 'Invalid Package ID rejected')
        with TestRunner.patch.object(TestRunner.runner, 'refresh_main') as refresh, TestRunner.patch.object(TestRunner.runner.authorization, 'authorize_upgrade', return_value={'source_commit': TestRunner.SOURCE_COMMIT, 'package_id': TestRunner.PACKAGE_ID}) as authorize, TestRunner.patch.object(TestRunner.runner, 'build_docker_command', return_value=['docker', 'synthetic']), TestRunner.patch.object(TestRunner.runner.subprocess, 'run') as execute:
            result = TestRunner.runner.execute_upgrade('check', TestRunner.SOURCE_COMMIT)
            TestRunner.check(result == 0 and execute.call_count == 0, 'Dry run does not start Docker')
            TestRunner.check(refresh.call_count == 1 and authorize.call_count == 1, 'Main refreshed and package authorized')
            execute.return_value.returncode = 3
            result = TestRunner.runner.execute_upgrade('check', TestRunner.SOURCE_COMMIT, execute=True)
            TestRunner.check(result == 3, 'Container exit status preserved')
            TestRunner.check(execute.call_count == 1, 'Container execution is not automatically retried')
            authorize.side_effect = TestRunner.runner.authorization.AuthorizationError('Synthetic authorization failure')
            TestRunner.expect_rejected(lambda: TestRunner.runner.execute_upgrade('check', TestRunner.SOURCE_COMMIT, execute=True), 'Authorization failure blocks execution')
            TestRunner.check(execute.call_count == 1, 'No container started after authorization failure')
        if TestRunner.PASSED != 31:
            raise AssertionError(f'Unexpected test count: {TestRunner.PASSED}')
        print(f'\nUpgrade host runner tests: {TestRunner.PASSED}/31')
        print('ALL UPGRADE HOST RUNNER TESTS PASSED')


class TestPreflight:
    'Verify safety preflight orchestration and rejection paths.'

    base64 = base64

    copy = copy

    importlib = importlib

    tempfile = tempfile

    Path = Path

    patch = patch

    preflight = Preflight

    PASSED = 0

    SOURCE_COMMIT = 'a' * 40

    MAIN_COMMIT = 'b' * 40

    CHAINCODE_TREE = 'c' * 40

    PACKAGE_ID = 'trustagent_2.0:' + 'd' * 64

    @staticmethod
    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        TestPreflight.PASSED += 1
        print(f'[PASS] {name}')

    @staticmethod
    def expect_rejected(action, name):
        try:
            action()
        except (TestPreflight.preflight.SafetyPreflightError, TestPreflight.preflight.state.OperationStateError, TestPreflight.preflight.baseline.BaselineError, TestPreflight.preflight.runner.authorization.AuthorizationError):
            TestPreflight.check(True, name)
            return
        raise AssertionError(f'Expected rejection: {name}')

    @staticmethod
    def fixture():
        ledger = {'height': 6, 'current_block_hash': TestPreflight.base64.b64encode(b'a' * 32).decode('ascii'), 'previous_block_hash': TestPreflight.base64.b64encode(b'b' * 32).decode('ascii')}
        return {'schema_version': 1, 'channel': 'trustagent-channel', 'chaincode': 'trustagent', 'captured_at': '2026-12-19T23:25:43Z', 'ledger': ledger, 'definition': {'version': '1.0', 'sequence': '1', 'init_required': False, 'endorsement_plugin': 'escc', 'validation_plugin': 'vscc', 'validation_parameter': 'YWJj', 'collections': []}, 'peers': [{'msp_id': f'Org{number}MSP', 'ledger': TestPreflight.copy.deepcopy(ledger)} for number in range(1, 5)]}

    @staticmethod
    def authorization_fixture():
        return {'source_commit': TestPreflight.SOURCE_COMMIT, 'main_commit': TestPreflight.MAIN_COMMIT, 'chaincode_tree': TestPreflight.CHAINCODE_TREE, 'package_id': TestPreflight.PACKAGE_ID}

    @staticmethod
    def main():
        print('\n===== UPGRADE SAFETY PREFLIGHT TESTS =====')
        before = TestPreflight.fixture()
        after = TestPreflight.copy.deepcopy(before)
        after['captured_at'] = '2026-12-19T23:25:45Z'
        TestPreflight.check(TestPreflight.preflight.verify_stable_baseline(before, after), 'Stable ledger accepted across timestamps')
        changed = TestPreflight.copy.deepcopy(after)
        changed['ledger']['height'] = 7
        for peer in changed['peers']:
            peer['ledger']['height'] = 7
        TestPreflight.expect_rejected(lambda: TestPreflight.preflight.verify_stable_baseline(before, changed), 'Ledger height change rejected')
        changed = TestPreflight.copy.deepcopy(after)
        changed['ledger']['current_block_hash'] = TestPreflight.base64.b64encode(b'c' * 32).decode('ascii')
        for peer in changed['peers']:
            peer['ledger'] = TestPreflight.copy.deepcopy(changed['ledger'])
        TestPreflight.expect_rejected(lambda: TestPreflight.preflight.verify_stable_baseline(before, changed), 'Block hash change rejected')
        changed = TestPreflight.copy.deepcopy(after)
        changed['definition']['validation_parameter'] = 'ZGVm'
        TestPreflight.expect_rejected(lambda: TestPreflight.preflight.verify_stable_baseline(before, changed), 'Definition change rejected')
        with TestPreflight.tempfile.TemporaryDirectory() as directory:
            root = TestPreflight.Path(directory)
            with TestPreflight.patch.object(TestPreflight.preflight.baseline, 'collect_baseline', return_value=TestPreflight.fixture()) as collect, TestPreflight.patch.object(TestPreflight.preflight, 'verify_actual_policy', return_value=True) as policy, TestPreflight.patch.object(TestPreflight.preflight.baseline, 'save_baseline', return_value=(root / 'synthetic.json', 'e' * 64)) as save, TestPreflight.patch.object(TestPreflight.preflight.runner, 'refresh_main') as refresh, TestPreflight.patch.object(TestPreflight.preflight.runner.authorization, 'authorize_upgrade', return_value=TestPreflight.authorization_fixture()) as authorize, TestPreflight.patch.object(TestPreflight.preflight.runner.authorization, 'verify_current_main_tree', return_value=TestPreflight.MAIN_COMMIT) as verify_main:
                result = TestPreflight.preflight.run_preflight(root=root / 'network-only')
                TestPreflight.check(result['network_verified'], 'Network-only preflight accepted')
                TestPreflight.check(collect.call_count == 2, 'Ledger sampled before and after policy check')
                TestPreflight.check(policy.call_count == 1, 'Actual policy verification invoked')
                TestPreflight.check(not result['source_authorized'] and authorize.call_count == 0, 'Network-only mode does not authorize source')
                TestPreflight.check(save.call_count == 0, 'Default mode does not save baseline')
                TestPreflight.check(result['deployment_authorized'] is False, 'Deployment remains disabled')
                result = TestPreflight.preflight.run_preflight(TestPreflight.SOURCE_COMMIT, save=True, root=root / 'authorized')
                TestPreflight.check(result['source_authorized'], 'Authorized source recognized')
                TestPreflight.check(refresh.call_count == 1, 'Main refreshed before authorization')
                TestPreflight.check(authorize.call_count == 1, 'Source and package authorization invoked')
                TestPreflight.check(verify_main.call_count == 1, 'Main reference checked again after preflight')
                TestPreflight.check(save.call_count == 1 and result['baseline_sha256'] == 'e' * 64, 'Verified baseline saved when requested')
                TestPreflight.check(result['deployment_authorized'] is False, 'Source authorization does not enable deployment')
                policy.return_value = False
                TestPreflight.expect_rejected(lambda: TestPreflight.preflight.run_preflight(root=root / 'policy-failure'), 'Policy failure blocks preflight')
                policy.return_value = True
                verify_main.return_value = 'f' * 40
                TestPreflight.expect_rejected(lambda: TestPreflight.preflight.run_preflight(TestPreflight.SOURCE_COMMIT, root=root / 'main-changed'), 'Main reference change blocks preflight')
                verify_main.return_value = TestPreflight.MAIN_COMMIT
                authorize.return_value = {**TestPreflight.authorization_fixture(), 'source_commit': 'f' * 40}
                TestPreflight.expect_rejected(lambda: TestPreflight.preflight.run_preflight(TestPreflight.SOURCE_COMMIT, root=root / 'source-mismatch'), 'Authorized source mismatch rejected')
                authorize.return_value = TestPreflight.authorization_fixture()
                unknown_root = root / 'unknown'
                with TestPreflight.preflight.state.exclusive_upgrade_lock(unknown_root) as locked_root:
                    operation_id = TestPreflight.preflight.state.begin_operation(locked_root, 'approve', TestPreflight.SOURCE_COMMIT, TestPreflight.PACKAGE_ID)
                    TestPreflight.preflight.state.finish_operation(locked_root, operation_id, 3)
                calls_before = collect.call_count
                TestPreflight.expect_rejected(lambda: TestPreflight.preflight.run_preflight(root=unknown_root), 'Unresolved operation blocks safety preflight')
                TestPreflight.check(collect.call_count == calls_before, 'Blocked preflight performs no network query')
                completed_root = root / 'committed'
                with TestPreflight.preflight.state.exclusive_upgrade_lock(completed_root) as locked_root:
                    operation_id = TestPreflight.preflight.state.begin_operation(locked_root, 'commit', TestPreflight.SOURCE_COMMIT, TestPreflight.PACKAGE_ID)
                    TestPreflight.preflight.state.finish_operation(locked_root, operation_id, 0)
                TestPreflight.expect_rejected(lambda: TestPreflight.preflight.run_preflight(root=completed_root), 'Completed first upgrade blocks repeated preflight')
                TestPreflight.check(save.call_count == 1, 'Rejected preflights save no additional baseline')
        if TestPreflight.PASSED != 23:
            raise AssertionError(f'Unexpected test count: {TestPreflight.PASSED}')
        print(f'\nUpgrade safety preflight tests: {TestPreflight.PASSED}/23')
        print('ALL UPGRADE SAFETY PREFLIGHT TESTS PASSED')


def verify_export():

    from upgrade_chaincode import Source, Build, export_source
    from unittest.mock import patch

    for reference in ("feature/private", "../main", "HEAD"):

        try:
            export_source(reference, True)

        except Source.SourceIntegrityError:
            pass

        else:
            raise AssertionError("Unmerged source accepted")

    with (
        patch.object(
            Source, "git_text",
            side_effect=[
                "a"*40, "a"*40, "b"*40,
                "c"*40, "c"*40, "c"*40
            ]
        ),
        patch.object(Source, "require_ancestor"),
        patch.object(
            Source, "read_committed_files", return_value={}
        ),
        patch.object(Build, "assert_ignored"),
    ):
        assert export_source("origin/main", False) is None

    with (
        patch.object(
            Source, "git_text",
            side_effect=[
                "a"*40, "a"*40, "b"*40,
                "c"*40, "c"*40, "c"*40
            ]
        ),
        patch.object(Source, "require_ancestor"),
        patch.object(
            Source, "read_committed_files", return_value={}
        ),
        patch.object(Build, "assert_ignored"),
    ):
        try:
            export_source("origin/main", True)

        except Source.SourceIntegrityError:
            pass

        else:
            raise AssertionError("Unchanged baseline allowed")

    print(
        "[PASS] Source export refuses personal refs "
        "and unchanged baseline"
    )


if __name__ == "__main__":

    import sys

    offline = "--offline" in sys.argv

    verify_export()

    groups = [
        TestCredentials,
        TestSource,
        TestBuild,
        TestArtifacts,
        TestAuthorization,
        TestState,
        TestGuard,
        TestRunner,
        TestPreflight
    ]

    if not offline:
        groups += [TestStartup, TestMigration]

    TestPackage.main(offline=offline)

    for group in groups:

        if group in (TestStartup, TestMigration):

            try:
                group.main()

            except Exception as error:

                raise SystemExit(
                    group.__name__ + " FAILED: "
                    + type(error).__name__
                ) from None

        else:
            group.main()

    print("ALL SELECTED STAGE 06 PYTHON TESTS PASSED")
