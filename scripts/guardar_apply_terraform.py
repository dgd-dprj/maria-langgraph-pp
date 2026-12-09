"""Trava do apply automático do Terraform de SP na staging (issue #687).

Lê o plano em JSON (`terraform show -json`) e decide se a esteira pode pedir aprovação e aplicar. **Bloqueia** (código 1) quando o
plano tem qualquer `delete` ou recriação (salvo `RECRIAVEIS`), ou qualquer mudança num endereço da lista de protegidos
(`infra/terraform-sp/apply-protegidos.txt`:
produção e recursos compartilhados). Sem bloqueio, imprime o resumo (ação e endereço, sem a chave entre colchetes e sem nenhum valor do
plano) e o seu SHA-256, que o job de apply confere de novo depois da aprovação. Nunca imprime valores do plano.
"""

import argparse
import hashlib
import json
import sys
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

ACOES = ("delete", "create", "update")

# Recriar estes endereços é rotina e não apaga dado: a task definition só registra uma revisão nova e desativa a antiga (#697).
# Match exato; `aws_ecs_task_definition.api_prod` não entra (e o padrão `*prod*` continua barrando). `apagar` puro segue bloqueado.
RECRIAVEIS = frozenset({"aws_ecs_task_definition.api"})


def carregar_protegidos(arquivo: Path) -> list[str]:
    """Padrões `fnmatch`, um por linha; `#` comenta e linha em branco é ignorada."""
    linhas = [linha.split("#", 1)[0].strip() for linha in arquivo.read_text(encoding="utf-8").splitlines()]
    return [linha for linha in linhas if linha]


def _acao(acoes: list[str]) -> str:
    if "delete" in acoes:
        return "recriar" if "create" in acoes else "apagar"
    if "create" in acoes:
        return "criar"
    if "update" in acoes:
        return "alterar"
    return ""  # no-op e read não mudam nada


def endereco_sem_chave(endereco: str) -> str:
    """Tira a chave `["x"]`/`[0]` do endereço: ela pode ser um e-mail e não entra em log nem resumo."""
    return endereco.split("[", 1)[0]


def analisar(plano: dict[str, Any], protegidos: list[str]) -> tuple[list[str], list[str]]:
    """Devolve (linhas do resumo ordenadas, motivos de bloqueio)."""
    resumo: set[str] = set()
    motivos: list[str] = []
    for recurso in plano.get("resource_changes", []):
        acao = _acao(list(recurso.get("change", {}).get("actions", [])))
        if not acao:
            continue
        endereco = endereco_sem_chave(str(recurso.get("address", "")))
        resumo.add(f"{acao} {endereco}")
        if acao == "apagar" or (acao == "recriar" and endereco not in RECRIAVEIS):
            motivos.append(f"{acao} {endereco}: apagar ou recriar recurso nunca é automático")
        padrao = next((p for p in protegidos if fnmatchcase(endereco, p)), None)
        if padrao is not None:
            motivos.append(f"{acao} {endereco}: protegido pelo padrão `{padrao}`")
    return sorted(resumo), sorted(set(motivos))


def hash_do_resumo(resumo: list[str]) -> str:
    return hashlib.sha256("\n".join(resumo).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plano_json", type=Path)
    parser.add_argument("--protegidos", type=Path, required=True)
    parser.add_argument("--esperado", help="SHA-256 do resumo aprovado; difere, o apply aborta")
    args = parser.parse_args(argv)

    resumo, motivos = analisar(json.loads(args.plano_json.read_text(encoding="utf-8")), carregar_protegidos(args.protegidos))
    print("Resumo do plano (sem valores):")
    for linha in resumo or ["(nenhuma mudança)"]:
        print(f"  {linha}")
    if motivos:
        print("\nBLOQUEADO: este plano não pode ser aplicado pela esteira de staging.", file=sys.stderr)
        for motivo in motivos:
            print(f"  - {motivo}", file=sys.stderr)
        print("Aplicar à mão, com `-target` e OK escrito do Ícaro.", file=sys.stderr)
        return 1
    atual = hash_do_resumo(resumo)
    if args.esperado is not None and args.esperado != atual:
        print("\nABORTADO: o plano mudou depois da aprovação; refaça a execução.", file=sys.stderr)
        return 1
    print(f"\nsha256={atual}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
