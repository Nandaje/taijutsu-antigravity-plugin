#!/usr/bin/env bash
# One-click installer for the Taijutsu Antigravity Plugin (macOS / Linux)
set -euo pipefail

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUNDLE_DIR="$SOURCE_DIR"
if [ -d "$SOURCE_DIR/bundle" ]; then
  BUNDLE_DIR="$SOURCE_DIR/bundle"
fi

PLUGIN_DIR="$HOME/.gemini/config/plugins/taijutsu"

echo "=== Taijutsu Antigravity Plugin Installer ==="
echo "Installing to: $PLUGIN_DIR"

# 1. Ensure uv is installed
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

# 2. Copy self-contained bundle
mkdir -p "$PLUGIN_DIR"
for item in plugin.json README.md pyproject.toml uv.lock assets rules skills taijutsu; do
  if [ -e "$BUNDLE_DIR/$item" ]; then
    rm -rf "$PLUGIN_DIR/$item"
    cp -R "$BUNDLE_DIR/$item" "$PLUGIN_DIR/$item"
  fi
done

# 3. Install Python dependencies into local .venv
echo "Installing Python dependencies with uv sync..."
(cd "$PLUGIN_DIR" && uv sync)

# 4. Write portable mcp_config.json using ${PLUGIN_ROOT} and ${PLUGIN_DATA}
cat > "$PLUGIN_DIR/mcp_config.json" <<'EOF'
{
  "mcpServers": {
    "studio": {
      "command": "${PLUGIN_ROOT}/.venv/bin/python",
      "args": [
        "-m",
        "taijutsu.plugin_mcp_app",
        "--data-dir",
        "${PLUGIN_DATA}"
      ],
      "env": {
        "PYTHONPATH": "${PLUGIN_ROOT}"
      }
    }
  }
}
EOF

echo ""
echo "Taijutsu plugin installed successfully!"
echo "Open Antigravity -> Plugins -> Taijutsu (or open Taijutsu from the left sidebar / side pane '+' menu)."
