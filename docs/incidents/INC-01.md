# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
```

## O que foi observado

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"exact_cache"}
```

A resposta do Bruno (tenant `boreal`) não veio do modelo nem da busca: o `origin` é `semantic_cache` (pergunta parecida) ou `exact_cache` (pergunta idêntica). O suporte estava certo sobre a busca: ela filtra por empresa. O vazamento acontece antes dela. Em `/admin/calls` só existe a chamada `answer` da Ana.

```sql
-- docker compose exec postgres psql -U vereda -c "\d answer_cache" -c "\d semantic_cache"
-- nenhuma das duas tabelas tem coluna de empresa
```

## Causa no código

`app/assistant/cache.py`: a chave do cache exato é só a pergunta normalizada, e a busca do cache semântico é feita sobre todas as linhas, sem filtro de empresa.

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
...
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"
```

`app/assistant/main.py` consulta os dois caches antes de saber de que empresa é a pergunta. Mas a resposta depende da empresa: os trechos do contexto vêm de `retrieval.search(tenant_id, ...)`. A chave não contém tudo de que a resposta depende.

## Correção

[ADR 0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md). A empresa entra na chave do cache exato e no filtro do cache semântico.

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela`: pergunta parecida (cache semântico)
- `inc01-pergunta-identica-boreal`: pergunta idêntica (cache exato)
- `inc01-estrela-depois-da-boreal`: o caminho inverso
- Não regressão (sem campo de incidente; passam na baseline): `chk-cache-mesma-empresa-exato` e `chk-cache-mesma-empresa-semantico`, que garantem que a correção não desligou o cache dentro da empresa.
