#!/usr/bin/env bash
# Lab 1 — Choreography Pattern: Infrastructure Setup
#
# Creates:
#   - S3 bucket for agent session state
#   - EventBridge custom event bus
#   - IAM role for Lambda agents
#   - Lambda functions (Planner, Weather, Flight Manager)
#   - EventBridge rules wiring agents to events
#
# Prerequisites:
#   - AWS CLI configured with us-east-1 region
#   - Bedrock model access for amazon.nova-pro-v1:0
#   - STRANDS_LAYER_ARN env var set (run shared/build-layer.sh first)
#
# Usage:
#   export STRANDS_LAYER_ARN="arn:aws:lambda:us-east-1:ACCOUNT:layer:strands-agents-layer:1"
#   chmod +x infra/setup.sh
#   ./infra/setup.sh

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export PROJECT_NAME="${PROJECT_NAME:-multi-agent-choreography}"
export SESSION_BUCKET="${PROJECT_NAME}-sessions-${AWS_ACCOUNT_ID}"
export EVENT_BUS_NAME="${PROJECT_NAME}-event-bus"
export MODEL_ID="${MODEL_ID:-amazon.nova-pro-v1:0}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAB_DIR="$(dirname "$SCRIPT_DIR")"

if [ -z "${STRANDS_LAYER_ARN:-}" ]; then
    echo "ERROR: STRANDS_LAYER_ARN not set."
    echo "Run shared/build-layer.sh first, then export the ARN."
    exit 1
fi

echo "============================================="
echo "  Lab 1: Choreography Pattern — Setup"
echo "============================================="
echo "Region:        $AWS_REGION"
echo "Account:       $AWS_ACCOUNT_ID"
echo "Stack name:    $PROJECT_NAME"
echo "Session bucket: $SESSION_BUCKET"
echo "Event bus:     $EVENT_BUS_NAME"
echo ""

# ── 1. S3 bucket for session state ──────────────────────────────────────────
echo ">>> Creating S3 session bucket..."
if aws s3api head-bucket --bucket "$SESSION_BUCKET" 2>/dev/null; then
    echo "    Bucket already exists."
else
    if [ "$AWS_REGION" = "us-east-1" ]; then
        aws s3api create-bucket \
            --bucket "$SESSION_BUCKET" \
            --region "$AWS_REGION"
    else
        aws s3api create-bucket \
            --bucket "$SESSION_BUCKET" \
            --region "$AWS_REGION" \
            --create-bucket-configuration LocationConstraint="$AWS_REGION"
    fi
    echo "    Created: $SESSION_BUCKET"
fi

# ── 2. EventBridge custom event bus ─────────────────────────────────────────
echo ">>> Creating EventBridge event bus..."
aws events create-event-bus --name "$EVENT_BUS_NAME" --region "$AWS_REGION" 2>/dev/null || echo "    Event bus already exists."

# ── 3. IAM role for Lambda agents ───────────────────────────────────────────
ROLE_NAME="${PROJECT_NAME}-agent-execution-role"
echo ">>> Creating IAM execution role: $ROLE_NAME"

TRUST_POLICY='{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Service": "lambda.amazonaws.com"},
    "Action": "sts:AssumeRole"
  }]
}'

ROLE_ARN=$(aws iam create-role \
    --role-name "$ROLE_NAME" \
    --assume-role-policy-document "$TRUST_POLICY" \
    --query 'Role.Arn' --output text 2>/dev/null || \
    aws iam get-role --role-name "$ROLE_NAME" --query 'Role.Arn' --output text)

echo "    Role ARN: $ROLE_ARN"

POLICY_DOC=$(cat <<POLICY
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents"
      ],
      "Resource": "arn:aws:logs:${AWS_REGION}:${AWS_ACCOUNT_ID}:*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "bedrock:InvokeModel",
        "bedrock:InvokeModelWithResponseStream",
        "bedrock:Converse",
        "bedrock:ConverseStream"
      ],
      "Resource": "arn:aws:bedrock:${AWS_REGION}::foundation-model/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject"
      ],
      "Resource": "arn:aws:s3:::${SESSION_BUCKET}/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "events:PutEvents"
      ],
      "Resource": "arn:aws:events:${AWS_REGION}:${AWS_ACCOUNT_ID}:event-bus/${EVENT_BUS_NAME}"
    }
  ]
}
POLICY
)

aws iam put-role-policy \
    --role-name "$ROLE_NAME" \
    --policy-name "${PROJECT_NAME}-agent-policy" \
    --policy-document "$POLICY_DOC"

