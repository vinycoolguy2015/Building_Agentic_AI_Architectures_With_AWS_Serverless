# Lab 3: Extending Multi-Agent Patterns

## What It Does

This lab demonstrates how to **extend an event-driven choreography** by adding a new Hotel Recommendation Agent to the system from Lab 1 — **without modifying any existing agent code**. This is the key extensibility advantage of the choreography pattern.

The Hotel Agent:
1. **Listens** for `FinalBookingCompleted` events (emitted by the Planner when a booking is approved).
2. **Searches** a hotel database using Bedrock tool use (`find_hotels` tool).
3. **Sends** a humorous email with hotel recommendations via Amazon SNS (`send_email` tool).
4. **Publishes** a `HotelRecommendationsReady` event for any downstream agents.

### What Makes This Interesting

- **Zero changes to existing agents** — the Planner, Weather, and Flight Manager agents are completely untouched.
- **Multi-tool agent** — the Hotel Agent uses Bedrock's tool-use capability (Converse API with `toolConfig`) to call two different tools within a single conversation turn.
- **Event-driven extensibility** — the agent joins the system by subscribing to an existing event, demonstrating how choreography scales organically.

### Architecture (Lab 1 + Hotel Agent)

```
                         ┌─────────────────┐
                         │  User / Client   │
                         └────────┬─────────┘
                                  │ TravelRequestSubmitted
                         ┌────────▼─────────┐
                         │   EventBridge     │
                         └──┬─────┬─────┬───┘
                            │     │     │
    ┌───────────┐  ┌───────▼──┐  │  ┌──▼───────────┐
    │  Planner  ◄──┤ Weather  │  │  │ Flight Mgr   │
    │  Agent    │  │ Agent    │  │  │ Agent         │
    └─────┬─────┘  └──────────┘  │  └──────────────┘
          │                      │
          │ FinalBookingCompleted│
          │                      │
    ┌─────▼──────────────────────▼───┐
    │         EventBridge            │
    └────────────┬───────────────────┘
                 │
          ┌──────▼──────┐
          │ Hotel Agent │ ◄── NEW (Lab 3)
          │    (λ)      │
          └──┬──────┬───┘
             │      │
     find_hotels  send_email
     (Bedrock     (SNS)
      tool use)
```

### Hotel Agent Built with Strands SDK

Strands is a lightweight Python framework that works exceptionally well with AWS Lambda's execution model. The framework leverages Amazon S3 for durable session persistence, enabling agents to maintain conversation context across multiple Lambda invocations despite Lambda's stateless, ephemeral compute environment. This approach allows agents to maintain stateful conversations while Lambda functions remain lightweight and independently scalable.

#### Anatomy of the Hotel Agent

The Hotel Agent demonstrates the same four core components as the agents in Labs 1 and 2:

1. **Personality** (system prompt) — instructs the agent to be humorous, creative, and pun-filled when writing hotel recommendation emails. The personality is what makes this agent's output entertaining.
2. **Memory** — uses S3 session state from the Lab 1 infrastructure, though each hotel lookup is typically a single-turn interaction.
3. **Tools** (`@tool` decorated functions):
   - `find_hotels` — searches a deterministic hotel database by destination and budget
   - `send_email` — publishes a humorous recommendation email via Amazon SNS
   - `publish_event` — emits `HotelRecommendationsReady` to EventBridge
4. **Reason-action loop** — Strands handles the full loop: the agent calls `find_hotels` to get options, then `send_email` to notify the traveler, then `publish_event` to signal downstream — all orchestrated automatically by the framework.

The Hotel Agent shares the same **Strands Lambda Layer** (built via `shared/build-layer.sh`) as the other agents.

## Files

```
lab3-extending-patterns/
├── agents/
│   └── hotel/
│       └── lambda_function.py      # Hotel agent with 2 Bedrock tools
├── infra/
│   ├── setup.sh                    # Deploy Hotel Agent + SNS (uses Lab 1 infra)
│   └── teardown.sh                 # Remove only Hotel Agent resources
└── README.md
```

## Prerequisites

1. **Lab 1 must be deployed first** — this lab extends that infrastructure.
2. **AWS Account** with Amazon Bedrock, Lambda, EventBridge, and SNS access.
3. **AWS CLI v2** configured with `us-east-1` region.
4. **Strands SDK Lambda Layer** — must already be built (same layer used by Lab 1):
   ```bash
   export STRANDS_LAYER_ARN="<ARN from shared/build-layer.sh output>"
   ```

