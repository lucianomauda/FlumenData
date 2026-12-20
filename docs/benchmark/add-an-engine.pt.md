# Adicionar uma engine

O engine lab é construído para que uma décima engine, ou uma carga de trabalho diferente, seja uma mudança pequena: o orçamento, os cenários, as rodadas, a validação, a tabela de resultados, o notebook e o dashboard não sabem quais engines existem. Esta página lista o que um adaptador precisa fazer, onde registrá-lo, de quais pins e testes ele precisa e, na última seção, como rodar o lab com os seus próprios dados. Leia antes a [metodologia](methodology.md): uma engine que não segue as regras de justiça dela não é comparável.

## A interface de engine {#interface}

Uma engine é uma classe de `bench/flumendata_bench/engines/` que estende `Engine` (`bench/flumendata_bench/engine.py`). Uma engine que executa SQL estende `SqlEngine` e implementa `execute_sql`; uma que executa código próprio (Polars, pandas) implementa `run_query`.

| Membro | O que faz |
|---|---|
| `name` | O nome usado nos arquivos de rodada, em `engines/__init__.py` e na coluna `engine` |
| `setup()` | Inicia a sessão, a conexão ou o servidor em processo. Chamar `teardown` depois de uma falha aqui precisa ser seguro |
| `load()` | Torna as oito tabelas consultáveis: registra os arquivos, ou os lê para a memória. Cronometrado à parte das consultas (`setup_s`, `load_s`) |
| `run_query(n)` | Executa a consulta `n` e devolve a resposta inteira como um `Result` (nomes de colunas e linhas de valores Python) |
| `teardown()` | Libera o que o `setup` iniciou |
| `versions()` | A versão da engine e as versões das bibliotecas cliente por onde ela roda |
| `settings()` | As configurações efetivas: número de threads, limite de memória, tudo o que decide como a engine rodou |
| `data_access` | `lazy` se cada consulta lê os arquivos, `in_memory` se o `load` os lê uma vez |
| `money_type` | `decimal` se a engine calcula nos tipos da entrada, `float64` se não consegue |
| `needs_stack` | `True` se a engine roda em outro container (um cluster ou um servidor) |
| `sql_dialect` | O diretório em `bench/queries/sql/` com as variantes de SQL desta engine, ou nenhum |

O ciclo de vida de uma engine num processo:

```python
engine = Engine(scenario, source)
engine.setup()
engine.load()
result = engine.run_query(1)
engine.teardown()
```

## Adicione a engine em cinco passos {#steps}

1. **Adicione a dependência.** Coloque o pacote em `images/bench/pyproject.toml`, rode `just lock bench` para atualizar o `images/bench/uv.lock` (com hashes) e `just build bench`. As bibliotecas Python são fixadas nesse lock e em nenhum outro lugar. Um binário ou uma extensão que não é pacote Python precisa de versão e checksum no `versions.env` e de um `ADD --checksum` no Dockerfile; só o version-researcher edita o `versions.env`, com evidência. O pacote do harness `bench/pyproject.toml` não tem dependências próprias de propósito, e o `just lint` confere isso. Acrescente o módulo à verificação de imports do `images/bench/verify-build.sh`, para o build falhar se ele não importar.
2. **Escreva o adaptador** em `bench/flumendata_bench/engines/<nome>_engine.py`. Ele precisa:
    - definir o número de threads a partir de `self.scenario.cpus` na configuração própria da engine (as variáveis de ambiente de threads são definidas antes do import, mas uma engine pode precisar de mais);
    - definir um limite de memória a partir de `self.scenario.engine_memory_bytes`, se a engine tiver um;
    - ler os dados por `self.source`, que traz o endpoint S3 e a chave somente leitura; nunca imprimir, registrar em log nem colocar a chave num erro (o harness limpa a saída, mas não dependa disso);
    - pedir diretórios de spill a `self.scratch(nome)`; eles ficam no volume de scratch e são removidos depois;
    - informar suas configurações reais em `settings()`, para a linha mostrar o que rodou, não o que foi pedido.
