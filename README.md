# AWS Multi-Agent Architecture Patterns

Hands-on labs demonstrating three multi-agent coordination patterns using AWS serverless services and Amazon Bedrock. Based on the [Building Agentic AI with AWS Serverless](https://catalog.us-east-1.prod.workshops.aws/workshops/c7bf3911-1200-4569-aafe-fbf494dd2cd6) workshop.

## Labs Overview

| Lab | Pattern | AWS Services | Key Concept |
|-----|---------|-------------|-------------|
| [Lab 1](lab1-choreography/) | **Choreography** | EventBridge, Lambda, S3, SQS, Bedrock | Agents react to events independently — no central controller |
| [Lab 2](lab2-orchestration/) | **Orchestration** | Step Functions, Lambda, Bedrock | Central state machine coordinates agents with explicit workflow |
| [Lab 3](lab3-extending-patterns/) | **Extending Choreography** | Lambda, SNS, EventBridge, Bedrock (tool use) | Add a new agent without modifying existing ones |

All three labs use the same **travel booking scenario**: a user submits a travel request, and multiple agents collaborate to check weather, search flights, make booking decisions, and (optionally) recommend hotels.

## Strands SDK

All agents are built with the **[Strands Agents SDK](https://github.com/strands-agents/sdk-python)** — a lightweight Python framework that works exceptionally well with AWS Lambda's execution model. The framework leverages Amazon S3 for durable session persistence, enabling agents to maintain conversation context across multiple Lambda invocations despite Lambda's stateless, ephemeral compute environment. This approach allows agents to maintain stateful conversations while Lambda functions remain lightweight and independently scalable.

Key Strands features used:
- **`@tool` decorators** — expose Python functions to the agent with auto-generated schemas; no manual JSON schema authoring
- **`Agent` class** — handles the reasoning loop (prompt → model → tool call → execute → repeat) automatically
- **`BedrockModel`** — connects to Amazon Bedrock for inference (Amazon Nova Pro in this project)
- **`S3SessionManager`** — persists conversation history to S3 so agents remember context across Lambda invocations
- **Lambda Layer** — Strands is packaged as a shared Lambda Layer attached to every agent function

Each agent's code is concise — Strands eliminates boilerplate so you can focus on defining the agent's personality (system prompt), tools (`@tool` functions), and letting the framework handle orchestration of the reason-action loop.

## Architecture Patterns

### Choreography (Lab 1)

Agents communicate through **events on an EventBridge custom bus**. Each agent subscribes to the events it cares about and publishes results as new events. There is no central coordinator — the workflow emerges from event subscriptions.

```
User → EventBridge → Planner Agent → EventBridge → Weather Agent (parallel)
                                                  → Flight Agent (parallel)
                                   → EventBridge → Planner Agent (decision)
                                                  → SQS (human review)
```

**Best for**: Loosely coupled agents, independent scaling, easy extensibility.

### Orchestration (Lab 2)

A **Step Functions state machine** defines the entire workflow as an explicit graph. It invokes agents in sequence or parallel, handles branching decisions, manages retries, and pauses for human review using Activities.

```
Step Functions → PlannerExtract → Parallel(Weather, Flight) → PlannerDecide
              → Auto-approve OR → WaitForHuman (Activity) → PlannerFinalize
```

**Best for**: Complex workflows requiring strict ordering, visibility, auditability, and centralized error handling.

### Extending Choreography (Lab 3)

Demonstrates the extensibility advantage of choreography by adding a **Hotel Recommendation Agent** that listens for `FinalBookingCompleted` events — without touching any existing agent code. The Hotel Agent also showcases **Bedrock tool use** (Converse API with `toolConfig`) to call multiple tools in a single agent turn.

**Best for**: Understanding how event-driven systems scale organically as new capabilities are added.

## Prerequisites

1. **AWS Account** with these services enabled in `us-east-1`:
   - Amazon Bedrock (with model access for `amazon.nova-pro-v1:0`)
   - AWS Lambda
   - Amazon EventBridge
   - AWS Step Functions
   - Amazon S3, SQS, SNS
   - Amazon CloudWatch

2. **AWS CLI v2** installed and configured:
   ```bash
   aws configure get region          # Should return us-east-1
   aws sts get-caller-identity       # Verify credentials
   ```

3. **Enable Bedrock model access**:
   - Go to the [Amazon Bedrock Console](https://console.aws.amazon.com/bedrock/) in `us-east-1`
   - Navigate to Model access → Manage model access
   - Enable `Amazon Nova Pro`

## Quick Start

```bash
# Step 0: Build and publish the Strands SDK Lambda Layer (one-time)
cd shared
chmod +x build-layer.sh
./build-layer.sh
# Copy the LAYER_VERSION_ARN from the output and export it:
export STRANDS_LAYER_ARN="arn:aws:lambda:us-east-1:ACCOUNT:layer:strands-agents-layer:1"

# Deploy Lab 1: Choreography
cd ../lab1-choreography
chmod +x infra/setup.sh infra/teardown.sh
./infra/setup.sh

# Deploy Lab 2: Orchestration (independent of Lab 1)
cd ../lab2-orchestration
chmod +x infra/setup.sh infra/teardown.sh
./infra/setup.sh

# Deploy Lab 3: Extend Lab 1 with Hotel Agent (requires Lab 1)
cd ../lab3-extending-patterns
chmod +x infra/setup.sh infra/teardown.sh
./infra/setup.sh
```

## Cleanup

Run teardown in reverse order:

```bash
# Remove Lab 3 first (depends on Lab 1 infra)
cd lab3-extending-patterns && ./infra/teardown.sh

# Remove Lab 2
cd ../lab2-orchestration && ./infra/teardown.sh

# Remove Lab 1 last
cd ../lab1-choreography && ./infra/teardown.sh
```

## Project Structure

```
aws-multi-agent-patterns/
├── README.md                               ← You are here
├── shared/
│   └── build-layer.sh                      # Build & publish Strands SDK Lambda Layer
├── lab1-choreography/
│   ├── agents/
│   │   ├── planner/lambda_function.py      # Planner: validate, aggregate, decide
│   │   ├── weather/lambda_function.py      # Weather risk analysis via Bedrock
│   │   └── flight-manager/lambda_function.py  # Flight search via Bedrock
│   ├── infra/
│   │   ├── setup.sh                        # Deploy EventBridge + Lambda + S3 + SQS
│   │   └── teardown.sh
│   ├── test_event.json
│   └── README.md
├── lab2-orchestration/
│   ├── agents/
│   │   ├── planner/lambda_function.py      # Planner: extract, decide, finalize
│   │   ├── weather/lambda_function.py      # Weather analysis via Bedrock
│   │   └── flight-manager/lambda_function.py  # Flight search via Bedrock
│   ├── infra/
│   │   ├── state-machine.asl.json          # Step Functions ASL definition
│   │   ├── setup.sh                        # Deploy Step Functions + Lambda
│   │   └── teardown.sh
│   ├── test_booking.json
│   └── README.md
└── lab3-extending-patterns/
    ├── agents/
    │   └── hotel/lambda_function.py        # Hotel agent with Bedrock tool use
    ├── infra/
    │   ├── setup.sh                        # Deploy Hotel Agent + SNS
    │   └── teardown.sh
    └── README.md
```

## Choreography vs. Orchestration: When to Use Which

| Consideration | Choreography | Orchestration |
|---|---|---|
| **Coupling** | Loose — agents only know about events | Tighter — workflow definition references all agents |
| **Adding agents** | Subscribe to events; no code changes | Modify state machine definition |
| **Workflow visibility** | Implicit (trace events in CloudWatch) | Explicit (Step Functions visual graph + history) |
| **Error handling** | Per-agent retries + dead-letter queues | Centralized retries, catch blocks, timeouts |
| **Human review** | SQS queue + separate approval event | Step Functions Activity + task token |
| **Debugging** | Correlate events by bookingID across logs | Single execution view with state-by-state data |
| **Best for** | Independent services, microservices, high extensibility | Complex workflows, strict ordering, auditability |
