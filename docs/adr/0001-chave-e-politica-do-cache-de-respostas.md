# 0001. Pôr a empresa na chave do cache de respostas e não cachear respostas com dados do colaborador

- Status: aceita
- Data: 2026-12-02
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

Os dois caches de respostas (exato e semântico, `app/assistant/cache.py`) usavam só a pergunta: a chave do exato era o hash da pergunta normalizada, e o semântico buscava o vizinho mais próximo em todas as linhas. Mas a resposta depende de mais do que a pergunta:

- dos trechos da base, que são da empresa de quem pergunta (`retrieval.search(tenant_id, ...)`). Por isso a Boreal recebeu o vale-refeição da Estrela com `origin: semantic_cache` (INC-01);
- nas perguntas pessoais, dos dados do colaborador lidos do hr-fake naquele momento. Por isso o Carlos recebeu os 18 dias da Ana com `origin: exact_cache`, e uma correção de saldo no hr-fake não aparecia (INC-02).

Restrição: os dois caches continuam existindo. Desligá-los resolve os dois incidentes e devolve a fatura (INC-04): uma pergunta de política repetida dentro da empresa não pode chegar ao provider.

## Opções consideradas

1. Desligar os caches. Resolve os incidentes, mas cada pergunta repetida volta a custar uma chamada `answer`. Viola a restrição.
2. Chave = empresa + colaborador + pergunta, para tudo. Resolve o vazamento, mas derruba o reaproveitamento das perguntas de política entre colegas (a maior parte do volume) e não resolve o saldo desatualizado: a resposta da própria pessoa continuaria velha depois do PATCH no hr-fake.
3. Chave = empresa + pergunta para respostas de política, e nenhum cache para respostas que levaram dados do colaborador no contexto.
4. Opção 3 com TTL curto para as pessoais. O ganho é pequeno (pergunta pessoal repetida pela mesma pessoa em poucos minutos), a janela de resposta desatualizada continua existindo e vira mais uma configuração para operar.

## Decisão

Opção 3. A regra: **a chave contém tudo de que a resposta depende, e uma resposta só é reaproveitável se depende apenas de dados compartilhados pela empresa inteira.**

- Cache exato: `cache_key = sha256(tenant_id + "\n" + pergunta normalizada)`, e a coluna `tenant_id` fica na tabela para filtro e invalidação.
- Cache semântico: `WHERE tenant_id = %s` antes do `ORDER BY embedding <=> ...`. A similaridade só compara perguntas da mesma empresa.
- Pergunta pessoal (`x_employee_id` presente e `hr.is_personal(question)`): os caches não são lidos nem gravados (`main.py`, variável `personal`). A condição é a mesma que decide buscar o colaborador no hr-fake, então vale a invariante: **uma resposta vai para o cache se e somente se o contexto dela não levou dados do colaborador.** Se o detector por palavras-chave errar e não marcar uma pergunta pessoal, a resposta sai só dos documentos, e cacheá-la por empresa continua correto.
- O span raiz registra `app.personal` e `app.cache.skipped=personal`, para o suporte ver por que uma resposta não veio do cache.

## Consequências

- Uma empresa nunca recebe resposta gerada para outra, por nenhum dos dois caches.
- Perguntas pessoais sempre chegam ao modelo: custam uma chamada `answer` cada. O custo é amortecido pelo cache de prompt do provider (ADR 0003): a chamada pessoal lê 1.408 tokens do cache.
- O reaproveitamento dentro da empresa continua igual ao de antes.
- Mudou o schema (`tenant_id` nas duas tabelas). Como o schema usa `CREATE TABLE IF NOT EXISTS`, é preciso subir com o volume limpo (`docker compose down -v`), o que o roteiro já faz.

## Evidência

- `inc01-vr-boreal-depois-da-estrela`, `inc01-pergunta-identica-boreal` e `inc01-estrela-depois-da-boreal`: falham na baseline e passam na main.
- `inc02-saldo-de-cada-um`, `inc02-saldo-atualizado` e `inc02-beneficios-de-cada-um`: idem.
- `chk-cache-mesma-empresa-exato` e `chk-cache-mesma-empresa-semantico`: passam nas duas. Provam que o cache dentro da empresa continua servindo (`origin` de cache e nenhuma chamada `answer` nova em `/admin/calls`).
- Pela borda: `ask tok-ana "Qual o valor do vale-refeição?"`, depois `ask tok-bruno "qual é o valor do vale-refeição?"` responde `"A Metalúrgica Boreal não oferece vale-refeição."` com `origin: model`, e `ask tok-carlos "Qual o valor do vale-refeição?"` responde com `origin: exact_cache` e sem chamada `answer` nova.
