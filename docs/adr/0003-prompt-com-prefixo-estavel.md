# 0003. Montar o prompt do mais estável para o mais volátil, com a data e a hora depois do prefixo fixo

- Status: aceita
- Data: 2026-12-02
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O cache de prompt do provider é por prefixo: a partir de 1.024 tokens iguais aos de uma chamada dos últimos 5 minutos, a entrada repetida custa 10% do preço. As instruções fixas (`MANUAL`) têm ≈ 1.440 tokens e se repetem em toda chamada. Em 12/08 (`app/CHANGELOG.md`), a data e a hora atuais passaram a abrir o system prompt. Com isso, o primeiro caractere diferente ficou logo no começo da entrada, e `cached_tokens` passou a ser 0 em todas as chamadas. A entrada ficou ≈ 3,4 vezes mais cara (a mesma proporção de US$ 1,59 → US$ 5,43 por dia do relato) e ≈ 0,56 s mais lenta por chamada (0,4 ms por token não cacheado).

Restrição: o modelo continua recebendo a data e a hora em toda chamada.

## Opções consideradas

1. Tirar a data e a hora. Quebra a feature de 12/08.
2. Arredondar a data para o dia. O prefixo volta a casar dentro do dia, mas o modelo perde a hora, e a primeira chamada de cada dia continua pagando o prefixo inteiro.
3. Manter o horário exato, mas depois do prefixo estável: `MANUAL` primeiro, data e hora no fim do system, e a pergunta, a empresa e o contexto na mensagem do usuário.

## Decisão

Opção 3, em `prompt.system_prompt()`: `f"{MANUAL}\nData e hora atual: {now}"`. A regra geral da montagem (docstring de `prompt.py`): **o que é igual em toda chamada vem primeiro; o que varia vem depois, do menos para o mais volátil.** O system prompt é o mesmo para as duas empresas (o nome da empresa está na mensagem do usuário), então o prefixo também é aproveitado entre empresas e em perguntas pessoais.

## Consequências

- Toda chamada depois da primeira, dentro de 5 minutos, lê 1.408 tokens (11 blocos de 128) do cache do provider. A entrada de uma chamada cai de ≈ US$ 0,0041 para ≈ US$ 0,00094 ((1.642 − 1.408) × 2,50 + 1.408 × 0,25, por milhão).
- Quem mexer no começo do `MANUAL`, ou puser algo variável antes dele, quebra o cache em silêncio, sem erro. Por isso o gate tem dois itens que medem `cached_tokens`. O span `chat gpt-fake-large` carrega `gen_ai.usage.cache_read.input_tokens`, o que torna a queda visível no Jaeger.

## Evidência

- `inc04-prefixo-no-cache-do-provider`: a segunda chamada `answer` seguida tem `cached_tokens >= 1024`.
- `inc04-prefixo-entre-empresas`: idem entre uma pergunta de política da Boreal e uma pergunta pessoal da Estrela.
- Passo 5 do roteiro: `/admin/calls` mostra `('answer', 1642, 1408)` para a segunda chamada (antes: `cached_tokens=0`).
- Em development, `gen_ai.input.messages` no trace termina o system com `Data e hora atual: 2026-12-02T17:22:04.496707-03:00`.
