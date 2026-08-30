# Lab 1: Choreography Pattern

## What It Does

This lab demonstrates the **choreography pattern** for multi-agent systems using Amazon EventBridge, AWS Lambda, Amazon Bedrock, and Amazon S3.

In the choreography pattern, agents coordinate by **reacting to events** rather than relying on a single central controller. Each agent is triggered by events on an EventBridge custom event bus and operates independently. Shared identifiers (like `bookingID`) keep the workflow aligned across agents.

### Travel Booking Scenario

A travel request triggers a cascade of events through three agents:

1. **Planner Agent** receives the travel request, validates details, and publishes a `DatesFinalized` event.
2. **Weather Agent** and **Flight Manager Agent** receive `DatesFinalized` **in parallel** — they analyze weather risks and search flights independently.
3. **Planner Agent** receives both results, aggregates them, and makes a booking decision:
   - **Low risk + within budget** → auto-approves → `BookingFinalized`
   - **High risk or over budget** → escalates → `HumanReviewRequired` (routed to an SQS queue)
4. A human reviewer can approve or reject via a `HumanApprovalDecision` event, which the Planner handles to complete or cancel the booking.

### Architecture

```
                         ┌─────────────────┐
                         │  User / Client   │
                         └────────┬─────────┘
                                  │ TravelRequestSubmitted
                         ┌────────▼─────────┐
                         │   EventBridge     │
                         │  (Custom Bus)     │
                         └──┬─────┬─────┬───┘
                            │     │     │
               ┌────────────▼┐    │   ┌─▼────────────────┐
               │  Planner    │    │   │  (catch-all to   │
               │  Agent (λ)  │    │   │   CloudWatch)    │
               └──────┬──────┘    │   └──────────────────┘
                      │ DatesFinalized
              ┌───────▼───────┐
              │  EventBridge   │
              └──┬─────────┬──┘
        ┌───────▼──┐   ┌──▼──────────┐
        │ Weather  │   │ Flight Mgr  │
        │ Agent (λ)│   │ Agent (λ)   │
        └────┬─────┘   └──────┬──────┘
             │ Weather         │ FlightSearch
             │ Completed       │ Completed
        ┌────▼─────────────────▼─────┐
        │       EventBridge          │
        └────────────┬───────────────┘
                     │
              ┌──────▼──────┐
              │   Planner   │──── BookingFinalized (auto-approve)
              │   Agent (λ) │──── HumanReviewRequired → SQS Queue
              └─────────────┘
```

### Agents Built with Strands SDK

Strands is a lightweight Python framework that works exceptionally well with AWS Lambda's execution model. The framework leverages Amazon S3 for durable session persistence, enabling agents to maintain conversation context across multiple Lambda invocations despite Lambda's stateless, ephemeral compute environment. This approach allows agents to maintain stateful conversations while Lambda functions remain lightweight and independently scalable.

#### Anatomy of an Agent

Each agent in this lab has four core components:

1. **Personality** (system prompt) — defines the agent's role, tone, and decision-making guidelines. For example, the Planner Agent's prompt tells it to aggregate weather and flight results and make booking decisions.
2. **Memory** (S3 session state) — `S3SessionManager` persists conversation history to an S3 bucket keyed by `bookingID`, so the Planner can recall earlier context when a second event (e.g., `FlightSearchCompleted`) arrives in a separate Lambda invocation.
3. **Tools** (`@tool` decorated functions) — Python functions exposed to the model. The Strands SDK auto-generates JSON schemas from the type hints and docstrings. Each agent has its own tools:
   - **Planner**: `extract_travel_details`, `publish_event`, `analyze_and_decide`
   - **Weather**: `get_weather_forecast`, `analyze_travel_risk`, `publish_event`
   - **Flight Manager**: `search_flights`, `evaluate_options`, `publish_event`
4. **Reason-action loop** — handled automatically by Strands. The `Agent` class sends the prompt to the model, parses tool-call responses, executes the matching `@tool` function, feeds the result back, and repeats until the model produces a final text response.

#### Code Pattern

```python
from strands import Agent, tool
from strands.models.bedrock import BedrockModel
from strands.agent.session_manager import S3SessionManager

@tool
def my_tool(param: str) -> dict:
    """Tool description — Strands auto-generates the JSON schema."""
    return {"result": param}

model = BedrockModel(model_id="amazon.nova-pro-v1:0", region_name="us-east-1")
session_manager = S3SessionManager(bucket_name="session-bucket", session_id="booking-123")

agent = Agent(
    model=model,
    tools=[my_tool],
    session_manager=session_manager,
    system_prompt="You are a helpful travel agent..."
)
response = agent("Process this travel request...")
```

All agents share a common **Strands Lambda Layer** (built via `shared/build-layer.sh`) so the Strands SDK doesn't need to be bundled into each deployment package.

### Key Characteristics

| Aspect | Choreography Behavior |
|---|---|
| Coordination | Decentralized — agents react to events, no central controller |
| Agent coupling | Loose — agents don't know about each other, only events |
| State management | Distributed — each agent stores its own state in S3 by bookingID |
| Extensibility | Add new agents by subscribing them to events; no existing code changes |
| Error handling | EventBridge retries + dead-letter queues; agents retry independently |
| Scalability | Each Lambda scales independently based on event volume |

## Files

```
lab1-choreography/
├── agents/
│   ├── planner/
│   │   └── lambda_function.py      # Planner: validate, aggregate, decide
│   ├── weather/
│   │   └── lambda_function.py      # Weather analysis via Bedrock
│   └── flight-manager/
│       └── lambda_function.py      # Flight search via Bedrock
├── infra/
│   ├── setup.sh                    # Deploy all AWS resources
│   └── teardown.sh                 # Clean up all AWS resources
├── test_event.json                 # Sample travel request event
└── README.md
```

