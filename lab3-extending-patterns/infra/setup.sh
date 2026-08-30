#!/usr/bin/env bash
# Lab 3 — Extending Multi-Agent Patterns: Add Hotel Agent
#
# This script adds a Hotel Recommendation Agent to the choreography
# system from Lab 1. It does NOT modify any existing agents — it
# only creates new resources:
#   - SNS topic for email notifications
#   - Lambda function for the Hotel Agent
#   - EventBridge rule to trigger on FinalBookingCompleted events
#   - IAM policy updates for SNS access
#
# Prerequisites:
#   - Lab 1 infrastructure must be deployed first
#   - AWS CLI configured with us-east-1 region
#
# Usage:
#   export PROJECT_NAME=multi-agent-choreography  # must match Lab 1
#   export STRANDS_LAYER_ARN="arn:aws:lambda:..."  # from shared/build-layer.sh
#   chmod +x infra/setup.sh
#   ./infra/setup.sh

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export PROJECT_NAME="${PROJECT_NAME:-multi-agent-choreography}"

if [ -z "${STRANDS_LAYER_ARN:-}" ]; then
    echo "ERROR: STRANDS_LAYER_ARN not set."
    echo "Run shared/build-layer.sh first, then export the ARN."
    exit 1
fi
export SESSION_BUCKET="${PROJECT_NAME}-sessions-${AWS_ACCOUNT_ID}"
export EVENT_BUS_NAME="${PROJECT_NAME}-event-bus"
export MODEL_ID="${MODEL_ID:-amazon.nova-pro-v1:0}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAB_DIR="$(dirname "$SCRIPT_DIR")"

ROLE_NAME="${PROJECT_NAME}-agent-execution-role"

echo "============================================="
echo "  Lab 3: Extending Patterns — Hotel Agent"
echo "============================================="
echo "Region:     $AWS_REGION"
echo "Stack name: $PROJECT_NAME (reusing Lab 1 infra)"
echo ""

# Verify Lab 1 exists
echo ">>> Verifying Lab 1 infrastructure..."
if ! aws events describe-event-bus --name "$EVENT_BUS_NAME" --region "$AWS_REGION" > /dev/null 2>&1; then
    echo "ERROR: Lab 1 event bus '$EVENT_BUS_NAME' not found."
    echo "Please deploy Lab 1 first: cd ../lab1-choreography && ./infra/setup.sh"
    exit 1
fi
echo "    Lab 1 infrastructure confirmed."

# ── 1. Create SNS topic for hotel emails ────────────────────────────────────
echo ">>> Creating SNS topic for hotel recommendation emails..."
SNS_TOPIC_ARN=$(aws sns create-topic \
    --name "${PROJECT_NAME}-hotel-recommendations" \
    --query 'TopicArn' --output text)
echo "    SNS Topic: $SNS_TOPIC_ARN"

echo ""
echo "    To receive the hotel recommendation emails, subscribe your email:"
echo ""
read -p "    Enter your email address (or press Enter to skip): " USER_EMAIL

if [ -n "$USER_EMAIL" ]; then
    aws sns subscribe \
        --topic-arn "$SNS_TOPIC_ARN" \
        --protocol email \
        --notification-endpoint "$USER_EMAIL"
    echo ""
    echo "    Check your email and confirm the SNS subscription!"
    read -p "    Press Enter after confirming the subscription..."
else
    echo "    Skipped email subscription. You can add one later with:"
    echo "    aws sns subscribe --topic-arn $SNS_TOPIC_ARN --protocol email --notification-endpoint YOUR_EMAIL"
fi

# ── 2. Grant SNS publish permission to the Lambda role ──────────────────────
echo ">>> Adding SNS publish permission to Lambda role..."
aws iam put-role-policy \
    --role-name "$ROLE_NAME" \
    --policy-name "${PROJECT_NAME}-hotel-agent-sns-policy" \
    --policy-document "{
      \"Version\": \"2012-10-17\",
      \"Statement\": [{
        \"Effect\": \"Allow\",
        \"Action\": \"sns:Publish\",
        \"Resource\": \"$SNS_TOPIC_ARN\"
      }]
    }"
