from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import quote

import httpx

from knowledge_graph import CONCEPT_NODES, get_concept_path

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
MAX_REPOS = 10
MAX_MANIFESTS_PER_REPO = 6
MAX_MANIFEST_BYTES = 200_000
MAX_EVIDENCE_PER_SKILL = 4
SCAN_TIMEOUT_SECONDS = 40.0

_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
_PROFILE_URL = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([^/?#\s]+)/?(?:[?#].*)?", re.I)
_VENDORED = re.compile(r"(?:^|/)(?:node_modules|vendor|third_party|dist|build|target|\.?venv|site-packages|\.next)/", re.I)
_MANIFEST = re.compile(r"(?:^|/)(package\.json|requirements[^/]*\.txt|pyproject\.toml|Cargo\.toml|go\.mod)$")

FILE_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("docker_containers", re.compile(r"(?:^|/)(?:Dockerfile|(?:docker-)?compose\.ya?ml)$"), "Has container configuration"),
    ("github_actions_ci", re.compile(r"^\.github/workflows/[^/]+\.ya?ml$"), "Has a GitHub Actions workflow"),
    ("unit_mocking", re.compile(r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.(?:py|go)|[^/]+\.(?:test|spec)\.[cm]?[jt]sx?)$"), "Has automated tests"),
    ("env_configuration", re.compile(r"(?:^|/)\.env\.(?:example|sample|template)$"), "Has an environment template"),
    ("shell_bash_automation", re.compile(r"\.(?:sh|bash)$"), "Has shell scripts"),
    ("joins_aggregations", re.compile(r"\.sql$"), "Has SQL files"),
    ("cuda_gpu_fundamentals", re.compile(r"\.(?:cu|cuh)$"), "Has CUDA source"),
)

DEPENDENCY_RULES: dict[str, tuple[str, ...]] = {
    "backprop_optimization": ("torch", "tensorflow", "keras", "jax"),
    "cnn_vision": ("torchvision", "timm", "ultralytics", "opencv-python", "opencv-python-headless"),
    "transformers_attention": ("transformers", "peft"),
    "regression_classification": ("scikit-learn", "xgboost", "lightgbm", "catboost"),
    "ppo_policy_gradients": ("stable-baselines3",),
    "model_versioning_mlflow": ("mlflow", "wandb", "dvc"),
    "llm_apis_structured_outputs": ("openai", "anthropic", "sarvamai", "google-genai", "google-generativeai", "@anthropic-ai/sdk", "async-openai"),
    "llm_gateways_routing": ("litellm",),
    "plan_act_observe_loops": ("langgraph", "crewai", "openai-agents", "@langchain/langgraph"),
    "mcp_servers_clients": ("mcp", "fastmcp", "@modelcontextprotocol/sdk", "rmcp"),
    "chunking_embeddings": ("sentence-transformers", "faiss-cpu", "faiss-gpu", "chromadb", "qdrant-client", "pinecone", "pgvector"),
    "serving_engines_k8s": ("vllm", "sglang"),
    "caching_ttl": ("redis", "ioredis"),
    "background_jobs": ("celery", "rq", "bullmq", "sidekiq"),
    "schema_validation": ("pydantic", "zod", "ajv", "marshmallow"),
    "status_codes_errors": ("fastapi", "flask", "django", "djangorestframework", "express", "fastify", "axum", "actix-web", "github.com/gin-gonic/gin"),
    "event_loops_async": ("tokio", "aiohttp", "trio"),
    "client_state_sync": ("react", "vue", "svelte", "@tanstack/react-query", "swr"),
    "css_grid_flexbox": ("tailwindcss",),
    "form_validation_ux": ("react-hook-form", "formik"),
    "oauth_jwt": ("pyjwt", "python-jose", "jsonwebtoken", "next-auth", "passport"),
    "password_hashing": ("bcrypt", "argon2-cffi", "argon2", "bcryptjs"),
    "structured_logging": ("structlog", "loguru", "winston", "pino", "tracing-subscriber"),
    "wallet_signing": ("ethers", "web3", "viem", "wagmi"),
}
_CONCEPT_BY_DEPENDENCY = {name: concept for concept, names in DEPENDENCY_RULES.items() for name in names}


class GitHubScanError(Exception):
    def __init__(self, message: str, *, code: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def parse_profile(raw: str) -> str:
    text = (raw or "").strip()
    match = _PROFILE_URL.fullmatch(text)
    login = match.group(1) if match else text.removeprefix("@")
    if not _LOGIN.fullmatch(login):
        raise GitHubScanError("Enter a GitHub username or a profile link like github.com/octocat.", code="invalid_profile", status_code=422)
    return login


def _requirement_name(text: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", text)
    return match.group(1).lower().replace("_", "-") if match else ""


def dependencies(path: str, text: str) -> set[str]:
    name = path.rsplit("/", 1)[-1]
    found: set[str] = set()
    if name == "package.json":
        try:
            data = json.loads(text)
        except ValueError:
            return set()
        for key in ("dependencies", "devDependencies"):
            section = data.get(key) if isinstance(data, dict) else None
            if isinstance(section, dict):
                found.update(str(dep).lower() for dep in section)
        return found
    if name.endswith(".txt"):
        return {dep for line in text.splitlines() if not line.lstrip().startswith(("#", "-")) and (dep := _requirement_name(line))}
    if name == "go.mod":
        return {match.group(1).lower() for match in re.finditer(r"^\s*(?:require\s+)?([\w.-]+\.[a-z]+/\S+)\s+v\d", text, re.M)}
    section = ""
    in_array = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and not in_array:
            section = line.strip("[] ").lower()
            if name == "Cargo.toml" and (match := re.search(r"dependencies\.([\w-]+)$", section)):
                found.add(match.group(1).replace("_", "-"))
            continue
        if not line or line.startswith("#"):
            continue
        if name == "Cargo.toml" or section.startswith("tool.poetry"):
            if section.endswith("dependencies") and (match := re.match(r"([\w.-]+)\s*=", line)):
                found.add(match.group(1).lower().replace("_", "-"))
            continue
        opens = re.match(r"dependencies\s*=\s*\[" if section == "project" else r"[\w.-]+\s*=\s*\[", line)
        if opens and section in ("project", "project.optional-dependencies", "dependency-groups"):
            in_array = True
            line = line[opens.end():]
        if in_array:
            found.update(dep for item in re.findall(r"""["']([^"']+)["']""", line) if (dep := _requirement_name(item)))
            if re.sub(r"""["'][^"']*["']""", "", line).split("#", 1)[0].rstrip().endswith("]"):
                in_array = False
    return found


async def _get(client: httpx.AsyncClient, url: str, **params: Any) -> Any:
    try:
        response = await client.get(url, params=params or None)
    except httpx.RequestError as exc:
        raise GitHubScanError("GitHub could not be reached. Check your connection and try again.", code="github_unreachable", status_code=502) from exc
    if response.status_code == 429 or (response.status_code == 403 and "rate limit" in response.text.lower()):
        raise GitHubScanError("GitHub's hourly request limit was reached. Try again later, or set GITHUB_TOKEN in sarvam_service/.env.", code="github_rate_limited", status_code=429)
    if response.status_code in (404, 409):
        return None
    if response.status_code >= 400:
        raise GitHubScanError("GitHub did not accept the request. Try again later.", code="github_error", status_code=502)
    try:
        return response.json()
    except ValueError as exc:
        raise GitHubScanError("GitHub returned an unreadable response. Try again.", code="github_error", status_code=502) from exc


async def _manifest(raw_client: httpx.AsyncClient, full_name: str, branch: str, path: str) -> set[str]:
    try:
        response = await raw_client.get(f"{RAW}/{quote(full_name)}/{quote(branch)}/{quote(path)}")
    except httpx.RequestError:
        return set()
    if response.status_code != 200 or len(response.content) > MAX_MANIFEST_BYTES:
        return set()
    return dependencies(path, response.text)


async def _scan_repo(client: httpx.AsyncClient, raw_client: httpx.AsyncClient, repo: dict[str, Any]) -> list[tuple[str, dict[str, str]]]:
    full_name = str(repo["full_name"])
    branch = str(repo.get("default_branch") or "main")
    tree = await _get(client, f"{API}/repos/{quote(full_name)}/git/trees/{quote(branch, safe='')}", recursive=1)
    entries = [
        entry for entry in (tree or {}).get("tree", [])
        if entry.get("type") == "blob" and isinstance(entry.get("path"), str) and not _VENDORED.search(entry["path"])
    ]
    paths = sorted((entry["path"] for entry in entries), key=lambda path: (path.count("/"), path))
    sizes = {entry["path"]: int(entry.get("size") or 0) for entry in entries}

    def proof(path: str, reason: str) -> dict[str, str]:
        return {"repo": full_name, "path": path, "reason": reason, "url": f"https://github.com/{quote(full_name)}/blob/{quote(branch)}/{quote(path)}"}

    found: dict[str, dict[str, str]] = {}
    for concept, pattern, reason in FILE_RULES:
        path = next((path for path in paths if pattern.search(path)), None)
        if path:
            found[concept] = proof(path, reason)
    manifests = [path for path in paths if _MANIFEST.search(path) and sizes[path] <= MAX_MANIFEST_BYTES][:MAX_MANIFESTS_PER_REPO]
    for path, names in zip(manifests, await asyncio.gather(*(_manifest(raw_client, full_name, branch, path) for path in manifests))):
        for name in sorted(names):
            concept = _CONCEPT_BY_DEPENDENCY.get(name)
            if concept and concept not in found:
                found[concept] = proof(path, f"Lists {name} as a dependency")
    return list(found.items())


async def _scan(login: str, token: str, transport: httpx.AsyncBaseTransport | None) -> dict[str, Any]:
    headers = {"accept": "application/vnd.github+json", "user-agent": "kalo-onboarding", "x-github-api-version": "2022-11-28"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    limits = httpx.Limits(max_connections=6)
    async with (
        httpx.AsyncClient(headers=headers, timeout=15.0, limits=limits, transport=transport) as client,
        httpx.AsyncClient(headers={"user-agent": "kalo-onboarding"}, timeout=15.0, limits=limits, transport=transport) as raw_client,
    ):
        profile = await _get(client, f"{API}/users/{login}")
        if not profile:
            raise GitHubScanError(f"No GitHub profile named {login} was found.", code="profile_not_found", status_code=404)
        if profile.get("type") != "User":
            raise GitHubScanError("That is an organization. Enter a personal GitHub profile.", code="not_a_person", status_code=422)
        login = str(profile["login"])
        listed = await _get(client, f"{API}/users/{login}/repos", type="owner", sort="pushed", per_page=100) or []
        own = [repo for repo in listed if not repo.get("fork") and not repo.get("private") and repo.get("size")]
        repos = own[:MAX_REPOS]
        results = await asyncio.gather(*(_scan_repo(client, raw_client, repo) for repo in repos))

    evidence: dict[str, list[dict[str, str]]] = {}
    for found in results:
        for concept, item in found:
            evidence.setdefault(concept, []).append(item)
    skills = [
        {
            "concept_id": concept,
            "name": CONCEPT_NODES[concept].name,
            "path": [step["name"] for step in get_concept_path(concept)],
            "repo_count": len(items),
            "evidence": items[:MAX_EVIDENCE_PER_SKILL],
        }
        for concept, items in evidence.items()
    ]
    skills.sort(key=lambda skill: (-skill["repo_count"], skill["name"]))
    return {
        "login": login,
        "profile_url": f"https://github.com/{login}",
        "repos_scanned": [str(repo["full_name"]) for repo in repos],
        "repos_skipped": len(own) - len(repos),
        "skills": skills,
    }


async def scan_profile(raw_profile: str, *, token: str = "", transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """Propose skills from a person's own public repositories, each linked to the file that suggested it."""
    login = parse_profile(raw_profile)
    try:
        return await asyncio.wait_for(_scan(login, token, transport), SCAN_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise GitHubScanError("Scanning those repositories took too long. Try again.", code="github_timeout", status_code=504) from exc
