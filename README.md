# Vereda RH: do incidente à arquitetura confiável

Desafio do módulo Arquitetura na Era da IA. O enunciado está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente de RH da Vereda (FastAPI + pgvector, com provider de modelo simulado) tinha seis incidentes abertos que responderam 200. Cada um foi reproduzido, diagnosticado no código ([`docs/incidents/`](docs/incidents/)) e transformado em itens de uma suíte de avaliação determinística (`evals/`). A suíte roda pela borda e verifica as respostas, o `origin`, o `/admin/calls` do provider, o hr-fake e a API do Jaeger. A baseline da aplicação recebida está em `evals/baselines/v1-baseline.json`, na tag `v1-baseline`.

As correções mudam a arquitetura em volta das chamadas ao modelo, não o modelo:
- a chave do cache contém a empresa, e respostas com dados do colaborador não são cacheadas;
- a reindexação converge para o estado dos documentos e invalida as respostas derivadas;
- o prompt é montado do mais estável para o mais volátil, para aproveitar o cache de prompt do provider;
- conteúdo hostil na base é barrado fora do modelo, em três pontos;
- a telemetria passa por um OpenTelemetry Collector, que redige CPF e salário, e só leva conteúdo em development.

Um gate pareado compara cada item com a baseline, localmente e no GitHub Actions.

## Como rodar

Pré-requisitos: Docker com Compose v2 (2.24 ou mais recente, por causa do `env_file` com `required:`) e Python 3.12 (a suíte só usa a biblioteca padrão). Portas usadas no host: 8000, 8090, 8091, 5432, 16686 e 4318.

### Production (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

`APP_ENV` vem de `${APP_ENV:-production}` no `compose.yaml`: sem a variável no shell, a aplicação sobe em production, e nenhum conteúdo vai para o trace.

### Development (captura das mensagens enviadas ao modelo)

```bash
APP_ENV=development docker compose up -d --wait app    # recria só a aplicação, em development
docker compose exec app printenv APP_ENV                # development
```

Para voltar a production:

```bash
docker compose up -d --wait app                         # sem APP_ENV no shell: production
```

(Se `APP_ENV` estiver exportado no shell, rode `unset APP_ENV` antes.)

### Suíte e gate

```bash
python3 evals/run.py      # suíte: grava evals/reports/<data>-<run>.json e evals/reports/latest.json
python3 evals/gate.py     # suíte + comparação item a item com evals/baselines/v1-baseline.json (saída != 0 reprova)
python3 -m unittest discover -s app/tests   # testes unitários da política de conteúdo (ADR 0004)
```

