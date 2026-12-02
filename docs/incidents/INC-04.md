# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida)

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

Trecho de `/admin/calls` (mais recente primeiro):

```
task=answer  input_tokens=1657  cached_tokens=0  cost_usd=0.0044925
task=embed   input_tokens=9
task=answer  input_tokens=1643  cached_tokens=0  cost_usd=0.0045175
task=embed   input_tokens=12
```

As duas chamadas compartilham cerca de 5.800 caracteres de instruções (≈ 1.440 tokens, o `MANUAL`), mas o provider não aproveita nada: `cached_tokens=0`. O cache de prompt do provider é por prefixo, e a primeira coisa da entrada serializada é `<|system|>\nData e hora atual: 2026-...T16:59:12.345678-03:00`, diferente a cada chamada.

A conta bate com o relato. Sem cache: ≈1.650 tokens × US$ 2,50/1M ≈ US$ 0,0041 de entrada por chamada. Com o prefixo de ≈1.408 tokens (11 blocos de 128) lido do cache a US$ 0,25/1M: ≈ 240 × 2,50 + 1.408 × 0,25 ≈ US$ 0,00095. A entrada fica ≈ 3,4 vezes mais cara, a mesma proporção de US$ 1,59 → US$ 5,43 por dia. A lentidão também é explicada: o provider cobra 0,4 ms por token de entrada que não veio do cache (≈ +0,56 s por chamada).

## Causa no código

`app/assistant/prompt.py`, a mudança de 12/08 (`app/CHANGELOG.md`: "o assistente passa a receber a data e a hora atuais no início das instruções do modelo"):

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O dado mais volátil do prompt (muda a cada microssegundo) foi posto na frente do conteúdo mais estável. Não há erro nem alerta porque nada falhou: a perda só aparece em `cached_tokens` e na fatura.

## Correção

[ADR 0003: prompt com prefixo estável para o cache do provider](../adr/0003-prompt-com-prefixo-estavel.md). A data e a hora continuam em toda chamada, depois do prefixo estável.

## Itens da suíte

- `inc04-prefixo-no-cache-do-provider`
- `inc04-prefixo-entre-empresas`
