"""Função única de aviso da equipe (issue #577): publica no tópico SNS de avisos.

Quem avisa não sabe quem recebe: o tópico entrega ao Telegram (Lambda `avisos-telegram`) e a quem tiver
assinado o e-mail. Só biblioteca padrão; a publicação usa o `aws` da própria máquina (o runner do GitHub já o tem).

A mensagem leva só `origem`, `titulo`, `texto`, `severidade`, `ambiente`, `dados` (pares curtos), `link` e `protocolo`.
Nunca token, client id, corpo de resposta do Verde nem dado de assistido: quem chama monta só o que pode ir.
"""

import json
import subprocess
from collections.abc import Callable
from typing import Any

SEVERIDADES = ("info", "aviso", "erro")
LIMITE_ASSUNTO = 100  # o SNS recusa assunto com mais de 100 caracteres


def montar_mensagem(
    *,
    origem: str,
    titulo: str,
    texto: str,
    severidade: str = "info",
    ambiente: str = "",
    dados: dict[str, str] | None = None,
    link: str = "",
    protocolo: str = "",
) -> dict[str, Any]:
    if severidade not in SEVERIDADES:
        raise ValueError(f"severidade inválida: {severidade!r}")
    return {
        "origem": origem,
        "titulo": titulo,
        "texto": texto,
        "severidade": severidade,
        "ambiente": ambiente,
        "dados": dados or {},
        "link": link,
        "protocolo": protocolo,
    }


def texto_legivel(mensagem: dict[str, Any]) -> str:
    """O corpo para quem lê (e-mail). O Telegram monta o dele a partir do JSON."""
    linhas = [mensagem["titulo"], "", mensagem["texto"]]
    if mensagem.get("ambiente"):
        linhas.append(f"Ambiente: {mensagem['ambiente']}")
    linhas += [f"{chave}: {valor}" for chave, valor in mensagem.get("dados", {}).items()]
    if mensagem.get("link"):
        linhas.append(f"Link: {mensagem['link']}")
    return "\n".join(linhas)


def publicar(
    topico_arn: str,
    mensagem: dict[str, Any],
    regiao: str,
    executar: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> int:
    """`aws sns publish` com um corpo por protocolo: texto para e-mail, JSON para a Lambda. Devolve o código de saída.

    Nada do pedido vai para a saída: se falhar, só o código.
    """
    corpo = json.dumps({"default": texto_legivel(mensagem), "lambda": json.dumps(mensagem, ensure_ascii=False)})
    assunto = " ".join(mensagem["titulo"].split())[:LIMITE_ASSUNTO]
    executar = executar or subprocess.run
    try:
        resultado = executar(
            [
                "aws", "sns", "publish",
                "--topic-arn", topico_arn,
                "--region", regiao,
                "--subject", assunto,
                "--message-structure", "json",
                "--message", corpo,
                "--output", "text",
            ],
            capture_output=True,
            text=True,
            check=False,
        )  # fmt: skip
    except OSError:
        return 127  # o `aws` não está instalado
    return int(resultado.returncode)