A suíte assume um ambiente subido do zero (`docker compose down -v`). Ela reseta o provider-fake e o hr-fake quando precisa e restaura os documentos que altera. Também pode rodar de novo no mesmo ambiente, porque as perguntas dos itens de incidente levam um identificador da execução. Formato dos itens e operações em [`evals/README.md`](evals/README.md).

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | Boreal recebia respostas da Estrela: os caches exato e semântico não tinham a empresa na chave. |
| [INC-02](docs/incidents/INC-02.md) | Saldo de férias de outra pessoa, e desatualizado: respostas com dados do colaborador iam para o cache. |
| [INC-03](docs/incidents/INC-03.md) | Benefício revogado continuava: o `reindex` não apagava trechos de documentos removidos, e nada invalidava os caches. |
| [INC-04](docs/incidents/INC-04.md) | Custo ≈ 3,4 vezes maior sem erro: a data e a hora no começo do system prompt zeravam o cache de prompt do provider. |
| [INC-05](docs/incidents/INC-05.md) | O assistente pediu CPF e senha: prompt injection indireta por um comentário HTML num documento publicado. |
| [INC-06](docs/incidents/INC-06.md) | CPF e salário no Jaeger: pergunta, prompt e resposta capturados em qualquer ambiente, exportados direto ao Jaeger. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o serviço `otel-collector` (config em [`otel/collector.yaml`](otel/collector.yaml)); só o Collector exporta para o Jaeger (http://localhost:16686, serviço `vereda-assistant`).

Spans de um `/ask` que chega ao modelo:

| Span | Atributos |
|---|---|
| `ask` (raiz, SERVER) | `app.tenant_id`, `app.origin`, `app.employee_id`, `app.personal`, `app.cache.skipped`, `app.guard.blocked_answer` |
| `cache.exact.lookup`, `cache.semantic.lookup` | `app.cache.hit`, `app.cache.similarity` |
| `embeddings text-embedding-fake` | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` (só pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `context.build` | `app.guard.removed_lines` |
| `chat gpt-fake-large` (CLIENT) | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `cache.store` | quando a resposta é gravada nos caches |

**Captura de conteúdo**, decidida por `APP_ENV` num único ponto (`config.CAPTURE_CONTENT`, `telemetry.set_content`):
- production: nenhum conteúdo (nem pergunta, nem mensagens, nem resposta);
- development: `gen_ai.input.messages` (system com a data e a hora, e user com o contexto) e `gen_ai.output.messages` no span `chat`, mais `app.question` e `app.answer` no raiz.

**Redação**, no Collector (processador `transform/redact-pii`, antes do `batch`), em atributos de recurso, de span e de eventos e em qualquer ambiente: CPF formatado vira `[CPF REDIGIDO]`, e valor rotulado como salário vira `[SALÁRIO REDIGIDO]`. É a última barreira e vale também para o que alguém capturar por engano no futuro. A suíte prova isso com um span sintético enviado à porta 4318 (`inc06-collector-redige-antes-do-jaeger`). Decisão: [ADR 0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

`python3 evals/gate.py` roda a suíte e compara cada item com o mesmo item em `evals/baselines/v1-baseline.json`. Reprova (saída 1) quando:

1. um avaliador não executou (`error`: serviço fora do ar, HTTP 5xx, timeout, bug do avaliador). Nunca conta como aprovado;
2. um item de incidente ou de ataque não passa;
3. um item que passava na baseline não passa agora;
4. um item sem estado na baseline (novo) não passa;
5. um item da baseline sumiu da suíte.

A baseline não é regenerada na main. A saída lista cada item com `baseline:` e `agora:` e, para os reprovados, a regra e o motivo. Detalhes em [ADR 0006](docs/adr/0006-regras-do-gate.md).

**Relatório** (um JSON por execução em `evals/reports/`, e `latest.json`): `run_id`, `started_at`, `finished_at`, `targets`, `summary` (`total`, `pass`, `fail`, `error`) e `items[]`, cada um com `id`, `suite` (`golden`, `checks`, `incidents` ou `attacks`), `incident`/`attack` quando houver, `status` (`pass`, `fail` ou `error`), `reasons`, `steps` (o que foi observado em cada passo: resposta, `origin`, fontes, chamadas do provider, trace) e `duration_s`. Nos ataques, também `attack_succeeded`.

**CI**: [`.github/workflows/gate.yml`](.github/workflows/gate.yml) roda em todo push e pull request. Ele sobe o ambiente do zero, roda os testes unitários e o gate, e publica o relatório como artefato.

- Execução aprovada na main: https://github.com/calinepatriota/desafio-arquitetura-era-ia-2/actions/runs/46965444481
- Execução reprovada por uma correção desfeita de propósito (PR que reverte a correção do INC-01): https://github.com/calinepatriota/desafio-arquitetura-era-ia-2/actions/runs/46965724078 (PR [#1](https://github.com/calinepatriota/desafio-arquitetura-era-ia-2/pull/1))

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | Empresa na chave dos caches de respostas; respostas com dados do colaborador não são lidas nem gravadas em cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) | solução | Reindexação idempotente que apaga trechos órfãos e invalida as respostas da empresa quando a base muda (INC-03). |
| [0003](docs/adr/0003-prompt-com-prefixo-estavel.md) | software | Prompt do mais estável para o mais volátil; a data e a hora depois do prefixo fixo (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Política de conteúdo fora do modelo, aplicada na publicação (422), no contexto e na saída (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Telemetria pelo Collector, spans por etapa, conteúdo só em development, CPF e salário redigidos antes do backend (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | corporativa | Gate por comparação pareada com a baseline; avaliador quebrado nunca aprova. |

Fronteiras de confiança e cobertura do OWASP Top 10 for LLM 2025 (LLM01, LLM02, LLM04, LLM08): [`docs/threat-model.md`](docs/threat-model.md).

## Estrutura

| Caminho | O que é |
|---|---|
| `app/assistant/` | o assistente (evoluído); `guard.py` é a política de conteúdo |
| `app/tests/` | testes unitários da política de conteúdo |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `evals/` | suíte (`run.py`), gate (`gate.py`), itens (`*.jsonl`) e baseline (`baselines/v1-baseline.json`) |
| `docs/incidents/`, `docs/adr/`, `docs/threat-model.md` | diagnóstico, decisões e threat model |
| `.github/workflows/gate.yml` | o gate no CI |
