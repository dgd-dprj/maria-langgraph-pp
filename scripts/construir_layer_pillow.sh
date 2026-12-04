#!/usr/bin/env bash
# Monta a layer do Pillow para a Lambda do bot (#587): wheel manylinux do Python 3.12, x86_64, em infra/terraform-sp/.build/pillow-layer.zip.
# O zip fica fora do git (.build/). Depois: terraform apply -replace=aws_lambda_layer_version.pillow[0] (a layer já está ligada por padrão), com OK escrito do Ícaro.
set -euo pipefail
raiz="$(cd "$(dirname "$0")/.." && pwd)"
saida="$raiz/infra/terraform-sp/.build"
trabalho="$(mktemp -d)"
trap 'rm -rf "$trabalho"' EXIT
mkdir -p "$saida" "$trabalho/python"
python3 -m pip install --quiet --target "$trabalho/python" --platform manylinux2014_x86_64 --python-version 3.12 \
  --implementation cp --only-binary=:all: "pillow>=10,<13"
(cd "$trabalho" && python3 -c "import shutil; shutil.make_archive('$saida/pillow-layer', 'zip', '.', 'python')")
du -h "$saida/pillow-layer.zip"
