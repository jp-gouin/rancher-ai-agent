# AI Assistant for Rancher
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/rancher/rancher-ai-agent/badge)](https://scorecard.dev/viewer/?uri=github.com/rancher/rancher-ai-agent)

## Architecture

The system is composed of a **UI Extension** for user interaction, an **Agent** service for intelligent decision-making, and one or more **MCP Servers** that act as the intermediary between the agent and the Rancher API (or other backends). 

### [Agent](https://github.com/rancher/rancher-ai-agent)

The **Agent** is the orchestrator of the system’s intelligence. It is built on LangGraph and leverages a **Large Language Model (LLM)** as its **reasoning engine**, while the agent itself provides the structure, coordination, and secure execution of actions.

Specialized **child agents** are defined through `AIAgentConfig` CRDs, each backed by its own MCP server. Depending on the agents available to the user, the Agent runs in one of three modes:

- **Single agent** — only one agent is available, so it talks to the user directly.
- **Supervisor** (default for multiple agents) — a ReAct supervisor exposes each child agent as a tool and lets the LLM decide which agent(s) to call and how to combine their answers.
- **Planner** — the request is first broken down into a plan of subtasks, each assigned to a child agent. The plan can optionally be approved by the user, its subtasks are executed sequentially with progress streamed to the UI, and the results are reduced into a single final answer.

#### Enabling Planner Mode

Planner mode and plan approval are disabled by default and can be enabled through the Helm chart values:

```yaml
plan:
  enabled: true        # use the planner instead of the supervisor
planApproval:
  enabled: true        # ask the user to approve multi-step plans before running them
```

#### 🧠 LLM (Reasoning Engine)
- Interprets user inputs expressed in natural language.  
- Performs the **reasoning**: breaks down complex requests into smaller steps.  
- Decides what should happen next (keep reasoning vs. take action).  
- Synthesizes outputs from tools into clear, human-readable responses.  

#### ⚙️ Agent (Orchestrator)
- Wraps the LLM with the **ReAct (Reason + Act)** loop in single-agent and supervisor modes, or with an explicit plan → execute → reduce flow in planner mode.
- Decides when to let the LLM keep reasoning or when to **act** on its instructions, delegating work to the appropriate child agents.  
- Calls external tools (via the MCP Server) as directed by the LLM.  
- Ensures secure interactions by passing the user’s Rancher token to the MCP server for authentication and authorization.  

#### [MCP Server](https://github.com/rancher/rancher-ai-mcp)

The **MCP Server** acts as a secure, controlled gateway between the Agent and the Rancher and Kubernetes APIs. Its functions include:

  * **Exposing Tools**: It provides a set of well-defined, safe tools (API endpoints) that the Agent can call. These tools abstract away the complexity of direct Rancher/Kubernetes API interactions.
  * **Interaction with Rancher**: It translates tool calls from the agent into the appropriate API requests to the Rancher management server, retrieving or modifying resources as needed.

### UI Extension

The **UI Extension** provides the user-facing chat interface within the Rancher dashboard. It is designed to be a seamless part of the Rancher experience and is responsible for:

  * **User Input**: It captures user queries and sends them to the Agent.
  * **Displaying Responses**: It receives responses from the Agent and presents them in a chat-like format.

### UI Tools

The **UI Tools** system allows the AI agent to intelligently select and dispatch specialized UI components (viewers, editors, comparators, etc.) to enhance responses. This is a generic mechanism that can be integrated into any user interface.

For comprehensive documentation on defining, configuring, and using UI tools, see [UI Tools Configuration Guide](app/services/ui_tools/README.md). This covers:
- How to define custom UI tools
- Publishing tools via ConfigMaps
- Filtering tools via WebSocket requests
- Tool validation and schema properties
- Prompt keywords and best practices

## Architecture Documentation

For detailed documentation on the supervisor/child-agents architecture, planner mode, middleware system, and human validation flow, see [ARCHITECTURE.md](ARCHITECTURE.md).

## How It Works (Flow)

1. **User Request → Agent → LLM**  
   The user submits a natural language query through the UI Extension.  
2. **LLM Reasoning**  
   The LLM interprets the request, reasons about the problem, and proposes a plan.  
3. **Agent Acting**  
   If the plan requires external operations, the agent calls the appropriate MCP Server tools.  
4. **LLM Response Formulation**  
   The LLM takes the tool outputs and crafts a coherent, human-readable response.  
5. **Response → User**  
   The answer is returned to the user through the UI Extension.

```mermaid
graph TD
    subgraph "A. User Interaction"
        User[User / Analyst / DevOps]
    end
    subgraph "B. Rancher AI Assistant (Processing)"
        Agent(Agent)
        LLM(LLM local or online)
        MCPServer(MCP Server)
    end
    subgraph "C. Infrastructure"
        Kubernetes(Clusters)
    end
    %% Step 1: User sends intent
    User -- "1. Query " --> Agent
    %% Step 2 & 3: Initial Reasoning Loop
    Agent -- "2. Tool Planning Request" --> LLM
    LLM -- "3. Action Plan (e.g., list_pods tool)" --> Agent
    %% Step 4: Action Execution
    Agent -- "4. Execute Tool via MCP" --> MCPServer
    %% Step 5 & 6: Cluster Interaction
    MCPServer -- "5. Secure Action " --> Kubernetes
    Kubernetes -- "6. Raw Results / Status" --> MCPServer
    %% Step 7: Raw results back to Agent
    MCPServer -- "7. Raw Tool Output" --> Agent
    %% Step 8 & 9: Final Interpretation Loop (Crucial step)
    Agent -- "8. Interpret Raw Output" --> LLM
    LLM -- "9. Formatted Final Answer" --> Agent
    %% Step 10: Final Response to User
    Agent -- "10. Final Conversational Response" --> User
    %% Styles
    style User fill:#e0f2f7,stroke:#1e88e5,stroke-width:2px
    style Agent fill:#d4edda,stroke:#28a745,stroke-width:2px
    style LLM fill:#fff3cd,stroke:#ffc107,stroke-width:2px
    style MCPServer fill:#cce5ff,stroke:#007bff,stroke-width:2px
    style Kubernetes fill:#f8d7da,stroke:#dc3545,stroke-width:2px
```
## Installation

See the [Quick Start guide](https://documentation.suse.com/cloudnative/rancher-ai/1.1.0/en/quick-start.html) for installation instructions.

### Running in a sandbox (OpenShell)

The agent image can run unchanged in a sandbox such as [NVIDIA OpenShell](https://docs.nvidia.com/openshell/latest/), where no service account token is mounted, credentials are injected as environment variables and outbound TLS is terminated by a proxy with its own CA.
Use the image command as is and set these environment variables instead of writing an entry point script:

| Variable | Example | Purpose |
| :--- | :--- | :--- |
| `KUBERNETES_API_URL` | `https://kubernetes.default.svc.cluster.local:443` | Kubernetes API server. Takes precedence over the in-cluster configuration. |
| `KUBERNETES_API_TOKEN` | provider placeholder | Bearer token of the `agent-sa` service account. With OpenShell, declare it as the provider credential variable, so the proxy swaps the placeholder in the `Authorization` header. |
| `SSL_CERT_FILE` | set by the sandbox | CA bundle trusted by every outbound client: Kubernetes (unless `KUBERNETES_API_CA_FILE` is set), Rancher, MCP servers and LLM providers. `AWS_CA_BUNDLE` and `REQUESTS_CA_BUNDLE` default to it. |
| `RANCHER_URL` | `https://rancher.example.com` | Rancher URL, instead of the `internal-server-url` setting. |
| `RANCHER_CA_FILE` | `/etc/ssl/rancher-ca.pem` | Optional. Rancher CA, instead of the `internal-cacerts` setting. |
| `UVICORN_HOST` | `127.0.0.1` | Optional. Bind address, `0.0.0.0` by default. Any uvicorn option can be set as `UVICORN_<OPTION>`. |
| `UVICORN_WS_PING_INTERVAL`, `UVICORN_WS_PING_TIMEOUT` | `3600` | Optional. Raise the WebSocket keepalive when the sandbox does not relay ping frames (OpenShell 0.1.8), so chat connections stay open. |
| `MCP_URL` | `https://rancher-mcp-server.cattle-ai-agent-system.svc.cluster.local` | Optional. Overrides the MCP URL of agents with `RANCHER` authentication, e.g. to use the fully qualified name allowed by the sandbox policy. The MCP server certificate must cover that name. |

Plus the LLM settings of the chart (`ACTIVE_LLM`, the model and its key variable).
With `AWS_BEARER_TOKEN_BEDROCK`, the agent sets `AWS_EC2_METADATA_DISABLED=true` unless it is already set.
Do not set `RANCHER_API_TOKEN` or `ALLOW_RANCHER_API_TOKEN`: the agent must act as the user of the `R_SESS` cookie.
See [CONTRIBUTING.md](CONTRIBUTING.md#1-environment-variables-configuration) for all environment variables.

### Serving the agent from an external workload

To run the agent outside the chart-managed Deployment, for example inside an NVIDIA OpenShell sandbox reached through a bridge pod, use these chart values. Because they are chart values, `helm upgrade` keeps them, unlike `kubectl scale` or manual NetworkPolicy edits.

- `aiAgent.replicas` (default `1`): set to `0` to stop the chart-managed agent pod. The `rancher-ai-agent` Service is still rendered, so any pod labeled `app: rancher-ai-agent` in `cattle-ai-agent-system` receives the Rancher UI traffic.
- `mcp.networkPolicy.extraIngressFrom` (default `[]`): extra NetworkPolicy peers that can reach the MCP server on TCP port 9092. Pods labeled `app: rancher-ai-agent` are always allowed.

```yaml
aiAgent:
  replicas: 0
mcp:
  networkPolicy:
    extraIngressFrom:
      - namespaceSelector:
          matchLabels:
            kubernetes.io/metadata.name: openshell
        podSelector:
          matchLabels:
            openshell.ai/component: supervisor
```

## Chat History
The AI Assistant maintains persistent chat history with REST API endpoints for accessing and managing conversations:
- `GET /api/chats` - List all chat sessions
- `GET /api/chats/{id}/messages` - Retrieve all messages for a specific chat session
- `DELETE /api/chats/{id}` - Delete a specific chat session

See the [OpenAPI spec](openapi.yaml) for full API details.

## Agent Access Control

Users only see the agents they are allowed to access. This is enabled by default and can be turned off with the `aiAgent.rbac.enabled` chart value.

The bundled `liz-user` GlobalRole gives access to all agents. To limit a user to specific agents, bind them to a GlobalRole that lists the allowed agents instead of `liz-user`. Copy the other rules from `liz-user` and replace the `aiagentconfigs` rule with:

```yaml
    - apiGroups:
        - ai.cattle.io
      resources:
        - aiagentconfigs
      verbs:
        - get
        - watch
      resourceNames:
        - rancher
        - fleet
```

Access granted through user and group bindings is combined. Administrators see all agents.

## MCP Authentication Types

The AI Agent supports multiple authentication methods for connecting to MCP servers. The authentication type is configured per agent via the `AIAgentConfig` CRD's `authenticationType` field.

### NONE

No authentication is applied. The agent connects to the MCP server without any credentials. Suitable for MCP servers running locally or behind a network-level security boundary.

```yaml
authenticationType: NONE
```

### RANCHER

Uses the current user's Rancher session token to authenticate with the MCP server. The token is passed in the request headers, allowing the MCP server to enforce Rancher RBAC on behalf of the user.

```yaml
authenticationType: RANCHER
```

### BASIC

HTTP Basic authentication using credentials stored in a Kubernetes secret. The secret must contain `username` and `password` keys.

```yaml
authenticationType: BASIC
authenticationSecret: my-basic-auth-secret
```

### HEADER

Custom header-based authentication. The agent sends a static token (e.g., API key) stored in a Kubernetes secret as a request header to the MCP server.

```yaml
authenticationType: HEADER
authenticationSecret: my-header-auth-secret
```

### OAUTH2

OAuth 2.0 with PKCE (Proof Key for Code Exchange) for MCP servers that implement the OAuth 2.0 authorization framework. It supports:

- **OAuth Discovery**: Automatically discovers authorization and token endpoints from the MCP server's `/.well-known/oauth-authorization-server` metadata.
- **Dynamic Client Registration** (RFC 7591): If no client credentials are provided and the server supports it, the agent registers itself dynamically.
- **Token Refresh**: Before initiating a new authorization flow, the agent attempts to use a stored refresh token to silently obtain a new access token.
- **PKCE Flow**: Uses `S256` code challenge for secure authorization code exchange.

```yaml
authenticationType: OAUTH2
authenticationSecret: my-oauth-secret 

```

**OAuth Secret Format** (when using static credentials):

The Kubernetes secret referenced by `authenticationSecret` should contain:

| Key                | Required | Description                                            |

|--------------------|----------|--------------------------------------------------------|

| `clientID`         | Yes      | The OAuth2 client identifier                           |

| `clientSecret`     | No       | The OAuth2 client secret (for confidential clients)    |

| `scope`            | No       | Space-separated list of OAuth scopes                   |

| `metadata_endpoint`| Yes      | Authorization server metadata endpoint (RFC 8414/OIDC) |


**Flow:**
1. The agent detects a `401 Unauthorized` response from the MCP server.
2. It checks for an existing refresh token and attempts a silent token refresh.
3. If no refresh token is available (or the refresh fails), it initiates the full OAuth flow by sending an authorization URL to the client.
4. The user authenticates in a browser popup.
5. The callback exchanges the authorization code for access and refresh tokens.
6. The agent resumes the original request with the new access token.



