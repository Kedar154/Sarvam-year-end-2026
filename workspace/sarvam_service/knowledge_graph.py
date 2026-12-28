"""3-level Skill Knowledge Graph: curated taxonomy, per-concept logs, attribution, and Elo/confidence rollups.

Hierarchy (max depth 3):
  Level 0: Central Domain (e.g. machine_learning)
  Level 1: Subtopic       (e.g. reinforcement_learning)
  Level 2: Leaf Concept   (e.g. grpo)

Attribution rules (per user specification):
  - solo:     You Lead mode + correct on 1st try (without prior AI explanation/scaffolding)
  - assisted: (Assist mode + correct) OR (You Lead mode + correct on 2nd try after hint)
  - ai:       (Assist or You Lead + incorrect on 2nd try) OR (AI had to explain/reveal) OR (skipped/ended learning)
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

DEFAULT_ELO = 1000
MIN_ELO = 600
MAX_ELO = 1800

INITIAL_CONFIDENCE = 0.0
MIN_ACTIVE_CONFIDENCE = 0.15
MAX_CONFIDENCE = 0.98

ATTRIBUTION_SOLO = "solo"
ATTRIBUTION_ASSISTED = "assisted"
ATTRIBUTION_AI = "ai"
VALID_ATTRIBUTIONS = frozenset({ATTRIBUTION_SOLO, ATTRIBUTION_ASSISTED, ATTRIBUTION_AI})


@dataclass(frozen=True)
class ConceptNodeDef:
    id: str
    name: str
    level: int  # 0 = domain, 1 = subtopic, 2 = concept
    parent_id: str | None
    domain_id: str
    description: str


# Curated 3-level concept tree (8 central domains -> 24 subtopics -> 72 leaf concepts).
_RAW_TAXONOMY: tuple[dict[str, Any], ...] = (
    {
        "id": "databases",
        "name": "Databases",
        "description": "Data modeling, SQL querying, indexing, caching, and safe schema changes.",
        "children": [
            {
                "id": "sql_querying",
                "name": "SQL & Querying",
                "description": "Writing accurate joins, aggregations, and efficient query plans.",
                "children": [
                    ("joins_aggregations", "Joins & Aggregations", "Combining relational tables and grouping rows accurately."),
                    ("query_plans", "Query Plans & Tuning", "Reading EXPLAIN output and avoiding full table scans."),
                    ("window_functions", "Window Functions", "Ranking, running totals, and partitioned analytics in SQL."),
                ],
            },
            {
                "id": "indexing_storage",
                "name": "Indexing & Caching",
                "description": "Speeding up reads via indexes, cache keys, TTLs, and invalidation.",
                "children": [
                    ("btree_vs_hash", "B-Tree vs Hash Indexes", "Choosing index structures for range vs equality lookups."),
                    ("composite_indexes", "Composite Indexes", "Leftmost prefix ordering and read/write index trade-offs."),
                    ("caching_ttl", "Caching & Invalidation", "TTL expiry, cache-aside reads, and stale-write invalidation."),
                ],
            },
            {
                "id": "transactions_migrations",
                "name": "Transactions & Migrations",
                "description": "Concurrency guarantees, locking, and safe production schema evolution.",
                "children": [
                    ("acid_isolation", "ACID & Isolation Levels", "Preventing dirty, non-repeatable, and phantom reads."),
                    ("mvcc_locking", "MVCC & Row Locking", "Handling concurrent writes without deadlocks or lost updates."),
                    ("zero_downtime_migrations", "Schema Migrations", "Expand-contract migrations, backfills, and safe rollbacks."),
                ],
            },
        ],
    },
    {
        "id": "machine_learning",
        "name": "Machine Learning",
        "description": "Statistical modeling, neural networks, reinforcement learning, and evaluation.",
        "children": [
            {
                "id": "supervised_learning",
                "name": "Supervised Learning",
                "description": "Feature pipelines, classical models, and leak-free evaluation.",
                "children": [
                    ("linear_regression", "Linear Regression", "Least squares, regularization, and residual diagnostics."),
                    ("feature_preprocessing", "Feature Preprocessing", "Normalization, encoding, and leakage-free train/val splits."),
                    ("eval_metrics", "Evaluation & Baselines", "Choosing metrics, confusion matrices, and majority baselines."),
                ],
            },
            {
                "id": "neural_networks",
                "name": "Neural Networks",
                "description": "Architectures, optimization, backpropagation, and generalization.",
                "children": [
                    ("backpropagation", "Backpropagation & Optimization", "Gradients, learning rates, and vanishing/exploding signals."),
                    ("cnn_vision", "Vision & Representation", "Flattening vs convolutions, normalization, and input tensors."),
                    ("regularization_dropout", "Regularization & Generalization", "Preventing overfitting with weight decay, dropout, and early stopping."),
                ],
            },
            {
                "id": "reinforcement_learning",
                "name": "Reinforcement Learning",
                "description": "Policy optimization, value functions, and LLM alignment algorithms.",
                "children": [
                    ("grpo", "GRPO", "Group Relative Policy Optimization without a separate critic network."),
                    ("ppo", "PPO", "Clipped surrogate objectives, advantage estimation, and KL penalties."),
                    ("reward_modeling", "Reward Modeling", "Designing verifiable rewards and preventing reward hacking."),
                ],
            },
        ],
    },
    {
        "id": "cybersecurity",
        "name": "Cybersecurity",
        "description": "Authentication, authorization, web defense, and secret hygiene.",
        "children": [
            {
                "id": "auth_access",
                "name": "Auth & Access Control",
                "description": "Verifying user identity and enforcing least-privilege permissions.",
                "children": [
                    ("oauth_jwt", "OAuth & JWT Verification", "Token signing, expiry checks, audience validation, and refresh flows."),
                    ("rbac_permissions", "RBAC & Ownership Checks", "Preventing IDOR by scoping every resource query to its owner."),
                    ("session_cookies", "Session & Cookie Security", "HttpOnly, Secure, SameSite, and signed session cookies."),
                ],
            },
            {
                "id": "app_security",
                "name": "Application Security",
                "description": "Hardening endpoints against injection, traversal, and request forgery.",
                "children": [
                    ("input_validation_xss", "Input Validation & XSS", "Strict schemas, textContent rendering, and output escaping."),
                    ("sql_injection", "SQL Injection Defense", "Parameterized queries and strict allowlists for identifiers."),
                    ("ssrf_csrf", "SSRF & CSRF Prevention", "Blocking internal IPs on outbound fetches and verifying request origins."),
                ],
            },
            {
                "id": "secrets_crypto",
                "name": "Secrets & Cryptography",
                "description": "Safe password storage, key handling, and transport security.",
                "children": [
                    ("password_hashing", "Password Hashing", "Salted slow hashes (Argon2/bcrypt) and constant-time comparison."),
                    ("tls_encryption", "TLS & Encryption", "Authenticated encryption and never inventing custom crypto."),
                    ("secret_management", "Secret Hygiene", "Keeping keys server-side, redacting logs, and rotating leaked tokens."),
                ],
            },
        ],
    },
    {
        "id": "blockchain",
        "name": "Blockchain",
        "description": "Distributed consensus, smart contract safety, and decentralized infrastructure.",
        "children": [
            {
                "id": "consensus_protocols",
                "name": "Consensus & Data Structures",
                "description": "How decentralized nodes agree on state and verify inclusion.",
                "children": [
                    ("proof_of_stake", "Proof of Stake", "Validator staking, slashing conditions, and finality epochs."),
                    ("bft_finality", "BFT & Fork Choice", "Safety vs liveness trade-offs under Byzantine faults."),
                    ("merkle_trees", "Merkle Trees & Proofs", "Cryptographic inclusion proofs and state root verification."),
                ],
            },
            {
                "id": "smart_contracts",
                "name": "Smart Contracts",
                "description": "Writing secure, gas-efficient on-chain execution logic.",
                "children": [
                    ("reentrancy_safety", "Reentrancy & CEI Pattern", "Checks-Effects-Interactions and reentrancy guards."),
                    ("evm_gas_optimization", "Gas & Storage Packing", "Minimizing SSTORE writes, calldata usage, and storage slots."),
                    ("token_standards", "Token Standards & Access", "ERC-20/721 invariants, allowance races, and role controls."),
                ],
            },
            {
                "id": "web3_infra",
                "name": "Web3 Infrastructure",
                "description": "Off-chain indexing, wallet signing, and Layer-2 scaling.",
                "children": [
                    ("wallet_signing", "Wallet Signing & Nonces", "EIP-712 typed signatures and replay protection."),
                    ("rpc_indexing", "Event Indexing & Reorgs", "Handling chain reorganizations and idempotent event ingestion."),
                    ("layer2_rollups", "Layer-2 Rollups", "Optimistic vs ZK rollups, data availability, and bridging."),
                ],
            },
        ],
    },
    {
        "id": "backend_apis",
        "name": "Backend & APIs",
        "description": "HTTP API design, resilience patterns, and structured data pipelines.",
        "children": [
            {
                "id": "http_rest_design",
                "name": "HTTP & REST Design",
                "description": "Clean contracts, status codes, pagination, and idempotency.",
                "children": [
                    ("status_codes_errors", "Status Codes & Error Contracts", "Using 4xx vs 5xx accurately with structured error bodies."),
                    ("pagination_filtering", "Pagination & Filtering", "Cursor vs offset pagination, stable sorting, and query limits."),
                    ("idempotency_keys", "Idempotency Keys", "Safely retrying state-mutating endpoints without duplicate effects."),
                ],
            },
            {
                "id": "distributed_services",
                "name": "API Resilience",
                "description": "Protecting services under traffic spikes and upstream outages.",
                "children": [
                    ("rate_limiting", "Rate Limiting & Quotas", "Token buckets, sliding windows, and atomic per-user/IP caps."),
                    ("circuit_breakers", "Timeouts & Fallbacks", "Bounded timeouts, jittered backoff, and fail-soft degradation."),
                    ("webhooks_events", "Webhooks & Signatures", "Verifying webhook HMACs and handling out-of-order deliveries."),
                ],
            },
            {
                "id": "data_pipelines",
                "name": "Data Processing & Parsing",
                "description": "Streaming ETL, regex/token parsing, and schema validation.",
                "children": [
                    ("streaming_etl", "Streaming & Batching", "Processing large CSV/JSON inputs in bounded memory."),
                    ("regex_tokenization", "Regex & Text Parsing", "Boundary-safe patterns, ReDoS avoidance, and structured extraction."),
                    ("schema_validation", "Schema & Boundary Validation", "Strict Pydantic/JSON contracts and rejecting malformed payloads."),
                ],
            },
        ],
    },
    {
        "id": "systems_concurrency",
        "name": "Systems & Concurrency",
        "description": "Async execution, locking, background queues, and system architecture.",
        "children": [
            {
                "id": "async_parallelism",
                "name": "Async & Concurrency",
                "description": "Event loops, locks, race prevention, and thread safety.",
                "children": [
                    ("event_loops", "Event Loops & Non-Blocking I/O", "Keeping CPU/sync I/O off the asyncio event loop."),
                    ("locks_race_conditions", "Locks & Race Conditions", "Eliminating TOCTOU bugs with atomic transactions and locks."),
                    ("deadlock_prevention", "Deadlock Prevention", "Consistent lock ordering, timeouts, and lock-free patterns."),
                ],
            },
            {
                "id": "queues_workers",
                "name": "Queues & Background Jobs",
                "description": "Reliable asynchronous task execution and failure recovery.",
                "children": [
                    ("background_jobs", "Background Workers", "Decoupling slow work with persistent job state and polling."),
                    ("retry_backoff", "Retries & Exponential Backoff", "Idempotent retries, jitter, and respecting Retry-After."),
                    ("dead_letter_queues", "Dead-Letter & Recovery", "Quarantining poison jobs and recovering orphaned runs after crashes."),
                ],
            },
            {
                "id": "system_architecture",
                "name": "System Design",
                "description": "Component boundaries, trade-offs, and failure isolation.",
                "children": [
                    ("service_boundaries", "Module & Service Boundaries", "Clean interfaces, dependency direction, and separation of concerns."),
                    ("load_balancing", "Scaling & Load Balancing", "Stateless workers, connection pooling, and horizontal scaling."),
                    ("fault_tolerance", "Fault Tolerance & Recovery", "Graceful degradation, health checks, and deterministic fallbacks."),
                ],
            },
        ],
    },
    {
        "id": "frontend_ui",
        "name": "Frontend & UI",
        "description": "Client state management, responsive layout, accessibility, and browser APIs.",
        "children": [
            {
                "id": "state_architecture",
                "name": "Frontend State",
                "description": "Managing async UI state, forms, polling, and race conditions.",
                "children": [
                    ("client_state_sync", "Async State & Request Races", "Preventing stale poll overwrites with sequence guards."),
                    ("form_validation", "Forms & Draft Preservation", "Validating inputs clearly and never wiping user drafts on error."),
                    ("optimistic_updates", "Optimistic UI & Rollback", "Updating UI cleanly while handling network failures gracefully."),
                ],
            },
            {
                "id": "layout_rendering",
                "name": "CSS & Accessibility",
                "description": "Responsive layouts, visual hierarchy, and inclusive controls.",
                "children": [
                    ("css_grid_flexbox", "CSS Grid & Flexbox", "Predictable alignment, wrapping, and spacing across viewports."),
                    ("responsive_design", "Responsive Mobile Design", "Working cleanly from 360px phones to wide desktops."),
                    ("accessibility_a11y", "Keyboard & Screen Readers", "ARIA roles, focus management, and reduced-motion support."),
                ],
            },
            {
                "id": "browser_performance",
                "name": "Browser APIs & Performance",
                "description": "Audio/media capture, DOM efficiency, and asset loading.",
                "children": [
                    ("media_capture_apis", "MediaRecorder & Audio APIs", "Cross-browser MIME negotiation, stream cleanup, and timers."),
                    ("dom_rendering", "DOM Efficiency & Focus", "Avoiding full-tree DOM wipes during live updates."),
                    ("bundle_caching", "Assets & Browser Storage", "Safe local/session storage and clean object URL revocation."),
                ],
            },
        ],
    },
    {
        "id": "devops_testing",
        "name": "DevOps & Testing",
        "description": "Automated verification, CI/CD pipelines, and production debugging.",
        "children": [
            {
                "id": "automated_testing",
                "name": "Automated Testing",
                "description": "Unit, integration, contract, and deterministic test design.",
                "children": [
                    ("unit_mocking", "Unit Tests & Mocking", "Isolating external APIs and asserting edge-case invariants."),
                    ("integration_contracts", "Integration & E2E Tests", "Verifying full request lifecycles and state transitions."),
                    ("deterministic_clocks", "Deterministic Time & State", "Injecting fake clocks and avoiding flaky sleep-based tests."),
                ],
            },
            {
                "id": "ci_cd_deployment",
                "name": "CI/CD & Deployment",
                "description": "Reproducible builds, containers, and environment config.",
                "children": [
                    ("docker_containers", "Containers & Persistence", "Slim images, health checks, and persistent storage volumes."),
                    ("github_actions_ci", "CI Pipelines", "Running tests, linters, and builds automatically on every push."),
                    ("env_configuration", "Config & Dependency Pinning", "Validating env vars, pinning versions, and separating dev/prod."),
                ],
            },
            {
                "id": "observability_debugging",
                "name": "Debugging & Observability",
                "description": "Tracing failures, structured logs, and isolating root causes.",
                "children": [
                    ("root_cause_tracing", "Root Cause Analysis", "Reading stack traces, minimal repros, and bisecting regressions."),
                    ("structured_logging", "Structured Logging", "Recording latency, status, and reason codes without leaking PII."),
                    ("error_recovery", "Error Handling & Guardrails", "Actionable user errors and safe state recovery after failures."),
                ],
            },
        ],
    },
)


def _build_taxonomy() -> tuple[dict[str, ConceptNodeDef], dict[str, list[str]], list[str]]:
    nodes: dict[str, ConceptNodeDef] = {}
    children_map: dict[str, list[str]] = {}
    domain_ids: list[str] = []

    for dom in _RAW_TAXONOMY:
        dom_id = dom["id"]
        domain_ids.append(dom_id)
        nodes[dom_id] = ConceptNodeDef(
            id=dom_id,
            name=dom["name"],
            level=0,
            parent_id=None,
            domain_id=dom_id,
            description=dom["description"],
        )
        children_map[dom_id] = []
        for sub in dom["children"]:
            sub_id = sub["id"]
            children_map[dom_id].append(sub_id)
            nodes[sub_id] = ConceptNodeDef(
                id=sub_id,
                name=sub["name"],
                level=1,
                parent_id=dom_id,
                domain_id=dom_id,
                description=sub["description"],
            )
            children_map[sub_id] = []
            for leaf_id, leaf_name, leaf_desc in sub["children"]:
                children_map[sub_id].append(leaf_id)
                nodes[leaf_id] = ConceptNodeDef(
                    id=leaf_id,
                    name=leaf_name,
                    level=2,
                    parent_id=sub_id,
                    domain_id=dom_id,
                    description=leaf_desc,
                )
                children_map[leaf_id] = []

    return nodes, children_map, domain_ids


CONCEPT_NODES, CHILDREN_MAP, DOMAIN_IDS = _build_taxonomy()

# Seamless aliases from legacy 16 flat Kalo skill IDs & common aliases to curated graph nodes.
LEGACY_SKILL_ALIASES: dict[str, str] = {
    "sql": "joins_aggregations",
    "db_migrations": "zero_downtime_migrations",
    "async_concurrency": "locks_race_conditions",
    "rest_api": "status_codes_errors",
    "auth_security": "oauth_jwt",
    "testing": "unit_mocking",
    "debugging": "root_cause_tracing",
    "regex_parsing": "regex_tokenization",
    "frontend_state": "client_state_sync",
    "css_layout": "css_grid_flexbox",
    "caching": "caching_ttl",
    "queues": "background_jobs",
    "deployment_ci": "github_actions_ci",
    "data_processing": "streaming_etl",
    "system_design": "service_boundaries",
    "error_handling": "error_recovery",
    # Common natural aliases from LLM plans
    "pagination": "pagination_filtering",
    "rate_limit": "rate_limiting",
    "jwt": "oauth_jwt",
    "oauth": "oauth_jwt",
    "mnist": "cnn_vision",
    "neural_network": "cnn_vision",
    "data_preprocessing": "feature_preprocessing",
    "data_preparation": "feature_preprocessing",
    "dataset_splitting": "feature_preprocessing",
    "train_test_split": "feature_preprocessing",
    "model_evaluation": "eval_metrics",
    "classification_metrics": "eval_metrics",
    "input_validation": "schema_validation",
    "csv_streaming": "streaming_etl",
}

# Keyword heuristics to attach brand-new concepts under the best Level-1 subtopic (enforcing max depth 3).
_DYNAMIC_PARENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reinforcement_learning", ("rl", "grpo", "ppo", "dpo", "rlhf", "policy", "reward", "bandit", "q_learning")),
    ("neural_networks", ("neural", "cnn", "rnn", "transformer", "attention", "mnist", "pytorch", "backprop", "dropout", "activation", "embedding", "llm", "lora", "layer", "epoch")),
    ("supervised_learning", ("regression", "classification", "feature", "split", "baseline", "metric", "dataset", "normaliz", "cross_val", "overfit", "scikit", "sklearn", "ml")),
    ("indexing_storage", ("cache", "caching", "ttl", "redis", "index", "btree", "storage", "evict")),
    ("transactions_migrations", ("migration", "schema", "transaction", "mvcc", "acid", "isolation", "rollback")),
    ("sql_querying", ("sql", "query", "join", "postgres", "sqlite", "mysql", "database", "table", "aggregat")),
    ("auth_access", ("auth", "jwt", "oauth", "rbac", "permission", "session", "cookie", "login", "token")),
    ("app_security", ("xss", "csrf", "ssrf", "injection", "sanitiz", "security", "cors", "escap")),
    ("secrets_crypto", ("secret", "password", "hash", "bcrypt", "argon", "encrypt", "tls", "crypto", "hmac")),
    ("smart_contracts", ("solidity", "evm", "contract", "gas", "reentrancy", "erc20", "erc721", "abi")),
    ("consensus_protocols", ("consensus", "merkle", "stake", "bft", "blockchain", "validator", "block")),
    ("web3_infra", ("wallet", "web3", "rollup", "rpc", "reorg", "chain", "nonce")),
    ("http_rest_design", ("rest", "http", "endpoint", "pagination", "status_code", "idempoten", "route", "api")),
    ("distributed_services", ("rate_limit", "circuit", "webhook", "backoff", "throttle", "quota")),
    ("data_pipelines", ("csv", "json", "etl", "stream", "parse", "regex", "batch", "pipeline", "validat")),
    ("async_parallelism", ("async", "await", "thread", "lock", "race", "deadlock", "concurren", "mutex")),
    ("queues_workers", ("queue", "worker", "celery", "kafka", "job", "retry", "dlq")),
    ("system_architecture", ("architect", "design", "boundary", "scale", "load_balanc", "fault", "microservice")),
    ("state_architecture", ("state", "react", "hook", "form", "poll", "optimistic", "frontend")),
    ("layout_rendering", ("css", "grid", "flex", "layout", "responsive", "a11y", "aria", "ui")),
    ("browser_performance", ("dom", "media", "audio", "mic", "recorder", "bundle", "browser")),
    ("automated_testing", ("test", "pytest", "mock", "assert", "fixture", "clock", "spec")),
    ("ci_cd_deployment", ("docker", "ci", "cd", "deploy", "github_action", "container", "env", "config")),
    ("observability_debugging", ("debug", "log", "trace", "error", "exception", "fallback", "monitor")),
)


def normalize_concept_id(raw_id: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", (raw_id or "").strip().lower()).strip("_")
    return cleaned[:80] or "service_boundaries"


def resolve_concept_id(raw_id: str, skill_name: str = "") -> str:
    """Resolve a raw or legacy skill ID to a curated node ID when possible, else normalized snake_case."""
    norm = normalize_concept_id(raw_id)
    if norm in CONCEPT_NODES:
        return norm
    if norm in LEGACY_SKILL_ALIASES:
        return LEGACY_SKILL_ALIASES[norm]
    if skill_name:
        name_norm = normalize_concept_id(skill_name)
        if name_norm in CONCEPT_NODES:
            return name_norm
        if name_norm in LEGACY_SKILL_ALIASES:
            return LEGACY_SKILL_ALIASES[name_norm]
    return norm


def infer_parent_subtopic(concept_id: str, concept_name: str = "", context_text: str = "") -> str:
    """Pick the best Level-1 subtopic for a newly discovered Level-2 concept (guarantees max depth 3)."""
    if concept_id in CONCEPT_NODES:
        node = CONCEPT_NODES[concept_id]
        if node.level == 2 and node.parent_id:
            return node.parent_id
        if node.level == 1:
            return node.id
        # Level 0 domain -> return its first subtopic
        return CHILDREN_MAP[node.id][0]

    haystack = f"{concept_id} {concept_name} {context_text}".lower()
    for subtopic_id, keywords in _DYNAMIC_PARENT_KEYWORDS:
        if any(kw in haystack for kw in keywords):
            return subtopic_id
    return "system_architecture"


def get_concept_path(concept_id: str, custom_meta: dict[str, dict[str, Any]] | None = None) -> list[dict[str, str]]:
    """Return [Domain, Subtopic, Concept] breadcrumb path (at most 3 items)."""
    meta_map = custom_meta or {}
    cid = resolve_concept_id(concept_id)
    if cid in CONCEPT_NODES:
        node = CONCEPT_NODES[cid]
        path: list[ConceptNodeDef] = [node]
        curr = node
        while curr.parent_id and curr.parent_id in CONCEPT_NODES:
            curr = CONCEPT_NODES[curr.parent_id]
            path.append(curr)
        path.reverse()
        return [{"id": n.id, "name": n.name, "level": str(n.level)} for n in path]

    custom = meta_map.get(cid) or {}
    parent_sub = str(custom.get("parent_id") or infer_parent_subtopic(cid, str(custom.get("name") or "")))
    if parent_sub not in CONCEPT_NODES or CONCEPT_NODES[parent_sub].level != 1:
        parent_sub = "system_architecture"
    sub_node = CONCEPT_NODES[parent_sub]
    dom_node = CONCEPT_NODES[sub_node.domain_id]
    label = str(custom.get("name") or cid.replace("_", " ").title())
    return [
        {"id": dom_node.id, "name": dom_node.name, "level": "0"},
        {"id": sub_node.id, "name": sub_node.name, "level": "1"},
        {"id": cid, "name": label, "level": "2"},
    ]


def curated_catalogue_for_planner() -> list[dict[str, Any]]:
    """Compact 3-level concept catalogue passed into Sarvam 105B during task decomposition."""
    catalogue: list[dict[str, Any]] = []
    for dom_id in DOMAIN_IDS:
        dom = CONCEPT_NODES[dom_id]
        subtopics: list[dict[str, Any]] = []
        for sub_id in CHILDREN_MAP[dom_id]:
            sub = CONCEPT_NODES[sub_id]
            subtopics.append(
                {
                    "id": sub.id,
                    "name": sub.name,
                    "concepts": [
                        {"id": cid, "name": CONCEPT_NODES[cid].name}
                        for cid in CHILDREN_MAP[sub_id]
                    ],
                }
            )
        catalogue.append({"id": dom.id, "name": dom.name, "subtopics": subtopics})
    return catalogue


def classify_attribution(
    *,
    mode: str,
    accepted: bool,
    attempt: int,
    ai_explained: bool = False,
    skipped: bool = False,
) -> str:
    """Apply exact Solo / Assisted / AI credit rules.

    - solo:     You Lead mode + correct on 1st try + AI did not explain the concept first.
    - assisted: (Assist mode + correct) OR (You Lead mode + correct on 2nd try after hint),
                provided AI did not have to explain/reveal the concept.
    - ai:       Skipped/ended learning, OR AI had to explain the concept, OR incorrect on 2nd+ try.
    """
    if skipped or ai_explained:
        return ATTRIBUTION_AI

    normalized_mode = (mode or "lead").strip().lower()
    is_assist = normalized_mode in {"assist", "partial_assist"}
    attempt_num = max(1, int(attempt))

    if accepted:
        if not is_assist and attempt_num == 1:
            return ATTRIBUTION_SOLO
        return ATTRIBUTION_ASSISTED

    # Incorrect answer: on 2nd+ try it becomes AI-attributed; on 1st try caller keeps decision open
    # (if persisted directly as a resolved event, an unresolved miss also maps to 'ai').
    return ATTRIBUTION_AI


def _expected_score(player_elo: float, opp_elo: float) -> float:
    return 1.0 / (1.0 + 10.0 ** ((opp_elo - player_elo) / 400.0))


def compute_concept_metrics(logs: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive Elo, confidence, attribution counts, and text estimations from a concept's chronological log.

    `logs` must be ordered oldest-first. Each entry represents one resolved or logged concept interaction.
    """
    if not logs:
        return {
            "elo": DEFAULT_ELO,
            "score": 0.0,
            "confidence": INITIAL_CONFIDENCE,
            "solo_count": 0,
            "assisted_count": 0,
            "ai_count": 0,
            "total_interactions": 0,
            "what_user_knows": "Not enough evidence yet. Complete a task involving this concept to start tracking.",
            "what_user_mistakes": "No recorded mistakes yet.",
            "dominant_attribution": "untested",
            "last_practiced_at": None,
        }

    elo = float(DEFAULT_ELO)
    solo_count = 0
    assisted_count = 0
    ai_count = 0

    numeric_outcomes: list[float] = []
    knows_snippets: list[str] = []
    mistake_snippets: list[str] = []
    last_ts: str | None = None

    for entry in logs:
        attr = str(entry.get("attribution") or ATTRIBUTION_AI).strip().lower()
        mode = str(entry.get("mode") or "lead").strip().lower()
        ts = entry.get("created_at") or entry.get("timestamp")
        if isinstance(ts, str) and ts.strip():
            last_ts = ts.strip()

        # Skip intermediate pending-retry log lines from double-counting Elo/attribution counts,
        # while still capturing their mistake text for qualitative analysis.
        is_pending = bool(entry.get("pending_retry"))
        objective = str(entry.get("objective") or entry.get("component") or "").strip()
        feedback = str(entry.get("feedback") or entry.get("misconception") or "").strip()
        answer_excerpt = str(entry.get("user_answer") or "").strip()

        if is_pending:
            snippet = _clean_snippet(feedback or objective or answer_excerpt)
            if snippet and snippet not in mistake_snippets:
                mistake_snippets.append(snippet)
            continue

        difficulty = 1080.0 if mode == "lead" else 1000.0
        exp = _expected_score(elo, difficulty)

        if attr == ATTRIBUTION_SOLO:
            solo_count += 1
            actual = 1.0
            k_factor = 48.0
            snippet = _clean_snippet(objective or answer_excerpt)
            if snippet and snippet not in knows_snippets:
                knows_snippets.append(snippet)
        elif attr == ATTRIBUTION_ASSISTED:
            assisted_count += 1
            actual = 0.68
            k_factor = 36.0
            snippet = _clean_snippet(objective or answer_excerpt)
            if snippet and snippet not in knows_snippets:
                knows_snippets.append(f"{snippet} (with guidance)")
            if int(entry.get("attempt") or 1) >= 2 and feedback:
                m_snip = _clean_snippet(feedback)
                if m_snip and m_snip not in mistake_snippets:
                    mistake_snippets.append(m_snip)
        else:
            ai_count += 1
            actual = 0.10
            k_factor = 36.0
            m_snip = _clean_snippet(feedback or objective or answer_excerpt)
            if m_snip and m_snip not in mistake_snippets:
                mistake_snippets.append(m_snip)

        elo = max(float(MIN_ELO), min(float(MAX_ELO), elo + k_factor * (actual - exp)))
        numeric_outcomes.append(actual)

    total = solo_count + assisted_count + ai_count
    if total == 0:
        # Only pending-retry logs exist so far -> low confidence, preserve mistake text.
        return {
            "elo": DEFAULT_ELO,
            "score": 0.0,
            "confidence": MIN_ACTIVE_CONFIDENCE,
            "solo_count": 0,
            "assisted_count": 0,
            "ai_count": 0,
            "total_interactions": 0,
            "what_user_knows": "Attempted this concept; awaiting a confirmed correct resolution.",
            "what_user_mistakes": _format_summary_text(
                mistake_snippets,
                empty="No recorded mistakes yet.",
                prefix="Needs work on: ",
            ),
            "dominant_attribution": ATTRIBUTION_AI,
            "last_practiced_at": last_ts,
        }

    # Confidence grows with evidence count and consistency of recent outcomes.
    running_sum = numeric_outcomes[0]
    misses: list[float] = []
    for idx in range(1, len(numeric_outcomes)):
        prior_mean = running_sum / idx
        misses.append(abs(numeric_outcomes[idx] - prior_mean))
        running_sum += numeric_outcomes[idx]
    recent_misses = misses[-5:]
    agreement = 1.0 - (sum(recent_misses) / len(recent_misses)) if recent_misses else 1.0
    raw_conf = (total / (total + 3.5)) * max(0.35, agreement)
    confidence = round(max(MIN_ACTIVE_CONFIDENCE, min(MAX_CONFIDENCE, raw_conf)), 3)

    # 0-100 normalized skill score derived from Elo for compatibility with existing rules.
    score_100 = round(max(0.0, min(100.0, (elo - 650.0) / 8.5)), 1)

    if solo_count >= assisted_count and solo_count >= ai_count and solo_count > 0:
        dominant = ATTRIBUTION_SOLO
    elif assisted_count >= ai_count and assisted_count > 0:
        dominant = ATTRIBUTION_ASSISTED
    else:
        dominant = ATTRIBUTION_AI

    knows_text = _format_summary_text(
        knows_snippets[-4:],
        empty=(
            f"Practiced {total} time(s) mostly with AI support; independent recall not yet confirmed."
            if ai_count > 0
            else "Not enough evidence yet."
        ),
        prefix="Demonstrated understanding of: ",
    )
    mistakes_text = _format_summary_text(
        mistake_snippets[-4:],
        empty="No recurring mistakes logged so far.",
        prefix="Common gaps / mistakes: ",
    )

    return {
        "elo": int(round(elo)),
        "score": score_100,
        "confidence": confidence,
        "solo_count": solo_count,
        "assisted_count": assisted_count,
        "ai_count": ai_count,
        "total_interactions": total,
        "what_user_knows": knows_text,
        "what_user_mistakes": mistakes_text,
        "dominant_attribution": dominant,
        "last_practiced_at": last_ts,
    }


