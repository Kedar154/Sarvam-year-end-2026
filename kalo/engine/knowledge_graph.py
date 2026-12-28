"""3-level Skill Knowledge Graph, per-concept interaction logs, Elo, and attribution engine.

Hierarchy (strictly max depth 3):
  Level 0: Central Domain (14 Post-AI & core production engineering domains)
  Level 1: Subtopic (52 subtopics across those domains)
  Level 2: Leaf Concept (156 curated production-grade concepts + dynamic task concepts attached at Level 2)

For each concept, Kalo maintains a chronological interaction log and derives:
  - what_user_knows: text estimation derived from verified correct answers
  - what_user_mistakes: text estimation derived from mistakes, retries, and AI explanations
  - confidence: numerical confidence score [0.0, 0.98] in our estimation
  - attribution counts: solo, assisted, ai
  - elo: chess-style Elo rating (600-1800, baseline 1000) used to size nodes in the graph UI

Exact attribution rules:
  - solo:     You Lead mode + correct on 1st try (without prior AI explanation)
  - assisted: (Assist mode + correct) OR (You Lead mode + correct on 2nd try after hint)
  - ai:       (Assist or You Lead + incorrect on 2nd try) OR (AI had to explain the concept) OR (skipped)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

ATTRIBUTION_SOLO = "solo"
ATTRIBUTION_ASSISTED = "assisted"
ATTRIBUTION_EXPOSURE = "exposure"
ATTRIBUTION_AI = "ai"
VALID_ATTRIBUTIONS = {ATTRIBUTION_SOLO, ATTRIBUTION_ASSISTED, ATTRIBUTION_EXPOSURE, ATTRIBUTION_AI}

ASSISTANCE_NONE = "none"
ASSISTANCE_HINT = "hint"
ASSISTANCE_EXPLANATION = "explanation"
ASSISTANCE_AI_RESOLVED = "ai_resolved"
VALID_ASSISTANCE_LEVELS = {
    ASSISTANCE_NONE,
    ASSISTANCE_HINT,
    ASSISTANCE_EXPLANATION,
    ASSISTANCE_AI_RESOLVED,
}

DEFAULT_ELO = 1000
MIN_ELO = 600
MAX_ELO = 1800
INITIAL_CONFIDENCE = 0.0
MIN_ACTIVE_CONFIDENCE = 0.22
MAX_CONFIDENCE = 0.98
SYNTHESIS_VALIDATOR_VERSION = "v2-claims"


@dataclass(frozen=True)
class ConceptNodeDef:
    id: str
    name: str
    level: int  # 0 = Domain, 1 = Subtopic, 2 = Concept
    parent_id: str | None
    domain_id: str
    description: str


# Curated 3-level taxonomy: 14 Central Domains -> 52 Subtopics -> 156 Concepts (max depth = 3).
# Covers all 2026 Post-AI Engineering Tracks (roadmap.sh) plus core production engineering foundations.
_RAW_TAXONOMY: tuple[dict[str, Any], ...] = (
    # ------------------------------------------------------------------
    # 1. AI Engineering (AI Engineer + AI Product Builders)
    # ------------------------------------------------------------------
    {
        "id": "ai_engineering",
        "name": "AI Engineering",
        "description": "Building production user-facing applications with LLMs, RAG, evals, observability, and AI UX.",
        "children": [
            {
                "id": "ai_foundations",
                "name": "AI Foundations & Models",
                "description": "Role boundaries, LLM APIs, tokens, structured outputs, and model trade-offs.",
                "children": [
                    ("ai_role_model_selection", "Model Selection & Open vs Closed", "Choosing open-weight vs frontier models by latency, cost, privacy, and capability."),
                    ("llm_apis_structured_outputs", "LLM APIs & Structured Outputs", "JSON schemas, strict tool/output contracts, retries, and token accounting."),
                    ("token_cost_economics", "Token Economics & Rate Budgets", "Prompt caching, token budgeting, fallback routing, and cost control."),
                ],
            },
            {
                "id": "rag_retrieval",
                "name": "RAG & Retrieval",
                "description": "Chunking, embeddings, vector databases, hybrid search, and reranking.",
                "children": [
                    ("chunking_embeddings", "Chunking & Embeddings", "Semantic/structural chunking, overlap tuning, and embedding model selection."),
                    ("rag_hybrid_search", "Vector DBs & Hybrid Search", "Combining dense vector similarity with BM25 lexical search and metadata filters."),
                    ("reranking_rag_vs_ft", "Reranking & RAG vs Fine-Tuning", "Cross-encoder reranking and deciding between retrieval, prompting, and fine-tuning."),
                ],
            },
            {
                "id": "ai_evaluation",
                "name": "AI Evaluation & Evals",
                "description": "Golden datasets, heuristics, LLM-as-a-Judge, rubrics, and automated regressions.",
                "children": [
                    ("golden_datasets_heuristics", "Golden Datasets & Heuristics", "Curating representative eval sets, deterministic assertions, and edge-case coverage."),
                    ("llm_as_judge_rubrics", "LLM-as-a-Judge & Rubrics", "Single-output, pairwise, and reference-based scoring for groundedness and faithfulness."),
                    ("eval_regression_ci", "Automated Eval Regressions", "Gating prompt and model changes on reproducible accuracy, safety, and latency evals."),
                ],
            },
            {
                "id": "ai_observability",
                "name": "AI Observability & Tracing",
                "description": "OpenTelemetry/OpenInference tracing, span tagging, alerts, and drift detection.",
                "children": [
                    ("otel_openinference_tracing", "OpenTelemetry & Span Tracing", "Instrumenting prompts, model versions, tool spans, and end-to-end traces."),
                    ("token_latency_drift_alerts", "Cost, Latency & Drift Alerts", "Detecting token spikes, quality regressions, and output distribution drift."),
                    ("agent_waterfall_replay", "Agent Waterfall & Replay", "Debugging multi-step tool failures with deterministic trace replay."),
                ],
            },
            {
                "id": "ai_product_ux",
                "name": "AI Product & UX Patterns",
                "description": "Rapid AI prototyping, non-deterministic UX, and eval-driven iteration.",
                "children": [
                    ("rapid_ai_prototyping", "Rapid AI Prototyping", "Validating AI feasibility quickly before investing in heavy infrastructure."),
                    ("nondeterministic_ux", "Non-Deterministic UX Patterns", "Streaming previews, editable outputs, uncertainty cues, and graceful human overrides."),
                    ("eval_driven_iteration", "Eval-Driven Product Iteration", "Turning real user corrections and failure logs into targeted product improvements."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 2. AI Agents
    # ------------------------------------------------------------------
    {
        "id": "ai_agents",
        "name": "AI Agents",
        "description": "Tool-calling loops, MCP, memory, multi-agent orchestration, gateways, and sandboxing.",
        "children": [
            {
                "id": "agent_loops_tools",
                "name": "Core Loops & Tool Use",
                "description": "Plan-act-observe loops, tool interfaces, code/DB/API execution.",
                "children": [
                    ("plan_act_observe_loops", "Plan-Act-Observe Loops", "Designing bounded reasoning loops, stop conditions, and error recovery."),
                    ("tool_schemas_descriptions", "Tool Schemas & Descriptions", "Writing unambiguous tool contracts and parameter specs so models pick reliably."),
                    ("execution_sandboxing", "Execution Sandboxing", "Isolating bash, code, DB, and web tool calls with least-privilege permissions."),
                ],
            },
            {
                "id": "mcp_protocols",
                "name": "Protocols & Extensions (MCP)",
                "description": "Model Context Protocol servers/clients, security, and reusable skills.",
                "children": [
                    ("mcp_servers_clients", "MCP Servers & Clients", "Exposing tools, resources, and prompts over standard Model Context Protocol."),
                    ("mcp_security_auth", "MCP Security & Permissions", "Preventing tool poisoning, scoping write tokens, and enforcing approval gates."),
                    ("reusable_agent_skills", "Reusable Agent Skills", "Packaging domain procedures and workflows cleanly for progressive disclosure."),
                ],
            },
            {
                "id": "agent_memory",
                "name": "Memory & State Management",
                "description": "Short-term working state, persistent memory stores, and context compaction.",
                "children": [
                    ("working_memory_state", "Short-Term Working State", "Persisting checkpoints, step state, and idempotent turn progress."),
                    ("persistent_memory_stores", "Persistent Memory Stores", "Separating episodic logs, semantic user profiles, and retrieval hygiene."),
                    ("context_compaction", "Context Compaction", "Summarizing long trajectories without losing critical constraints or decisions."),
                ],
            },
            {
                "id": "multi_agent_systems",
                "name": "Multi-Agent Architectures",
                "description": "Orchestrator-worker patterns, delegation, parallel and async subagents.",
                "children": [
                    ("orchestrator_worker_patterns", "Orchestrator & Worker Patterns", "Decomposing complex workflows with clear ownership and verification gates."),
                    ("parallel_subagents", "Parallel Subagent Delegation", "Fanning out independent research/coding slices safely and merging results."),
                    ("async_background_agents", "Async & Background Agents", "Event-driven wakeups, durable queues, and human-in-the-loop checkpoints."),
                ],
            },
            {
                "id": "agent_infrastructure",
                "name": "Agent Infrastructure & Gateways",
                "description": "LLM gateways, loop detection, runtime guardrails, and reliability.",
                "children": [
                    ("llm_gateways_routing", "LLM Gateways & Routing", "Multi-provider routing (LiteLLM/OpenRouter), fallbacks, and unified telemetry."),
                    ("loop_detection_budgets", "Loop Detection & Budgets", "Catching runaway tool loops, max-turn caps, and credit/latency circuit breakers."),
                    ("runtime_agent_guardrails", "Runtime Guardrails & Approvals", "Deterministic policy enforcement before irreversible or production actions."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 3. Prompt & Context Engineering
    # ------------------------------------------------------------------
    {
        "id": "prompt_context",
        "name": "Prompt & Context Engineering",
        "description": "Context layers, just-in-time retrieval, subagent briefing, and robustness.",
        "children": [
            {
                "id": "prompt_fundamentals",
                "name": "Prompt & Model Fundamentals",
                "description": "Prompt vs context engineering, context windows, hallucinations, model differences.",
                "children": [
                    ("prompt_vs_context_eng", "Prompt vs Context Engineering", "Moving from single-turn wording tricks to holistic system context curation."),
                    ("context_windows_hallucinations", "Context Windows & Hallucinations", "Understanding attention limits, grounding constraints, and citation checks."),
                    ("model_behavior_differences", "Cross-Model Behavioral Tuning", "Adapting instructions across reasoning models, fast models, and classifiers."),
                ],
            },
            {
                "id": "context_design",
                "name": "Context Architecture & Retrieval",
                "description": "Prompt layers, just-in-time retrieval, agentic search, and context rot.",
                "children": [
                    ("prompt_context_layers", "Layered Context Architecture", "Separating system rules, task state, retrieved evidence, and untrusted user data."),
                    ("jit_agentic_retrieval", "Just-in-Time Agentic Search", "Fetching exact files, docs, or rows on demand instead of stuffing prompts."),
                    ("context_rot_management", "Preventing Context Rot & Overflow", "Pruning stale tool outputs, deduplicating facts, and keeping signal dense."),
                ],
            },
            {
                "id": "multi_agent_context",
                "name": "Multi-Agent Context Design",
                "description": "Briefing subagents, isolating context per subtask, and handoff schemas.",
                "children": [
                    ("subagent_briefing_isolation", "Subagent Briefing & Isolation", "Giving each worker minimal, exact scope so unrelated context never pollutes it."),
                    ("handoff_state_schemas", "Handoff Summaries & Schemas", "Structured JSON/markdown handoffs that preserve constraints across agents."),
                    ("long_context_processing", "Long-Context Strategies", "Map-reduce, hierarchical indexing, and needle-in-haystack verification."),
                ],
            },
            {
                "id": "prompt_robustness",
                "name": "Schema & Edge-Case Robustness",
                "description": "Output schema enforcement, edge-case testing, and graceful fallbacks.",
                "children": [
                    ("output_schema_enforcement", "Output Schema Enforcement", "Validating model outputs with Pydantic/JSON Schema and bounded retries."),
                    ("prompt_edge_case_testing", "Prompt Edge-Case Testing", "Testing ambiguous inputs, empty data, multilingual text, and conflicting rules."),
                    ("deterministic_fallback_design", "Fail-Soft & Fallback Policies", "Ensuring bad model outputs degrade cleanly without corrupting app state."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 4. Inference Engineering
    # ------------------------------------------------------------------
    {
        "id": "inference_engineering",
        "name": "Inference Engineering",
        "description": "Optimizing LLM and diffusion serving, latency, throughput, KV cache, and GPU systems.",
        "children": [
            {
                "id": "inference_metrics",
                "name": "Performance Metrics & SLAs",
                "description": "TTFT, ITL, TPS, tail latency percentiles, throughput, and RTF.",
                "children": [
                    ("ttft_itl_tps_metrics", "TTFT, ITL & Tokens/sec (TPS)", "Measuring Time to First Token, Inter-Token Latency, and generation speed."),
                    ("latency_throughput_tails", "Latency vs Throughput & P99", "Balancing batching efficiency against p95/p99 tail latency SLOs."),
                    ("rtf_multimodal_metrics", "Real-Time Factor & Streaming", "Evaluating speech, audio, and diffusion serving responsiveness."),
                ],
            },
            {
                "id": "serving_mechanics",
                "name": "Architecture & Serving Mechanics",
                "description": "Prefill vs decode, KV cache, MoE, quantization, and diffusion serving.",
                "children": [
                    ("prefill_vs_decode", "Prefill vs Decode Phases", "Compute-bound prompt processing vs memory-bandwidth-bound token generation."),
                    ("kv_cache_management", "KV Cache & PagedAttention", "Managing KV memory footprint, prefix caching, eviction, and fragmentation."),
                    ("moe_quantization_speculative", "MoE, Quantization & Speculative", "Mixture of Experts routing, FP8/INT4 quantization, and speculative decoding."),
                ],
            },
            {
                "id": "model_serving_strategy",
                "name": "Serving & Model Strategy",
                "description": "Online vs offline, async inference, shared vs dedicated, distillation.",
                "children": [
                    ("online_offline_async_inf", "Online, Offline & Async Inference", "Choosing interactive streaming vs batch queues for throughput and cost."),
                    ("shared_vs_dedicated_serving", "Shared vs Dedicated Serving", "Multi-tenant GPU utilization, autoscaling cold starts, and SLA isolation."),
                    ("distillation_reasoning_models", "Distillation & Reasoning Budgets", "Distilling large models into fast specialists and tuning reasoning tokens."),
                ],
            },
            {
                "id": "gpu_serving_systems",
                "name": "GPU Stack & Serving Systems",
                "description": "CUDA/C++ fundamentals, continuous batching, and K8s model serving.",
                "children": [
                    ("cuda_gpu_fundamentals", "CUDA, C++ & GPU Memory", "VRAM bandwidth, tensor cores, kernel fusion, and host-device transfers."),
                    ("continuous_batching_sched", "Continuous Batching & Scheduling", "Iteration-level scheduling, chunked prefill, and preemption policies."),
                    ("serving_engines_k8s", "Serving Engines & GPU K8s", "Deploying vLLM, TensorRT-LLM, or SGLang with GPU autoscaling in containers."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 5. Machine Learning, Data Science & MLOps
    # ------------------------------------------------------------------
    {
        "id": "machine_learning",
        "name": "Machine Learning & MLOps",
        "description": "Classical ML, deep learning, reinforcement learning, experimentation, and MLOps.",
        "children": [
            {
                "id": "supervised_learning",
                "name": "Classical ML & Validation",
                "description": "Math/stats, regression, trees, regularization, K-Fold/LOOCV, and metrics.",
                "children": [
                    ("feature_preprocessing", "Feature Engineering & Splitting", "Preventing data leakage, scaling, encoding, and K-Fold/LOOCV validation."),
                    ("regression_classification", "Regression, Trees & Regularization", "Linear/logistic models, Ridge/Lasso, gradient-boosted trees, and bias-variance."),
                    ("eval_metrics", "Classification & Ranking Metrics", "Precision, Recall, F1, ROC-AUC, Log Loss, and Confusion Matrix trade-offs."),
                ],
            },
            {
                "id": "neural_networks",
                "name": "Deep Learning & Architectures",
                "description": "MLPs, backprop, activations, loss functions, CNNs, Transformers, PyTorch.",
                "children": [
                    ("backprop_optimization", "MLPs, Backprop & Loss Functions", "Forward/backward pass, activations, optimizers, schedules, and gradient clipping."),
                    ("cnn_vision", "CNNs, Diffusion & Vision Models", "Convolutional inductive bias, encoder-decoder, and multimodal/diffusion workflows."),
                    ("transformers_attention", "Transformers, Attention & Fine-Tuning", "Self-attention, positional encoding, PyTorch training, and LoRA/PEFT tuning."),
                ],
            },
            {
                "id": "reinforcement_learning",
                "name": "Reinforcement Learning",
                "description": "Policy optimization, group-relative rewards, and post-training alignment.",
                "children": [
                    ("grpo", "GRPO (Group Relative Policy Optimization)", "Critic-free group-normalized advantage estimation with direct KL regularization."),
                    ("ppo_policy_gradients", "PPO & Policy Gradients", "Clipped surrogate objectives, actor-critic advantage estimation, and rollout stability."),
                    ("reward_modeling", "RLHF, DPO & Reward Modeling", "Preference datasets, verifiable rewards, and preventing reward hacking."),
                ],
            },
            {
                "id": "data_science_experimentation",
                "name": "Data Science & Experimentation",
                "description": "Statistics, A/B testing, causal inference, and predictive analytics.",
                "children": [
                    ("ab_testing_experimentation", "A/B Testing & Experiment Design", "Power analysis, randomization units, p-hacking prevention, and guardrail metrics."),
                    ("statistical_causal_inference", "Statistics & Causal Inference", "Confidence intervals, Bayesian vs frequentist methods, and confounding control."),
                    ("analytics_product_metrics", "Predictive Analytics & Metrics", "Defining north-star metrics, cohort retention, and diagnosing metric regressions."),
                ],
            },
            {
                "id": "mlops_production",
                "name": "MLOps & Production ML",
                "description": "Data/model versioning, orchestration, IaC, CI/CD, monitoring, and Edge AI.",
                "children": [
                    ("model_versioning_mlflow", "Data & Model Versioning (DVC/MLflow)", "Reproducible datasets, experiment tracking, model registries, and lineage."),
                    ("ml_orchestration_kubeflow", "Workflow Orchestration (Kubeflow)", "Automated training/retraining DAGs, feature stores, and shadow deployments."),
                    ("ml_monitoring_edge", "Model Drift Monitoring & Edge AI", "Production telemetry (Prometheus/Grafana), data drift alerts, and on-device models."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 6. AI Coding Harnesses
    # ------------------------------------------------------------------
    {
        "id": "coding_harnesses",
        "name": "AI Coding Harnesses",
        "description": "Terminal/cloud coding agents, rules, hooks, subagents, and spec-driven delivery.",
        "children": [
            {
                "id": "harness_workflows",
                "name": "Core Agentic Coding Workflows",
                "description": "Terminal vs cloud delegation, diff review, refactoring, and model choice.",
                "children": [
                    ("terminal_cloud_delegation", "Terminal vs Cloud Delegation", "Choosing interactive local sessions vs asynchronous cloud/PR agents."),
                    ("diff_review_refactoring", "Diff Review & Safe Refactoring", "Reviewing agent diffs critically, bisecting bugs, and keeping PRs small."),
                    ("reasoning_effort_selection", "Model & Reasoning Effort Tuning", "Matching model tier and thinking budget to task complexity and speed."),
                ],
            },
            {
                "id": "harness_customization",
                "name": "Customization, Hooks & Scaling",
                "description": "Rules files, permissions, hooks, plugins, skills, and automated CI review.",
                "children": [
                    ("rules_permissions_approvals", "Rules, Permissions & Approvals", "Authoring repo AGENTS/CLAUDE rules and scoping tool approval boundaries."),
                    ("hooks_plugins_skills", "Hooks, Plugins & Custom Skills", "Automating lint/test hooks and bundling reusable team plugins/skills."),
                    ("scheduled_ci_code_review", "Parallel Agents & CI Review", "Running parallel worktree subagents, scheduled jobs, and automated PR reviews."),
                ],
            },
            {
                "id": "harness_discipline",
                "name": "Discipline & Engineering Safety",
                "description": "Spec-Driven Development, secret hygiene, regression checks, and drift control.",
                "children": [
                    ("spec_driven_dev", "Spec-Driven Development (SDD)", "Writing crisp specs, acceptance tests, and interfaces before generating code."),
                    ("harness_secret_hygiene", "Secrets & Prompt Safety", "Keeping API keys out of prompts, logs, repos, and untrusted worktrees."),
                    ("architecture_drift_control", "Preventing Context & Arch Drift", "Verifying invariants and preventing duplicated abstractions across AI sessions."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 7. Forward Deployed Engineering (FDE)
    # ------------------------------------------------------------------
    {
        "id": "forward_deployed",
        "name": "Forward Deployed Engineering",
        "description": "Customer schema audits, core engineering gates, rapid prototyping, and production AI shipping.",
        "children": [
            {
                "id": "fde_core_gates",
                "name": "Core Engineering Gates",
                "description": "DSA, Git/GitHub fluency, Shell/Bash, and clean coding under pressure.",
                "children": [
                    ("dsa_problem_solving", "Data Structures & Algorithms", "Choosing right structures, complexity trade-offs, and debugging tricky edge cases."),
                    ("git_github_workflows", "Git, Branching & PR Fluency", "Clean history, rebasing, conflict resolution, and safe production hotfixes."),
                    ("shell_bash_automation", "Shell, Bash & CLI Fluency", "Fast log inspection, text pipelines, environment debugging, and scripting."),
                ],
            },
            {
                "id": "fde_customer_data",
                "name": "Customer Data & Integration",
                "description": "Auditing messy schemas, legacy connectors, and custom data pipelines.",
                "children": [
                    ("customer_schema_audits", "Customer Data & Schema Audits", "Profiling messy real-world tables, null anomalies, and undocumented business rules."),
                    ("legacy_system_integration", "Legacy System Integration", "Bridging enterprise ERPs, auth boundaries, webhooks, and brittle APIs."),
                    ("customer_eval_alignment", "Customer Eval & KPI Alignment", "Translating vague stakeholder goals into measurable accuracy and ROI rubrics."),
                ],
            },
            {
                "id": "fde_production_delivery",
                "name": "Full-Stack Prototyping & Rollout",
                "description": "Rapid end-to-end delivery under ambiguity and production handoff.",
                "children": [
                    ("ambiguous_end_to_end_delivery", "Shipping Under Ambiguity", "Scoping MVPs tightly, de-risking unknowns fast, and iterating with users live."),
                    ("rapid_fullstack_prototyping", "Rapid Full-Stack Prototyping", "Wiring functional UI, API, DB, and AI workflows cleanly in hours, not weeks."),
                    ("enterprise_rollout_handoff", "Production Rollout & Handoff", "Runbooks, feature flags, security sign-off, and feeding patterns back to core product."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 8. Databases & Data Engineering
    # ------------------------------------------------------------------
    {
        "id": "databases",
        "name": "Databases & Data Engineering",
        "description": "SQL, NoSQL, indexing, caching, migrations, ETL/Reverse ETL, and data governance.",
        "children": [
            {
                "id": "sql_querying",
                "name": "SQL, NoSQL & Query Tuning",
                "description": "Relational modeling, query plans, PostgreSQL, Redis, and MongoDB.",
                "children": [
                    ("joins_aggregations", "Joins & Aggregations", "Correct SQL joins, CTEs, window functions, and fan-out prevention."),
                    ("query_plans", "Query Plans & EXPLAIN", "Reading EXPLAIN ANALYZE to eliminate sequential scans and slow sorts."),
                    ("schema_normalization", "SQL vs NoSQL Data Modeling", "Choosing PostgreSQL, Redis, or MongoDB schemas for access patterns."),
                ],
            },
            {
                "id": "indexing_storage",
                "name": "Indexing, Caching & Scaling",
                "description": "B-Tree/GIN indexes, caching tiers, TTL invalidation, and sharding.",
                "children": [
                    ("btree_gin_indexes", "B-Tree, GIN & Composite Indexes", "Index column ordering, selectivity, covering indexes, and write overhead."),
                    ("caching_ttl", "Caching, TTL & Invalidation", "Cache-aside, write-through, TTL jitter, stampede protection, and Redis eviction."),
                    ("partitioning_sharding", "Partitioning, Sharding & Replicas", "Table partitioning, read replicas, shard keys, and hot-partition mitigation."),
                ],
            },
            {
                "id": "transactions_migrations",
                "name": "Transactions & Migrations",
                "description": "ACID guarantees, MVCC isolation, zero-downtime migrations, and locks.",
                "children": [
                    ("acid_isolation", "ACID & Isolation Levels", "Preventing dirty reads, lost updates, and write skew with MVCC."),
                    ("zero_downtime_migrations", "Zero-Downtime Migrations", "Expand-and-contract rollouts, online indexes, and safe schema backfills."),
                    ("deadlocks_locking", "Locks & Deadlock Avoidance", "Row vs table locks, lock ordering, and retry strategies."),
                ],
            },
            {
                "id": "data_pipelines",
                "name": "Data Engineering & Governance",
                "description": "ETL/Reverse ETL, data quality, warehouses, lineage, and governance.",
                "children": [
                    ("streaming_etl", "ETL, Reverse ETL & Streaming", "Bounded-memory batch/stream pipelines, warehouses, and incremental loads."),
                    ("schema_validation", "Data Quality & Schema Contracts", "Input/schema validation, quarantining bad rows, and idempotent ingestion."),
                    ("data_lineage_governance", "Data Lineage & Governance", "Metadata catalogs, PII masking/tokenization, retention, and auditability."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 9. Backend & APIs
    # ------------------------------------------------------------------
    {
        "id": "backend_apis",
        "name": "Backend & APIs",
        "description": "HTTP/REST/GraphQL, pagination, resilience, rate limiting, and backend performance.",
        "children": [
            {
                "id": "http_rest_design",
                "name": "HTTP, REST & GraphQL Design",
                "description": "Clean API contracts, status codes, pagination, and idempotency.",
                "children": [
                    ("status_codes_errors", "REST, GraphQL & Error Contracts", "Consistent HTTP semantics, GraphQL N+1 prevention, and structured errors."),
                    ("pagination_filtering", "Pagination & Filtering", "Cursor vs offset pagination, deterministic ordering, and query bounds."),
                    ("idempotency_keys", "Idempotency & Safe Retries", "Deduplicating mutations with idempotency keys and request tokens."),
                ],
            },
            {
                "id": "distributed_services",
                "name": "Service Resilience & Integrations",
                "description": "Rate limiting, retries, circuit breakers, and webhook delivery.",
                "children": [
                    ("rate_limiting", "Rate Limiting & Quotas", "Token-bucket/sliding-window throttling per user, IP, and tenant."),
                    ("retries_circuit_breakers", "Retries, Backoff & Circuit Breakers", "Exponential backoff with jitter, timeouts, and failing fast on outages."),
                    ("webhooks_callbacks", "Webhooks & Async Callbacks", "HMAC signature verification, replay protection, and delivery retries."),
                ],
            },
            {
                "id": "backend_parsing_perf",
                "name": "Parsing & Backend Performance",
                "description": "Regex/text parsing, profiling, connection pooling, and resource limits.",
                "children": [
                    ("regex_tokenization", "Regex, Parsing & Text Pipelines", "Safe bounded patterns, preventing ReDoS, and deterministic tokenizers."),
                    ("connection_pooling_perf", "Pooling & Backend Performance", "DB/HTTP connection pools, CPU/memory profiling, and latency budgets."),
                    ("api_versioning_contracts", "API Versioning & Compatibility", "Additive evolution, deprecation headers, and backwards-compatible contracts."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 10. System Design & Architecture
    # ------------------------------------------------------------------
    {
        "id": "systems_concurrency",
        "name": "System Design & Architecture",
        "description": "Distributed reliability, queues, concurrency, load balancing, and design trade-offs.",
        "children": [
            {
                "id": "system_architecture",
                "name": "Distributed System Design",
                "description": "Service boundaries, load balancing, reliability, and design patterns.",
                "children": [
                    ("service_boundaries", "Service Boundaries & Design Patterns", "Clean modular interfaces, cohesion, and knowing monolith vs microservice trade-offs."),
                    ("load_balancing", "Load Balancing & Horizontal Scaling", "Health checks, stateless scaling, sticky sessions, and graceful draining."),
                    ("fault_tolerance", "Fault Tolerance & Consistency", "Graceful degradation, CAP/consistency trade-offs, and multi-AZ failover."),
                ],
            },
            {
                "id": "async_parallelism",
                "name": "Async & Concurrency",
                "description": "Event loops, locks, race conditions, and worker pools.",
                "children": [
                    ("event_loops_async", "Async Event Loops & Non-Blocking I/O", "Avoiding event-loop starvation and handling cancellation/timeouts cleanly."),
                    ("locks_race_conditions", "Locks, Atomics & Race Conditions", "Eliminating check-then-act races with atomic updates and per-key locks."),
                    ("worker_pools", "Worker Pools & Bounded Parallelism", "Semaphores, concurrency limits, and preventing thread/task exhaustion."),
                ],
            },
            {
                "id": "queues_workers",
                "name": "Queues & Event-Driven Systems",
                "description": "Background jobs, dead-letter queues, backpressure, and outbox patterns.",
                "children": [
                    ("background_jobs", "Background Jobs & Event Queues", "Decoupling slow work via brokers, idempotent consumers, and visibility timeouts."),
                    ("dead_letter_queues", "Dead-Letter Queues & Outbox", "Capturing poison messages safely and guaranteeing transactional event publishing."),
                    ("backpressure_batching", "Backpressure & Micro-Batching", "Protecting downstream services from traffic bursts with bounded queues."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 11. Cybersecurity & AI Red Teaming
    # ------------------------------------------------------------------
    {
        "id": "cybersecurity",
        "name": "Cybersecurity & AI Red Teaming",
        "description": "AppSec, IAM, API security, threat modeling, and adversarial AI safety.",
        "children": [
            {
                "id": "auth_access",
                "name": "IAM, Auth & Access Control",
                "description": "OAuth/JWT, RBAC, session hardening, and agent identity scopes.",
                "children": [
                    ("oauth_jwt", "OAuth2, OIDC & JWT Security", "Token signature validation, expiry, audience checks, and safe refresh flows."),
                    ("rbac_permissions", "IAM, RBAC & Least Privilege", "Tenant isolation, object-level ownership checks, and scoped agent permissions."),
                    ("session_hardening", "Session & Cookie Hardening", "HttpOnly/Secure/SameSite flags, session rotation, and revocation."),
                ],
            },
            {
                "id": "app_security",
                "name": "AppSec & API Threat Modeling",
                "description": "OWASP Top 10, injection defense, XSS/CSRF/CORS, and API abuse.",
                "children": [
                    ("injection_defense", "SQL, Command & SSRF Defense", "Parameterized queries, strict allowlists, and blocking unsafe outbound requests."),
                    ("xss_csrf_cors", "XSS, CSRF & CORS Hardening", "Safe DOM rendering, CSP headers, CSRF tokens, and strict origin policies."),
                    ("rate_abuse_defense", "API Threat Modeling & Abuse", "STRIDE threat modeling, anti-enumeration, and brute-force mitigation."),
                ],
            },
            {
                "id": "secrets_crypto",
                "name": "Cryptography, Secrets & Data Safety",
                "description": "Password hashing, encryption/tokenization, TLS, and secrets hygiene.",
                "children": [
                    ("password_hashing", "Password Hashing & Encryption", "Argon2/bcrypt hashing, AES-GCM encryption at rest, and key rotation."),
                    ("secrets_management", "Secrets Management & Hygiene", "Vaults/env isolation, preventing leaks in git/logs/clients, and rotation."),
                    ("tls_signing", "TLS, HMAC & Network Security", "Transport security, request signing, mTLS, and network segmentation."),
                ],
            },
            {
                "id": "ai_red_teaming",
                "name": "AI Red Teaming & Agent Safety",
                "description": "Adversarial testing, prompt injection, jailbreaks, and runtime AI safety.",
                "children": [
                    ("prompt_injection_defense", "Direct & Indirect Prompt Injection", "Separating untrusted retrieved content from instructions and preventing data exfil."),
                    ("jailbreak_adversarial_testing", "Jailbreaks & Adversarial Evals", "Red-teaming system prompts, safety boundaries, and automated attack suites."),
                    ("agent_permission_boundaries", "Agent Exfiltration & Tool Safety", "Blocking unauthorized tool escalation, secret leakage, and destructive actions."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 12. DevOps, Cloud & Testing
    # ------------------------------------------------------------------
    {
        "id": "devops_testing",
        "name": "DevOps, Cloud & Testing",
        "description": "Linux, Docker, Kubernetes, Terraform, CI/CD, observability, and automated testing.",
        "children": [
            {
                "id": "automated_testing",
                "name": "Automated Testing & Verification",
                "description": "Unit, integration, contract, and deterministic test design.",
                "children": [
                    ("unit_mocking", "Unit Tests & Mocking", "Isolating external APIs and asserting edge-case invariants cleanly."),
                    ("integration_contracts", "Integration & E2E Contracts", "Verifying full request lifecycles, DB transactions, and state transitions."),
                    ("deterministic_clocks", "Deterministic Time & State", "Injecting fake clocks/seeds to eliminate flaky tests."),
                ],
            },
            {
                "id": "ci_cd_deployment",
                "name": "Containers, Cloud & IaC",
                "description": "Linux, Docker, Kubernetes, AWS/Cloudflare, Terraform, and CI/CD.",
                "children": [
                    ("docker_containers", "Linux, Docker & Kubernetes", "Multi-stage containers, K8s pods/probes, volumes, and least-privilege images."),
                    ("github_actions_ci", "CI/CD Pipelines & Rollouts", "GitHub Actions/GitLab CI gates, canary deploys, and automated rollbacks."),
                    ("env_configuration", "Terraform, Ansible & Cloud Infra", "Infrastructure as Code (AWS/Cloudflare), env validation, and dependency pinning."),
                ],
            },
            {
                "id": "observability_debugging",
                "name": "Observability & Debugging",
                "description": "Prometheus, Grafana, tracing, structured logging, and incident recovery.",
                "children": [
                    ("root_cause_tracing", "Root Cause Analysis & Tracing", "Distributed traces, minimal reproductions, and bisecting production regressions."),
                    ("structured_logging", "Prometheus, Grafana & Logs", "RED/USE metrics, dashboards, alerting SLOs, and PII-safe structured logs."),
                    ("error_recovery", "Error Handling & Incident Recovery", "Actionable errors, runbooks, circuit breaking, and post-mortem guardrails."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 13. Frontend & UI Engineering
    # ------------------------------------------------------------------
    {
        "id": "frontend_ui",
        "name": "Frontend & UI Engineering",
        "description": "Client state management, responsive layouts, accessibility, and browser APIs.",
        "children": [
            {
                "id": "state_architecture",
                "name": "Frontend State & Streaming UI",
                "description": "Single source of truth, forms, optimistic updates, and live streams.",
                "children": [
                    ("client_state_sync", "Client State & Server Sync", "Preventing stale closures, polling races, and out-of-order responses."),
                    ("form_validation_ux", "Forms, Validation & Streaming UX", "Accessible validation, SSE/streaming token rendering, and retry states."),
                    ("optimistic_updates", "Optimistic UI & Rollback", "Fast perceived latency with clean rollback on server failure."),
                ],
            },
            {
                "id": "layout_rendering",
                "name": "CSS & Accessibility",
                "description": "Responsive layouts, visual hierarchy, and inclusive controls.",
                "children": [
                    ("css_grid_flexbox", "CSS Grid, Flexbox & Tokens", "Predictable alignment, wrapping, and consistent design token usage."),
                    ("responsive_design", "Responsive Mobile Design", "Working cleanly from 360px phones to wide desktop displays."),
                    ("accessibility_a11y", "Keyboard & Screen Readers", "ARIA roles, focus management, contrast, and reduced-motion support."),
                ],
            },
            {
                "id": "browser_performance",
                "name": "Browser APIs & Performance",
                "description": "Audio/media capture, DOM efficiency, Web Vitals, and storage.",
                "children": [
                    ("media_capture_apis", "MediaRecorder & Audio APIs", "Cross-browser MIME negotiation, mic stream cleanup, and clip timers."),
                    ("dom_rendering", "DOM Efficiency & Web Vitals", "Avoiding full-tree DOM wipes, layout thrashing, and main-thread jank."),
                    ("bundle_caching", "Bundles, Storage & Asset Caching", "Code splitting, safe session/local storage, and object URL cleanup."),
                ],
            },
        ],
    },
    # ------------------------------------------------------------------
    # 14. Blockchain & Web3
    # ------------------------------------------------------------------
    {
        "id": "blockchain",
        "name": "Blockchain & Web3",
        "description": "Smart contract security, consensus protocols, and Web3 infrastructure.",
        "children": [
            {
                "id": "smart_contracts",
                "name": "Smart Contracts",
                "description": "EVM execution, reentrancy safety, gas efficiency, and standards.",
                "children": [
                    ("reentrancy_safety", "Reentrancy & Checks-Effects", "Updating state before external calls and applying reentrancy guards."),
                    ("gas_optimization", "Gas Optimization & Storage", "Packing storage slots, calldata vs memory, and avoiding unbounded loops."),
                    ("token_standards", "Token Standards (ERC-20/721)", "Safe transfer hooks, approval races, and invariant testing."),
                ],
            },
            {
                "id": "consensus_protocols",
                "name": "Consensus & Protocols",
                "description": "Fault-tolerant agreement, finality, and cryptographic proofs.",
                "children": [
                    ("consensus_finality", "Consensus & Finality", "PoS/BFT safety vs liveness trade-offs and fork-choice rules."),
                    ("merkle_proofs", "Merkle Trees & State Proofs", "Efficient inclusion proofs, sparse trees, and light-client verification."),
                    ("staking_economics", "Cryptoeconomics & Slashing", "Incentive alignment, MEV mitigation, and validator slashing."),
                ],
            },
            {
                "id": "web3_infra",
                "name": "Web3 Infrastructure",
                "description": "Wallets, RPC indexing, reorg handling, and L2 rollups.",
                "children": [
                    ("wallet_signing", "Wallet Signatures & Nonces", "EIP-712 typed signing, replay protection, and nonce management."),
                    ("indexing_reorgs", "Indexing & Reorg Handling", "Idempotent event indexers resilient to chain reorganizations."),
                    ("l2_rollups", "L2 Rollups & Bridges", "Optimistic vs ZK rollups, data availability, and cross-chain finality."),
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

# Seamless aliases from legacy 16 flat Kalo skill IDs & common natural aliases to curated graph nodes.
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
    # Post-AI & natural aliases from LLM plans
    "rag": "rag_hybrid_search",
    "vector_db": "rag_hybrid_search",
    "embeddings": "chunking_embeddings",
    "reranking": "reranking_rag_vs_ft",
    "evals": "golden_datasets_heuristics",
    "llm_as_a_judge": "llm_as_judge_rubrics",
    "llm_judge": "llm_as_judge_rubrics",
    "mcp": "mcp_servers_clients",
    "tool_calling": "tool_schemas_descriptions",
    "subagents": "parallel_subagents",
    "multi_agent": "orchestrator_worker_patterns",
    "llm_gateway": "llm_gateways_routing",
    "context_engineering": "prompt_vs_context_eng",
    "prompt_engineering": "prompt_vs_context_eng",
    "prompt_injection": "prompt_injection_defense",
    "jailbreak": "jailbreak_adversarial_testing",
    "red_teaming": "jailbreak_adversarial_testing",
    "kv_cache": "kv_cache_management",
    "ttft": "ttft_itl_tps_metrics",
    "vllm": "serving_engines_k8s",
    "cuda": "cuda_gpu_fundamentals",
    "quantization": "moe_quantization_speculative",
    "mlops": "model_versioning_mlflow",
    "mlflow": "model_versioning_mlflow",
    "dvc": "model_versioning_mlflow",
    "kubeflow": "ml_orchestration_kubeflow",
    "ab_testing": "ab_testing_experimentation",
    "claude_code": "hooks_plugins_skills",
    "codex": "terminal_cloud_delegation",
    "spec_driven_development": "spec_driven_dev",
    "fde": "customer_schema_audits",
    "dsa": "dsa_problem_solving",
    "git": "git_github_workflows",
    "bash": "shell_bash_automation",
    "kubernetes": "docker_containers",
    "terraform": "env_configuration",
    "prometheus": "structured_logging",
    "grafana": "structured_logging",
    "opentelemetry": "otel_openinference_tracing",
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
    ("rag_retrieval", ("rag", "chunk", "embed", "vector", "bm25", "rerank", "retriev", "faiss", "qdrant", "pinecone")),
    ("ai_evaluation", ("eval", "golden", "judge", "rubric", "grounded", "faithful", "benchmark")),
    ("ai_observability", ("otel", "opentelemetry", "openinference", "span", "waterfall", "drift")),
    ("ai_product_ux", ("prototype", "ai_ux", "nondeterministic", "copilot_ux")),
    ("ai_foundations", ("llm_api", "structured_output", "token_budget", "open_weight")),
    ("mcp_protocols", ("mcp", "model_context", "tool_poison")),
    ("agent_memory", ("memory", "compact", "episodic", "working_state")),
    ("multi_agent_systems", ("subagent", "multi_agent", "orchestrat", "delegat", "swarm")),
    ("agent_infrastructure", ("gateway", "litellm", "openrouter", "loop_detect", "guardrail")),
    ("agent_loops_tools", ("tool_call", "agent_loop", "sandbox", "plan_act")),
    ("context_design", ("context_rot", "context_layer", "agentic_search", "jit_retriev")),
    ("multi_agent_context", ("briefing", "handoff", "long_context")),
    ("prompt_robustness", ("schema_enforce", "fallback", "prompt_test")),
    ("prompt_fundamentals", ("prompt", "context_window", "hallucinat")),
    ("inference_metrics", ("ttft", "itl", "tps", "rtf", "tail_latency", "p99")),
    ("serving_mechanics", ("kv_cache", "prefill", "decode", "pagedattention", "moe", "quantiz", "speculative")),
    ("model_serving_strategy", ("distill", "offline_inf", "dedicated_serv", "reasoning_model")),
    ("gpu_serving_systems", ("cuda", "gpu", "vllm", "tensorrt", "sglang", "continuous_batch")),
    ("harness_customization", ("hook", "plugin", "skill_md", "claude_md", "agents_md", "ci_review")),
    ("harness_discipline", ("spec_driven", "sdd", "vibe_cod", "arch_drift")),
    ("harness_workflows", ("claude_code", "codex", "grok_build", "harness", "diff_review")),
    ("fde_core_gates", ("dsa", "algorithm", "leetcode", "git", "bash", "shell")),
    ("fde_customer_data", ("customer_data", "schema_audit", "legacy_integrat", "erp")),
    ("fde_production_delivery", ("forward_deploy", "fde", "ambiguit", "rollout")),
    ("reinforcement_learning", ("rl", "grpo", "ppo", "dpo", "rlhf", "policy", "reward", "bandit", "q_learning")),
    ("neural_networks", ("neural", "cnn", "rnn", "transformer", "attention", "mnist", "pytorch", "tensorflow", "backprop", "dropout", "activation", "lora", "diffusion")),
    ("data_science_experimentation", ("ab_test", "causal", "hypothesis", "bayesian", "cohort", "experiment", "statistic")),
    ("mlops_production", ("mlops", "mlflow", "dvc", "kubeflow", "feature_store", "edge_ai")),
    ("supervised_learning", ("regression", "classification", "feature", "split", "baseline", "metric", "dataset", "normaliz", "cross_val", "kfold", "loocv", "ridge", "lasso", "roc", "auc", "sklearn")),
    ("indexing_storage", ("cache", "caching", "ttl", "redis", "index", "btree", "gin", "shard", "partition", "evict")),
    ("transactions_migrations", ("migration", "transaction", "mvcc", "acid", "isolation", "rollback", "deadlock")),
    ("sql_querying", ("sql", "query", "join", "postgres", "sqlite", "mysql", "mongodb", "nosql", "database", "explain")),
    ("data_pipelines", ("csv", "etl", "reverse_etl", "stream", "lineage", "governance", "warehouse", "parquet", "validat", "batch", "pipeline")),
    ("ai_red_teaming", ("injection", "jailbreak", "red_team", "adversarial", "exfil")),
    ("auth_access", ("auth", "jwt", "oauth", "oidc", "rbac", "iam", "permission", "session", "cookie", "login")),
    ("app_security", ("xss", "csrf", "ssrf", "owasp", "sanitiz", "security", "cors", "threat_model")),
    ("secrets_crypto", ("secret", "password", "hash", "bcrypt", "argon", "encrypt", "tls", "crypto", "hmac", "masking", "tokeniz")),
    ("smart_contracts", ("solidity", "evm", "contract", "gas", "reentrancy", "erc20", "erc721", "abi")),
    ("consensus_protocols", ("consensus", "merkle", "stake", "bft", "blockchain", "validator")),
    ("web3_infra", ("wallet", "web3", "rollup", "rpc", "reorg", "chain", "nonce")),
    ("http_rest_design", ("rest", "graphql", "http", "endpoint", "pagination", "status_code", "idempoten", "route", "api")),
    ("distributed_services", ("rate_limit", "circuit", "webhook", "backoff", "throttle", "quota")),
    ("backend_parsing_perf", ("regex", "parse", "tokeniz", "pool", "profil")),
    ("async_parallelism", ("async", "await", "thread", "lock", "race", "concurren", "mutex")),
    ("queues_workers", ("queue", "worker", "celery", "kafka", "job", "retry", "dlq", "outbox")),
    ("system_architecture", ("architect", "design", "boundary", "scale", "load_balanc", "fault", "microservice", "cap")),
    ("state_architecture", ("state", "react", "hook", "form", "poll", "optimistic", "frontend", "sse")),
    ("layout_rendering", ("css", "grid", "flex", "layout", "responsive", "a11y", "aria", "ui")),
    ("browser_performance", ("dom", "media", "audio", "mic", "recorder", "bundle", "browser", "vitals")),
    ("automated_testing", ("test", "pytest", "mock", "assert", "fixture", "clock", "spec")),
    ("ci_cd_deployment", ("docker", "kubernetes", "k8s", "terraform", "ansible", "aws", "cloudflare", "linux", "ci", "cd", "deploy", "github_action", "container", "env")),
    ("observability_debugging", ("debug", "log", "trace", "prometheus", "grafana", "error", "exception", "incident", "monitor")),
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


def derive_assistance_level(
    *,
    mode: str,
    accepted: bool,
    attempt: int,
    ai_explained: bool = False,
    explanation_shown: bool = False,
    skipped: bool = False,
) -> str:
    """Record assistance context separately from correctness before deriving an outcome."""
    if skipped:
        return ASSISTANCE_AI_RESOLVED
    if not accepted and int(attempt) >= 2 and not ai_explained:
        return ASSISTANCE_AI_RESOLVED
    if ai_explained or explanation_shown:
        return ASSISTANCE_EXPLANATION
    normalized_mode = (mode or "lead").strip().lower()
    if normalized_mode in {"assist", "partial_assist"} or int(attempt) >= 2:
        return ASSISTANCE_HINT
    return ASSISTANCE_NONE


def classify_attribution(
    *,
    mode: str,
    accepted: bool,
    attempt: int,
    ai_explained: bool = False,
    explanation_shown: bool = False,
    skipped: bool = False,
    assistance_level: str | None = None,
) -> str:
    """Derive mastery/exposure outcome strictly from separated correctness and assistance context.

    - solo:     Correct on own (assistance_level == 'none': You Lead, 1st try, no hint, no explanation).
    - assisted: Correct after a hint only (assistance_level == 'hint': Assist without explanation, or Lead 2nd try after hint).
    - exposure: Correct after seeing an upfront concept explanation or clarification (assistance_level == 'explanation').
                Counts as learning exposure ONLY — requires a fresh unaided question before mastery credit (0 Elo gain).
    - ai:       Incorrect answer, explanation-only turn, 2nd-try failure (AI resolved), or skipped/ended learning.
    """
    if skipped:
        return ATTRIBUTION_AI

    level = (assistance_level or "").strip().lower()
    if level not in VALID_ASSISTANCE_LEVELS:
        level = derive_assistance_level(
            mode=mode,
            accepted=accepted,
            attempt=attempt,
            ai_explained=ai_explained,
            explanation_shown=explanation_shown,
            skipped=skipped,
        )

    if not accepted:
        return ATTRIBUTION_AI
    if level == ASSISTANCE_NONE:
        return ATTRIBUTION_SOLO
    if level == ASSISTANCE_HINT:
        return ATTRIBUTION_ASSISTED
    if level == ASSISTANCE_EXPLANATION:
        return ATTRIBUTION_EXPOSURE
    return ATTRIBUTION_AI


def _expected_score(player_elo: float, opp_elo: float) -> float:
    return 1.0 / (1.0 + 10.0 ** ((opp_elo - player_elo) / 400.0))


_NON_SUBSTANTIVE_ANSWERS = frozenset({
    "",
    "a",
    "b",
    "c",
    "d",
    "[ended learning early]",
    "[uncertainty]",
    "[clarification]",
})


def _substantive_answer(text: str) -> str:
    cleaned = _clean_snippet(text, max_len=140)
    if cleaned.lower() in _NON_SUBSTANTIVE_ANSWERS:
        return ""
    if len(cleaned) < 4:
        return ""
    return cleaned


def _task_diversity_cap(distinct_tasks: int) -> float:
    if distinct_tasks <= 0:
        return 0.0
    if distinct_tasks == 1:
        return 0.42
    if distinct_tasks == 2:
        return 0.62
    if distinct_tasks == 3:
        return 0.78
    if distinct_tasks == 4:
        return 0.88
    return MAX_CONFIDENCE


def _infer_entry_assistance_level(entry: dict[str, Any], attr: str, accepted: bool) -> str:
    raw = str(entry.get("assistance_level") or "").strip().lower()
    if raw in VALID_ASSISTANCE_LEVELS:
        return raw
    if attr == ATTRIBUTION_SOLO:
        return ASSISTANCE_NONE
    if attr == ATTRIBUTION_ASSISTED:
        return ASSISTANCE_HINT
    if attr == ATTRIBUTION_EXPOSURE:
        return ASSISTANCE_EXPLANATION
    fb = str(entry.get("feedback") or "").lower()
    if "explanation" in fb or "clarification" in fb or "uncertainty" in fb:
        return ASSISTANCE_EXPLANATION
    if not accepted and int(entry.get("attempt") or 1) >= 2:
        return ASSISTANCE_AI_RESOLVED
    if bool(entry.get("pending_retry")):
        return ASSISTANCE_NONE if int(entry.get("attempt") or 1) <= 1 else ASSISTANCE_HINT
    return ASSISTANCE_AI_RESOLVED


def _compute_concept_metrics_with_tasks(logs: list[dict[str, Any]]) -> tuple[dict[str, Any], set[str]]:
    """Derive Elo, task-variety confidence, deduplicated counts, and evidence-linked assessment.

    Returns (metrics_dict, distinct_task_keys_set).
    """
    if not logs:
        empty_assessment = {
            "status": "untested",
            "needs_fresh_question": False,
            "mastery_claims": [],
            "active_gaps": [],
            "resolved_gaps": [],
            "evidence_refs": [],
        }
        return (
            {
                "elo": DEFAULT_ELO,
                "score": 0.0,
                "confidence": INITIAL_CONFIDENCE,
                "distinct_tasks": 0,
                "solo_count": 0,
                "assisted_count": 0,
                "exposure_count": 0,
                "ai_count": 0,
                "total_interactions": 0,
                "duplicates_ignored": 0,
                "needs_fresh_question": False,
                "what_user_knows": "Not enough evidence yet. Complete a task involving this concept to start tracking.",
                "what_user_mistakes": "No recorded mistakes yet.",
                "assessment": empty_assessment,
                "dominant_attribution": "untested",
                "last_practiced_at": None,
            },
            set(),
        )

    elo = float(DEFAULT_ELO)
    solo_count = 0
    assisted_count = 0
    exposure_count = 0
    ai_count = 0
    duplicates_ignored = 0

    numeric_outcomes: list[float] = []
    evidence_refs: list[dict[str, Any]] = []
    mastery_claims: list[dict[str, Any]] = []
    open_gaps: list[dict[str, Any]] = []
    resolved_gaps: list[dict[str, Any]] = []
    needs_fresh_question = False
    last_ts: str | None = None

    seen_evidence_keys: set[tuple[str, str, str, str, str, bool, bool]] = set()
    task_evidence_weights: dict[str, float] = {}
    distinct_task_keys: set[str] = set()

    for idx_log, entry in enumerate(logs):
        attr = str(entry.get("attribution") or ATTRIBUTION_AI).strip().lower()
        if attr not in VALID_ATTRIBUTIONS:
            attr = ATTRIBUTION_AI
        mode = str(entry.get("mode") or "lead").strip().lower()
        accepted = bool(entry.get("accepted"))
        is_pending = bool(entry.get("pending_retry"))
        attempt_num = max(0, int(entry.get("attempt") or 1))
        assistance_level = _infer_entry_assistance_level(entry, attr, accepted)

        ts = entry.get("created_at") or entry.get("timestamp")
        if isinstance(ts, str) and ts.strip():
            last_ts = ts.strip()

        task_id_raw = str(entry.get("task_id") or "").strip().lower()
        task_title_raw = str(entry.get("task_title") or "").strip()
        task_key = (
            f"id:{task_id_raw}"
            if task_id_raw
            else (f"title:{task_title_raw.lower()}" if task_title_raw else f"untagged_{idx_log}")
        )
        decision_key = str(entry.get("decision_id") or "").strip().lower()
        raw_answer = str(entry.get("user_answer") or "").strip()
        norm_answer = re.sub(r"\s+", " ", raw_answer.lower()).strip()

        # Deduplicate identical repeated records BEFORE incrementing ANY counters, Elo, or confidence.
        dedup_key = (task_key, decision_key, norm_answer, attr, assistance_level, accepted, is_pending)
        if dedup_key in seen_evidence_keys:
            duplicates_ignored += 1
            continue
        seen_evidence_keys.add(dedup_key)

        objective = _clean_snippet(str(entry.get("objective") or entry.get("component") or ""), max_len=110)
        feedback = _clean_snippet(str(entry.get("feedback") or entry.get("misconception") or ""), max_len=130)
        answer_text = _substantive_answer(raw_answer)
        ref_id = f"E{len(evidence_refs) + 1}"
        task_label = task_title_raw or "task"

        evidence_refs.append(
            {
                "ref": ref_id,
                "id": entry.get("id"),
                "task_title": task_label,
                "attempt": attempt_num,
                "accepted": accepted,
                "assistance_level": assistance_level,
                "attribution": attr,
                "pending_retry": is_pending,
                "answer_excerpt": answer_text or raw_answer[:120],
                "objective": objective,
                "feedback": feedback,
                "created_at": ts,
            }
        )

        # Record intermediate wrong attempt (1st try miss before retry) without double-counting final resolution.
        if is_pending:
            gap_summary = (
                f"On '{task_label}', answered '{answer_text}' ({feedback})"
                if answer_text and feedback
                else (f"On '{task_label}', initial attempt missed: {feedback or answer_text or objective}")
            )
            open_gaps.append({"ref": ref_id, "kind": "wrong_attempt", "summary": gap_summary})
            continue

        distinct_task_keys.add(task_key)
        difficulty = 1080.0 if mode == "lead" else 1000.0
        exp = _expected_score(elo, difficulty)

        if attr == ATTRIBUTION_SOLO:
            solo_count += 1
            actual = 1.0
            k_factor = 48.0
            elo = max(float(MIN_ELO), min(float(MAX_ELO), elo + k_factor * (actual - exp)))
            numeric_outcomes.append(actual)
            task_evidence_weights[task_key] = min(1.35, task_evidence_weights.get(task_key, 0.0) + (1.0 if task_key not in task_evidence_weights else 0.25))
            needs_fresh_question = False

            claim_detail = (
                f"Independently solved '{objective}' by explaining '{answer_text}' ({task_label}) [{ref_id}]"
                if objective and answer_text
                else f"Independently demonstrated '{answer_text or objective}' ({task_label}) [{ref_id}]"
            )
            mastery_claims.append({"level": "independent", "ref": ref_id, "claim": claim_detail})

            # Independent mastery on a fresh/unaided question resolves earlier open gaps.
            if open_gaps:
                for g in open_gaps:
                    resolved_gaps.append(
                        {
                            "from_ref": g["ref"],
                            "resolved_by": ref_id,
                            "summary": f"{g['summary']} [{g['ref']}] -> resolved independently in [{ref_id}]",
                        }
                    )
                open_gaps = []

        elif attr == ATTRIBUTION_ASSISTED:
            assisted_count += 1
            actual = 0.68
            k_factor = 36.0
            elo = max(float(MIN_ELO), min(float(MAX_ELO), elo + k_factor * (actual - exp)))
            numeric_outcomes.append(actual)
            task_evidence_weights[task_key] = min(1.35, task_evidence_weights.get(task_key, 0.0) + (0.85 if task_key not in task_evidence_weights else 0.20))
            # A hint-assisted answer NEVER clears needs_fresh_question when independent mastery (solo) is still absent.
            if solo_count == 0:
                needs_fresh_question = True

            via = "after a retry hint" if attempt_num >= 2 else "with structured guidance"
            claim_detail = (
                f"Applied '{objective}' {via} by answering '{answer_text}' ({task_label}) [{ref_id}]"
                if objective and answer_text
                else f"Demonstrated '{answer_text or objective}' {via} ({task_label}) [{ref_id}]"
            )
            mastery_claims.append({"level": "assisted", "ref": ref_id, "claim": claim_detail})

            if open_gaps:
                for g in open_gaps:
                    resolved_gaps.append(
                        {
                            "from_ref": g["ref"],
                            "resolved_by": ref_id,
                            "resolved_by_level": "hint",
                            "summary": f"{g['summary']} [{g['ref']}] -> corrected with hint in [{ref_id}]",
                        }
                    )
                open_gaps = []

        elif attr == ATTRIBUTION_EXPOSURE:
            # Learning exposure: answered correctly AFTER seeing an upfront explanation or clarification.
            # Per architecture spec: NO Elo mastery gain; requires a fresh unaided question before mastery credit.
            exposure_count += 1
            task_evidence_weights[task_key] = min(0.55, task_evidence_weights.get(task_key, 0.0) + 0.35)
            needs_fresh_question = True

            claim_detail = (
                f"Learning exposure only (after explanation): echoed '{answer_text}' for '{objective}' ({task_label}) [{ref_id}]; fresh unaided question required for mastery"
                if objective and answer_text
                else f"Learning exposure only (after explanation) on '{answer_text or objective}' ({task_label}) [{ref_id}]; fresh unaided question required"
            )
            mastery_claims.append({"level": "exposure", "ref": ref_id, "claim": claim_detail})

        else:
            ai_count += 1
            actual = 0.10
            k_factor = 36.0
            elo = max(float(MIN_ELO), min(float(MAX_ELO), elo + k_factor * (actual - exp)))
            numeric_outcomes.append(actual)
            task_evidence_weights[task_key] = min(1.35, task_evidence_weights.get(task_key, 0.0) + (0.75 if task_key not in task_evidence_weights else 0.15))
            needs_fresh_question = True

            lower_fb = feedback.lower()
            if assistance_level == ASSISTANCE_EXPLANATION or "explanation" in lower_fb or "clarification" in lower_fb or "uncertainty" in lower_fb:
                gap_summary = (
                    f"Requested explanation on '{objective}' (asked: '{answer_text}') [{ref_id}]"
                    if answer_text and objective
                    else f"Requested concept explanation on '{objective or answer_text}' [{ref_id}]"
                )
                gap_kind = "explanation_requested"
            elif "ended learning" in lower_fb or raw_answer.lower() == "[ended learning early]":
                gap_summary = (
                    f"Ended learning early before resolving '{objective}' [{ref_id}]"
                    if objective
                    else f"Ended learning early [{ref_id}]"
                )
                gap_kind = "skipped"
            elif answer_text and feedback:
                gap_summary = f"Answered '{answer_text}' on '{task_label}' -> {feedback} [{ref_id}]"
                gap_kind = "misconception"
            else:
                gap_summary = f"{feedback or answer_text or objective} [{ref_id}]"
                gap_kind = "misconception"
            open_gaps.append({"ref": ref_id, "kind": gap_kind, "summary": gap_summary})

    total = solo_count + assisted_count + ai_count
    distinct_tasks = len(distinct_task_keys)

    if total == 0 and exposure_count == 0:
        assessment = {
            "status": "needs_practice",
            "needs_fresh_question": True,
            "mastery_claims": [],
            "active_gaps": open_gaps[-4:],
            "resolved_gaps": resolved_gaps[-4:],
            "evidence_refs": evidence_refs[-12:],
        }
        return (
            {
                "elo": DEFAULT_ELO,
                "score": 0.0,
                "confidence": MIN_ACTIVE_CONFIDENCE,
                "distinct_tasks": 0,
                "solo_count": 0,
                "assisted_count": 0,
                "exposure_count": 0,
                "ai_count": 0,
                "total_interactions": 0,
                "duplicates_ignored": duplicates_ignored,
                "needs_fresh_question": True,
                "what_user_knows": "Attempted this concept; awaiting a verified resolution.",
                "what_user_mistakes": (
                    "Open gaps: " + "; ".join(g["summary"] for g in open_gaps[-4:]) + "."
                    if open_gaps
                    else "No recorded mistakes yet."
                ),
                "assessment": assessment,
                "dominant_attribution": ATTRIBUTION_AI,
                "last_practiced_at": last_ts,
            },
            distinct_task_keys,
        )

    effective_n = sum(task_evidence_weights.values())
    if len(numeric_outcomes) >= 2:
        running_sum = numeric_outcomes[0]
        misses: list[float] = []
        for idx in range(1, len(numeric_outcomes)):
            prior_mean = running_sum / idx
            misses.append(abs(numeric_outcomes[idx] - prior_mean))
            running_sum += numeric_outcomes[idx]
        recent_misses = misses[-5:]
        agreement = 1.0 - (sum(recent_misses) / len(recent_misses))
    else:
        agreement = 1.0

    raw_conf = (effective_n / (effective_n + 3.5)) * max(0.35, agreement)
    diversity_cap = _task_diversity_cap(distinct_tasks)
    # Exposure-only history (zero independent/assisted/AI-graded attempts) stays low-confidence.
    if total == 0 and exposure_count > 0:
        diversity_cap = min(diversity_cap, 0.28)
    confidence = round(max(MIN_ACTIVE_CONFIDENCE, min(diversity_cap, raw_conf)), 3)

    score_100 = round(max(0.0, min(100.0, (elo - 650.0) / 8.5)), 1) if total > 0 else 0.0

    if solo_count > 0 and solo_count >= assisted_count and solo_count >= ai_count:
        dominant = ATTRIBUTION_SOLO
        status_label = "independent_mastery"
    elif assisted_count > 0 and assisted_count >= ai_count:
        dominant = ATTRIBUTION_ASSISTED
        status_label = "assisted_understanding"
    elif total == 0 and exposure_count > 0:
        dominant = ATTRIBUTION_EXPOSURE
        status_label = "learning_exposure"
    else:
        dominant = ATTRIBUTION_AI
        status_label = "needs_practice"

    task_phrase = f"{distinct_tasks} distinct task" + ("s" if distinct_tasks != 1 else "")
    independent_claims = [c["claim"] for c in mastery_claims if c["level"] == "independent"][-3:]
    assisted_claims = [c["claim"] for c in mastery_claims if c["level"] == "assisted"][-3:]
    exposure_claims = [c["claim"] for c in mastery_claims if c["level"] == "exposure"][-2:]

    knows_parts: list[str] = []
    if independent_claims:
        knows_parts.append(f"Verified independent understanding across {task_phrase}: {'; '.join(independent_claims)}")
    if assisted_claims:
        knows_parts.append(f"Hint-assisted understanding: {'; '.join(assisted_claims)}")
    if exposure_claims and not independent_claims and not assisted_claims:
        knows_parts.append(f"Learning exposure only ({task_phrase}, fresh unaided question required before mastery credit): {'; '.join(exposure_claims)}")
    elif exposure_claims and needs_fresh_question:
        knows_parts.append(f"Recent exposure (awaiting fresh verification): {'; '.join(exposure_claims)}")

    if knows_parts:
        knows_text = ". ".join(knows_parts) + "."
    else:
        knows_text = f"No verified mastery yet across {task_phrase}; previous turns required AI explanations or fallback resolution."

    mistake_parts: list[str] = []
    if open_gaps:
        mistake_parts.append("Open gaps: " + "; ".join(g["summary"] for g in open_gaps[-3:]))
    if resolved_gaps:
        mistake_parts.append("Resolved earlier mistakes: " + "; ".join(g["summary"] for g in resolved_gaps[-2:]))
    mistakes_text = ". ".join(mistake_parts) + "." if mistake_parts else "No recurring mistakes or explanation requests logged so far."

    assessment = {
        "status": status_label,
        "source": "deterministic",
        "needs_fresh_question": needs_fresh_question,
        "mastery_claims": mastery_claims[-5:],
        "active_gaps": open_gaps[-4:],
        "resolved_gaps": resolved_gaps[-4:],
        "evidence_refs": evidence_refs[-12:],
    }

    return (
        {
            "elo": int(round(elo)),
            "score": score_100,
            "confidence": confidence,
            "distinct_tasks": distinct_tasks,
            "solo_count": solo_count,
            "assisted_count": assisted_count,
            "exposure_count": exposure_count,
            "ai_count": ai_count,
            "total_interactions": total + exposure_count,
            "duplicates_ignored": duplicates_ignored,
            "needs_fresh_question": needs_fresh_question,
            "what_user_knows": knows_text,
            "what_user_mistakes": mistakes_text,
            "assessment": assessment,
            "dominant_attribution": dominant,
            "last_practiced_at": last_ts,
        },
        distinct_task_keys,
    )


def compute_concept_metrics(logs: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive Elo, task-variety confidence, deduplicated counts, and evidence-linked assessment."""
    metrics, _ = _compute_concept_metrics_with_tasks(logs)
    return metrics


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
    synthesized_summaries: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the full 3-level Knowledge Graph JSON payload (nodes, edges, hierarchy, rollups)."""
    custom_map = custom_concepts or {}
    synth_map = synthesized_summaries or {}

    logs_by_node: dict[str, list[dict[str, Any]]] = {}
    for raw_cid, entries in (concept_logs_by_id or {}).items():
        cid = resolve_concept_id(raw_cid)
        logs_by_node.setdefault(cid, []).extend(entries)

    for cid in logs_by_node:
        logs_by_node[cid].sort(key=lambda e: (str(e.get("created_at") or e.get("timestamp") or ""), int(e.get("id") or 0)))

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

    node_payloads: dict[str, dict[str, Any]] = {}
    task_keys_by_node: dict[str, set[str]] = {}
    for nid, ndef in node_defs.items():
        if ndef.level != 2:
            continue
        logs = logs_by_node.get(nid, [])
        metrics, leaf_task_keys = _compute_concept_metrics_with_tasks(logs)
        cached_synth = synth_map.get(nid)
        if (
            cached_synth
            and int(cached_synth.get("log_count") or 0) == len(logs)
            and str(cached_synth.get("validator_version") or "") == SYNTHESIS_VALIDATOR_VERSION
            and len(logs) > 0
            and str(cached_synth.get("what_user_knows") or "").strip()
            and str(cached_synth.get("what_user_mistakes") or "").strip()
        ):
            metrics["what_user_knows"] = str(cached_synth["what_user_knows"]).strip()
            metrics["what_user_mistakes"] = str(cached_synth["what_user_mistakes"]).strip()
            metrics["assessment"]["source"] = str(cached_synth.get("source") or "sarvam_105b")
            metrics["assessment"]["validator_version"] = SYNTHESIS_VALIDATOR_VERSION
        task_keys_by_node[nid] = leaf_task_keys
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
        direct_metrics, direct_task_keys = _compute_concept_metrics_with_tasks(direct_logs) if direct_logs else (None, set())
        active_children = [node_payloads[c] for c in child_ids if node_payloads[c]["total_interactions"] > 0]

        # True set-union of distinct tasks across this node and all descendants (never double-counted).
        parent_task_keys = set(direct_task_keys)
        for c in child_ids:
            parent_task_keys.update(task_keys_by_node.get(c, set()))
        task_keys_by_node[ndef.id] = parent_task_keys
        distinct_tasks = len(parent_task_keys)

        solo = sum(node_payloads[c]["solo_count"] for c in child_ids) + (direct_metrics["solo_count"] if direct_metrics else 0)
        assisted = sum(node_payloads[c]["assisted_count"] for c in child_ids) + (direct_metrics["assisted_count"] if direct_metrics else 0)
        exposure = sum(node_payloads[c]["exposure_count"] for c in child_ids) + (direct_metrics["exposure_count"] if direct_metrics else 0)
        ai = sum(node_payloads[c]["ai_count"] for c in child_ids) + (direct_metrics["ai_count"] if direct_metrics else 0)
        mastery_total = solo + assisted + ai
        total = mastery_total + exposure

        weighted_elo_num = 0.0
        weighted_elo_den = 0.0
        for child in active_children:
            graded_w = child["solo_count"] + child["assisted_count"] + child["ai_count"]
            if graded_w > 0:
                weighted_elo_num += child["elo"] * graded_w
                weighted_elo_den += graded_w
        if direct_metrics:
            d_graded = direct_metrics["solo_count"] + direct_metrics["assisted_count"] + direct_metrics["ai_count"]
            if d_graded > 0:
                weighted_elo_num += direct_metrics["elo"] * d_graded
                weighted_elo_den += d_graded

        elo = int(round(weighted_elo_num / weighted_elo_den)) if weighted_elo_den > 0 else DEFAULT_ELO

        if total == 0:
            confidence = 0.0
        else:
            child_confs = [node_payloads[c]["confidence"] for c in child_ids]
            avg_child_conf = sum(child_confs) / max(1, len(child_confs))
            active_conf = (
                sum(c["confidence"] for c in active_children) / max(1, len(active_children))
                if active_children
                else (direct_metrics["confidence"] if direct_metrics else 0.2)
            )
            parent_cap = _task_diversity_cap(distinct_tasks)
            if mastery_total == 0 and exposure > 0:
                parent_cap = min(parent_cap, 0.28)
            confidence = round(min(parent_cap, max(MIN_ACTIVE_CONFIDENCE, 0.55 * active_conf + 0.45 * avg_child_conf)), 3)

        score_100 = round(max(0.0, min(100.0, (elo - 650.0) / 8.5)), 1) if mastery_total > 0 else 0.0

        if total == 0:
            dominant = "untested"
        elif solo >= assisted and solo >= ai and solo > 0:
            dominant = ATTRIBUTION_SOLO
        elif assisted >= ai and assisted > 0:
            dominant = ATTRIBUTION_ASSISTED
        elif mastery_total == 0 and exposure > 0:
            dominant = ATTRIBUTION_EXPOSURE
        else:
            dominant = ATTRIBUTION_AI

        needs_fresh = any(bool(c.get("needs_fresh_question")) for c in active_children) or bool(direct_metrics and direct_metrics.get("needs_fresh_question"))
        knows_parts = [
            f"{c['name']} (Elo {c['elo']}, {c['solo_count']} solo / {c['assisted_count']} assisted)"
            for c in sorted(active_children, key=lambda item: item["elo"], reverse=True)[:4]
            if c["solo_count"] + c["assisted_count"] > 0
        ]
        exposure_parts = [
            f"{c['name']} ({c['exposure_count']} exposure)"
            for c in active_children[:3]
            if c["exposure_count"] > 0 and c["solo_count"] + c["assisted_count"] == 0
        ]
        mistake_parts = [
            f"{c['name']} ({c['ai_count']} AI/gaps)"
            for c in sorted(active_children, key=lambda item: item["ai_count"], reverse=True)[:3]
            if c["ai_count"] > 0
        ]
        if knows_parts:
            what_knows = f"Verified across {distinct_tasks} distinct task(s) in: {', '.join(knows_parts)}."
        elif exposure_parts:
            what_knows = f"Learning exposure only (fresh unaided questions needed): {', '.join(exposure_parts)}."
        else:
            what_knows = direct_metrics["what_user_knows"] if direct_metrics else f"No verified interactions yet in {ndef.name}."

        what_mistakes = (
            f"Active practice gaps in: {', '.join(mistake_parts)}."
            if mistake_parts
            else (direct_metrics["what_user_mistakes"] if direct_metrics else "No recurring mistakes logged.")
        )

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
            "distinct_tasks": distinct_tasks,
            "solo_count": solo,
            "assisted_count": assisted,
            "exposure_count": exposure,
            "ai_count": ai,
            "total_interactions": total,
            "needs_fresh_question": needs_fresh,
            "what_user_knows": what_knows,
            "what_user_mistakes": what_mistakes,
            "dominant_attribution": dominant,
            "last_practiced_at": last_ts,
            "recent_logs": combined_logs[:10],
        }

    for nid, ndef in node_defs.items():
        if ndef.level == 1:
            node_payloads[nid] = _rollup_parent(ndef, children_map.get(nid, []))

    for dom_id in DOMAIN_IDS:
        node_payloads[dom_id] = _rollup_parent(node_defs[dom_id], children_map.get(dom_id, []))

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
    total_exposure = sum(node_payloads[d]["exposure_count"] for d in DOMAIN_IDS)
    total_ai = sum(node_payloads[d]["ai_count"] for d in DOMAIN_IDS)
    all_distinct_tasks: set[str] = set()
    for d in DOMAIN_IDS:
        all_distinct_tasks.update(task_keys_by_node.get(d, set()))
    active_leaves = [n for n in nodes_list if n["level"] == 2 and n["total_interactions"] > 0]
    graded_leaves = [n for n in active_leaves if (n["solo_count"] + n["assisted_count"] + n["ai_count"]) > 0]

    return {
        "max_depth": 3,
        "domains": DOMAIN_IDS,
        "nodes": nodes_list,
        "edges": edges,
        "summary": {
            "total_nodes": len(nodes_list),
            "domain_count": len(DOMAIN_IDS),
            "active_concepts": len(active_leaves),
            "distinct_tasks": len(all_distinct_tasks),
            "solo_count": total_solo,
            "assisted_count": total_assisted,
            "exposure_count": total_exposure,
            "ai_count": total_ai,
            "total_interactions": total_solo + total_assisted + total_exposure + total_ai,
            "average_elo": (
                int(round(sum(n["elo"] for n in graded_leaves) / len(graded_leaves)))
                if graded_leaves
                else DEFAULT_ELO
            ),
        },
    }
