"""Upgrade entry tests: no real Docker or lifecycle writes."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

@pytest.fixture
def upgrade():
    spec=importlib.util.spec_from_file_location('local_upgrade_test',Path('blockchain/network/scripts/upgrade_chaincode.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def test_local_mode_is_explicit_and_does_not_fetch(upgrade,monkeypatch,capsys):
    assert upgrade.Source.SOURCE_REF=='origin/main'
    monkeypatch.setattr(upgrade.sys,'argv',['upgrade_chaincode.py','--local-committed','--help'])
    upgrade.cli()
    assert upgrade.Source.SOURCE_REF=='HEAD'
    fetch=Mock(side_effect=AssertionError('unexpected fetch'))
    monkeypatch.setattr(upgrade.Runner.subprocess,'run',fetch)
    upgrade.Runner.refresh_main()
    fetch.assert_not_called()

@pytest.mark.parametrize('mode',['install','approve','commit'])
def test_write_dry_run_and_guard(upgrade,monkeypatch,mode):
    runner=upgrade.Runner
    commit='a'*40
    approved={'source_commit':commit,'package_id':'test-package'}
    monkeypatch.setattr(runner,'refresh_main',lambda:None)
    monkeypatch.setattr(runner.authorization,'authorize_upgrade',lambda c:approved)
    monkeypatch.setattr(runner,'build_docker_command',lambda *args:['docker','test-only'])
    monkeypatch.setattr(runner.execution_guard,'inspect_operation_history',lambda:{'write_blocked':False})
    preflight=Mock()
    guard=Mock(return_value={'exit_code':0})
    monkeypatch.setattr(upgrade.Preflight,'run_preflight',preflight)
    monkeypatch.setattr(runner.execution_guard,'execute_guarded_write',guard)
    assert runner.execute_upgrade(mode,commit,False)==0
    guard.assert_not_called()
    preflight.assert_not_called()
    assert runner.execute_upgrade(mode,commit,True)==0
    preflight.assert_called_once_with(commit,save=True)
    assert guard.call_args.args[:2]==(mode,commit)

def test_unrecognized_mode_rejected(upgrade):
    with pytest.raises(upgrade.Runner.UpgradeExecutionError):
        upgrade.Runner.validate_mode('reset-ledger')


def test_buyer_upgrade_has_separate_package_history_and_explicit_profile(monkeypatch):
    monkeypatch.setattr('sys.argv', ['upgrade_chaincode.py', 'inspect', '--buyer-review-upgrade'])
    spec=importlib.util.spec_from_file_location('buyer_upgrade_test',Path('blockchain/network/scripts/upgrade_chaincode.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.Packaging.PACKAGE_LABEL == 'trustagent_3.0'
    assert module.Packaging.PACKAGE_FILENAME == 'trustagent_3.0.tar.gz'
    assert module.Source.UPGRADE_ROOT.name == 'chaincode-upgrade-buyer'
    assert module.OperationState.STATE_ROOT.parent == module.Source.UPGRADE_ROOT
    assert (module.BASE_VERSION,module.BASE_SEQUENCE) == ('2.0','2')
    monkeypatch.setattr(module.Runner.shutil, 'which', lambda name:'docker')
    monkeypatch.setattr(module.Runner, 'collect_mounts', lambda commit:[])
    command=module.Runner.build_docker_command('inspect')
    assert 'UPGRADE_PROFILE=buyer-v1' in command
    monkeypatch.setattr(module.Guard, 'inspect_operation_history', lambda root:{'write_blocked':True})
    with pytest.raises(SystemExit,match='unresolved'):
        module.cli()
