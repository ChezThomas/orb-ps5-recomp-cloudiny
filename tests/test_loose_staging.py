"""Rule 12b Loose Files staging & Fast Update tests for Orbitals."""
from __future__ import annotations

from pathlib import Path

from builder import cli


def test_stage_loose_data_dir_full_and_eboot_only(tmp_path: Path, monkeypatch) -> None:
    out_root = tmp_path / "out"
    title_dir = out_root / "PPSA99201"
    title_dir.mkdir(parents=True)

    game_dir = tmp_path / "game_data"
    (game_dir / "exefs").mkdir(parents=True)
    (game_dir / "exefs" / "main").write_bytes(b"NSO0MAIN")
    (game_dir / "romfs.bin").write_bytes(b"ROMFSBIN")
    (game_dir / "ent_table.bin").write_bytes(b"ENTTABLE")

    sc_dir = out_root / "shader_cache"
    sc_dir.mkdir(parents=True)
    (sc_dir / "orbitals_shaders.pack").write_bytes(b"SHDRPACK")

    seed_file = tmp_path / "pipeline_seed.tsv"
    seed_file.write_text("seed\n", encoding="utf-8")
    monkeypatch.setattr(cli, "bundled_pipeline_seed", lambda: seed_file)

    # Full loose build (eboot_only=False)
    data_dir = cli._stage_loose_data_dir(
        title_dir,
        game_dir=game_dir,
        shader_cache_dir=sc_dir,
        eboot_only=False,
    )
    assert data_dir == out_root / "data_orbitals_ps5"
    assert (data_dir / "Orbitals_data" / "ent_table.bin").read_bytes() == b"ENTTABLE"
    assert (data_dir / "Orbitals_data" / "exefs" / "main").read_bytes() == b"NSO0MAIN"
    assert (data_dir / "Orbitals_data" / "romfs.bin").read_bytes() == b"ROMFSBIN"
    assert (data_dir / "Orbitals_nvn" / "pipeline_seed.tsv").read_text(encoding="utf-8") == "seed\n"
    assert (data_dir / "Orbitals_nvn" / "cache" / "orbitals_shaders.pack").read_bytes() == b"SHDRPACK"

    # Fast Update (eboot_only=True) in a fresh output root stages only ent_table.bin
    out_fast = tmp_path / "out_fast"
    title_fast = out_fast / "PPSA99201"
    title_fast.mkdir(parents=True)
    data_fast = cli._stage_loose_data_dir(
        title_fast,
        game_dir=game_dir,
        shader_cache_dir=sc_dir,
        eboot_only=True,
    )
    assert data_fast == out_fast / "data_orbitals_ps5"
    assert (data_fast / "Orbitals_data" / "ent_table.bin").read_bytes() == b"ENTTABLE"
    assert not (data_fast / "Orbitals_data" / "romfs.bin").exists()
    assert not (data_fast / "Orbitals_nvn" / "cache" / "orbitals_shaders.pack").exists()
