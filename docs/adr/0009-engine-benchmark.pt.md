# ADR-009: Benchmark de engines: derivado do TPC-H, um orçamento para todas

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-18 (D1 alterada no mesmo dia, durante a tarefa 4.3; decisão 10 alterada em 2026-12-19, o aquecimento do servidor) |
| Tarefas | 4.0 (versões e fontes), 4.1 (dados), 4.2 (harness e engines), 4.3 (runner, cenários, resultados), 4.4 (notebook e dashboard), 4.5 (documentação) |

## Contexto

Um objetivo do FlumenData é ser a ferramenta sobre a qual se constrói um projeto de dados, e a primeira pergunta de um projeto assim é em qual engine rodá-lo. A stack já roda Spark e Trino. DuckDB, DataFusion, Polars, pandas, Daft e Sail são as engines com que as pessoas as comparam. Uma comparação só serve se for justa e puder ser repetida por outra pessoa: os mesmos dados, a mesma CPU e memória, uma resposta conferida quanto à correção, e cada número guardado com os fatos que o explicam.

Três coisas tornam isso difícil num homelab. As engines são coisas de tipos diferentes (uma biblioteca num processo, um servidor, um cluster), então "os mesmos limites" precisa ser definido. O host é uma máquina de classe laptop, muitas vezes uma VM WSL2 com um cache de disco que o benchmark não controla. E a carga padrão, o TPC-H, tem regras sobre como seu nome e seus dados podem ser usados.

A fase 4 do [plano](../roadmap/v2-plan.md) constrói o lab. O dono do projeto tomou as decisões abaixo em 2026-12-18 (D1 a D8) e alterou a D1 durante a rodada de correções da tarefa 4.3.

## Decisão

### A carga e os dados

1. **As consultas são derivadas do TPC-H.** As 22 consultas rodam com os parâmetros da execução de validação da especificação. Os dados vêm do `tpchgen-cli`, cujos autores verificam a saída byte a byte contra o `dbgen` oficial, e que é determinístico: um manifesto com o sha256 de cada arquivo é a prova, e uma rodada recusa dados cujo manifesto difere da referência commitada.
2. **Escalas (D2).** SF1 é a escala padrão e de validação. SF10 existe sob demanda (`just bench-data 10`, a rodada `full-sf10`) e **nada na v2 a executa** (dono do projeto, 2026-12-18). pandas e Daft mantêm as tabelas na memória e rodam só em SF1. Não existe SF100.
3. **Toda engine lê os mesmos arquivos Parquet do RustFS (D8).** Os arquivos ficam em `s3://bench/tpch/sf{N}/<tabela>/`. As engines do runner os leem diretamente, com uma chave somente leitura limitada a `bench/tpch/`; Spark e Trino leem os mesmos arquivos como tabelas externas do metastore, com a chave de carga de trabalho da stack. **Não há cópia Delta** nem cópia local para nenhuma engine. Motivo: uma tabela Delta é outra entrada, um formato que só algumas engines leem, e custa mais uma cópia e uma passada do Spark; uma cópia local esconderia o caminho do object store que o cluster e o Trino sempre percorrem. Uma comparação precisa dar a toda engine os mesmos bytes pelo mesmo caminho. A extensão S3 do DuckDB é embutida na imagem com um checksum.

### O orçamento (D1 alterada, D3, D4)

