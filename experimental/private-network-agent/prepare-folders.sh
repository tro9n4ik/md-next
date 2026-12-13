#!/bin/sh
set -eu

if [ "$(id -u)" != "0" ]; then
  echo "Запустите: sudo sh prepare-folders.sh" >&2
  exit 1
fi
cd -P -- "$(dirname -- "$0")"
for folder in config management; do
  if [ -L "$folder" ] || { [ -e "$folder" ] && [ ! -d "$folder" ]; }; then
    echo "Ожидался обычный каталог: $folder. Изменения не выполнены." >&2
    exit 1
  fi
done
mkdir -p config management
chown 65532:65532 config management
chmod 700 config management
echo "Каталоги config и management готовы: владелец 65532:65532, права 700."
