from __future__ import annotations

import json

import httpx
import pytest

from github_onboarding import DEPENDENCY_RULES, FILE_RULES, GitHubScanError, dependencies, parse_profile
from knowledge_graph import CONCEPT_NODES
from teaching_flow import TeachingFlowStore
from test_service import make_test_client
from test_task_intake import TaskBackend

SCAN = "/api/sarvam/onboarding/github/scan"
ACCEPT = "/api/sarvam/onboarding/github/accept"
MOVABLE = ("elo", "score", "confidence", "distinct_tasks", "solo_count", "assisted_count", "exposure_count", "ai_count",
           "total_interactions", "dominant_attribution", "needs_fresh_question", "what_user_knows", "assessment")


def repo(name, **extra):
    return {"full_name": f"octo/{name}", "default_branch": "main", "fork": False, "private": False, "size": 10, **extra}


def github(*, repos=None, overrides=None, seen=None):
    trees = {
        "octo/api": ["Dockerfile", ".env.example", "requirements.txt", "tests/test_api.py", "node_modules/x/package.json"],
        "octo/web": ["package.json", ".github/workflows/ci.yml"],
    }
    raw = {
        "/octo/api/main/requirements.txt": "FastAPI>=0.1\n# torch\npydantic[email]\n",
        "/octo/web/main/package.json": json.dumps({"dependencies": {"react": "19"}, "devDependencies": {"zod": "4"}}),
    }

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        path = request.url.path
        if overrides and path in overrides:
            return overrides[path]
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text=raw[path])
        if path == "/users/octo":
            return httpx.Response(200, json={"login": "octo", "type": "User"})
        if path == "/users/octo/repos":
            return httpx.Response(200, json=[repo("api"), repo("web"), repo("copied", fork=True), repo("empty", size=0)] if repos is None else repos)
        for name, paths in trees.items():
            if path == f"/repos/{name}/git/trees/main":
                return httpx.Response(200, json={"tree": [{"type": "blob", "path": item, "size": 50} for item in paths]})
        return httpx.Response(404, json={})

    return httpx.MockTransport(handle)


@pytest.mark.parametrize("raw", ["octo", "@octo", " octo ", "github.com/octo", "https://github.com/octo/", "https://www.github.com/octo?tab=repositories"])
def test_profile_forms(raw):
    assert parse_profile(raw) == "octo"


@pytest.mark.parametrize("raw", ["", "../octo", "octo/repo", "https://evil.test/octo", "https://github.com/octo/repo", "-octo", "a" * 40])
def test_bad_profiles_rejected(raw):
    with pytest.raises(GitHubScanError):
        parse_profile(raw)


def test_rules_point_at_curated_concepts():
    for concept in [*DEPENDENCY_RULES, *(rule[0] for rule in FILE_RULES)]:
        assert CONCEPT_NODES[concept].level == 2


def test_manifest_parsing():
    pyproject = '[project]\nkeywords = ["torch"]\ndependencies = [\n  "fastapi[all]>=1",\n  "redis",\n]\n[project.optional-dependencies]\ndev = ["mlflow"]\n[tool.x]\ny = ["celery"]\n'
    assert dependencies("pyproject.toml", pyproject) == {"fastapi", "redis", "mlflow"}
    assert dependencies("Cargo.toml", '[package]\nname = "redis"\n[dependencies]\ntokio = "1"\n[workspace.dependencies.axum]\nversion = "1"\n') == {"tokio", "axum"}
    assert "github.com/gin-gonic/gin" in dependencies("go.mod", "module x\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.0\n)\n")
    assert dependencies("package.json", "not json") == set()


def test_scan_links_every_skill_to_its_source_and_skips_forks(tmp_path):
    seen = []
    with make_test_client(tmp_path, github_transport=github(seen=seen)) as client:
        body = client.post(SCAN, json={"profile": "https://github.com/octo"}).json()
    skills = {skill["concept_id"]: skill for skill in body["skills"]}
    assert set(skills) == {"docker_containers", "unit_mocking", "status_codes_errors", "schema_validation", "client_state_sync", "github_actions_ci"}
    assert body["repos_scanned"] == ["octo/api", "octo/web"]
    assert skills["schema_validation"]["repo_count"] == 2
    assert skills["docker_containers"]["evidence"][0]["url"] == "https://github.com/octo/api/blob/main/Dockerfile"
    assert all(item["url"].startswith("https://github.com/octo/") for skill in skills.values() for item in skill["evidence"])
    assert {request.url.host for request in seen} == {"api.github.com", "raw.githubusercontent.com"}


