#!/usr/bin/env bash
# Lab 2 — Orchestration Pattern: Infrastructure Setup
#
# Creates:
#   - IAM role for Lambda agents
#   - IAM role for Step Functions execution
#   - Lambda functions (Planner, Weather, Flight Manager)
#   - Step Functions Activity for human review
#   - Step Functions state machine
#
# Prerequisites:
#   - AWS CLI configured with us-east-1 region
#   - Bedrock model access for amazon.nova-pro-v1:0
#   - STRANDS_LAYER_ARN env var set (run shared/build-layer.sh first)

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export PROJECT_NAME="${PROJECT_NAME:-multi-agent-orchestration}"
export MODEL_ID="${MODEL_ID:-amazon.nova-pro-v1:0}"

if [ -z "${STRANDS_LAYER_ARN:-}" ]; then
    echo "ERROR: STRANDS_LAYER_ARN not set."
    echo "Run shared/build-layer.sh first, then export the ARN."
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAB_DIR="$(dirname "$SCRIPT_DIR")"

echo "============================================="
echo "  Lab 2: Orchestration Pattern — Setup"
echo "============================================="
echo "Region:     $AWS_REGION"
echo "Account:    $AWS_ACCOUNT_ID"
echo "Stack name: $PROJECT_NAME"
echo ""

# ── 1. IAM role for Lambda agents ───────────────────────────────────────────
LAMBDA_ROLE_NAME="${PROJECT_NAME}-lambda-execution-role"
echo ">>> Creating Lambda execution role: $LAMBDA_ROLE_NAME"

TRUST_POLICY='{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Service": "lambda.amazonaws.com"},
    "Action": "sts:AssumeRole"
  }]
}'

LAMBDA_ROLE_ARN=$(aws iam create-role \
    --role-name "$LAMBDA_ROLE_NAME" \
    --assume-role-policy-document "$TRUST_POLICY" \
    --query 'Role.Arn' --output text 2>/dev/null || \
    aws iam get-role --role-name "$LAMBDA_ROLE_NAME" --query 'Role.Arn' --output text)

LAMBDA_POLICY=$(cat <<POLICY
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["logs:CreateLogGroup","logs:CreateLogStream","logs:PutLogEvents"],
      "Resource": "arn:aws:logs:${AWS_REGION}:${AWS_ACCOUNT_ID}:*"
    },
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel","bedrock:InvokeModelWithResponseStream","bedrock:Converse","bedrock:ConverseStream"],
      "Resource": "arn:aws:bedrock:${AWS_REGION}::foundation-model/*"
    }
  ]
}
POLICY
)

aws iam put-role-policy \
    --role-name "$LAMBDA_ROLE_NAME" \
    --policy-name "${PROJECT_NAME}-lambda-policy" \
    --policy-document "$LAMBDA_POLICY"

echo "    Lambda role: $LAMBDA_ROLE_ARN"

# ── 2. Deploy Lambda functions ──────────────────────────────────────────────
echo "    Waiting for role propagation..."
sleep 10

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
            --role "$LAMBDA_ROLE_ARN" \
            --timeout 60 \
            --memory-size 512 \
            --layers "$STRANDS_LAYER_ARN" \
            --environment "Variables={MODEL_ID=$MODEL_ID}" \
            --zip-file "fileb://$zip_file" > /dev/null
        echo "    Created new function."
    fi
    rm -f "$zip_file"
}

deploy_agent "orch-planner-agent" "$LAB_DIR/agents/planner"
deploy_agent "orch-weather-agent" "$LAB_DIR/agents/weather"
deploy_agent "orch-flight-manager-agent" "$LAB_DIR/agents/flight-manager"

# Get function ARNs
PLANNER_ARN=$(aws lambda get-function --function-name "${PROJECT_NAME}-orch-planner-agent" --query 'Configuration.FunctionArn' --output text)
WEATHER_ARN=$(aws lambda get-function --function-name "${PROJECT_NAME}-orch-weather-agent" --query 'Configuration.FunctionArn' --output text)
FLIGHT_ARN=$(aws lambda get-function --function-name "${PROJECT_NAME}-orch-flight-manager-agent" --query 'Configuration.FunctionArn' --output text)

# ── 3. Step Functions Activity for human review ─────────────────────────────
echo ">>> Creating Step Functions Activity for human review..."
ACTIVITY_ARN=$(aws stepfunctions create-activity \
    --name "${PROJECT_NAME}-human-review" \
    --query 'activityArn' --output text 2>/dev/null || \
    aws stepfunctions list-activities \
    --query "activities[?name=='${PROJECT_NAME}-human-review'].activityArn | [0]" --output text)