## Setup

```bash
cd lab3-extending-patterns

# Ensure PROJECT_NAME matches your Lab 1 deployment
export PROJECT_NAME=multi-agent-choreography

# Set the Strands Layer ARN (same one used in Lab 1)
export STRANDS_LAYER_ARN="arn:aws:lambda:us-east-1:ACCOUNT:layer:strands-agents-layer:1"

# Deploy the Hotel Agent
chmod +x infra/setup.sh
./infra/setup.sh
```

The setup script will:
1. Create an SNS topic for hotel recommendation emails.
2. Prompt for your email address to subscribe (optional but recommended — you'll receive a funny hotel email!).
3. Deploy the Hotel Agent Lambda function.
4. Create an EventBridge rule to trigger on `FinalBookingCompleted` events.

## Test the Flow

### 1. Trigger a Full Booking from Lab 1

Run the same test event from Lab 1 — but use a new `bookingID`:

```bash
export AWS_REGION=us-east-1
export PROJECT_NAME=multi-agent-choreography
export EVENT_BUS_NAME="${PROJECT_NAME}-event-bus"

aws events put-events --entries '[
  {
    "Source": "workshop.travel-request",
    "DetailType": "TravelRequestSubmitted",
    "Detail": "{\"bookingID\":\"hotel-test-001\",\"userId\":\"workshop-participant\",\"origin\":\"LAX\",\"destination\":\"Miami\",\"travel_dates\":{\"start\":\"2026-09-20\",\"end\":\"2026-09-23\"},\"travelers\":2,\"budget\":1000,\"airline_preference\":\"American\",\"interests\":[\"beaches\",\"nightlife\"]}",
    "EventBusName": "'$EVENT_BUS_NAME'"
  }
]' --region $AWS_REGION
```

### 2. Monitor the Hotel Agent

```bash
aws logs tail /aws/lambda/${PROJECT_NAME}-hotel-agent --follow
```

You should see:
1. Hotel Agent receives `FinalBookingCompleted` event
2. Agent calls `find_hotels` tool for Miami hotels within budget
3. Agent calls `send_email` tool with a humorous email
4. Agent publishes `HotelRecommendationsReady` event

### 3. Check Your Email

If you subscribed during setup, you'll receive a funny email like:

```
Subject: Your Miami Hotel Options (Prepare to be Amazed... or Amused!)

Hey there, beach-bound traveler!

So you're heading to Miami with a budget of $333 per night?
Let me tell you about some places where you can rest your sun-kissed head...

Hampton Inn Miami Beach - $150/night (Rating: 4.0)
Budget Inn South Beach - $80/night (Rating: 3.5)
The Fontainebleau - $350/night (Rating: 4.8)

Pro tip: Use the money you save to buy extra sunscreen!

- Your Friendly Neighborhood Hotel Agent
```

## How the Hotel Agent's Reason-Action Loop Works

The Strands SDK handles the full reasoning loop automatically. Under the hood, Strands uses the Bedrock Converse API with auto-generated `toolConfig` from your `@tool` functions:

```
Prompt → Strands Agent → BedrockModel (Converse API with tool definitions)
    ↓
Model returns tool_use stop reason + tool call (e.g., find_hotels)
    ↓
Strands executes the matching @tool function automatically
    ↓
Tool result fed back to model
    ↓
Model returns next tool call (send_email) or final text response
    ↓
Loop continues until model produces final text
```

You don't write any of the loop logic — Strands handles parsing tool calls, dispatching to the right `@tool` function, formatting results, and feeding them back. The model decides when and how to use tools based on the system prompt and conversation context.

## Teardown

```bash
chmod +x infra/teardown.sh
./infra/teardown.sh
```

This only removes Hotel Agent resources. Lab 1 infrastructure is untouched.

## Key Takeaway

Adding the Hotel Agent required **zero changes** to the Planner, Weather, or Flight Manager agents. The agent simply subscribes to an existing event (`FinalBookingCompleted`) and starts operating. This is the core strength of choreography: **new capabilities are added by creating new agents that react to existing events**, not by modifying a central workflow definition.

This contrasts with the orchestration pattern (Lab 2), where adding a hotel step would require modifying the Step Functions state machine ASL definition to include a new state and update the workflow graph.
