import sys
from contextlib import contextmanager
from datetime import datetime
from datetime import datetime, timezone
from pathlib import Path
from pathlib import Path, PurePosixPath
import argparse
import base64
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import uuid
import zipfile

# 保留首次升级默认行为；买家验收升级使用单独的包、快照和操作记录。
BUYER_UPGRADE = '--buyer-review-upgrade' in sys.argv
UPGRADE_DIRECTORY = 'chaincode-upgrade-buyer' if BUYER_UPGRADE else 'chaincode-upgrade'
BASE_VERSION, BASE_SEQUENCE = ('2.0', '2') if BUYER_UPGRADE else ('1.0', '1')
TARGET_VERSION = '3.0' if BUYER_UPGRADE else '2.0'


def publish_staged_directory(staging, destination):
    """Publish a completed directory atomically, allowing Windows locks to clear."""
    delays = (0.25, 0.5, 1, 2, 4, 8) if os.name == 'nt' else ()
    for delay in (*delays, None):
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f'Upgrade destination already exists: {destination}')
        try:
            staging.rename(destination)
            return
        except OSError as error:
            if delay is None or getattr(error, 'winerror', None) not in {5, 32, 33}:
                raise
            print(f'[WAIT] Windows directory rename: {destination.name}; retry in {delay}s', flush=True)
            time.sleep(delay)


class Source:
    'Verify chaincode upgrade source provenance against Git objects.'

    argparse = argparse

    hashlib = hashlib

    json = json

    re = re

    subprocess = subprocess

    zipfile = zipfile

    Path = Path

    PurePosixPath = PurePosixPath

    PROJECT_ROOT = Path(__file__).resolve().parents[3]

    UPGRADE_ROOT = PROJECT_ROOT / 'runtime' / UPGRADE_DIRECTORY

    SOURCE_REF = 'origin/main'

    BASELINE_COMMIT = 'e367045'

    CHAINCODE_PATH = 'blockchain/chaincode'

    COMMIT_PATTERN = re.compile('[a-f0-9]{40}')

    SHA256_PATTERN = re.compile('[a-f0-9]{64}')

    MANIFEST_FIELDS = {'schema_version', 'source_ref', 'main_commit_at_export', 'source_commit', 'baseline_commit', 'chaincode_tree', 'archive_sha256', 'exported_at'}

    REQUIRED_FILES = {f'{CHAINCODE_PATH}/package.json', f'{CHAINCODE_PATH}/package-lock.json', f'{CHAINCODE_PATH}/tsconfig.json', f'{CHAINCODE_PATH}/index.ts', f'{CHAINCODE_PATH}/contracts/trustagent.ts'}

    class SourceIntegrityError(RuntimeError):
        """Upgrade source failed integrity verification."""

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Source.SourceIntegrityError(message)

    @staticmethod
    def git_bytes(*arguments):
        result = Source.subprocess.run(['git', *arguments], cwd=Source.PROJECT_ROOT, capture_output=True)
        Source.require(result.returncode == 0, 'Git source verification failed.')
        return result.stdout

    @staticmethod
    def git_text(*arguments):
        return Source.git_bytes(*arguments).decode('utf-8').strip()

    @staticmethod
    def require_ancestor(ancestor, descendant):
        result = Source.subprocess.run(['git', 'merge-base', '--is-ancestor', ancestor, descendant], cwd=Source.PROJECT_ROOT, capture_output=True)
        Source.require(result.returncode == 0, 'Source commit ancestry verification failed.')

    @staticmethod
    def sha256_file(path):
        with Source.Path(path).open('rb') as handle:
            return Source.hashlib.file_digest(handle, 'sha256').hexdigest()

    @staticmethod
    def reject_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            Source.require(key not in result, 'Duplicate manifest field.')
            result[key] = value
        return result

    @staticmethod
    def validate_manifest(manifest):
        Source.require(isinstance(manifest, dict) and set(manifest) == Source.MANIFEST_FIELDS, 'Invalid source manifest fields.')
        Source.require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1, 'Unsupported source manifest version.')
        Source.require(manifest['source_ref'] == Source.SOURCE_REF, 'Invalid source reference.')
        for field in ('main_commit_at_export', 'source_commit', 'baseline_commit', 'chaincode_tree'):
            value = manifest[field]
            Source.require(isinstance(value, str) and Source.COMMIT_PATTERN.fullmatch(value), f'Invalid manifest identifier: {field}')
        value = manifest['archive_sha256']
        Source.require(isinstance(value, str) and Source.SHA256_PATTERN.fullmatch(value), 'Invalid archive SHA256.')
        Source.require(isinstance(manifest['exported_at'], str) and bool(manifest['exported_at']), 'Missing export timestamp.')
        return manifest

    @staticmethod
    def read_manifest(path):
        try:
            manifest = Source.json.loads(Source.Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=Source.reject_duplicate_keys)
        except (OSError, ValueError, UnicodeError):
            raise Source.SourceIntegrityError('Cannot read source manifest.') from None
        return Source.validate_manifest(manifest)

    @staticmethod
    def validate_archive_path(name):
        Source.require(isinstance(name, str) and bool(name) and ('\\' not in name) and (':' not in name), 'Unsafe archive path.')
        normalized = name.rstrip('/')
        parts = normalized.split('/')
        Source.require(all((part not in ('', '.', '..') for part in parts)), 'Unsafe archive path component.')
        Source.require(all((part == part.rstrip(' .') for part in parts)), 'Unsafe Windows archive path.')
        path = Source.PurePosixPath(normalized)
        Source.require(not path.is_absolute(), 'Absolute archive path rejected.')
        allowed_parent = normalized in {'blockchain', Source.CHAINCODE_PATH}
        Source.require(allowed_parent or normalized.startswith(Source.CHAINCODE_PATH + '/'), 'Archive path outside chaincode directory.')
        Source.require(not any((part.lower() in {'node_modules', 'dist', '.git'} for part in parts)), 'Forbidden build artifact in archive.')
        return normalized

    @staticmethod
    def read_committed_files(commit):
        raw = Source.git_bytes('ls-tree', '-r', '-z', commit, '--', Source.CHAINCODE_PATH + '/')
        files = {}
        for entry in raw.split(b'\x00'):
            if not entry:
                continue
            metadata, name = entry.split(b'\t', 1)
            mode, kind, object_id = metadata.decode('ascii').split()
            Source.require(mode in {'100644', '100755'} and kind == 'blob', 'Non-regular committed file rejected.')
            filename = name.decode('utf-8')
            Source.validate_archive_path(filename)
            files[filename] = object_id
        Source.require(Source.REQUIRED_FILES.issubset(files), 'Required committed source files missing.')
        return files

    @staticmethod
    def verify_archive_contents(archive_path, committed_files):
        observed = set()
        seen_paths = set()
        with Source.zipfile.ZipFile(archive_path) as archive:
            for entry in archive.infolist():
                filename = Source.validate_archive_path(entry.filename)
                folded = filename.casefold()
                Source.require(folded not in seen_paths, 'Duplicate or case-conflicting archive path.')
                seen_paths.add(folded)
                mode = entry.external_attr >> 16 & 61440
                Source.require(mode in {0, 32768, 16384}, 'Non-regular archive entry rejected.')
                if entry.is_dir():
                    continue
                Source.require(filename in committed_files, 'Unexpected archive file.')
                expected = Source.git_bytes('cat-file', 'blob', committed_files[filename])
                actual = archive.read(entry)
                Source.require(actual == expected, 'Archive content differs from committed source.')
                observed.add(filename)
        Source.require(observed == set(committed_files), 'Archive does not contain the complete committed source.')
        return len(observed)

    @staticmethod
    def verify_source(source_commit):
        Source.require(isinstance(source_commit, str) and Source.COMMIT_PATTERN.fullmatch(source_commit), 'Full source commit hash required.')
        directory = Source.UPGRADE_ROOT / source_commit
        manifest_path = directory / 'source-manifest.json'
        archive_path = directory / 'chaincode-source.zip'
        manifest = Source.read_manifest(manifest_path)
        Source.require(manifest['source_commit'] == source_commit, 'Source directory and manifest commit differ.')
        baseline = Source.git_text('rev-parse', '--verify', f'{Source.BASELINE_COMMIT}^{{commit}}')
        main = Source.git_text('rev-parse', '--verify', Source.SOURCE_REF + '^{commit}')
        Source.require(manifest['baseline_commit'] == baseline, 'Unexpected baseline commit.')
        Source.require_ancestor(baseline, source_commit)
        Source.require_ancestor(source_commit, manifest['main_commit_at_export'])
        Source.require_ancestor(manifest['main_commit_at_export'], main)
        tree = Source.git_text('rev-parse', f'{source_commit}:{Source.CHAINCODE_PATH}')
        baseline_tree = Source.git_text('rev-parse', f'{baseline}:{Source.CHAINCODE_PATH}')
        Source.require(tree != baseline_tree, 'Unchanged baseline cannot be upgraded.')
        Source.require(manifest['chaincode_tree'] == tree, 'Chaincode tree hash mismatch.')
        Source.require(Source.sha256_file(archive_path) == manifest['archive_sha256'], 'Archive SHA256 mismatch.')
        committed_files = Source.read_committed_files(source_commit)
        count = Source.verify_archive_contents(archive_path, committed_files)
        return {'source_commit': source_commit, 'chaincode_tree': tree, 'archive_sha256': manifest['archive_sha256'], 'verified_files': count}

    @staticmethod
    def main():
        parser = Source.argparse.ArgumentParser()
        parser.add_argument('--source-commit', required=True)
        args = parser.parse_args()
        try:
            result = Source.verify_source(args.source_commit)
        except Source.SourceIntegrityError as error:
            print(f'SOURCE INTEGRITY REJECTED: {error}')
            raise SystemExit(2) from None
        except Exception as error:
            print('SOURCE INTEGRITY CHECK FAILED:', type(error).__name__)
            raise SystemExit(1) from None
        print(Source.json.dumps(result, ensure_ascii=True, sort_keys=True))
        print('UPGRADE SOURCE INTEGRITY VERIFIED')