echo "    Waiting for role propagation..."
sleep 10

# ── 4. Deploy Lambda functions ──────────────────────────────────────────────
deploy_agent() {
    local agent_name=$1
    local agent_dir=$2
    local function_name="${PROJECT_NAME}-${agent_name}"

    echo ">>> Deploying Lambda: $function_name"

    local zip_file="/tmp/${function_name}.zip"
    (cd "$agent_dir" && zip -j "$zip_file" lambda_function.py)

    if aws lambda get-function --function-name "$function_name" 2>/dev/null; then
        aws lambda update-function-code \
            --function-name "$function_name" \
            --zip-file "fileb://$zip_file" > /dev/null
        echo "    Updated existing function."
    else
        aws lambda create-function \
            --function-name "$function_name" \
            --runtime python3.13 \
            --handler lambda_function.lambda_handler \
            --role "$ROLE_ARN" \
            --timeout 60 \
            --memory-size 512 \
            --layers "$STRANDS_LAYER_ARN" \
            --environment "Variables={EVENT_BUS_NAME=$EVENT_BUS_NAME,SESSION_BUCKET=$SESSION_BUCKET,MODEL_ID=$MODEL_ID}" \
            --zip-file "fileb://$zip_file" > /dev/null
        echo "    Created new function."
    fi

    rm -f "$zip_file"
    echo "    Done: $function_name"
}

deploy_agent "planner-agent" "$LAB_DIR/agents/planner"
deploy_agent "weather-agent" "$LAB_DIR/agents/weather"
deploy_agent "flight-manager-agent" "$LAB_DIR/agents/flight-manager"

# ── 5. EventBridge rules ───────────────────────────────────────────────────

create_rule() {
    local rule_name=$1
    local event_pattern=$2
    local target_function=$3
    local function_name="${PROJECT_NAME}-${target_function}"

    echo ">>> Creating EventBridge rule: $rule_name -> $function_name"

    aws events put-rule \
        --name "$rule_name" \
        --event-bus-name "$EVENT_BUS_NAME" \
        --event-pattern "$event_pattern" \
        --state ENABLED \
        --region "$AWS_REGION" > /dev/null

    FUNCTION_ARN=$(aws lambda get-function \
        --function-name "$function_name" \
        --query 'Configuration.FunctionArn' --output text)

    aws events put-targets \
        --rule "$rule_name" \
        --event-bus-name "$EVENT_BUS_NAME" \
        --targets "Id=1,Arn=$FUNCTION_ARN" \
        --region "$AWS_REGION" > /dev/null

    RULE_ARN="arn:aws:events:${AWS_REGION}:${AWS_ACCOUNT_ID}:rule/${EVENT_BUS_NAME}/${rule_name}"

    aws lambda add-permission \
        --function-name "$FUNCTION_ARN" \
        --statement-id "Allow-${rule_name}" \
        --action lambda:InvokeFunction \
        --principal events.amazonaws.com \
        --source-arn "$RULE_ARN" 2>/dev/null || true

    echo "    Done."
}

# Planner receives TravelRequestSubmitted
create_rule "PlannerTravelRequest" \
    '{"source":["workshop.travel-request"],"detail-type":["TravelRequestSubmitted"]}' \
    "planner-agent"

# Weather receives DatesFinalized
create_rule "WeatherDatesFinalized" \
    '{"source":["workshop.planner-agent"],"detail-type":["DatesFinalized"]}' \
    "weather-agent"

# Flight Manager receives DatesFinalized
create_rule "FlightDatesFinalized" \
    '{"source":["workshop.planner-agent"],"detail-type":["DatesFinalized"]}' \
    "flight-manager-agent"

# Planner receives WeatherAnalysisCompleted
create_rule "PlannerWeatherResult" \
    '{"source":["workshop.weather-agent"],"detail-type":["WeatherAnalysisCompleted"]}' \
    "planner-agent"

# Planner receives FlightSearchCompleted
create_rule "PlannerFlightResult" \
    '{"source":["workshop.flight-manager-agent"],"detail-type":["FlightSearchCompleted"]}' \
    "planner-agent"

# Planner receives HumanApprovalDecision
create_rule "HumanApprovalRule" \
    '{"source":["workshop.human-review"],"detail-type":["HumanApprovalDecision"]}' \
    "planner-agent"

# ── 6. SQS queue for human-in-the-loop review ──────────────────────────────
echo ">>> Creating SQS queue for human review..."
QUEUE_URL=$(aws sqs create-queue \
    --queue-name "${PROJECT_NAME}-human-review" \
    --query 'QueueUrl' --output text 2>/dev/null || \
    aws sqs get-queue-url --queue-name "${PROJECT_NAME}-human-review" --query 'QueueUrl' --output text)

