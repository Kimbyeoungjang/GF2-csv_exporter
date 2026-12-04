from gfl2_packet_csv.update_engine import _UPDATER_PS


def test_startup_observation_before_cleanup():
    script = _UPDATER_PS
    assert '-WorkingDirectory $AppDir -PassThru' in script
    assert script.index('WaitForExit(100)') < script.index("Set-InstallStatus '업데이트 완료'")
    assert '$startupWatch.ElapsedMilliseconds -lt 10000' in script
    assert script.index('ExitCode -ne 0') < script.index('Remove-Item -LiteralPath $WorkDir')


def test_nonzero_exit_raises_before_commit():
    assert 'if ($newProcess.HasExited -and $newProcess.ExitCode -ne 0)' in _UPDATER_PS
    assert 'throw "New process exited during startup:' in _UPDATER_PS


def test_monitor_failure_preserves_runtime_if_process_may_be_live():
    guard = _UPDATER_PS.split('$reason = $_.Exception.Message',1)[1].split('$rollbackErrors = @()',1)[0]
    assert '$canRestore = $false' in guard
    assert 'try { $canRestore = $newProcess.HasExited } catch { }' in guard
    assert 'if (-not $canRestore)' in guard
    assert 'backup retained for manual recovery' in guard
    assert 'exit 1' in guard and 'Remove-Item' not in guard