class Build:
    'Build a verified main-branch chaincode source in isolation.'

    argparse = argparse

    hashlib = hashlib

    importlib = importlib

    io = io

    json = json

    os = os

    re = re

    shutil = shutil

    stat = stat

    subprocess = subprocess

    tempfile = tempfile

    zipfile = zipfile

    datetime = datetime

    timezone = timezone

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    integrity = Source

    PROJECT_ROOT = integrity.PROJECT_ROOT

    UPGRADE_ROOT = integrity.UPGRADE_ROOT

    CHAINCODE_PATH = integrity.CHAINCODE_PATH

    MAX_ARCHIVE_BYTES = 64 * 1024 * 1024

    MAX_EXTRACTED_BYTES = 128 * 1024 * 1024

    WINDOWS_RESERVED = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$', *{f'COM{i}' for i in range(1, 10)}, *{f'LPT{i}' for i in range(1, 10)}, 'COM¹', 'COM²', 'COM³', 'LPT¹', 'LPT²', 'LPT³'}

    class BuildError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Build.BuildError(message)

    @staticmethod
    def validate_windows_path(filename):
        normalized = Build.integrity.validate_archive_path(filename)
        for part in normalized.split('/'):
            Build.require(not any((ord(char) < 32 or char in '<>"|?*' for char in part)), 'Invalid Windows filename character.')
            Build.require(part.split('.')[0].rstrip(' ').upper() not in Build.WINDOWS_RESERVED, 'Reserved Windows filename rejected.')
        return normalized

    @staticmethod
    def assert_regular_path(path):
        info = path.lstat()
        Build.require(not Build.stat.S_ISLNK(info.st_mode), 'Symbolic link rejected.')
        attributes = getattr(info, 'st_file_attributes', 0)
        Build.require(not attributes & getattr(Build.stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 1024), 'Windows reparse point rejected.')

    @staticmethod
    def assert_ignored(path):
        relative = path.relative_to(Build.PROJECT_ROOT)
        result = Build.subprocess.run(['git', 'check-ignore', '-q', '--', relative.as_posix()], cwd=Build.PROJECT_ROOT, capture_output=True)
        Build.require(result.returncode == 0, 'Build path is not protected by Git ignore.')

    @staticmethod
    def read_verified_archive(source_commit):
        Build.require(isinstance(source_commit, str) and Build.integrity.COMMIT_PATTERN.fullmatch(source_commit), 'Full source commit hash required.')
        directory = Build.UPGRADE_ROOT / source_commit
        archive_path = directory / 'chaincode-source.zip'
        for path in (Build.PROJECT_ROOT / 'runtime', Build.UPGRADE_ROOT, directory, archive_path, directory / 'source-manifest.json'):
            Build.assert_regular_path(path)
        Build.require(archive_path.stat().st_size <= Build.MAX_ARCHIVE_BYTES, 'Source archive exceeds size limit.')
        verified = Build.integrity.verify_source(source_commit)
        with archive_path.open('rb') as handle:
            content = handle.read(Build.MAX_ARCHIVE_BYTES + 1)
        Build.require(len(content) <= Build.MAX_ARCHIVE_BYTES, 'Source archive exceeds size limit.')
        Build.require(Build.hashlib.sha256(content).hexdigest() == verified['archive_sha256'], 'Source archive changed after verification.')
        return (verified, content)

    @staticmethod
    def extract_verified_archive(content, destination):
        destination = Build.Path(destination)
        Build.require(destination.is_dir() and (not any(destination.iterdir())), 'Extraction directory must be empty.')
        Build.assert_regular_path(destination)
        with Build.zipfile.ZipFile(Build.io.BytesIO(content)) as archive:
            entries = archive.infolist()
            Build.require(sum((entry.file_size for entry in entries)) <= Build.MAX_EXTRACTED_BYTES, 'Extracted source exceeds size limit.')
            seen = set()
            validated = []
            for entry in entries:
                filename = Build.validate_windows_path(entry.filename)
                folded = filename.casefold()
                Build.require(folded not in seen, 'Duplicate archive path rejected.')
                seen.add(folded)
                mode = entry.external_attr >> 16 & 61440
                Build.require(mode in {0, 32768, 16384}, 'Non-regular archive entry rejected.')
                validated.append((entry, filename))
            for entry, filename in validated:
                target = destination.joinpath(*filename.split('/'))
                Build.require(target.resolve().is_relative_to(destination.resolve()), 'Extraction target escaped build directory.')
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, target.open('xb') as output:
                    Build.shutil.copyfileobj(source, output)

    @staticmethod
    def run_checked(arguments, cwd, environment):
        result = Build.subprocess.run(arguments, cwd=cwd, env=environment, shell=False)
        Build.require(result.returncode == 0, f'Build command failed: {arguments[0]}')

    @staticmethod
    def build_environment():
        allowed_names = {'PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'HOMEDRIVE', 'HOMEPATH', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMDATA', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE'}
        environment = {key: value for key, value in Build.os.environ.items() if key.upper() in allowed_names}
        environment['CI'] = 'true'
        environment['NPM_CONFIG_AUDIT'] = 'false'
        environment['NPM_CONFIG_FUND'] = 'false'
        environment['NPM_CONFIG_IGNORE_SCRIPTS'] = 'true'
        return environment

    @staticmethod
    def resolve_build_tools():
        node = Build.shutil.which('node')
        npm = Build.shutil.which('npm.cmd' if Build.os.name == 'nt' else 'npm')
        Build.require(node is not None, 'Node.js executable not found.')
        Build.require(npm is not None, 'npm executable not found.')
        if Build.os.name == 'nt':
            npm_cli = Build.Path(npm).parent / 'node_modules' / 'npm' / 'bin' / 'npm-cli.js'
            Build.require(npm_cli.is_file(), 'npm CLI JavaScript entry not found.')
            npm_command = [node, str(npm_cli)]
        else:
            npm_command = [npm]
        return (node, npm_command)

    @staticmethod
    def run_build_commands(chaincode_directory):
        node, npm_command = Build.resolve_build_tools()
        environment = Build.build_environment()
        package_file = chaincode_directory / 'package.json'
        package = Build.json.loads(package_file.read_text(encoding='utf-8-sig'))
        Build.require(package.get('main') == 'dist/index.js', 'Unexpected chaincode entry point.')
        Build.require(package.get('scripts', {}).get('build') == 'tsc', 'Unexpected chaincode build command.')
        Build.require((chaincode_directory / 'package-lock.json').is_file(), 'Missing dependency lock file.')
        Build.run_checked([*npm_command, 'ci', '--ignore-scripts', '--include=dev', '--no-audit', '--no-fund'], chaincode_directory, environment)
        compiler = chaincode_directory / 'node_modules' / 'typescript' / 'bin' / 'tsc'
        Build.require(compiler.is_file(), 'TypeScript compiler not installed.')
        Build.run_checked([node, str(compiler), '--project', 'tsconfig.json'], chaincode_directory, environment)
        Build.require((chaincode_directory / 'dist' / 'index.js').is_file(), 'Compiled chaincode entry point missing.')

    @staticmethod
    def collect_build_artifacts(chaincode_directory):
        files = [chaincode_directory / 'package.json', chaincode_directory / 'package-lock.json']
        dist = chaincode_directory / 'dist'
        Build.require(dist.is_dir(), 'Build output directory missing.')
        Build.assert_regular_path(dist)
        for root, directories, filenames in Build.os.walk(dist, followlinks=False):
            root = Build.Path(root)
            for directory in directories:
                Build.assert_regular_path(root / directory)
            for filename in filenames:
                files.append(root / filename)
        artifacts = {}
        for path in sorted(files):
            Build.assert_regular_path(path)
            Build.require(path.is_file(), 'Non-regular build artifact rejected.')
            relative = path.relative_to(chaincode_directory).as_posix()
            artifacts[relative] = {'sha256': Build.integrity.sha256_file(path), 'size_bytes': path.stat().st_size}
        Build.require('dist/index.js' in artifacts, 'Compiled chaincode entry point missing.')
        return artifacts

    @staticmethod
    def execute_build(source_commit, apply=False):
        verified, content = Build.read_verified_archive(source_commit)
        directory = Build.UPGRADE_ROOT / source_commit
        build_directory = directory / 'build'
        Build.assert_ignored(build_directory / 'probe')
        Build.require(not build_directory.exists(), 'Build directory already exists.')
        print('[PASS] Committed source integrity verified')
        print('[PASS] Build directory protected by Git ignore')
        if not apply:
            print('CHECK MODE: No dependencies installed.')
            print('UPGRADE BUILD PREFLIGHT PASSED')
            return
        temporary = Build.Path(Build.tempfile.mkdtemp(prefix='build-staging-', dir=directory))
        try:
            Build.assert_ignored(temporary / 'probe')
            Build.extract_verified_archive(content, temporary)
            chaincode_directory = temporary / Build.CHAINCODE_PATH
            Build.run_build_commands(chaincode_directory)
            artifacts = Build.collect_build_artifacts(chaincode_directory)
            manifest = {'schema_version': 1, **verified, 'built_at': Build.datetime.now(Build.timezone.utc).isoformat(), 'artifacts': artifacts}
            (temporary / 'build-manifest.json').write_text(Build.json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + '\n', encoding='utf-8')
            Build.require(not build_directory.exists(), 'Build destination appeared during compilation.')
            publish_staged_directory(temporary, build_directory)
            print('[PASS] Independent chaincode build completed')
            print('[PASS] Build artifact manifest created')
            print(f'Build artifacts: {len(artifacts)}')
            print('UPGRADE CHAINCODE BUILD COMPLETED')
        finally:
            if temporary.exists():
                Build.shutil.rmtree(temporary)

    @staticmethod
    def main():
        parser = Build.argparse.ArgumentParser()
        parser.add_argument('--source-commit', required=True)
        parser.add_argument('--apply', action='store_true')
        args = parser.parse_args()
        try:
            Build.execute_build(args.source_commit, args.apply)
        except (Build.BuildError, Build.integrity.SourceIntegrityError) as error:
            print(f'UPGRADE BUILD REJECTED: {error}')
            raise SystemExit(2) from None
        except Exception as error:
            print('UPGRADE BUILD FAILED:', type(error).__name__)
            raise SystemExit(1) from None


class Artifacts:
    'Prepare verified chaincode runtime files for Fabric packaging.'

    argparse = argparse

    hashlib = hashlib

    importlib = importlib

    json = json

    re = re

    shutil = shutil

    tempfile = tempfile

    datetime = datetime

    timezone = timezone

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    builder = Build

    integrity = builder.integrity

    UPGRADE_ROOT = builder.UPGRADE_ROOT

    CHAINCODE_PATH = builder.CHAINCODE_PATH

    REQUIRED_ARTIFACTS = {'package.json', 'package-lock.json', 'dist/index.js'}

    BUILD_MANIFEST_FIELDS = {'schema_version', 'source_commit', 'chaincode_tree', 'archive_sha256', 'verified_files', 'built_at', 'artifacts'}

    MAX_ARTIFACT_BYTES = 128 * 1024 * 1024

    SHA256_PATTERN = re.compile('[a-f0-9]{64}')

    class PackageError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Artifacts.PackageError(message)

    @staticmethod
    def read_build_manifest(path):
        Artifacts.builder.assert_regular_path(path)
        manifest = Artifacts.json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=Artifacts.integrity.reject_duplicate_keys)
        Artifacts.require(isinstance(manifest, dict) and set(manifest) == Artifacts.BUILD_MANIFEST_FIELDS, 'Invalid build manifest fields.')
        Artifacts.require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1, 'Unsupported build manifest version.')
        Artifacts.require(isinstance(manifest['built_at'], str) and bool(manifest['built_at']), 'Missing build timestamp.')
        return manifest

    @staticmethod
    def validate_artifact_path(filename):
        Artifacts.require(isinstance(filename, str) and bool(filename), 'Invalid artifact path.')
        Artifacts.require(filename in {'package.json', 'package-lock.json'} or filename.startswith('dist/'), 'Unexpected packaging artifact.')
        Artifacts.require(not filename.endswith('/'), 'Artifact must be a file.')
        validation_path = filename
        if filename.startswith('dist/'):
            validation_path = 'compiled/' + filename[5:]
        Artifacts.builder.validate_windows_path(f'{Artifacts.CHAINCODE_PATH}/{validation_path}')
        forbidden_names = {'.env', '.npmrc', '.git', 'node_modules', 'keystore', 'wallets', 'secrets'}
        for part in filename.split('/'):
            lowered = part.lower()
            Artifacts.require(lowered not in forbidden_names and (not lowered.startswith('.env.')) and (not lowered.endswith(('.pem', '.key', '.pfx', '.p12', '_sk'))), 'Sensitive artifact path rejected.')
        return filename

    @staticmethod
    def validate_artifact_records(records):
        Artifacts.require(isinstance(records, dict) and Artifacts.REQUIRED_ARTIFACTS.issubset(records), 'Required packaging artifacts missing.')
        seen = set()
        total_bytes = 0
        for filename, record in records.items():
            Artifacts.validate_artifact_path(filename)
            folded = filename.casefold()
            Artifacts.require(folded not in seen, 'Case-conflicting artifact paths.')
            seen.add(folded)
            Artifacts.require(isinstance(record, dict) and set(record) == {'sha256', 'size_bytes'}, 'Invalid artifact record.')
            digest = record['sha256']
            size = record['size_bytes']
            Artifacts.require(isinstance(digest, str) and Artifacts.SHA256_PATTERN.fullmatch(digest), 'Invalid artifact SHA256.')
            Artifacts.require(type(size) is int and size >= 0, 'Invalid artifact size.')
            total_bytes += size
            Artifacts.require(total_bytes <= Artifacts.MAX_ARTIFACT_BYTES, 'Packaging artifacts exceed size limit.')
        return records

    @staticmethod
    def verify_build(source_commit):
        verified = Artifacts.integrity.verify_source(source_commit)
        source_directory = Artifacts.UPGRADE_ROOT / source_commit
        build_directory = source_directory / 'build'
        chaincode_directory = build_directory / Artifacts.CHAINCODE_PATH
        for path in (source_directory, build_directory, build_directory / 'blockchain', chaincode_directory):
            Artifacts.builder.assert_regular_path(path)
            Artifacts.require(path.is_dir(), 'Build directory missing.')
        manifest = Artifacts.read_build_manifest(build_directory / 'build-manifest.json')
        for field in ('source_commit', 'chaincode_tree', 'archive_sha256', 'verified_files'):
            Artifacts.require(manifest[field] == verified[field], 'Build provenance mismatch.')
        records = Artifacts.validate_artifact_records(manifest['artifacts'])
        actual = Artifacts.builder.collect_build_artifacts(chaincode_directory)
        Artifacts.require(actual == records, 'Build artifacts differ from manifest.')
        for filename in ('package.json', 'package-lock.json'):
            expected = Artifacts.integrity.git_bytes('show', f'{source_commit}:{Artifacts.CHAINCODE_PATH}/{filename}')
            actual_bytes = (chaincode_directory / filename).read_bytes()
            Artifacts.require(actual_bytes == expected, 'Package metadata differs from committed source.')
        return (verified, chaincode_directory, records)

    @staticmethod
    def copy_verified_artifacts(source_directory, destination, records):
        Artifacts.validate_artifact_records(records)
        Artifacts.require(destination.is_dir() and (not any(destination.iterdir())), 'Packaging directory must be empty.')
        Artifacts.builder.assert_regular_path(destination)
        for filename, record in sorted(records.items()):
            source = source_directory.joinpath(*filename.split('/'))
            target = destination.joinpath(*filename.split('/'))
            Artifacts.require(target.resolve().is_relative_to(destination.resolve()), 'Packaging path escaped destination.')
            Artifacts.builder.assert_regular_path(source)
            Artifacts.require(source.is_file(), 'Packaging artifact is not a regular file.')
            with source.open('rb') as handle:
                content = handle.read(record['size_bytes'] + 1)
            Artifacts.require(len(content) == record['size_bytes'], 'Artifact size changed before packaging.')
            Artifacts.require(Artifacts.hashlib.sha256(content).hexdigest() == record['sha256'], 'Artifact hash changed before packaging.')
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as handle:
                handle.write(content)

    @staticmethod
    def prepare_package(source_commit, apply=False):
        verified, chaincode_directory, records = Artifacts.verify_build(source_commit)
        source_directory = Artifacts.UPGRADE_ROOT / source_commit
        destination = source_directory / 'package'
        Artifacts.builder.assert_ignored(destination / 'probe')
        Artifacts.require(not destination.exists() and (not destination.is_symlink()), 'Packaging directory already exists.')
        print('[PASS] Build provenance verified')
        print('[PASS] Build artifact hashes verified')
        print('[PASS] Committed package metadata verified')
        if not apply:
            print('CHECK MODE: No packaging files created.')
            print('UPGRADE PACKAGE PREFLIGHT PASSED')
            return
        temporary = Artifacts.Path(Artifacts.tempfile.mkdtemp(prefix='package-staging-', dir=source_directory))
        try:
            Artifacts.builder.assert_ignored(temporary / 'probe')
            runtime_directory = temporary / 'chaincode'
            runtime_directory.mkdir()
            Artifacts.copy_verified_artifacts(chaincode_directory, runtime_directory, records)
            manifest = {'schema_version': 1, **verified, 'prepared_at': Artifacts.datetime.now(Artifacts.timezone.utc).isoformat(), 'artifacts': records}
            (temporary / 'package-input-manifest.json').write_text(Artifacts.json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + '\n', encoding='utf-8')
            Artifacts.require(not destination.exists() and (not destination.is_symlink()), 'Packaging destination appeared unexpectedly.')
            publish_staged_directory(temporary, destination)
            print('[PASS] Runtime-only packaging directory created')
            print('[PASS] Packaging input manifest created')
            print(f'Packaging artifacts: {len(records)}')
            print('UPGRADE PACKAGE INPUT READY')
        finally:
            if temporary.exists():
                Artifacts.shutil.rmtree(temporary)

    @staticmethod
    def main():
        parser = Artifacts.argparse.ArgumentParser()
        parser.add_argument('--source-commit', required=True)
        parser.add_argument('--apply', action='store_true')
        args = parser.parse_args()
        try:
            Artifacts.prepare_package(args.source_commit, args.apply)
        except (Artifacts.PackageError, Artifacts.builder.BuildError, Artifacts.integrity.SourceIntegrityError) as error:
            print(f'UPGRADE PACKAGE REJECTED: {error}')
            raise SystemExit(2) from None
        except Exception as error:
            print('UPGRADE PACKAGE FAILED:', type(error).__name__)
            raise SystemExit(1) from None


