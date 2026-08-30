#!/usr/bin/env bash
# Build and deploy a Lambda Layer containing the Strands SDK.
#
# This layer is shared by all agent Lambda functions across all three labs.
# It packages the `strands-agents` and `strands-agents-builder` Python
# packages into a zip that Lambda can mount at /opt/python.
#
# Usage:
#   chmod +x shared/build-layer.sh
#   ./shared/build-layer.sh
#
# The script prints the Layer ARN at the end — pass it as STRANDS_LAYER_ARN
# when running each lab's setup.sh.

set -euo pipefail

export AWS_REGION="${AWS_REGION:-us-east-1}"
LAYER_NAME="${LAYER_NAME:-strands-agents-layer}"

echo "============================================="
echo "  Building Strands SDK Lambda Layer"
echo "============================================="
echo "Region: $AWS_REGION"
echo ""

BUILD_DIR=$(mktemp -d)
trap "rm -rf $BUILD_DIR" EXIT

echo ">>> Installing strands-agents into layer package..."
pip install \
    --target "$BUILD_DIR/python" \
    --platform manylinux2014_x86_64 \
    --implementation cp \
    --python-version 3.13 \
    --only-binary=:all: \
    "strands-agents[aws]" 2>&1 | tail -5

echo ">>> Packaging layer zip..."
LAYER_ZIP="/tmp/${LAYER_NAME}.zip"
(cd "$BUILD_DIR" && zip -qr "$LAYER_ZIP" python)

LAYER_SIZE=$(du -sh "$LAYER_ZIP" | cut -f1)
echo "    Layer zip: $LAYER_ZIP ($LAYER_SIZE)"

echo ">>> Publishing Lambda Layer: $LAYER_NAME"
LAYER_VERSION_ARN=$(aws lambda publish-layer-version \
    --layer-name "$LAYER_NAME" \
    --compatible-runtimes python3.13 python3.12 python3.11 \
    --zip-file "fileb://$LAYER_ZIP" \
    --query 'LayerVersionArn' --output text \
    --region "$AWS_REGION")

echo ""
echo "============================================="
echo "  Layer published!"
echo "============================================="
echo ""
echo "  Layer Version ARN: $LAYER_VERSION_ARN"
echo ""
echo "  Export this for the lab setup scripts:"
echo "  export STRANDS_LAYER_ARN=\"$LAYER_VERSION_ARN\""
echo ""
