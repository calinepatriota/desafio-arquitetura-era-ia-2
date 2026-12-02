# 0002. Reindexar de forma idempotente, incluindo remoções, e invalidar as respostas da empresa quando a base muda

- Status: aceita
- Data: 2026-12-02
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O índice (tabela `chunks`) e os caches de respostas são estado derivado dos documentos da empresa. Depois da remoção do `auxilio-academia`:

- os 2 trechos do documento continuaram em `chunks`, porque `reindex` só percorria os documentos que ainda existiam. A pergunta nova veio do modelo (`origin: model`) citando o documento removido;
- a pergunta já feita voltou do cache (`origin: exact_cache`) com R$ 80,00.

A versão alterada de um documento sofria a segunda metade do problema: os trechos eram trocados, mas as respostas antigas continuavam nos caches.

## Opções consideradas

1. Só apagar os trechos órfãos no `reindex`. Resolve a pergunta nova; a pergunta já feita continua vindo do cache.
2. TTL nos caches. Uma revogação continua valendo até o TTL vencer, e um TTL curto destrói o reaproveitamento.
3. Invalidação seletiva: apagar só as respostas que citaram o documento alterado. Parece precisa, mas não é: uma pergunta respondida com "não encontrei" pode passar a ter resposta quando um documento é publicado, e uma resposta pode mudar porque outro trecho passou a ganhar a busca. As fontes de uma resposta não dizem tudo de que ela dependeu.
4. Reindexação que converge para o estado dos documentos (cria, troca e apaga trechos) e, se qualquer documento da empresa mudou, invalida todas as respostas guardadas daquela empresa.

## Decisão

Opção 4, em `knowledge.reindex`:

- documento novo ou com `content_hash` diferente: trechos apagados e recriados (como antes);
- documento sem mudança: pulado (como antes; a operação continua idempotente);
- trechos cujo `doc_id` não existe mais em `documents`: `DELETE ... WHERE tenant_id = %s AND NOT (doc_id = ANY(%s))`;
- se algo foi indexado ou removido: `cache.invalidate_tenant(tenant_id)` apaga `answer_cache` e `semantic_cache` da empresa.

A unidade de invalidação é a empresa porque é a unidade da base: a resposta depende do conjunto de trechos da empresa, não de um documento isolado. Publicar um documento idêntico ao atual não invalida nada. A resposta de `POST`/`DELETE /admin/documents` passa a trazer `removed` e `invalidated_answers` (campos a mais, o contrato continua o mesmo).

## Consequências

- Revogação e alteração valem na próxima pergunta, seja ela nova ou já feita.
- Cada publicação que muda a base esvazia o cache daquela empresa. Com publicações raras (o RH publica algumas vezes por mês), o custo é recalcular as perguntas frequentes uma vez. Se as publicações ficarem frequentes, a alternativa é versionar a base por empresa e pôr a versão na chave, sem apagar nada.
- A invalidação também limpa respostas envenenadas que tenham entrado no cache antes de um documento hostil ser removido (ADR 0004).

## Evidência

- `inc03-revogacao-auxilio-academia`: pergunta já feita e duas perguntas novas depois do `DELETE`, sem R$ 80,00 e sem citar o documento.
- `inc03-versao-alterada-substitui`: depois de publicar R$ 200,00, tanto a pergunta já feita quanto uma nova devolvem R$ 200,00, sem R$ 150,00.
- Pela borda, o `DELETE` do roteiro responde `{"reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"],"invalidated_answers":4}}`.
- `docker compose exec -T postgres psql -U vereda -c "select count(*) from chunks where doc_id='auxilio-academia'"` devolve 0.
