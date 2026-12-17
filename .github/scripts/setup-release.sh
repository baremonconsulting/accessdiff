#!/usr/bin/env bash
set -euo pipefail

if [[ "$RUNNER_OS" != Linux || "$RUNNER_ARCH" != X64 ]]; then
    echo "Baremon Access Regression setup requires a Linux x64 runner." >&2
    exit 1
fi

requirements=(-r "$GITHUB_ACTION_PATH/tests/requirements-reference.txt")
case "$BAREMON_INSTALL_SNOWFLAKE" in
    false) ;;
    true) requirements+=(-r "$GITHUB_ACTION_PATH/tests/requirements-snowflake.txt") ;;
    *)
        echo 'The snowflake input must be "true" or "false".' >&2
        exit 1
        ;;
esac

# Installation has no use for the live job's OIDC request credentials.
unset ACTIONS_ID_TOKEN_REQUEST_URL ACTIONS_ID_TOKEN_REQUEST_TOKEN

release=0.1.0
tool_revision=781d311a6e29e0e85fa4bc98fe2570554eef8ec0
wheel_sha256=9c949016728d06d0f004883aeacfd023428c71fc430f4204081f009f44bd97eb
wheel_name="baremon_access_regression-$release-py3-none-any.whl"
install_dir=$(mktemp -d "$RUNNER_TEMP/baremon-access-regression.XXXXXX")
wheel="$install_dir/$wheel_name"

curl --fail --silent --show-error --location --retry 2 \
    --output "$wheel" \
    "https://github.com/baremonconsulting/baremon-access-regression/releases/download/v$release/$wheel_name"
printf '%s  %s\n' "$wheel_sha256" "$wheel" | sha256sum --check --quiet

python -m venv "$install_dir/venv"
venv_python="$install_dir/venv/bin/python"
"$venv_python" -m pip --disable-pip-version-check install \
    --only-binary=:all: --require-hashes "${requirements[@]}"
"$venv_python" -m pip --disable-pip-version-check install --no-index --no-deps "$wheel"
"$venv_python" -m pip check

{
    printf 'cli-path=%s\n' "$install_dir/venv/bin/baremon-access-regression"
    printf 'tool-revision=%s\n' "$tool_revision"
} >> "$GITHUB_OUTPUT"
