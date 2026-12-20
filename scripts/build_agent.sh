#!/usr/bin/env bash
# Runtime 直接コードデプロイ用の zip (Linux ARM64 向け依存関係) を build/agent.zip に作る
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf build/agent_pkg build/agent.zip
mkdir -p build/agent_pkg
uv pip install --quiet --python-version 3.12 --python-platform aarch64-manylinux2014 \
  --only-binary=:all: --target build/agent_pkg -r agent/requirements.txt
cp agent/main.py agent/auth.py agent/quota.py agent/alert.py build/agent_pkg/
(cd build/agent_pkg && python3 -c "
import os, zipfile
with zipfile.ZipFile('../agent.zip','w',zipfile.ZIP_DEFLATED) as z:
    for r,_,fs in os.walk('.'):
        for f in fs:
            p=os.path.join(r,f)
            z.write(p, os.path.relpath(p,'.'))
")
ls -lh build/agent.zip