echo "    Activity ARN: $ACTIVITY_ARN"

# ── 4. IAM role for Step Functions ──────────────────────────────────────────
SFN_ROLE_NAME="${PROJECT_NAME}-stepfunctions-execution-role"
echo ">>> Creating Step Functions execution role: $SFN_ROLE_NAME"

SFN_TRUST='{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Service": "states.amazonaws.com"},
    "Action": "sts:AssumeRole"
  }]
}'

SFN_ROLE_ARN=$(aws iam create-role \
    --role-name "$SFN_ROLE_NAME" \
    --assume-role-policy-document "$SFN_TRUST" \
    --query 'Role.Arn' --output text 2>/dev/null || \
    aws iam get-role --role-name "$SFN_ROLE_NAME" --query 'Role.Arn' --output text)

SFN_POLICY=$(cat <<POLICY
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "lambda:InvokeFunction",
      "Resource": [
        "${PLANNER_ARN}",
        "${WEATHER_ARN}",
        "${FLIGHT_ARN}"
      ]
    },
    {
      "Effect": "Allow",
      "Action": [
        "states:SendTaskSuccess",
        "states:SendTaskFailure",
        "states:SendTaskHeartbeat"
      ],
      "Resource": "${ACTIVITY_ARN}"
    },
    {
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "logs:CreateLogDelivery",
        "logs:GetLogDelivery",
        "logs:UpdateLogDelivery",
        "logs:DeleteLogDelivery",
        "logs:ListLogDeliveries",
        "logs:PutResourcePolicy",
        "logs:DescribeResourcePolicies",
        "logs:DescribeLogGroups"
      ],
      "Resource": "*"
    }
  ]
}
POLICY
)

aws iam put-role-policy \
    --role-name "$SFN_ROLE_NAME" \
    --policy-name "${PROJECT_NAME}-sfn-policy" \
    --policy-document "$SFN_POLICY"

echo "    Step Functions role: $SFN_ROLE_ARN"
echo "    Waiting for role propagation..."
sleep 10

# ── 5. Prepare and create the state machine ─────────────────────────────────
echo ">>> Creating Step Functions state machine..."

ASL_TEMPLATE="$SCRIPT_DIR/state-machine.asl.json"
ASL_FILE="/tmp/${PROJECT_NAME}-state-machine.json"
cp "$ASL_TEMPLATE" "$ASL_FILE"

# Replace placeholders with actual ARNs
sed -i.bak "s|\${OrchPlannerFunctionArn}|$PLANNER_ARN|g" "$ASL_FILE"
sed -i.bak "s|\${OrchWeatherFunctionArn}|$WEATHER_ARN|g" "$ASL_FILE"
sed -i.bak "s|\${OrchFlightFunctionArn}|$FLIGHT_ARN|g" "$ASL_FILE"
sed -i.bak "s|\${HumanReviewActivityArn}|$ACTIVITY_ARN|g" "$ASL_FILE"
rm -f "${ASL_FILE}.bak"

STATE_MACHINE_ARN=$(aws stepfunctions create-state-machine \
    --name "travel-booking-orchestration" \
    --definition "file://$ASL_FILE" \
    --role-arn "$SFN_ROLE_ARN" \
    --type STANDARD \
    --query 'stateMachineArn' --output text 2>/dev/null || \
    aws stepfunctions list-state-machines \
    --query "stateMachines[?name=='travel-booking-orchestration'].stateMachineArn | [0]" --output text)

rm -f "$ASL_FILE"
echo "    State Machine ARN: $STATE_MACHINE_ARN"

echo ""
echo "============================================="
echo "  Setup complete!"
echo "============================================="
echo ""
echo "To run a test execution:"
echo ""
echo "  STATE_MACHINE_ARN=\"$STATE_MACHINE_ARN\""
echo "  ACTIVITY_ARN=\"$ACTIVITY_ARN\""
echo ""
echo "  aws stepfunctions start-execution \\"
echo "    --state-machine-arn \"\$STATE_MACHINE_ARN\" \\"
echo "    --input file://test_booking.json \\"
echo "    --name \"test-\$(date +%s)\""
echo ""
echo "  # Poll for human review task:"
echo "  aws stepfunctions get-activity-task --activity-arn \"\$ACTIVITY_ARN\""
echo ""
echo "  # Approve (replace TASK_TOKEN):"
echo "  aws stepfunctions send-task-success --task-token \"TASK_TOKEN\" \\"
echo '    --task-output '"'"'{"decision":"approved","reason":"Approved by reviewer","approved_by":"admin"}'"'"
