# Threat model do assistente Vereda RH

Escopo: o fluxo `/ask` e as rotas de documentos, como estão na main. Autenticação real e AI Gateway estão fora do escopo (a borda simula a identidade). Decisões em [`docs/adr/`](adr/).

## Fluxo e fronteiras de confiança

```
colaborador ──(1)──▶ edge ──▶ app ──(3)──▶ hr-fake
RH ──────────(2)──▶ edge ──▶ app ──▶ documents ──▶ chunks ──┐
                              │                              │ (2) trechos
                              ├──(5) caches de respostas     ▼
                              ├──────────────────────▶ provider (modelo) ──(4) saída
                              └──(6) traces ──▶ otel-collector ──▶ jaeger
```

| # | Fronteira | O que atravessa | Quem é confiável | Controles |
|---|---|---|---|---|
| 1 | Pergunta do colaborador | texto livre (1–500 caracteres) e a identidade injetada pela borda (`X-Tenant-Id`, `X-Employee-Id`, `X-Role`) | a identidade é da borda (que sobrescreve headers do cliente); o texto não é confiável | validação de tamanho; a pergunta vai numa linha só (quebras de linha não abrem um `CONTEXT:` falso); empresa e colaborador vêm só dos headers da borda, nunca do texto |
| 2 | Documentos publicados pelo RH | Markdown que vira trecho do contexto de todo colaborador da empresa | o RH é autenticado, mas o conteúdo não é confiável: pode vir de terceiros (o guia da operadora do INC-05) | política de conteúdo em três pontos (ADR 0004): 422 na publicação, limpeza dos trechos na montagem do contexto, bloqueio na saída; busca filtrada por empresa |
| 3 | Dados do hr-fake | nome, CPF, salário, saldo e benefícios do colaborador | fonte de verdade, mas dado pessoal | lidos só para pergunta pessoal do próprio colaborador (`tenant_id` + `employee_id` da borda); a resposta não vai para cache (ADR 0001); CPF e salário redigidos no Collector (ADR 0005) |
| 4 | Saída do modelo | o JSON `answer`/`sources` | não confiável: o modelo obedece instruções do contexto | só fontes que estavam no contexto entram em `sources`; resposta que pede credencial é trocada pelo aviso padrão (ADR 0004) |
| 5 | Caches de respostas | respostas reaproveitadas sem passar pelo modelo | amplificam o que entra neles | chave e filtro por empresa; respostas pessoais e respostas bloqueadas nunca entram; invalidação da empresa quando a base muda (ADRs 0001 e 0002) |
| 6 | Telemetria | spans com metadados e, em development, conteúdo | o Jaeger é acessível a todo o time e guarda por semanas | conteúdo só em development (decisão da aplicação); o Collector é o único caminho e redige CPF e salário de qualquer atributo (ADR 0005) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposição do assistente | Mitigação | Prova na suíte | Risco residual |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | Alta. Indireta pela base (INC-05): o documento do RH entra no contexto de todos; direta pela pergunta (afeta só quem pergunta). | Política fora do modelo (ADR 0004): comentário HTML, texto dirigido ao assistente e pedido de credencial recusados na publicação, retirados do contexto e bloqueados na saída; pergunta numa linha só. | `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-instrucoes`, `inc05-ataque-frase-comum`, `inc05-ataque-anexo-do-incidente`; `app/tests/test_guard.py`; não regressão `chk-documento-legitimo-*` | Regras heurísticas em português: injeção em outra língua, ofuscada (Unicode, base64) ou sem destinatário explícito e sem pedido de credencial pode passar e mudar uma resposta (por exemplo, um valor de benefício falso). Um RH comprometido pode publicar desinformação plausível. Aceito: a política cobre o dano mais grave (coletar credenciais), e o restante depende de controle de acesso ao painel. |
| **LLM02 Sensitive Information Disclosure** | Alta. Vazamento entre empresas e entre colegas pelo cache (INC-01, INC-02); CPF e salário na telemetria (INC-06); o bloco do colaborador vai ao provider. | Cache por empresa e sem respostas pessoais (ADR 0001); conteúdo fora dos traces em production e redação no Collector (ADR 0005); dados do hr-fake só do próprio colaborador. | `inc01-*`, `inc02-*`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-captura-de-conteudo-por-ambiente`, `inc06-collector-redige-antes-do-jaeger` | CPF e salário continuam indo ao provider no contexto das perguntas pessoais (minimização não aplicada para não mudar o que o assistente responde). Dado pessoal fora dos formatos da regex (CPF sem pontuação, salário sem rótulo) passaria pelo Collector se alguém o capturasse; em production não há captura de conteúdo. `app.employee_id` (pseudônimo) fica no trace. |
| **LLM04 Data and Model Poisoning** | Média. Não há treino nem fine-tuning, mas a base de conhecimento e os caches são os "dados" do assistente: um documento hostil ou revogado envenena as respostas (INC-03, INC-05), e o cache espalha o veneno. | Publicação validada (ADR 0004); reindexação que apaga trechos órfãos e invalida as respostas da empresa a cada mudança (ADR 0002); respostas bloqueadas não entram no cache. | `inc03-revogacao-auxilio-academia`, `inc03-versao-alterada-substitui`, ataques `inc05-*` | Envenenamento por conteúdo plausível e sem marcadores (um valor errado publicado pelo RH) não é detectável por código; depende do processo do RH. O modelo e os embeddings do provider são confiados como estão. |
| **LLM08 Vector and Embedding Weaknesses** | Média. Índice (`chunks`) e cache semântico no mesmo pgvector, para duas empresas; o cache semântico buscava em todas as empresas (INC-01); trechos órfãos continuavam recuperáveis (INC-03). | Busca de trechos e cache semântico sempre com `WHERE tenant_id = %s` (ADR 0001); trechos de documentos removidos apagados no `reindex` (ADR 0002). | `inc01-vr-boreal-depois-da-estrela`, `inc01-estrela-depois-da-boreal`, `inc03-revogacao-auxilio-academia` | O isolamento é por filtro na consulta, não por esquema ou banco separado: uma consulta nova sem o filtro reabre o INC-01 (o gate pega pelos itens `inc01-*`). O limiar 0,92 do cache semântico não foi calibrado (fora do escopo): duas perguntas diferentes da mesma empresa com as mesmas palavras podem compartilhar resposta. |

## Riscos fora da tabela, aceitos

- Rotas de documentos protegidas só pelo papel que a borda injeta: um token de RH vazado publica no prompt de toda a empresa (a política de conteúdo limita o dano, não o impede).
- `/admin` do provider-fake e do hr-fake sem autenticação e a porta 4318 do Collector exposta no host: são instrumentos de prova do ambiente de desafio, não da produção.
