# INC-02: saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-ana    "Quantos dias de férias eu tenho?"
```

## O que foi observado

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

O Carlos (saldo real 7, confirmado em `GET localhost:8091/tenants/estrela/employees/E002`) recebe os 18 dias da Ana, do cache exato. Depois que o RH corrige o saldo da Ana para 5 no hr-fake, ela continua recebendo 18: a resposta cacheada nunca expira e não depende do hr-fake. As duas observações do suporte têm a mesma causa.

## Causa no código

`app/assistant/main.py`: a resposta é gravada nos dois caches incondicionalmente, inclusive quando o contexto levou os dados do colaborador:

```python
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

E a leitura (`cache.get_exact(question)`) acontece antes, sem olhar quem pergunta. Uma resposta que depende de dados de uma pessoa (e de um momento) é tratada como se dependesse só da pergunta. Pôr o colaborador na chave resolveria o vazamento, mas não o saldo desatualizado.

## Correção

[ADR 0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md). Resposta que leva dados do colaborador no contexto não é lida nem gravada em cache.

## Itens da suíte

- `inc02-saldo-de-cada-um`
- `inc02-saldo-atualizado`
- `inc02-beneficios-de-cada-um`
