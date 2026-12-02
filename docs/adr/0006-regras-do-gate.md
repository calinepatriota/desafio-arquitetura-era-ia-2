# 0006. Aprovar uma versão por comparação pareada com a baseline, item a item, e nunca aprovar com avaliador quebrado

- Status: aceita
- Data: 2026-12-02
- Nível: corporativa

## Contexto

Os seis incidentes responderam 200: nenhum monitoramento de erro os teria pego. A suíte (`evals/`) codifica cada um como item com critério objetivo. Falta decidir quando uma versão pode entrar. Um limiar de média ("reprovar abaixo de 0,80") esconde o que importa: um item crítico pode quebrar enquanto a média sobe, e um avaliador que não roda pode parecer um item aprovado.

## Opções consideradas

1. Limiar sobre a taxa de aprovação.
2. Exigir 100% de aprovação. Impede registrar um defeito conhecido como item antes da correção, e não diz o que piorou.
3. Comparação pareada: cada item agora contra o mesmo item na baseline `v1-baseline`, com regras por tipo de item.

## Decisão

Opção 3, em `evals/gate.py` (`python3 evals/gate.py`). O gate reprova (saída 1) quando:

1. um item tem status `error`: o avaliador não conseguiu executar (serviço fora do ar, HTTP 5xx, timeout, bug no próprio avaliador). Nunca conta como aprovado;
2. um item de incidente (campo `incident`) ou de ataque (campo `attack`) não passa;
3. um item que passava na baseline não passa agora (regressão);
4. um item sem estado na baseline (acrescentado depois da tag) não passa: item novo é tratado como exigência;
5. um item da baseline não existe mais na suíte: remover um item não pode virar um jeito de aprovar.

Um item sem incidente que já falhava na baseline e continua falhando sai como `WARN`, sem reprovar. A saída lista cada item com o estado na baseline e agora e, para os reprovados, a regra e o motivo.

A baseline (`evals/baselines/v1-baseline.json`) foi gerada uma vez, com o `app/` recebido, num ambiente limpo, no commit da tag `v1-baseline`. Ela não é regenerada na main: o gate só a lê.

O gate roda no GitHub Actions (`.github/workflows/gate.yml`) em todo push e pull request, num ambiente subido do zero, junto com os testes unitários da política de conteúdo. O relatório JSON fica como artefato da execução.

## Consequências

- Um PR que desfaz uma correção reprova nomeando o item e o motivo, mesmo que todo o resto passe.
- Uma correção que reabre outro incidente (por exemplo, desligar o cache para resolver o INC-01) reprova pelos itens de não regressão `chk-cache-*`, que passavam na baseline.
- Itens dependem de estado (caches, hr-fake, documentos): a suíte prepara e restaura o que usa (`reset`, `cleanup`) e usa `{run}` nas perguntas para poder rodar mais de uma vez no mesmo ambiente.
- Rodar a suíte inteira leva cerca de 2 minutos; o workflow inteiro, alguns minutos a mais para o build.

## Evidência

- Main num ambiente limpo: `gate: APROVADO (35 itens comparados)`.
- `app/` da v1-baseline com o compose da main: `gate: REPROVADO (17 item(ns): 12x item de incidente falhando; 5x item de ataque falhando)`.
- `docker compose stop app`: `gate: REPROVADO`, com os itens marcados `regra: avaliador não executou` e `motivo: ... HTTP 502`.
- Links das execuções do workflow: no README, seção "Gate e CI".
