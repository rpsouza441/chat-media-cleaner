#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
fi

PY=".venv/bin/python"
"$PY" -c "import PIL, numpy, pillow_heif, onnxruntime, tokenizers, huggingface_hub" 2>/dev/null \
  || "$PY" -m pip install -r requirements-linux.txt

exec "$PY" app_web.py --host 0.0.0.0 --port "${PORT:-8765}" --sem-abrir