4. **Um cenário é um orçamento total de CPUs e memória** com o nome `<CPUs>x<GiB>`; os dois números não precisam ser iguais. Existem dois cenários: `4x4` (4 CPUs, 4 GiB, pensado para hosts de 16 GB e medido num host de 24 GiB) e `4x8` (4 CPUs, 8 GiB, para um host de cerca de 24 GB). O primeiro desenho tinha o `4x4` e um `8x8` com dois workers; o dono do projeto trocou o `8x8` pelo `4x8` porque em SF1, nas rodadas de desenvolvimento do primeiro harness (não guardadas), mais CPUs não mudaram nada (o `8x8` se comportou como o `4x4`) e a memória era a restrição (uma engine foi morta numa consulta com 4 GiB).
5. **Toda engine recebe exatamente o orçamento.** As engines em processo rodam num container runner que o tem como limite (`bench-runner` para o `4x4`, `bench-runner-2` para o `4x8`). O **cluster Spark inteiro, driver e worker, está dentro do orçamento**: o `4x4` é um driver de 1 CPU e 1280 MiB mais um worker de 3 CPUs e 2816 MiB; o `4x8` é 1 CPU e 2048 MiB mais 3 CPUs e 6144 MiB. Os heaps das JVMs seguem uma regra tirada de rodadas medidas: um heap é o que sobra do seu container depois da memória nativa que foi medida e de uma margem de cerca de 300 MiB (driver de 512 MiB e executor de 1600 MiB no `4x4`; 1536 MiB e 4608 MiB no `4x8`). O heap do driver do `4x8` é a exceção: 2048 MiB menos 1536 MiB deixa 512 MiB, menos que a memória nativa medida do driver, de cerca de 520 MiB. Na rodada de referência o driver usou 1827 de 2048 MiB de memória anônima (89%) e não foi morto; se esse heap está certo é um item aberto do plano. **O Trino recebe o orçamento inteiro (D3)**: suas CPUs e memória, um heap de 75% do container, memória por consulta por nó de 50% do heap e uma folga de 25%. O master do Spark e o RustFS (2 GiB durante as rodadas) ficam fora do orçamento e são declarados; o master foi medido nas rodadas de referência (até 422 MiB, seção 4.1 do plano) e uma rodada não o registra, e o RustFS não tem limite de CPU. Nenhum container de um cenário pode usar swap. Os números de cada cenário estão num só arquivo, `bench/scenarios/<nome>.env`.
6. **O orçamento é aplicado por uma receita e verificado pelo runner (D4).** O `just bench-scenario <cenário>` redimensiona o cluster Spark, o Trino e o RustFS com variáveis desse único comando (nunca o `.env`) e rotula o que mudou; o `just up` devolve todos os padrões. A DAG nunca altera containers. Antes de uma rodada o runner lê o próprio cgroup, o `/v1/status` do Trino e o cluster Spark via Spark Connect, e **recusa uma rodada que não corresponde**, com uma mensagem que nomeia o comando que corrige; ele verifica de novo depois de cada engine servidor. Uma linha leva o `scenario_applied`, o resultado dessas verificações.

### Resultados e respostas (D5, D6, D7)

7. **Resultados (D5).** O runner grava linhas JSON num volume e não tem chave de escrita e não grava tabela nenhuma: quem grava é o loader. Um loader as mescla na tabela Delta `bench.results` via Spark Connect (idempotente), como terceira tarefa da DAG do benchmark (`run_benchmark`, `run_benchmark_4x8`, `load_results`) e no `just bench`. O CSV vem da tabela (`just bench-export`). Uma execução com falha, morta ou inválida é uma linha como as outras.
8. **Respostas de referência (D6).** Elas são lidas quando os testes e as rodadas executam, dos conjuntos de respostas guardados na extensão `tpch` do DuckDB (`tpch_answers()`; a extensão é embutida com um checksum), e **nunca são commitadas**: os arquivos oficiais de respostas trazem a licença de usuário final do TPC, cujas cláusulas sobre cópia e redistribuição não permitem entregá-los no repositório. Onde não há resposta oficial, duas engines independentes precisam concordar (`agree`: DuckDB e Spark), e a linha é guardada como `unvalidated`. A validação usa as regras de tolerância e de ordem da especificação.
9. **Redação (D7).** Os resultados são "derivados do TPC-H" e nunca são chamados de resultados do TPC-H. Onde há resultados (a página de metodologia, o notebook, o dashboard) aparece a frase exata da política de uso justo do TPC: "The FlumenData engine lab is derived from the TPC Benchmark H and as such is not comparable to published TPC Benchmark H results, as the FlumenData engine lab results do not comply with the TPC Benchmark H Specification." O ambiente é declarado em cada linha e os desvios (dialetos de SQL, sem funções de refresh) são listados.

### Medição