QUEUE_ARN=$(aws sqs get-queue-attributes \
    --queue-url "$QUEUE_URL" \
    --attribute-names QueueArn \
    --query 'Attributes.QueueArn' --output text)

echo "    Queue URL: $QUEUE_URL"

aws events put-rule \
    --name "HumanReviewRule" \
    --event-bus-name "$EVENT_BUS_NAME" \
    --event-pattern '{"source":["workshop.planner-agent"],"detail-type":["HumanReviewRequired"]}' \
    --state ENABLED \
    --region "$AWS_REGION" > /dev/null

aws events put-targets \
    --rule "HumanReviewRule" \
    --event-bus-name "$EVENT_BUS_NAME" \
    --targets "Id=1,Arn=$QUEUE_ARN" \
    --region "$AWS_REGION" > /dev/null

aws sqs set-queue-attributes \
    --queue-url "$QUEUE_URL" \
    --attributes "{\"Policy\":\"{\\\"Version\\\":\\\"2012-10-17\\\",\\\"Statement\\\":[{\\\"Effect\\\":\\\"Allow\\\",\\\"Principal\\\":{\\\"Service\\\":\\\"events.amazonaws.com\\\"},\\\"Action\\\":\\\"sqs:SendMessage\\\",\\\"Resource\\\":\\\"$QUEUE_ARN\\\"}]}\"}"

echo "    SQS wired to HumanReviewRequired events."

# ── 7. CloudWatch monitoring rule ───────────────────────────────────────────
echo ">>> Creating catch-all monitoring rule..."
LOG_GROUP="/aws/events/${PROJECT_NAME}-monitor"

aws logs create-log-group --log-group-name "$LOG_GROUP" 2>/dev/null || true

aws events put-rule \
    --name "CatchAllEventsRule" \
    --event-bus-name "$EVENT_BUS_NAME" \
    --event-pattern '{"source":["workshop.travel-request","workshop.planner-agent","workshop.weather-agent","workshop.flight-manager-agent","workshop.human-review"]}' \
    --state ENABLED \
    --region "$AWS_REGION" > /dev/null

aws events put-targets \
    --rule "CatchAllEventsRule" \
    --event-bus-name "$EVENT_BUS_NAME" \
    --targets "Id=1,Arn=arn:aws:logs:${AWS_REGION}:${AWS_ACCOUNT_ID}:log-group:${LOG_GROUP}" \
    --region "$AWS_REGION" > /dev/null

aws logs put-resource-policy \
    --policy-name "${PROJECT_NAME}-EventBridgeLogsPolicy" \
    --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"events.amazonaws.com\"},\"Action\":[\"logs:CreateLogStream\",\"logs:PutLogEvents\"],\"Resource\":\"arn:aws:logs:${AWS_REGION}:${AWS_ACCOUNT_ID}:log-group:${LOG_GROUP}:*\"}]}" 2>/dev/null || true

echo "    Monitoring log group: $LOG_GROUP"

echo ""
echo "============================================="
echo "  Setup complete!"
echo "============================================="
echo ""
echo "To test, publish a TravelRequestSubmitted event:"
echo ""
echo "  aws events put-events --entries '[{"
echo '    "Source": "workshop.travel-request",'
echo '    "DetailType": "TravelRequestSubmitted",'
echo "    \"Detail\": \"{\\\"bookingID\\\":\\\"test-001\\\",\\\"userId\\\":\\\"user-1\\\",\\\"origin\\\":\\\"LAX\\\",\\\"destination\\\":\\\"Miami\\\",\\\"travel_dates\\\":{\\\"start\\\":\\\"2026-09-20\\\",\\\"end\\\":\\\"2026-09-23\\\"},\\\"travelers\\\":2,\\\"budget\\\":1000,\\\"airline_preference\\\":\\\"American\\\",\\\"interests\\\":[\\\"beaches\\\",\\\"nightlife\\\"]}\","
echo "    \"EventBusName\": \"$EVENT_BUS_NAME\""
echo "  }]' --region $AWS_REGION"
echo ""
echo "Monitor logs:"
echo "  aws logs tail /aws/lambda/${PROJECT_NAME}-planner-agent --follow"
echo "  aws logs tail /aws/lambda/${PROJECT_NAME}-weather-agent --follow"
echo "  aws logs tail /aws/lambda/${PROJECT_NAME}-flight-manager-agent --follow"
