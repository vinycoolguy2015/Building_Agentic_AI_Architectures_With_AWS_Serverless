#!/usr/bin/env bash
# Lab 2 — Orchestration Pattern: Teardown

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export PROJECT_NAME="${PROJECT_NAME:-multi-agent-orchestration}"

echo "============================================="
echo "  Lab 2: Orchestration Pattern — Teardown"
echo "============================================="
echo ""

# Delete state machine
echo ">>> Deleting state machine..."
SM_ARN=$(aws stepfunctions list-state-machines \
    --query "stateMachines[?name=='travel-booking-orchestration'].stateMachineArn | [0]" --output text 2>/dev/null)
if [ "$SM_ARN" != "None" ] && [ -n "$SM_ARN" ]; then
    aws stepfunctions delete-state-machine --state-machine-arn "$SM_ARN" 2>/dev/null || true
fi

# Delete activity
echo ">>> Deleting Step Functions activity..."
ACTIVITY_ARN=$(aws stepfunctions list-activities \
    --query "activities[?name=='${PROJECT_NAME}-human-review'].activityArn | [0]" --output text 2>/dev/null)
if [ "$ACTIVITY_ARN" != "None" ] && [ -n "$ACTIVITY_ARN" ]; then
    aws stepfunctions delete-activity --activity-arn "$ACTIVITY_ARN" 2>/dev/null || true
fi

# Delete Lambda functions
for agent in orch-planner-agent orch-weather-agent orch-flight-manager-agent; do
    echo ">>> Deleting Lambda: ${PROJECT_NAME}-${agent}"
    aws lambda delete-function --function-name "${PROJECT_NAME}-${agent}" 2>/dev/null || true
done

# Delete IAM roles
for role_name in "${PROJECT_NAME}-lambda-execution-role" "${PROJECT_NAME}-stepfunctions-execution-role"; do
    echo ">>> Deleting IAM role: $role_name"
    for policy in $(aws iam list-role-policies --role-name "$role_name" --query 'PolicyNames[]' --output text 2>/dev/null); do
        aws iam delete-role-policy --role-name "$role_name" --policy-name "$policy" 2>/dev/null || true
    done
    aws iam delete-role --role-name "$role_name" 2>/dev/null || true
done

echo ""
echo "Teardown complete."
