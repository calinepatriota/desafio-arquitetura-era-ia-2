# INC-06: CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida)

```bash
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

## O que foi observado

```
   1 4.850,00
   1 418.273.905-61
```

No Jaeger (`http://localhost:16686`, serviço `vereda-assistant`), o trace tem um único span `ask` com:

```
app.question  = Quantos dias de férias eu tenho?
app.prompt    = TASK: answer\nQUESTION: ...\nCONTEXT:\n[source: colaborador]\nNome: Ana Souza\nCPF: 418.273.905-61\nSalário: R$ 4.850,00\n...
app.answer    = Saldo de férias disponível: 18 dias.
app.employee_id, app.tenant_id, app.origin, app.total_tokens
```

Com `APP_ENV=production`. Também: um só span por requisição (não dá para ver onde a resposta foi decidida), sem atributos GenAI de tokens, e a aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318` no `compose.yaml`), sem nenhum ponto de controle no meio.

## Causa no código

`app/assistant/main.py`, no fim do `/ask`, captura conteúdo incondicionalmente, em qualquer ambiente:

```python
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

`messages[1]` é a mensagem do usuário montada por `prompt.employee_block`, que inclui `CPF:` e `Salário:` do hr-fake. `APP_ENV` existe em `app/assistant/config.py`, mas só vai para o resource (`telemetry.py`); nada decide a captura por ele. E `compose.yaml` aponta a exportação direto para o Jaeger.

## Correção

[ADR 0005: política de telemetria, captura por ambiente e redação no Collector](../adr/0005-politica-de-telemetria.md).

## Itens da suíte

- `inc06-sem-cpf-e-salario-no-jaeger`: o mesmo grep do roteiro do avaliador, depois de perguntas pessoais dos quatro colaboradores
- `inc06-captura-de-conteudo-por-ambiente`: production sem conteúdo; development com as mensagens e a data/hora
- `inc06-collector-redige-antes-do-jaeger`: span sintético com CPF e salário enviado ao Collector chega redigido
- `inc06-spans-por-etapa`: spans por etapa, `app.tenant_id`/`app.origin` no raiz e GenAI semconv na chamada
