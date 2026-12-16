import sys
import importlib.util
import pytest
import requests
from datetime import date
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock
from src import raw_storage

ROOT_DIR = Path(__file__).resolve().parent.parent


def respuesta_http(status_code, contenido=None, headers=None):
    respuesta = Mock()
    respuesta.status_code = status_code
    respuesta.headers = headers if headers is not None else {"x-ratelimit-remaining": "599"}
    respuesta.text = f"HTTP {status_code}"
    respuesta.json.return_value = contenido
    return respuesta


def pagina(data, next_cursor=None):
    meta = {"per_page": 100}

    if next_cursor is not None:
        meta["next_cursor"] = next_cursor

    return {"data": data, "meta": meta}


@pytest.fixture
def balldontlie(monkeypatch):
    fake_dotenv = ModuleType("dotenv")
    fake_dotenv.load_dotenv = Mock()

    monkeypatch.setitem(sys.modules, "dotenv", fake_dotenv)
    monkeypatch.setitem(sys.modules, "raw_storage", raw_storage)
    monkeypatch.setenv("API_KEY_BALLDONTLIE", "clave-ficticia")

    balldontlie_path = ROOT_DIR / "src" / "balldontlie.py"
    spec = importlib.util.spec_from_file_location("balldontlie_test", balldontlie_path)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)

    fake_requests = ModuleType("requests")
    fake_requests.get = Mock()
    fake_requests.RequestException = requests.RequestException
    fake_requests.Timeout = requests.Timeout
    fake_requests.ConnectionError = requests.ConnectionError

    monkeypatch.setattr(modulo, "requests", fake_requests)
    monkeypatch.setattr(modulo, "persist_raw_games", Mock(return_value=True))
    monkeypatch.setattr(modulo, "sleep", Mock())

    yield modulo


def test_get_games_requests_timeout_configuration(balldontlie):
    respuesta = Mock()
    respuesta.status_code = 200
    respuesta.headers = {
        "Date": "Fri, 27 Nov 2026 12:00:00 GMT",
        "x-ratelimit-limit": "600",
        "x-ratelimit-remaining": "599",
        "x-ratelimit-reset": "1790000000"
    }
    respuesta.json.return_value = {"data": [], "meta": {"next_cursor": None}}
    balldontlie.requests.get.return_value = respuesta

    contenido, metadata = balldontlie.Balldontlie().get_games_balldontlie(
        cursor_value=None,
        start_date="2026-11-21",
        end_date="2026-11-25"
    )

    balldontlie.requests.get.assert_called_once_with(
        url="https://api.balldontlie.io/v1/games",
        headers={"Authorization": "clave-ficticia"},
        params={"cursor": None, "per_page": 100, "start_date": "2026-11-21", "end_date": "2026-11-25"},
        timeout=(5, 30)
    )
    assert contenido == {"data": [], "meta": {"next_cursor": None}}
    assert metadata["http_status"] == 200


@pytest.mark.parametrize("error", [
    requests.Timeout("timeout simulado"),
    requests.ConnectionError("conexión rechazada")
], ids=["timeout", "connection_error"])
def test_request_exception_returns_unit_failure(balldontlie, tmp_path, error):
    balldontlie.requests.get.side_effect = error
    cliente = balldontlie.Balldontlie()

    resultado = cliente.extract_games_balldontlie(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=tmp_path,
        max_retries=0
    )

    assert resultado == (False, 0, 0)
    balldontlie.requests.get.assert_called_once()
    balldontlie.sleep.assert_not_called()
    balldontlie.persist_raw_games.assert_not_called()


@pytest.mark.parametrize("error", [
    requests.Timeout("timeout simulado"),
    requests.ConnectionError("conexión rechazada")
], ids=["timeout", "connection_error"])
def test_transient_request_exception_recovers_after_retry(balldontlie, tmp_path, error):
    balldontlie.requests.get.side_effect = [error, respuesta_http(200, pagina([{"id": 1}, {"id": 2}]))]

    resultado = balldontlie.Balldontlie().extract_games_balldontlie(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=tmp_path,
        max_retries=1
    )

    assert resultado == (True, 1, 2)
    assert balldontlie.requests.get.call_count == 2
    primera, segunda = balldontlie.requests.get.call_args_list
    assert primera.kwargs["params"] == segunda.kwargs["params"]
    assert balldontlie.persist_raw_games.call_count == 1
    balldontlie.sleep.assert_called_once_with(1)


@pytest.mark.parametrize("status_code", [500, 502, 503, 504])
def test_server_error_recovers_after_retry(balldontlie, tmp_path, status_code):
    balldontlie.requests.get.side_effect = [
        respuesta_http(status_code),
        respuesta_http(200, pagina([{"id": 1}, {"id": 2}, {"id": 3}]))
    ]

    resultado = balldontlie.Balldontlie().extract_games_balldontlie(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=tmp_path,
        max_retries=1
    )

    assert resultado == (True, 1, 3)
    assert balldontlie.requests.get.call_count == 2
    assert balldontlie.persist_raw_games.call_count == 1
    balldontlie.sleep.assert_called_once_with(1)


def test_shared_retry_budget_exhaustion(balldontlie, tmp_path):
    balldontlie.requests.get.side_effect = [
        requests.Timeout("timeout simulado"),
        respuesta_http(429, headers={"retry-after": "7"}),
        respuesta_http(503),
        respuesta_http(200, pagina([]))
    ]

    resultado = balldontlie.Balldontlie().extract_games_balldontlie(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=tmp_path,
        max_retries=2
    )

    assert resultado == (False, 0, 0)
    assert balldontlie.requests.get.call_count == 3
    assert balldontlie.sleep.call_count == 2
    balldontlie.persist_raw_games.assert_not_called()


def test_retry_budget_resets_after_persisted_page(balldontlie, tmp_path):
    balldontlie.requests.get.side_effect = [
        requests.Timeout("timeout simulado"),
        respuesta_http(200, pagina([{"id": 1}, {"id": 2}], next_cursor=42)),
        respuesta_http(503),
        respuesta_http(200, pagina([{"id": 3}]))
    ]

    resultado = balldontlie.Balldontlie().extract_games_balldontlie(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=tmp_path,
        max_retries=1
    )

    assert resultado == (True, 2, 3)
    assert balldontlie.requests.get.call_count == 4
    assert [llamada.kwargs["params"]["cursor"] for llamada in balldontlie.requests.get.call_args_list] == [None, None, 42, 42]
    assert [llamada.kwargs["page_count"] for llamada in balldontlie.persist_raw_games.call_args_list] == [1, 2]
    assert [espera.args[0] for espera in balldontlie.sleep.call_args_list] == [1, 1]


@pytest.mark.parametrize("status_code", [400, 401, 403])
def test_client_error_is_not_retried(balldontlie, tmp_path, status_code):
    balldontlie.requests.get.return_value = respuesta_http(status_code)

    resultado = balldontlie.Balldontlie().extract_games_balldontlie(
        intervalo=[date(2026, 11, 21), date(2026, 11, 25)],
        season="2025",
        root_dir=tmp_path,
        max_retries=5
    )

    assert resultado == (False, 0, 0)
    balldontlie.requests.get.assert_called_once()
    balldontlie.sleep.assert_not_called()
    balldontlie.persist_raw_games.assert_not_called()