#!/usr/bin/env bash
# Lab 3 — Extending Multi-Agent Patterns: Teardown
# Removes only the Hotel Agent resources; does NOT touch Lab 1 infra.

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export PROJECT_NAME="${PROJECT_NAME:-multi-agent-choreography}"
export EVENT_BUS_NAME="${PROJECT_NAME}-event-bus"

ROLE_NAME="${PROJECT_NAME}-agent-execution-role"
FUNCTION_NAME="${PROJECT_NAME}-hotel-agent"

echo "============================================="
echo "  Lab 3: Extending Patterns — Teardown"
echo "============================================="
echo ""

# Remove EventBridge rule
echo ">>> Removing EventBridge rule: HotelAgentRule"
aws events remove-targets --rule HotelAgentRule --event-bus-name "$EVENT_BUS_NAME" --ids "1" --region "$AWS_REGION" 2>/dev/null || true
aws events delete-rule --name HotelAgentRule --event-bus-name "$EVENT_BUS_NAME" --region "$AWS_REGION" 2>/dev/null || true

# Delete Lambda function
echo ">>> Deleting Lambda: $FUNCTION_NAME"
aws lambda delete-function --function-name "$FUNCTION_NAME" 2>/dev/null || true

# Delete SNS topic
echo ">>> Deleting SNS topic"
SNS_TOPIC_ARN="arn:aws:sns:${AWS_REGION}:${AWS_ACCOUNT_ID}:${PROJECT_NAME}-hotel-recommendations"
aws sns delete-topic --topic-arn "$SNS_TOPIC_ARN" 2>/dev/null || true

# Remove SNS policy from role
echo ">>> Removing SNS policy from Lambda role"
aws iam delete-role-policy --role-name "$ROLE_NAME" --policy-name "${PROJECT_NAME}-hotel-agent-sns-policy" 2>/dev/null || true

echo ""
echo "Teardown complete. Lab 1 infrastructure is untouched."
