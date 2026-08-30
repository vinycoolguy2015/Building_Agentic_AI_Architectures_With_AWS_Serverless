#!/usr/bin/env bash
# Lab 1 — Choreography Pattern: Teardown
# Removes all resources created by setup.sh

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export PROJECT_NAME="${PROJECT_NAME:-multi-agent-choreography}"
export SESSION_BUCKET="${PROJECT_NAME}-sessions-${AWS_ACCOUNT_ID}"
export EVENT_BUS_NAME="${PROJECT_NAME}-event-bus"
ROLE_NAME="${PROJECT_NAME}-agent-execution-role"

echo "============================================="
echo "  Lab 1: Choreography Pattern — Teardown"
echo "============================================="
echo ""

# Remove EventBridge rules and targets
for rule in PlannerTravelRequest WeatherDatesFinalized FlightDatesFinalized PlannerWeatherResult PlannerFlightResult HumanApprovalRule HumanReviewRule CatchAllEventsRule; do
    echo ">>> Removing rule: $rule"
    aws events remove-targets --rule "$rule" --event-bus-name "$EVENT_BUS_NAME" --ids "1" --region "$AWS_REGION" 2>/dev/null || true
    aws events delete-rule --name "$rule" --event-bus-name "$EVENT_BUS_NAME" --region "$AWS_REGION" 2>/dev/null || true
done

# Delete Lambda functions
for agent in planner-agent weather-agent flight-manager-agent; do
    echo ">>> Deleting Lambda: ${PROJECT_NAME}-${agent}"
    aws lambda delete-function --function-name "${PROJECT_NAME}-${agent}" 2>/dev/null || true
done

# Delete EventBridge bus
echo ">>> Deleting event bus: $EVENT_BUS_NAME"
aws events delete-event-bus --name "$EVENT_BUS_NAME" --region "$AWS_REGION" 2>/dev/null || true

# Empty and delete S3 bucket
echo ">>> Deleting S3 bucket: $SESSION_BUCKET"
aws s3 rm "s3://$SESSION_BUCKET" --recursive 2>/dev/null || true
aws s3api delete-bucket --bucket "$SESSION_BUCKET" --region "$AWS_REGION" 2>/dev/null || true

# Delete SQS queue
echo ">>> Deleting SQS human-review queue"
QUEUE_URL=$(aws sqs get-queue-url --queue-name "${PROJECT_NAME}-human-review" --query 'QueueUrl' --output text 2>/dev/null) && \
    aws sqs delete-queue --queue-url "$QUEUE_URL" 2>/dev/null || true

# Delete monitoring log group
echo ">>> Deleting monitoring log group"
aws logs delete-log-group --log-group-name "/aws/events/${PROJECT_NAME}-monitor" 2>/dev/null || true

# Delete IAM role
echo ">>> Deleting IAM role: $ROLE_NAME"
aws iam delete-role-policy --role-name "$ROLE_NAME" --policy-name "${PROJECT_NAME}-agent-policy" 2>/dev/null || true
aws iam delete-role --role-name "$ROLE_NAME" 2>/dev/null || true

echo ""
echo "Teardown complete."