def test_scan_alone_changes_nothing_and_accepting_is_provisional_only(tmp_path):
    with make_test_client(tmp_path, github_transport=github()) as client:
        before = client.get("/api/sarvam/learning/graph").json()
        history = client.get("/api/sarvam/learning/history").json()
        profile = client.get("/skills/default_dev").json()
        scan = client.post(SCAN, json={"profile": "octo"}).json()
        assert client.get("/api/sarvam/learning/graph").json() == before
        assert client.post(ACCEPT, json={"scan_id": scan["scan_id"], "concept_ids": ["docker_containers"]}).json() == {"accepted": ["docker_containers"]}
        after = client.get("/api/sarvam/learning/graph").json()
        assert client.get("/api/sarvam/learning/history").json() == history
        assert client.get("/skills/default_dev").json() == profile
        assert TeachingFlowStore(tmp_path / "teaching_flows.sqlite3").get_concept_logs("default_dev") == {}
        old = {node["id"]: node for node in before["nodes"]}
        for node in after["nodes"]:
            for key in MOVABLE:
                assert node.get(key) == old[node["id"]].get(key), (node["id"], key)
        assert {**after["summary"], "provisional_concepts": 0} == before["summary"]
        assert after["summary"]["provisional_concepts"] == 1
        nodes = {node["id"]: node for node in after["nodes"]}
        assert nodes["docker_containers"]["provisional_evidence"]["links"][0]["path"] == "Dockerfile"
        assert nodes["ci_cd_deployment"]["provisional_count"] == 1
        assert nodes["github_actions_ci"]["provisional_evidence"] is None
        again = client.post(SCAN, json={"profile": "octo"}).json()
        assert [skill["concept_id"] for skill in again["skills"] if skill["accepted"]] == ["docker_containers"]
        assert client.delete("/api/sarvam/onboarding/github/skills/docker_containers").status_code == 204
        assert client.get("/api/sarvam/learning/graph").json() == before
        assert client.delete("/api/sarvam/onboarding/github/skills/docker_containers").status_code == 404


def test_accept_rejects_unproposed_skills_and_old_scans(tmp_path):
    with make_test_client(tmp_path, github_transport=github()) as client:
        first = client.post(SCAN, json={"profile": "octo"}).json()
        assert client.post(ACCEPT, json={"scan_id": first["scan_id"], "concept_ids": ["docker_containers", "grpo"]}).status_code == 422
        client.post(SCAN, json={"profile": "octo"})
        assert client.post(ACCEPT, json={"scan_id": first["scan_id"], "concept_ids": ["docker_containers"]}).status_code == 409
        assert client.get("/api/sarvam/learning/graph").json()["summary"]["provisional_concepts"] == 0


@pytest.mark.parametrize("overrides, status, code", [
    ({"/users/octo": httpx.Response(404, json={})}, 404, "profile_not_found"),
    ({"/users/octo": httpx.Response(200, json={"login": "octo", "type": "Organization"})}, 422, "not_a_person"),
    ({"/users/octo": httpx.Response(403, json={"message": "API rate limit exceeded"})}, 429, "github_rate_limited"),
    ({"/users/octo/repos": httpx.Response(500)}, 502, "github_error"),
])
def test_github_failures_are_explained(tmp_path, overrides, status, code):
    with make_test_client(tmp_path, github_transport=github(overrides=overrides)) as client:
        response = client.post(SCAN, json={"profile": "octo"})
        assert (response.status_code, response.json()["code"]) == (status, code)


def test_empty_profile_and_missing_session(tmp_path):
    with make_test_client(tmp_path, github_transport=github(repos=[])) as client:
        assert client.post(SCAN, json={"profile": "octo"}).json()["skills"] == []
    backend = TaskBackend()
    backend.authorized = False
    with make_test_client(tmp_path / "out", rust_handler=backend, github_transport=github()) as client:
        assert client.post(SCAN, json={"profile": "octo"}).status_code == 401
        assert client.post(ACCEPT, json={"scan_id": "x", "concept_ids": ["y"]}).status_code == 401
