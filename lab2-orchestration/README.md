# Lab 2: Orchestration Pattern

## What It Does

This lab demonstrates the **orchestration pattern** for multi-agent systems using AWS Step Functions, AWS Lambda, and Amazon Bedrock.

In the orchestration pattern, a **central workflow** (Step Functions state machine) explicitly coordinates the sequence of agent activities. The execution order, branching logic, parallel execution, error handling, and retries are all managed by the orchestrator — not by the agents themselves.

### Travel Booking Scenario

The same travel booking use case from Lab 1, but with centralized coordination:

1. **PlannerExtract** — Step Functions invokes the Planner Agent to validate and extract trip details.
2. **ParallelWeatherAndFlight** — Step Functions runs the Weather Agent and Flight Manager Agent **in parallel**, waiting for both to complete.
3. **PlannerAnalyzeAndBook** — Step Functions passes combined results to the Planner Agent for a booking decision.
4. **CheckPlannerDecision** — A Choice state routes to auto-approve or human review.
5. **WaitForHuman** — If escalated, Step Functions pauses via an Activity (not SQS) and waits up to 1 hour for a human decision.
6. **PlannerFinalizeBooking** — After human approval, the Planner finalizes the booking.

### Architecture

```
                    ┌──────────────────┐
                    │  User / Client   │
                    └────────┬─────────┘
                             │ StartExecution (JSON input)
                    ┌────────▼─────────┐
                    │  Step Functions   │
                    │  State Machine    │
                    └────────┬─────────┘
                             │
              ┌──────────────▼──────────────┐
              │      PlannerExtract         │
              │      (Lambda invoke)        │
              └──────────────┬──────────────┘
                             │
              ┌──────────────▼──────────────┐
              │  ParallelWeatherAndFlight   │
              │  ┌──────────┬──────────┐    │
              │  │ Weather  │  Flight  │    │
              │  │ Agent(λ) │  Mgr(λ)  │    │
              │  └──────────┴──────────┘    │
              └──────────────┬──────────────┘
                             │
              ┌──────────────▼──────────────┐
              │    PlannerAnalyzeAndBook     │
              └──────────────┬──────────────┘
                             │
              ┌──────────────▼──────────────┐
              │     CheckPlannerDecision     │
              └───┬─────────────────────┬───┘
          "booked"│                     │"needs_human_review"
              ┌───▼───┐          ┌──────▼──────┐
              │Success│          │WaitForHuman │
              └───────┘          │ (Activity)  │
                                 └──────┬──────┘
                                        │
                              ┌─────────▼─────────┐
                              │PlannerFinalize     │
                              │Booking (Lambda)    │
                              └─────────┬──────────┘
                                        │
                                 ┌──────▼──────┐
                                 │   Success   │
                                 └─────────────┘
```

### Key Characteristics

| Aspect | Orchestration Behavior |
|---|---|
| Coordination | Centralized — Step Functions defines the entire workflow |
| Visibility | Complete audit trail in execution history; visual graph in console |
| Parallel execution | Explicitly managed — orchestrator waits for all branches |
| Error handling | Built-in retries with exponential backoff, catch blocks, timeouts |
| State management | Maintained by Step Functions execution context, not individual agents |
| Human-in-the-loop | Step Functions Activities — pause execution, no polling needed |

### Agents Built with Strands SDK

Strands is a lightweight Python framework that works exceptionally well with AWS Lambda's execution model. The framework leverages Amazon S3 for durable session persistence, enabling agents to maintain conversation context across multiple Lambda invocations despite Lambda's stateless, ephemeral compute environment. This approach allows agents to maintain stateful conversations while Lambda functions remain lightweight and independently scalable.

#### Anatomy of an Agent

Each agent in this lab has four core components:

1. **Personality** (system prompt) — defines the agent's role and how it should process requests. For example, the Weather Agent's prompt tells it to analyze conditions and assess travel risk.
2. **Memory** — in the orchestration pattern, Step Functions manages workflow state, so agents here don't need S3 session persistence. Each Lambda invocation is a single turn.
3. **Tools** (`@tool` decorated functions) — Python functions exposed to the model. Strands auto-generates JSON schemas from type hints and docstrings:
   - **Planner**: `extract_travel_details`, `analyze_and_decide`, `finalize_booking`
   - **Weather**: `get_weather_forecast`, `analyze_travel_risk`, `generate_recommendations`
   - **Flight Manager**: `search_flights`, `evaluate_options`, `check_availability`
4. **Reason-action loop** — handled automatically by Strands. The `Agent` class sends the prompt to the model, parses tool-call responses, executes the matching `@tool` function, feeds the result back, and repeats until the model produces a final text response.

In Lab 2, agents receive an `action` parameter from Step Functions and return structured JSON so the state machine can route the workflow. The Strands agent handles the reasoning; Step Functions handles the coordination.

All agents share a common **Strands Lambda Layer** (built via `shared/build-layer.sh`).

### Choreography vs. Orchestration

