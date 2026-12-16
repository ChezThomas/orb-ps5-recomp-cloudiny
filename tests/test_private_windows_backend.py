"""Pure Python regression tests for the offline WSL protocol and progress/cancel controls."""
from pathlib import Path
import pytest
from builder.build_cancel import CancelRequest
from builder.progress_detail import make_nup_progress, detail_from_message
from builder.wsl_backend import decode_wsl

@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16', 'utf-16-le', 'utf-16-be'])
def test_wsl_diagnostic_encoding(encoding):
    value = 'The distribution failed to start. Error code: 6, failure step: 2'
    assert decode_wsl(value.encode(encoding)) == value

def test_nup_reports_real_bytes_and_final_update():
    msgs = []
    times = iter([0, 0, .1, 1.2, 1.3])
    cb = make_nup_progress(msgs.append, clock=lambda: next(times))
    cb(0, 100)
    cb(10, 100)
    cb(80, 100)
    cb(100, 100)
    assert [detail_from_message(s)[:2] for s in msgs] == [(0, 100), (80, 100), (100, 100)]

@pytest.mark.parametrize('message, expected', [
    ('[cc] 50/1041 (54s elapsed)', (50, 1041)),
    ('[shaders] 23,134/23,144 processed', (23134, 23144)),
    ('[detail] 123/0 Discovering functions', (0, 0)),
    ('Writing cylinder groups... 75%', (75, 100)),
    ('[2/7] Recompiling', (0, 0)),
])
def test_operation_counters(message, expected):
    assert detail_from_message(message)[:2] == expected

@pytest.mark.parametrize('mode', ['keep', 'discard'])
def test_cancellation_request_before_binding(tmp_path, mode):
    request = CancelRequest()
    assert request.request(mode)
    signal = tmp_path / 'cancel'
    request.bind(signal)
    assert signal.read_text() == mode
    assert not request.request('keep')
    assert not request.finish_build()
    request.unbind()

def test_cancellation_closed_after_build():
    request = CancelRequest()
    assert request.finish_build()
    assert not request.request('discard')

@pytest.mark.skipif(__import__('sys').platform != 'linux', reason='Linux process-group supervisor')
def test_discard_preserves_preexisting_package(tmp_path):
    from builder.wsl_supervisor import prepare_workspace, cleanup
    title = tmp_path / 'PPSA99201'
    shader = tmp_path / 'shader_cache'
    package = tmp_path / 'PPSA99201.ffpkg'
    package.write_bytes(b'old package')
    old = tmp_path / 'personal.txt'
    old.write_text('leave me alone')
    workspace = prepare_workspace(title, shader)
    (tmp_path / '_work').mkdir()
    (tmp_path / '_work' / 'partial').write_text('new')
    shader.mkdir()
    (shader / 'new').write_text('new')
    assert cleanup(workspace, shader, 'discard') == []
    assert not (tmp_path / '.orbitals-build-session.json').exists()
    assert package.read_bytes() == b'old package'
    assert old.read_text() == 'leave me alone'
    assert not (tmp_path / '_work').exists()
    assert not shader.exists()