class PackageIntegrity:
    'Verify Fabric lifecycle packages against expected runtime artifacts.'

    hashlib = hashlib

    importlib = importlib

    io = io

    json = json

    re = re

    tarfile = tarfile

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    package = Artifacts

    LABEL_PATTERN = re.compile('[A-Za-z0-9]+(?:[-_.+][A-Za-z0-9]+)*')

    MAX_PACKAGE_BYTES = 160 * 1024 * 1024

    class PackageIntegrityError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise PackageIntegrity.PackageIntegrityError(message)

    @staticmethod
    def validate_label(label):
        PackageIntegrity.require(isinstance(label, str) and len(label) <= 128 and PackageIntegrity.LABEL_PATTERN.fullmatch(label), 'Invalid Fabric package label.')
        return label

    @staticmethod
    def calculate_package_id(content, label):
        PackageIntegrity.validate_label(label)
        PackageIntegrity.require(isinstance(content, bytes) and 0 < len(content) <= PackageIntegrity.MAX_PACKAGE_BYTES, 'Invalid package size.')
        digest = PackageIntegrity.hashlib.sha256(content).hexdigest()
        return f'{label}:{digest}'

    @staticmethod
    def read_tar_files(content, maximum_bytes):
        PackageIntegrity.require(isinstance(content, bytes) and 0 < len(content) <= PackageIntegrity.MAX_PACKAGE_BYTES, 'Invalid archive size.')
        files = {}
        seen = set()
        total_bytes = 0
        with PackageIntegrity.tarfile.open(fileobj=PackageIntegrity.io.BytesIO(content), mode='r:gz') as archive:
            for member in archive:
                name = member.name
                PackageIntegrity.require(bool(name) and '\\' not in name and (':' not in name) and (not name.startswith('/')), 'Unsafe package archive path.')
                parts = name.rstrip('/').split('/')
                PackageIntegrity.require(all((part not in {'', '.', '..'} for part in parts)), 'Unsafe package archive component.')
                folded = name.rstrip('/').casefold()
                PackageIntegrity.require(folded not in seen, 'Duplicate package archive path.')
                seen.add(folded)
                PackageIntegrity.require(member.isfile() or member.isdir(), 'Non-regular package entry rejected.')
                if member.isdir():
                    continue
                total_bytes += member.size
                PackageIntegrity.require(total_bytes <= maximum_bytes, 'Package content exceeds size limit.')
                handle = archive.extractfile(member)
                PackageIntegrity.require(handle is not None, 'Cannot read package entry.')
                with handle:
                    data = handle.read(member.size + 1)
                PackageIntegrity.require(len(data) == member.size, 'Package entry size mismatch.')
                files[name] = data
        return files

    @staticmethod
    def verify_package_bytes(content, expected_label, expected_records):
        PackageIntegrity.validate_label(expected_label)
        PackageIntegrity.package.validate_artifact_records(expected_records)
        outer = PackageIntegrity.read_tar_files(content, PackageIntegrity.MAX_PACKAGE_BYTES)
        PackageIntegrity.require(set(outer) == {'metadata.json', 'code.tar.gz'}, 'Unexpected Fabric package structure.')
        metadata = PackageIntegrity.json.loads(outer['metadata.json'].decode('utf-8'), object_pairs_hook=PackageIntegrity.package.integrity.reject_duplicate_keys)
        PackageIntegrity.require(isinstance(metadata, dict) and set(metadata) == {'path', 'type', 'label'}, 'Invalid Fabric package metadata.')
        PackageIntegrity.require(metadata['type'] == 'node', 'Unexpected chaincode language.')
        PackageIntegrity.require(metadata['label'] == expected_label, 'Fabric package label mismatch.')
        PackageIntegrity.require(isinstance(metadata['path'], str), 'Invalid chaincode metadata path.')
        runtime = PackageIntegrity.read_tar_files(outer['code.tar.gz'], PackageIntegrity.package.MAX_ARTIFACT_BYTES)
        records = {}
        for filename, data in runtime.items():
            PackageIntegrity.require(filename.startswith('src/'), 'Unexpected Fabric runtime path.')
            relative = filename[4:]
            PackageIntegrity.package.validate_artifact_path(relative)
            PackageIntegrity.require(relative not in records, 'Duplicate runtime artifact.')
            records[relative] = {'sha256': PackageIntegrity.hashlib.sha256(data).hexdigest(), 'size_bytes': len(data)}
        PackageIntegrity.require(records == expected_records, 'Packaged runtime differs from verified artifacts.')
        return {'package_id': PackageIntegrity.calculate_package_id(content, expected_label), 'package_label': expected_label, 'package_sha256': PackageIntegrity.hashlib.sha256(content).hexdigest(), 'package_size_bytes': len(content), 'artifact_count': len(records)}

    @staticmethod
    def verify_package_file(path, expected_label, expected_records):
        path = PackageIntegrity.Path(path)
        PackageIntegrity.package.builder.assert_regular_path(path)
        with path.open('rb') as handle:
            content = handle.read(PackageIntegrity.MAX_PACKAGE_BYTES + 1)
        return PackageIntegrity.verify_package_bytes(content, expected_label, expected_records)

    @staticmethod
    def verify_cli_package_id(calculated_id, cli_output):
        PackageIntegrity.require(isinstance(cli_output, str) and cli_output.strip() == calculated_id, 'Fabric CLI Package ID mismatch.')
        return calculated_id


