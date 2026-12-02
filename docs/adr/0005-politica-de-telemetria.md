# 0005. Telemetria pelo Collector: spans por etapa, conteúdo só em development e redação de CPF e salário antes do backend

- Status: aceita
- Data: 2026-12-02
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

O DPO encontrou CPF e salário nos traces de produção: a aplicação gravava `app.question`, `app.prompt` (a mensagem com o bloco do colaborador vindo do hr-fake) e `app.answer` em qualquer ambiente, e exportava direto para o Jaeger, que todo o time de engenharia acessa e que guarda os traces por semanas. Ao mesmo tempo, o suporte precisa ver o que o assistente recebeu para investigar reclamações. E o trace tinha um span só: dava para ver que algo deu errado, não em qual etapa.

A decisão vale para qualquer sistema da Vereda que mande telemetria com conteúdo de usuário, por isso o nível corporativo.

## Opções consideradas

1. Não capturar conteúdo nunca. Atende o DPO e deixa o suporte cego.
2. Redigir só na aplicação. Protege o que a aplicação de hoje captura, mas não o que alguém capturar por engano amanhã (um atributo novo, um log de exceção com o payload).
3. Redigir só no Collector. Protege o backend, mas a aplicação continuaria mandando conteúdo de produção pela rede, e a decisão do que capturar fica implícita.
4. Duas barreiras com papéis diferentes: a aplicação decide o que capturar, por ambiente, numa configuração só; o Collector é o único caminho até o backend e redige dados pessoais de qualquer atributo.

## Decisão

Opção 4.

**Instrumentação (aplicação).** Um span por etapa do `/ask`, filhos do raiz `ask` (SERVER):

| Span | Atributos |
|---|---|
| `ask` | `app.tenant_id`, `app.employee_id`, `app.origin`, `app.personal`, `app.cache.skipped`, `app.guard.blocked_answer` |
| `cache.exact.lookup` / `cache.semantic.lookup` | `app.cache.hit`, `app.cache.similarity` |
| `embeddings text-embedding-fake` | `gen_ai.operation.name=embeddings`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` | `app.hr.found` |
| `retrieval.search` | `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `context.build` | `app.guard.removed_lines` |
| `chat gpt-fake-large` (CLIENT) | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `cache.store` | (presente quando a resposta é gravada) |

**Captura de conteúdo (aplicação).** `APP_ENV` decide, numa configuração só (`config.CAPTURE_CONTENT = APP_ENV == "development"`), e um único ponto grava conteúdo (`telemetry.set_content`):
- `production` (padrão do compose): nenhum conteúdo. Nem pergunta, nem mensagens, nem resposta;
- `development`: `gen_ai.input.messages` (system e user, com a data e a hora) e `gen_ai.output.messages` no span da chamada, e `app.question`/`app.answer` no raiz.

No compose: `APP_ENV: ${APP_ENV:-production}`. Sobe em development com `APP_ENV=development docker compose up -d --wait app`.

**Redação (Collector, `otel/collector.yaml`).** A aplicação exporta só para `otel-collector:4318`; só o Collector exporta para o Jaeger. O processador `transform/redact-pii` roda antes do `batch`, em atributos de recurso, de span e de eventos:
- CPF formatado (`\d{3}\.\d{3}\.\d{3}-\d{2}`) → `[CPF REDIGIDO]`;
- valor monetário rotulado como salário (`Salário: R$ 4.850,00`, `"salary": "R$ ..."`, `salário é R$ ...`) → `Salário: [SALÁRIO REDIGIDO]`.

A redação de salário é por rótulo, não por qualquer valor em reais, para não apagar os valores dos benefícios, que o suporte precisa ver. A porta 4318 do Collector fica exposta no host para a suíte provar a redação com um span sintético.

## Consequências

- Em production, o trace mostra onde a resposta foi decidida (cache, busca, modelo), quanto custou e se o cache do provider funcionou, sem conteúdo.
- Em development, o suporte vê exatamente o que o modelo recebeu, inclusive a data e a hora, com CPF e salário redigidos.
- `app.employee_id` (identificador interno, pseudônimo) continua no trace em todo ambiente, para o suporte achar o trace de uma reclamação. CPF e salário nunca.
- Dado pessoal escrito em outro formato (CPF sem pontuação, salário sem o rótulo) não é pego pela regex do Collector. Em production, não há conteúdo para vazar; em development, isso fica como risco residual (threat model).
- O Collector passa a ser componente da plataforma: se a configuração quebrar, ele não sobe e o `docker compose up --wait` falha (`docker compose logs otel-collector` mostra o motivo).

## Evidência

- `inc06-sem-cpf-e-salario-no-jaeger`: o grep do roteiro (CPF e os quatro salários do hr-fake) nos traces depois de perguntas pessoais dos quatro colaboradores. Resultado: 0.
- `inc06-captura-de-conteudo-por-ambiente`: em production o texto da pergunta não está no trace; em development as mensagens estão, com `Data e hora atual`.
- `inc06-collector-redige-antes-do-jaeger`: um span sintético com `CPF: 123.456.789-09` e `Salário: R$ 9.876,54`, enviado ao Collector, chega ao Jaeger redigido. Esse item passa mesmo com o `app/` da v1, porque a barreira está fora da aplicação.
- `inc06-spans-por-etapa`: spans `cache.*`, `retrieval.*` e `chat *`, `app.tenant_id`/`app.origin` no raiz e os quatro atributos GenAI no span da chamada.
- `docker compose config` mostra `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` no serviço `app`.
