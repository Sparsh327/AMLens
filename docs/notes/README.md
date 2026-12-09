# Notes

Short, practical notes for building AMLens and explaining it in AI Engineer / FDE interviews.
Each note is written **just before the build step that needs it**, so you only learn what you're about to use.

**After a break:** read `00-project-map` first (10 min), then the note for the step you're on.

## Every note has the same shape
1. **Why you need this now:** what you're about to build
2. **Core idea:** plain words, with an analogy where it helps
3. **How it works:** just enough to explain it, no math derivations
4. **In AMLens:** where it lives in the code
5. **Trade-offs and alternatives:** what else you could use, and why we didn't
6. **Interview Q&A:** realistic questions with short answers you can say out loud

## Index
| # | Note | Status |
|---|---|---|
| 00 | [Project map](00-project-map.ipynb): flow, layers, what's built, glossary | ✅ |
| 01 | [AML essentials](01-aml-essentials.ipynb): just enough domain knowledge to defend the project, plus our rules engine R1–R4 | ✅ |
| 02 | [ML for AI engineers](02-ml-for-ai-engineers.ipynb): features, how rules feed XGBoost, leakage, imbalance, metrics, how XGBoost works, serving | ✅ |
| 03 | LLM fundamentals: tokens, embeddings, attention, context, sampling, cost/latency, structured output | with text-to-SQL |
| 04 | [Text-to-SQL](04-text-to-sql-guard.ipynb): part 1 the SQL guard (two locks, parse trees, roles, row limits); part 2 the LLM (model-agnostic layer, self-correction, eval with repeated runs) | ✅ |
| 05 | Graph databases + text-to-Cypher: Neo4j, multi-hop questions | with the graph tool |
| 06 | Embeddings, vector databases, RAG: chunking, hybrid search, reranking, filters | with RAG |
| 07 | Agents + multi-agent: tool calling, LangGraph, memory, human-in-the-loop | with the agent |
| 08 | MCP: protocol, servers, trust boundaries | with the MCP server |
| 09 | Evals: LLM-as-judge, hallucinations, retrieval metrics, CI gate | grows with each component |
| 10 | Guardrails + security: PII masking, NeMo, RBAC, injection suite | with guardrails |
| 11 | Serving + production AI: FastAPI, workers, caching, rate limits, AI gateway, observability, cost | with the API and workers |
| 12 | Fine-tuning + model optimisation: LoRA, distillation, quantization, drift | with F16 |
| 13 | Deep agents: planning and sub-agents vs a fixed workflow | with F15 |
| 14 | Streaming + Kubernetes: Kafka and K8s basics | with F17 / F18 |
| 15 | Cloud + deployment on AWS | with the deploy |
| 16 | FDE playbook: discovery, SOW, SLAs, stakeholders | with the consulting docs |
| 17 | Interview playbook: AMLens system-design walkthrough, your story, top questions | at the end |

## Archive
`archive/` holds the first, long version of the notes (Week 0–1: data, rules, statistics, features). Their essentials are now in 00–02. Open them only if you need the full detail of how a rule was designed.