class Packaging:
    'Generate and verify an isolated Fabric chaincode package.'

    argparse = argparse

    importlib = importlib

    json = json

    shutil = shutil

    subprocess = subprocess

    tempfile = tempfile

    datetime = datetime

    timezone = timezone

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    integrity = PackageIntegrity

    package = integrity.package

    builder = package.builder

    UPGRADE_ROOT = builder.UPGRADE_ROOT

    TOOLS_IMAGE = 'trustagent/fabric-tools:2.5.16-ca1.5.15'

    PACKAGE_LABEL = 'trustagent_' + TARGET_VERSION

    PACKAGE_FILENAME = f'{PACKAGE_LABEL}.tar.gz'

    class PackagingError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Packaging.PackagingError(message)

    @staticmethod
    def docker_command(arguments, input_directory, output_directory):
        docker = Packaging.shutil.which('docker')
        Packaging.require(docker is not None, 'Docker executable not found.')
        command = [docker, 'run', '--rm', '--pull=never', '--network', 'none', '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m', '--mount', f'type=bind,source={input_directory.resolve()},target=/input,readonly', '--mount', f'type=bind,source={output_directory.resolve()},target=/output', '--entrypoint', 'peer', Packaging.TOOLS_IMAGE, *arguments]
        result = Packaging.subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
        Packaging.require(result.returncode == 0, 'Fabric CLI packaging command failed.')
        return result.stdout.strip()

    @staticmethod
    def create_fabric_package(input_directory, output_directory, records, label=PACKAGE_LABEL):
        Packaging.integrity.validate_label(label)
        filename = f'{label}.tar.gz'
        package_path = output_directory / filename
        Packaging.require(not package_path.exists() and (not package_path.is_symlink()), 'Fabric package output already exists.')
        Packaging.docker_command(['lifecycle', 'chaincode', 'package', f'/output/{filename}', '--path', '/input', '--lang', 'node', '--label', label], input_directory, output_directory)
        Packaging.require(package_path.is_file(), 'Fabric CLI did not create package.')
        verified = Packaging.integrity.verify_package_file(package_path, label, records)
        cli_id = Packaging.docker_command(['lifecycle', 'chaincode', 'calculatepackageid', f'/output/{filename}'], input_directory, output_directory)
        Packaging.integrity.verify_cli_package_id(verified['package_id'], cli_id)
        final = Packaging.integrity.verify_package_file(package_path, label, records)
        Packaging.require(final == verified, 'Fabric package changed during verification.')
        return verified

    @staticmethod
    def execute_packaging(source_commit, apply=False):
        verified, chaincode_directory, records = Packaging.package.verify_build(source_commit)
        source_directory = Packaging.UPGRADE_ROOT / source_commit
        destination = source_directory / 'fabric-package'
        Packaging.builder.assert_ignored(destination / 'probe')
        Packaging.require(not destination.exists() and (not destination.is_symlink()), 'Fabric package directory already exists.')
        print('[PASS] Build provenance verified')
        print('[PASS] Packaging artifact records verified')
        if not apply:
            print('CHECK MODE: No Docker container started.')
            print('FABRIC PACKAGING PREFLIGHT PASSED')
            return
        temporary = Packaging.Path(Packaging.tempfile.mkdtemp(prefix='fabric-package-staging-', dir=source_directory))
        try:
            Packaging.builder.assert_ignored(temporary / 'probe')
            input_directory = temporary / 'input'
            output_directory = temporary / 'output'
            input_directory.mkdir()
            output_directory.mkdir()
            Packaging.package.copy_verified_artifacts(chaincode_directory, input_directory, records)
            result = Packaging.create_fabric_package(input_directory, output_directory, records)
            manifest = {'schema_version': 1, **verified, **result, 'tools_image': Packaging.TOOLS_IMAGE, 'package_filename': Packaging.PACKAGE_FILENAME, 'packaged_at': Packaging.datetime.now(Packaging.timezone.utc).isoformat(), 'artifacts': records}
            (output_directory / 'fabric-package-manifest.json').write_text(Packaging.json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + '\n', encoding='utf-8')
            Packaging.require(not destination.exists() and (not destination.is_symlink()), 'Fabric package destination appeared unexpectedly.')
            publish_staged_directory(output_directory, destination)
            print('[PASS] Fabric package generated')
            print('[PASS] Packaged runtime verified')
            print('[PASS] Fabric CLI Package ID confirmed')
            print(f"Package ID: {result['package_id']}")
            print('FABRIC UPGRADE PACKAGE READY')
        finally:
            if temporary.exists():
                Packaging.shutil.rmtree(temporary)

    @staticmethod
    def main():
        parser = Packaging.argparse.ArgumentParser()
        parser.add_argument('--source-commit', required=True)
        parser.add_argument('--apply', action='store_true')
        args = parser.parse_args()
        try:
            Packaging.execute_packaging(args.source_commit, args.apply)
        except (Packaging.PackagingError, Packaging.integrity.PackageIntegrityError, Packaging.package.PackageError, Packaging.builder.BuildError, Packaging.package.integrity.SourceIntegrityError) as error:
            print(f'FABRIC PACKAGING REJECTED: {error}')
            raise SystemExit(2) from None
        except Exception as error:
            print('FABRIC PACKAGING FAILED:', type(error).__name__)
            raise SystemExit(1) from None


class Authorization:
    'Authorize a Fabric upgrade package against merged main source.'

    argparse = argparse

    importlib = importlib

    json = json

    re = re

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    packager = Packaging

    integrity = packager.integrity

    package = packager.package

    builder = packager.builder

    source_integrity = package.integrity

    UPGRADE_ROOT = packager.UPGRADE_ROOT

    PACKAGE_LABEL = packager.PACKAGE_LABEL

    PACKAGE_FILENAME = packager.PACKAGE_FILENAME

    MANIFEST_FIELDS = {'schema_version', 'source_commit', 'chaincode_tree', 'archive_sha256', 'verified_files', 'package_id', 'package_label', 'package_sha256', 'package_size_bytes', 'artifact_count', 'tools_image', 'package_filename', 'packaged_at', 'artifacts'}

    PROVENANCE_FIELDS = ('source_commit', 'chaincode_tree', 'archive_sha256', 'verified_files')

    PACKAGE_FIELDS = ('package_id', 'package_label', 'package_sha256', 'package_size_bytes', 'artifact_count')

    class AuthorizationError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Authorization.AuthorizationError(message)

    @staticmethod
    def validate_source_commit(source_commit):
        Authorization.require(isinstance(source_commit, str) and Authorization.re.fullmatch('[a-f0-9]{40}', source_commit), 'Full source commit hash required.')
        return source_commit

    @staticmethod
    def verify_current_main_tree(source_commit, expected_tree):
        Authorization.validate_source_commit(source_commit)
        main_commit = Authorization.source_integrity.git_text(*['rev-parse', '--verify', Source.SOURCE_REF + '^{commit}']).strip()
        Authorization.source_integrity.require_ancestor(source_commit, main_commit)
        main_tree = Authorization.source_integrity.git_text(*['rev-parse', '--verify', f'{main_commit}:blockchain/chaincode']).strip()
        Authorization.require(main_tree == expected_tree, 'Main chaincode changed after package preparation.')
        return main_commit

    @staticmethod
    def read_package_manifest(path):
        Authorization.builder.assert_regular_path(path)
        Authorization.require(path.stat().st_size <= 4 * 1024 * 1024, 'Package manifest exceeds size limit.')
        with path.open('r', encoding='utf-8-sig') as handle:
            manifest = Authorization.json.load(handle, object_pairs_hook=Authorization.source_integrity.reject_duplicate_keys)
        Authorization.require(isinstance(manifest, dict) and set(manifest) == Authorization.MANIFEST_FIELDS, 'Unexpected package manifest fields.')
        Authorization.require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1, 'Unsupported package manifest schema.')
        return manifest

    @staticmethod
    def validate_package_manifest(manifest, provenance, records):
        Authorization.require(isinstance(manifest, dict) and set(manifest) == Authorization.MANIFEST_FIELDS, 'Invalid package manifest structure.')
        Authorization.require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1, 'Invalid manifest schema version.')
        for field in Authorization.PROVENANCE_FIELDS:
            Authorization.require(manifest[field] == provenance[field], f'Package provenance mismatch: {field}')
        Authorization.require(manifest['package_label'] == Authorization.PACKAGE_LABEL, 'Unexpected package label.')
        Authorization.require(manifest['package_filename'] == Authorization.PACKAGE_FILENAME, 'Unexpected package filename.')
        Authorization.require(manifest['tools_image'] == Authorization.packager.TOOLS_IMAGE, 'Unexpected packaging tools image.')
        Authorization.require(isinstance(manifest['packaged_at'], str) and bool(manifest['packaged_at'].strip()), 'Missing package timestamp.')
        Authorization.require(isinstance(manifest['package_sha256'], str) and Authorization.re.fullmatch('[a-f0-9]{64}', manifest['package_sha256']), 'Invalid package SHA256.')
        Authorization.require(manifest['package_id'] == f"{Authorization.PACKAGE_LABEL}:{manifest['package_sha256']}", 'Package ID and SHA256 mismatch.')
        Authorization.require(type(manifest['package_size_bytes']) is int and 0 < manifest['package_size_bytes'] <= Authorization.integrity.MAX_PACKAGE_BYTES, 'Invalid package size.')
        Authorization.package.validate_artifact_records(manifest['artifacts'])
        Authorization.require(manifest['artifacts'] == records, 'Package artifact manifest mismatch.')
        Authorization.require(type(manifest['artifact_count']) is int and manifest['artifact_count'] == len(records), 'Package artifact count mismatch.')

    @staticmethod
    def authorize_upgrade(source_commit):
        Authorization.validate_source_commit(source_commit)
        provenance, _chaincode_directory, records = Authorization.package.verify_build(source_commit)
        main_commit = Authorization.verify_current_main_tree(source_commit, provenance['chaincode_tree'])
        source_directory = Authorization.UPGRADE_ROOT / source_commit
        package_directory = source_directory / 'fabric-package'
        manifest_path = package_directory / 'fabric-package-manifest.json'
        package_path = package_directory / Authorization.PACKAGE_FILENAME
        for path in (Authorization.UPGRADE_ROOT, source_directory, package_directory, manifest_path, package_path):
            Authorization.builder.assert_regular_path(path)
        Authorization.builder.assert_ignored(package_path)
        manifest = Authorization.read_package_manifest(manifest_path)
        Authorization.validate_package_manifest(manifest, provenance, records)
        actual_package = Authorization.integrity.verify_package_file(package_path, Authorization.PACKAGE_LABEL, records)
        for field in Authorization.PACKAGE_FIELDS:
            Authorization.require(actual_package[field] == manifest[field], f'Actual package mismatch: {field}')
        final_main_commit = Authorization.verify_current_main_tree(source_commit, provenance['chaincode_tree'])
        Authorization.require(final_main_commit == main_commit, 'Main reference changed during authorization.')
        return {'source_commit': source_commit, 'main_commit': main_commit, 'chaincode_tree': provenance['chaincode_tree'], 'package_id': actual_package['package_id'], 'package_sha256': actual_package['package_sha256'], 'package_size_bytes': actual_package['package_size_bytes'], 'artifact_count': actual_package['artifact_count']}

    @staticmethod
    def main():
        parser = Authorization.argparse.ArgumentParser()
        parser.add_argument('--source-commit', required=True)
        parser.add_argument('--json', action='store_true')
        args = parser.parse_args()
        try:
            result = Authorization.authorize_upgrade(args.source_commit)
        except (Authorization.AuthorizationError, Authorization.integrity.PackageIntegrityError, Authorization.package.PackageError, Authorization.builder.BuildError, Authorization.source_integrity.SourceIntegrityError) as error:
            print(f'UPGRADE AUTHORIZATION REJECTED: {error}')
            raise SystemExit(2) from None
        except Exception as error:
            print('UPGRADE AUTHORIZATION FAILED:', type(error).__name__)
            raise SystemExit(1) from None
        if args.json:
            print(Authorization.json.dumps(result, sort_keys=True))
        else:
            print('[PASS] Merged main source verified')
            print('[PASS] Current main chaincode tree verified')
            print('[PASS] Build and package provenance verified')
            print('[PASS] Fabric package content verified')
            print(f"Source commit: {result['source_commit']}")
            print(f"Main commit: {result['main_commit']}")
            print(f"Package ID: {result['package_id']}")
            print('UPGRADE PACKAGE AUTHORIZATION PASSED')