10. **Fria é um processo novo para as engines do runner, e uma sessão de cliente nova num servidor aquecido para o Spark Connect e o Trino.** Cada consulta roda num processo filho próprio; a repetição 1 é fria e as seguintes são quentes. Logo antes da vez de cada engine servidor, o runner envia um comando sem cronometragem, `SELECT count(*) FROM nation`, para que a partida do próprio servidor não seja cobrada da sua primeira consulta; o tempo dele fica em `engine_run.warm_up`. O cache de arquivos do sistema operacional não pode ser esvaziado sem privilégios, e no WSL2 o host Windows faz cache do disco virtual, então fria nunca é realmente fria. O aquecimento deixa um resíduo (as primeiras consultas do Trino na primeira rodada depois de uma reinicialização são cerca de 1 s mais lentas), então os tempos frios só se comparam entre rodadas com o mesmo histórico (as duas rodadas de referência rodaram logo depois do `just bench-scenario`). Isso está dito na metodologia.
11. **Falhas são resultados.** Uma engine morta pelo kernel (código de saída -9), um timeout e uma resposta errada são guardados; toda consulta e repetição que um processo de engine não reportou vira uma linha de erro.
12. **A memória é medida com vários instrumentos nomeados**, nunca um só número: a memória residente amostrada do cliente, o cgroup do runner, a memória amostrada da JVM do Trino e o cgroup dos workers do Spark. O driver do Spark não está em nenhuma das colunas de servidor porque um cliente não consegue ler o cgroup dele.
13. **Procedência em cada linha:** o commit (SHA completo) e se a árvore estava suja, a revisão da imagem e o digest do código do harness, tudo na criação do container do runner; o digest do código que rodou; o manifesto dos dados e se ele é igual à referência; o hash do arquivo da rodada; as configurações efetivas; o host; e o limite de memória do RustFS.

### Registro de segurança {#security}

Os runners (`bench-runner` e `bench-runner-2`, um por cenário) são os únicos containers que o Airflow pode iniciar. Cada um guarda só a chave somente leitura do benchmark, que pode ler `s3://bench/tpch/` e nada mais; sem chave de escrita, sem socket do Docker, sem `privileged`, nunca root e sem mount de host gravável, tudo imposto pelo `scripts/check-pins.sh`. Uma DAG consegue ler o ambiente do runner (a chamada inspect do Docker o devolve), e por isso essa chave é a única credencial nele.

Essa isolação tem um limite que a [página de compatibilidade](../reference/compatibility.md) registra como condição H11: como todo cliente da rede de clientes, um runner alcança o Spark Connect e o Trino, que não têm autenticação dentro da stack e chegam à LAN só pelo gateway. Por eles, um processo no runner pode ler e escrever todas as tabelas e executar código nos workers do Spark, que guardam a chave da carga de trabalho. A isolação cobre o que uma DAG pode ler do runner, o socket, os mounts do host e as portas publicadas, não a rede de clientes. O gateway da tarefa 5.1 autentica o que vem da LAN, não a rede de clientes, então esse limite permanece. A condição de que o runner não imprima segredo é imposta pelo harness, que limpa a saída, e pelos testes dele, não pelo `check-pins.sh`. Quem pode escrever no diretório `bench/` é administrador do Airflow, porque o Airflow o importa no processo de tarefa, como `dags/` e `pipelines/`.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Comparar as engines sem limites | O resultado mediria o host, não as engines, e não poderia ser repetido em outra máquina |
| Uma cópia Delta dos dados para Spark e Trino, Parquet local para as outras | Entradas e caminhos diferentes: a comparação mediria os formatos e o armazenamento tanto quanto as engines |
| Toda engine em disco local | O cluster Spark e o Trino não leem um volume de outro container, e o object store é o caminho que um lakehouse usa |
| Trino nos limites normais (3 GiB) | Orçamento desigual; nos padrões da stack ele também falha o Q21 na memória por consulta por nó, o que seria um artefato da configuração |
| Um cenário com dois workers e CPUs iguais aos GiB (`8x8`) | Nas rodadas de desenvolvimento, mais CPUs não mudaram nada em SF1; o que importava era a memória, e um orçamento total não precisa ser quadrado |
| Driver do Spark fora do orçamento, ou sem limite de CPU | O driver teria todas as threads do host enquanto as outras têm quatro; o cluster inteiro recebe o mesmo orçamento |
| Commitar os arquivos oficiais de respostas do TPC | A licença de usuário final do TPC não permite redistribuí-los |
| Uma DAG com parâmetros para escolher a rodada | Quem puder disparar uma DAG escolheria o que um container privilegiado executa; a rodada é o comando do container e um arquivo sob revisão |
| Manter um executor vivo enquanto um cenário está aplicado | Implementado e depois revertido pelo dono do projeto em 2026-12-19: o aquecimento também sobe o executor, e o executor mantido custou cerca de 1 GiB durante a vez do Trino, o que ameaça a recomendação de 16 GB |
| Documentar só o tempo frio da primeira consulta, sem aquecimento | A primeira consulta de uma engine servidor pagava a partida de um servidor recém-reiniciado, e só na primeira rodada depois do `just bench-scenario`; esse tempo frio não era repetível |