def _clean_snippet(text: str, max_len: int = 120) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip()).strip(" .;,")
    if not clean:
        return ""
    if len(clean) > max_len:
        clean = clean[: max_len - 1].rstrip() + "…"
    return clean


def _format_summary_text(items: list[str], *, empty: str, prefix: str) -> str:
    if not items:
        return empty
    return prefix + "; ".join(items) + "."


def build_knowledge_graph_payload(
    concept_logs_by_id: dict[str, list[dict[str, Any]]],
    custom_concepts: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the full 3-level Knowledge Graph JSON payload (nodes, edges, hierarchy, rollups).

    - Level 2 (Leaf concepts): metrics computed directly from each concept's interaction log.
    - Level 1 (Subtopics): rolled up from their Level 2 children (plus any direct subtopic logs).
    - Level 0 (Domains): rolled up from their Level 1 subtopics (plus any direct domain logs).
    """
    custom_map = custom_concepts or {}

    # Normalize logs by resolved concept id.
    logs_by_node: dict[str, list[dict[str, Any]]] = {}
    for raw_cid, entries in (concept_logs_by_id or {}).items():
        cid = resolve_concept_id(raw_cid)
        logs_by_node.setdefault(cid, []).extend(entries)

    # Sort each concept's logs chronologically by created_at / id.
    for cid in logs_by_node:
        logs_by_node[cid].sort(key=lambda e: (str(e.get("created_at") or e.get("timestamp") or ""), int(e.get("id") or 0)))

    # Copy children map so we can attach dynamic Level-2 concepts cleanly (max depth 3).
    children_map: dict[str, list[str]] = {k: list(v) for k, v in CHILDREN_MAP.items()}
    node_defs: dict[str, ConceptNodeDef] = dict(CONCEPT_NODES)

    all_dynamic_ids = set(logs_by_node.keys()) | set(custom_map.keys())
    for cid in sorted(all_dynamic_ids):
        if cid in node_defs:
            continue
        meta = custom_map.get(cid) or {}
        name = str(meta.get("name") or cid.replace("_", " ").title())
        desc = str(meta.get("description") or f"Task-discovered concept: {name}.")
        parent_sub = str(meta.get("parent_id") or infer_parent_subtopic(cid, name, desc))
        if parent_sub not in node_defs or node_defs[parent_sub].level != 1:
            parent_sub = "system_architecture"
        dom_id = node_defs[parent_sub].domain_id
        node_defs[cid] = ConceptNodeDef(
            id=cid,
            name=name,
            level=2,
            parent_id=parent_sub,
            domain_id=dom_id,
            description=desc,
        )
        children_map[parent_sub].append(cid)
        children_map[cid] = []

    # 1. Compute metrics for all Level-2 leaf nodes first.
    node_payloads: dict[str, dict[str, Any]] = {}
    for nid, ndef in node_defs.items():
        if ndef.level != 2:
            continue
        logs = logs_by_node.get(nid, [])
        metrics = compute_concept_metrics(logs)
        node_payloads[nid] = {
            "id": ndef.id,
            "name": ndef.name,
            "level": 2,
            "parent_id": ndef.parent_id,
            "domain_id": ndef.domain_id,
            "description": ndef.description,
            "path": get_concept_path(ndef.id, custom_map),
            "children": [],
            **metrics,
            "recent_logs": logs[-12:][::-1],
        }

    def _rollup_parent(ndef: ConceptNodeDef, child_ids: list[str]) -> dict[str, Any]:
        direct_logs = logs_by_node.get(ndef.id, [])
        direct_metrics = compute_concept_metrics(direct_logs) if direct_logs else None
        active_children = [node_payloads[c] for c in child_ids if node_payloads[c]["total_interactions"] > 0]

        solo = sum(node_payloads[c]["solo_count"] for c in child_ids) + (direct_metrics["solo_count"] if direct_metrics else 0)
        assisted = sum(node_payloads[c]["assisted_count"] for c in child_ids) + (direct_metrics["assisted_count"] if direct_metrics else 0)
        ai = sum(node_payloads[c]["ai_count"] for c in child_ids) + (direct_metrics["ai_count"] if direct_metrics else 0)
        total = solo + assisted + ai

        weighted_elo_num = 0.0
        weighted_elo_den = 0.0
        for child in active_children:
            w = max(1, child["total_interactions"])
            weighted_elo_num += child["elo"] * w
            weighted_elo_den += w
        if direct_metrics and direct_metrics["total_interactions"] > 0:
            w = direct_metrics["total_interactions"]
            weighted_elo_num += direct_metrics["elo"] * w
            weighted_elo_den += w

        elo = int(round(weighted_elo_num / weighted_elo_den)) if weighted_elo_den > 0 else DEFAULT_ELO

        # Parent confidence reflects both child confidence and breadth across children.
        if total == 0:
            confidence = 0.0
        else:
            child_confs = [node_payloads[c]["confidence"] for c in child_ids]
            avg_child_conf = sum(child_confs) / max(1, len(child_confs))
            active_conf = sum(c["confidence"] for c in active_children) / max(1, len(active_children)) if active_children else (direct_metrics["confidence"] if direct_metrics else 0.2)
            # Blend active mastery confidence with breadth coverage so parents look brighter as more children are explored.
            confidence = round(min(MAX_CONFIDENCE, max(MIN_ACTIVE_CONFIDENCE, 0.55 * active_conf + 0.45 * avg_child_conf)), 3)

        score_100 = round(max(0.0, min(100.0, (elo - 650.0) / 8.5)), 1) if total > 0 else 0.0

        if total == 0:
            dominant = "untested"
        elif solo >= assisted and solo >= ai and solo > 0:
            dominant = ATTRIBUTION_SOLO
        elif assisted >= ai and assisted > 0:
            dominant = ATTRIBUTION_ASSISTED
        else:
            dominant = ATTRIBUTION_AI

        knows_parts = [
            f"{c['name']} (Elo {c['elo']})"
            for c in sorted(active_children, key=lambda item: item["elo"], reverse=True)[:4]
            if c["solo_count"] + c["assisted_count"] > 0
        ]
        mistake_parts = [
            f"{c['name']} ({c['ai_count']} AI-assisted)"
            for c in sorted(active_children, key=lambda item: item["ai_count"], reverse=True)[:3]
            if c["ai_count"] > 0
        ]
        what_knows = (
            f"Active strength in: {', '.join(knows_parts)}."
            if knows_parts
            else (direct_metrics["what_user_knows"] if direct_metrics else f"No verified interactions yet in {ndef.name}.")
        )
        what_mistakes = (
            f"Needs practice in: {', '.join(mistake_parts)}."
            if mistake_parts
            else (direct_metrics["what_user_mistakes"] if direct_metrics else "No recurring mistakes logged.")
        )

        # Collect most recent logs across direct + children.
        combined_logs = list(direct_logs)
        for c in child_ids:
            combined_logs.extend(node_payloads[c].get("recent_logs") or [])
        combined_logs.sort(key=lambda e: str(e.get("created_at") or e.get("timestamp") or ""), reverse=True)
        last_ts = str(combined_logs[0].get("created_at") or combined_logs[0].get("timestamp")) if combined_logs else None

        return {
            "id": ndef.id,
            "name": ndef.name,
            "level": ndef.level,
            "parent_id": ndef.parent_id,
            "domain_id": ndef.domain_id,
            "description": ndef.description,
            "path": get_concept_path(ndef.id, custom_map),
            "children": list(child_ids),
            "elo": elo,
            "score": score_100,
            "confidence": confidence,
            "solo_count": solo,
            "assisted_count": assisted,
            "ai_count": ai,
            "total_interactions": total,
            "what_user_knows": what_knows,
            "what_user_mistakes": what_mistakes,
            "dominant_attribution": dominant,
            "last_practiced_at": last_ts,
            "recent_logs": combined_logs[:10],
        }

    # 2. Roll up Level-1 subtopics.
    for nid, ndef in node_defs.items():
        if ndef.level == 1:
            node_payloads[nid] = _rollup_parent(ndef, children_map.get(nid, []))

    # 3. Roll up Level-0 central domains.
    for dom_id in DOMAIN_IDS:
        node_payloads[dom_id] = _rollup_parent(node_defs[dom_id], children_map.get(dom_id, []))

    # Build clean edge list (parent -> child).
    edges: list[dict[str, Any]] = []
    for parent_id, child_ids in children_map.items():
        for cid in child_ids:
            edges.append(
                {
                    "source": parent_id,
                    "target": cid,
                    "level": node_defs[cid].level,
                    "domain_id": node_defs[cid].domain_id,
                }
            )

    nodes_list = sorted(node_payloads.values(), key=lambda item: (item["level"], item["domain_id"], item["name"]))
    total_solo = sum(node_payloads[d]["solo_count"] for d in DOMAIN_IDS)
    total_assisted = sum(node_payloads[d]["assisted_count"] for d in DOMAIN_IDS)
    total_ai = sum(node_payloads[d]["ai_count"] for d in DOMAIN_IDS)
    active_leaves = [n for n in nodes_list if n["level"] == 2 and n["total_interactions"] > 0]

    return {
        "max_depth": 3,
        "domains": DOMAIN_IDS,
        "nodes": nodes_list,
        "edges": edges,
        "summary": {
            "total_nodes": len(nodes_list),
            "domain_count": len(DOMAIN_IDS),
            "active_concepts": len(active_leaves),
            "solo_count": total_solo,
            "assisted_count": total_assisted,
            "ai_count": total_ai,
            "total_interactions": total_solo + total_assisted + total_ai,
            "average_elo": (
                int(round(sum(n["elo"] for n in active_leaves) / len(active_leaves)))
                if active_leaves
                else DEFAULT_ELO
            ),
        },
    }