| Dimension | Choreography (Lab 1) | Orchestration (Lab 2) |
|---|---|---|
| Control | Decentralized (events) | Centralized (state machine) |
| Workflow visibility | Implicit (emergent from event subscriptions) | Explicit (visual ASL definition) |
| Adding agents | Subscribe to events; no code changes | Modify state machine definition |
| Debugging | Trace events across CloudWatch logs | Step Functions visual execution history |
| Error handling | EventBridge retries + DLQ | Step Functions retries + catch blocks |
| Human review | SQS queue + manual event | Step Functions Activity + task token |

## Files

```
lab2-orchestration/
├── agents/
│   ├── planner/
│   │   └── lambda_function.py      # Planner: extract, decide, finalize
│   ├── weather/
│   │   └── lambda_function.py      # Weather analysis via Bedrock
│   └── flight-manager/
│       └── lambda_function.py      # Flight search via Bedrock
├── infra/
│   ├── state-machine.asl.json      # Step Functions ASL definition
│   ├── setup.sh                    # Deploy all AWS resources
│   └── teardown.sh                 # Clean up all AWS resources
├── test_booking.json               # Sample high-risk booking input
└── README.md
```

## Prerequisites

1. **AWS Account** with the following services enabled:
   - Amazon Bedrock (with `amazon.nova-pro-v1:0` [Nova Pro] model access enabled)
   - AWS Lambda, AWS Step Functions, Amazon CloudWatch
2. **AWS CLI v2** configured with `us-east-1` region
3. **IAM permissions** to create Lambda functions, IAM roles, Step Functions state machines and activities
4. **Strands SDK Lambda Layer** — build and publish it first:
   ```bash
   cd ../shared && chmod +x build-layer.sh && ./build-layer.sh
   export STRANDS_LAYER_ARN="<ARN from output>"
   ```

## Setup

```bash
cd lab2-orchestration

# Verify region
aws configure get region    # Should be us-east-1

# Set the Strands Layer ARN (from shared/build-layer.sh output)
export STRANDS_LAYER_ARN="arn:aws:lambda:us-east-1:ACCOUNT:layer:strands-agents-layer:1"

# Deploy all infrastructure
chmod +x infra/setup.sh
./infra/setup.sh
```

The setup script creates:
- IAM roles for Lambda and Step Functions
- 3 Lambda functions (Planner, Weather, Flight Manager)
- Step Functions Activity for human review
- Step Functions state machine with the full ASL workflow

## Test the Flow

### 1. Start a Booking Execution

```bash
export AWS_REGION=us-east-1
export PROJECT_NAME=multi-agent-orchestration

STATE_MACHINE_ARN=$(aws stepfunctions list-state-machines \
  --query "stateMachines[?name=='travel-booking-orchestration'].stateMachineArn | [0]" \
  --output text)

EXEC_ARN=$(aws stepfunctions start-execution \
  --state-machine-arn "$STATE_MACHINE_ARN" \
  --input file://test_booking.json \
  --name "high-risk-test-$(date +%s)" \
  --query executionArn --output text)

echo "Execution ARN: $EXEC_ARN"
```

### 2. Monitor in Step Functions Console

Open the Step Functions Console, find `travel-booking-orchestration`, and click on your execution. The visual graph shows:
- **Green** = completed states
- **Blue** = currently executing/waiting
- **Gray** = not yet reached

### 3. Monitor via CLI

```bash
# Check execution status
aws stepfunctions describe-execution \
  --execution-arn "$EXEC_ARN" \
  --query '{Status:status,StartDate:startDate}'

# View execution history
aws stepfunctions get-execution-history \
  --execution-arn "$EXEC_ARN" \
  --max-items 20 \
  --query 'events[*].{Type:type,Timestamp:timestamp,State:stateEnteredEventDetails.name}' \
  --output table
```

### 4. Handle Human Review

When the execution reaches `WaitForHuman`, poll for the task:

```bash
ACTIVITY_ARN=$(aws stepfunctions list-activities \
  --query "activities[?contains(name, 'human-review')].activityArn | [0]" \
  --output text)

# This blocks until a task is available
TASK=$(aws stepfunctions get-activity-task \
  --activity-arn "$ACTIVITY_ARN" \
  --query '{TaskToken:taskToken,Input:input}' \
  --output json)

echo "$TASK"
```

### 5. Send Approval Decision

```bash
# Extract the task token from the previous command output
TASK_TOKEN="<paste-task-token-here>"

aws stepfunctions send-task-success \
  --task-token "$TASK_TOKEN" \
  --task-output '{
    "decision": "approved",
    "reason": "Approved despite weather risks — customer accepts",
    "approved_by": "workshop-participant"
  }'
```

### 6. Verify Completion

```bash
aws stepfunctions describe-execution \
  --execution-arn "$EXEC_ARN" \
  --query '{Status:status,Output:output}'
```

## Teardown

```bash
chmod +x infra/teardown.sh
./infra/teardown.sh
```

## Key Takeaway

The orchestration pattern provides **centralized control and visibility**. The entire workflow is defined in a single ASL document, making it easy to understand, debug, and audit. Step Functions handles retries, timeouts, and parallel execution automatically.

The tradeoff: adding new agents requires **modifying the state machine definition**, unlike choreography where agents join by subscribing to events. The orchestration pattern is best when workflows require strict sequencing, conditional branching, or guaranteed execution order.
