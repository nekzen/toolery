"""The pre-run probe: a wrong model name or a dead server stops the run."""
import httpx
import pytest

from toolery.core import server_info


def _serve(monkeypatch, handler):
    real = httpx.Client

    def client(*a, **k):
        k["transport"] = httpx.MockTransport(handler)
        return real(*a, **k)
    monkeypatch.setattr(server_info.httpx, "Client", client)


def test_served_model_answers(monkeypatch):
    _serve(monkeypatch, lambda req: httpx.Response(200, json={"choices": []}))
    assert server_info.check_model("http://h:8000", "m") == {"ok": True}


def test_unknown_model_lists_what_is_served(monkeypatch):
    def handler(req):
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "MiniMax-M2.7"}, {"id": "minimax-m2.7-awq"}]})
        return httpx.Response(404, json={"error": {"message": "The model does not exist."}})
    _serve(monkeypatch, handler)
    out = server_info.check_model("http://h:8000", "MiniMax-M2.7-AWQ")
    assert "MiniMax-M2.7-AWQ" in out["error"]
    assert out["available"] == ["MiniMax-M2.7", "minimax-m2.7-awq"]


def test_refused_key(monkeypatch):
    _serve(monkeypatch, lambda req: httpx.Response(401))
    assert "API key" in server_info.check_model("http://h:8000/v1", "m")["error"]


def test_nothing_answers(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("refused")
    _serve(monkeypatch, handler)
    assert "nothing answers" in server_info.check_model("http://h:8000", "m")["error"]


@pytest.mark.parametrize("status", [500, 503])
def test_other_answers_do_not_block(monkeypatch, status):
    _serve(monkeypatch, lambda req: httpx.Response(status))
    assert server_info.check_model("http://h:8000", "m") == {"ok": True}