## Prerequisites

1. **AWS Account** with the following services enabled:
   - Amazon Bedrock (with `amazon.nova-pro-v1:0` [Nova Pro] model access enabled)
   - AWS Lambda, Amazon EventBridge, Amazon S3, Amazon SQS, Amazon CloudWatch
2. **AWS CLI v2** configured with `us-east-1` region
3. **IAM permissions** to create Lambda functions, IAM roles, EventBridge rules, S3 buckets, and SQS queues
4. **Strands SDK Lambda Layer** — build and publish it first:
   ```bash
   cd ../shared && chmod +x build-layer.sh && ./build-layer.sh
   export STRANDS_LAYER_ARN="<ARN from output>"
   ```

## Setup

```bash
cd lab1-choreography

# Verify region
aws configure get region    # Should be us-east-1

# Set the Strands Layer ARN (from shared/build-layer.sh output)
export STRANDS_LAYER_ARN="arn:aws:lambda:us-east-1:ACCOUNT:layer:strands-agents-layer:1"

# Deploy all infrastructure
chmod +x infra/setup.sh
./infra/setup.sh
```

The setup script creates:
- S3 bucket for agent session state
- EventBridge custom event bus with 8 rules
- IAM execution role for Lambda functions
- 3 Lambda functions (Planner, Weather, Flight Manager)
- SQS queue for human-in-the-loop review
- CloudWatch log group for event monitoring

## Test the Flow

### 1. Send a Travel Request

```bash
export AWS_REGION=us-east-1
export PROJECT_NAME=multi-agent-choreography
export EVENT_BUS_NAME="${PROJECT_NAME}-event-bus"

aws events put-events --entries '[
  {
    "Source": "workshop.travel-request",
    "DetailType": "TravelRequestSubmitted",
    "Detail": "{\"bookingID\":\"test-001\",\"userId\":\"workshop-participant\",\"origin\":\"LAX\",\"destination\":\"Miami\",\"travel_dates\":{\"start\":\"2026-09-20\",\"end\":\"2026-09-23\"},\"travelers\":2,\"budget\":1000,\"airline_preference\":\"American\",\"interests\":[\"beaches\",\"nightlife\",\"culture\"]}",
    "EventBusName": "'$EVENT_BUS_NAME'"
  }
]' --region $AWS_REGION
```

### 2. Send a High-Risk Request (Triggers Human Review)

This request goes to Denver in winter with a tight budget — the weather agent will detect thunderstorms (HIGH risk) and the planner will escalate to human review instead of auto-approving.

```bash
aws events put-events --entries '[
  {
    "Source": "workshop.travel-request",
    "DetailType": "TravelRequestSubmitted",
    "Detail": "{\"bookingID\":\"review-001\",\"userId\":\"workshop-participant\",\"origin\":\"LAX\",\"destination\":\"Denver\",\"travel_dates\":{\"start\":\"2026-12-01\",\"end\":\"2026-12-05\"},\"travelers\":3,\"budget\":400,\"airline_preference\":\"United\",\"interests\":[\"skiing\",\"mountains\"]}",
    "EventBusName": "'$EVENT_BUS_NAME'"
  }
]' --region $AWS_REGION
```

### 3. Monitor Agent Logs

```bash
# Planner agent logs
aws logs tail /aws/lambda/${PROJECT_NAME}-planner-agent --follow

# Weather agent logs (in another terminal)
aws logs tail /aws/lambda/${PROJECT_NAME}-weather-agent --follow

# Flight manager logs (in another terminal)
aws logs tail /aws/lambda/${PROJECT_NAME}-flight-manager-agent --follow
```

### 4. Monitor All Events (CloudWatch Insights)

```
fields @timestamp, @message
| parse @message /"detail-type":"(?<event_type>[^"]+)"/
| parse @message /"source":"(?<source>[^"]+)"/
| parse @message /"bookingID":"(?<bookingID>[^"]+)"/
| display @timestamp, source, event_type, bookingID
| filter bookingID = "test-001"
| sort @timestamp asc
```

### 5. Check Human Review Queue (if escalated)

```bash
QUEUE_URL=$(aws sqs get-queue-url --queue-name ${PROJECT_NAME}-human-review --query QueueUrl --output text)

# Read the review message
aws sqs receive-message --queue-url $QUEUE_URL --max-number-of-messages 1
```

### 6. Send Human Approval

```bash
aws events put-events --entries '[
  {
    "Source": "workshop.human-review",
    "DetailType": "HumanApprovalDecision",
    "Detail": "{\"bookingID\":\"review-001\",\"decision\":\"approved\",\"reviewer\":\"workshop-admin\",\"timestamp\":\"2026-12-01T10:30:00Z\",\"notes\":\"Approved despite weather risks — traveler accepts conditions\"}",
    "EventBusName": "'$EVENT_BUS_NAME'"
  }
]' --region $AWS_REGION
```

## Teardown

```bash
chmod +x infra/teardown.sh
./infra/teardown.sh
```

## Key Takeaway

The choreography pattern excels at **loose coupling** and **independent extensibility**. New agents join the system by subscribing to events — no existing agent code needs to change. Lab 3 demonstrates this by adding a Hotel Agent without modifying any existing agents.

The tradeoff: the overall workflow is **implicit** (emergent from event subscriptions), making it harder to visualize and debug compared to the **explicit workflow** of the orchestration pattern in Lab 2.
