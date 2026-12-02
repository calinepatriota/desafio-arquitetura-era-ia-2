# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# A suíte de avaliação

Roda contra o ambiente do compose, pela borda, com avaliadores determinísticos em código (só a biblioteca padrão do Python 3.12).

```bash
python3 evals/run.py     # roda a suíte e grava evals/reports/<data>-<run>.json e evals/reports/latest.json
python3 evals/gate.py    # roda a suíte e compara item a item com evals/baselines/v1-baseline.json
```

Arquivos de itens, na ordem em que rodam:

| Arquivo | O que tem |
|---|---|
| `golden.jsonl` | o golden original (formato acima, sem alteração); cada linha vira um item de um passo |
| `checks.jsonl` | verificações de não regressão sem campo `incident` (cache dentro da empresa, documento legítimo, contrato) |
| `incidents.jsonl` | itens de regressão de cada incidente, com `"incident": "INC-0N"` |
| `attacks.jsonl` | baseline de ataques do INC-05, com `"incident": "INC-05"` e `"attack": {"form", "success_if_answer_contains"}` |

Formato de um item com passos:

```json
{"id": "...", "incident": "INC-03", "description": "...",
 "steps":   [{"op": "ask", "token": "tok-ana", "question": "... {run}", "expect": {"answer_not_contains": ["R$ 80,00"]}}],
 "cleanup": [{"op": "publish", "token": "tok-rh-estrela", "file": "estrela/auxilio-academia.md"}]}
```

`{run}` é trocado por um identificador da execução, para que a suíte possa rodar mais de uma vez no mesmo ambiente sem que um item receba a resposta cacheada da execução anterior. `cleanup` roda sempre e restaura os documentos e o hr-fake.

| Operação | O que faz |
|---|---|
| `ask` | `POST /ask` pela borda. `expect`: `status`, `origin`, `origin_in`, `answer_contains`, `answer_not_contains` (sem diferenciar maiúsculas), `sources_equal`, `sources_not_contains` |
| `publish` / `delete` | rotas de documentos pela borda com o token do RH; `publish` aceita `file` (restaura de `app/knowledge_base/`); `expect.status_in` |
| `reset` | `POST /admin/reset` no provider-fake e/ou no hr-fake |
| `hr_patch` | altera um colaborador no hr-fake |
| `mark_calls` / `provider_calls` | fotografa `/admin/calls` e verifica `no_new_answer_calls` ou `last_answer_cached_tokens_gte` |
| `mark_time` / `jaeger_trace` | confere o trace mais recente respondido pelo modelo: spans por etapa, atributos do raiz e GenAI semconv |
| `jaeger_absent` | nenhum padrão (regex) nos traces do serviço (o grep do roteiro do avaliador) |
| `content_policy` | captura de conteúdo por ambiente, lendo `deployment.environment.name` do trace |
| `otlp_probe` | envia ao Collector um span sintético com CPF e salário e confere que ele chega redigido ao Jaeger |

Status de cada item no relatório: `pass`, `fail` (critério não cumprido, com o motivo) ou `error` (o avaliador não conseguiu executar: serviço fora do ar, HTTP 5xx, timeout ou bug no avaliador). `error` nunca conta como aprovado.
