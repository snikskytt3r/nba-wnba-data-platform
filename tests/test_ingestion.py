import sys
import importlib.util
import pytest
from datetime import date
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock
import subprocess
from src import extraction_scope, state_storage

ROOT_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def ingestion(monkeypatch):
    fake_balldontlie = ModuleType("balldontlie")
    fake_balldontlie.Balldontlie = Mock()
    fake_balldontlie.Balldontlie.return_value.extract_games_balldontlie.return_value = (True, 2, 15)

    monkeypatch.setitem(sys.modules, "balldontlie", fake_balldontlie)
    monkeypatch.setitem(sys.modules, "extraction_scope", extraction_scope)
    monkeypatch.setitem(sys.modules, "state_storage", state_storage)

    ingestion_path = ROOT_DIR / "src" / "ingestion.py"
    spec = importlib.util.spec_from_file_location("ingestion_test", ingestion_path)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)

    monkeypatch.setattr(modulo, "load_incremental_state", Mock(return_value=date(2026, 11, 20)))
    monkeypatch.setattr(modulo, "determinar_scope_incremental", Mock(return_value=(date(2026, 11, 21), date(2026, 11, 25), date(2026, 11, 25))))
    monkeypatch.setattr(modulo, "generar_intervalos_mensuales", Mock(return_value=[[date(2026, 11, 21), date(2026, 11, 25)]]))
    monkeypatch.setattr(modulo, "persist_incremental_state", Mock(return_value=True))

    yield modulo


def test_success_returns_zero(ingestion, capsys):
    resultado = ingestion.main()

    assert resultado == 0
    ingestion.Balldontlie.return_value.extract_games_balldontlie.assert_called_once_with(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=ROOT_DIR,
        max_retries=5
    )
    ingestion.persist_incremental_state.assert_called_once_with(
        state_file=ROOT_DIR / "state" / "nba_incremental_state.json",
        state_temp_file=ROOT_DIR / "state" / "nba_incremental_state.tmp",
        candidate_boundary=date(2026, 11, 25)
    )
    salida = capsys.readouterr().out
    assert "Window status: SUCCESS" in salida
    assert "Boundary after execution: 2026-11-25" in salida


def test_success_with_zero_games_returns_zero(ingestion, capsys):
    ingestion.Balldontlie.return_value.extract_games_balldontlie.return_value = (True, 1, 0)

    resultado = ingestion.main()

    assert resultado == 0
    ingestion.Balldontlie.return_value.extract_games_balldontlie.assert_called_once()
    ingestion.persist_incremental_state.assert_called_once_with(
        state_file=ROOT_DIR / "state" / "nba_incremental_state.json",
        state_temp_file=ROOT_DIR / "state" / "nba_incremental_state.tmp",
        candidate_boundary=date(2026, 11, 25)
    )
    salida = capsys.readouterr().out
    assert "Games collected: 0" in salida
    assert "Window status: SUCCESS" in salida
    assert "Boundary after execution: 2026-11-25" in salida


def test_no_op_returns_zero(ingestion, capsys):
    ingestion.determinar_scope_incremental.return_value = (date(2026, 11, 26), date(2026, 11, 25), None)

    resultado = ingestion.main()

    assert resultado == 0
    ingestion.generar_intervalos_mensuales.assert_not_called()
    ingestion.Balldontlie.return_value.extract_games_balldontlie.assert_not_called()
    ingestion.persist_incremental_state.assert_not_called()
    salida = capsys.readouterr().out
    assert "Window status: NO-OP" in salida
    assert "Boundary after execution: 2026-11-20" in salida


def test_extraction_failure_stops_window_returns_one(ingestion, capsys):
    ingestion.generar_intervalos_mensuales.return_value = [
        [date(2026, 11, 21), date(2026, 11, 25)],
        [date(2026, 12, 1), date(2026, 12, 31)],
        [date(2027, 1, 1), date(2027, 1, 31)]
    ]
    cliente = ingestion.Balldontlie.return_value
    cliente.extract_games_balldontlie.side_effect = [(True, 2, 15), (False, 1, 0), (True, 3, 20)]

    resultado = ingestion.main()

    assert resultado == 1
    assert cliente.extract_games_balldontlie.call_count == 2
    assert cliente.extract_games_balldontlie.call_args_list[1].kwargs["intervalo"] == [date(2026, 12, 1), date(2026, 12, 31)]
    ingestion.persist_incremental_state.assert_not_called()
    salida = capsys.readouterr().out
    assert "Units expected: 3" in salida
    assert "Units completed: 1" in salida
    assert "Window status: FAILED" in salida
    assert "Boundary after execution: 2026-11-20" in salida


def test_persist_failure_reports_window_failed(ingestion, capsys):
    ingestion.persist_incremental_state.return_value = False

    resultado = ingestion.main()

    assert resultado == 1
    ingestion.Balldontlie.return_value.extract_games_balldontlie.assert_called_once()
    ingestion.persist_incremental_state.assert_called_once_with(
        state_file=ROOT_DIR / "state" / "nba_incremental_state.json",
        state_temp_file=ROOT_DIR / "state" / "nba_incremental_state.tmp",
        candidate_boundary=date(2026, 11, 25)
    )
    salida = capsys.readouterr().out
    assert "Boundary after execution: 2026-11-20" in salida
    assert "Window status: FAILED" in salida


def test_corrupt_state_returns_one(ingestion, capsys):
    ingestion.load_incremental_state.return_value = None

    resultado = ingestion.main()

    assert resultado == 1
    ingestion.determinar_scope_incremental.assert_not_called()
    ingestion.Balldontlie.return_value.extract_games_balldontlie.assert_not_called()
    ingestion.persist_incremental_state.assert_not_called()
    assert "Resumen de ejecución" not in capsys.readouterr().out

@pytest.mark.parametrize("state_persisted, expected_code, expected_status", [
    (True, 0, "SUCCESS"),
    (False, 1, "FAILED")
], ids=["process_success", "process_failure"])
def test_entrypoint_exit_code(tmp_path, state_persisted, expected_code, expected_status):
    src_dir = tmp_path / "src"
    src_dir.mkdir()

    script = src_dir / "ingestion.py"
    script.write_bytes((ROOT_DIR / "src" / "ingestion.py").read_bytes())

    (src_dir / "balldontlie.py").write_text(
        "class Balldontlie:\n"
        "    def extract_games_balldontlie(self, **kwargs):\n"
        "        return True, 2, 15\n", encoding="utf-8")

    (src_dir / "extraction_scope.py").write_text(
        "from datetime import date\n"
        "def determinar_scope_incremental(**kwargs):\n"
        "    return date(2026, 11, 21), date(2026, 11, 25), date(2026, 11, 25)\n"
        "def generar_intervalos_mensuales(**kwargs):\n"
        "    return [[date(2026, 11, 21), date(2026, 11, 25)]]\n", encoding="utf-8")

    (src_dir / "state_storage.py").write_text(
        "from datetime import date\n"
        "def load_incremental_state(**kwargs):\n"
        "    return date(2026, 11, 20)\n"
        "def persist_incremental_state(**kwargs):\n"
        f"    return {state_persisted}\n", encoding="utf-8")

    resultado = subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=15)

    assert resultado.returncode == expected_code, resultado.stdout + resultado.stderr
    assert f"Window status: {expected_status}" in resultado.stdout