def test_ensure_private_distro_auto_bootstraps_online_when_rootfs_missing(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import builder.wsl_backend as wb

    fake_base = tmp_path / 'noble.tar.gz'
    fake_base.write_bytes(b'ubuntu-base')
    calls = []

    monkeypatch.setattr(wb, 'PROJECT_ROOT', tmp_path / 'empty-project')
    monkeypatch.setattr(wb, '_storage', lambda: tmp_path / 'wsl-home')
    monkeypatch.setattr(wb, '_setup_lock', lambda _root: nullcontext())
    monkeypatch.setattr(wb, '_wsl', lambda *args, **kw: SimpleNamespace(returncode=0, stdout=b'', stderr=b''))
    monkeypatch.setattr(wb, '_download_ubuntu_wsl_image', lambda cache_dir, progress=None: fake_base)

    def fake_checked(*args, **kw):
        calls.append(args)
        if args and args[-1] == '/etc/orbitals-builder-image':
            return wb.MARKER
        return ''

    monkeypatch.setattr(wb, '_checked', fake_checked)
    provisioned = []
    monkeypatch.setattr(wb, '_provision_online_distro', lambda progress=None: provisioned.append(True))

    assert wb.ensure_private_distro() == wb.DISTRO
    assert provisioned == [True]
    assert any(c[:2] == ('--import', wb.DISTRO) for c in calls)


def test_ensure_private_distro_resumes_interrupted_bootstrap(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import builder.wsl_backend as wb

    monkeypatch.setattr(wb, '_storage', lambda: tmp_path / 'wsl-home')
    monkeypatch.setattr(wb, '_setup_lock', lambda _root: nullcontext())
    monkeypatch.setattr(wb, '_wsl', lambda *args, **kw: SimpleNamespace(returncode=0, stdout=f'{wb.DISTRO}\n'.encode(), stderr=b''))
    monkeypatch.setattr(wb, '_read_distro_file', lambda path: wb.BOOTSTRAP_MARKER if path.endswith('bootstrap') else None)
    provisioned = []
    monkeypatch.setattr(wb, '_provision_online_distro', lambda progress=None: provisioned.append(True))
    monkeypatch.setattr(wb, '_checked', lambda *args, **kw: wb.MARKER)

    assert wb.ensure_private_distro() == wb.DISTRO
    assert provisioned == [True]


def test_ensure_private_distro_refuses_foreign_distro(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import builder.wsl_backend as wb

    monkeypatch.setattr(wb, '_storage', lambda: tmp_path / 'wsl-home')
    monkeypatch.setattr(wb, '_setup_lock', lambda _root: nullcontext())
    monkeypatch.setattr(wb, '_wsl', lambda *args, **kw: SimpleNamespace(returncode=0, stdout=f'{wb.DISTRO}\n'.encode(), stderr=b''))
    monkeypatch.setattr(wb, '_read_distro_file', lambda _path: None)

    with pytest.raises(RuntimeError, match='does not match'):
        wb.ensure_private_distro()


def test_bundled_sdk_returns_cached_without_archive(tmp_path, monkeypatch):
    import builder.bundled_sdk as bsdk

    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path))
    monkeypatch.setattr(bsdk, 'PROJECT_ROOT', tmp_path / 'no-archive')
    cached = tmp_path / 'orbitals-builder' / bsdk.DIGEST
    cached.mkdir(parents=True)
    assert bsdk.installed_sdk() == cached


@pytest.mark.parametrize('gib,requested,expected', [
    (4, 8, 1),
    (8, 8, 3),
    (12, 8, 4),
    (16, 8, 6),
    (32, 8, 8),
    (8, 2, 2),
])
def test_cap_jobs_for_memory_limits_parallel_clang(tmp_path, gib, requested, expected):
    from scripts.gen_orbitals_code_ps5 import _cap_jobs_for_memory

    meminfo = tmp_path / 'meminfo'
    meminfo.write_text(f'MemTotal:       {gib * 1024 * 1024} kB\n', encoding='ascii')
    eff, reported_gib = _cap_jobs_for_memory(requested, meminfo)
    assert eff == expected
    assert reported_gib == pytest.approx(float(gib), abs=0.05)


def test_cap_jobs_for_memory_missing_file_keeps_requested(tmp_path):
    from scripts.gen_orbitals_code_ps5 import _cap_jobs_for_memory

    eff, reported_gib = _cap_jobs_for_memory(6, tmp_path / 'does-not-exist')
    assert eff == 6
    assert reported_gib is None


def test_wsl_entry_accepts_universal_hub_marker(tmp_path, monkeypatch):
    import builder.wsl_entry as we

    marker = tmp_path / 'ps5recomp-hub-v2'
    marker.write_text('ps5recomp-hub-v2\n', encoding='ascii')
    monkeypatch.setenv('PS5_UNIVERSAL_WSL_MARKER_PATH', str(marker))
    monkeypatch.setenv('PS5_UNIVERSAL_WSL_MARKER', 'ps5recomp-hub-v2')
    we._verify_wsl_image_marker()


def test_wsl_entry_rejects_missing_marker_cleanly(tmp_path, monkeypatch):
    import builder.wsl_entry as we

    monkeypatch.setenv('PS5_UNIVERSAL_WSL_MARKER_PATH', str(tmp_path / 'missing-marker'))
    monkeypatch.setenv('PS5_UNIVERSAL_WSL_MARKER', 'nonexistent')
    # Only verify the configured env path fails if neither system marker exists on host.
    if not Path('/etc/ps5recomp-hub-v2').is_file() and not Path('/etc/orbitals-builder-image').is_file():
        with pytest.raises(RuntimeError, match='Unexpected Linux environment'):
            we._verify_wsl_image_marker()


def test_wsl_supervisor_accepts_hub_action_kwarg(tmp_path):
    """Regression for #69: PS5RecompHub wsl_entry_bridge passes action= to supervise()."""
    import sys
    import builder.wsl_supervisor as ws

    out_root = tmp_path / 'out'
    title_dir = out_root / 'PPSA99201'
    shader_dir = out_root / 'shader_cache'
    cancel_file = tmp_path / 'cancel.txt'
    opts = {'title_dir': str(title_dir), 'shader_cache_dir': str(shader_dir)}
    rc = ws.supervise(
        opts,
        str(cancel_file),
        child_command=[sys.executable, '-c', 'import sys; sys.stdin.read(); sys.exit(0)'],
        convert=Path,
        action='build',
    )
    assert rc == 0