3. **Registre-a** em `ENGINES` de `bench/flumendata_bench/engines/__init__.py` e coloque o nome em `ORDER` de `bench/flumendata_bench/rounds.py` (engines dentro do runner primeiro, servidores por último; um nome ausente de `ORDER` roda por último). Um arquivo de rodada que lista um nome ausente de `ENGINES` é recusado.
4. **Dê as consultas a ela.** Uma engine que fala SQL usa os arquivos comuns de `bench/queries/sql/`; onde ela não consegue rodar um, acrescente uma variante `bench/queries/sql/<dialeto>/qNN.sql` e defina `sql_dialect`; a variante aparece em `query_variant` em toda linha dessa consulta, e a diferença continua visível no repositório. Uma engine com código próprio acrescenta `bench/queries/<nome>_q.py` com uma função por consulta, como Polars e pandas fazem.
5. **Liste-a num arquivo de rodada** (próxima seção) e acrescente os testes ([Testes](#tests)).

Se a engine roda em outro container, defina `needs_stack = True` e dê ao runner uma verificação de que o servidor está no orçamento do cenário, em `bench/flumendata_bench/cluster.py` e no preflight de `bench/flumendata_bench/runner.py`, ao lado das do Spark e do Trino. Um servidor que não pode ser verificado não é um participante justo, e a rodada precisa recusá-lo.

## Um arquivo de rodada {#round-file}

Uma rodada é um arquivo YAML em `bench/rounds/`. A DAG e o `just bench` nomeiam o mesmo arquivo, então executam a mesma coisa; ninguém que possa disparar a DAG consegue mudar o que uma rodada faz.

```yaml
description: todas as engines, 22 consultas, SF1, três repetições
scales: [1]
engines: [duckdb, polars, spark_connect]
queries: 1-22
reps: 3
timeout_s: 900
only_scales:
  polars: [1]
```

| Chave | Significado |
|---|---|
| `description` | Texto para pessoas |
| `scales` | Os fatores de escala: 1 ou 10; cada um precisa existir no RustFS (`just bench-data`) |
| `engines` | As engines a executar, entre os nomes registrados |
| `queries` | As consultas: `1-22`, ou uma lista como `"1,3,6"` |
| `reps` | Repetições de cada consulta num processo filho; pelo menos 3, a menos que a rodada seja de smoke |
| `timeout_s` | Segundos que um filho de consulta pode rodar, todas as repetições juntas; um filho morto é um resultado |
| `only_scales` | Engines que rodam só em algumas escalas (uma engine com `data_access = in_memory` precisa constar aqui quando há uma escala maior) |
| `smoke` | `true` para uma rodada curta de testes; menos de 3 repetições são permitidas |

O cenário não está no arquivo: ele é o orçamento do container que executa a rodada.

## Validação {#validation}

Um adaptador não escreve nada para a validação. O harness compara cada resposta com a referência lida dos conjuntos de respostas da extensão `tpch` do DuckDB, com as regras de tolerância e de empate da [metodologia](methodology.md#validation). Se a nova engine devolve outro formato, corrija o adaptador, não a comparação: uma engine que precise de uma comparação mais frouxa precisa antes de um argumento numa revisão. O comando `agree` do harness executa duas engines e mostra como cada uma se compara com a resposta oficial e com a outra, que é o jeito de descobrir por que uma difere.

## Testes {#tests}

- **Testes unitários e de engine** rodam na imagem do engine lab, no fator de escala 0,01 e sem rede: `bench/tests/test_engines_local.py` executa cada engine que não precisa de servidor contra as 22 respostas oficiais; o `bench/tests/test_units.py` cobre as peças do harness que não precisam de engine (cenários, o catálogo de consultas, a validação, a CLI, a limpeza de segredos), o `bench/tests/test_rounds.py` cobre as rodadas, as verificações que recusam uma rodada e o mapeamento do carregador com os servidores simulados, e o `bench/tests/test_dataframe_queries.py` cobre as traduções de Polars e pandas contra as respostas oficiais. Acrescente a nova engine ao primeiro, e um teste de que o adaptador informa `settings()` honestos e nunca imprime a chave.
- **Engines servidores** são cobertas pelos testes da stack: uma rodada `smoke-servers` pelo `just bench`, o `tests/test_13_bench_data.py` (os dados, a chave somente leitura e as tabelas externas pelo Spark Connect e pelo Trino) e o `tests/test_14_bench_results.py` (o carregador contra uma tabela Delta de verdade). O CI também roda a rodada `smoke` pela DAG de benchmark.
- **Rode os testes unitários** a partir da raiz do repositório, na imagem com os limites de um runner e um volume de scratch que permita executáveis (as bibliotecas nativas da JVM são carregadas dele). Os testes que iniciam uma JVM ou um servidor Rust levam o marcador `slow`:

```bash
SPARK_VERSION="$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
docker run --rm --network none --cpus 4 --memory 4g --user 10004:10004 --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp:size=1g,mode=1777 -v /data -e FD_BENCH_SCRATCH=/data \
  -v "$PWD/bench:/work/bench:ro" -w /work/bench "flumendata.local/bench:${SPARK_VERSION}" \
  /opt/python/bin/python -m pytest -q tests
```

- **O `just lint`** confere os pins, os formatos e a documentação bilíngue; rode-o antes de enviar a mudança.

## Pins e atualizações {#pins}

Tudo o que a nova engine precisa é fixado como o resto da stack: pacotes Python no `images/bench/uv.lock` com hashes, binários por checksum no `versions.env`, nada baixado quando um container roda. O Renovate propõe atualizações dos pacotes de `images/bench/pyproject.toml`; quando a nova engine amarra sua versão a outra coisa (como o DuckDB amarra o pacote Python ao build da extensão, e o Daft limita o pyarrow), acrescente uma regra ao `renovate.json` com o motivo. Veja [Compatibilidade](../reference/compatibility.md) para as versões fixadas e as condições de segurança do runner, e o [ADR-009](../adr/0009-engine-benchmark.md) para as decisões.

## Benchmark com os seus próprios dados {#own-data}

O lab é uma ferramenta para construir projetos de dados, não só para o TPC-H. Um conjunto de dados público real, como os pagamentos do Auxílio Brasil do Portal da Transparência, pode passar por ele. Não existe código para isso na v2; esta seção diz o que você trocaria e o que já funciona.

**O que trocar**

- **Os dados e o manifesto.** Converta os arquivos para Parquet, coloque-os sob um prefixo do bucket `bench`, registre-os como tabelas no metastore e escreva um manifesto com o sha256 de cada arquivo, para uma rodada poder recusar dados alterados. O gerador `images/bench/datagen.py` e seus manifestos de referência são o modelo. A chave somente leitura é limitada a `bench/tpch/`; um prefixo diferente significa ampliar essa política no `storage-init`, o que é uma mudança nas condições de segurança e recebe a revisão de uma.
- **As consultas.** Escreva os arquivos SQL (e as funções de DataFrame) da sua carga. O harness numera as consultas como inteiros de 1 a 22 (`bench/flumendata_bench/catalogue.py`), e a tabela de resultados tem uma coluna `query` inteira; uma carga com outros nomes ou mais consultas precisa de um mapeamento, ou de uma mudança no catálogo e na tabela.
- **A validação das respostas.** Não existe conjunto oficial de respostas para os seus dados. Calcule a referência com duas engines independentes que precisam concordar (o comando `agree` faz isso) e mantenha as respostas fora do repositório se os dados não forem seus para redistribuir. Uma linha sem referência é guardada como `unvalidated`, o que o notebook mostra.

**O que funciona como está**

- O runner com o mesmo orçamento para toda engine, os cenários `4x4` e `4x8`, as verificações que recusam uma rodada, execuções frias e quentes, as falhas como resultados.
- Os arquivos de rodada, o `just bench`, o `just bench-create` com a DAG, o loader e o `just bench-export`.
- A tabela de resultados `bench.results` com todos os seus campos de procedência.
- O notebook e o dashboard, que leem a tabela. Eles selecionam por padrão as rodadas chamadas `full-sf1` e `full-sf10`; para uma rodada com outro nome, defina `ROUND_IDS` no notebook e amplie a seleção do dashboard.

Confira a licença e as regras de privacidade de qualquer conjunto de dados antes de carregá-lo: dados públicos ainda podem conter dados pessoais.

## Páginas relacionadas {#related}

- [Metodologia](methodology.md): as regras que a sua engine precisa seguir.
- [ADR-009: benchmark de engines](../adr/0009-engine-benchmark.md): por que o lab é construído assim.
- [Comandos](../configuration/commands.md): `just bench`, `just bench-data`, `just bench-scenario` e o resto.
