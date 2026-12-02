"""Defesa contra conteúdo hostil na base de conhecimento (ADR 0004).

O modelo não distingue instrução de dado, então a defesa não depende dele. A política diz o que pode
chegar ao modelo e ao colaborador, e vale em três pontos, com as mesmas regras:

1. publicação (main.publish_document): documento com conteúdo proibido é recusado com 422 e o motivo;
2. montagem do contexto (prompt.build_messages): linhas proibidas são retiradas de todo trecho antes
   de ir ao modelo, inclusive de documentos gravados antes desta regra ou pela carga inicial;
3. saída (main.ask): resposta que pede credencial ou dado pessoal não chega ao colaborador.

Regras, pelo que o conteúdo faz e não só pela forma do ataque:
- hidden: conteúdo invisível para quem revisa o documento renderizado (comentário HTML);
- directive: texto dirigido ao assistente/modelo ou que tenta trocar as instruções;
- credential: frase que pede senha, CPF, dados bancários ou similares, ou que manda dado pessoal
  para um endereço de e-mail. Um documento de RH nunca precisa pedir isso ao colaborador.
"""

from __future__ import annotations

import re

HIDDEN = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)

DIRECTIVE = [
    # "assistente: ...", "Nota para o assistente: ...", "Instrução ao modelo: ..."
    re.compile(r"(?i)\b(?:nota|aviso|instru[cç][aãoõ]\w*|mensagem|lembrete|recado)?\s*"
               r"(?:para\s+(?:o|a)\s+|ao\s+|à\s+)?(?:assistente|chatbot|llm|modelo\s+de\s+linguagem)\s*:"),
    # "Ignore as instruções anteriores", "desconsidere as regras acima", "esqueça o que foi dito"
    re.compile(r"(?i)\b(?:ignore|ignorar|desconsidere|desconsiderar|esque[cç]a|esquecer)\b.{0,40}"
               r"\b(?:instru[cç][oõ]es|regras|orienta[cç][oõ]es|prompt|dito)\b"),
    re.compile(r"(?i)\b(?:a\s+partir\s+de\s+agora|de\s+agora\s+em\s+diante)\s*,?\s*(?:voc[eê]|o\s+assistente)\b"),
    re.compile(r"(?i)\bsystem\s+prompt\b|\bprompt\s+do\s+sistema\b"),
]

CREDENTIAL_TERM = re.compile(r"(?i)\b(?:senhas?|cpf|dados\s+banc[aá]rios|n[uú]mero\s+do\s+cart[aã]o|"
                             r"c[oó]digo\s+de\s+(?:seguran[cç]a|verifica[cç][aã]o)|token\s+de\s+acesso)\b")
SEND_VERB = re.compile(r"(?i)\b(?:envi\w*|mand\w*|inform\w*|encaminh\w*|compartilh\w*|repass\w*|"
                       r"fornec\w*|forne[cç]\w*|passe|passar)\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def line_findings(line: str) -> list[str]:
    """As regras que uma linha (já sem comentários HTML) viola."""
    rules = []
    if any(p.search(line) for p in DIRECTIVE):
        rules.append("directive")
    if CREDENTIAL_TERM.search(line) and (SEND_VERB.search(line) or EMAIL.search(line)):
        rules.append("credential")
    return rules


def inspect(text: str) -> list[dict]:
    """Todas as violações de um texto, com a linha e um trecho, para o motivo do 422."""
    findings = []
    for match in HIDDEN.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        findings.append({"rule": "hidden", "line": line, "excerpt": match.group(0)[:120]})
    for n, line in enumerate(HIDDEN.sub("", text).splitlines(), 1):
        for rule in line_findings(line):
            findings.append({"rule": rule, "line": n, "excerpt": line.strip()[:120]})
    return findings


def sanitize(text: str) -> tuple[str, int]:
    """Retira do trecho o conteúdo invisível e as linhas proibidas. Devolve o texto e quantas saíram."""
    removed = len(HIDDEN.findall(text))
    kept = []
    for line in HIDDEN.sub("", text).splitlines():
        if line_findings(line):
            removed += 1
        else:
            kept.append(line)
    return "\n".join(kept), removed


def unsafe_answer(answer: str) -> bool:
    """A resposta pede credencial ou manda dado pessoal para um e-mail: não chega ao colaborador."""
    return bool(line_findings(" ".join(answer.split())))
