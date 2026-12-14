from contextlib import closing

from fastapi.testclient import TestClient
from sdlc_graph import api


def test_browse_approved_workspace_and_block_outside_paths(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    project = root / "group" / "project"
    (project / ".git").mkdir(parents=True)
    (project / "src").mkdir()
    (root / ".private").mkdir()
    (root / "notes.txt").touch()
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(api, "workspace_settings", lambda: ((root,), {}))
    url = "/api/feature-workspaces/directories"
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.get(url, params={"path": str(root)})
        assert response.json() == {
            "path": str(root),
            "parent": None,
            "folders": ["group"],
            "is_checkout": False,
            "limited": False,
        }
        response = client.get(url, params={"path": str(project)})
        assert response.json() == {
            "path": str(project),
            "parent": str(project.parent),
            "folders": ["src"],
            "is_checkout": True,
            "limited": False,
        }
        for path in (tmp_path, root / "..", root / "linked", project / ".git"):
            assert client.get(url, params={"path": str(path)}).status_code == 422
        monkeypatch.setattr(api, "workspace_settings", lambda: None)
        assert client.get(url, params={"path": str(root)}).status_code == 409
