# Enterprise Agentic Core Architecture

## UI/UX decisions

- The public entry is a 16:9 dark-mode landing page with a top-right login trigger.
- Authentication uses a native modal for configured OAuth providers, username/password, and post-login API-key setup.
- The authenticated workspace exposes a branch/thread rail, a swarm intent surface, MCP controls, artifact preview, and the four-layer compliance view.
- The layout preserves a desktop-first 16:9 hierarchy and responsive degradation to tablet/mobile columns.

## Four-layer boundaries

1. Workspace Routing: public entry, authentication, session routing, and tenant workspace selection.
2. Multi-Modal Swarm Agents: task intent, agent states, execution traces, and handoffs.
3. MCP Tools: signed-in registry and invocation boundary with explicit permissions.
4. Infrastructure: runtime health, Kafka KRaft, model runtimes, audit logging, and mount verification.

## Drive isolation

The runtime stack has no host port on Kafka, Ollama, or Vision and publishes only the web and API proxy boundaries on loopback.
Persistent volumes are bind-mounted from `E:\enterprise-agentic-core`:

- workspace -> `/app/workspace` (read-only)
- data -> `/app/data`
- logs -> `/app/logs`
- MCP config -> `/app/config/mcp` (read-only)
- cache/temp -> `/tmp`

The API startup guard rejects runtime configuration outside `/app` and checks `/proc/mounts` for Drive C mount indicators.
The Docker Compose host source is E: only for persistent state; source builds remain repository build contexts.

## Runtime and verification

- Kafka runs in KRaft mode.
- Ollama provides the text model runtime behind the internal Docker network.
- The Vision profile uses a separate internal Ollama runtime without publishing a host port.
- Model pulls are operator-controlled; no `:7b` or larger model is selected by the repository.
- Run `docker compose up --build --profile models -d` from the compose directory.
- Verify with `python scripts/verify_enterprise_stack.py`.
