# Testes e CI

Dois tipos de verificação protegem o repositório: os **smoke tests**, que exercitam a stack no ar (`just test`), e as **verificações estáticas e de reprodutibilidade** (lint, pins de versão, paridade da documentação, build das imagens, scan de vulnerabilidades), que não precisam da stack. O CI roda os dois a cada push; tudo o que ele roda pode ser rodado localmente, com as mesmas ferramentas travadas.

## Smoke tests

A suíte fica em `tests/` e roda com pytest dentro de um container, contra a stack que está no ar. Ela verifica aquilo de que o usuário depende, pelas mesmas portas de entrada que o usuário tem: o Spark Connect, a API S3 e, com o profile `sql`, a API HTTP do Trino (`http://trino:8080`), com o `bi`, a API HTTP do Superset (`http://superset:8088`) e, com o `orchestration`, a API HTTP do Airflow (`http://airflow:8080`).

| Módulo | O que cobre |
|---|---|
| `test_01_storage.py` | A API S3 com a chave de workload: put, get, ranges, listagem e paginação, upload multipart e abort, cópia; a chave tem privilégio mínimo; os buckets da stack existem; escritas condicionais (`If-None-Match: *`) numa chave existente recebem 412 e mantêm o primeiro objeto, para `PUT` e para `CompleteMultipartUpload`, e 8 escritores disputando a mesma chave nova em 25 rodadas dão exatamente um vencedor por rodada (é disso que os commits do Delta 4.5 dependem, [ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15)) |
| `test_02_connect.py` | A sessão do Spark Connect: versões de cliente e servidor coincidem, o servidor roda a configuração de que o desenho depende, os workers Python combinam com o interpretador do cliente, idas e voltas de DataFrame, um erro limpo para SQL inválido |
| `test_03_delta.py` | Delta Lake: create, insert, update, delete, merge, time travel por versão e por timestamp, restore, enforcement e evolução de schema, tabelas por caminho, `OPTIMIZE`, `VACUUM`, `REORG TABLE ... APPLY (PURGE)` numa tabela com deletion vectors, propriedades e CTAS; e um commit real foi escrito pelo log store condicional (`io.delta.storage.S3LogStore`) |
| `test_04_catalog.py` | O Hive Metastore pelo shim do cliente Hive: bancos, partições, views, estatísticas, rename, truncate, drop e recriação, com o transformador de metadados desligado; mais três testes `xfail` estritos que registram a [limitação do `LOCATION` explícito](../reference/known-limitations.md#explicit-location) |
| `test_05_cluster.py` | Executores e onde rodam: tarefas em todos os workers ativos, um shuffle entre executores, leituras S3 a partir dos executores, um overwrite de Parquet; e duas verificações de configuração: os executores recebem o pedaço de cache de 256 KiB (`spark.storage.unrollMemoryThreshold`) e o tamanho de rotação dos logs dos executores é um número de bytes |
| `test_06_isolation.py` | Isolamento de rede visto de um cliente: o Spark Connect e o RustFS são alcançáveis e nada da rede do motor é |
| `test_07_jupyter.py` | O JupyterLab visto de um cliente: `/login` é público, todo o resto (a API e as páginas e endpoints de `/git` e `/nbdime`) recusa requisições sem autenticação (um navegador é enviado à página de login), não existe login por token, a senha errada é recusada, um websocket de outra origem e um POST sem o token XSRF são recusados, e o fluxo completo do VS Code ("existing Jupyter server") funciona (login com o cookie XSRF, kernelspecs, iniciar um kernel, rodar uma consulta Spark Connect pelo websocket, encerrar o kernel). Ele falha, não é pulado, quando o `jupyterlab` está inalcançável: rode `just up` antes |
| `test_08_pipelines.py` | Spark Declarative Pipelines: as tabelas medallion escritas pelo `just pipeline-run` (as três camadas, contagens de linhas, limpeza da camada silver, números da camada gold, formato Delta, localização padrão dos bancos), puladas até essa receita rodar; e um pipeline pequeno escrito pelo teste e executado duas vezes a partir do container de testes num banco de smoke: um dry run não escreve nada, a segunda execução dá as mesmas linhas, as tabelas são Delta |
| `test_09_trino.py` | Trino (profile `sql`), pulado por inteiro quando o `trino` não está entre os serviços em execução (e falhando, não pulando, quando está na lista mas inacessível): exatamente os catálogos `delta`, `delta_ro`, `hive`, `hive_ro`, `system` e `tpch` (e nenhum `CREATE CATALOG` em tempo de execução), o Trino lendo o que o Spark escreveu (uma tabela particionada, após update, delete e merge, com deletion vectors, time travel), os catálogos `hive` e `delta` redirecionando um para o outro (uma tabela Delta pelo `hive`, uma tabela Parquet pelo `delta`), o Trino escrevendo (insert, create table, CTAS) com o Spark lendo o resultado de volta, os catálogos que o usuário `superset` enxerga, a interface de gerenciamento (os endpoints de informações do sistema `/v1/thread` e `/v1/announce` são negados ao `superset` e legíveis pelo usuário dos smoke tests, e o desligamento é negado a todos; o `/v1/node` não existe no Trino 484, então responde 404 a qualquer usuário e não serve para testar as regras), e os catálogos somente leitura `delta_ro` e `hive_ro` recusando toda escrita, procedimento de tabela e `CALL` até do usuário comum dos testes, para uma tabela Delta e uma Parquet |
| `test_10_superset.py` | Superset (profile `bi`), pulado por inteiro quando o `superset` não está entre os serviços em execução (e falhando, não pulando, quando está na lista mas inacessível): a API recusa chamadas anônimas e uma senha errada, o admin entra com a senha do `.env` (pela API e pelo formulário de login do navegador), a página de login envia uma Content-Security-Policy sem terceiros, proteção contra framing e sniffing e um cookie de sessão `HttpOnly` e `SameSite=Lax`, não há cabeçalhos CORS, o auto-cadastro está desligado (não existe a rota `POST /register/form`), o refresh token dura 12 horas, uma requisição com `Host` desconhecido é recusada, a proteção CSRF está ligada, a conexão Trino provisionada (para o catálogo somente leitura `delta_ro`) existe com DML desligado e sem senha na URI, uma consulta no SQL Lab e uma consulta de gráfico pela API devolvem linhas dos datasets de exemplo, uma escrita é recusada pelo Superset, e o próprio Trino recusa toda escrita (inclusive os procedimentos de tabela `ALTER TABLE ... EXECUTE`, também dentro de `EXECUTE IMMEDIATE`) do seu usuário `superset` nos catálogos somente leitura `delta_ro` e `hive_ro`, e qualquer acesso desse usuário aos `delta` e `hive` graváveis (um procedimento de tabela ali também é recusado, e o `SET SESSION` que apontaria um catálogo somente leitura para um gravável também), enquanto os outros usuários mantêm o acesso. O dashboard "Engine lab" também é verificado: ele é provisionado com os seus sete gráficos, o aviso de uso justo do TPC e o filtro Scenario, cujo escopo é exatamente os gráficos que têm cenário; a exportação dele volta pelo importador do próprio Superset e o deixa como estava; um `PUT` dos próprios metadados e a lista dos seus datasets são aceitos; os datasets dele não fixam nenhuma rodada nem tabela que precise existir; e os gráficos carregam com ou sem a `bench.results`. Também são cobertos: a recusa de `SET SESSION AUTHORIZATION`, o botão Stop do SQL Lab (o usuário interrompe as próprias consultas e não as de outro usuário) e a recusa de uma escrita ou de um procedimento de tabela enviado do SQL Lab (com "allow DML" desligado, e ligado só durante esse teste). Logins que falham são limitados (429 com o texto do próprio guarda, também para a senha certa e com um `X-Forwarded-For` forjado; só falhas reais contam, nunca logins bem-sucedidos nem posts sem token CSRF). Um laço de senhas erradas enviadas só pelo formulário de login, sem nenhum login pela API, também chega ao 429 do próprio guarda. Os testes de limitação de logins vêm por último e esperam até o bloqueio terminar |
| `test_11_airflow.py` | Airflow (profile `orchestration`), pulado por inteiro quando o `airflow` não está entre os serviços em execução (e falhando, não pulando, quando está na lista (rodando ou reiniciando) e não responde): o endpoint de saúde mostra o banco de metadados, o scheduler, o processador de DAGs e o triggerer saudáveis; chamadas anônimas e uma senha errada são recusadas; o admin entra pela API e pelo formulário de login do navegador (cookies HttpOnly); sem erros de importação e sem DAGs de exemplo; a documentação interativa da API está desligada; uma execução de DAG (a DAG pausada `fdsmoke_connect` de `tests/airflow-dags`) termina com sucesso e alcança o Spark Connect, com a senha do admin nem no log da tarefa nem no log do container (`scripts/ci/check-airflow-log.sh`, executado pelo `just test` depois do pytest); o guarda de login de `conf/airflow/flumendata_auth.py` responde 400 a um `Host` desconhecido, 404 às quatro páginas de documentação da API, põe `X-Frame-Options` e `X-Content-Type-Options` em toda resposta e permite no máximo quatro verificações de senha ao mesmo tempo (cada uma das quatro rotas de senha responde 429 depois do limite do FAB de cinco tentativas por 40 segundos, uma rajada de 60 senhas erradas deixa passar no máximo cerca de dez tentativas, um `X-Forwarded-For` forjado não muda nada, o bloqueio expira sozinho); um token e um cookie do navegador emitidos antes da troca de senha, e um cookie depois do logout, são recusados (um usuário temporário que o teste cria e apaga: a senha do admin nunca é alterada). Os testes que bloqueiam o endereço vêm por último e esperam o bloqueio expirar, então um segundo `just test` logo depois do primeiro passa. |
| `test_12_dags.py` | As DAGs de exemplo e o proxy do socket do Docker (profile `orchestration`), pulado por inteiro quando o `airflow` não está rodando: as quatro DAGs são lidas sem erro de import, criadas pausadas e com a tag `example`, toda tarefa que escreve está no pool `fd_writer` (um slot) sem retry do Airflow; as tabelas que elas escrevem são conferidas quando existem; o proxy recusa toda chamada que não seja inspect, logs, start ou stop de um dos dois nomes de runner (`flumendata-bench-runner-1` e `flumendata-bench-runner-2-1`) e não é alcançável pela rede de clientes; a DAG de benchmark roda de ponta a ponta só quando nenhum container de runner existe, e então as duas tarefas de runner e o carregador são ignorados com uma mensagem que cita o `just bench-create` (os testes nunca iniciam uma rodada real: um runner existente faz o teste ser pulado) |
| `test_12_retry_helper.py` | Os helpers das DAGs (`dags/fd_lib/spark.py`) sem o Airflow: só conflitos do Delta são repetidos, no máximo três vezes, e a sessão do escritor é liberada e aguardada |
| `test_13_bench_data.py` | Os dados do laboratório de engines (profile `bench`): a chave de benchmark somente leitura lê e lista `s3://bench/tpch/` e é recusada em todo o resto (essa parte roda em todo `just test`); e, pulado até o `just bench-data` rodar, o manifesto dos arquivos bate com os objetos do RustFS lidos com essa chave, as tabelas externas `bench_tpch_sf<N>.<table>` respondem as contagens de linhas pelo Spark Connect e, quando o Trino roda, pelo Trino, e os dois concordam numa soma |
| `test_14_bench_results.py` | O carregador do laboratório de engines contra o Spark Connect e o Delta, numa tabela do banco próprio da execução e com rodadas sintéticas: carregar duas vezes não duplica nada, uma rodada carregada antes de terminar é completada pela carga seguinte, uma rodada completa não é lida de novo a menos que se peça, uma coluna que um carregador antigo não escrevia fica nula, uma rodada com tipo errado ou um merge que falha é pulado e nomeado enquanto a rodada seguinte carrega; e a `bench.results` real, quando existe, tem as colunas esperadas e nenhuma chave duplicada (ela só é lida) |
| `test_90_large_data.py` | Cargas grandes pelo driver compartilhado do Connect: um envio de 56 MB funciona, um envio acima do limite é rejeitado de forma limpa, um `toPandas()` de 256 MB e um `collect()` de um milhão de linhas; e um cache serializado de cerca de 2,9 GB, maior que a memória de armazenamento do executor, vai para o disco sem perder o executor (ele enche essa memória, então também é `large`) |

Os arquivos rodam em ordem de nome, as verificações baratas primeiro e o módulo grande por último, para que uma falha nele não esconda os outros resultados. Dois markers estão definidos em `tests/pytest.ini`:

- `large` marca o módulo que carrega o driver compartilhado e enche a memória de armazenamento do executor; `-m "not large"` o pula.
- `scale` marca o teste que precisa do segundo worker; ele é pulado a menos que o `spark-worker-2` esteja rodando.

O `tests/pytest.ini` também define `--tb=short`: o traceback longo padrão imprime os argumentos de cada frame, o que mostraria a senha do admin do Superset (os helpers de login do `test_10` a recebem) num log de falha. Uma execução pode pedir um traceback mais longo de forma consciente: `just test --tb=long`.

Uma execução saudável na stack core, depois de o `just pipeline-run` ter rodado uma vez, termina com tudo aprovado, exceto os testes pulados (`scale`; o módulo inteiro do Trino quando nem `sql` nem `bi` está no ar; o módulo inteiro do Superset quando o `bi` não está no ar, mesmo com o `sql` no ar; os dois módulos do Airflow (`test_11_airflow.py` e `test_12_dags.py`) quando o `orchestration` não está no ar; com o `bi` e o `orchestration` no ar, só o teste `scale` é pulado, e o teste de tabela da `example_pyspark_job` também, até essa DAG ter rodado) e três testes `xfailed`. Sem o `just pipeline-run`, os cinco testes medallion do `test_08` também são pulados. Os marcadores `xfail` são **estritos**: se a stack um dia corrigir a limitação, o teste passa a passar e a execução falha até que o marcador (e o item das [limitações conhecidas](../reference/known-limitations.md#explicit-location)) seja removido. Um único teste pode levar até 10 minutos antes de o pytest desistir, porque o Spark espera os executores subirem.

### Segurança numa stack com os seus dados

Todo objeto que um teste cria fica num banco chamado `fdsmoke_<8 hex>` (em `s3a://lakehouse/fdsmoke/<run id>/` ou no warehouse) ou sob o prefixo S3 `fdsmoke/<run id>/`, e o teardown remove só esses. O módulo do Airflow também cria usuários temporários `fdsmoke_*` e uma execução de DAG no Airflow: ele os remove, mas nada os limpa depois de uma execução que caiu. O `just test` também roda a DAG de sonda `fdsmoke_proxy` e a `example_benchmark_trigger`, e deixa esta última pausada mesmo que estivesse ligada. Restos de uma execução anterior que caiu só são removidos se casarem com o padrão estrito de nome, tiverem a propriedade de banco marcadora `flumendata.smoke` e tiverem mais de uma hora. Rode numa stack ociosa ou com `-m "not large"` ([por quê](../reference/known-limitations.md#busy-stack-tests)). O `just pipeline-run`, que o CI roda antes dos testes, não é um teste: ele escreve os três bancos `medallion_*` do exemplo e os mantém, fora de `fdsmoke_*`.

### O container de testes

O `just test` constrói a imagem `flumendata.local/tests:<SPARK_VERSION>` quando a local não está atual (só bibliotecas cliente travadas) e roda `docker compose --profile test run --rm --no-deps tests pytest ...`. O container é um one-shot que existe só enquanto os testes rodam, e foi feito para ser um cliente comum:

- profile `test` (nunca iniciado pelo `just up`, que o recusa), só rede de clientes, nenhuma porta publicada, então a rede do motor é inalcançável a partir dele por construção;
- usuário não-root (uid 10003), sistema de arquivos raiz somente leitura, `/tmp` de 256 MB, `cap_drop: ALL`, `no-new-privileges`, limite de 2 GiB;
- `tests/` e `dags/` montados somente leitura, então editar um teste não exige rebuild;
- a chave S3 de workload, nunca a conta root; o servidor é `sc://spark-connect:15002` (e `http://trino:8080` quando o `sql` ou o `bi` está no ar);
- `JUPYTER_URL` (`http://jupyterlab:8888`) e `JUPYTER_PASSWORD`, só para o `test_07_jupyter.py`: a senha é passada ao ambiente deste container para que os testes façam login, como o usuário faria;
- `SUPERSET_URL` (`http://superset:8088`), `SUPERSET_ADMIN_USER` e `SUPERSET_ADMIN_PASSWORD`, só para o `test_10_superset.py`, pelo mesmo motivo. A senha é o valor do `.env`: uma senha trocada só na UI do Superset faz o teste de login falhar, então use `just superset-password`.
- `AIRFLOW_URL` (`http://airflow:8080`), `AIRFLOW_ADMIN_USER` e `AIRFLOW_ADMIN_PASSWORD`, para o `test_11_airflow.py` e o `test_12_dags.py`, pelo mesmo motivo. A senha é o valor do `.env`: uma senha trocada só na UI do Airflow faz os testes de login falharem, então use `just airflow-password`.

Rode o container só pelo serviço Compose `tests`, de uma de três formas: `just test`; seu equivalente em Compose ([instalação](../getting-started/installation.md), opção offline 2); ou o cliente do quickstart exatamente como escrito. Nunca acrescente `-p`/`--service-ports`, `-v`/`--mount`, `--user`, `--cap-add`, `--privileged` ou `--network` ao `run`. Uma sessão interativa executa só o seu próprio código, que não pode passar entrada não confiável ao `sqlite3`, ao `infocmp` ou ao Perl.

Essas condições são a condição rígida **H7** da [página de compatibilidade](../reference/compatibility.md): os achados aceitos do scanner para essa imagem só valem enquanto elas forem mantidas ([limitações conhecidas](../reference/known-limitations.md#tests-image-findings)).

### Rodando os testes

```bash
just up
just pipeline-run
just test
just test -m "not large"
just test -k delta
just test test_03_delta.py
```

Os argumentos vão para o pytest. O `just test` descobre quais workers do Spark estão rodando e avisa a suíte para esperar tarefas em cada um; com `just up scale` ela espera dois. Ele também passa os nomes de todos os serviços em execução ou reiniciando como `TEST_RUNNING_SERVICES` (ao lado de `TEST_EXPECTED_WORKERS`, em `compose/tests.yaml`): `just up bi` (que também sobe o Trino) faz rodar os módulos do Trino e do Superset (`just up sql`, só o do Trino; `just up orchestration`, só o do Airflow), e um serviço que está na lista mas não responde faz a execução falhar em vez de ser pulado. Uma execução simples do `pytest`, sem a variável, não espera nada opcional. Depois do pytest ele roda o `scripts/ci/check-hms-log.sh` e, quando o `airflow` está na lista, o `scripts/ci/check-airflow-log.sh`, mesmo que um teste tenha falhado, porque o log muitas vezes explica a falha.

### Dimensionando a disputa de escrita condicional

O `test_01_storage.py` roda uma disputa de 8 escritores em 25 rodadas. `TEST_RACE_WRITERS` e `TEST_RACE_ROUNDS` (repassadas por `compose/tests.yaml`, padrões 8 e 25) mudam o tamanho dela a partir do shell, para uma execução mais pesada:

```bash
TEST_RACE_WRITERS=32 TEST_RACE_ROUNDS=400 just test -k race
```

### A verificação do log do metastore

O `scripts/ci/check-hms-log.sh [serviço...]` (padrão: `hive-metastore`) falha quando o log do serviço desde que o container iniciou contém `ClassNotFoundException` ou `NoClassDefFoundError`. A imagem do Hive remove os jars de que o metastore não precisa, e uma classe que algo ainda pede só aparece quando aquele caminho de código executa, o que a suíte faz. Ele também falha quando o log tem menos de cinco linhas, já que um log vazio não prova nada.

### Medindo memória

O `scripts/ci/measure-memory.sh` informa a memória por serviço, em MiB:

```bash
scripts/ci/measure-memory.sh snapshot
scripts/ci/measure-memory.sh run -- just test
```

O `snapshot` é uma leitura (em repouso, depois que a stack se estabilizou). O `run` amostra a cada 2 segundos enquanto o comando roda e mostra, para cada serviço: repouso, pico, a marca d'água do kernel (`cgroup`), swap, o limite, reinícios do container e mortes por OOM. Um serviço cujo pico fica em 90% do limite ou acima é marcado `NEAR LIMIT`, e reinícios e mortes por OOM são listados abaixo da tabela como `ATTENTION`. Um `just test` completo pode marcar o `spark-worker-1`: o teste de spill do módulo `large` enche o limite dele (veja `spark-worker-N` no [plano](../roadmap/v2-plan.md)). Uma última linha, `HOST`, traz o maior uso amostrado de memória e de swap da máquina inteira enquanto o comando rodou. No GitHub Actions, as linhas `HOST` e `ATTENTION` também são anotações do job, que podem ser lidas sem login. O código de saída é o do comando. Os números de memória do [plano](../roadmap/v2-plan.md) e da [Preparação do host](../getting-started/host-setup.md) vêm dele.

### Cenários de interrupção do Airflow {#airflow-cutoff}

O `just test` não consegue parar nem matar o container `airflow` (o container de testes não tem Compose nem Docker), então o que acontece quando uma tarefa ou uma rodada de benchmark é interrompida é verificado à mão, numa stack em execução, por um script que não faz parte do CI:

```bash
just up orchestration sql && just bench-create smoke 4x4
scripts/ci/airflow-cutoff.sh          # pipeline, benchmark ou all (o padrão)
```

A stack não pode estar num cenário de benchmark (o caso que espera que o runner recuse uma rodada precisa dos padrões; o `just up` os traz de volta). A parte de benchmark roda o runner de verdade com a rodada `smoke`, e o `BENCH_HOLD_SECONDS`, um gancho de teste do runner, mantém o container dele no ar por alguns segundos depois da rodada para que o corte tenha tempo de acontecer; o próprio script o define, e ele nunca é definido numa rodada real. Ele leva cerca de 35 minutos (`pipeline` cerca de 20, `benchmark` cerca de 15; o argumento roda só essa parte). Ele interrompe o pipeline medallion enquanto ele escreve, de três jeitos (`docker kill` do `airflow`, `docker compose stop` dele e "marcar a tarefa como falha e disparar uma nova execução na hora"). Também marca uma execução como falha enquanto ela espera o escritor anterior: essa execução nunca pode iniciar o pipeline dela. Um caso só passa quando nenhum commit da execução antiga cai depois que a nova começou, há uma linha por chave e as contagens de linhas do `test_08_pipelines.py` continuam valendo, a Variable `fd_writer_session` some depois da execução limpa e a espera de 30 s aparece no log. O caso `stop` costuma mostrar que uma parada não interrompe nada: o scheduler dá 18 s às tarefas em execução, um pipeline num cluster aquecido termina dentro desse prazo, e o script imprime `NOTE`. `kill` e "marcar como falha" são os casos que interrompem. Um FAIL em "the old run was really cut" significa que a execução terminou antes do corte: rode de novo. No benchmark, ele para e mata o `airflow` no meio de uma rodada (a nova tentativa se anexa ao runner em execução, e só uma rodada roda), deixa uma rodada terminar com o `airflow` fora do ar, marca a tarefa como falha ou a limpa (clear), deixa o limite de tempo passar, faz o runner recusar uma rodada (código de saída 2, porque a stack não está num cenário), remove o container no meio e para o proxy por um minuto. Ele imprime `PASS` ou `FAIL` para cada verificação e deixa a stack como a encontrou, exceto a Variable `fd_writer_session`, que um script interrompido deixa de propósito para o próximo escritor. Escreve só as tabelas da `example_medallion_pipeline`, que os próprios cenários reconstroem, então rode-o numa stack em que essas tabelas não guardem nada de que você precise.

Rode-o depois de uma atualização do Spark, do Delta ou do Airflow (o comportamento na interrupção depende de como o Airflow redefine uma tarefa e do que o Spark Connect faz com uma escrita interrompida) e depois de uma mudança em `dags/fd_lib/` ou no proxy do Docker.

## Verificações estáticas

- **`scripts/check-pins.sh`** protege a fonte única de versões e os padrões seguros a cada `just init`, `just up`, `just config`, `just scale-on`, `just pipeline-run`, `just pipeline-dry-run`, `just jupyter-password`, `just superset-password`, `just airflow-password`, `just dag-run`, `just bench-create` e `just test`. Ele falha quando o `.env` ou o shell define uma chave que o `versions.env` possui, quando uma imagem da configuração resolvida não está travada por digest, quando o `LOCAL_BIND_ADDRESS` não é loopback, quando o `PUBLIC_HOST` ou as origens CORS contêm `*`, quando a configuração resolvida publica uma porta indevidamente (um serviço sem autenticação num endereço fora do loopback, ou qualquer porta do PostgreSQL, do metastore ou do RPC do Spark), quando um bind mount vem de fora do repositório e do `DATA_DIR`, quando um serviço que não seja o `docker-socket-proxy` cita o socket do Docker, e quando o comando do proxy, o seu único mount (`DOCKER_SOCKET`: um caminho absoluto terminado em `.sock`), a rede `internal` dele ou as capabilities removidas diferem do que o repositório declara. Ele imprime chaves e veredictos, nunca valores.
- **`scripts/check-bilingual.py [raiz]`** confere que todo `docs/**/*.md` tem o gêmeo `.pt.md` (e o `README.md` o `README_PT.md`) com a mesma estrutura: níveis de título, tamanho das tabelas, linguagem e comprimento dos blocos de código, e links. Usa só a biblioteca padrão.
- **`scripts/ci/lint.sh [verificação...]`** roda as verificações de lint e consistência em containers de ferramentas travadas: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `dockerfile-epoch` (todo estágio do Dockerfile de uma imagem que tem um `RUN` declara `ARG SOURCE_DATE_EPOCH` antes dele, e em todo estágio nenhum `COPY --from` de um estágio que tem um `RUN` (direto ou pelos estágios dos quais ele parte ou copia) vem antes do primeiro `RUN` do próprio estágio; o `COPY --link --from` é rejeitado, assim como `RUN --mount=type=cache`, uma diretiva `# syntax=` e um heredoc que nunca termina (um heredoc só começa em uma palavra que começa com `<<`); uma referência `$` em `FROM` ou `COPY --from` é conferida contra todo estágio local que poderia casar, então falha fechada; e os Dockerfiles verificados são os dos alvos do bake. Assim, um build em cache não guarda as datas de arquivo de um build mais antigo. O `scripts/ci/check-dockerfile-epoch.sh` aponta a linha; é uma proteção barata que não enxerga tudo, e a verificação semanal de cache obsoleto (stale-cache check) é a autoridade final), `versions` (formato e conferências cruzadas do `versions.env`), `bench-columns` (as colunas de `bench.results` que o notebook e o dashboard do laboratório de engines listam ou leem batem com o `COLUMNS` de `bench/flumendata_bench/load.py`, em nome e tipo, para que uma coluna não possa ser renomeada em um lugar só), `docs-versions` (a página de compatibilidade concorda com o `versions.env`), `bilingual`, `trivyignore`, `renovate`, `pins` (testes do `check-pins.sh`), `conf` (nenhuma configuração de download em tempo de execução em `conf/`), `relock` (todo `uv.lock` se reproduz) e `mkdocs` (`mkdocs build --strict`, com validação de âncoras). Sem argumento, roda todas.

## Scripts em `scripts/ci/`

| Script | O que faz |
|---|---|
| `lint.sh` | Roda as verificações de lint e consistência listadas acima |
| `py.sh` | Roda um comando na imagem de ferramentas do CI (mkdocs, ruff, as verificações em Python), construída a partir do `tools/ci/uv.lock` |
| `lib.sh` | Funções auxiliares carregadas pelos outros: raiz do repositório, consultas ao `versions.env`, execução de uma imagem de ferramenta |
| `load-versions.sh` | Exporta chaves do `versions.env` para um job do GitHub Actions, para que os workflows nunca repitam uma versão |
| `lint-versions.py` | Faz o lint do `versions.env`: formato, digests e checksums, valores duplicados que precisam concordar |
| `check-docs-versions.py` | Confere que as páginas de compatibilidade concordam com o `versions.env` |
| `check-bench-columns.py` | Confere que as listas de colunas de `bench.results` em `images/superset/provision_bench.py` e no notebook `05_engine_lab` concordam com o `COLUMNS` de `bench/flumendata_bench/load.py` (nomes e tipos) |
| `check-pins-remote.sh` | Verificações de rede do `versions.env` (checksums para as duas arquiteturas, digests e plataformas das imagens, e o sha256 do arquivo de constraints do Airflow) |
| `check-checksums.py` | Baixa cada artefato que tem checksum no `versions.env` e o verifica; um jar vem do Maven Central, ou do espelho do Google quando o Central recusa |
| `check-image-index.py` | Valida os manifestos de cada `*_IMAGE`: digest confere, índice multi-arch, amd64 e arm64 |
| `lock-tools.sh` | Regenera o `tools/ci/uv.lock` |
| `gen-trivyignore.sh`, `gen-trivyignore.py` | Geram o `.trivyignore.yaml` a partir da tabela de riscos aceitos da página de compatibilidade |
| `scan.sh` | Verifica o Trivy com o cosign e escaneia as imagens construídas |
| `verify-signatures.sh` | Verificação com cosign das imagens de terceiros travadas que publicam assinaturas |
| `bake-images.py`, `image-list.sh` | Listam as imagens do grupo default do bake |
| `image-record.py`, `record-images.sh` | Registram e comparam os digests das imagens construídas a partir de um commit |
| `build-plan.sh` | O próprio build: o epoch e a revisão de cada imagem a partir dos commits que mudaram as entradas dela, as chaves do `versions.env` que ela usa (`plan`, `keys`), a execução do bake (`bake`) e a lógica de pular a imagem atual do `just up` e do `just test` (`ensure`) |
| `build-cached.sh` | O `just build` com um diretório de cache local por imagem (`read` importa o cache; `write` também exporta um novo, que substitui o anterior) e as permissões exatas de sistema de arquivos do buildx (`--allow`) para esses diretórios; pega os jars de um espelho do Maven Central nas tentativas ímpares e do próprio Central nas pares (mesmos checksums, mesma imagem), tenta de novo depois de uma pausa (até 5 tentativas) quando falha um download feito pelo próprio BuildKit (`ADD`, imagens base; HTTP 429 ou 5xx, conexão interrompida, ou bytes errados, que encerram o build quando vêm das duas fontes), e falha na hora em qualquer outro erro, inclusive num passo `RUN`; usado pelos jobs `bake`, `scan` e `stack` |
| `check-dockerfile-epoch.sh` | A verificação estática por trás do `just lint dockerfile-epoch`; também rejeita um `ADD --checksum` depois de um `RUN` do seu estágio (downloads ficam num estágio `FROM scratch`, para que um epoch novo não os baixe de novo), um `ADD` de URL sem checksum e um `COPY --from` de um estágio de downloads no último estágio (ele guardaria a data de arquivo do servidor) |
| `check-dockerfile-apt.sh` | A verificação estática por trás do `just lint dockerfile-apt`: todo `apt-get update` num Dockerfile leva `-o APT::Update::Error-Mode=any` |
| `repro-check.sh` | Reconstrói com `--no-cache` e exige os mesmos digests do build em cache |
| `stale-cache-check.sh` | Constrói cada imagem com cache em um epoch novo e sem cache no mesmo epoch, prova com uma sonda só de cache que o cache está presente, exige os mesmos digests e grava tars em vez de carregar imagens |
| `check-buildkit.sh` | Garante que o builder do buildx usa o BuildKit travado |
| `check-tools.sh` | Compara Docker, Buildx e Compose com os pins (um aviso; erro com `CI_STRICT_TOOLS=1`) |
| `install-docker.sh` | Instala o Docker Engine, o Buildx e o Compose travados num runner de CI, pelo `bootstrap-host.sh` |
| `install-just.sh` | Instala o `just` travado, com checagem de checksum |
| `test-bootstrap-host.sh`, `bootstrap-checks.sh` | Testes de função do `bootstrap-host.sh` em containers de distribuições limpas (o primeiro os inicia, o segundo roda dentro), cada um como uid 0, uid 65534 (`nobody`) e uid 4242, que não tem entrada no `passwd` |
| `test-check-pins.sh` | Testes do `check-pins.sh`, incluindo cada forma de escrever uma configuração que poderia contorná-lo |
| `changed.sh` | Decide se um job caro deve rodar: na execução semanal, manualmente, ou quando caminhos indicados mudaram |
| `size-for-ci.sh` | Aplica `CI_ENV_OVERRIDES` ao `.env` (por exemplo os executores reduzidos da execução com `scale`) |
| `mask-secrets.sh` | Mascara os segredos gerados nos logs do CI e os oculta nos artefatos enviados |
| `measure-memory.sh` | Memória por serviço, em repouso e no pico (veja acima) |
| `annotate-tests.sh` | Roda um comando de teste; se ele falha no CI, publica os nomes dos testes que falharam como anotação do job |
| `check-hms-log.sh` | A verificação do log do metastore (veja acima) |
| `airflow-cutoff.sh` | À mão, nunca no CI: os cenários de interrupção das DAGs de exemplo numa stack em execução, com os auxiliares `airflow-api.py` e `airflow-cutoff-hist.py` ([Cenários de interrupção do Airflow](#airflow-cutoff)) |
| `check-airflow-log.sh` | A verificação do log do Airflow: nenhum dos logs de `airflow` e `airflow-init` contém uma credencial do `.env`, e os logs das tarefas também não (o `just test` a roda quando o `airflow` está no ar) |
| `collect-logs.sh` | Coleta estados, logs (com os logs das tarefas do Airflow) e a configuração sem segredos de um job de stack que falhou |

## Jobs do CI

O workflow é o `.github/workflows/ci.yml`. Ele roda num push para `main` ou `v2`, num pull request para essas branches, manualmente e num agendamento semanal (segunda-feira, 03:17 UTC). Nenhum job usa secrets, então pull requests de forks rodam o mesmo pipeline. As versões das ferramentas nunca aparecem no workflow: as ferramentas rodam como imagens travadas por digest do `versions.env`, e as GitHub Actions são travadas por SHA de commit.

| Job | O que roda |
|---|---|
| `lint` | `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `dockerfile-epoch`, `dockerfile-apt` |
| `versions` | As verificações `versions`, `bench-columns`, `trivyignore`, `renovate`, `pins`, `conf` e `relock` |
| `pins-remote` | `check-pins-remote.sh`, só quando o `versions.env` ou um Dockerfile mudou, e nas execuções semanal e manual (baixa centenas de MB) |
| `docs` | `docs-versions`, `bilingual` e `mkdocs` |
| `bootstrap` | Testes de função do `bootstrap-host.sh`, uma entrada da matriz por distribuição suportada |
| `signatures` | Verificação com cosign das imagens de terceiros travadas |
| `bake` | Instala o Docker travado, constrói todas as imagens com `just build` e registra os digests; nas execuções semanal e manual, também uma reconstrução com `--no-cache` que precisa dar os mesmos digests |
| `stale-cache` | Só nas execuções semanal e manual, em paralelo com o `bake`: o `stale-cache-check.sh`, a verificação de cache obsoleto (stale-cache check); um build em cache em um epoch novo precisa ser igual a um build limpo nesse epoch |
| `scan` | Scan com o Trivy das imagens que o job `bake` construiu |
| `stack` | `just init`, `just up`, `just pipeline-run` duas vezes (o exemplo medallion: a segunda execução verifica a idempotência, e os testes dele então rodam em vez de serem pulados), `just test` e `just test-notebooks` (os notebooks de exemplo rodam do zero) num runner, com a memória medida em ambos, e `just down`. Matriz: `core`, `core + bi` (o `just up bi` traz o Trino e o Superset, para que os testes deles rodem em vez de serem pulados; essa entrada roda o `just test` sem o módulo `large` e pula o `just test-notebooks`, que a entrada `core` roda) e `core + orchestration` (o `just up orchestration` traz o Airflow, para que o `test_11_airflow.py` rode em vez de ser pulado; as mesmas duas condições do `bi`; depois dos dois `just pipeline-run`, esta entrada também roda o `just dag-run example_pyspark_job` duas vezes, o `example_medallion_pipeline` e o `example_delta_maintenance`, e o `just bench-data` antes do `just test`, para que os testes de dados do `test_13_bench_data.py` rodem em vez de serem pulados; depois do `just test` ele roda o `just bench-create smoke 4x4` e o `just dag-run example_benchmark_trigger`, o runner de verdade com a rodada curta `smoke`, carregada em `bench.results` (as rodadas completas precisam de um host do tamanho do cenário e não rodam no CI): toda execução de DAG que não termine com código 0 faz o job falhar) em toda execução, cada um em seu próprio runner, em paralelo; `core + sql` (só o Trino, onde o módulo do Superset é pulado) e `core + scale` (dois workers, executores reduzidos para caber num runner hospedado) só nas execuções semanal e manual |

Os jobs `scan` e `stack` reconstroem as imagens a partir do cache do job `bake` e conferem que os digests são iguais aos registrados, então as imagens escaneadas e a stack testada são as que foram construídas. Quando o `just test` ou o `just test-notebooks` falha, uma anotação mostra os testes que falharam ou as últimas linhas da saída (dá para ler sem login). Quando um job de stack falha, ele envia os logs de cada serviço como artefato.

Nas execuções semanal e manual, duas verificações garantem que o cache de build não esconde nada. No fim do job `bake`, o `repro-check.sh` reconstrói com `--no-cache` e compara os digests com o build em cache do mesmo commit. O job `stale-cache`, um job separado, sem `needs:`, que roda em paralelo com o `bake` e tem 120 minutos de limite, roda o `stale-cache-check.sh`, que cobre o que essa verificação não enxerga, porque o cache só é perigoso entre commits: para cada imagem ele constrói sem cache em um epoch antigo, depois constrói de novo com cache em um epoch novo, depois sem cache no mesmo epoch novo, e exige que os dois últimos digests sejam iguais. É isso que um commit que muda uma entrada de uma imagem faz com um cache criado por um commit mais antigo. Logo depois do primeiro build, uma sonda o refaz no mesmo epoch e na mesma revisão com `output=type=cacheonly` (nada é exportado) e exige que todo passo `RUN` e `COPY` venha do cache; senão o teste falha com "cache not exercised (build 1's cache is not present)", porque uma comparação que nunca usou o cache não prova nada. São três builds e uma sonda só de cache por imagem (cerca de 11 minutos numa máquina de desenvolvimento com os downloads em cache), e as imagens são gravadas em arquivos tar temporários em vez de carregadas, então as imagens que você construiu ficam intactas. O job `bake` tem 120 minutos de limite. O cache de build dos jobs do CI é salvo com o prefixo de chave `buildx-r2-`, com o hash de `images/**`, `conf/**`, `versions.env` e `docker-bake.hcl`; o prefixo é incrementado sempre que os caches salvos até então nunca mais devem ser restaurados (o `r2` descartou os criados antes da regra de cache dos Dockerfiles ser corrigida). Para rodar a verificação à mão, em uma máquina com Docker e `just`, uma imagem ou todas:

```bash
scripts/ci/stale-cache-check.sh hive
scripts/ci/stale-cache-check.sh
```

Ela usa o cache do próprio builder (não aponte para um cache externo) e não precisa de histórico git, porque força o próprio epoch e a própria revisão.

## Rodando as mesmas verificações localmente

| Job do CI | Localmente |
|---|---|
| `lint`, `versions`, `docs` | `just lint` (todas), ou cite as verificações: `just lint mkdocs bilingual docs-versions` |
| `pins-remote` | `just pins-remote` |
| `bootstrap` | `just test-bootstrap` |
| `signatures` | `scripts/ci/verify-signatures.sh` |
| `bake` | `just build` (acrescente `--metadata-file /tmp/bake-metadata.json` para registrar os digests) |
| `scan` | `just scan` |
| `stack` | `just init`, `just up`, `just pipeline-run` (duas vezes), `just test`, `just test-notebooks`, `just down`; para a entrada `bi`, `just up bi` e `just test -m "not large"`; para a entrada `orchestration`, `just up orchestration` e `just test -m "not large"` |

Para rodar a entrada `bi` como o CI faz, não é preciso reduzir nada: `just up bi`, depois `just test -m "not large"` (o módulo `large` roda na entrada `core`, com `sql` e `bi` parados). A entrada `sql` é a mesma com `just up sql`, e a entrada `orchestration` com `just up orchestration`.

Para rodar a entrada `scale` como o CI faz, reduza antes os executores. O script edita o `.env` no próprio arquivo, então use um checkout descartável ou desfaça as duas linhas depois:

```bash
CI_ENV_OVERRIDES="SPARK_EXECUTOR_MEMORY=2g SPARK_WORKER_MEM_LIMIT=3584m" scripts/ci/size-for-ci.sh
just up scale
just test
just test-notebooks
```