class OperationState:
    'Persistent operation journal and exclusive upgrade lock.'

    json = json

    os = os

    re = re

    uuid = uuid

    contextmanager = contextmanager

    datetime = datetime

    timezone = timezone

    Path = Path

    PROJECT_ROOT = Path(__file__).resolve().parents[3]

    STATE_ROOT = PROJECT_ROOT / 'runtime' / UPGRADE_DIRECTORY / 'operation-state'

    WRITE_MODES = {'install', 'approve', 'commit'}

    UNRESOLVED_STATES = {'STARTED', 'UNKNOWN'}

    TERMINAL_STATES = {'COMPLETED', 'RECOVERED'}

    ALL_STATES = UNRESOLVED_STATES | TERMINAL_STATES

    RECORD_FIELDS = {'schema_version', 'operation_id', 'mode', 'source_commit', 'package_id', 'status', 'started_at', 'updated_at', 'exit_code', 'recovery_reference'}

    class OperationStateError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise OperationState.OperationStateError(message)

    @staticmethod
    def utc_now():
        return OperationState.datetime.now(OperationState.timezone.utc).isoformat()

    @staticmethod
    def reject_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            OperationState.require(key not in result, 'Duplicate operation record field.')
            result[key] = value
        return result

    @staticmethod
    def validate_identity(mode, source_commit, package_id):
        OperationState.require(mode in OperationState.WRITE_MODES, 'Unsupported write operation.')
        OperationState.require(isinstance(source_commit, str) and OperationState.re.fullmatch('[a-f0-9]{40}', source_commit), 'Invalid source commit.')
        OperationState.require(isinstance(package_id, str) and OperationState.re.fullmatch('trustagent_[23]\\.0:[a-f0-9]{64}', package_id), 'Invalid Package ID.')

    @staticmethod
    def validate_record(record):
        OperationState.require(isinstance(record, dict) and set(record) == OperationState.RECORD_FIELDS, 'Invalid operation record structure.')
        OperationState.require(type(record['schema_version']) is int and record['schema_version'] == 1, 'Unsupported operation record schema.')
        OperationState.require(isinstance(record['operation_id'], str) and OperationState.re.fullmatch('[a-f0-9]{32}', record['operation_id']), 'Invalid operation ID.')
        OperationState.validate_identity(record['mode'], record['source_commit'], record['package_id'])
        OperationState.require(record['status'] in OperationState.ALL_STATES, 'Invalid operation status.')
        for field in ('started_at', 'updated_at'):
            OperationState.require(isinstance(record[field], str) and bool(record[field]), 'Invalid operation timestamp.')
            try:
                parsed = OperationState.datetime.fromisoformat(record[field])
            except ValueError as error:
                raise OperationState.OperationStateError('Invalid timestamp format.') from error
            OperationState.require(parsed.tzinfo is not None, 'Timestamp must include timezone.')
        exit_code = record['exit_code']
        OperationState.require(exit_code is None or type(exit_code) is int, 'Invalid operation exit code.')
        reference = record['recovery_reference']
        if record['status'] == 'RECOVERED':
            OperationState.require(isinstance(reference, str) and OperationState.re.fullmatch('[a-f0-9]{64}', reference), 'Recovery evidence digest required.')
        else:
            OperationState.require(reference is None, 'Unexpected recovery reference.')
        if record['status'] == 'STARTED':
            OperationState.require(exit_code is None, 'Started operation cannot have an exit code.')
        elif record['status'] == 'COMPLETED':
            OperationState.require(type(exit_code) is int and exit_code == 0, 'Completed operation requires exit code zero.')
        elif record['status'] == 'UNKNOWN':
            OperationState.require(exit_code is None or exit_code != 0, 'Unknown operation cannot have successful exit code.')
        return record

    @staticmethod
    def assert_safe_path(path):
        path = OperationState.Path(path)
        if not path.exists() and (not path.is_symlink()):
            return
        info = path.lstat()
        OperationState.require(not path.is_symlink(), 'Symbolic operation state path rejected.')
        OperationState.require(not getattr(info, 'st_file_attributes', 0) & 1024, 'Reparse operation state path rejected.')

    @staticmethod
    def initialize_state_root(root):
        root = OperationState.Path(root)
        for parent in (root, *root.parents):
            OperationState.assert_safe_path(parent)
        root.mkdir(parents=True, exist_ok=True)
        OperationState.require(root.is_dir(), 'Operation state root must be a directory.')
        return root

    @staticmethod
    @contextmanager
    def exclusive_upgrade_lock(root=STATE_ROOT):
        root = OperationState.initialize_state_root(root)
        lock_path = root / 'upgrade.lock'
        OperationState.assert_safe_path(lock_path)
        with lock_path.open('a+b') as handle:
            handle.seek(0, OperationState.os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b'\x00')
                handle.flush()
            handle.seek(0)
            if OperationState.os.name == 'nt':
                import msvcrt
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as error:
                    raise OperationState.OperationStateError('Another upgrade operation holds the lock.') from error
                try:
                    yield root
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as error:
                    raise OperationState.OperationStateError('Another upgrade operation holds the lock.') from error
                try:
                    yield root
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def atomic_write_record(path, record):
        OperationState.validate_record(record)
        path = OperationState.Path(path)
        OperationState.assert_safe_path(path)
        temporary = path.with_name(f'.{path.name}.{OperationState.uuid.uuid4().hex}.tmp')
        try:
            with temporary.open('x', encoding='utf-8', newline='\n') as handle:
                OperationState.json.dump(record, handle, ensure_ascii=False, sort_keys=True, indent=2)
                handle.write('\n')
                handle.flush()
                OperationState.os.fsync(handle.fileno())
            OperationState.os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def read_record(path):
        path = OperationState.Path(path)
        OperationState.assert_safe_path(path)
        OperationState.require(path.is_file(), 'Operation record missing.')
        OperationState.require(path.stat().st_size <= 65536, 'Operation record exceeds size limit.')
        try:
            with path.open('r', encoding='utf-8') as handle:
                record = OperationState.json.load(handle, object_pairs_hook=OperationState.reject_duplicate_keys)
        except (OSError, ValueError) as error:
            raise OperationState.OperationStateError('Unable to read operation record.') from error
        OperationState.validate_record(record)
        OperationState.require(path.name == f"{record['operation_id']}.json", 'Operation record filename mismatch.')
        return record

    @staticmethod
    def list_records(root):
        root = OperationState.initialize_state_root(root)
        records = []
        for path in sorted(root.iterdir()):
            if path.name == 'upgrade.lock':
                continue
            OperationState.require(OperationState.re.fullmatch('[a-f0-9]{32}\\.json', path.name), 'Unexpected operation state file; inspect manually.')
            records.append(OperationState.read_record(path))
        return records

    @staticmethod
    def assert_no_unresolved_operations(root):
        for record in OperationState.list_records(root):
            OperationState.require(record['status'] not in OperationState.UNRESOLVED_STATES, f"Unresolved upgrade operation: {record['operation_id']} ({record['status']})")

    @staticmethod
    def begin_operation(root, mode, source_commit, package_id):
        OperationState.validate_identity(mode, source_commit, package_id)
        OperationState.assert_no_unresolved_operations(root)
        operation_id = OperationState.uuid.uuid4().hex
        timestamp = OperationState.utc_now()
        record = {'schema_version': 1, 'operation_id': operation_id, 'mode': mode, 'source_commit': source_commit, 'package_id': package_id, 'status': 'STARTED', 'started_at': timestamp, 'updated_at': timestamp, 'exit_code': None, 'recovery_reference': None}
        path = OperationState.Path(root) / f'{operation_id}.json'
        OperationState.require(not path.exists(), 'Operation ID collision.')
        OperationState.atomic_write_record(path, record)
        return operation_id

    @staticmethod
    def finish_operation(root, operation_id, exit_code):
        OperationState.require(isinstance(operation_id, str) and OperationState.re.fullmatch('[a-f0-9]{32}', operation_id), 'Invalid operation ID.')
        OperationState.require(exit_code is None or type(exit_code) is int, 'Invalid operation exit code.')
        path = OperationState.Path(root) / f'{operation_id}.json'
        record = OperationState.read_record(path)
        OperationState.require(record['status'] == 'STARTED', 'Operation is not in STARTED state.')
        record['status'] = 'COMPLETED' if exit_code == 0 else 'UNKNOWN'
        record['exit_code'] = exit_code
        record['updated_at'] = OperationState.utc_now()
        OperationState.atomic_write_record(path, record)
        return record['status']

    @staticmethod
    def execute_tracked_operation(mode, source_commit, package_id, action, root=STATE_ROOT):
        OperationState.require(callable(action), 'Operation action must be callable.')
        with OperationState.exclusive_upgrade_lock(root) as locked_root:
            operation_id = OperationState.begin_operation(locked_root, mode, source_commit, package_id)
            try:
                exit_code = action()
                OperationState.require(type(exit_code) is int, 'Operation must return an integer exit code.')
            except BaseException:
                OperationState.finish_operation(locked_root, operation_id, None)
                raise
            status = OperationState.finish_operation(locked_root, operation_id, exit_code)
            return {'operation_id': operation_id, 'status': status, 'exit_code': exit_code}