echo "    SNS permission granted."

# ── 3. Deploy Hotel Agent Lambda ────────────────────────────────────────────
FUNCTION_NAME="${PROJECT_NAME}-hotel-agent"
echo ">>> Deploying Lambda: $FUNCTION_NAME"

ROLE_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query 'Role.Arn' --output text)

ZIP_FILE="/tmp/${FUNCTION_NAME}.zip"
(cd "$LAB_DIR/agents/hotel" && zip -j "$ZIP_FILE" lambda_function.py)

if aws lambda get-function --function-name "$FUNCTION_NAME" 2>/dev/null; then
    aws lambda update-function-code \
        --function-name "$FUNCTION_NAME" \
        --zip-file "fileb://$ZIP_FILE" > /dev/null
    echo "    Updated existing function."
else
    aws lambda create-function \
        --function-name "$FUNCTION_NAME" \
        --runtime python3.13 \
        --handler lambda_function.lambda_handler \
        --role "$ROLE_ARN" \
        --timeout 60 \
        --memory-size 512 \
        --layers "$STRANDS_LAYER_ARN" \
        --environment "Variables={EVENT_BUS_NAME=$EVENT_BUS_NAME,SESSION_BUCKET=$SESSION_BUCKET,SNS_TOPIC_ARN=$SNS_TOPIC_ARN,MODEL_ID=$MODEL_ID}" \
        --zip-file "fileb://$ZIP_FILE" > /dev/null
    echo "    Created new function."
fi
rm -f "$ZIP_FILE"

HOTEL_FUNCTION_ARN=$(aws lambda get-function \
    --function-name "$FUNCTION_NAME" \
    --query 'Configuration.FunctionArn' --output text)

# ── 4. Wire Hotel Agent into EventBridge ────────────────────────────────────
echo ">>> Creating EventBridge rule: HotelAgentRule -> $FUNCTION_NAME"

aws events put-rule \
    --name HotelAgentRule \
    --event-bus-name "$EVENT_BUS_NAME" \
    --event-pattern '{"source":["workshop.planner-agent"],"detail-type":["FinalBookingCompleted"]}' \
    --state ENABLED \
    --region "$AWS_REGION" > /dev/null

aws events put-targets \
    --rule HotelAgentRule \
    --event-bus-name "$EVENT_BUS_NAME" \
    --targets "Id=1,Arn=$HOTEL_FUNCTION_ARN" \
    --region "$AWS_REGION" > /dev/null

RULE_ARN="arn:aws:events:${AWS_REGION}:${AWS_ACCOUNT_ID}:rule/${EVENT_BUS_NAME}/HotelAgentRule"

aws lambda add-permission \
    --function-name "$HOTEL_FUNCTION_ARN" \
    --statement-id "AllowEventBridgeHotelAgent" \
    --action lambda:InvokeFunction \
    --principal events.amazonaws.com \
    --source-arn "$RULE_ARN" 2>/dev/null || true

echo "    Hotel Agent wired to FinalBookingCompleted events."

echo ""
echo "============================================="
echo "  Setup complete!"
echo "============================================="
echo ""
echo "The Hotel Agent is now listening for FinalBookingCompleted events."
echo "When a booking completes in Lab 1, the Hotel Agent will:"
echo "  1. Search for hotels in the destination city"
echo "  2. Send a funny email with recommendations via SNS"
echo "  3. Publish a HotelRecommendationsReady event"
echo ""
echo "To test, trigger a full booking flow from Lab 1 (see Lab 1 README)."
echo ""
echo "Monitor Hotel Agent logs:"
echo "  aws logs tail /aws/lambda/${FUNCTION_NAME} --follow"
