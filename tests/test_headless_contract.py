"""Tests for v0.2.9 headless PORT_CONTRACT compliance, loose data staging, and wsl_entry."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import builder
from builder import cli, wsl_entry
from scripts import make_appimage


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_port_config_matches_headless_contract():
    cfg_path = PROJECT_ROOT / "port_config.json"
    assert cfg_path.is_file()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["version"] == builder.__version__ == "0.2.9"
    assert cfg["slug"] == "orbitals"
    assert cfg["title_id"] == "PPSA99201"
    assert cfg["data_slug"] == "orbitals-ps5"
    assert cfg["family"] == "B"
    assert cfg["has_gui"] is False
    assert cfg["headless"] is True
    assert cfg["supports_framegen"] is True
    assert cfg["supports_fps_hud"] is False
    assert cfg["supports_hud_position"] is False


def test_stage_appdir_excludes_gui_and_bundles_port_config(tmp_path):
    appdir = tmp_path / "AppDir"
    make_appimage.stage_appdir(appdir=appdir)
    share = appdir / "usr" / "share" / "orbitals-ps5-recomp"
    assert (share / "port_config.json").is_file()
    assert not (share / "builder" / "gui.py").exists()
    apprun = (appdir / "AppRun").read_text(encoding="utf-8")
    assert "exec python3 -m builder.cli --help" in apprun
    assert "exec python3 -m builder.gui" not in apprun


def test_stage_loose_data_dir_handles_full_and_eboot_only(tmp_path):
    out_root = tmp_path / "out"
    title_dir = out_root / "PPSA99201"
    title_dir.mkdir(parents=True)
    game_dir = tmp_path / "game"
    (game_dir / "exefs").mkdir(parents=True)
    (game_dir / "exefs" / "main.npdm").write_bytes(b"NPDM")
    (game_dir / "romfs").mkdir(parents=True)
    (game_dir / "romfs" / "pak0.pak").write_bytes(b"PAK")
    (game_dir / "ent_table.bin").write_bytes(b"ENT")
    sc_dir = tmp_path / "shaders"
    sc_dir.mkdir()
    (sc_dir / "orbitals_shaders.pack").write_bytes(b"PACK")

    data_dir = cli._stage_loose_data_dir(
        title_dir, game_dir=game_dir, shader_cache_dir=sc_dir, eboot_only=False
    )
    assert data_dir == out_root / "data_orbitals_ps5"
    assert (data_dir / "Orbitals_data" / "exefs" / "main.npdm").is_file()
    assert (data_dir / "Orbitals_data" / "romfs" / "pak0.pak").is_file()
    assert (data_dir / "Orbitals_data" / "ent_table.bin").is_file()
    assert (data_dir / "Orbitals_nvn" / "cache" / "orbitals_shaders.pack").is_file()
    assert (data_dir / "Orbitals_nvn" / "pipeline_seed.tsv").is_file()

    # eboot_only skips heavy assets and only updates ent_table.bin
    eboot_out = tmp_path / "fast" / "PPSA99201"
    eboot_out.mkdir(parents=True)
    fast_data = cli._stage_loose_data_dir(
        eboot_out, game_dir=game_dir, shader_cache_dir=sc_dir, eboot_only=True
    )
    assert (fast_data / "Orbitals_data" / "ent_table.bin").is_file()
    assert not (fast_data / "Orbitals_data" / "romfs").exists()


def test_run_full_build_eboot_only_skips_shaders_and_ffpkg(tmp_path, monkeypatch):
    out_root = tmp_path / "out"
    title_dir = out_root / "PPSA99201"
    sdk_dir = tmp_path / "sdk"
    sdk_dir.mkdir()
    game_dir = tmp_path / "game"
    (game_dir / "exefs").mkdir(parents=True)
    (game_dir / "romfs").mkdir(parents=True)

    monkeypatch.setattr(cli, "_is_valid_sdk", lambda _p: True)
    monkeypatch.setattr(cli, "_linux_sdk_on_other_host", lambda _p: False)
    monkeypatch.setattr(cli, "_is_valid_upstream", lambda _p: True)
    monkeypatch.setattr(cli, "resolve_game_source", lambda src, **_kw: game_dir)

    cmds: list[list[str]] = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: cmds.append(list(cmd)) or SimpleNamespace(returncode=0),
    )

    ffpkg_called = False

    def fake_build_ffpkg(*_args, **_kwargs):
        nonlocal ffpkg_called
        ffpkg_called = True

    monkeypatch.setattr(cli, "build_ffpkg", fake_build_ffpkg)

    cli.run_full_build(
        sdk_dir=sdk_dir,
        game_input=game_dir,
        title_dir=title_dir,
        build_shaders=True,
        pack_ffpkg=True,
        eboot_only=True,
    )
    assert not any("nxs_kraken.py" in " ".join(c) for c in cmds)
    assert ffpkg_called is False


def test_wsl_entry_ignores_unknown_hub_keys_and_sets_ext4_work(tmp_path, monkeypatch):
    monkeypatch.setattr(wsl_entry.platform, "release", lambda: "5.15.167.4-microsoft-standard-WSL2")
    monkeypatch.setattr(wsl_entry.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(wsl_entry, "_verify_wsl_image_marker", lambda: None)
    monkeypatch.setattr(wsl_entry, "convert", lambda d, p: p)
    monkeypatch.setattr(wsl_entry.shutil, "which", lambda _name: f"/usr/bin/{_name}")
    monkeypatch.setattr(
        wsl_entry.subprocess,
        "check_output",
        lambda cmd, **_kw: "Microsoft.NETCore.App 10.0.0 [/usr/lib/dotnet]\n" if "dotnet" in cmd[0] else "",
    )
    monkeypatch.setattr(wsl_entry.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(returncode=0))
    monkeypatch.setattr(wsl_entry, "verify_ps5_sdk", lambda _sdk: None)

    import scripts.build_nvn_ps5 as build_nvn_mod

    monkeypatch.setattr(build_nvn_mod, "verify_vulkan_headers", lambda _u, _s: tmp_path / "vk")

    captured: dict[str, object] = {}

    def fake_build(**kwargs):
        captured.update(kwargs)
        return tmp_path / "resolved_game"

    monkeypatch.setattr(cli, "run_full_build", fake_build)
    monkeypatch.setenv("ORBITALS_DESKTOP_OUTPUT", "")
    monkeypatch.setenv("ORBITALS_WORK_ROOT", "")
    os.environ.pop("ORBITALS_DESKTOP_OUTPUT", None)
    os.environ.pop("ORBITALS_WORK_ROOT", None)

    # Simulate /mnt/c style title_dir conversion while keeping writable path via convert mock
    mnt_title = "/mnt/c/Users/Test/Orbitals/PPSA99201"
    monkeypatch.setattr(wsl_entry, "convert", lambda d, p: mnt_title if d == "-u" and p == "C:\\win\\PPSA99201" else p)

    wsl_entry.dispatch(
        "ffpkg",
        {
            "sdk_dir": str(tmp_path / "sdk"),
            "game_input": str(tmp_path / "game"),
            "title_dir": "C:\\win\\PPSA99201",
            "res": "2560x1440",
            "frame_gen": "on",
            "fps_hud": "compact",
            "fps_hud_pos": "top_left",
            "clean_work": False,
            "user_id": 123,
            "eboot_only": True,
            "storage_root": "/mnt/ext1",
        },
    )
    assert captured["pack_ffpkg"] is True
    assert captured["eboot_only"] is True
    assert captured["resolution"] == "1440"
    assert captured["framegen"] is True
    assert captured["storage_root"] == "/mnt/ext1"
    assert "fps_hud" not in captured
    assert os.environ.get("ORBITALS_WORK_ROOT", "").endswith("orbitals-ps5-work")
