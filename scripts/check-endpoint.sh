#!/usr/bin/env bash
# Проверка, что живой endpoint реально генерирует, и что с драйвером.
set -uo pipefail
URL=http://192.168.88.202:8003

echo "=== /v1/models ==="
curl -s -m 5 "$URL/v1/models" | head -c 200; echo

echo "=== генерация, 16 токенов ==="
curl -s -m 120 "$URL/v1/chat/completions" \
  -H 'content-type: application/json' \
  -d '{"messages":[{"role":"user","content":"Скажи одно слово: живой."}],"max_tokens":16,"temperature":0,"chat_template_kwargs":{"enable_thinking":false}}' \
  | head -c 300; echo

echo "=== драйвер: модуль и библиотека ==="
cat /sys/module/nvidia/version 2>/dev/null | sed 's/^/module: /'
ls /usr/lib/x86_64-linux-gnu/libnvidia-ml.so.* 2>/dev/null | tail -1 | sed 's/^/lib:    /'

echo "=== процессы сеппии ==="
pgrep -af 'seppia serve' | sed 's/ --.*//'
