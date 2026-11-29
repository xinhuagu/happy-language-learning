import host


def test_ensure_when_up(monkeypatch):
    monkeypatch.setattr(host, "server_state", lambda: "up")
    assert host.handle({"ensure": True}) == {"ok": True, "started": False}


def test_ensure_starts_when_down(monkeypatch):
    states, started = iter(["down", "down", "up"]), []
    monkeypatch.setattr(host, "server_state", lambda: next(states))
    monkeypatch.setattr(host, "start_server", lambda: started.append(1))
    monkeypatch.setattr(host.time, "sleep", lambda s: None)
    assert host.handle({"ensure": True}) == {"ok": True, "started": True} and started == [1]


def test_ensure_port_busy(monkeypatch):
    monkeypatch.setattr(host, "server_state", lambda: "other")
    assert host.handle({"ensure": True}) == {"ok": False, "error": "port busy"}
    assert host.handle({"url": "https://example.com/v"}) == {"ok": False, "error": "port busy"}
