# INC-03: benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"                 # pergunta já feita
ask tok-ana "Como funciona o auxílio academia da empresa?"         # pergunta nova
docker compose exec -T postgres psql -U vereda -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1"
```

## O que foi observado

```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
```

```
      doc_id      | count
------------------+-------
 auxilio-academia |     2      <- o documento não existe mais em documents
 ferias           |     4
 ...
```

Duas falhas somadas:
1. A pergunta já feita volta do cache (`exact_cache`): ninguém invalidou as respostas derivadas do documento.
2. A pergunta nova vem do modelo (`origin: model`) e mesmo assim cita o documento: os trechos dele continuam na tabela `chunks` e a busca os encontra.

O mesmo vale para uma versão alterada: o `reindex` troca os trechos do documento alterado, mas as respostas antigas continuam nos caches (`inc03-versao-alterada-substitui` na baseline: a resposta continua com R$ 150,00 depois da publicação de R$ 200,00).

## Causa no código

`app/assistant/knowledge.py`, `reindex`: só percorre os documentos que existem em `documents`. Documento alterado tem os trechos apagados e recriados; documento removido nunca entra no laço, e os trechos dele ficam órfãos.

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
...
for doc_id, title, content, doc_hash in documents:
    if indexed.get(doc_id) == doc_hash: ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
```

E nenhum ponto (`reindex`, `publish_document`, `revoke_document` em `main.py`) invalida `answer_cache` e `semantic_cache`, que também são estado derivado da base.

## Correção

[ADR 0002: invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados-quando-a-base-muda.md).

## Itens da suíte

- `inc03-revogacao-auxilio-academia`: pergunta já feita e pergunta nova depois da remoção
- `inc03-versao-alterada-substitui`: versão alterada, inclusive para pergunta já feita