class Guard:
    'Guard lifecycle execution with persistent operation state.'

    importlib = importlib

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    state = OperationState

    class ExecutionGuardError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Guard.ExecutionGuardError(message)

    @staticmethod
    def inspect_operation_history(root=None):
        if root is None:
            root = Guard.state.STATE_ROOT
        root = Guard.Path(root)
        if not root.exists():
            return {'total_operations': 0, 'unresolved_operations': 0, 'write_blocked': False, 'operations': []}
        with Guard.state.exclusive_upgrade_lock(root) as locked_root:
            records = Guard.state.list_records(locked_root)
            unresolved = [record for record in records if record['status'] in Guard.state.UNRESOLVED_STATES]
            return {'total_operations': len(records), 'unresolved_operations': len(unresolved), 'write_blocked': bool(unresolved), 'operations': sorted(records, key=lambda record: (record['started_at'], record['operation_id']))}

    @staticmethod
    def execute_guarded_write(mode, source_commit, authorize, action, *, root=None):
        if root is None:
            root = Guard.state.STATE_ROOT
        Guard.require(mode in Guard.state.WRITE_MODES, 'Unsupported guarded write mode.')
        Guard.require(callable(authorize), 'Authorization callback required.')
        Guard.require(callable(action), 'Execution callback required.')
        with Guard.state.exclusive_upgrade_lock(root) as locked_root:
            Guard.state.assert_no_unresolved_operations(locked_root)
            approved = authorize(source_commit)
            Guard.require(isinstance(approved, dict), 'Invalid authorization result.')
            Guard.require(approved.get('source_commit') == source_commit, 'Authorized source commit mismatch.')
            package_id = approved.get('package_id')
            Guard.state.validate_identity(mode, source_commit, package_id)
            records = Guard.state.list_records(locked_root)
            Guard.require(not any((record['mode'] == 'commit' and record['status'] in Guard.state.TERMINAL_STATES for record in records)), 'First upgrade commit already recorded.')
            Guard.require(all((record['package_id'] == package_id for record in records)), 'Existing operation history uses another package.')
            operation_id = Guard.state.begin_operation(locked_root, mode, source_commit, package_id)
            try:
                exit_code = action(approved, operation_id)
                Guard.require(type(exit_code) is int, 'Execution must return an integer exit code.')
            except BaseException:
                Guard.state.finish_operation(locked_root, operation_id, None)
                raise
            status = Guard.state.finish_operation(locked_root, operation_id, exit_code)
            return {'operation_id': operation_id, 'status': status, 'exit_code': exit_code}


class History:
    'Inspect upgrade operation history without clearing records.'

    argparse = argparse

    importlib = importlib

    json = json

    Path = Path

    guard = Guard

    @staticmethod
    def main():
        parser = History.argparse.ArgumentParser()
        parser.add_argument('--json', action='store_true')
        args = parser.parse_args()
        try:
            result = History.guard.inspect_operation_history()
        except History.guard.state.OperationStateError as error:
            print(f'OPERATION HISTORY UNAVAILABLE: {error}')
            raise SystemExit(2) from None
        except Exception as error:
            print('OPERATION HISTORY CHECK FAILED:', type(error).__name__)
            raise SystemExit(1) from None
        if args.json:
            print(History.json.dumps(result, sort_keys=True, indent=2))
        else:
            print('===== UPGRADE OPERATION HISTORY =====')
            print(f"Total operations: {result['total_operations']}")
            print(f"Unresolved operations: {result['unresolved_operations']}")
            for record in result['operations']:
                print()
                for field in ('operation_id', 'mode', 'source_commit', 'package_id', 'status', 'started_at', 'updated_at', 'exit_code'):
                    print(f'{field}: {record[field]}')
            print()
            if result['write_blocked']:
                print('UPGRADE WRITES BLOCKED')
                print('Actual operation outcome must be verified.')
                print('Do not delete or manually clear operation records.')
            else:
                print('NO UNRESOLVED UPGRADE OPERATIONS')
                print('This does not authorize deployment.')
        raise SystemExit(3 if result['write_blocked'] else 0)


class Runner:
    'Host-side entry point for authorized Fabric lifecycle operations.'

    argparse = argparse

    importlib = importlib

    shutil = shutil

    subprocess = subprocess

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    authorization = Authorization

    execution_guard = Guard

    PROJECT_ROOT = SCRIPT_DIR.parents[2]

    NETWORK_ROOT = PROJECT_ROOT / 'blockchain' / 'network'

    ORGANIZATIONS_ROOT = NETWORK_ROOT / 'organizations'

    UPGRADE_ROOT = authorization.UPGRADE_ROOT

    TOOLS_IMAGE = authorization.packager.TOOLS_IMAGE

    FABRIC_NETWORK = 'trustagent-fabric-net'

    CONTAINER_NETWORK_ROOT = '/workspace/blockchain/network'

    READ_ONLY_MODES = {'check': ('upgrade-chaincode.sh', 'check'), 'readiness': ('upgrade-chaincode.sh', 'readiness'), 'commit-check': ('upgrade-chaincode.sh', 'commit-check'), 'inspect': ('upgrade-chaincode.sh', 'inspect')}

    WRITE_MODES = {'install', 'approve', 'commit'}

    REQUIRED_SCRIPTS = ('common.sh', 'deploy-chaincode.sh', 'upgrade-chaincode.sh')

    class UpgradeExecutionError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Runner.UpgradeExecutionError(message)

    @staticmethod
    def validate_mode(mode):
        Runner.require(mode in Runner.READ_ONLY_MODES or mode in Runner.WRITE_MODES, 'Unsupported upgrade mode.')
        return Runner.READ_ONLY_MODES.get(mode, ('upgrade-chaincode.sh', mode))

    @staticmethod
    def validate_arguments(mode, source_commit):
        Runner.validate_mode(mode)
        if mode == 'inspect':
            Runner.require(source_commit is None, 'Inspect mode does not accept a source commit.')
        else:
            Runner.authorization.validate_source_commit(source_commit)

    @staticmethod
    def readonly_mount(source, target):
        source = Runner.Path(source)
        Runner.require(source.exists(), f'Required mount source missing: {source.name}')
        Runner.authorization.builder.assert_regular_path(source)
        source = source.resolve()
        Runner.require(',' not in str(source) and '\n' not in str(source) and ('\r' not in str(source)), 'Unsupported mount source path.')
        Runner.require(target.startswith('/workspace/') and '..' not in target.split('/') and (',' not in target), 'Invalid container mount destination.')
        return ['--mount', f'type=bind,source={source},target={target},readonly']

    @staticmethod
    def collect_mounts(source_commit=None):
        mounts = []
        for filename in Runner.REQUIRED_SCRIPTS:
            mounts.extend(Runner.readonly_mount(Runner.SCRIPT_DIR / filename, f'{Runner.CONTAINER_NETWORK_ROOT}/scripts/{filename}'))
        mounts.extend(Runner.readonly_mount(Runner.NETWORK_ROOT / 'config' / 'network.env.example', f'{Runner.CONTAINER_NETWORK_ROOT}/.env'))
        mounts.extend(Runner.readonly_mount(Runner.NETWORK_ROOT / 'config' / 'identities.json', f'{Runner.CONTAINER_NETWORK_ROOT}/config/identities.json'))
        for org_number in range(1, 5):
            domain = f'org{org_number}.trustagent'
            relative_admin = f'peerOrganizations/{domain}/users/Admin@{domain}/msp'
            relative_tls = f'peerOrganizations/{domain}/peers/peer0.{domain}/tls/ca.crt'
            for relative in (relative_admin, relative_tls):
                mounts.extend(Runner.readonly_mount(Runner.ORGANIZATIONS_ROOT / relative, f'{Runner.CONTAINER_NETWORK_ROOT}/organizations/{relative}'))
        orderer_tls = 'ordererOrganizations/trustagent/orderers/orderer.trustagent/tls/ca.crt'
        mounts.extend(Runner.readonly_mount(Runner.ORGANIZATIONS_ROOT / orderer_tls, f'{Runner.CONTAINER_NETWORK_ROOT}/organizations/{orderer_tls}'))
        if source_commit is not None:
            Runner.authorization.validate_source_commit(source_commit)
            package_directory = Runner.UPGRADE_ROOT / source_commit / 'fabric-package'
            for filename in (Runner.authorization.PACKAGE_FILENAME, 'fabric-package-manifest.json'):
                mounts.extend(Runner.readonly_mount(package_directory / filename, f'/workspace/runtime/chaincode-upgrade/{source_commit}/fabric-package/{filename}'))
        return mounts

    @staticmethod
    def build_docker_command(mode, source_commit=None, package_id=None):
        Runner.validate_arguments(mode, source_commit)
        script_name, script_mode = Runner.validate_mode(mode)
        docker = Runner.shutil.which('docker')
        Runner.require(docker is not None, 'Docker executable not found.')
        command = [docker, 'run', '--rm', '--pull=never', '--network', Runner.FABRIC_NETWORK, '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--tmpfs', '/tmp:rw,nosuid,nodev,size=256m', '--workdir', Runner.CONTAINER_NETWORK_ROOT, '--env', 'FABRIC_VERSION=2.5.16', '--env', 'FABRIC_CA_VERSION=1.5.15', '--env', 'FABRIC_CHANNEL=trustagent-channel', '--env', 'FABRIC_CHAINCODE=trustagent', '--env', f'FABRIC_NETWORK_NAME={Runner.FABRIC_NETWORK}', '--env', 'PEER_INTERNAL_PORT=7051']
        if BUYER_UPGRADE:
            command.extend(['--env', 'UPGRADE_PROFILE=buyer-v1'])
        command.extend(Runner.collect_mounts(source_commit))
        command.extend(['--entrypoint', 'bash', Runner.TOOLS_IMAGE, f'scripts/{script_name}', script_mode])
        if mode != 'inspect':
            Runner.require(isinstance(package_id, str) and package_id.startswith(Runner.authorization.PACKAGE_LABEL + ':') and (len(package_id.split(':')[-1]) == 64) and all((char in '0123456789abcdef' for char in package_id.split(':')[-1])), 'Invalid authorized Package ID.')
            command.extend([source_commit, package_id])
        else:
            Runner.require(package_id is None, 'Inspect mode does not accept a Package ID.')
        return command

    @staticmethod
    def refresh_main():
        if Source.SOURCE_REF == 'HEAD':
            return
        result = Runner.subprocess.run(['git', 'fetch', 'origin', '--prune'], cwd=Runner.PROJECT_ROOT, timeout=120)
        Runner.require(result.returncode == 0, 'Unable to refresh origin/main.')

    @staticmethod
    def execute_upgrade(mode, source_commit=None, execute=False):
        Runner.validate_arguments(mode, source_commit)
        history = Runner.execution_guard.inspect_operation_history()
        if history['write_blocked']:
            print('[WARNING] Unresolved upgrade operations exist.', flush=True)
            print('[WARNING] Read-only inspection remains available.', flush=True)
        package_id = None
        if mode != 'inspect':
            Runner.refresh_main()
            approved = Runner.authorization.authorize_upgrade(source_commit)
            Runner.require(approved['source_commit'] == source_commit, 'Authorized source commit mismatch.')
            package_id = approved['package_id']
            print('[PASS] Committed source authorized', flush=True)
            print(f'Package ID: {package_id}', flush=True)
        command = Runner.build_docker_command(mode, source_commit, package_id)
        print(f'[PASS] Upgrade execution mode: {mode}', flush=True)
        print('[PASS] Restricted container mounts prepared', flush=True)
        if not execute:
            print('DRY RUN: No container started.')
            return 0
        if mode in Runner.WRITE_MODES:
            # preflight takes the same lock, so run it before the guarded action;
            # the shell rechecks the current definition immediately before writing.
            Preflight.run_preflight(source_commit, save=True)
            result = Runner.execution_guard.execute_guarded_write(mode, source_commit,
                Runner.authorization.authorize_upgrade,
                lambda approved, operation_id: Runner.subprocess.run(
                    Runner.build_docker_command(mode, source_commit, approved['package_id']),
                    cwd=Runner.PROJECT_ROOT, timeout=600).returncode)
            return result['exit_code'] if result['exit_code'] is not None else 2
        result = Runner.subprocess.run(command, cwd=Runner.PROJECT_ROOT, timeout=300)
        return result.returncode

    @staticmethod
    def main():
        parser = Runner.argparse.ArgumentParser()
        parser.add_argument('mode', choices=sorted(set(Runner.READ_ONLY_MODES) | Runner.WRITE_MODES))
        parser.add_argument('--source-commit')
        parser.add_argument('--execute', action='store_true')
        args = parser.parse_args()
        try:
            status = Runner.execute_upgrade(args.mode, args.source_commit, args.execute)
        except Runner.UpgradeExecutionError as error:
            print(f'UPGRADE EXECUTION BLOCKED: {error}')
            raise SystemExit(2) from None
        except Runner.subprocess.TimeoutExpired:
            print('UPGRADE QUERY TIMED OUT')
            raise SystemExit(3) from None
        except Exception as error:
            print('UPGRADE EXECUTION FAILED:', type(error).__name__)
            raise SystemExit(1) from None
        raise SystemExit(status)