## Consequências

Positivas:

- A comparação é repetível em qualquer host dos tipos suportados, e o orçamento é igual para toda engine e verificado pelo runner.
- Todo número vem com os fatos que o explicam, e as falhas ficam visíveis em vez de removidas.
- Uma nova engine ou carga é um adaptador e um arquivo de rodada ([Adicionar uma engine](../benchmark/add-an-engine.md)).
- O mesmo lab roda pela linha de comando e pelo Airflow e dá as mesmas linhas, salvo os tempos.

Negativas:

- Ler do RustFS põe o object store em todo resultado, e o RustFS e o master do Spark ficam fora do orçamento; ambos são declarados, não removidos.
- O `4x4` é pensado para hosts de 16 GB e foi medido num host de 24 GiB (pico do host de 11339 de 24445 MiB na rodada de referência); ele não foi executado num host real de 16 GB. O `4x8` precisa de um host de cerca de 24 GB.
- Em SF1 os dados são pequenos; os custos fixos de um job Spark dominam, então razões de SF1 não são razões em escala. SF10 é só sob demanda.
- Fria não é realmente fria. Nos servidores ela inclui o que uma sessão nova e a primeira execução de uma consulta preparam, e resta um pequeno resíduo das primeiras consultas do servidor depois de uma reinicialização.
- O runner alcança o Spark Connect e o Trino, que não têm autenticação na rede de clientes (o gateway autentica só o lado da LAN).
- A receita de cenário redimensiona serviços em execução e o `just up` a desfaz; é preciso aplicar o cenário depois que a stack está no ar.

## Implementação

- `images/bench/` (alvo de bake `bench`): as engines, o `images/bench/datagen.py` e as extensões do DuckDB embutidas; `compose/bench.yaml`: os runners, o loader e o gerador de dados.
- `bench/flumendata_bench/`: o harness, as engines, a validação, o runner e o loader; `bench/rounds/*.yaml`: as rodadas; `bench/scenarios/*.env`: os cenários; `bench/queries/`: as consultas.
- `scripts/bench-scenario.sh`, `conf/trino-scenario/`: aplicar um cenário. `justfile`: `bench-data`, `bench-scenario`, `bench`, `bench-create`, `bench-load`, `bench-export`, `bench-reset`.
- `compose/storage.yaml`: a política e a chave somente leitura do benchmark; `scripts/check-pins.sh`: as condições do runner.
- `dags/example_benchmark_trigger.py`, `dags/fd_lib/benchmark.py`: a DAG.
- `notebooks/examples/05_engine_lab.ipynb`, `images/superset/provision_bench.py`: o notebook e o dashboard.
- [Metodologia](../benchmark/methodology.md): as regras e como ler os resultados.

## Referências

- TPC, Fair Use of TPC Benchmarks (referência rápida): <https://www.tpc.org/TPC_Documents_Current_Versions/pdf/Fair_Use_Quick_Reference_v1.0.0.pdf>
- Acordo de licença de usuário final do TPC: <https://tpc.org/TPC_Documents_Current_Versions/txt/eula.txt>
- `tpchgen-cli`, o gerador de dados: <https://github.com/datafusion-contrib/tpcgen-rs>
- Deployment do Trino, configurações de JVM e memória: <https://trino.io/docs/current/installation/deployment.html>
- [Plano, seção 3, tabela de decisões](../roadmap/v2-plan.md)
