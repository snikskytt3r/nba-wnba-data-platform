import json
import pytest
from pathlib import Path
from datetime import date
from src.state_storage import load_incremental_state, persist_incremental_state

def test_load_missing_state(tmp_path):
    state_file = tmp_path / "nba_incremental_state.json"
    bootstrap_boundary = date(2026, 6, 13)

    resultado = load_incremental_state(state_file, bootstrap_boundary)

    assert resultado == bootstrap_boundary
    assert not state_file.exists()

def test_load_valid_state(tmp_path):
    state_file = tmp_path / "nba_incremental_state.json"
    state_file.write_text('{"last_completed_boundary": "2026-11-25"}', encoding="utf-8")

    resultado = load_incremental_state(state_file, date(2026, 6, 13))

    assert resultado == date(2026, 11, 25)

@pytest.mark.parametrize("contenido", [
    '{"last_completed_boundary": "2026-11-25"',
    '{"otra_clave": "2026-11-25"}',
    '{"last_completed_boundary": "no-es-una-fecha"}'
], ids=["json_corrupto", "campo_ausente", "fecha_invalida"])
def test_load_invalid_state_returns_none(tmp_path, contenido):
    state_file = tmp_path / "nba_incremental_state.json"
    state_file.write_text(contenido, encoding="utf-8")

    resultado = load_incremental_state(state_file, date(2026, 6, 13))

    assert resultado is None
    assert state_file.exists()

def test_persist_state_success(tmp_path):
    state_file = tmp_path / "nba_incremental_state.json"
    state_temp_file = tmp_path / "nba_incremental_state.tmp.json"
    state_file.write_text('{"last_completed_boundary": "2026-06-13"}', encoding="utf-8")

    resultado = persist_incremental_state(state_file, state_temp_file, date(2026, 11, 26))

    assert resultado is True
    assert json.loads(state_file.read_text(encoding="utf-8")) == {"last_completed_boundary": "2026-11-26"}
    assert not state_temp_file.exists()

def test_persist_state_oserror_keeps_previous_checkpoint(tmp_path, monkeypatch):
    state_file = tmp_path / "nba_incremental_state.json"
    state_temp_file = tmp_path / "nba_incremental_state.tmp.json"
    contenido_previo = '{\n    "last_completed_boundary": "2026-06-13"\n}'
    state_file.write_text(contenido_previo, encoding="utf-8")

    def replace_fallido(self, target):
        raise OSError("fallo simulado en Path.replace()")

    monkeypatch.setattr(Path, "replace", replace_fallido)

    resultado = persist_incremental_state(state_file, state_temp_file, date(2026, 11, 26))

    assert resultado is False
    assert state_file.read_text(encoding="utf-8") == contenido_previo