class Baseline:
    'Capture and persist a verified pre-upgrade ledger baseline.'

    argparse = argparse

    base64 = base64

    hashlib = hashlib

    importlib = importlib

    json = json

    os = os

    subprocess = subprocess

    uuid = uuid

    datetime = datetime

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    runner = Runner

    BASELINE_ROOT = runner.UPGRADE_ROOT / 'ledger-baseline'

    EXPECTED_MSPS = {'Org1MSP', 'Org2MSP', 'Org3MSP', 'Org4MSP'}

    class BaselineError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Baseline.BaselineError(message)

    @staticmethod
    def validate_block_hash(value):
        Baseline.require(isinstance(value, str), 'Invalid block hash type.')
        try:
            decoded = Baseline.base64.b64decode(value, validate=True)
        except ValueError as error:
            raise Baseline.BaselineError('Invalid block hash encoding.') from error
        Baseline.require(len(decoded) == 32, 'Block hash must contain 32 bytes.')

    @staticmethod
    def validate_ledger(ledger):
        Baseline.require(isinstance(ledger, dict) and set(ledger) == {'height', 'current_block_hash', 'previous_block_hash'}, 'Invalid ledger structure.')
        Baseline.require(type(ledger['height']) is int and ledger['height'] >= 2, 'Invalid ledger height.')
        Baseline.validate_block_hash(ledger['current_block_hash'])
        Baseline.validate_block_hash(ledger['previous_block_hash'])

    @staticmethod
    def validate_baseline(data):
        Baseline.require(isinstance(data, dict) and set(data) == {'schema_version', 'channel', 'chaincode', 'captured_at', 'ledger', 'definition', 'peers'}, 'Invalid baseline structure.')
        Baseline.require(type(data['schema_version']) is int and data['schema_version'] == 1, 'Unsupported baseline schema.')
        Baseline.require(data['channel'] == 'trustagent-channel', 'Unexpected channel.')
        Baseline.require(data['chaincode'] == 'trustagent', 'Unexpected chaincode.')
        timestamp = Baseline.datetime.fromisoformat(data['captured_at'].replace('Z', '+00:00'))
        Baseline.require(timestamp.tzinfo is not None, 'Baseline timestamp requires timezone.')
        Baseline.validate_ledger(data['ledger'])
        definition = data['definition']
        Baseline.require(isinstance(definition, dict) and set(definition) == {'version', 'sequence', 'init_required', 'endorsement_plugin', 'validation_plugin', 'validation_parameter', 'collections'}, 'Invalid definition structure.')
        Baseline.require(definition['version'] == BASE_VERSION and definition['sequence'] == BASE_SEQUENCE and (definition['init_required'] is False) and (definition['endorsement_plugin'] == 'escc') and (definition['validation_plugin'] == 'vscc') and (definition['collections'] == []), 'Unexpected baseline definition.')
        parameter = definition['validation_parameter']
        Baseline.require(isinstance(parameter, str) and bool(parameter), 'Missing validation parameter.')
        Baseline.require(bool(Baseline.base64.b64decode(parameter, validate=True)), 'Invalid validation parameter.')
        peers = data['peers']
        Baseline.require(isinstance(peers, list) and len(peers) == 4, 'Exactly four peer observations required.')
        observed_msps = set()
        for peer in peers:
            Baseline.require(isinstance(peer, dict) and set(peer) == {'msp_id', 'ledger'}, 'Invalid peer observation.')
            Baseline.require(peer['msp_id'] in Baseline.EXPECTED_MSPS and peer['msp_id'] not in observed_msps, 'Unexpected or duplicate MSP.')
            observed_msps.add(peer['msp_id'])
            Baseline.validate_ledger(peer['ledger'])
            Baseline.require(peer['ledger'] == data['ledger'], 'Peer ledger mismatch.')
        Baseline.require(observed_msps == Baseline.EXPECTED_MSPS, 'Incomplete organization observations.')
        return data

    @staticmethod
    def collect_baseline():
        command = Baseline.runner.build_docker_command('inspect')
        Baseline.require(command[-2:] == ['scripts/upgrade-chaincode.sh', 'inspect'], 'Unexpected inspection command.')
        command[-2:] = ['scripts/upgrade-chaincode.sh', 'baseline']
        result = Baseline.subprocess.run(command, cwd=Baseline.runner.PROJECT_ROOT, stdout=Baseline.subprocess.PIPE, timeout=120)
        Baseline.require(result.returncode == 0, 'Fabric baseline query failed.')
        data = Baseline.json.loads(result.stdout.decode('utf-8'), object_pairs_hook=Baseline.runner.execution_guard.state.reject_duplicate_keys)
        return Baseline.validate_baseline(data)

    @staticmethod
    def save_baseline(data, root=BASELINE_ROOT):
        Baseline.validate_baseline(data)
        root = Baseline.Path(root)
        Baseline.runner.authorization.builder.assert_ignored(root)
        root = Baseline.runner.execution_guard.state.initialize_state_root(root)
        content = (Baseline.json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
        digest = Baseline.hashlib.sha256(content).hexdigest()
        filename = f"baseline-h{data['ledger']['height']}-{digest}.json"
        destination = root / filename
        Baseline.runner.execution_guard.state.assert_safe_path(destination)
        if destination.exists():
            Baseline.require(destination.read_bytes() == content, 'Existing baseline content mismatch.')
            return (destination, digest)
        temporary = root / f'.baseline-{Baseline.uuid.uuid4().hex}.tmp'
        try:
            with temporary.open('xb') as handle:
                handle.write(content)
                handle.flush()
                Baseline.os.fsync(handle.fileno())
            Baseline.os.link(temporary, destination)
        finally:
            if temporary.exists():
                temporary.unlink()
        return (destination, digest)

    @staticmethod
    def main():
        parser = Baseline.argparse.ArgumentParser()
        parser.add_argument('--save', action='store_true')
        args = parser.parse_args()
        try:
            with Baseline.runner.execution_guard.state.exclusive_upgrade_lock() as root:
                Baseline.runner.execution_guard.state.assert_no_unresolved_operations(root)
                data = Baseline.collect_baseline()
                ledger = data['ledger']
                print('===== LEDGER BASELINE =====')
                print(f"Channel: {data['channel']}")
                print(f"Chaincode: {data['chaincode']}")
                print(f"Ledger height: {ledger['height']}")
                print(f"Anchor block: {ledger['height'] - 1}")
                print('Current block hash: ' + ledger['current_block_hash'])
                print('Previous block hash: ' + ledger['previous_block_hash'])
                print('Peer observations: 4/4')
                print('Peer ledger consistency: PASS')
                if args.save:
                    destination, digest = Baseline.save_baseline(data)
                    print(f'Baseline file: {destination}')
                    print(f'Baseline SHA256: {digest}')
                    print('LEDGER BASELINE SAVED')
                else:
                    print('READ-ONLY CHECK: Baseline not saved.')
        except Exception as error:
            print('BASELINE CAPTURE FAILED:', type(error).__name__, str(error))
            raise SystemExit(1) from None


class Preflight:
    'Unified safety preflight for the first Fabric chaincode upgrade.'

    argparse = argparse

    importlib = importlib

    subprocess = subprocess

    Path = Path

    SCRIPT_DIR = Path(__file__).resolve().parent

    baseline = Baseline

    runner = baseline.runner

    guard = runner.execution_guard

    state = guard.state

    class SafetyPreflightError(RuntimeError):
        pass

    @staticmethod
    def require(condition, message):
        if not condition:
            raise Preflight.SafetyPreflightError(message)

    @staticmethod
    def verify_actual_policy():
        original_scripts = Preflight.runner.REQUIRED_SCRIPTS
        try:
            Preflight.runner.REQUIRED_SCRIPTS += ('verify-chaincode.sh',)
            command = Preflight.runner.build_docker_command('inspect')
        finally:
            Preflight.runner.REQUIRED_SCRIPTS = original_scripts
        Preflight.require(command[-2:] == ['scripts/upgrade-chaincode.sh', 'inspect'], 'Unexpected policy inspection command.')
        command[-2:] = ['scripts/upgrade-chaincode.sh', 'policy']
        result = Preflight.subprocess.run(command, cwd=Preflight.runner.PROJECT_ROOT, stdout=Preflight.subprocess.PIPE, timeout=120)
        Preflight.require(result.returncode == 0, 'Actual endorsement policy verification failed.')
        output = result.stdout.decode('utf-8')
        Preflight.require('UPGRADE POLICY VERIFICATION PASSED' in output.splitlines(), 'Policy verification completion marker missing.')
        return True

    @staticmethod
    def verify_stable_baseline(before, after):
        Preflight.baseline.validate_baseline(before)
        Preflight.baseline.validate_baseline(after)
        for field in ('channel', 'chaincode', 'ledger', 'definition', 'peers'):
            Preflight.require(before[field] == after[field], f'Network state changed during preflight: {field}')
        return True

    @staticmethod
    def preflight_under_lock(locked_root, source_commit=None, *, save=False):
        Preflight.state.assert_no_unresolved_operations(locked_root)
        records = Preflight.state.list_records(locked_root)
        Preflight.require(not any((record['mode'] == 'commit' and record['status'] in Preflight.state.TERMINAL_STATES for record in records)), 'First upgrade commit already recorded.')
        approved = None
        if source_commit is not None:
            Preflight.runner.refresh_main()
            approved = Preflight.runner.authorization.authorize_upgrade(source_commit)
            Preflight.require(approved['source_commit'] == source_commit, 'Authorized source commit mismatch.')
            Preflight.require(all((record['package_id'] == approved['package_id'] for record in records)), 'Operation history contains another package.')
        before = Preflight.baseline.collect_baseline()
        Preflight.require(Preflight.verify_actual_policy() is True, 'Actual endorsement policy not verified.')
        after = Preflight.baseline.collect_baseline()
        Preflight.verify_stable_baseline(before, after)
        if approved is not None:
            current_main = Preflight.runner.authorization.verify_current_main_tree(source_commit, approved['chaincode_tree'])
            Preflight.require(current_main == approved['main_commit'], 'Main reference changed during preflight.')
        result = {'network_verified': True, 'policy_verified': True, 'ledger_stable': True, 'ledger_height': after['ledger']['height'], 'anchor_block': after['ledger']['height'] - 1, 'anchor_hash': after['ledger']['current_block_hash'], 'source_authorized': approved is not None, 'authorization': approved, 'baseline_file': None, 'baseline_sha256': None, 'deployment_authorized': False}
        if save:
            destination, digest = Preflight.baseline.save_baseline(after)
            result['baseline_file'] = str(destination)
            result['baseline_sha256'] = digest
        return result

    @staticmethod
    def run_preflight(source_commit=None, *, save=False, root=None):
        if root is None:
            root = Preflight.state.STATE_ROOT
        if source_commit is not None:
            Preflight.runner.authorization.validate_source_commit(source_commit)
        with Preflight.state.exclusive_upgrade_lock(root) as locked_root:
            return Preflight.preflight_under_lock(locked_root, source_commit, save=save)

    @staticmethod
    def main():
        parser = Preflight.argparse.ArgumentParser()
        parser.add_argument('--source-commit')
        parser.add_argument('--save', action='store_true')
        args = parser.parse_args()
        try:
            result = Preflight.run_preflight(args.source_commit, save=args.save)
        except Exception as error:
            print('SAFETY PREFLIGHT BLOCKED:', type(error).__name__, str(error))
            raise SystemExit(2) from None
        print('===== UPGRADE SAFETY PREFLIGHT =====')
        print('[PASS] Operation history clear')
        print('[PASS] Four-peer network state verified')
        print('[PASS] Actual endorsement policy verified')
        print('[PASS] Ledger stable during preflight')
        print(f"Ledger height: {result['ledger_height']}")
        print(f"Anchor block: {result['anchor_block']}")
        print(f"Anchor hash: {result['anchor_hash']}")
        if result['source_authorized']:
            print('[PASS] Committed source and package verified')
        else:
            print('Source authorization: NOT PERFORMED')
        if result['baseline_file'] is not None:
            print(f"Baseline file: {result['baseline_file']}")
            print(f"Baseline SHA256: {result['baseline_sha256']}")
        print('Deployment authorization: NOT REQUESTED (preflight only)')
        print('UPGRADE SAFETY PREFLIGHT PASSED')


def export_source(reference="origin/main", apply=False):

    """Export only committed chaincode from the explicitly selected reference."""

    Source.require(
        reference == Source.SOURCE_REF
        or re.fullmatch(r"[a-f0-9]{7,40}", reference),
        "Source must be origin/main or a commit hash."
    )

    main = Source.git_text(
        "rev-parse", "--verify", Source.SOURCE_REF + "^{commit}"
    )

    commit = Source.git_text(
        "rev-parse", "--verify", reference + "^{commit}"
    )

    baseline = Source.git_text(
        "rev-parse", "--verify",
        Source.BASELINE_COMMIT + "^{commit}"
    )

    Source.require_ancestor(baseline, commit)
    Source.require_ancestor(commit, main)

    tree = Source.git_text(
        "rev-parse", commit + ":" + Source.CHAINCODE_PATH
    )

    baseline_tree = Source.git_text(
        "rev-parse", baseline + ":" + Source.CHAINCODE_PATH
    )

    main_tree = Source.git_text(
        "rev-parse", main + ":" + Source.CHAINCODE_PATH
    )

    files = Source.read_committed_files(commit)

    Build.assert_ignored(Source.UPGRADE_ROOT / "probe")

    if tree == baseline_tree:
        print("[BLOCKED] Main chaincode is unchanged.")

        if apply:
            raise Source.SourceIntegrityError(
                "Unchanged baseline cannot be upgraded."
            )

        return None

    Source.require(
        tree == main_tree,
        "Source differs from current main."
    )

    if not apply:
        print(
            "[PASS] Committed main chaincode eligible; "
            "no files exported."
        )
        return commit

    root = Source.UPGRADE_ROOT

    OperationState.initialize_state_root(root)

    destination = root / commit

    Source.require(
        not destination.exists()
        and not destination.is_symlink(),
        "Upgrade source directory already exists."
    )

    temp = Path(
        tempfile.mkdtemp(
            prefix="source-staging-",
            dir=root
        )
    )

    try:
        Build.assert_ignored(temp / "probe")

        archive = temp / "chaincode-source.zip"

        result = subprocess.run(
            [
                "git", "-c", "core.autocrlf=false", "archive", "--format=zip",
                "--output=" + str(archive),
                commit,
                Source.CHAINCODE_PATH + "/"
            ],
            cwd=Source.PROJECT_ROOT,
            capture_output=True
        )

        Source.require(
            result.returncode == 0,
            "Committed source export failed."
        )

        Source.require(
            archive.stat().st_size
            <= Build.MAX_ARCHIVE_BYTES,
            "Archive too large."
        )

        Source.verify_archive_contents(archive, files)

        manifest = {
            "schema_version": 1,
            "source_ref": Source.SOURCE_REF,
            "main_commit_at_export": main,
            "source_commit": commit,
            "baseline_commit": baseline,
            "chaincode_tree": tree,
            "archive_sha256": Source.sha256_file(archive),
            "exported_at": datetime.now(
                timezone.utc
            ).isoformat()
        }

        (temp / "source-manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n",
            encoding="utf-8"
        )

        Source.require(
            not destination.exists(),
            "Source destination appeared unexpectedly."
        )

        publish_staged_directory(temp, destination)

    finally:

        if temp.exists():
            shutil.rmtree(temp)

    print("[PASS] Committed source exported:", commit)

    return commit


def cli():
    if BUYER_UPGRADE:
        sys.argv.remove('--buyer-review-upgrade')
        previous = Source.PROJECT_ROOT / 'runtime' / 'chaincode-upgrade' / 'operation-state'
        if Guard.inspect_operation_history(previous)['write_blocked']:
            raise SystemExit('Previous upgrade has unresolved operations; verify them before starting the buyer-review upgrade.')
        print('[PROFILE] Buyer review: 2.0 / sequence 2 -> 3.0 / sequence 3; separate operation history.')
    # Explicit local mode uses only committed HEAD Git objects, never a working tree.
    if '--local-committed' in sys.argv:
        sys.argv.remove('--local-committed')
        Source.SOURCE_REF = 'HEAD'
        print('[LOCAL] Source reference: committed HEAD; no push or PR performed.')

    commands = {
        "verify-source": Source.main,
        "build": Build.main,
        "stage": Artifacts.main,
        "package": Packaging.main,
        "authorize": Authorization.main,
        "history": History.main,
        "baseline": Baseline.main,
        "preflight": Preflight.main
    }

    if (
        len(sys.argv) < 2
        or sys.argv[1] in {"-h", "--help"}
    ):
        print(
            "Usage: upgrade_chaincode.py "
            "{prepare|export|verify-source|build|stage|"
            "package|authorize|history|baseline|preflight|"
            "inspect|check|readiness|commit-check} [options]"
        )

        print("Writes require --execute; --local-committed selects committed HEAD instead of origin/main.")
        print('--buyer-review-upgrade selects the explicit 2.0/2 -> 3.0/3 profile. Pass it to every command in that upgrade.')

        return

    if (
        sys.argv[1] in Runner.READ_ONLY_MODES
        or sys.argv[1] in Runner.WRITE_MODES
    ):
        Runner.main()
        return

    mode = sys.argv.pop(1)

    if mode in commands:
        commands[mode]()
        return

    if mode not in {"prepare", "export"}:
        raise SystemExit("Unknown command: " + mode)

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source-commit",
        default=Source.SOURCE_REF
    )

    parser.add_argument(
        "--apply",
        action="store_true"
    )

    args = parser.parse_args()

    try:

        Runner.refresh_main()

        commit = export_source(
            args.source_commit,
            args.apply
        )

        if (
            mode == "prepare"
            and args.apply
            and commit is not None
        ):
            Build.execute_build(commit, True)

            Packaging.execute_packaging(commit, True)

            Authorization.authorize_upgrade(commit)

    except Exception as error:

        print(
            "UPGRADE PREPARATION BLOCKED:",
            type(error).__name__,
            str(error)
        )

        raise SystemExit(2) from None


if __name__ == "__main__":
    cli()
