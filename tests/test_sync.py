"""Contract and failure tests for the public Valve v3 JSON sync feed."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

import metagrid


BASE = "/meta-hero-grids"
CLASSIC = BASE + "/sync/preset/d2pt-classic.json"
GRID = {"version": 3, "configs": [{
    "config_name": "Dota2ProTracker test - All Roles",
    "categories": [{"category_name": "All Heroes", "x_position": 0, "y_position": 0,
                    "width": 500, "height": 400, "hero_ids": list(range(1, 66))}],
}]}
# Simulate a Svelte page with JS that isn't JSON5 (issue #1). Fetching a public
# preset must not depend on the syntax, structure or availability of this page.
UI = b'<script>kit.start(app, element, {data:[{data:{grids:{},other:(1)}}]});</script>'


@pytest.fixture
def feed(monkeypatch, tmp_path):
    replies = {BASE: (200, "text/html", UI),
               CLASSIC: (200, "application/json", json.dumps(GRID).encode())}
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            status, kind, body = replies.get(self.path, (404, "text/plain", b"missing"))
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        t = Thread(target=server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        t.start()
        monkeypatch.setattr(metagrid, "URL", f"http://127.0.0.1:{server.server_port}{BASE}")
        monkeypatch.setattr(metagrid, "state_file_path", lambda: tmp_path / "state.json")
        monkeypatch.setattr(metagrid, "is_dota_running", lambda: False)
        try:
            yield replies, seen
        finally:
            server.shutdown()
            t.join()


def test_default_update_uses_public_json_not_the_studio_page(feed, tmp_path):
    _, seen = feed
    cfg = tmp_path / "Steam/userdata/12345/570/remote/cfg"
    cfg.mkdir(parents=True)
    target = cfg / "hero_grid_config.json"
    target.write_bytes(b'{"original":true}')
    assert metagrid.main(["--steam-path", str(tmp_path / "Steam")]) == 0
    assert seen == [CLASSIC]
    assert json.loads(target.read_bytes()) == GRID
    assert (cfg / "hero_grid_config_backup.json").read_bytes() == b'{"original":true}'
    assert metagrid.read_last_success(tmp_path / "state.json") is not None


@pytest.mark.parametrize("mode,slug", [("d2ptrating", "d2pt-classic"),
                                       ("d2pt-classic", "d2pt-classic"),
                                       ("role-tier-list", "role-tier-list"),
                                       ("pro-meta", "pro-meta")])
def test_mode_selects_exact_preset_without_writing_in_dry_run(mode, slug, feed, tmp_path):
    replies, seen = feed
    path = f"{BASE}/sync/preset/{slug}.json"
    replies[path] = replies[CLASSIC]
    assert metagrid.main(["--mode", mode, "--dry-run", "--steam-path", str(tmp_path)]) == 0
    assert seen == [path]
    assert not list(tmp_path.rglob("hero_grid_config*.json"))
    assert not (tmp_path / "state.json").exists()


@pytest.mark.parametrize("status,body,expected", [
    (403, b"access denied", "HTTP 403"),
    (429, b"slow down", "HTTP 429"),
    (200, UI, "JSON"),
    (200, b'{"version":3,"configs":', "JSON"),
    (200, b'{"version":3,"configs":[]}', "configs"),
    (200, b"[]", "configs"),
    (200, json.dumps(dict(GRID, version=2)).encode(), "version"),
    (200, json.dumps(dict(GRID, version=3.0)).encode(), "version"),
    (200, json.dumps(dict(GRID, bad=float("nan"))).encode(), "JSON"),
])
def test_bad_response_never_replaces_files_or_marks_success(status, body, expected,
                                                            feed, tmp_path, capsys):
    replies, seen = feed
    replies[CLASSIC] = (status, "application/json", body)
    cfg = tmp_path / "Steam/userdata/123/570/remote/cfg"
    cfg.mkdir(parents=True)
    target = cfg / "hero_grid_config.json"
    target.write_bytes(b"keep this")
    assert metagrid.main(["--steam-path", str(tmp_path / "Steam")]) == 1
    assert expected in capsys.readouterr().err
    assert seen == [CLASSIC]
    assert target.read_bytes() == b"keep this"
    assert not (cfg / "hero_grid_config_backup.json").exists()
    assert not (tmp_path / "state.json").exists()


def test_large_response_is_not_installed(feed, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(metagrid, "MAX_GRID_BYTES", 16)
    assert metagrid.main(["--dry-run"]) == 1
    assert "размер" in capsys.readouterr().err.lower()
    assert not (tmp_path / "state.json").exists()


def test_unknown_mode_is_not_silently_substituted(feed):
    _, seen = feed
    with pytest.raises(SystemExit) as exc:
        metagrid.build_parser().parse_args(["--mode", "not-a-preset"])
    assert exc.value.code == 2
    assert seen == []
